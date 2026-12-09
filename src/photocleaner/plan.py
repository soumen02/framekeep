"""The plan: where the space is, what to look at first, and how far you have got.

Nobody wants to look at 23,000 things. Space is very unevenly spread, so the library is cut into
a few sittings ordered by how much each can give back. Progress is counted in bytes, per item: an
item is "looked at" once it carries any choice (keep, delete, compress, lock). Because the count
is per item, the sittings can be redrawn later (by trip, by place) without losing any progress.
"""
from __future__ import annotations

import re

from . import db, video

SCREENS = "source IN ('screenshot','screen recording')"
YEAR = "strftime('%Y', taken_at, 'unixepoch', 'localtime')"
LOOKALIKE = ("id IN (SELECT m.asset_id FROM grp_member m JOIN grp g ON g.id=m.grp_id "
             "WHERE g.lens IN ('exact','similar'))")
# A smaller copy saved by this app counts as looked at: you chose it.
SETTLED = "(d.asset_id IS NOT NULL OR a.key IN (SELECT new_key FROM replacement WHERE new_key IS NOT NULL))"


def heavy_min(conn) -> int:
    """The size from which videos, taken largest first, add up to half of all video.

    Kept once worked out, so the sitting does not shift under you as clips are removed; worked out
    again only when the library is a different size altogether (limited access widened to full)."""
    count = conn.execute(f"SELECT COUNT(*) FROM asset WHERE kind='video' AND NOT {SCREENS}").fetchone()[0]
    saved = (db.get_meta(conn, "plan.heavy") or "").split(":")
    if len(saved) == 2 and abs(int(saved[1]) - count) <= max(20, int(saved[1]) // 4):
        return int(saved[0])
    if count < 40:
        return 0  # a small library: every video is one sitting
    sizes = [r[0] for r in conn.execute(
        f"SELECT bytes FROM asset WHERE kind='video' AND NOT {SCREENS} ORDER BY bytes DESC")]
    half, run, edge = sum(sizes) / 2, 0, 0
    for edge in sizes:
        run += edge
        if run >= half:
            break
    db.set_meta(conn, "plan.heavy", f"{edge}:{count}")
    conn.commit()
    return edge


def where(conn, key: str) -> str | None:
    """Which items a sitting holds, as a condition on the asset table."""
    edge = heavy_min(conn)
    if key == "heavy":
        return f"kind='video' AND NOT {SCREENS} AND bytes >= {edge}"
    if key == "videos":
        return f"kind='video' AND NOT {SCREENS} AND bytes < {edge}"
    if key == "screens":
        return SCREENS
    if key == "lookalikes":
        return LOOKALIKE
    if m := re.fullmatch(r"year:(\d{4})", key):
        return f"{YEAR} = '{m.group(1)}'"
    return None


def likely_saving(a: dict) -> int:
    """Roughly what compressing one video would give back. Zero when it cannot or need not be compressed."""
    if a["kind"] != "video" or not a["duration"]:
        return 0
    if a["video_class"]:  # read from the phone: the real codec and bitrate are known
        e = video.default_option(a) if video.convertible(a) else None
        return max(0, int(a["bytes"] - e["est_bytes"])) if e else 0
    short = min(a["width"] or 0, a["height"] or 0)  # listed only: judge by size, length and frame size
    if not short:
        return 0
    est = video._ladder(short) * 1.3 * 1e6 / 8 * a["duration"]
    return int(a["bytes"] - est) if est < a["bytes"] * 0.8 else 0


def _stats(conn, cond: str) -> dict:
    r = conn.execute(
        f"SELECT COUNT(*) AS items, COALESCE(SUM(a.bytes),0) AS bytes, "
        f"COALESCE(SUM(a.origin='phone' AND a.analysed=0),0) AS unread, "
        f"COALESCE(SUM(a.origin='phone' AND a.analysed=0 AND a.wanted IS 1),0) AS reading, "
        f"COALESCE(SUM({SETTLED}),0) AS settled, "
        f"COALESCE(SUM(CASE WHEN {SETTLED} THEN a.bytes ELSE 0 END),0) AS settled_bytes "
        f"FROM asset a LEFT JOIN decision d ON d.asset_id=a.id WHERE {_on_a(cond)}").fetchone()
    return dict(r)


def _on_a(cond: str) -> str:
    """The conditions above are written for a bare asset table; here it is joined as `a`."""
    for col in ("kind", "source", "bytes", "taken_at", "id IN"):
        cond = re.sub(rf"(?<![\w.']){col}", f"a.{col}", cond)
    return cond


def overview(conn, link=None) -> dict:
    edge = heavy_min(conn)
    total = conn.execute("SELECT COUNT(*) AS items, COALESCE(SUM(bytes),0) AS bytes FROM asset").fetchone()
    video_bytes = conn.execute(
        f"SELECT COALESCE(SUM(bytes),0) FROM asset WHERE kind='video' AND NOT {SCREENS}").fetchone()[0]

    # Until a clip is read, nobody knows whether it is HDR, which cannot be compressed yet. So the
    # clips already read stand in for the rest: the share of them (by size) that is standard range.
    can = "'sdr','hdr'" if video.helper() else "'sdr'"
    seen = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(bytes),0) AS bytes, "
        f"COALESCE(SUM(CASE WHEN video_class IN ({can}) THEN bytes ELSE 0 END),0) AS sdr "
        "FROM asset WHERE kind='video' AND video_class IS NOT NULL").fetchone()
    standard = seen["sdr"] / seen["bytes"] if seen["n"] >= 30 and seen["bytes"] else None

    # One pass over the videos: what compressing could give back, and what is already staged.
    could = {"heavy": 0, "videos": 0}
    locked = 0  # what compressing would give back if HDR clips could be compressed too
    staged = kept = 0
    for r in conn.execute(
            "SELECT a.*, d.action, d.preset FROM asset a LEFT JOIN decision d ON d.asset_id=a.id "
            "WHERE a.kind='video' OR d.asset_id IS NOT NULL"):
        a = dict(r)
        saving = likely_saving(a)
        if a["action"] == "remove":
            staged += a["bytes"]
        elif a["action"] == "shrink":
            # What you chose for this clip, which for an edited clip is never the suggestion.
            o = video.chosen_option(a, a["preset"]) if a["video_class"] else None
            saving = max(0, int(a["bytes"] - o["est_bytes"])) if o else saving
            staged += saving
            kept += a["bytes"] - saving
        elif a["action"]:
            kept += a["bytes"]
        elif a["kind"] == "video" and a["source"] not in ("screenshot", "screen recording"):
            if not a["video_class"] and standard is not None:
                locked += saving * (1 - standard)
                saving *= standard
            could["heavy" if a["bytes"] >= edge else "videos"] += saving
    kept += conn.execute(
        "SELECT COALESCE(SUM(a.bytes),0) FROM asset a LEFT JOIN decision d ON d.asset_id=a.id "
        "WHERE d.asset_id IS NULL AND a.key IN (SELECT new_key FROM replacement WHERE new_key IS NOT NULL)").fetchone()[0]

    removed = conn.execute("SELECT COALESCE(SUM(bytes),0), COUNT(*) FROM ledger WHERE step='delete' AND event='done'").fetchone()
    copies = conn.execute("SELECT COALESCE(SUM(out_bytes),0) FROM replacement WHERE state='original_removed'").fetchone()[0]
    spare = conn.execute(
        "SELECT COALESCE(SUM(a.bytes),0) FROM grp g JOIN grp_member m ON m.grp_id=g.id JOIN asset a ON a.id=m.asset_id "
        "LEFT JOIN decision d ON d.asset_id=a.id WHERE g.lens IN ('exact','similar') AND m.keeper=0 AND d.asset_id IS NULL").fetchone()[0]

    def sitting(key, title, line, screen, saving=None, saving_note=None):
        s = _stats(conn, where(conn, key))
        return {"key": key, "title": title, "line": line, "screen": screen, "saving": saving,
                "saving_note": saving_note, **s}

    sittings = []
    heavy = _stats(conn, where(conn, "heavy"))
    if heavy["items"]:
        share = round(100 * heavy["bytes"] / video_bytes) if video_bytes else 0
        sittings.append(sitting(
            "heavy", "The heavy videos" if edge else "Videos",
            (f"{heavy['items']:,} clips hold {share}% of all your video." if edge
             else f"{heavy['items']:,} clips."),
            "videos", int(could["heavy"]), "if compressed, every clip kept"))
    sittings.append(sitting("screens", "Screenshots and screen recordings",
                            "Mostly things you needed once.", "shots", None, "small, but quick to clear"))
    look = sitting("lookalikes", "Copies and look-alikes",
                   "Exact copies and near-identical shots, found in what has been read so far.",
                   "similar", spare, "in the extra ones")
    if look["items"]:
        sittings.append(look)
    if edge:
        sittings.append(sitting("videos", "The other videos", "Shorter clips. Many, each small.",
                                "videos", int(could["videos"]), "if compressed"))
    sittings = [s for s in sittings if s["items"]]

    years = []
    for r in conn.execute(f"SELECT DISTINCT {YEAR} AS y FROM asset WHERE taken_at > 0 ORDER BY 1 DESC"):
        if r["y"]:
            years.append({"year": r["y"], **_stats(conn, where(conn, f"year:{r['y']}"))})

    settled = conn.execute(
        f"SELECT COUNT(*), COALESCE(SUM(a.bytes),0) FROM asset a LEFT JOIN decision d ON d.asset_id=a.id WHERE {SETTLED}").fetchone()
    # Clips the phone holds twice over (edited in Photos, Cinematic, adjusted slow motion), and the
    # other flagged kinds with one file (ProRes, plain slow motion): left alone until you say otherwise.
    flagged = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(a.bytes),0), COALESCE(SUM(a.bytes - a.rendered_bytes),0) FROM asset a "
        "LEFT JOIN decision d ON d.asset_id=a.id WHERE d.asset_id IS NULL AND a.kind='video' "
        f"AND a.video_class='edited' AND a.rendered_bytes > 0 AND {video.FLAGGED_SQL} AND NOT COALESCE({video.CROPPED_SQL}, 0)").fetchone()
    # The Camera's own crops, counted apart: nobody edited these, and one answer can settle all of them.
    cropped = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(a.bytes),0), COALESCE(SUM(a.bytes - a.rendered_bytes),0) FROM asset a "
        f"LEFT JOIN decision d ON d.asset_id=a.id WHERE d.asset_id IS NULL AND a.kind='video' AND {video.CROPPED_SQL}").fetchone()
    unread = conn.execute("SELECT COUNT(*) FROM asset WHERE kind='video' AND origin='phone' AND analysed=1 AND edited=1 "
                          "AND edit_by IS NULL AND id IN (SELECT asset_id FROM resource WHERE role='adjustment_data')").fetchone()[0]
    single = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(a.bytes),0) FROM asset a LEFT JOIN decision d ON d.asset_id=a.id "
        "WHERE d.asset_id IS NULL AND a.kind='video' AND NOT (a.video_class='edited' AND COALESCE(a.rendered_bytes,0) > 0) "
        f"AND {video.FLAGGED_SQL}").fetchone()
    device = (link.status(conn).get("device") if link else None) or {}
    return {
        "items": total["items"], "bytes": total["bytes"],
        "phone_free": device.get("free"), "phone_capacity": device.get("capacity"),
        "freed_bytes": max(0, removed[0] - copies), "freed_items": removed[1],
        "staged_bytes": int(staged), "kept_bytes": int(kept),
        "settled_items": settled[0], "settled_bytes": settled[1],
        "could_bytes": int(could["heavy"] + could["videos"] + spare),
        "videos_read": seen["n"], "standard_share": standard, "hdr_locked_bytes": int(locked),
        "edited_items": flagged[0], "edited_bytes": flagged[1], "edited_spare": flagged[2],
        "single_items": single[0], "single_bytes": single[1],
        "cropped_items": cropped[0], "cropped_bytes": cropped[1], "cropped_spare": cropped[2], "edits_unread": unread,
        "sittings": sittings, "years": years,
    }


