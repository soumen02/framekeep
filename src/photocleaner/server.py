"""Review screens, served to this Mac only."""
from __future__ import annotations

from contextlib import closing
import fcntl
import json
import re
import shutil
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import db, groups, log, media, plan, scan, trial_hold, video
from . import apply as apply_api
from .link import Link

MIME = {".mov": "video/quicktime", ".mp4": "video/mp4", ".m4v": "video/mp4", ".jpg": "image/jpeg"}


def _asset_json(conn, a: dict) -> dict:
    a = dict(a)
    a["thumb"] = f"/thumb/{a['id']}"
    a["key"] = a.get("name") or a["key"]   # the phone's own identifiers never reach the page
    a["albums"] = json.loads(a.get("albums") or "[]")
    for private in ("fingerprint", "signature", "phash", "feature_print", "album_refs"):
        a.pop(private, None)
    d = conn.execute("SELECT action, source, preset FROM decision WHERE asset_id=?", (a["id"],)).fetchone()
    a["decision"], a["decision_source"], a["preset"] = (d["action"], d["source"], d["preset"]) if d else (None,) * 3
    if a["kind"] == "video":
        a["options"] = video.options(a)
        a["why_not"] = "Not read from the phone yet. Choose Read (R) to bring it in." \
            if a.get("origin") == "phone" and not a.get("analysed") else video.why_not(a)
        suggested = video.default_option(a)
        a["suggested"] = suggested["key"] if suggested else None
        a["flag"] = video.flagged(a)   # compressible, but only on your say-so: cropped, edited, cinematic, slomo or prores
        a["tags"] = video.tags(a)      # how it was shot: Quick video, 1080p, 30 fps…
        a["jobs"] = [dict(j) for j in conn.execute(
            "SELECT id, preset, status, out_bytes, seconds, detail FROM shrink_job WHERE asset_id=?", (a["id"],))]
    return a


def _month_clause(q: dict) -> tuple[str, list]:
    """Optional ?from=YYYY-MM&to=YYYY-MM, by this Mac's local time."""
    sql, args = "", []
    if q.get("from"):
        sql += " AND strftime('%Y-%m', taken_at, 'unixepoch', 'localtime') >= ?"
        args.append(q["from"])
    if q.get("to"):
        sql += " AND strftime('%Y-%m', taken_at, 'unixepoch', 'localtime') <= ?"
        args.append(q["to"])
    return sql, args


