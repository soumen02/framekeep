"""Inventory of a folder. Reads only; writes only into the workspace."""
from __future__ import annotations

import hashlib
import os
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import db, media

COLUMNS = ["kind", "signature", "bytes", "taken_at", "taken_src", "lat", "lon", "width", "height", "duration",
           "codec", "fps", "bitrate", "video_class", "audio_tracks", "camera", "source", "phash", "sharp",
           "edited", "error"]


def _bundles(root: Path) -> list[list[tuple[str, Path]]]:
    """Group files that make up one item: a Live Photo's still and motion, a RAW companion, edit data."""
    by_stem: dict[tuple[Path, str], list[Path]] = defaultdict(list)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for name in sorted(filenames):
            p = Path(dirpath) / name
            if name.startswith(".") or p.suffix.lower() not in media.IMAGE_EXT | media.VIDEO_EXT | media.SIDECAR_EXT:
                continue
            by_stem[(p.parent, p.stem.lower())].append(p)

    out = []
    for files in by_stem.values():
        ext = lambda p: p.suffix.lower()
        raws = [p for p in files if ext(p) in media.RAW_EXT]
        images = [p for p in files if ext(p) in media.IMAGE_EXT and p not in raws]
        videos = [p for p in files if ext(p) in media.VIDEO_EXT]
        sidecars = [("sidecar", p) for p in files if ext(p) in media.SIDECAR_EXT]
        if len(images) == 1 and len(videos) == 1:
            out.append([("photo", images[0]), ("paired_video", videos[0])] + [("raw", r) for r in raws] + sidecars)
            continue
        singles = [[("photo", p)] for p in images] + [[("video", p)] for p in videos]
        if images and raws:
            singles[0] += [("raw", r) for r in raws]
        else:
            singles += [[("photo", r)] for r in raws]
        if singles:
            singles[0] += sidecars
        out += singles
    return sorted(out, key=lambda b: str(b[0][1]))


def _analyse(root: Path, previews: Path, asset_key: str, bundle: list[tuple[str, Path]]) -> dict:
    main_role, main = bundle[0]
    resources = [{"role": role, "relpath": str(p.relative_to(root)), "bytes": p.stat().st_size,
                  "sha256": media.sha256_file(p)} for role, p in bundle]
    row = dict.fromkeys(COLUMNS)
    row.update(
        kind="video" if main_role == "video" else ("live" if any(r == "paired_video" for r, _ in bundle) else "photo"),
        # Role plus checksum for every file, so a Live Photo with different motion is never an "exact copy".
        signature="|".join(sorted(f"{r['role']}:{r['sha256']}" for r in resources)),
        bytes=sum(r["bytes"] for r in resources),
        edited=int(any(r == "sidecar" for r, _ in bundle)),
    )
    preview = previews / preview_name(asset_key)
    try:
        info = media.analyse_video(main, preview) if main_role == "video" else media.analyse_image(main, preview)
        row.update({k: v for k, v in info.items() if k in COLUMNS})
    except Exception as exc:  # unreadable items are still listed, with their size and checksum
        row["error"] = f"{type(exc).__name__}: {exc}"[:300]
    if row["taken_at"] is None:
        row["taken_at"], row["taken_src"] = main.stat().st_mtime, "file date"
    else:
        row["taken_src"] = "capture date"
    return {"row": row, "resources": resources, "preview": preview.name}


def scan(root: Path, workspace: Path, progress=None) -> dict:
    root, workspace = root.resolve(), workspace.resolve()
    if not root.is_dir():
        raise SystemExit(f"Not a folder: {root}")
    if workspace == root or root in workspace.parents or workspace in root.parents:
        raise SystemExit("The workspace and the scanned folder must be separate, so the input is never written to.")
    conn = db.connect(workspace)
    db.set_meta(conn, "root", str(root))
    previews = workspace / "previews"

    known = {r["key"]: r for r in conn.execute("SELECT id, key, fingerprint FROM asset")}
    todo, seen = [], set()
    for bundle in _bundles(root):
        key = str(bundle[0][1].relative_to(root))
        fp = ";".join(f"{p.relative_to(root)}:{p.stat().st_size}:{p.stat().st_mtime_ns}" for _, p in bundle)
        seen.add(key)
        if key not in known or known[key]["fingerprint"] != fp:
            todo.append((key, fp, bundle))

    done = 0
    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as pool:
        for (key, fp, _), result in zip(todo, pool.map(lambda t: _analyse(root, previews, t[0], t[2]), todo)):
            row = result["row"]
            if key in known:  # the file changed under the same name: earlier choices no longer apply
                conn.execute("DELETE FROM asset WHERE id=?", (known[key]["id"],))
            cur = conn.execute(
                f"INSERT INTO asset(key, fingerprint, {', '.join(COLUMNS)}) VALUES(?,?,{','.join('?' * len(COLUMNS))})",
                [key, fp] + [row[c] for c in COLUMNS])
            conn.executemany("INSERT INTO resource(asset_id, role, relpath, bytes, sha256) VALUES(?,?,?,?,?)",
                             [(cur.lastrowid, r["role"], r["relpath"], r["bytes"], r["sha256"])
                              for r in result["resources"]])
            done += 1
            if done % 50 == 0:
                conn.commit()
                if progress:
                    progress(done, len(todo))
    gone = [known[k]["id"] for k in known if k not in seen]
    conn.executemany("DELETE FROM asset WHERE id=?", [(i,) for i in gone])
    conn.commit()

    from . import groups
    counts = groups.build(conn)
    conn.close()
    return {"analysed": done, "unchanged": len(seen) - done, "gone": len(gone), **counts}


def preview_name(key: str) -> str:
    return f"{hashlib.sha256(key.encode()).hexdigest()[:24]}.jpg"