def start(conn, link, key: str) -> dict:
    """Begin a sitting: whatever in it is still only listed gets read from the phone, largest first."""
    cond = where(conn, key)
    if cond is None:
        return {"error": "No such sitting."}
    ids = [r[0] for r in conn.execute(f"SELECT id FROM asset WHERE origin='phone' AND analysed=0 AND ({cond})")]
    asked = 0
    if link:
        for i in range(0, len(ids), 5000):
            asked += link.want(conn, ids=ids[i:i + 5000])
    return {"ok": True, "reading": len(ids), "asked": asked}


def finish(conn, key: str) -> dict:
    """Close a sitting: everything in it you have seen and left alone is kept. One step, and undoable."""
    cond = where(conn, key)
    if cond is None:
        return {"error": "No such sitting."}
    ids = [r[0] for r in conn.execute(
        f"SELECT id FROM asset WHERE (origin!='phone' OR analysed=1) AND ({cond}) "
        f"AND id NOT IN (SELECT asset_id FROM decision)")]
    done = db.decide(conn, ids, "keep") if ids else {"changed": []}
    left = conn.execute(f"SELECT COUNT(*) FROM asset WHERE origin='phone' AND analysed=0 AND ({cond})").fetchone()[0]
    return {"ok": True, "kept": len(done["changed"]), "unread": left}