class Handler(BaseHTTPRequestHandler):
    workspace: Path
    link: Link | None = None
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    # ------------------------------------------------------------ plumbing
    def _send(self, body: bytes, ctype: str, status: int = 200):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, status: int = 200):
        self._send(json.dumps(obj).encode(), "application/json", status)

    def _file(self, path: Path):
        if not path.is_file():
            return self._json({"error": "not found"}, 404)
        size = path.stat().st_size
        start, end = 0, size - 1
        m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), end) if m.group(2) else end
            else:
                start = max(size - int(m.group(2)), 0)
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", MIME.get(path.suffix.lower(), "application/octet-stream"))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0 and (block := f.read(min(1 << 18, left))):
                    self.wfile.write(block)
                    left -= len(block)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _root(self, conn) -> Path:
        return Path(db.get_meta(conn, "root") or "/nonexistent")

    def _original(self, conn, asset_id: int, roles: tuple[str, ...]) -> Path | None:
        origin = conn.execute("SELECT origin FROM asset WHERE id=?", (asset_id,)).fetchone()
        if origin and origin["origin"] == "phone":
            found = (self.link.original(conn, asset_id, r) for r in roles) if self.link else ()
            return next((p for p in found if p), None)
        row = conn.execute(
            f"SELECT relpath FROM resource WHERE asset_id=? AND role IN ({','.join('?' * len(roles))})",
            (asset_id, *roles)).fetchone()
        return self._root(conn) / row["relpath"] if row else None

    def _guard(self, work):
        """Run one request. Anything unexpected is written down in full and answered plainly."""
        started = time.time()
        try:
            work()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            import traceback
            log.problem("http", f"{self.command} {self.path} failed", traceback.format_exc())
            try:
                self._json({"error": "The engine hit a problem. It is in the log."}, 500)
            except Exception:
                pass
        took = time.time() - started
        if took > 1.5 and not self.path.startswith(("/media/", "/derived/")):
            log.event("http", "slow", path=self.path, seconds=round(took, 1))

    # ------------------------------------------------------------ GET
    def do_GET(self):
        self._guard(self._get)

    def do_POST(self):
        self._guard(self._post)

    def _get(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        conn = db.connect(self.workspace)
        try:
            if url.path == "/":
                return self._send(b"<!doctype html><title>Photo Cleaner</title><body style='font:16px system-ui;margin:3em'>"
                                  b"The review screens live in the Photo Cleaner app. This address only serves it data.",
                                  "text/html; charset=utf-8")
            if m := re.fullmatch(r"/(view|strip|skim)/(\d+)", url.path):
                row = conn.execute("SELECT key FROM asset WHERE id=?", (m.group(2),)).fetchone()
                if not row:
                    return self._json({"error": "not found"}, 404)
                name = scan.preview_name(row["key"])
                big = self.workspace / (m.group(1) + "s") / name
                # Folder scans keep only the small preview; it stands in for the larger view.
                return self._file(big if big.is_file() or m.group(1) != "view" else self.workspace / "previews" / name)
            if m := re.fullmatch(r"/thumb/(\d+)", url.path):
                row = conn.execute("SELECT key FROM asset WHERE id=?", (m.group(1),)).fetchone()
                return self._file(self.workspace / "previews" / scan.preview_name(row["key"])) if row \
                    else self._json({"error": "not found"}, 404)
            if m := re.fullmatch(r"/full/(\d+)", url.path):
                path = self._original(conn, int(m.group(1)), ("photo",))
                if not path or not path.is_file():
                    return self._json({"error": "original not available"}, 404)
                return self._send(media.full_jpeg(path), "image/jpeg")
            if m := re.fullmatch(r"/media/(\d+)", url.path):
                path = self._original(conn, int(m.group(1)), ("video", "paired_video"))
                return self._file(path) if path else self._json({"error": "not found"}, 404)
            if m := re.fullmatch(r"/derived/(\d+)", url.path):
                row = conn.execute("SELECT out_path FROM shrink_job WHERE id=? AND status='ready'",
                                   (m.group(1),)).fetchone()
                return self._file(Path(row["out_path"])) if row else self._json({"error": "not found"}, 404)
            if url.path.startswith("/api/apply"):  # changes on the phone: see apply.py
                return self._json(*apply_api.http_get(self.workspace, self.link, conn, url.path))
            if url.path == "/api/summary":
                return self._json(self._summary(conn))
            if url.path == "/api/plan":
                return self._json(plan.overview(conn, self.link))
            if url.path == "/api/videos":
                return self._json(self._videos(conn))
            if url.path == "/api/groups":
                return self._json(self._groups(conn, q.get("lens", "exact")))
            if url.path == "/api/tray":
                return self._json(db.tray(conn))
            if url.path == "/api/link":
                return self._json(self._link(conn))
            if url.path == "/api/items":
                return self._json(self._items(conn, q))
            if url.path == "/api/timeline":
                # By month, or (?unit=week, for a zoomed-in stretch) by the Monday each week starts on.
                week = q.get("unit") == "week"
                period, pargs = _month_clause(q)
                day = "date(taken_at, 'unixepoch', 'localtime', 'weekday 0', '-6 days')" if week else "NULL"
                return self._json([dict(r) for r in conn.execute(
                    f"SELECT strftime('%Y-%m', taken_at, 'unixepoch', 'localtime') AS month, {day} AS day, "
                    "CASE WHEN source IN ('screenshot','screen recording') THEN 'Screenshots' "
                    "     WHEN kind='video' THEN 'Videos' ELSE 'Photos' END AS kind, "
                    "COUNT(*) AS items, SUM(bytes) AS bytes, "
                    f"SUM(origin!='phone' OR analysed=1) AS processed FROM asset WHERE 1=1{period} "
                    f"GROUP BY {'2' if week else '1'}, 3 ORDER BY {'2' if week else '1'}", pargs)])
            if url.path == "/api/decisions":
                return self._json({str(r["asset_id"]): {"action": r["action"], "source": r["source"], "preset": r["preset"]}
                                   for r in conn.execute("SELECT asset_id, action, source, preset FROM decision")})
            return self._json({"error": "not found"}, 404)
        finally:
            conn.close()

    def _link(self, conn) -> dict:
        if not self.link:
            return {"enabled": False}
        import segno
        out = self.link.status(conn)
        out["enabled"] = True
        out["qr"] = segno.make(out["pairing"], error="m").svg_inline(scale=5, border=2, dark="#000", light="#fff")
        return out

    def _items(self, conn, q: dict) -> list:
        """A flat list for the grids: ?kind=video|photo, ?source=screens, ?ids=1,2, ?sort=bytes|new|old, months."""
        where, args = "WHERE 1=1", []
        if q.get("kind") == "video":
            where += " AND kind='video'"
        elif q.get("kind") == "photo":
            where += " AND kind!='video'"
        if q.get("source") == "screens":
            where += " AND source IN ('screenshot','screen recording')"
        if q.get("ids"):
            ids = [int(i) for i in q["ids"].split(",") if i.strip().isdigit()]
            where += f" AND id IN ({','.join('?' * len(ids))})"
            args += ids
        if q.get("action"):
            where += " AND id IN (SELECT asset_id FROM decision WHERE action=?)"
            args.append(q["action"])
        if q.get("flag"):  # the kinds that are compressible only on the owner's say-so; ?flag=cropped is the Camera's own crops
            where += f" AND kind='video' AND {video.CROPPED_SQL if q['flag'] == 'cropped' else video.FLAGGED_SQL}"
        if q.get("sitting") and (cond := plan.where(conn, q["sitting"])):
            where += f" AND ({cond})"
        month, margs = _month_clause(q)
        order = {"new": "taken_at DESC", "old": "taken_at"}.get(q.get("sort", ""), "bytes DESC")
        rows = conn.execute(f"SELECT * FROM asset {where}{month} ORDER BY {order} LIMIT ?",
                            (*args, *margs, int(q.get("limit", 5000)))).fetchall()
        strips = self.workspace / "strips"
        out = []
        for r in rows:
            a = _asset_json(conn, r)
            a["strip"] = a["kind"] == "video" and (strips / scan.preview_name(r["key"])).is_file()
            out.append(a)
        return out

    def _summary(self, conn) -> dict:
        kinds = [dict(r) for r in conn.execute(
            "SELECT kind, COUNT(*) AS items, SUM(bytes) AS bytes FROM asset GROUP BY kind ORDER BY bytes DESC")]
        classes = [dict(r) for r in conn.execute(
            "SELECT COALESCE(video_class, CASE WHEN origin='phone' AND analysed=0 THEN 'unread' ELSE 'unreadable' END) "
            "AS video_class, COUNT(*) AS items, SUM(bytes) AS bytes "
            "FROM asset WHERE kind='video' GROUP BY 1 ORDER BY bytes DESC")]
        est = 0
        for r in conn.execute("SELECT * FROM asset WHERE kind='video' AND video_class IN ('sdr','hdr')"):
            e = video.default_option(dict(r))
            if e:
                est += r["bytes"] - e["est_bytes"]
        exact = conn.execute(
            "SELECT COALESCE(SUM(a.bytes),0) FROM grp g JOIN grp_member m ON m.grp_id=g.id JOIN asset a ON a.id=m.asset_id "
            "WHERE g.lens='exact' AND m.keeper=0").fetchone()[0]
        shot: dict[str, list] = {}   # how the videos were shot: Quick video 1080p 30 fps, 4K 60 fps…
        for r in conn.execute("SELECT * FROM asset WHERE kind='video' AND (origin!='phone' OR analysed=1)"):
            t = video.tags(dict(r))
            label = " ".join(x for x in t if x in ("Quick video", "Cinematic", "Slo-mo", "Time-lapse", "Screen recording", "Spatial", "ProRes")
                             or x.endswith(" fps") or x in ("4K", "1080p", "720p", "4:3") or "×" in x) or "Unknown"
            row = shot.setdefault(label, [0, 0])
            row[0] += 1
            row[1] += r["bytes"]
        return {
            "shot": [{"label": k, "items": v[0], "bytes": v[1]} for k, v in sorted(shot.items(), key=lambda kv: -kv[1][1])],
            "root": db.get_meta(conn, "root"), "phone": self.link is not None,
            "processed": conn.execute("SELECT COUNT(*) FROM asset WHERE origin!='phone' OR analysed=1").fetchone()[0],
            "screenshots": conn.execute(
                "SELECT COUNT(*) FROM asset WHERE source IN ('screenshot','screen recording')").fetchone()[0],
            "kinds": kinds, "video_classes": classes,
            "total_items": sum(k["items"] for k in kinds), "total_bytes": sum(k["bytes"] for k in kinds),
            "unreadable": conn.execute("SELECT COUNT(*) FROM asset WHERE error IS NOT NULL").fetchone()[0],
            "exact_copy_bytes": exact, "shrink_estimate_bytes": est,
            "groups": {lens: conn.execute("SELECT COUNT(*) FROM grp WHERE lens=?", (lens,)).fetchone()[0]
                       for lens in ("exact", "similar")},
            "thresholds": {"same_picture_bits": groups.SAME_PICTURE_BITS, "same_moment_bits": groups.SAME_MOMENT_BITS,
                           "same_moment_seconds": groups.SAME_MOMENT_SECONDS},
        }

    def _videos(self, conn) -> list:
        return self._items(conn, {"kind": "video", "limit": 500})

    def _groups(self, conn, lens: str) -> list:
        out = []
        for g in conn.execute("SELECT * FROM grp WHERE lens=? ORDER BY id", (lens,)).fetchall():
            members = []
            for m in conn.execute(
                    "SELECT a.*, m.keeper, m.note FROM grp_member m JOIN asset a ON a.id=m.asset_id "
                    "WHERE m.grp_id=? ORDER BY m.keeper DESC, a.taken_at, a.key", (g["id"],)):
                members.append(_asset_json(conn, m))
            out.append({**dict(g), "members": members, "bytes": sum(m["bytes"] for m in members)})
        out.sort(key=lambda g: -g["bytes"])
        return out

    # ------------------------------------------------------------ POST
    def _post(self):
        # Only pages served from this address may change anything.
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).netloc != self.headers.get("Host"):
            return self._json({"error": "forbidden"}, 403)
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._json({"error": "bad request"}, 400)
        conn = db.connect(self.workspace)
        try:
            path = urlparse(self.path).path
            if path not in ("/api/original", "/api/derived"):  # those two are asked many times a second
                log.event("http", path, **{k: (len(v) if isinstance(v, list) else v) for k, v in body.items()
                                           if k != "changes"},
                          changes=[(c.get("action"), len(c.get("asset_ids", []))) for c in body.get("changes", [])] or None)
            if path == "/api/process":
                if not self.link:
                    return self._json({"error": "There is no phone in this workspace."}, 400)
                if body.get("policy") in ("all", "chosen"):
                    db.set_meta(conn, "process", body["policy"])
                    conn.commit()
                on = not body.get("hold")
                n = self.link.want(conn, ids=[int(i) for i in body["ids"]] if "ids" in body else None,
                                   months=(body["from"], body["to"]) if body.get("from") and body.get("to") else None,
                                   everything=bool(body.get("all")) or body.get("policy") == "all", on=on)
                return self._json({"ok": True, "chosen": n, **self.link.counts(conn)})
            if path.startswith("/api/apply"):
                return self._json(*apply_api.http_post(self.workspace, self.link, conn, path, body))
            if path == "/api/sitting/start":
                return self._json(plan.start(conn, self.link, str(body.get("key"))))
            if path == "/api/sitting/finish":
                return self._json(plan.finish(conn, str(body.get("key"))))
            if path == "/api/decide":
                # One request may carry several choices ("keep this one, remove the rest"): one Undo step.
                out = {"changed": [], "refused": [], "batch": None}
                for c in body.get("changes") or [body]:
                    r = db.decide(conn, [int(i) for i in c.get("asset_ids", [])], c.get("action"), c.get("preset"),
                                  out["batch"])
                    out = {"changed": out["changed"] + r["changed"], "refused": out["refused"] + r["refused"],
                           "batch": r["batch"]}
                return self._json(out)
            if path == "/api/undo":
                return self._json({"restored": db.undo(conn)})
            if path == "/api/discard":
                db.discard_all(conn)
                groups.build(conn)
                return self._json({"ok": True})
            if path == "/api/album":
                name = str(body.get("name", "")).strip()
                if not name:
                    return self._json({"error": "An album needs a name."}, 400)
                conn.execute("INSERT OR IGNORE INTO album(name) VALUES(?)", (name,))
                aid = conn.execute("SELECT id FROM album WHERE name=?", (name,)).fetchone()["id"]
                ids = [int(i) for i in body.get("asset_ids", [])]
                conn.executemany("INSERT OR IGNORE INTO album_item(album_id, asset_id) VALUES(?,?)",
                                 [(aid, i) for i in ids])
                # Filing something is a choice about it: it is kept, and counts as looked at.
                undecided = [i for i in ids if not conn.execute("SELECT 1 FROM decision WHERE asset_id=?", (i,)).fetchone()]
                if undecided:
                    db.decide(conn, undecided, "keep")
                conn.commit()
                return self._json({"ok": True})
            if path == "/api/original":
                aid = int(body["asset_id"])
                row = conn.execute("SELECT origin FROM asset WHERE id=?", (aid,)).fetchone()
                if not row:
                    return self._json({"error": "not found"}, 404)
                every = bool(body.get("every")) and row["origin"] == "phone" and self.link is not None
                state = {"state": "ready"} if row["origin"] != "phone" else \
                    self.link.request(conn, aid, every=every) if self.link else {"state": "offline"}
                if state["state"] == "ready":  # where the files are on this Mac, for the native app
                    found = {r: self._original(conn, aid, (r,)) for r in ("photo", "video", "paired_video")}
                    state["files"] = {r: str(p) for r, p in found.items() if p and p.is_file()}
                    if every:  # each of the item's files by what the phone calls it
                        state["every"] = {f"{r['idx']}:{r['role']}": str(self.link._scratch_file(aid, r["idx"], r["filename"]))
                                          for r in conn.execute("SELECT idx, role, filename FROM resource WHERE asset_id=? ORDER BY idx", (aid,))}
                return self._json(state)
            if path == "/api/shrink":
                with self.link.lock if self.link else _preview_guard:
                    return self._shrink(conn, int(body["asset_id"]), body.get("preset") or "source")
            if path == "/api/derived":
                row = conn.execute("SELECT out_path FROM shrink_job WHERE id=? AND status='ready'",
                                   (int(body["job_id"]),)).fetchone()
                return self._json({"file": row["out_path"]} if row else {"error": "not found"}, 200 if row else 404)
            if path == "/api/shrink/discard":
                with self.link.lock if self.link else _preview_guard:
                    row = conn.execute("SELECT * FROM shrink_job WHERE id=?", (int(body["job_id"]),)).fetchone()
                    if row and (row["status"] == "running" or (self.link and self.link.batch_sources is not None)
                                or _pending_import(conn, row["out_path"])):
                        return self._json({"error": "This copy is in use and must be retained."}, 409)
                    if row and row["out_path"]:
                        Path(row["out_path"]).unlink(missing_ok=True)
                    conn.execute("DELETE FROM shrink_job WHERE id=?", (int(body["job_id"]),))
                    conn.commit()
                return self._json({"ok": True})
            return self._json({"error": "not found"}, 404)
        finally:
            conn.close()

    def _shrink(self, conn, asset_id: int, preset: str):
        row = conn.execute("SELECT * FROM asset WHERE id=? AND kind='video'", (asset_id,)).fetchone()
        if self.link and self.link.batch_sources is not None:
            return self._json({"error": "A small Apply batch is using the encoder."}, 409)
        if not row:
            return self._json({"error": "not found"}, 404)
        if trial_hold.held(conn, asset_id):
            return self._json({"error": trial_hold.REASON}, 409)
        asset = dict(row)
        if preset not in {o["key"] for o in video.options(asset)}:
            return self._json({"error": video.why_not(asset) or "That option does not apply to this clip."}, 400)
        out = self.workspace / "derived" / f"{asset_id}-{preset}.mov"
        if _pending_import(conn, str(out)):
            return self._json({"error": "This copy is needed to verify an earlier import."}, 409)
        if conn.execute("SELECT 1 FROM shrink_job WHERE asset_id=? AND preset=? AND status='running'",
                        (asset_id, preset)).fetchone():
            return self._json({"ok": True})
        src = self._original(conn, asset_id, ("video",))
        if (not src or not src.is_file()) and asset["origin"] != "phone":
            return self._json({"error": "The original is not available."}, 400)
        if asset["origin"] == "phone" and not src and self.link.request(conn, asset_id)["state"] == "offline":
            return self._json({"error": "The phone is not connected, so the original cannot be fetched."}, 400)
        conn.execute(
            "INSERT INTO shrink_job(asset_id, preset, status, out_path, detail) VALUES(?,?,'running',?,NULL) "
            "ON CONFLICT(asset_id, preset) DO UPDATE SET status='running', out_bytes=NULL, detail=NULL",
            (asset_id, preset, str(out)))
        conn.commit()
        threading.Thread(target=fetch_then_shrink, args=(self.workspace, self.link, asset, src, out, preset),
                         daemon=True).start()
        return self._json({"ok": True})


