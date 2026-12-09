"""The link to the companion app on the phone.

The phone calls the Mac, never the other way round. Every message is sealed with a key that only
the pairing code carries, so nothing readable crosses the network and nothing unpaired is answered.
The Mac asks only for reading in this build: there is no command here that changes the phone.
"""
from __future__ import annotations

import base64
import io
import json
import os
import shutil
import socket
import struct
import threading
import time
from collections import Counter, deque
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from PIL import Image, ImageOps

from . import batches, db, groups, log, media, scan, trial_hold

RENDITION_BATCH = 16
FRAMES_BATCH = 4           # clips per request for the larger frames used to look through a video offline
FRAMES_APP = (0, 4)        # the phone app version that knows how to make them
AUTO_HOLD = 2000
RELIST_AFTER = 12 * 3600  # an unchanged library is still listed again once it has been this long

# Files still to be checksummed. Two items can only be exact copies if they hold the same set of
# files at the same sizes, so only those are read, and only when one of the pair was chosen for
# reading. Matching file by file instead would pair thousands of unrelated small edit records.
TWINS = """
WITH shape AS (
    SELECT asset_id, group_concat(role || ':' || bytes, '|') AS s
    FROM (SELECT asset_id, role, bytes FROM resource ORDER BY asset_id, role, bytes) GROUP BY asset_id),
twin AS (
    SELECT s FROM shape JOIN asset a ON a.id = shape.asset_id WHERE a.origin = 'phone'
    GROUP BY s HAVING COUNT(*) > 1 AND MAX(a.wanted IS 1) = 1)
SELECT a.key, r.idx, r.bytes FROM resource r
JOIN asset a ON a.id = r.asset_id JOIN shape ON shape.asset_id = a.id
WHERE a.origin = 'phone' AND r.sha256 = ''
  AND ((r.bytes = 0 AND a.wanted = 1) OR shape.s IN (SELECT s FROM twin))
ORDER BY r.bytes"""        # more new items than this in one listing: list first, read what you choose
HASH_BATCH_BYTES = 2 << 30
SEEN_WITHIN = 45            # seconds without a call before the phone counts as away
SCRATCH_BUDGET = 10 << 30   # originals fetched for viewing or converting; oldest are dropped first
REGROUP_EVERY = 200

# An edited clip's edited version is its own file on the phone. Its size is kept on the item, so the
# two files (that one and the unedited original) can be told apart wherever the item is read.
RENDERED = ("UPDATE asset SET rendered_bytes=(SELECT r.bytes FROM resource r WHERE r.asset_id=asset.id "
            "AND r.role='full_size_video' AND r.bytes > 0 LIMIT 1) "
            "WHERE kind='video' AND origin='phone' AND rendered_bytes IS NULL")
VIEW_ROLES = {"photo": ("full_size_photo", "photo"), "video": ("full_size_video", "video"),
              "paired_video": ("full_size_paired_video", "paired_video")}
PRORES = {"apch", "apcn", "apcs", "apco", "ap4h", "ap4x"}


def lan_addresses() -> list[str]:
    out = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))  # no packet is sent; this only asks which interface would be used
        out.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    host = socket.gethostname()
    out.append(host if host.endswith(".local") else host + ".local")
    return out


# Edited videos whose record of the edit has not been read yet, largest first.
EDIT_RECORDS = ("SELECT a.id, a.key, r.idx FROM asset a JOIN resource r ON r.asset_id=a.id AND r.role='adjustment_data' "
                "WHERE a.origin='phone' AND a.kind='video' AND a.analysed=1 AND a.edited=1 AND a.edit_by IS NULL "
                "ORDER BY a.bytes DESC LIMIT 8")


def phone_video_class(subtypes: str, edited: bool, v: dict) -> str:
    codec = (v.get("codec") or "").lower()
    if edited:
        return "edited"
    if "cinematic" in subtypes:
        return "cinematic"
    if "spatial" in subtypes:
        return "spatial"
    if "slomo" in subtypes or (v.get("fps") or 0) >= 100:
        return "slomo"
    if (v.get("video_tracks") or 1) != 1:
        return "multitrack"
    if codec in PRORES:
        return "prores"
    if v.get("hdr") or codec in ("dvh1", "dvhe"):
        return "hdr"
    return "sdr" if codec in ("avc1", "hvc1", "hev1") else "unknown"


def fingerprint(rec: dict) -> str:
    """What must stay the same on the phone for an earlier review of this item to still hold."""
    return f"{rec.get('modified')}|" + ";".join(f"{r['type']}:{r.get('size') or 0}" for r in rec.get("resources", []))


