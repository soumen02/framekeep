"""Select and identify one reviewable batch. Logical deletions never count as reclaimed disk space."""
import hashlib
import json
import shutil
from collections import Counter
from pathlib import Path

from . import video, whole_groups

GB = 1_000_000_000
MEDIA_LIMIT = 9 * GB
BATCH_BYTES = 2 * GB
ITEM_LIMIT = 200


def supported(device):
    return bool(device and device.get("batch_protocol") == 1 and type(device.get("batch_room")) is int)


def file_bytes(folder: Path) -> int:
    total = 0
    for path in folder.rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except FileNotFoundError:  # cache eviction
            continue
    return total


def free_floor(conn):
    baseline = conn.execute("SELECT value FROM meta WHERE key='batch.mac_free_at_start'").fetchone()
    return max(GB, int(baseline[0]) - MEDIA_LIMIT) if baseline else GB


def room(conn, workspace):
    used = file_bytes(workspace / "scratch") + file_bytes(workspace / "derived")
    return max(0, min(MEDIA_LIMIT - used, shutil.disk_usage(workspace).free - free_floor(conn)))


def review(conn, workspace, plan, phone_room, *, execution=False, album_members=None, count_only_removals=False):
    """Bind displayed items, files, settings and their survivors to one database snapshot."""
    result = dict(plan)
    mac_room = room(conn, workspace)
    attempts = {(r[0], r[1], r[2]): r[3] for r in conn.execute(
        "SELECT t.kind,a.id,t.album_id,t.batch_id FROM batch_attempt t JOIN asset a ON a.key=t.asset_key")}
    remaining, reasons, stamp, identities = {}, Counter(), [], {}
    replacements = {}
    needed_room = {}
    for field in ("removals", "replaced", "shrinks"):
        eligible = [r for r in plan[field] if not r.get("blocked")]
        eligible.sort(key=lambda r: (attempts.get((field, r["id"], 0), 0), -int(r.get("bytes") or r.get("src_bytes") or 0), r["id"]))
        selected = []
        budget = BATCH_BYTES
        mac_left, phone_left = mac_room // 3, phone_room // 3
        if field == "removals" and plan.get("whole_groups"):
            by_id = {r["id"]: r for r in eligible}
            grouped = set()
            for unit in whole_groups.units(plan["whole_groups"].values()):
                grouped.update(unit)
                if unit <= by_id.keys() and len(selected) + len(unit) <= ITEM_LIMIT:
                    selected.extend(by_id[aid] for aid in sorted(unit))
            singles = [r for r in eligible if r["id"] not in grouped]
        else:
            singles = eligible
        for row in singles:
            if field == "shrinks":
                if row.get("review_hold"):
                    reasons[row["review_hold"]] += 1
                    continue
                size = row["out_bytes"] if row["ready"] else row["src_bytes"]
                if not size or size < 0:
                    reasons["Unknown video size"] += 1
                    continue
                if size > BATCH_BYTES:
                    reasons["Video exceeds 2 GB transfer limit"] += 1
                    continue
                mac_need = 0 if row["ready"] else size
                if mac_need > mac_room // 3 or size > phone_room // 3:
                    result.setdefault("storage_device", "Mac" if mac_need > mac_room // 3 else "iPhone")
                    ready = row["ready"]
                    needed_room[ready] = min(size, needed_room.get(ready, size))
                    reasons["Insufficient media headroom"] += 1
                    continue
                if len(selected) == ITEM_LIMIT or size > min(budget, phone_left) or mac_need > mac_left:
                    continue
                if not row["preset"]:
                    asset = dict(conn.execute("SELECT * FROM asset WHERE id=?", (row["id"],)).fetchone())
                    opt = video.chosen_option(asset, None)
                    if not opt:
                        reasons["No eligible compression setting"] += 1
                        continue
                    row = {**row, "preset": opt["key"]}
                mac_left -= mac_need
                phone_left -= size
            else:
                if len(selected) == ITEM_LIMIT or budget <= 0:
                    break
                # Automated runs transfer identifiers only. The item cap bounds the Photos prompt.
                size = 0 if count_only_removals else (row["bytes"] or 0)
                # In a manually approved window an unusually large original gets a review of its own.
                if selected and size > budget:
                    continue
            budget -= size
            selected.append(row)
        result[field] = selected
        remaining[field] = len(eligible) - len(selected)
        for row in selected:
            ident = conn.execute(
                "SELECT a.key,a.fingerprint,d.action,d.preset,r.new_key,r.state,r.out_sha256,r.src_fingerprint "
                "FROM asset a LEFT JOIN decision d ON d.asset_id=a.id LEFT JOIN replacement r ON r.asset_key=a.key "
                "WHERE a.id=?", (row["id"],)).fetchone()
            identities[row["id"]] = tuple(ident[:2])
            stamp.append((field, row, tuple(ident)))
            if field == "replaced":
                copy = conn.execute("SELECT id,key,fingerprint FROM asset WHERE key=? AND origin='phone'", (ident[4],)).fetchone()
                replacements[row["id"]] = (ident[4], ident[6], copy["id"] if copy else None)
                if copy:
                    identities[copy["id"]] = tuple(copy[1:])
                stamp.append(("surviving copy", tuple(copy) if copy else None))
            if field == "shrinks" and row["ready"]:
                job = conn.execute("SELECT out_path FROM shrink_job WHERE asset_id=? AND preset=? AND status='ready'",
                                   (row["id"], row["preset"])).fetchone()
                if job:
                    st = Path(job[0]).stat()
                    stamp.append(("file", job[0], st.st_ino, st.st_size, st.st_mtime_ns))

    # Memberships are independent of transfer size. Preserve the draft tag across partial filings.
    by_name = {a["name"]: a for a in plan["albums"]}
    members = [tuple(r) for r in conn.execute(
        "SELECT al.id,al.name,al.tag,a.id,a.key,a.fingerprint FROM album al JOIN album_item ai ON ai.album_id=al.id "
        "JOIN asset a ON a.id=ai.asset_id WHERE a.origin='phone' ORDER BY al.name,a.id") if r[1] in by_name]
    if album_members is not None:
        members = [r for r in members if (r[0], r[3]) in album_members]
    members.sort(key=lambda r: attempts.get(("albums", r[3], r[0]), 0))
    remaining["albums"] = max(0, len(members) - ITEM_LIMIT)
    drafts, draft_members = {}, {}
    for al, name, tag, aid, key, fp in members[:ITEM_LIMIT]:
        drafts[al] = {"id": al, "name": name, "tag": tag}
        draft_members.setdefault(al, []).append(aid)
        identities[aid] = (key, fp)
    result["albums"] = [{**by_name[d["name"]], "count": len(draft_members[al])} for al, d in drafts.items()]
    stamp.append(("albums", members[:ITEM_LIMIT]))

    target_ids = {r["id"] for k in ("removals", "replaced") for r in result[k]}
    groups = {}
    if target_ids:
        # Bind full group membership and revision; the caller may choose either deletion category alone.
        for g, lens, aid, keeper, key, fp, action in conn.execute(
                "SELECT m.grp_id,g.lens,m.asset_id,m.keeper,a.key,a.fingerprint,d.action FROM grp_member m "
                "JOIN grp g ON g.id=m.grp_id JOIN asset a ON a.id=m.asset_id LEFT JOIN decision d ON d.asset_id=a.id "
                "WHERE g.lens IN ('exact','similar') ORDER BY m.grp_id,m.keeper DESC,m.asset_id"):
            groups.setdefault((g, lens), []).append((aid, keeper, key, fp, action))
    scope_groups = [(lens, rows) for (_, lens), rows in groups.items() if any(r[0] in target_ids for r in rows)]
    # Group row IDs may change on an otherwise identical rebuild.
    scope_groups.sort()
    stamp.append(("groups", scope_groups))
    result.update(remove_bytes=sum(r["bytes"] for r in result["removals"]),
                  archive={**plan["archive"], "default_on": False, "bytes_needed": 0}, remaining=remaining,
                  deferred_reasons=dict(reasons), mac_room=mac_room, phone_room=phone_room,
                  review_token=hashlib.sha256(json.dumps(stamp, sort_keys=True).encode()).hexdigest())
    if execution:
        selected_ids = {r["id"] for r in result["removals"]}
        whole = {token: ids for token, ids in plan.get("whole_groups", {}).items() if set(ids) <= selected_ids}
        result["whole_groups"] = whole
        if whole:
            from . import scope
            whole_sets = {frozenset(ids) for ids in whole.values()}
            # Include the lens so an overlapping group retains its own survivor requirement.
            result["whole_windows"] = [(g["lens"], g["ids"]) for g in whole_groups.reviewed(conn)
                                       if g["token"] in whole and g["confirmed"]]
            keys = {identities[aid][0] for ids in whole_sets for aid in ids}
            result["whole_memberships"] = scope._groups(conn, keys)
        result["storage_requirements"] = [(0 if ready else 3 * size, 3 * size) for ready, size in needed_room.items()]
        result.update(replacements=replacements, drafts=list(drafts.values()), draft_members=draft_members, identities=identities, groups=scope_groups)
    return result
