"""Freeze the user's whole-run approval and intersect each small pass with it."""
import hashlib
import json
import uuid
from collections import Counter, defaultdict
from contextlib import contextmanager
from pathlib import Path

from . import batches, db, video

FIELDS = {"remove": "removals", "shrink": "shrinks", "replaced": "replaced"}


@contextmanager
def _snapshot(conn):
    owns = not conn.in_transaction
    if owns:
        conn.execute("BEGIN")
    try:
        yield
    finally:
        if owns:
            conn.rollback()


def _groups(conn, targets):
    by_group = defaultdict(list)
    for gid, lens, key, fp, keeper, action in conn.execute(
        "SELECT g.id,g.lens,a.key,a.fingerprint,m.keeper,COALESCE(d.action,'')='remove' FROM grp_member m JOIN grp g ON g.id=m.grp_id "
        "JOIN asset a ON a.id=m.asset_id LEFT JOIN decision d ON d.asset_id=a.id "
        "WHERE g.lens IN ('exact','similar') ORDER BY g.id,a.key"
    ):
        by_group[gid, lens].append([key, fp, keeper, action])
    return sorted(([lens, members] for (_, lens), members in by_group.items()
                   if any(m[0] in targets for m in members)), key=lambda group: (group[0], group[1][0][0]))


def _catalog(conn, applier):
    plan = applier.plan(conn, bounded=True, allow_whole_groups=True)
    assets = {r["id"]: r for r in conn.execute(
        "SELECT a.id,a.key,a.fingerprint,d.action,d.preset FROM asset a LEFT JOIN decision d ON d.asset_id=a.id "
        "WHERE a.origin='phone'")}
    journals = {r["asset_key"]: r for r in conn.execute(
        "SELECT p.*,c.fingerprint AS copy_fp FROM replacement p LEFT JOIN asset c ON c.key=p.new_key AND c.origin='phone'")}
    manifest = {kind: {} for kind in FIELDS}
    deferred = Counter()
    for kind, field in FIELDS.items():
        eligible = []
        for row in plan[field]:
            if row.get("blocked"):
                continue
            asset = assets[row["id"]]
            key = asset["key"]
            entry = {"fingerprint": asset["fingerprint"], "action": asset["action"], "decision_preset": asset["preset"]}
            journal = journals.get(key)
            if kind == "shrink":
                size = row["out_bytes"] if row["ready"] else row["src_bytes"]
                reason = row.get("review_hold")
                if not reason and (not size or size < 0 or size > batches.BATCH_BYTES):
                    reason = "Unknown video size" if not size or size < 0 else "Video exceeds 2 GB transfer limit"
                if reason:
                    deferred[reason] += 1
                    continue
                if not row["preset"]:
                    info = dict(conn.execute("SELECT * FROM asset WHERE id=?", (row["id"],)).fetchone())
                    option = video.chosen_option(info, None)
                    if not option:
                        deferred["No eligible compression setting"] += 1
                        continue
                    row = {**row, "preset": option["key"]}
                entry.update(preset=row["preset"], source_bytes=row["src_bytes"])
                if row["ready"]:
                    job = applier._ready_job(conn, row["id"], row["preset"])
                    try:
                        st = Path(job["out_path"]).stat() if job else None
                    except FileNotFoundError:
                        st = None
                    if st is None:
                        deferred["Prepared file changed during review"] += 1
                        continue
                    entry["prepared"] = [job["out_path"], st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]
                if journal:
                    entry["prior_import"] = journal["tag"]
            elif kind == "replaced":
                if not journal or not journal["copy_fp"] or not journal["out_sha256"] or journal["new_key"] == key:
                    deferred["Replacement awaiting verification"] += 1
                    continue
                entry.update(preset=journal["preset"], tag=journal["tag"], copy=journal["new_key"],
                             sha256=journal["out_sha256"], copy_fp=journal["copy_fp"])
            manifest[kind][key] = entry
            eligible.append(row)
        plan[field] = eligible
    for token, ids in plan["whole_groups"].items():
        for aid in ids:
            manifest["remove"][assets[aid]["key"]].setdefault("whole_tokens", []).append(token)
    for entry in manifest["remove"].values():
        if "whole_tokens" in entry:
            entry["whole_tokens"].sort()
    drafts = {}
    for aid, title, tag, key, fp in conn.execute(
        "SELECT al.id,al.name,al.tag,a.key,a.fingerprint FROM album al JOIN album_item ai ON ai.album_id=al.id "
        "JOIN asset a ON a.id=ai.asset_id WHERE a.origin='phone' ORDER BY al.id,a.key"
    ):
        draft = drafts.setdefault(str(aid), {"name": title, "tag": tag, "members": {}})
        draft["members"][key] = fp
    manifest["album"] = drafts
    manifest["groups"] = _groups(conn, set().union(*(manifest[k] for k in FIELDS)))
    album_counts = {d["name"]: len(d["members"]) for d in drafts.values()}
    plan["albums"] = [{**r, "count": album_counts[r["name"]]} for r in plan["albums"] if r["name"] in album_counts]
    plan["deferred_reasons"] = dict(deferred)
    return plan, manifest, assets