class Link:
    def __init__(self, workspace: Path, port: int):
        self.ws, self.port = workspace, port
        self.lock = threading.RLock()
        self.wake = threading.Event()
        conn = db.connect(workspace)
        key = db.get_meta(conn, "link_key")
        if not key:
            key = base64.urlsafe_b64encode(os.urandom(32)).decode()
            db.set_meta(conn, "link_key", key)
        conn.execute(RENDERED)
        conn.execute("DELETE FROM grp WHERE lens NOT IN ('exact','similar')")   # groupings an earlier build made and this one has no screen for
        conn.commit()
        conn.close()
        self.key_text = key
        self.aes = AESGCM(base64.urlsafe_b64decode(key))
        self.device: dict | None = None
        self.last_seen = 0.0
        self.last_change_ping = 0.0
        self.need_manifest = False
        self.pages: list[dict] = []
        self.stage = "waiting"
        self.fetch_queue: deque[int] = deque()
        self.fetches: dict[int, dict] = {}
        self.encoding_sources = Counter()
        self.attempts: Counter = Counter()
        self.since_build = 0
        self.dirty = False
        self.log: deque[str] = deque(maxlen=20)
        self.idle_wait = 20.0
        self.batch_status = None
        self.run_progress = None
        self.batch_sources = None
        self.batch_floor = batches.GB
        self.hellos = 0          # which connection of the phone app is the live one
        self.bad_lists = 0       # listings in a row that arrived incomplete
        # Changes on the phone, driven by apply.py: commands waiting to go, those already handed over,
        # the phone's answers, and files the phone may download (a smaller video copy).
        self.apply_queue: deque[dict] = deque()
        self.apply_sent: set[str] = set()
        self.apply_connections: dict[str, int] = {}
        self.apply_results: dict[str, dict] = {}
        self.downloads: dict[str, Path] = {}
        # Items analysed by an earlier build have no larger view yet; ask the phone for it again.
        conn = db.connect(workspace)
        views = self.ws / "views"
        stale = [(r["id"],) for r in conn.execute("SELECT id, key FROM asset WHERE origin='phone' AND analysed=1")
                 if not (views / scan.preview_name(r["key"])).is_file()]
        conn.executemany("UPDATE asset SET analysed=0 WHERE id=?", stale)
        conn.commit()
        conn.close()

    # ------------------------------------------------------------ sealing
    def seal(self, header: dict, payload: bytes = b"") -> bytes:
        h = json.dumps(header).encode()
        nonce = os.urandom(12)
        return nonce + self.aes.encrypt(nonce, struct.pack(">I", len(h)) + h + payload, None)

    def open(self, raw: bytes) -> tuple[dict, bytes]:
        plain = self.aes.decrypt(raw[:12], raw[12:], None)
        n = struct.unpack(">I", plain[:4])[0]
        return json.loads(plain[4:4 + n]), plain[4 + n:]

    def pairing_uri(self) -> str:
        return f"photocleaner://pair?h={','.join(lan_addresses())}&p={self.port}&k={self.key_text}"

    @property
    def connected(self) -> bool:
        return time.time() - self.last_seen < SEEN_WITHIN

    # ------------------------------------------------------------ one call from the phone
    def handle(self, raw: bytes) -> bytes | None:
        """Answer one sealed message. Returns None for anything not sealed with the pairing key."""
        try:
            header, payload = self.open(raw)
        except (InvalidTag, ValueError, struct.error):
            return None
        if abs(time.time() - float(header.get("ts", 0))) > 600:
            return self.seal({"error": "The clocks on the phone and the Mac disagree."})
        self.last_seen = time.time()
        op = header.get("op")
        if op == "poll":
            if self.device is not None and isinstance(header.get("batch_room"), int):
                self.device["batch_room"] = header["batch_room"]
            return self.seal(self._progress_reply(self._poll()))
        conn = db.connect(self.ws)
        try:
            with self.lock:
                fn = getattr(self, f"_op_{op}", None)
                reply = fn(conn, header, payload) if fn else {"error": f"unknown op {op}"}
                conn.commit()
            if isinstance(reply, tuple):  # a reply that carries bytes as well as a header
                return self.seal(self._progress_reply(reply[0]), reply[1])
            return self.seal(self._progress_reply(reply or {"ok": True}))
        finally:
            conn.close()

    def _progress_status(self):
        run_progress = self.run_progress
        return run_progress() if run_progress else self.batch_status

    def _progress_reply(self, reply):
        status = self._progress_status()
        if status is None:
            return reply
        return {"bounded": self.batch_sources is not None, **reply, "batch_progress": {"message": status["message"], "state": status["state"],
                                            **status["progress"], **{k: status[k] for k in ("run_id", "storage_alert", "video_estimate") if k in status}}}

    def _poll(self) -> dict:
        # The phone waits up to a minute for an answer. This always answers well inside that, or the
        # phone decides the Mac is gone and starts over.
        deadline = time.monotonic() + self.idle_wait
        mine = self.hellos
        while True:
            if self.device is None:
                return {"cmd": "hello"}
            if mine != self.hellos:
                # This request is from before the phone app reconnected, so nobody is listening for
                # its answer. Handing it work would lose the work, or restart a listing half way.
                return {"cmd": "wait"}
            # Cleared before looking, never after: work queued while we look must not be slept through.
            self.wake.clear()
            began = time.monotonic()
            conn = db.connect(self.ws)
            try:
                with self.lock:
                    if mine != self.hellos:
                        return {"cmd": "wait"}
                    cmd = self._next(conn)
                    conn.commit()
            finally:
                conn.close()
            if time.monotonic() - began > 3:
                log.problem("link", "slow to decide what the phone does next",
                            seconds=round(time.monotonic() - began, 1), stage=self.stage)
            left = deadline - time.monotonic()
            if cmd or left <= 0:
                return cmd or {"cmd": "wait"}
            status = self._progress_status()
            if self.batch_sources is not None or (status and status["state"] == "waiting_storage"):
                self.wake.wait(min(1, left))
                return {"cmd": "wait"}
            self.wake.wait(left)

    @staticmethod
    def _current_choices(conn, cmd):
        tokens = cmd.pop("_whole_tokens", [])
        memberships = cmd.pop("_whole_memberships", [])
        if tokens:
            from . import scope, whole_groups
            current = {g["token"]: g for g in whole_groups.reviewed(conn) if g["confirmed"]}
            if any(t not in current for t in tokens):
                return False
            keys = {c[0] for t in tokens for c in current[t]["choices"]}
            expected = [g for g in memberships if any(m[0] in keys for m in g[1])]
            if not keys.issubset(cmd["ids"]) or scope._groups(conn, keys) != expected:
                return False
        choices = cmd.pop("_choices", {})
        preset = cmd.pop("_preset", None)
        for key, expected in choices.items():
            row = conn.execute("SELECT a.id,d.action,d.preset,r.new_key,r.out_sha256,r.state,r.preset AS saved_preset "
                               "FROM asset a LEFT JOIN decision d ON d.asset_id=a.id "
                               "LEFT JOIN replacement r ON r.asset_key=a.key AND r.src_fingerprint=a.fingerprint "
                               "WHERE a.key=? AND a.origin='phone'", (key,)).fetchone()
            if not row or trial_hold.held(conn, row["id"]):
                return False
            if expected == "replacement":
                if (row["action"] in ("keep", "protect") or row["state"] != "verified"
                        or row["new_key"] != cmd["survivors"][key] or row["out_sha256"] != cmd["digests"][key]
                        or (row["action"] == "shrink" and row["preset"] not in (None, row["saved_preset"]))):
                    return False
            elif row["action"] != expected or (expected == "shrink" and row["preset"] not in (None, preset)):
                return False
        return True

    def _next(self, conn) -> dict | None:
        if self.batch_sources is not None and not batches.supported(self.device):
            return None
        while self.fetch_queue:
            aid = self.fetch_queue.popleft()
            row = conn.execute("SELECT key FROM asset WHERE id=?", (aid,)).fetchone()
            if not row:
                self.fetches.pop(aid, None)
                continue
            self.fetches[aid].update(state="fetching")
            return {"cmd": "fetch", "id": row["key"], "idx": self.fetches[aid]["idx"],
                    **({"bounded": True} if self.batch_sources is not None else {})}
        if self.apply_queue:  # an approved change goes ahead of any further reading
            cmd = self.apply_queue.popleft()
            if not self._current_choices(conn, cmd):
                self.apply_results[cmd["step"]] = {"ok": False, "changed_before_send": True,
                                                    "error": "A reviewed choice changed before this step was sent."}
                return None
            # Commit these claims in the poll transaction before any write is handed to the phone.
            # Queued but uncollected work is safe to select after an engine restart.
            conn.executemany("INSERT OR IGNORE INTO run_attempt(run_id,kind,asset_key,album_id,batch_id) "
                             "VALUES(?,?,?,?,?)", cmd.pop("_run_attempts", ()))
            self.apply_sent.add(cmd["step"])
            self.apply_connections[cmd["step"]] = self.hellos
            if self.batch_sources is not None:
                cmd["bounded"] = True
            return cmd
        if self.batch_sources is not None:
            return None
        if self.need_manifest:
            self.stage, self.pages = "listing", []
            return {"cmd": "manifest"}
        rows = conn.execute("SELECT id, key FROM asset WHERE origin='phone' AND analysed=0 AND wanted=1 "
                            "ORDER BY bytes DESC LIMIT ?", (RENDITION_BATCH,)).fetchall()
        if rows:
            self.stage = "analysing"
            ids = []
            for r in rows:
                self.attempts[r["key"]] += 1
                if self.attempts[r["key"]] > 3:  # the phone never answered for this one; list it and move on
                    conn.execute("UPDATE asset SET analysed=1, error='The phone could not produce a preview.' "
                                 "WHERE id=?", (r["id"],))
                else:
                    ids.append(r["key"])
            return {"cmd": "renditions", "ids": ids} if ids else self._next(conn)
        items, total = [], 0
        for r in conn.execute(TWINS):
            items.append({"id": r["key"], "idx": r["idx"]})
            total += r["bytes"]
            if total > HASH_BATCH_BYTES or len(items) >= 40:
                break
        if items:
            self.stage = "checking for exact copies"
            return {"cmd": "hash", "items": items}
        if cmd := self._edits(conn):
            return cmd
        if cmd := self._frames(conn):
            return cmd
        if self.dirty or self.stage != "ready":
            groups.build(conn)
            self.dirty, self.since_build = False, 0
            log.event("link", "caught up", **self.counts(conn))
        self.stage = "ready"
        return None

    def _edits(self, conn) -> dict | None:
        """Ask for the small record of what was edited, for each video the phone lists as edited.

        About a thousand bytes each. It tells a clip the Camera cropped by itself from one you edited
        by hand, which the listing alone cannot."""
        busy = {a for a, s in self.fetches.items() if s.get("state") in ("queued", "fetching")}
        for row in conn.execute(EDIT_RECORDS).fetchall():
            if row["id"] in busy:
                continue
            self.attempts["edit:" + row["key"]] += 1
            if self.attempts["edit:" + row["key"]] > 3:  # the phone never produced it
                conn.execute("UPDATE asset SET edit_by='?', edit_ops='?' WHERE id=?", (row["id"],))
                continue
            self.stage = "reading what was edited"
            self.fetches[row["id"]] = {"state": "fetching", "idx": [row["idx"]], "received": 0, "edit": True}
            return {"cmd": "fetch", "id": row["key"], "idx": [row["idx"]]}
        return None

    def _frames(self, conn) -> dict | None:
        """Ask for larger frames from along the clips, largest clips first.

        The phone makes them from its own copy and sends only the pictures, so a video can be looked
        through on the Mac with the phone away, without the video itself ever being fetched."""
        try:
            app = tuple(int(p) for p in str((self.device or {}).get("app") or "0").split("."))
        except ValueError:
            app = (0,)
        if app < FRAMES_APP:
            return None
        rows = conn.execute("SELECT id, key FROM asset WHERE origin='phone' AND kind='video' AND analysed=1 "
                            "AND frames IS NULL ORDER BY bytes DESC LIMIT ?", (FRAMES_BATCH,)).fetchall()
        if not rows:
            return None
        if self.dirty or self.stage != "making video frames":  # everything is read: put the groups in order before this longer job
            groups.build(conn)
            self.dirty, self.since_build = False, 0
            log.event("link", "caught up", **self.counts(conn))
        self.stage = "making video frames"
        ids = []
        for r in rows:
            self.attempts["frames:" + r["key"]] += 1
            if self.attempts["frames:" + r["key"]] > 3:  # the phone never answered for this one
                conn.execute("UPDATE asset SET frames='' WHERE id=?", (r["id"],))
            else:
                ids.append(r["key"])
        return {"cmd": "frames", "ids": ids} if ids else self._frames(conn)

    # ------------------------------------------------------------ what the phone sends
    def _unchanged(self, conn, stamp) -> bool:
        """The phone's library is as it was when last listed in full, so it need not be listed again."""
        if not stamp or stamp != db.get_meta(conn, "listed_stamp"):
            return False
        return time.time() - float(db.get_meta(conn, "listed_at") or 0) < RELIST_AFTER

    def _op_hello(self, conn, header, payload):
        source = db.get_meta(conn, "source")
        if source not in (None, "phone") or conn.execute("SELECT 1 FROM asset WHERE origin='folder'").fetchone():
            return {"error": "This workspace holds a folder scan. Start the Mac app with a different workspace."}
        db.set_meta(conn, "source", "phone")
        self.device = {k: header.get(k) for k in ("name", "model", "os", "access", "free", "capacity", "app", "batch_protocol")}
        if isinstance(header.get("batch_room"), int):
            self.device["batch_room"] = header["batch_room"]
        for aid, state in self.fetches.items():
            if state.get("state") == "fetching":
                state.update(state="queued", base=0, received=0)
                if aid not in self.fetch_queue:
                    self.fetch_queue.append(aid)
        db.set_meta(conn, "device", json.dumps(self.device))
        self.need_manifest = self.need_manifest or not self._unchanged(conn, header.get("stamp"))
        self.hellos += 1
        self.bad_lists = 0
        self.pages = []
        self.attempts.clear()
        log.event("link", "phone said hello", relist=self.need_manifest,
                  **{k: self.device.get(k) for k in ("os", "access", "app", "free")})
        return {"ok": True, "mac": socket.gethostname()}

    def _op_manifest(self, conn, header, payload):
        if self.device is None:
            # The phone may resume mid-list after the Mac restarted. An error makes
            # Framekeep Link reconnect immediately and start the requested list afresh.
            self.need_manifest = True
            return {"error": "The Mac restarted. Reconnecting to refresh the library."}
        if self.batch_sources is not None:
            self.need_manifest = True
            return {"ok": True}
        self.pages += json.loads(payload)
        if header.get("last"):
            # The phone says how many items it holds. A list that arrives short must never be
            # believed: everything missing from it would be taken as deleted on the phone.
            expected = str(header.get("stamp") or "").split(":")[0]
            if expected.isdigit() and abs(len(self.pages) - int(expected)) > max(3, int(expected) // 200):
                self.bad_lists += 1
                log.problem("link", "the phone's list arrived incomplete and was ignored",
                            received=len(self.pages), expected=int(expected), attempt=self.bad_lists)
                self.log.append(f"The phone's list arrived incomplete ({len(self.pages)} of {expected}). Nothing was changed.")
                self.pages = []
                self.need_manifest = self.bad_lists < 3     # ask again, but not for ever
                return {"ok": True}
            self.bad_lists = 0
            self.need_manifest = False
            if self.device is not None:
                self.device["access"] = header.get("access", self.device.get("access"))
            self._reconcile(conn, self.pages)
            conn.execute(RENDERED)
            self.pages, self.dirty = [], True
            self._decide_wanted(conn)
            db.set_meta(conn, "listed_stamp", str(header.get("stamp") or ""))
            db.set_meta(conn, "listed_at", str(time.time()))

    def _reconcile(self, conn, records: list[dict]) -> None:
        known = {r["key"]: r for r in conn.execute("SELECT id, key, fingerprint FROM asset WHERE origin='phone'")}
        seen = set()
        for rec in records:
            if rec.get("type") not in ("image", "video"):
                continue
            key, res = rec["id"], rec.get("resources", [])
            seen.add(key)
            fp = fingerprint(rec)
            subtypes = ",".join(rec.get("subtypes", []))
            light = (int(bool(rec.get("favorite"))), json.dumps(rec.get("albums", [])), subtypes)
            if key in known and known[key]["fingerprint"] == fp:
                conn.execute("UPDATE asset SET favorite=?, albums=?, subtypes=? WHERE id=?", (*light, known[key]["id"]))
                continue
            if key in known:
                self._clear_cached_asset(conn, known[key]["id"])
            if key in known:  # changed on the phone since it was reviewed: earlier choices no longer apply
                conn.execute("DELETE FROM asset WHERE id=?", (known[key]["id"],))
            main = next((r for r in res if r["type"] in ("photo", "video")), res[0] if res else {})
            kind = "video" if rec["type"] == "video" else ("live" if "live" in rec.get("subtypes", []) else "photo")
            source = "screenshot" if "screenshot" in subtypes else \
                "screen recording" if "screen_recording" in subtypes else "library"
            cur = conn.execute(
                "INSERT INTO asset(key, fingerprint, kind, signature, bytes, taken_at, taken_src, lat, lon, width, height,"
                " duration, source, edited, name, origin, analysed, favorite, albums, subtypes) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'phone',0,?,?,?)",
                (key, fp, kind, f"unhashed:{key}", sum(r.get("size") or 0 for r in res),
                 rec.get("created") or rec.get("modified") or 0, "capture date" if rec.get("created") else "unknown",
                 rec.get("lat"), rec.get("lon"), rec.get("w"), rec.get("h"), rec.get("duration") or None, source,
                 int(bool(rec.get("edited"))), main.get("name") or key[:8], *light))
            conn.executemany(
                "INSERT INTO resource(asset_id, role, relpath, bytes, sha256, idx, filename) VALUES(?,?,?,?,'',?,?)",
                [(cur.lastrowid, r["type"], "", r.get("size") or 0, i, r.get("name")) for i, r in enumerate(res)])
        conn.executemany(  # the phone's own album ids, kept beside the titles, so a write never guesses by name
            "UPDATE asset SET album_refs=? WHERE key=? AND origin='phone'",
            [(json.dumps(rec.get("album_refs", [])), rec["id"]) for rec in records if "id" in rec])
        gone = [known[k]["id"] for k in known if k not in seen]
        for i in gone:
            self._clear_cached_asset(conn, i)
        conn.executemany("DELETE FROM asset WHERE id=?", [(i,) for i in gone])
        self.log.append(f"Library listed: {len(seen)} items, {len(gone)} no longer visible.")
        log.event("link", "library listed", items=len(seen), gone=len(gone))

    def _clear_cached_asset(self, conn, aid):
        # SQLite can reuse a deleted row ID, including when an item's revision changes.
        self.cancel_fetch(aid)
        shutil.rmtree(self.ws / "scratch" / str(aid), ignore_errors=True)
        for r in conn.execute("SELECT out_path FROM shrink_job WHERE asset_id=? AND out_path IS NOT NULL "
                              "AND out_path NOT IN (SELECT out_path FROM replacement WHERE out_path IS NOT NULL "
                              "AND state IN ('sent','ambiguous'))", (aid,)):
            path = Path(r[0])
            if path.parent == self.ws / "derived":
                path.unlink(missing_ok=True)

    def cancel_fetch(self, aid):
        with self.lock:
            if aid in self.fetch_queue:
                self.fetch_queue.remove(aid)
            self.fetches.pop(aid, None)
            for part in (self.ws / "scratch" / str(aid)).glob("*.part"):
                part.unlink(missing_ok=True)

    def _decide_wanted(self, conn) -> None:
        """Newly listed items are read straight away, unless you asked to choose, or there are a great many.

        Listing costs almost nothing. Reading means a picture of every item crossing to the Mac, so for
        a big library the listing comes first and you choose where to start."""
        policy = db.get_meta(conn, "process")
        fresh = conn.execute("SELECT COUNT(*) FROM asset WHERE origin='phone' AND wanted IS NULL AND analysed=0").fetchone()[0]
        if policy is None and fresh > AUTO_HOLD:
            policy = "chosen"
            db.set_meta(conn, "process", policy)
            self.log.append(f"{fresh} items listed. Nothing is read until you choose what to start with.")
        conn.execute("UPDATE asset SET wanted=? WHERE origin='phone' AND wanted IS NULL", (0 if policy == "chosen" else 1,))
        log.event("link", "what to read", policy=policy or "all", new=fresh)

    def want(self, conn, *, ids: list[int] | None = None, months: tuple[str, str] | None = None,
             everything: bool = False, on: bool = True) -> int:
        """Choose what is read from the phone (or, with on=False, put unread items back on hold)."""
        where, args = "origin='phone' AND analysed=0", []
        if ids is not None:
            where += f" AND id IN ({','.join('?' * len(ids))})"
            args += ids
        elif months:
            where += " AND strftime('%Y-%m', taken_at, 'unixepoch', 'localtime') BETWEEN ? AND ?"
            args += list(months)
        elif not everything:
            return 0
        n = conn.execute(f"UPDATE asset SET wanted=? WHERE {where}", (int(on), *args)).rowcount
        conn.commit()
        with self.lock:
            self.attempts.clear()
            self.dirty = True
        self.wake.set()
        log.event("link", "chosen to read" if on else "put on hold", items=n)
        return n

    def counts(self, conn) -> dict:
        r = conn.execute("SELECT COUNT(*), COALESCE(SUM(analysed),0), COALESCE(SUM(analysed=0 AND wanted=1),0), "
                         "COALESCE(SUM(analysed=0 AND COALESCE(wanted,0)=0),0) FROM asset WHERE origin='phone'").fetchone()
        return {"items": r[0], "analysed": r[1], "queued": r[2], "held": r[3]}

    def _op_rendition(self, conn, header, payload):
        row = conn.execute("SELECT * FROM asset WHERE key=? AND origin='phone'", (header.get("id"),)).fetchone()
        if not row:
            return
        update = {"analysed": 1, "error": header.get("error")}
        if header.get("error"):
            log.problem("phone", "no preview", name=row["name"], why=header.get("error"))
        name = scan.preview_name(row["key"])
        cut = int(header.get("preview_bytes") or len(payload))
        payload, strip = payload[:cut], payload[cut:]
        if strip:  # a row of frames from along the clip, for scrubbing without fetching it
            (self.ws / "strips").mkdir(parents=True, exist_ok=True)
            (self.ws / "strips" / name).write_bytes(strip)
        if payload:
            try:
                (self.ws / "views").mkdir(parents=True, exist_ok=True)
                (self.ws / "views" / name).write_bytes(payload)  # shown when reviewing; the original comes on zoom
                with Image.open(io.BytesIO(payload)) as im:
                    rgb = ImageOps.exif_transpose(im).convert("RGB")
                update["phash"], update["sharp"] = media.phash(rgb), media.sharpness(rgb)
                rgb.thumbnail((media.PREVIEW_EDGE, media.PREVIEW_EDGE))
                preview = self.ws / "previews" / name
                preview.parent.mkdir(parents=True, exist_ok=True)
                rgb.save(preview, "JPEG", quality=80)
            except Exception as exc:
                update["error"] = f"Preview could not be read: {exc}"[:200]
        elif not update["error"]:
            update["error"] = "The phone sent no preview."
        v = header.get("video")
        if v and row["kind"] == "video":
            update.update(codec=v.get("codec"), fps=v.get("fps"), bitrate=v.get("bitrate"),
                          audio_tracks=v.get("audio_tracks"),
                          video_class=phone_video_class(row["subtypes"], bool(row["edited"]), v))
            if v.get("width") and v.get("height"):
                update.update(width=v["width"], height=v["height"])
        conn.execute(f"UPDATE asset SET {', '.join(k + '=?' for k in update)} WHERE id=?", (*update.values(), row["id"]))
        self.dirty = True
        self.since_build += 1
        if self.since_build >= REGROUP_EVERY:  # a partial scan is useful straight away
            conn.commit()
            groups.build(conn)
            self.since_build = 0

    def _op_frames(self, conn, header, payload):
        row = conn.execute("SELECT id, key FROM asset WHERE key=? AND origin='phone'", (header.get("id"),)).fetchone()
        if not row:
            return
        count, across = int(header.get("count") or 0), int(header.get("cols") or 0)
        if payload and count > 0 and across > 0:
            (self.ws / "skims").mkdir(parents=True, exist_ok=True)
            (self.ws / "skims" / scan.preview_name(row["key"])).write_bytes(payload)
            conn.execute("UPDATE asset SET frames=? WHERE id=?", (f"{count}:{across}", row["id"]))
        else:  # asked once, nothing to show: not asked again
            conn.execute("UPDATE asset SET frames='' WHERE id=?", (row["id"],))

    def _op_hashes(self, conn, header, payload):
        touched = set()
        for item in header.get("results", []):
            row = conn.execute("SELECT id FROM asset WHERE key=? AND origin='phone'", (item.get("id"),)).fetchone()
            if not row:
                continue
            digest = item.get("sha256") or f"!{item.get('error') or 'unreadable'}"
            conn.execute("UPDATE resource SET sha256=?, bytes=CASE WHEN ?>0 THEN ? ELSE bytes END "
                         "WHERE asset_id=? AND idx=?", (digest, item.get("bytes") or 0, item.get("bytes") or 0,
                                                        row["id"], item.get("idx")))
            touched.add(row["id"])
        for aid in touched:
            self._resign(conn, aid)
        self.dirty = True

    def _resign(self, conn, aid: int) -> None:
        res = conn.execute("SELECT role, sha256, bytes FROM resource WHERE asset_id=?", (aid,)).fetchall()
        key = conn.execute("SELECT key FROM asset WHERE id=?", (aid,)).fetchone()["key"]
        whole = res and all(r["sha256"] and not r["sha256"].startswith("!") for r in res)
        sig = "|".join(sorted(f"{r['role']}:{r['sha256']}" for r in res)) if whole else f"unhashed:{key}"
        conn.execute("UPDATE asset SET signature=?, bytes=? WHERE id=?", (sig, sum(r["bytes"] for r in res), aid))

    def _op_chunk(self, conn, header, payload):
        row = conn.execute("SELECT id FROM asset WHERE key=? AND origin='phone'", (header.get("id"),)).fetchone()
        if not row:
            return
        aid, idx = row["id"], int(header["idx"])
        state = self.fetches.get(aid)
        if not state or state.get("state") not in ("queued", "fetching") or idx not in state["idx"]:
            return {"error": "This file is no longer requested."}
        res = conn.execute("SELECT filename,bytes,sha256 FROM resource WHERE asset_id=? AND idx=?", (aid, idx)).fetchone()
        if self.batch_sources is not None:
            end = int(header.get("offset", 0)) + len(payload)
            if (not res or res["bytes"] != self.batch_sources.get(aid) or not 0 < end <= res["bytes"]
                    or header.get("total") != res["bytes"] or bool(header.get("last")) != (end == res["bytes"])):
                return {"error": "The file no longer matches the size reserved for this batch."}
            if shutil.disk_usage(self.ws).free < self.batch_floor + len(payload):
                return {"error": "The Mac reached the free-space floor for this batch."}
        final = self._scratch_file(aid, idx, res["filename"] if res else None)
        part = final.with_name(final.name + ".part")
        part.parent.mkdir(parents=True, exist_ok=True)
        offset = int(header.get("offset", 0))
        if offset == 0:
            part.unlink(missing_ok=True)
        if (part.stat().st_size if part.exists() else 0) != offset:
            return {"error": "out of order"}
        with open(part, "ab") as f:
            f.write(payload)
        state.update(received=state.get("base", 0) + offset + len(payload), total=header.get("total"))
        if header.get("last"):
            state["base"] = state.get("base", 0) + offset + len(payload)
            digest = media.sha256_file(part)
            if digest != header.get("sha256") or (self.batch_sources is not None and res["sha256"]
                                                   and res["sha256"] != digest):
                part.unlink(missing_ok=True)
                state.update(state="failed", error="The copy did not match the phone's checksum.")
                log.problem("link", "checksum mismatch on fetch", asset=aid, idx=idx)
                return {"error": "checksum mismatch"}
            part.replace(final)
            conn.execute("UPDATE resource SET sha256=?, bytes=? WHERE asset_id=? AND idx=?",
                         (digest, final.stat().st_size, aid, idx))
            self._resign(conn, aid)

    def _op_fetched(self, conn, header, payload):
        row = conn.execute("SELECT id FROM asset WHERE key=?", (header.get("id"),)).fetchone()
        if row and row["id"] in self.fetches:
            ok = not header.get("error")
            self.fetches[row["id"]].update(state="ready" if ok else "failed", error=header.get("error"))
            got = self.fetches[row["id"]]
            if got.get("edit"):  # only its record of the edit was asked for: note what it says and keep nothing else
                del self.fetches[row["id"]]
                r = conn.execute("SELECT idx, filename FROM resource WHERE asset_id=? AND idx=?", (row["id"], got["idx"][0])).fetchone()
                path = self._scratch_file(row["id"], r["idx"], r["filename"]) if r else None
                if ok and path and path.is_file():
                    conn.execute("UPDATE asset SET edit_by=?, edit_ops=? WHERE id=?", (*media.edit_record(path), row["id"]))
                    path.unlink(missing_ok=True)
                    try:
                        path.parent.rmdir()   # nothing else of this item is on the Mac
                    except OSError:
                        pass
                return
            (log.event if ok else log.problem)("link", "original fetched" if ok else "original not fetched",
                                               asset=row["id"], bytes=got.get("received"), why=header.get("error"))

    # ------------------------------------------------------------ changes on the phone (see apply.py)
    def send_apply(self, cmd: dict) -> str:
        """Queue one approved change for the phone. Returns the step id its answer will carry."""
        step = base64.urlsafe_b64encode(os.urandom(9)).decode()
        with self.lock:
            self.apply_queue.append({"cmd": "apply", "step": step, **cmd})
        self.wake.set()
        return step

    def withdraw_apply(self, step: str) -> bool:
        """Take back a change the phone has not been handed. False means the phone already has it."""
        with self.lock:
            for cmd in list(self.apply_queue):
                if cmd["step"] == step:
                    self.apply_queue.remove(cmd)
                    return True
        return False

    def _op_applied(self, conn, header, payload):
        result = dict(header)
        if payload:
            result["data"] = json.loads(payload)
        step = str(header.get("step"))
        if step in self.apply_sent:
            self.apply_results[step] = result

    def _op_download(self, conn, header, payload):
        path = self.downloads.get(str(header.get("token")))
        if not path or not Path(path).is_file():
            return {"error": "That file is not on offer."}
        offset, size = int(header.get("offset", 0)), Path(path).stat().st_size
        with open(path, "rb") as f:
            f.seek(offset)
            block = f.read(4 << 20)
        return {"total": size, "offset": offset, "last": offset + len(block) >= size}, block

    def _op_ping(self, conn, header, payload):
        self.last_change_ping = time.monotonic()
        return {"ok": True}  # the phone is busy with a change, for example waiting for you to confirm a removal

    def _op_note(self, conn, header, payload):
        self.log.append(str(header.get("text", ""))[:200])
        log.event("phone", str(header.get("text", ""))[:500])

    # ------------------------------------------------------------ originals on request
    def _scratch_file(self, aid: int, idx: int, filename: str | None) -> Path:
        return self.ws / "scratch" / str(aid) / f"{idx}{Path(filename or '').suffix.lower()}"

    def original(self, conn, aid: int, role: str) -> Path | None:
        """The fetched copy of one of an item's files, if it is on the Mac right now."""
        for want in VIEW_ROLES.get(role, (role,)):
            r = conn.execute("SELECT idx, filename FROM resource WHERE asset_id=? AND role=?", (aid, want)).fetchone()
            if r:
                path = self._scratch_file(aid, r["idx"], r["filename"])
                return path if path.is_file() else None
        return None

    def request(self, conn, aid: int, every: bool = False, *, batch=False) -> dict:
        """Ask the phone for an item's viewable files. Safe to call repeatedly.

        With `every`, all of its files: the untouched original and the phone's record of what was
        changed as well, for looking into what an "edited" item really holds."""
        with self.lock:
            if self.batch_sources is not None and (not batch or aid not in self.batch_sources or every):
                return {"state": "failed", "error": "Original downloads are reserved for the current Apply batch."}
            wanted = []
            for role in (("video",) if self.batch_sources is not None else ("photo", "video", "paired_video")):
                for want in VIEW_ROLES[role]:
                    r = conn.execute("SELECT idx, filename FROM resource WHERE asset_id=? AND role=?",
                                     (aid, want)).fetchone()
                    if r:
                        wanted.append((r["idx"], self._scratch_file(aid, r["idx"], r["filename"])))
                        break
            if every:
                wanted = [(r["idx"], self._scratch_file(aid, r["idx"], r["filename"])) for r in conn.execute(
                    "SELECT idx, filename FROM resource WHERE asset_id=? ORDER BY idx", (aid,))]
            if not wanted:
                return {"state": "failed", "error": "No matching resource was listed on the phone."}
            if all(p.is_file() for _, p in wanted):
                os.utime(self.ws / "scratch" / str(aid))
                return {"state": "ready"}
            cur = self.fetches.get(aid)
            if cur and cur.get("state") == "ready":   # an earlier fetch that brought fewer files than are wanted now
                cur = None
            if cur and cur.get("state") in ("queued", "fetching") and self.connected:
                return {k: cur.get(k) for k in ("state", "received", "total")}
            if cur and cur.get("state") == "failed":  # report once, so asking again retries
                del self.fetches[aid]
                return {"state": "failed", "error": cur.get("error")}
            if not self.connected:
                return {"state": "offline"}
            self._evict()
            self.fetches[aid] = {"state": "queued", "idx": [i for i, p in wanted if not p.is_file()], "received": 0}
            if aid not in self.fetch_queue:
                self.fetch_queue.append(aid)
            self.wake.set()
            return {"state": "queued"}

    def scratch_bytes(self) -> int:
        return batches.file_bytes(self.ws / "scratch")

    def _evict(self) -> None:
        root = self.ws / "scratch"
        if not root.exists():
            return
        dirs = sorted((d for d in root.iterdir() if d.is_dir()), key=lambda d: d.stat().st_mtime)
        total = self.scratch_bytes()
        busy = {str(a) for a, s in self.fetches.items() if s.get("state") in ("queued", "fetching")}
        busy.update(str(a) for a in self.batch_sources or ())
        busy.update(str(a) for a in self.encoding_sources)
        for d in dirs:
            if total <= SCRATCH_BUDGET * 0.8:
                break
            if d.name in busy:
                continue
            total -= sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
            shutil.rmtree(d, ignore_errors=True)
            self.fetches.pop(int(d.name), None) if d.name.isdigit() else None

    # ------------------------------------------------------------ for the review screens
    def status(self, conn) -> dict:
        total, done = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(analysed),0) FROM asset WHERE origin='phone'").fetchone()
        device = self.device or json.loads(db.get_meta(conn, "device") or "null")
        counts = self.counts(conn)
        stage = "waiting for your choice" if self.stage == "ready" and counts["held"] and not counts["queued"] else self.stage
        return {"connected": self.connected and self.device is not None, "device": device, "stage": stage,
                "items": total, "analysed": done, "queued": counts["queued"], "held": counts["held"],
                "frames_left": conn.execute("SELECT COUNT(*) FROM asset WHERE origin='phone' AND kind='video' "
                                            "AND analysed=1 AND frames IS NULL").fetchone()[0],
                "edits_left": conn.execute(f"SELECT COUNT(*) FROM ({EDIT_RECORDS.replace(' LIMIT 8', '')})").fetchone()[0],
                "policy": db.get_meta(conn, "process") or "all", "pairing": self.pairing_uri(),
                "scratch_bytes": self.scratch_bytes(), "scratch_budget": SCRATCH_BUDGET, "log": list(self.log)}
