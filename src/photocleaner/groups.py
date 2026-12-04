"""Groupings. Each one means something different, so each is built and stored separately."""
from __future__ import annotations

import datetime as dt
import json
import math
import time
from collections import defaultdict

import numpy as np

from . import vision

# Starting values, to be calibrated on labelled photos. Distances are bits out of 256.
SAME_PICTURE_BITS = 14      # a re-saved or resized copy, whenever it was taken
SAME_MOMENT_BITS = 72       # shots of one scene, only when taken close together
SAME_MOMENT_SECONDS = 60
EVENT_GAP_HOURS = 6
EVENT_GAP_KM = 50


def _bits(hexes: list[str]) -> np.ndarray:
    return np.frombuffer(bytes.fromhex("".join(hexes)), dtype=np.uint64).reshape(len(hexes), -1)


def _dist(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return np.bitwise_count(a[:, None, :] ^ b[None, :, :]).sum(axis=2)


def _km(a, b) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def _gap(hours: float) -> str:
    if hours < 48:
        return f"{hours:.0f} hours"
    return f"{hours / 24:.0f} days" if hours < 24 * 60 else f"{hours / 24 / 30.4:.0f} months"


def _add(conn, lens, title, reason, members):
    gid = conn.execute("INSERT INTO grp(lens, title, reason) VALUES(?,?,?)", (lens, title, reason)).lastrowid
    conn.executemany("INSERT INTO grp_member(grp_id, asset_id, keeper, note) VALUES(?,?,?,?)",
                     [(gid, aid, int(keep), note) for aid, keep, note in members])


def _exact(conn, assets) -> set[int]:
    """Items whose every file is byte-identical. Returns the ids that are not the survivor."""
    by_sig = defaultdict(list)
    for a in assets:
        by_sig[a["signature"]].append(a)
    protected = {r[0] for r in conn.execute("SELECT asset_id FROM decision WHERE action IN ('protect','keep')")}
    extras = set()
    for members in by_sig.values():
        if len(members) < 2:
            continue
        # The survivor is one you already chose to keep, then a favourite, then the copy in most albums,
        # then the earliest. Its albums and favourite flag are what the others' are merged into.
        members.sort(key=lambda a: (a["id"] not in protected, not a["favorite"], -len(json.loads(a["albums"])),
                                    a["taken_at"], a["key"]))
        keeper = members[0]
        why = "you chose it" if keeper["id"] in protected else "favourite" if keeper["favorite"] \
            else "in the most albums" if json.loads(keeper["albums"]) else "earliest"

        _add(conn, "exact", f"{len(members)} identical copies",
             "Every file that makes up these items is byte-identical.",
             [(a["id"], a is keeper, f"kept: {why}" if a is keeper else None) for a in members])
        extras |= {a["id"] for a in members if a is not keeper}
    return extras


def _similar(conn, assets) -> None:
    """Same picture, or same moment. Every pair in a group must pass, so chains cannot drift."""
    items = [a for a in assets if a["kind"] != "video" and (a["phash"] or a["feature_print"])]
    if len(items) < 2:
        return
    items.sort(key=lambda a: a["taken_at"])
    has_hash = np.array([bool(a["phash"]) for a in items])
    h = _bits([a["phash"] or "0" * 64 for a in items])
    t = np.array([a["taken_at"] for a in items])
    n = len(items)

    edges = []
    for start in range(0, n, 256):
        d = _dist(h[start:start + 256], h)
        dtm = np.abs(t[start:start + 256, None] - t[None, :])
        ok = (d <= SAME_PICTURE_BITS) | ((d <= SAME_MOMENT_BITS) & (dtm <= SAME_MOMENT_SECONDS))
        ok &= has_hash[start:start + 256, None] & has_hash[None, :]
        for i, j in zip(*np.nonzero(ok)):
            if start + i < j:
                edges.append((int(d[i, j]), start + int(i), int(j)))
    edges.sort()

    def hash_linked(i, j) -> bool:
        if not (has_hash[i] and has_hash[j]):
            return False
        d = int(np.bitwise_count(h[i] ^ h[j]).sum())
        return d <= SAME_PICTURE_BITS or (d <= SAME_MOMENT_BITS and abs(t[i] - t[j]) <= SAME_MOMENT_SECONDS)

    # Preserve existing hash groups first, then try Vision-only edges, nearest first.
    distances = {(i, j): d for i, j, d in vision.candidates(items) if not hash_linked(i, j)}
    edges.extend(sorted((d, i, j) for (i, j), d in distances.items()))

    def linked(i, j):
        return (min(i, j), max(i, j)) in distances or hash_linked(i, j)

    cluster = {i: [i] for i in range(n)}
    owner = list(range(n))
    for _, i, j in edges:
        a, b = owner[i], owner[j]
        if a == b or not all(linked(x, y) for x in cluster[a] for y in cluster[b]):
            continue
        cluster[a] += cluster.pop(b)
        for x in cluster[a]:
            owner[x] = a

    for idx in cluster.values():
        if len(idx) < 2:
            continue
        members = [items[i] for i in idx]
        widest = max(int(np.bitwise_count(h[i] ^ h[j]).sum()) for i in idx for j in idx)
        span = max(t[idx]) - min(t[idx])
        same_picture = widest <= SAME_PICTURE_BITS
        # Suggested keeper: most pixels, then sharpest. Shown with its reason; never ticks anything.
        best = max(members, key=lambda a: (a["favorite"], (a["width"] or 0) * (a["height"] or 0), a["sharp"] or 0))
        top_px = (best["width"] or 0) * (best["height"] or 0)
        why = "your favourite" if best["favorite"] else "highest resolution" if sum((a["width"] or 0) * (a["height"] or 0) == top_px for a in members) == 1 \
            else "sharpest at the same resolution"
        title = (
             f"{len(members)} copies of one picture" if same_picture else f"{len(members)} shots of one moment")
        reason = (
             ("Near-identical pixels" if same_picture else f"Taken within {max(1, round(span))} s and visually close")
             + f" (widest difference {widest} of 256 bits).")
        matched = [distances[i, j] for i in idx for j in idx if (i, j) in distances]
        if matched:
            title = f"{len(members)} look-alike photos"
            reason = f"Apple Vision feature prints matched (widest Vision-only distance {max(matched):.3f})."
        _add(conn, "similar", title, reason,
             [(a["id"], a is best, f"suggested: {why}" if a is best else None) for a in members])


def _events(conn, assets) -> None:
    items = sorted(assets, key=lambda a: a["taken_at"])
    if not items:
        return
    runs, run, reason = [], [items[0]], "start of library"
    for prev, cur in zip(items, items[1:]):
        gap_h = (cur["taken_at"] - prev["taken_at"]) / 3600
        far = prev["lat"] is not None and cur["lat"] is not None and \
            _km((prev["lat"], prev["lon"]), (cur["lat"], cur["lon"])) > EVENT_GAP_KM
        if gap_h > EVENT_GAP_HOURS or far:
            runs.append((run, reason))
            run = [cur]
            reason = f"more than {EVENT_GAP_KM} km from the previous item" if far and gap_h <= EVENT_GAP_HOURS \
                else f"{_gap(gap_h)} after the previous item"
        else:
            run.append(cur)
    runs.append((run, reason))
    day = lambda a: dt.datetime.fromtimestamp(a["taken_at"], dt.timezone.utc)
    for members, why in runs:
        if len(members) < 3:
            continue
        first, last = day(members[0]), day(members[-1])
        title = f"{first:%-d %b %Y}" if first.date() == last.date() else f"{first:%-d %b} to {last:%-d %b %Y}"
        _add(conn, "event", title, f"Starts {why}.", [(a["id"], False, None) for a in members])


def build(conn) -> dict:
    """Rebuild every grouping from the index. The same index always gives the same groups."""
    vision.backfill(conn)
    conn.execute("DELETE FROM grp")
    assets = [dict(r) for r in conn.execute("SELECT * FROM asset WHERE analysed=1 OR origin='folder' ORDER BY key")]
    extras = _exact(conn, assets)
    survivors = [a for a in assets if a["id"] not in extras]
    _similar(conn, survivors)
    _events(conn, survivors)

    # Exact copies arrive ticked for removal. Edited items, favourites and anything you already decided are left alone.
    conn.execute("DELETE FROM decision WHERE source='preticked'")
    decided = {r[0] for r in conn.execute("SELECT asset_id FROM decision")}
    edited = {a["id"] for a in assets if a["edited"] or a["favorite"]}
    conn.executemany("INSERT INTO decision(asset_id, action, source, updated_at) VALUES(?, 'remove', 'preticked', ?)",
                     [(aid, time.time()) for aid in sorted(extras - decided - edited)])
    conn.commit()
    return {lens: conn.execute("SELECT COUNT(*) FROM grp WHERE lens=?", (lens,)).fetchone()[0]
            for lens in ("exact", "similar", "event")}