def capture(conn, applier):
    with _snapshot(conn):
        plan, manifest, _ = _catalog(conn, applier)
        device = (applier.link.device if applier.link else None) or {}
        plan.update(review_token=hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
                    small_batches_only=db.get_meta(conn, "apply.mode") == "small_batches",
                    needs_phone_update=bool(device) and not batches.supported(device), mac_room=batches.room(conn, applier.ws),
                    phone_room=max(0, int(device.get("batch_room") or 0)),
                    archive={**plan["archive"], "default_on": False, "bytes_needed": 0})
        return plan, manifest


def pin_albums(conn, manifest, kinds):
    """Pin the destination before storing the approval, including across a crash before creation."""
    if "album" not in kinds:
        return
    for aid, draft in manifest["album"].items():
        if draft["tag"] is None:
            tag = "al" + uuid.uuid4().hex
            changed = conn.execute("UPDATE album SET tag=? WHERE id=? AND name=? AND tag IS NULL",
                                   (tag, int(aid), draft["name"])).rowcount
            if changed != 1:
                raise ValueError("An album changed since review.")
            draft["tag"] = tag


def _group_memberships(groups, existing):
    # A completed deletion can shrink a group. Its remaining members and their revisions must
    # still match the review. A group dissolves naturally when only its survivor remains.
    by_asset = defaultdict(list)
    for lens, members in groups:
        # A missing keeper is a changed approval, even if the new index has dissolved the group.
        current = [m for m in members if m[0] in existing or not m[3]]
        if len(current) >= 2:
            for key, *_ in current:
                by_asset[key].append([lens, current])
    return by_asset


def _approved_shrink(current, approved):
    if not approved:
        return False
    # A first attempt may have created a journal. An existing journal is pinned to its tag.
    return all(current.get(k) == v for k, v in approved.items())


def select(conn, applier, manifest, kinds, *, execution=False, excluded=()):
    """Use only approved, still-current work. A verified child copy can authorize its own source only."""
    with _snapshot(conn):
        plan, now, assets = _catalog(conn, applier)
        keys = {v["key"]: aid for aid, v in assets.items()}
        old_groups = _group_memberships(manifest["groups"], keys)
        new_groups = _group_memberships(now["groups"], keys)
        excluded = set(excluded)
        member_ids = set()
        for kind, field in FIELDS.items():
            rows = []
            for r in plan[field] if kind in kinds else ():
                key = assets[r["id"]]["key"]
                if (kind, key, 0) in excluded:
                    continue
                approved = manifest[kind].get(key)
                current = now[kind][key]
                if kind == "replaced" and not approved and "shrink" in kinds:
                    source = manifest["shrink"].get(key)
                    # Import consumes the shrink decision. A later explicit keep, lock or remove
                    # cannot authorize this transition. The coordinator also requires its own import receipt.
                    if (not source or current["fingerprint"] != source["fingerprint"]
                            or current["preset"] != source["preset"] or current["action"] is not None):
                        continue
                    if source.get("prior_import", current["tag"]) != current["tag"]:
                        continue
                elif kind == "shrink":
                    if not _approved_shrink(current, approved):
                        continue
                elif current != approved:
                    continue
                groups = new_groups.get(key, [])
                if kind == "replaced" and not approved:
                    # A byte-identical rendered replacement may acquire a group with its source.
                    # The phone independently validates this survivor's ID and digest before removal.
                    groups = [[lens, [m for m in members if m[0] != current["copy"]]] for lens, members in groups]
                    groups = [g for g in groups if len(g[1]) >= 2]
                if kind != "shrink" and groups != old_groups.get(key, []):
                    continue
                rows.append(r)
            plan[field] = rows
        for aid, draft in now["album"].items() if "album" in kinds else ():
            approved = manifest["album"].get(aid)
            if not approved or draft["name"] != approved["name"] or draft["tag"] != approved["tag"]:
                continue
            for key, fp in draft["members"].items():
                if approved["members"].get(key) == fp and ("album", key, int(aid)) not in excluded:
                    member_ids.add((int(aid), keys[key]))
        device = (applier.link.device if applier.link else None) or {}
        return batches.review(conn, applier.ws, plan, max(0, int(device.get("batch_room") or 0)),
                              execution=execution, album_members=member_ids, count_only_removals=True)
