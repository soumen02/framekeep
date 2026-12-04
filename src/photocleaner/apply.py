"""Applying approved changes to the phone.

Nothing in here runs until you press Apply. One batch runs at a time, in this order: draft albums,
smaller video copies, then removals. The rules it keeps:

* Every target is re-read from the phone immediately before anything is sent. An item that changed
  since you reviewed it, or is no longer there, is skipped and reported, never substituted.
* Protect wins, and every exact-copy and similar-shot group keeps at least one survivor.
* With the archive on, every file that makes up an item is copied to the archive and checked
  against the phone's own checksum before that item may be removed.
* An exact copy's albums and favourite flag are added to the survivor before the copy is removed.
* Saving a smaller video and removing its original are separate approvals.
* Intent is recorded before a change is sent and the outcome after. A change whose outcome is not
  known is marked as such and is never sent again on a guess.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import threading
import time
from pathlib import Path

from . import db, groups, log, media, scan
from .link import Link, fingerprint

ARCHIVE_DEFAULT = Path.home() / "PhotoCleanerArchive"
FINISHED = ("done", "failed", "cancelled")
KINDS = ("album", "shrink", "remove", "replaced")
OLD_APP = "Cleaner Link on the phone is an older version that can only read. Install the current one, then try again."

CHANGED = "It changed on the phone after you reviewed it."
MISSING = "It is no longer in the library the Mac can see."
NO_SURVIVOR = "Every item in its group was staged for removal, and at least one must stay."
UNKNOWN = "No answer came back from the phone, so the outcome is not known. It will be checked, not repeated."
IN_BIN = "Removed items are in Recently Deleted on the phone. The space comes back when you empty it there."


class Stop(Exception):
    """Ends the batch. Steps already finished stay finished."""

    def __init__(self, state: str, message: str):
        super().__init__(message)
        self.state, self.message = state, message


class Problem(Exception):
    """One item could not be handled. The batch carries on without it."""


class Applier:
    def __init__(self, workspace: Path, link: Link | None, archive_root: Path | None = None):
        self.ws, self.link = Path(workspace), link
        self._archive_root = Path(archive_root) if archive_root else None
        self.guard = threading.Lock()
        self.cancel = threading.Event()
        self.thread: threading.Thread | None = None
        self.now: dict | None = None
        self.reread = False
        # Seconds to wait for the phone, by kind of change. A removal waits on your tap.
        self.patience = {"check": 180, "album": 180, "merge": 180, "import": 1800, "delete": 1200, "fetch": 300}
        self.unsent_patience = 30
        conn = db.connect(self.ws)
        conn.execute("UPDATE batch SET state='failed', finished_at=?, message='The Mac app closed before this batch "
                     "finished. Nothing was assumed: reconnect the phone to see what is actually there.' "
                     "WHERE state NOT IN ('done','failed','cancelled')", (time.time(),))
        conn.commit()
        conn.close()

    def archive_root(self, conn) -> Path:
        return self._archive_root or Path(db.get_meta(conn, "archive_path") or ARCHIVE_DEFAULT)

    # ------------------------------------------------------------ what would happen
    def plan(self, conn) -> dict:
        stuck_groups = conn.execute(
            "SELECT g.id, g.title FROM grp g WHERE g.lens IN ('exact','similar') AND NOT EXISTS ("
            "  SELECT 1 FROM grp_member m LEFT JOIN decision d ON d.asset_id=m.asset_id "
            "  WHERE m.grp_id=g.id AND COALESCE(d.action,'') != 'remove')").fetchall()
        blocked, stuck = [], set()
        for g in stuck_groups:
            ids = [r[0] for r in conn.execute("SELECT asset_id FROM grp_member WHERE grp_id=?", (g["id"],))]
            stuck |= set(ids)
            blocked.append({"reason": NO_SURVIVOR.replace("its group", "this group"), "group": g["title"], "ids": ids})

        copies = {r["asset_id"]: r["keeper_name"] for r in conn.execute(
            "SELECT m.asset_id, (SELECT COALESCE(k.name, k.key) FROM grp_member km JOIN asset k ON k.id=km.asset_id "
            "  WHERE km.grp_id=m.grp_id AND km.keeper=1) AS keeper_name "
            "FROM grp_member m JOIN grp g ON g.id=m.grp_id WHERE g.lens='exact' AND m.keeper=0")}
        removals = []
        for r in conn.execute(
                "SELECT a.id, COALESCE(a.name, a.key) AS key, a.kind, a.bytes, d.source FROM decision d "
                "JOIN asset a ON a.id=d.asset_id WHERE d.action='remove' AND a.origin='phone' ORDER BY a.bytes DESC"):
            reason = f"Exact copy of {copies[r['id']]}" if copies.get(r["id"]) else \
                "Exact copy" if r["source"] == "preticked" else "Your choice"
            removals.append({**dict(r), "reason": reason, "blocked": r["id"] in stuck})

        albums = [{"name": r["name"], "count": r["n"], "new": True,
                   "same_title_exists": self._title_exists(conn, r["name"])}
                  for r in conn.execute(
                      "SELECT al.name, COUNT(ai.asset_id) AS n FROM album al LEFT JOIN album_item ai "
                      "ON ai.album_id=al.id GROUP BY al.id HAVING n > 0 ORDER BY al.name")]

        shrinks = []
        for r in conn.execute(
                "SELECT a.id, COALESCE(a.name, a.key) AS key, a.key AS akey, a.bytes, d.preset FROM decision d "
                "JOIN asset a ON a.id=d.asset_id WHERE d.action='shrink' AND a.origin='phone' ORDER BY a.bytes DESC"):
            job = self._ready_job(conn, r["id"], r["preset"])
            src = conn.execute("SELECT bytes FROM resource WHERE asset_id=? AND role IN ('full_size_video','video') "
                               "ORDER BY role LIMIT 1", (r["id"],)).fetchone()
            shrinks.append({"id": r["id"], "key": r["key"], "preset": (job["preset"] if job else r["preset"]),
                            "src_bytes": (src["bytes"] if src and src["bytes"] else r["bytes"]),
                            "out_bytes": job["out_bytes"] if job else None, "ready": job is not None})

        staged = {r["id"] for r in removals}
        replaced = [dict(r) for r in conn.execute(
            "SELECT a.id, COALESCE(a.name, a.key) AS key, a.bytes, r.out_bytes FROM replacement r "
            "JOIN asset a ON a.key=r.asset_key LEFT JOIN decision d ON d.asset_id=a.id "
            "WHERE r.state='verified' AND r.src_fingerprint=a.fingerprint "
            "AND COALESCE(d.action,'') NOT IN ('protect','keep') ORDER BY a.bytes DESC")
            if r["id"] not in staged]

        root = self.archive_root(conn)
        device = (self.link.device if self.link else None) or {}
        return {
            "connected": bool(self.link and self.link.connected and self.link.device is not None),
            "removals": removals,
            "remove_bytes": sum(r["bytes"] for r in removals if not r["blocked"]),
            "albums": albums, "shrinks": shrinks, "replaced": replaced, "blocked": blocked,
            "archive": {"default_on": True, "path": str(root),
                        "bytes_needed": sum(r["bytes"] for r in removals if not r["blocked"])
                        + sum(r["bytes"] for r in replaced)},
            "phone_free": device.get("free"),
            "needs_phone_update": bool(device) and not self._can_change(device),
        }

    @staticmethod
    def _can_change(device: dict) -> bool:
        """The first build of the phone app could only read, and would never answer a change."""
        try:
            return tuple(int(x) for x in str(device.get("app") or "0").split(".")) >= (0, 2)
        except ValueError:
            return False

    @staticmethod
    def _title_exists(conn, name: str) -> bool:
        return conn.execute("SELECT 1 FROM asset, json_each(asset.album_refs) WHERE "
                            "json_extract(json_each.value, '$.title')=? LIMIT 1", (name,)).fetchone() is not None

    @staticmethod
    def _ready_job(conn, aid: int, preset: str | None):
        if preset:  # you chose this option, so no other encode stands in for it
            return conn.execute("SELECT * FROM shrink_job WHERE asset_id=? AND preset=? AND status='ready'",
                                (aid, preset)).fetchone()
        return conn.execute("SELECT * FROM shrink_job WHERE asset_id=? AND status='ready' ORDER BY out_bytes LIMIT 1",
                            (aid,)).fetchone()

    # ------------------------------------------------------------ running a batch
    def start(self, kinds: list[str], archive: bool) -> dict:
        kinds = [k for k in KINDS if k in (kinds or [])]
        with self.guard:
            if self.thread and self.thread.is_alive():
                return {"error": "A batch is already running."}
            if not kinds:
                return {"error": "Nothing was chosen to apply."}
            if not (self.link and self.link.connected and self.link.device is not None):
                return {"error": "The phone is not connected. Open Cleaner Link on the phone and try again."}
            if not self._can_change(self.link.device):
                return {"error": OLD_APP}
            conn = db.connect(self.ws)
            batch = conn.execute("INSERT INTO batch(started_at, state, kinds, archive) VALUES(?,?,?,?)",
                                 (time.time(), "sending", ",".join(kinds), int(bool(archive)))).lastrowid
            conn.commit()
            conn.close()
            self.cancel.clear()
            self.started = time.time()
            log.event("apply", f"batch {batch} started", kinds=",".join(kinds), archive=bool(archive))
            self.reread = False
            self.now = {"batch": batch, "state": "sending", "message": "Checking the items on the phone.",
                        "progress": {"done": 0, "total": 0},
                        "results": {"removed": 0, "albums": 0, "imported": 0, "archived": 0, "merged": 0, "failed": []}}
            self.thread = threading.Thread(target=self._run, args=(batch, kinds, bool(archive)), daemon=True)
            self.thread.start()
            return {"batch": batch}

    def request_cancel(self) -> dict:
        running = bool(self.thread and self.thread.is_alive())
        if running:
            self.cancel.set()
        return {"ok": True, "running": running}

    def status(self, conn) -> dict:
        history = []
        for r in conn.execute("SELECT * FROM batch ORDER BY id DESC LIMIT 5"):
            history.append({"batch": r["id"], "state": r["state"], "message": r["message"], "kinds": r["kinds"].split(","),
                            "archive": bool(r["archive"]), "started_at": r["started_at"], "finished_at": r["finished_at"],
                            "results": json.loads(r["results"] or "{}")})
        if self.now:
            return {**self.now, "history": history}
        return {"batch": None, "state": "idle", "message": "", "progress": {"done": 0, "total": 0},
                "results": {"removed": 0, "albums": 0, "imported": 0, "archived": 0, "merged": 0, "failed": []},
                "history": history}

    def wait(self, timeout: float = 60) -> dict:
        """Block until the running batch ends. For tests and scripts."""
        if self.thread:
            self.thread.join(timeout)
        return self.now or {}

    def _run(self, batch: int, kinds: list[str], archive: bool) -> None:
        conn = db.connect(self.ws)
        state, message = "done", ""
        try:
            message = self._do(conn, batch, kinds, archive)
        except Stop as stop:
            state, message = stop.state, stop.message
        except Exception as exc:  # never leave a batch looking busy
            state, message = "failed", f"Stopped by an unexpected problem: {type(exc).__name__}: {exc}"
        finally:
            try:
                conn.commit()
                conn.execute("UPDATE batch SET state=?, finished_at=?, message=?, results=? WHERE id=?",
                             (state, time.time(), message, json.dumps(self.now["results"]), batch))
                conn.commit()
            finally:
                conn.close()
            if self.reread:  # read the library again, so the Mac shows what is really on the phone
                self.link.dirty = self.link.need_manifest = True
                self.link.wake.set()
            self.now.update(state=state, message=message)
            log.event("apply", f"batch {batch} {state}", message=message,
                      **{k: v for k, v in self.now["results"].items() if k != "failed"},
                      failed=len(self.now["results"]["failed"]), seconds=round(time.time() - self.started, 1))

    # -- small helpers used by the steps
    def _set(self, state: str, message: str) -> None:
        self.now.update(state=state, message=message)
        log.event("apply", state, message=message)

    def _tick(self) -> None:
        self.now["progress"]["done"] += 1

    def _fail(self, name: str, why: str) -> None:
        self.now["results"]["failed"].append({"key": name, "why": why})
        log.problem("apply", "left as it was", name=name, why=why)

    def _log(self, conn, batch: int, step: str, event: str, asset: dict | None = None, detail: str | None = None,
             name: str | None = None) -> None:
        conn.execute("INSERT INTO ledger(batch_id, at, step, asset_key, name, bytes, event, detail) VALUES(?,?,?,?,?,?,?,?)",
                     (batch, time.time(), step, asset["key"] if asset else None,
                      name or (asset["name"] if asset else None), asset["bytes"] if asset else None, event, detail))
        conn.commit()

    def _checkpoint(self) -> None:
        if self.cancel.is_set():
            raise Stop("cancelled", "Stopped before the next step. Steps already finished stay finished.")

    def _ask(self, kind: str, cmd: dict, extra: float = 0) -> dict | None:
        """Send one change and wait for the phone's answer. None means the outcome is not known.

        A change the phone was never handed is taken back, and that is a clean failure."""
        link = self.link
        step = link.send_apply(cmd)
        started = time.time()
        while True:
            if step in link.apply_results:
                link.apply_sent.discard(step)
                return link.apply_results.pop(step)
            waited = time.time() - started
            if step not in link.apply_sent:
                if (self.cancel.is_set() or waited > self.unsent_patience) and link.withdraw_apply(step):
                    if self.cancel.is_set():
                        raise Stop("cancelled", "Stopped before the next step. Steps already finished stay finished.")
                    raise Stop("failed", "The phone stopped answering before the next change was sent. "
                                         "Nothing further was changed.")
            elif waited > self.patience[kind] + extra:
                link.apply_sent.discard(step)
                return None
            time.sleep(0.05)

    # ------------------------------------------------------------ the batch itself
    def _do(self, conn, batch: int, kinds: list[str], archive: bool) -> str:
        plan = self.plan(conn)
        row = lambda aid: self._asset(conn, aid)
        removal_ids = [r["id"] for r in plan["removals"] if not r["blocked"]] if "remove" in kinds else []
        replaced_ids = [r["id"] for r in plan["replaced"]] if "replaced" in kinds else []
        if "shrink" in kinds and any(not s["ready"] for s in plan["shrinks"]):
            self._encode_missing(conn, [s for s in plan["shrinks"] if not s["ready"]])
            plan = self.plan(conn)
        shrinks = [s for s in plan["shrinks"] if s["ready"]] if "shrink" in kinds else []
        drafts = conn.execute("SELECT * FROM album ORDER BY name").fetchall() if "album" in kinds else []
        if "remove" in kinds:
            for r in plan["removals"]:
                if r["blocked"]:
                    self._fail(r["key"], NO_SURVIVOR)

        # Who else is involved: the survivors that inherit from exact copies, and the saved smaller copies.
        heirs = self._heirs(conn, set(removal_ids) | set(replaced_ids))
        album_members = {d["id"]: [r[0] for r in conn.execute("SELECT asset_id FROM album_item WHERE album_id=?",
                                                              (d["id"],))] for d in drafts}
        involved = set(removal_ids) | set(replaced_ids) | {s["id"] for s in shrinks} | set(heirs.values())
        for ids in album_members.values():
            involved |= set(ids)
        assets = {aid: a for aid in involved if (a := row(aid))}
        copies_of = {}  # original asset id -> key of its saved smaller copy
        for aid in replaced_ids:
            if aid in assets:
                r = conn.execute("SELECT new_key FROM replacement WHERE asset_key=?", (assets[aid]["key"],)).fetchone()
                copies_of[aid] = r["new_key"] if r else None
        removals = len(removal_ids) + len(replaced_ids)
        self.now["progress"]["total"] = 1 + len(drafts) + len(shrinks) + removals * (2 if archive else 1)
        if not involved and not drafts:
            return "There was nothing to apply."

        fresh = self._preflight(conn, batch, assets, [k for k in copies_of.values() if k])
        self._tick()
        usable = lambda aid: aid in assets and assets[aid]["key"] in fresh

        if drafts:
            self._albums(conn, batch, drafts, album_members, assets, usable, set(removal_ids) | set(replaced_ids))
        if shrinks:
            self._imports(conn, batch, shrinks, assets, fresh, usable)
        if removals:
            return self._removals(conn, batch, archive, removal_ids, replaced_ids, copies_of, heirs, assets, fresh, usable)
        return "Finished."

    def _encode_missing(self, conn, todo: list[dict]) -> None:
        """Make the smaller copy for each staged video that has none yet. On this Mac, one at a time."""
        from . import server, video
        for n, s in enumerate(todo, 1):
            self._checkpoint()
            self._set("encoding", f"Making smaller copies on this Mac ({n} of {len(todo)}): {s['key']}. "
                                  "The original is fetched from the phone first.")
            a = dict(conn.execute("SELECT * FROM asset WHERE id=?", (s["id"],)).fetchone())
            opts = video.options(a)
            preset = s["preset"] or (video.default_option(a) or {}).get("key") or (opts[0]["key"] if opts else None)
            if not preset or preset not in {o["key"] for o in opts}:
                self._fail(s["key"], video.why_not(a) or "That compression setting does not apply to this clip.")
                continue
            out = self.ws / "derived" / f"{a['id']}-{preset}.mov"
            conn.execute("INSERT INTO shrink_job(asset_id, preset, status, out_path, detail) VALUES(?,?,'running',?,NULL) "
                         "ON CONFLICT(asset_id, preset) DO UPDATE SET status='running', out_bytes=NULL, detail=NULL",
                         (a["id"], preset, str(out)))
            conn.commit()
            result = server.fetch_then_shrink(self.ws, self.link, a, self.link.original(conn, a["id"], "video"), out, preset)
            if result.get("status") != "ready":
                self._fail(s["key"], f"No smaller copy could be made: {result.get('detail') or result.get('status')}")

    def _asset(self, conn, aid: int) -> dict | None:
        r = conn.execute("SELECT * FROM asset WHERE id=? AND origin='phone'", (aid,)).fetchone()
        if not r:
            return None
        a = dict(r)
        a["name"] = a["name"] or a["key"][:8]
        return a

    def _heirs(self, conn, targets: set[int]) -> dict[int, int]:
        """For each exact copy being removed: the copy that stays and inherits its albums and favourite."""
        out = {}
        for g in conn.execute("SELECT id FROM grp WHERE lens='exact'").fetchall():
            members = conn.execute("SELECT asset_id, keeper FROM grp_member WHERE grp_id=? ORDER BY keeper DESC, asset_id",
                                   (g["id"],)).fetchall()
            staying = [m["asset_id"] for m in members if m["asset_id"] not in targets]
            if staying:
                for m in members:
                    if m["asset_id"] in targets:
                        out[m["asset_id"]] = staying[0]
        return out

    def _preflight(self, conn, batch: int, assets: dict[int, dict], extra_keys: list[str]) -> dict[str, dict]:
        """Re-read every target from the phone. Returns the fresh records of those still as reviewed."""
        self._checkpoint()
        keys = [a["key"] for a in assets.values()] + extra_keys
        answer = self._ask("check", {"op": "check", "ids": keys})
        if answer is None or not answer.get("ok"):
            raise Stop("failed", "The phone could not confirm the current state of the items, so nothing was changed"
                       + (f": {answer.get('error')}" if answer and answer.get("error") else "."))
        records = {r["id"]: r for r in answer.get("data") or []}
        fresh = {}
        for a in assets.values():
            rec = records.get(a["key"])
            why = MISSING if rec is None else CHANGED if fingerprint(rec) != a["fingerprint"] else None
            if why:
                self._fail(a["name"], why)
                self._log(conn, batch, "check", "skipped", a, why)
            else:
                fresh[a["key"]] = rec
        for key in extra_keys:
            if key in records:
                fresh[key] = records[key]
        return fresh

    # -- draft albums
    def _albums(self, conn, batch, drafts, members, assets, usable, leaving: set[int]) -> None:
        self._set("sending", "Creating albums on the phone.")
        for d in drafts:
            self._checkpoint()
            if not members[d["id"]]:
                continue  # a running album with nothing new filed since last time
            filing = [a for a in members[d["id"]] if usable(a) and a not in leaving]
            ids = [assets[a]["key"] for a in filing]
            if not ids:
                self._fail(d["name"], "None of its items can be filed right now.")
                self._tick()
                continue
            tag = d["tag"]
            if not tag:
                tag = "al" + base64.urlsafe_b64encode(os.urandom(6)).decode()
                conn.execute("UPDATE album SET tag=? WHERE id=?", (tag, d["id"]))
            self._log(conn, batch, "album", "intent", name=d["name"], detail=f"{len(ids)} items, tag {tag}")
            answer = self._ask("album", {"op": "album", "name": d["name"], "ids": ids, "tag": tag})
            if answer is None:
                self._fail(d["name"], UNKNOWN)
                self._log(conn, batch, "album", "ambiguous", name=d["name"])
            elif not answer.get("ok"):
                self._fail(d["name"], f"The phone could not create the album: {answer.get('error')}")
                self._log(conn, batch, "album", "failed", name=d["name"], detail=answer.get("error"))
            else:
                # The album stays, with its tag: it is a running album, and whatever is filed in it
                # later goes into the same album on the phone. Only what was just filed is cleared.
                conn.executemany("DELETE FROM album_item WHERE album_id=? AND asset_id=?", [(d["id"], a) for a in filing])
                self.now["results"]["albums"] += 1
                if (answer.get("added") or 0) < len(ids):
                    self._fail(d["name"], f"The album was created, but with {answer.get('added') or 0} of {len(ids)} items.")
                self._log(conn, batch, "album", "done", name=d["name"], detail=f"{answer.get('added')} items added")
            self._tick()

    # -- smaller video copies
    def _imports(self, conn, batch, shrinks, assets, fresh, usable) -> None:
        self._set("sending", "Saving smaller copies to the phone.")
        for s in shrinks:
            self._checkpoint()
            if not usable(s["id"]):
                self._tick()
                continue
            a = assets[s["id"]]
            try:
                self._import_one(conn, batch, a, fresh[a["key"]], s)
            except Problem as p:
                self._fail(a["name"], str(p))
            self._tick()

    def _import_one(self, conn, batch, a, rec, s) -> None:
        job = self._ready_job(conn, a["id"], s["preset"])
        prior = conn.execute("SELECT * FROM replacement WHERE asset_key=?", (a["key"],)).fetchone()
        if prior and prior["state"] in ("verified", "original_removed"):
            raise Problem("A smaller copy of this video has already been saved.")
        if prior:  # an earlier attempt whose outcome was not known: the same tag lets the phone find its copy
            tag, out = prior["tag"], Path(prior["out_path"])
        else:
            tag, out = "pc" + base64.b32encode(os.urandom(5)).decode().lower(), Path(job["out_path"])
        if not out.is_file():
            raise Problem("The smaller copy is no longer on this Mac. Make it again.")
        try:
            want = media.analyse_video(out, None)
        except Exception as exc:
            raise Problem(f"The smaller copy cannot be read: {exc}")
        digest = media.sha256_file(out)
        if prior and prior["out_sha256"] != digest:
            raise Problem("The smaller copy on this Mac changed after an earlier attempt to save it. "
                          "Check the phone for a copy before trying again.")
        if not prior:
            conn.execute(
                "INSERT INTO replacement(asset_key, tag, preset, out_path, out_bytes, out_sha256, src_bytes, "
                "src_fingerprint, state, created_at) VALUES(?,?,?,?,?,?,?,?,'sent',?)",
                (a["key"], tag, job["preset"], str(out), out.stat().st_size, digest, s["src_bytes"],
                 a["fingerprint"], time.time()))
        self._log(conn, batch, "import", "intent", a, f"tag {tag}, {out.stat().st_size} bytes")
        stem = Path(a["name"]).stem or "video"
        self.link.downloads[tag] = out
        try:
            answer = self._ask("import", {
                "op": "import_video", "tag": tag, "original": a["key"], "token": tag, "total": out.stat().st_size,
                "sha256": digest, "name": f"{stem}-{tag}{out.suffix or '.mov'}", "expect_modified": rec.get("modified")},
                extra=out.stat().st_size / 2e6)  # a long transfer gets longer to finish
        finally:
            self.link.downloads.pop(tag, None)
        if answer is None:
            conn.execute("UPDATE replacement SET state='ambiguous', detail=? WHERE asset_key=?", (UNKNOWN, a["key"]))
            self._log(conn, batch, "import", "ambiguous", a)
            raise Problem(UNKNOWN)
        if not answer.get("ok"):
            why = answer.get("error") or "unknown problem"
            if answer.get("ambiguous"):
                conn.execute("UPDATE replacement SET state='ambiguous', detail=? WHERE asset_key=?", (why, a["key"]))
                self._log(conn, batch, "import", "ambiguous", a, why)
            else:  # the phone says nothing was written, so a later attempt starts clean
                conn.execute("DELETE FROM replacement WHERE asset_key=?", (a["key"],))
                self._log(conn, batch, "import", "failed", a, why)
            raise Problem(f"The phone could not save the copy: {why}")

        new = answer.get("new") or {}
        faults = []
        if rec.get("created") is not None and abs((new.get("created") or 0) - rec["created"]) > 1:
            faults.append("its capture date differs from the original's")
        if abs((new.get("duration") or 0) - want["duration"]) > 0.1:
            faults.append(f"its length is {new.get('duration')} s, expected {want['duration']:.2f} s")
        if sorted((new.get("w") or 0, new.get("h") or 0)) != sorted((want["width"], want["height"])):
            faults.append(f"its size is {new.get('w')}x{new.get('h')}, expected {want['width']}x{want['height']}")
        if not new.get("playable"):
            faults.append("the phone could not open it for playback")
        if new.get("audio_tracks") is not None and new["audio_tracks"] != (want.get("audio_tracks") or 0):
            faults.append(f"it has {new['audio_tracks']} sound tracks, expected {want.get('audio_tracks') or 0}")
        if not new.get("id"):
            faults.append("the phone did not say which item it is")
        if faults:
            why = "The copy was saved but did not pass the check (" + "; ".join(faults) + "). The original was left alone."
            conn.execute("UPDATE replacement SET state='ambiguous', new_key=?, detail=? WHERE asset_key=?",
                         (new.get("id"), why, a["key"]))
            self._log(conn, batch, "import", "failed", a, why)
            raise Problem(why)
        notes = []
        if answer.get("albums_failed"):
            notes.append(f"could not be added to: {', '.join(answer['albums_failed'])}")
        conn.execute("UPDATE replacement SET state='verified', new_key=?, detail=? WHERE asset_key=?",
                     (new["id"], json.dumps({"new": new, "albums_added": answer.get("albums_added"),
                                             "reused": bool(answer.get("reused"))}), a["key"]))
        conn.execute("DELETE FROM decision WHERE asset_id=? AND action='shrink'", (a["id"],))
        self.now["results"]["imported"] += 1
        if notes:
            self._fail(a["name"], "The copy was saved and checked, but it " + "; ".join(notes) + ".")
        self._log(conn, batch, "import", "done", a, f"copy {new['id']}; " + ("; ".join(notes) or "albums and date carried over"))
        self.reread = True  # the copy is a new item in the library

    # -- removals
    def _removals(self, conn, batch, archive, removal_ids, replaced_ids, copies_of, heirs, assets, fresh, usable) -> str:
        targets = []
        for aid in removal_ids + replaced_ids:
            if not usable(aid):
                self._tick()
                if archive:
                    self._tick()
                continue
            a = assets[aid]
            decision = conn.execute("SELECT action FROM decision WHERE asset_id=?", (aid,)).fetchone()
            if decision and decision["action"] == "protect":  # Protect wins, whatever else asked for removal
                self._fail(a["name"], "It is protected.")
            elif aid in copies_of and (not copies_of[aid] or copies_of[aid] not in fresh):
                self._fail(a["name"], "Its smaller copy is no longer in the library, so the original stays.")
            elif aid in copies_of and conn.execute(
                    "SELECT 1 FROM asset c JOIN decision d ON d.asset_id=c.id WHERE c.key=? AND d.action='remove'",
                    (copies_of[aid],)).fetchone():
                self._fail(a["name"], "Its smaller copy is also staged for removal, so the original stays.")
            else:
                targets.append(aid)
                continue
            self._tick()
            if archive:
                self._tick()

        # Every group keeps a survivor, counted against what would really be sent.
        going = set(targets)
        for g in conn.execute("SELECT id FROM grp WHERE lens IN ('exact','similar')").fetchall():
            members = {r[0] for r in conn.execute("SELECT asset_id FROM grp_member WHERE grp_id=?", (g["id"],))}
            if members and members <= going:
                for aid in members:
                    self._fail(assets[aid]["name"], NO_SURVIVOR)
                    self._log(conn, batch, "delete", "skipped", assets[aid], NO_SURVIVOR)
                targets = [t for t in targets if t not in members]
                going -= members
        if not targets:
            return "Nothing was removed."

        targets = self._merge(conn, batch, targets, heirs, assets, fresh)
        kept_files: dict[int, list[Path]] = {}
        if archive and targets:
            targets, kept_files = self._archive(conn, batch, targets, assets)
        if not targets:
            return "Nothing was removed."

        self._checkpoint()
        for aid in targets:
            self._log(conn, batch, "delete", "intent", assets[aid])
        self._set("confirm_on_phone", f"Confirm on the phone to remove {len(targets)} "
                                      f"item{'s' if len(targets) != 1 else ''}.")
        answer = self._ask("delete", {"op": "delete", "ids": [assets[t]["key"] for t in targets],
                                      "expect": {assets[t]["key"]: fresh[assets[t]["key"]].get("modified") for t in targets}})
        if answer is None:  # keep the archive copies: the items may well be gone
            for aid in targets:
                self._log(conn, batch, "delete", "ambiguous", assets[aid])
                self._record_archive(conn, batch, assets[aid], kept_files.get(aid))
            self.reread = True
            raise Stop("failed", "No answer came back from the phone about the removal. Nothing was assumed: "
                                 "the library will be read again to see what is actually there.")
        if answer.get("cancelled") or not answer.get("ok"):
            self._discard_archive(conn, kept_files)
            event = "cancelled" if answer.get("cancelled") else "failed"
            for aid in targets:
                self._log(conn, batch, "delete", event, assets[aid], answer.get("error"))
            if answer.get("cancelled"):
                raise Stop("cancelled", "The removal was declined on the phone. Nothing was removed.")
            raise Stop("failed", f"The phone refused the removal, so nothing was removed. It said: {answer.get('error')}")

        deleted = set(answer.get("deleted") or [])
        skipped = {s.get("id"): s.get("why") for s in answer.get("skipped") or []}
        self._set("verifying", "Checking the result.")
        self.reread = True
        gone = [aid for aid in targets if assets[aid]["key"] in deleted]
        for aid in gone:  # the archive's records first, so a file two items share is never thrown away below
            a = assets[aid]
            self._record_archive(conn, batch, a, kept_files.get(aid))
            self._forget(conn, a)
            if aid in copies_of:
                conn.execute("UPDATE replacement SET state='original_removed' WHERE asset_key=?", (a["key"],))
            self.now["results"]["removed"] += 1
            self._log(conn, batch, "delete", "done", a)
            self._tick()
        for aid in targets:
            if aid not in gone:
                a = assets[aid]
                why = skipped.get(a["key"]) or "The phone did not remove it."
                self._discard_archive(conn, {aid: kept_files.get(aid, [])})
                self._fail(a["name"], why)
                self._log(conn, batch, "delete", "skipped", a, why)
                self._tick()
        conn.commit()
        groups.build(conn)
        n = self.now["results"]["removed"]
        return f"Removed {n} item{'s' if n != 1 else ''}. {IN_BIN}" if n else "Nothing was removed."

    def _merge(self, conn, batch, targets: list[int], heirs: dict[int, int], assets, fresh) -> list[int]:
        """Give each survivor the albums and favourite flag of the exact copies about to go."""
        wanted: dict[int, dict] = {}
        dropped = set()
        for aid in targets:
            heir = heirs.get(aid)
            if heir is None:
                continue
            if heir not in assets or assets[heir]["key"] not in fresh:
                dropped.add(aid)
                self._fail(assets[aid]["name"], "The copy that should stay could not be confirmed on the phone.")
                continue
            mine, theirs = fresh[assets[aid]["key"]], fresh[assets[heir]["key"]]
            have = {r["id"] for r in theirs.get("album_refs", [])}
            extra = [r for r in mine.get("album_refs", []) if r["id"] not in have]
            if any(not r.get("can_add") for r in extra):
                dropped.add(aid)
                self._fail(assets[aid]["name"], "It is in an album that cannot be changed, so removing it would "
                                                "lose that. It was left alone.")
                continue
            fav = bool(mine.get("favorite")) and not theirs.get("favorite")
            if extra or fav:
                w = wanted.setdefault(heir, {"albums": {}, "favorite": False, "from": []})
                w["albums"].update({r["id"]: r for r in extra})
                w["favorite"] = w["favorite"] or fav
                w["from"].append(aid)
        for heir, w in wanted.items():
            self._checkpoint()
            self._set("sending", "Moving albums and favourites onto the copies that stay.")
            h = assets[heir]
            self._log(conn, batch, "merge", "intent", h, f"{len(w['albums'])} albums, favourite {w['favorite']}")
            answer = self._ask("merge", {"op": "merge", "survivor": h["key"], "favorite": w["favorite"],
                                         "album_ids": list(w["albums"])})
            missing = set(w["albums"]) - set((answer or {}).get("added") or [])
            if answer is None or not answer.get("ok") or missing:
                why = UNKNOWN if answer is None else answer.get("error") or "an album could not be added to"
                for aid in w["from"]:
                    dropped.add(aid)
                    self._fail(assets[aid]["name"], f"Its albums could not be moved to the copy that stays ({why}), "
                                                    "so it was left alone.")
                self._log(conn, batch, "merge", "ambiguous" if answer is None else "failed", h, why)
                continue
            # The survivor as the phone now has it, so this change is not later mistaken for an edit of yours.
            now = next((r for r in answer.get("data") or [] if r.get("id") == h["key"]), None)
            refs = now.get("album_refs", []) if now else fresh[h["key"]].get("album_refs", []) + list(w["albums"].values())
            conn.execute("UPDATE asset SET favorite=?, album_refs=?, albums=? WHERE id=?",
                         (int(bool(fresh[h["key"]].get("favorite")) or w["favorite"]), json.dumps(refs),
                          json.dumps([r.get("title") for r in refs]), heir))
            if now:
                conn.execute("UPDATE asset SET fingerprint=? WHERE id=?", (fingerprint(now), heir))
                fresh[h["key"]] = now
            self.now["results"]["merged"] += 1
            self._log(conn, batch, "merge", "done", h)
        for aid in dropped:
            self._tick()
        return [t for t in targets if t not in dropped]

    # -- the archive
    def _archive(self, conn, batch, targets: list[int], assets) -> tuple[list[int], dict[int, list[Path]]]:
        root = self.archive_root(conn)
        self._set("archiving", f"Copying originals to the archive before anything is removed: {root}")
        try:
            root.mkdir(parents=True, exist_ok=True)
            free = shutil.disk_usage(root).free
        except OSError as exc:
            raise Stop("failed", f"The archive folder cannot be used ({exc}). Nothing was removed.")
        need = sum(assets[t]["bytes"] for t in targets)
        if free < need + (1 << 30):
            raise Stop("failed", f"The archive needs about {need / 1e9:.1f} GB and the disk has {free / 1e9:.1f} GB "
                                 "free. Nothing was removed.")
        kept, created = [], {}
        for aid in targets:
            self._checkpoint()
            a = assets[aid]
            try:
                created[aid] = self._archive_one(conn, root, a)
                kept.append(aid)
                self.now["results"]["archived"] += 1
                self._log(conn, batch, "archive", "done", a)
            except Problem as p:
                self._fail(a["name"], f"It could not be archived, so it was not removed: {p}")
                self._log(conn, batch, "archive", "failed", a, str(p))
                self._tick()
            self._tick()
        return kept, created

    def _archive_one(self, conn, root: Path, a: dict) -> list[Path]:
        """Copy every file of one item into the archive. Returns the files this call created."""
        link, aid = self.link, a["id"]
        res = conn.execute("SELECT * FROM resource WHERE asset_id=? ORDER BY idx", (aid,)).fetchall()
        if not res:
            raise Problem("the phone listed no files for it")
        seen, moved = None, time.time()

        def stalled() -> bool:  # no new bytes for a while; a long transfer that keeps moving is fine
            nonlocal seen, moved
            got = link.fetches.get(aid, {}).get("received")
            if got != seen:
                seen, moved = got, time.time()
            return time.time() - moved > self.patience["fetch"]

        while link.fetches.get(aid, {}).get("state") in ("queued", "fetching"):  # a fetch for viewing is under way
            if stalled():
                raise Problem("the phone stopped sending")
            time.sleep(0.05)
        conn.commit()
        need = [r["idx"] for r in conn.execute("SELECT * FROM resource WHERE asset_id=? ORDER BY idx", (aid,)).fetchall()
                if not r["sha256"] or r["sha256"].startswith("!")
                or not link._scratch_file(aid, r["idx"], r["filename"]).is_file()]
        if need:
            with link.lock:
                link.fetches[aid] = {"state": "queued", "idx": need, "received": 0}
                link.fetch_queue.append(aid)
            link.wake.set()
            while True:
                state = link.fetches.get(aid, {})
                if state.get("state") == "ready":
                    break
                if state.get("state") == "failed":
                    link.fetches.pop(aid, None)
                    raise Problem(state.get("error") or "the phone could not send it")
                if stalled() or self.cancel.is_set():
                    with link.lock:
                        if aid in link.fetch_queue:
                            link.fetch_queue.remove(aid)
                    self._checkpoint()
                    raise Problem("the phone stopped sending")
                time.sleep(0.05)
        conn.commit()  # end the read snapshot so the checksums the phone just reported are visible
        created = []
        try:
            for r in conn.execute("SELECT * FROM resource WHERE asset_id=? ORDER BY idx", (aid,)).fetchall():
                src = link._scratch_file(aid, r["idx"], r["filename"])
                said = r["sha256"]  # reported by the phone, from its own read of the file
                if not src.is_file() or not said or said.startswith("!"):
                    raise Problem("a file did not arrive")
                if media.sha256_file(src) != said:
                    raise Problem("the copy does not match the phone's checksum")
                dest = root / said[:2] / f"{said}{src.suffix}"
                if not dest.exists():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    part = dest.with_name(dest.name + ".part")
                    shutil.copyfile(src, part)
                    part.replace(dest)
                    created.append(dest)
                if media.sha256_file(dest) != said:
                    raise Problem("the archived copy does not match the phone's checksum")
        except (Problem, OSError) as exc:
            for f in created:
                f.unlink(missing_ok=True)
            raise Problem(str(exc))
        shutil.rmtree(self.ws / "scratch" / str(aid), ignore_errors=True)  # the archive holds it now
        link.fetches.pop(aid, None)
        return created

    def _record_archive(self, conn, batch: int, a: dict, created: list[Path] | None) -> None:
        """Write the archive's own record of an item. Only called once its removal is confirmed or unknown."""
        if created is None:
            return
        root = self.archive_root(conn)
        row = {"key": a["key"], "name": a["name"], "kind": a["kind"], "taken_at": a["taken_at"],
               "lat": a["lat"], "lon": a["lon"], "favorite": bool(a["favorite"]), "edited": bool(a["edited"]),
               "albums": json.loads(a["albums"] or "[]"), "bytes": a["bytes"], "batch": batch, "archived_at": time.time(),
               "resources": [{"role": r["role"], "filename": r["filename"], "bytes": r["bytes"], "sha256": r["sha256"],
                              "path": f"{r['sha256'][:2]}/{r['sha256']}{Path(r['filename'] or '').suffix.lower()}"}
                             for r in conn.execute("SELECT * FROM resource WHERE asset_id=? ORDER BY idx", (a["id"],))]}
        conn.execute("INSERT INTO archive_item(batch_id, asset_key, name, archived_at, manifest) VALUES(?,?,?,?,?)",
                     (batch, a["key"], a["name"], row["archived_at"], json.dumps(row)))
        with open(root / "manifest.jsonl", "a") as f:
            f.write(json.dumps(row) + "\n")

    def _discard_archive(self, conn, created: dict[int, list[Path]]) -> None:
        """An item that stays on the phone needs no archive copy. Files other records point at are kept."""
        for files in created.values():
            for f in files or []:
                digest = f.stem
                if not conn.execute("SELECT 1 FROM archive_item WHERE manifest LIKE ? LIMIT 1", (f"%{digest}%",)).fetchone():
                    f.unlink(missing_ok=True)

    def _forget(self, conn, a: dict) -> None:
        """Drop everything the Mac holds about an item that has left the phone. The archive is untouched."""
        name = scan.preview_name(a["key"])
        for folder in ("previews", "views", "strips", "skims"):
            (self.ws / folder / name).unlink(missing_ok=True)
        for j in conn.execute("SELECT out_path FROM shrink_job WHERE asset_id=?", (a["id"],)).fetchall():
            if j["out_path"]:
                Path(j["out_path"]).unlink(missing_ok=True)
        shutil.rmtree(self.ws / "scratch" / str(a["id"]), ignore_errors=True)
        conn.execute("DELETE FROM asset WHERE id=?", (a["id"],))


# ------------------------------------------------------------ the review screens call these

_appliers: dict[str, Applier] = {}
_appliers_guard = threading.Lock()


def applier_for(workspace: Path, link: Link | None) -> Applier:
    with _appliers_guard:
        key = str(Path(workspace).resolve())
        cur = _appliers.get(key)
        if cur is None or cur.link is not link:
            cur = _appliers[key] = Applier(Path(workspace), link)
        return cur


def http_get(workspace: Path, link: Link | None, conn, path: str) -> tuple[dict, int]:
    a = applier_for(workspace, link)
    if path == "/api/apply/plan":
        return a.plan(conn), 200
    if path == "/api/apply/status":
        return a.status(conn), 200
    return {"error": "not found"}, 404


def http_post(workspace: Path, link: Link | None, conn, path: str, body: dict) -> tuple[dict, int]:
    a = applier_for(workspace, link)
    if path == "/api/apply":
        out = a.start(body.get("kinds") or [], bool(body.get("archive", True)))
        return out, 409 if "error" in out else 200
    if path == "/api/apply/cancel":
        return a.request_cancel(), 200
    return {"error": "not found"}, 404