_preview_guard = threading.Lock()


def _pending_import(conn, path):
    return conn.execute("SELECT 1 FROM replacement WHERE out_path=? AND state IN ('sent','ambiguous')",
                        (path,)).fetchone() is not None


def _finish(workspace: Path, asset: dict, preset: str, result: dict, produced=None, out=None) -> dict:
    with closing(db.connect(workspace)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if "fingerprint" in asset and not conn.execute(
                "SELECT 1 FROM asset WHERE id=? AND key=? AND fingerprint=?",
                (asset["id"], asset["key"], asset["fingerprint"])).fetchone():
            return {"status": "failed", "detail": "The source changed during encoding."}
        if produced is not None:
            produced.replace(out)
        conn.execute("UPDATE shrink_job SET status=?,out_bytes=?,seconds=?,detail=? "
                     "WHERE asset_id=? AND preset=? AND status='running'",
                     (result["status"], result.get("out_bytes"), result.get("seconds"), result.get("detail"),
                      asset["id"], preset))
        conn.commit()
    return result


def fetch_then_shrink(workspace: Path, link: Link | None, asset: dict, src: Path | None, out: Path, preset: str, checkpoint=None):
    """For a phone item the original is fetched first, then inspected again before any encoding."""
    if link:
        with link.lock:
            link.encoding_sources[asset["id"]] += 1
    try:
        return _fetch_then_shrink(workspace, link, asset, src, out, preset, checkpoint)
    except apply_api.Stop:
        _finish(workspace, asset, preset, {"status": "failed", "detail": "Stopped. Review again to resume."})
        raise
    except Exception as exc:
        return _finish(workspace, asset, preset, {"status": "failed", "detail": str(exc)})
    finally:
        if link:
            with link.lock:
                link.encoding_sources[asset["id"]] -= 1
                if not link.encoding_sources[asset["id"]]:
                    del link.encoding_sources[asset["id"]]


def _fetch_then_shrink(workspace, link, asset, src, out, preset, checkpoint):
    kind = video.flagged(asset)
    real = None
    if asset["origin"] == "phone":
        deadline = time.time() + 3600
        while not src:
            if checkpoint:
                checkpoint()
            conn = db.connect(workspace)
            state = link.request(conn, asset["id"], batch=checkpoint is not None)
            src = link.original(conn, asset["id"], "video")
            conn.close()
            if src:
                break
            if checkpoint and state["state"] == "offline":
                deadline = time.time() + 3600
                time.sleep(1)
                continue
            if state["state"] in ("failed", "offline") or time.time() > deadline:
                return _finish(workspace, asset, preset, {
                    "status": "failed", "detail": state.get("error") or "The original could not be fetched from the phone."})
            time.sleep(1)
    if checkpoint:
        checkpoint()
        if src.stat().st_size != asset["reserved_bytes"]:
            return _finish(workspace, asset, preset, {"status": "failed", "detail": "Source size changed since review."})
    if asset["origin"] == "phone" or kind:
        try:
            real = media.analyse_video(src, None)
        except Exception as exc:
            return _finish(workspace, asset, preset, {"status": "failed", "detail": f"Cannot be read: {exc}"})
    if kind:
        # A flagged clip, compressed on the owner's say-so. What was fetched is the file to work from
        # (the finished version, where the phone keeps one). The item keeps the kind it has in the
        # index; the file alone says how it has to be encoded, and anything unfamiliar is refused.
        asset = {**asset, "video_class": video.encode_class(real), "bitrate": real.get("bitrate"),
                 "codec": real.get("codec"), "apple_only": True}
        if preset != "asis" and not video.convertible(asset):
            return _finish(workspace, asset, preset, {
                "status": "failed", "detail": "On inspection, this file cannot be re-encoded safely ("
                + ("its colour is not a kind this version knows how to keep" if not asset["video_class"]
                   else video.NOT_CONVERTIBLE["hdr"]) + ")."
                + (" It can still be kept as it is." if video.shown_file(asset) else "")})
    elif real:
        if real["video_class"] != asset.get("video_class"):  # the file itself has the last word on what kind of video this is
            conn = db.connect(workspace)
            conn.execute("UPDATE asset SET video_class=? WHERE id=? AND key=? AND fingerprint=?",
                         (real["video_class"], asset["id"], asset["key"], asset["fingerprint"]))
            conn.commit()
            conn.close()
            asset = {**asset, "video_class": real["video_class"]}
        if not video.convertible(asset):
            return _finish(workspace, asset, preset, {
                "status": "failed", "detail": "On inspection: " + (video.why_not(asset) or "this clip is left alone.")})
    if real:
        asset = {**asset, **{k: real[k] for k in ("width", "height", "fps", "duration", "audio_tracks")}}
    return run_shrink(workspace, asset, src, out, preset, checkpoint=checkpoint)


def run_shrink(workspace: Path, asset: dict, src: Path, out: Path, preset: str, checkpoint=None) -> dict:
    with _encode_lock:  # bound hardware encodes and verification decodes together
        if checkpoint:
            checkpoint()
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out.parent, prefix=".encode-") as temp, video.interruptible(checkpoint):
            # An encoder orphaned by a crash must never write into a later attempt's file.
            output = Path(temp) / out.name
            result = video.shrink(src, output, {**asset, "bytes": src.stat().st_size}, preset)
            if checkpoint:
                checkpoint()
            result = _finish(workspace, asset, preset, result,
                             produced=output if result["status"] == "ready" else None, out=out)
    (log.event if result["status"] == "ready" else log.problem)(
        "video", f"encode {result['status']}", name=asset.get("name") or asset.get("key"), preset=preset,
        src=src.stat().st_size, out=result.get("out_bytes"), seconds=round(result.get("seconds") or 0, 1),
        why=None if result["status"] == "ready" else result.get("detail"))
    return result


