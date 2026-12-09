"""Groupings. Each one means something different, so each is built and stored separately."""
from __future__ import annotations

import json
import time
from collections import defaultdict

import numpy as np

from . import vision

# Starting values, to be calibrated on labelled photos. Distances are bits out of 256.
SAME_PICTURE_BITS = 14      # a re-saved or resized copy, whenever it was taken
SAME_MOMENT_BITS = 72       # shots of one scene, only when taken close together
SAME_MOMENT_SECONDS = 60


def _bits(hexes: list[str]) -> np.ndarray:
    return np.frombuffer(bytes.fromhex("".join(hexes)), dtype=np.uint64).reshape(len(hexes), -1)


def _dist(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return np.bitwise_count(a[:, None, :] ^ b[None, :, :]).sum(axis=2)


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
    """Same picture, or same moment. Pieces are built strictly (every pair must pass, so chains cannot
    drift across time), then pieces of one moment are joined so that each moment is shown once."""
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

    # One moment, one group. The strict pieces above are joined wherever a photo in one and a photo in
    # another were taken close together and look alike, so a long run of shots is gone through once
    # instead of piece by piece. No piece is ever broken up, and pairs that only match across time
    # (a re-saved copy, a look-alike from another day) still need every pair to pass.
    top = {a: a for a in cluster}

    def root(a):
        while top[a] != a:
            top[a] = top[top[a]]
            a = top[a]
        return a

    for _, i, j in edges:
        # A photo with no known time is not "close in time" to anything.
        if t[i] > 0 and t[j] > 0 and abs(t[i] - t[j]) <= SAME_MOMENT_SECONDS:
            a, b = sorted((root(owner[i]), root(owner[j])))
            if a != b:
                top[b] = a
    moments = defaultdict(list)
    for a in sorted(cluster):
        moments[root(a)] += cluster[a]

    for idx in moments.values():
        if len(idx) < 2:
            continue
        idx.sort()
        members = [items[i] for i in idx]
        widest = max(int(np.bitwise_count(h[i] ^ h[j]).sum()) for i in idx for j in idx)
        span = max(t[idx]) - min(t[idx])
        same_picture = widest <= SAME_PICTURE_BITS
        tight = all(linked(i, j) for n, i in enumerate(idx) for j in idx[n + 1:])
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
        if not tight:
            # A joined run: neighbours pass, the ends need not. Said plainly, because "delete the rest"
            # then reaches photos that may not look like the one kept.
            if span <= 2 * SAME_MOMENT_SECONDS:
                title = f"{len(members)} shots of one moment"
                reason = f"A run of shots within {max(1, round(span))} s."
            else:
                title = f"{len(members)} look-alike photos"
                reason = "Look-alike shots from more than one time."
            reason += " The first and last may differ: look before deleting the rest."
        _add(conn, "similar", title, reason,
             [(a["id"], a is best, f"suggested: {why}" if a is best else None) for a in members])


def build(conn) -> dict:
    """Rebuild every grouping from the index. The same index always gives the same groups."""
    vision.backfill(conn)
    conn.execute("DELETE FROM grp")
    assets = [dict(r) for r in conn.execute("SELECT * FROM asset WHERE analysed=1 OR origin='folder' ORDER BY key")]
    extras = _exact(conn, assets)
    survivors = [a for a in assets if a["id"] not in extras]
    _similar(conn, survivors)

    # Exact copies arrive ticked for removal. Edited items, favourites and anything you already decided are left alone.
    conn.execute("DELETE FROM decision WHERE source='preticked'")
    decided = {r[0] for r in conn.execute("SELECT asset_id FROM decision")}
    edited = {a["id"] for a in assets if a["edited"] or a["favorite"]}
    conn.executemany("INSERT INTO decision(asset_id, action, source, updated_at) VALUES(?, 'remove', 'preticked', ?)",
                     [(aid, time.time()) for aid in sorted(extras - decided - edited)])
    conn.commit()
    return {lens: conn.execute("SELECT COUNT(*) FROM grp WHERE lens=?", (lens,)).fetchone()[0]
            for lens in ("exact", "similar")}