_encode_lock = threading.BoundedSemaphore(2)


class AgentHandler(BaseHTTPRequestHandler):
    """The only door open to the network. It answers sealed messages from the paired phone and nothing else."""
    link: Link
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        reply = self.link.handle(self.rfile.read(length)) if self.path == "/agent" and 28 <= length <= 64 << 20 else None
        try:
            self.send_response(200 if reply else 403)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(reply or b"")))
            self.end_headers()
            self.wfile.write(reply or b"")
        except (BrokenPipeError, ConnectionResetError):
            # The phone hung up while waiting, usually because the app left the screen. It asks again when it is back.
            log.event("link", "phone hung up before the answer")
            self.close_connection = True


class ReviewServer(ThreadingHTTPServer):
    def server_close(self):
        applier = getattr(self, "applier", None)
        if applier and applier.thread and applier.thread.is_alive():
            if applier.run.snapshot:
                applier.run.closing.set()
            else:
                applier.request_cancel()
            applier.thread.join()
        if getattr(self, "agent", None):
            self.agent.shutdown()
            self.agent.server_close()
            self.agent = None
        super().server_close()
        self.workspace_lock.close()


def recover_workspace(workspace):
    conn = db.connect(workspace)
    try:
        for row in conn.execute("SELECT out_path FROM shrink_job WHERE status='running' AND out_path IS NOT NULL"):
            path = Path(row["out_path"])
            if path.parent == workspace / "derived" and not _pending_import(conn, str(path)):
                path.unlink(missing_ok=True)
        conn.execute("UPDATE shrink_job SET status='failed', out_bytes=NULL, detail='Interrupted. Run it again.' "
                     "WHERE status='running'")
        # An interrupted change can have reached Photos. Reconcile on the next connection.
        if conn.execute("SELECT 1 FROM batch WHERE state NOT IN ('done','failed','cancelled') LIMIT 1").fetchone():
            db.set_meta(conn, "listed_stamp", "")
        conn.commit()
    finally:
        conn.close()
    for part in (workspace / "scratch").glob("*/*.part"):
        part.unlink(missing_ok=True)
    for temp in (workspace / "derived").glob(".encode-*"):
        if temp.is_dir():
            shutil.rmtree(temp)


def serve(workspace: Path, port: int = 8765, link_port: int | None = None):
    """The review screens on this Mac only. With `link_port`, also a second listener for the paired phone."""
    workspace = workspace.resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    lock = (workspace / "engine.lock").open("a")
    agent = httpd = None
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Another Photo Cleaner engine is using this workspace.") from exc
        handler = type("H", (Handler,), {"workspace": workspace, "link": None})
        httpd = ReviewServer(("127.0.0.1", port), handler, bind_and_activate=False)
        httpd.workspace_lock = lock
        httpd.server_bind()
        httpd.server_activate()
        if link_port is not None:
            agent = ThreadingHTTPServer(("0.0.0.0", link_port), AgentHandler)
        recover_workspace(workspace)
        if agent:
            handler.link = Link(workspace, agent.server_address[1])
            agent.RequestHandlerClass = type("A", (AgentHandler,), {"link": handler.link})
            threading.Thread(target=agent.serve_forever, daemon=True).start()
        httpd.link, httpd.agent = handler.link, agent
        httpd.applier = apply_api.applier_for(workspace, handler.link)
        return httpd
    except BaseException:
        if agent:
            agent.server_close()
        if httpd:
            httpd.server_close()
        lock.close()
        raise
