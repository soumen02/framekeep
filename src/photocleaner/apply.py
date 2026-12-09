"""Applying approved changes to the phone.

Nothing in here runs until you press Apply. One batch runs at a time, in this order: draft albums,
smaller video copies, then removals. The rules it keeps:

* Every target is re-read from the phone immediately before anything is sent. An item that changed
  since you reviewed it, or is no longer there, is skipped and reported, never substituted.
* Protect wins. A group keeps a survivor unless its precise whole-group removal was confirmed.
* With the archive on, every file that makes up an item is copied to the archive and checked
  against the phone's own checksum before that item may be removed.
* An exact copy's albums and favourite flag are added to the survivor before the copy is removed.
* Removing a verified original needs its own explicit choice, including when approving a whole run.
* Intent is recorded before a change is sent and the outcome after. A change whose outcome is not
  known is marked as such and is never sent again on a guess.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed

from contextlib import closing, nullcontext
import base64
import json
import os
import shutil
import threading
import time
from pathlib import Path

from . import batches, db, groups, log, media, scan, scope, trial_hold, whole_groups
from .link import Link, SEEN_WITHIN, fingerprint

ARCHIVE_DEFAULT = Path.home() / "PhotoCleanerArchive"
FINISHED = ("done", "failed", "cancelled")
KINDS = ("album", "shrink", "remove", "replaced")
OLD_APP = "Framekeep Link on the phone is an older version that can only read. Install the current one, then try again."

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
        self.progress_lock = threading.Lock()
        self.cancel = threading.Event()
        self.thread: threading.Thread | None = None
        self.now: dict | None = None
        self.window = None
        self.reread = False
        # Seconds to wait for the phone, by kind of change. A removal waits on your tap.
        self.patience = {"check": 180, "album": 180, "merge": 180, "import": 1800, "delete": 1200, "fetch": 300}
        self.unsent_patience = 30
        conn = db.connect(self.ws)
        conn.execute("UPDATE batch SET state='failed', finished_at=?, message='The Mac app closed before this batch "
                     "finished. Nothing was assumed: reconnect the phone to see what is actually there.' "
                     "WHERE state NOT IN ('done','failed','cancelled')", (time.time(),))
        conn.commit()
        from .runs import Coordinator
        self.run = Coordinator(self)
        try:
            self.run.restore(conn)
        finally:
            conn.close()

    def archive_root(self, conn) -> Path:
        return self._archive_root or Path(db.get_meta(conn, "archive_path") or ARCHIVE_DEFAULT)

    # ------------------------------------------------------------ what would happen
    def plan(self, conn, *, bounded=False, allow_whole_groups=False) -> dict:
        blocked, stuck, confirmed = [], set(), {}
        for g in whole_groups.reviewed(conn):
            if allow_whole_groups and g["confirmed"]:
                confirmed[g["token"]] = g["ids"]
                continue
            stuck.update(g["ids"])
            blocked.append({"reason": NO_SURVIVOR.replace("its group", "this group"), "group": g["title"], "ids": g["ids"]})
        whole_ids = {aid for ids in confirmed.values() for aid in ids}

        copies = {r["asset_id"]: r["keeper_name"] for r in conn.execute(
            "SELECT m.asset_id, (SELECT COALESCE(k.name, k.key) FROM grp_member km JOIN asset k ON k.id=km.asset_id "
            "  WHERE km.grp_id=m.grp_id AND km.keeper=1) AS keeper_name "
            "FROM grp_member m JOIN grp g ON g.id=m.grp_id WHERE g.lens='exact' AND m.keeper=0")}
        removals = []
        # A journaled original must not bypass its separate replacement review via a remove decision.
        journaled = {r[0] for r in conn.execute("SELECT asset_key FROM replacement")} if bounded else set()
        for r in conn.execute(
                "SELECT a.id,a.key AS akey, COALESCE(a.name, a.key) AS key, a.kind, a.bytes, d.source FROM decision d "
                "JOIN asset a ON a.id=d.asset_id WHERE d.action='remove' AND a.origin='phone' ORDER BY a.bytes DESC,a.id"):
            reason = f"Exact copy of {copies[r['id']]}" if copies.get(r["id"]) else \
                "Exact copy" if r["source"] == "preticked" else "Your choice"
            if r["id"] in whole_ids:
                reason = "Confirmed whole-group deletion"
            if r["akey"] in journaled:
                continue
            removals.append({**{k: r[k] for k in r.keys() if k != "akey"}, "reason": reason, "blocked": r["id"] in stuck})

        albums = [{"name": r["name"], "count": r["n"], "new": True,
                   "same_title_exists": self._title_exists(conn, r["name"])}
                  for r in conn.execute(
                      "SELECT al.name, COUNT(ai.asset_id) AS n FROM album al LEFT JOIN album_item ai "
                      "ON ai.album_id=al.id GROUP BY al.id HAVING n > 0 ORDER BY al.name")]

        shrinks = []
        for r in conn.execute(
                "SELECT a.id, COALESCE(a.name, a.key) AS key, a.bytes, a.fingerprint, d.preset, "
                "p.state AS saved_state,p.src_fingerprint,p.preset AS saved_preset,p.out_path AS saved_path "
                "FROM decision d JOIN asset a ON a.id=d.asset_id LEFT JOIN replacement p ON p.asset_key=a.key "
                "WHERE d.action='shrink' AND a.origin='phone' "
                "AND NOT EXISTS (SELECT 1 FROM replacement p WHERE p.asset_key=a.key AND p.state='verified' "
                "AND p.src_fingerprint=a.fingerprint AND (d.preset IS NULL OR p.preset=d.preset)) ORDER BY a.bytes DESC,a.id"):
            job = self._ready_job(conn, r["id"], r["preset"])
            hold = None
            if bounded and r["saved_state"]:
                if (r["saved_state"] in ("verified", "original_removed") or r["src_fingerprint"] != r["fingerprint"]
                        or r["preset"] not in (None, r["saved_preset"])):
                    hold = "Existing import needs reconciliation"
                elif not job or job["out_path"] != r["saved_path"]:
                    hold = "Earlier import needs its reviewed output"
            src = conn.execute("SELECT bytes FROM resource WHERE asset_id=? AND role IN ('full_size_video','video') "
                               "ORDER BY role LIMIT 1", (r["id"],)).fetchone()
            shrinks.append({"id": r["id"], "key": r["key"], "preset": (job["preset"] if job else r["preset"]),
                            "src_bytes": (src["bytes"] if src and src["bytes"] else (0 if bounded else r["bytes"])),
                            "out_bytes": job["out_bytes"] if job else None, "ready": job is not None,
                            **({"review_hold": hold} if hold else {})})

        staged = {r["id"] for r in removals}
        replaced = [dict(r) for r in conn.execute(
            "SELECT a.id, COALESCE(a.name, a.key) AS key, a.bytes, r.out_bytes FROM replacement r "
            "JOIN asset a ON a.key=r.asset_key LEFT JOIN decision d ON d.asset_id=a.id "
            "WHERE r.state='verified' AND r.src_fingerprint=a.fingerprint "
            "AND COALESCE(d.action,'') NOT IN ('protect','keep') AND (d.action IS NOT 'shrink' OR d.preset IS NULL OR d.preset=r.preset) ORDER BY a.bytes DESC,a.id")
            if r["id"] not in staged]

        root = self.archive_root(conn)
        device = (self.link.device if self.link else None) or {}
        return trial_hold.filter_plan(conn, {
            "connected": bool(self.link and self.link.connected and self.link.device is not None),
            "removals": removals, **({"whole_groups": confirmed} if allow_whole_groups else {}),
            "remove_bytes": sum(r["bytes"] for r in removals if not r["blocked"]),
            "albums": albums, "shrinks": shrinks, "replaced": replaced, "blocked": blocked,
            "archive": {"default_on": True, "path": str(root),
                        "bytes_needed": sum(r["bytes"] for r in removals if not r["blocked"])
                        + sum(r["bytes"] for r in replaced)},
            "phone_free": device.get("free"),
            "needs_phone_update": bool(device) and not self._can_change(device),
        })

    def review(self, conn, *, execution=False):
        own_snapshot = not conn.in_transaction
        if own_snapshot:
            conn.execute("BEGIN")
        try:
            return self._review(conn, execution)
        finally:
            if own_snapshot:
                conn.rollback()

    def _review(self, conn, execution):
        plan = self.plan(conn, bounded=True)
        device = (self.link.device if self.link else None) or {}
        plan["needs_phone_update"] = bool(device) and not batches.supported(device)
        plan["small_batches_only"] = db.get_meta(conn, "apply.mode") == "small_batches"
        return batches.review(conn, self.ws, plan, max(0, int(device.get("batch_room") or 0)), execution=execution)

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
        jobs = conn.execute("SELECT * FROM shrink_job WHERE asset_id=? AND status='ready' "
                            "AND (? IS NULL OR preset=?) ORDER BY out_bytes,preset", (aid, preset, preset))
        for job in jobs:
            try:
                if job["out_path"] and Path(job["out_path"]).stat().st_size == job["out_bytes"]:
                    return job
            except FileNotFoundError:
                continue
        return None

    # ------------------------------------------------------------ running a batch
    def start(self, kinds: list[str], archive: bool, review_token: str | None = None) -> dict:
        if not isinstance(kinds, list) or any(k not in KINDS for k in kinds):
            return {"error": "Choose valid changes to apply."}
        kinds = [k for k in KINDS if k in kinds]
        with self.guard, (self.link.lock if self.link else nullcontext()):
            if self.thread and self.thread.is_alive():
                return {"error": "A batch is already running."}
            if not kinds:
                return {"error": "Nothing was chosen to apply."}
            if not (self.link and self.link.connected and self.link.device is not None):
                return {"error": "The phone is not connected. Open Framekeep Link on the phone and try again."}
            if not self._can_change(self.link.device):
                return {"error": OLD_APP}
            with closing(db.connect(self.ws)) as conn:
                conn.execute("BEGIN IMMEDIATE")
                self.window = None
                if review_token is None and db.get_meta(conn, "apply.mode") == "small_batches":
                    return {"error": "This library uses small batches. Open Review and Apply in Framekeep."}
                if review_token is not None:
                    if conn.execute("SELECT 1 FROM shrink_job WHERE status='running' LIMIT 1").fetchone():
                        return {"error": "A preview encode is in progress. Review the batch after it finishes."}
                    if self.link.need_manifest or self.link.fetch_queue or any(
                            f.get("state") == "fetching" for f in self.link.fetches.values()):
                        return {"error": "Framekeep Link is refreshing the library or fetching media. Review again when it finishes."}
                    window = self.review(conn, execution=True)
                    if archive or window["needs_phone_update"] or window["review_token"] != review_token:
                        return {"error": "This batch changed, or Framekeep Link needs updating. Reopen Review and Apply."}
                    conn.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('batch.mac_free_at_start',?)",
                                 (str(shutil.disk_usage(self.ws).free),))
                    self.window = window
                    self.link.batch_floor = batches.free_floor(conn)
                batch = conn.execute("INSERT INTO batch(started_at, state, kinds, archive) VALUES(?,?,?,?)",
                                     (time.time(), "sending", ",".join(kinds), int(bool(archive)))).lastrowid
                conn.commit()
            self.run.snapshot = None
            self.link.run_progress = None
            self.cancel.clear()
            self.started = time.time()
            self._archiving = archive
            log.event("apply", f"batch {batch} started", kinds=",".join(kinds), archive=bool(archive))
            self.reread = False
            self.now = {"batch": batch, "state": "sending", "message": "Checking the items on the phone.",
                        "progress": {"done": 0, "total": 0},
                        "results": {"removed": 0, "albums": 0, "imported": 0, "archived": 0, "merged": 0, "failed": []}}
            self.link.batch_status = self.now if self.window is not None else None
            if self.window is not None:
                self.link.batch_sources = {r["id"]: r["src_bytes"] for r in self.window["shrinks"]
                                           if "shrink" in kinds and not r["ready"]}
            self.thread = threading.Thread(target=self._run, args=(batch, kinds, bool(archive)), daemon=True)
            self.thread.start()
            return {"batch": batch}

    def request_cancel(self) -> dict:
        with self.guard:
            active_run = self.run.snapshot and self.run.snapshot["state"] not in FINISHED
            running = bool(self.thread and self.thread.is_alive()) or bool(active_run)
            if active_run:
                with closing(db.connect(self.ws)) as conn:
                    conn.execute("UPDATE apply_run SET stop_requested=1 WHERE id=?", (self.run.id,))
                    conn.commit()
                    self.cancel.set()
                    if not self.thread or not self.thread.is_alive():
                        self.run.publish(conn, "cancelled", "Stopped the approved run.")
            elif running:
                self.cancel.set()
            return {"ok": True, "running": running}

    def status(self, conn) -> dict:
        history = []
        for r in conn.execute("SELECT * FROM batch ORDER BY id DESC LIMIT 5"):
            history.append({"batch": r["id"], "state": r["state"], "message": r["message"], "kinds": r["kinds"].split(","),
                            "archive": bool(r["archive"]), "started_at": r["started_at"], "finished_at": r["finished_at"],
                            "results": json.loads(r["results"] or "{}")})
        current = self.run.view() or self.now
        if current:
            return {**current, "history": history}
        return {"batch": None, "state": "idle", "message": "", "progress": {"done": 0, "total": 0},
                "results": {"removed": 0, "albums": 0, "imported": 0, "archived": 0, "merged": 0, "failed": []},
                "history": history}

    def wait(self, timeout: float = 60) -> dict:
        """Block until the running batch ends. For tests and scripts."""
        if self.thread:
            self.thread.join(timeout)
        return self.run.view() or self.now or {}

    def _run(self, batch: int, kinds: list[str], archive: bool) -> None:
        conn = None
        state, message = "done", ""
        try:
            conn = db.connect(self.ws)
            message = self._do(conn, batch, kinds, archive)
        except Stop as stop:
            state, message = stop.state, stop.message
        except Exception as exc:
            state, message = "failed", f"Stopped by an unexpected problem: {type(exc).__name__}: {exc}"
            if conn:
                conn.rollback()
        finally:
            if conn:
                try:
                    conn.execute("UPDATE batch SET state=?, finished_at=?, message=?, results=? WHERE id=?",
                                 (state, time.time(), message, json.dumps(self.now["results"]), batch))
                    conn.commit()
                except Exception as exc:
                    state, message = "failed", f"The batch receipt could not be saved: {exc}"
                finally:
                    conn.close()
            with self.link.lock:
                if self.reread:
                    self.link.dirty = self.link.need_manifest = True
                self.now.update(state=state, message=message)
                if self.window is not None:
                    self.link.batch_sources = None
                self.link.wake.set()
            log.event("apply", f"batch {batch} {state}", message=message,
                      **{k: v for k, v in self.now["results"].items() if k != "failed"},
                      failed=len(self.now["results"]["failed"]), seconds=round(time.time() - self.started, 1))

    # -- small helpers used by the steps
    def _set(self, state: str, message: str) -> None:
        self.now.update(state=state, message=message)
        log.event("apply", state, message=message)

    def _tick(self) -> None:
        with self.progress_lock:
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
        if self.run.in_chunk and not self.link.connected:
            self.run.timing_interrupted = True
        if self.cancel.is_set():
            raise Stop("cancelled", "Stopped before the next step. Steps already finished stay finished.")
        if self.run.in_chunk and self.run.closing.is_set():
            raise Stop("interrupted", "The engine closed before the next step.")
        if self.window is not None and not batches.supported(self.link.device):
            raise Stop("failed", "The reconnected phone needs the current Framekeep Link app.")
        if self.window is not None and self.link.batch_sources and shutil.disk_usage(self.ws).free < self.link.batch_floor:
            if self.run.in_chunk:
                raise Stop("waiting_storage", "Mac")
            raise Stop("failed", "The Mac reached its reserved free-space floor. Review the remaining items after freeing space.")

    def _ask(self, kind: str, cmd: dict, extra: float = 0, *, attempts=()) -> dict | None:
        """Send one change and wait for the phone's answer. None means the outcome is not known.

        A change the phone was never handed is taken back, and that is a clean failure."""
        link = self.link
        if self.run.in_chunk and attempts:
            cmd = {**cmd, "_run_attempts": [(self.run.id, *item, self.now["batch"]) for item in attempts]}
        step = link.send_apply(cmd)
        started = time.monotonic()
        previous = None
        last_fetch = None
        unsent_limit = self.unsent_patience if self.window is None else max(self.unsent_patience, SEEN_WITHIN + 1)
        while True:
            with link.lock:
                if step in link.apply_results:
                    link.apply_sent.discard(step)
                    link.apply_connections.pop(step, None)
                    return link.apply_results.pop(step)
                sent = step in link.apply_sent
                if self.window is not None and not batches.supported(link.device):
                    if not sent and link.withdraw_apply(step):
                        self._checkpoint()
                    link.apply_sent.discard(step)
                    link.apply_connections.pop(step, None)
                    return None
                stopping = self.cancel.is_set() or (self.run.in_chunk and self.run.closing.is_set())
                if stopping and not sent and link.withdraw_apply(step):
                    self._checkpoint()
                # The connection that actually took the step may differ from the one that queued it.
                reconnected = sent and link.apply_connections.get(step) != link.hellos
                # Framekeep Link pings while Photos is waiting for the user's tap.
                # For a delivered automatic removal, allow that prompt to stay up overnight.
                deadline_start = max(started, link.last_change_ping) if (
                    self.run.in_chunk and sent and kind == "delete") else started
                expired = time.monotonic() - deadline_start > self.patience[kind] + extra
                lost_reply = expired and (link.connected or self.window is None)
                lost_connection = self.window is not None and reconnected
                if sent and (stopping or lost_reply or lost_connection):
                    link.apply_sent.discard(step)
                    link.apply_connections.pop(step, None)
                    if kind == "check" and stopping:
                        self._checkpoint()
                    if kind == "check" and self.window is not None and reconnected:
                        step = link.send_apply(cmd)
                        started = time.monotonic()
                        continue
                    return None
                if not sent and self.window is not None and kind == "import":
                    # An original already streaming to this Mac must finish before the phone
                    # polls for the next import. Only arriving bytes extend this deadline.
                    fetching = tuple((aid, f.get("received", 0)) for aid, f in link.fetches.items()
                                     if f.get("state") == "fetching")
                    if fetching and fetching != last_fetch:
                        started = time.monotonic()
                    last_fetch = fetching
                if not sent and time.monotonic() - started > unsent_limit and link.connected:
                    if link.withdraw_apply(step):
                        raise Stop("failed", "The connected phone did not collect this step. Review again to retry.")
            if self.window is not None and not link.connected:
                self.run.timing_interrupted = True
                if previous is None:
                    previous = (self.now["state"], self.now["message"])
                    self._set("waiting_phone", "Paused. Reopen Framekeep Link to continue this batch.")
                started = time.monotonic()
            elif previous:
                self._set(*previous)
                previous = None
            elif self.window is None and not sent and time.monotonic() - started > self.unsent_patience:
                if link.withdraw_apply(step):
                    raise Stop("failed", "The phone stopped answering before the next change was sent.")
            time.sleep(0.05)

    # ------------------------------------------------------------ the batch itself
    def _do(self, conn, batch: int, kinds: list[str], archive: bool) -> str:
        plan = self.window or self.plan(conn)
        row = lambda aid: self._asset(conn, aid)
        removal_ids = [r["id"] for r in plan["removals"] if not r["blocked"]] if "remove" in kinds else []
        replaced_ids = [r["id"] for r in plan["replaced"]] if "replaced" in kinds else []
        shrinks = plan["shrinks"] if "shrink" in kinds else []
        drafts = conn.execute("SELECT * FROM album ORDER BY name").fetchall() if "album" in kinds and self.window is None else []
        if "remove" in kinds:
            for r in plan["removals"]:
                if r["blocked"]:
                    self._fail(r["key"], NO_SURVIVOR)

        # Who else is involved: the survivors that inherit from exact copies, and the saved smaller copies.
        heirs = {} if self.window is not None else self._heirs(conn, set(removal_ids) | set(replaced_ids))
        album_members = {d["id"]: [r[0] for r in conn.execute("SELECT asset_id FROM album_item WHERE album_id=?",
                                                              (d["id"],))] for d in drafts}
        group_survivors = {}
        if self.window is not None:
            drafts = self.window["drafts"] if "album" in kinds else []
            album_members = self.window["draft_members"] if drafts else {}
            going = set(removal_ids + replaced_ids)
            approved = {(lens, frozenset(ids)) for lens, ids in self.window.get("whole_windows", [])}
            for lens, rows in self.window["groups"]:
                ids = frozenset(r[0] for r in rows)
                if (lens, ids) in approved and ids <= set(removal_ids):
                    continue
                # Prefer a survivor that is not staged to leave in a later batch.
                stays = sorted((r for r in rows if r[0] not in going), key=lambda r: r[4] == "remove")
                for aid, *_ in rows:
                    if aid in going:
                        heir = stays[0][0] if stays else -1
                        group_survivors.setdefault(aid, []).append(heir)
                        if stays:
                            self.window["identities"][heir] = tuple(stays[0][2:4])
                        if lens == "exact":
                            heirs[aid] = heir
        involved = set(removal_ids) | set(replaced_ids) | {s["id"] for s in shrinks} | set(heirs.values())
        for ids in album_members.values():
            involved |= set(ids)
        involved.update(h for hs in group_survivors.values() for h in hs)
        if self.window is not None:
            involved.update(self.window["replacements"][aid][2] for aid in replaced_ids)
            involved.discard(None)
        assets = {aid: a for aid in involved if (a := row(aid))}
        if self.window is not None:
            identities = self.window["identities"]
            assets = {aid: a for aid, a in assets.items() if identities.get(aid) == (a["key"], a["fingerprint"])}
            for field, ids in (("removals", removal_ids), ("replaced", replaced_ids), ("shrinks", [s["id"] for s in shrinks])):
                conn.executemany("INSERT OR REPLACE INTO batch_attempt(kind,asset_key,batch_id) VALUES(?,?,?)",
                                 [(field, identities[aid][0], batch) for aid in ids])
            for album_id, ids in album_members.items():
                conn.executemany("INSERT OR REPLACE INTO batch_attempt(kind,asset_key,album_id,batch_id) VALUES('albums',?,?,?)",
                                 [(identities[aid][0], album_id, batch) for aid in ids])
            conn.commit()
        copies_of = {}  # original asset id -> key of its saved smaller copy
        for aid in replaced_ids:
            if self.window is not None:
                key, digest, copy_id = self.window["replacements"][aid]
                copies_of[aid] = key if copy_id in assets and key != self.window["identities"][aid][0] and digest else None
            elif aid in assets:
                r = conn.execute("SELECT new_key FROM replacement WHERE asset_key=?", (assets[aid]["key"],)).fetchone()
                copies_of[aid] = r["new_key"] if r else None
        removals = len(removal_ids) + len(replaced_ids)
        self.now["progress"]["total"] = 1 + len(drafts) + len(shrinks) + removals * (2 if archive else 1)
        if not involved and not drafts:
            self._tick()
            return "There was nothing to apply."

        extra_keys = [] if self.window is not None else [k for k in copies_of.values() if k]
        fresh = self._preflight(conn, batch, assets, extra_keys)
        self._tick()
        usable = lambda aid: aid in assets and assets[aid]["key"] in fresh

        if drafts:
            self._albums(conn, batch, drafts, album_members, assets, usable, set(removal_ids) | set(replaced_ids))
        if shrinks:
            self._videos(conn, batch, shrinks, assets, fresh)
        if removals:
            if self.window is not None:
                # A user can disconnect after the first check. Recheck immediately before removal.
                fresh = self._preflight(conn, batch, assets, extra_keys)
            return self._removals(conn, batch, archive, removal_ids, replaced_ids, copies_of, heirs, assets, fresh, usable, group_survivors)
        return "Finished."

    def _videos(self, conn, batch, shrinks, assets, fresh):
        usable = [s for s in shrinks if s["id"] in assets and assets[s["id"]]["key"] in fresh]
        for _ in range(len(shrinks) - len(usable)):
            self._tick()
        missing = [s for s in usable if not s["ready"]]
        self.now["progress"]["total"] += len(missing)

        def save(s):
            self._checkpoint()
            if self._ready_job(conn, s["id"], s["preset"]):
                a = assets[s["id"]]
                try:
                    self._import_one(conn, batch, a, fresh[a["key"]], s)
                except Problem as exc:
                    self._fail(a["name"], str(exc))
            elif s["ready"]:
                self._fail(s["key"], "The reviewed output is no longer available.")
            self._tick()

        if self.window is None or not missing or len(usable) == 1:
            for i, s in enumerate(missing, 1):
                self._set("encoding", f"Making smaller copies on this Mac ({i} of {len(missing)}): {s['key']}.")
                self._prepare_video(conn, s, self._checkpoint)
                self._tick()
            self._set("sending", "Saving smaller copies to the phone.")
            for s in usable:
                save(s)
            return

        # Workers prepare files only. The coordinator owns phone changes, one receipt at a time.
        stop_workers = threading.Event()

        def checkpoint():
            if stop_workers.is_set():
                raise Stop("interrupted", "This video batch ended before preparation finished.")
            self._checkpoint()

        def prepare(s):
            with closing(db.connect(self.ws)) as worker:
                self._prepare_video(worker, s, checkpoint)
            self._tick()

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = {pool.submit(prepare, s): s for s in missing}
            try:
                for s in usable:
                    if s["ready"]:
                        self._set("sending", f"Saving {s['key']} while the Mac prepares other videos.")
                        save(s)
                self._set("encoding", "Preparing the next video on the Mac.")
                for future in as_completed(jobs):
                    future.result()
                    s = jobs[future]
                    self._set("sending", f"Checking and saving the smaller copy of {s['key']}.")
                    save(s)
                    if any(not job.done() for job in jobs):
                        self._set("encoding", "Preparing the next video on the Mac.")
            finally:
                # Join before releasing reservations or scheduling another batch, also on a
                # storage pause, shutdown or cancellation while a worker waits for its source.
                stop_workers.set()
                for job in jobs:
                    job.cancel()

    def _prepare_video(self, conn, s, checkpoint):
        from . import server, video

        checkpoint()
        a = self._asset(conn, s["id"])
        if not a or trial_hold.held(conn, s["id"]):
            self._fail(s["key"], "This item is no longer eligible.")
            return
        if self.window is not None:
            if self.window["identities"][a["id"]] != (a["key"], a["fingerprint"]):
                self._fail(s["key"], CHANGED)
                return
            a["reserved_bytes"] = s["src_bytes"]
        opts = video.options(a)
        preset = s["preset"] or (video.default_option(a) or {}).get("key") or (opts[0]["key"] if opts else None)
        # A camera crop can become known after review: its finished frame is already 1080p.
        cropped_1080 = preset == "1080" and video.flagged(a) == "cropped" and bool(a["rendered_bytes"])
        if not preset or (preset not in {o["key"] for o in opts} and not cropped_1080):
            self._fail(s["key"], video.why_not(a) or "That compression setting does not apply to this clip.")
            return
        out = self.ws / "derived" / f"{a['id']}-{preset}.mov"
        if server._pending_import(conn, str(out)):
            self._fail(s["key"], "The existing file is needed to reconcile an earlier import.")
            return
        conn.execute("INSERT INTO shrink_job(asset_id, preset, status, out_path, detail) VALUES(?,?,'running',?,NULL) "
                     "ON CONFLICT(asset_id, preset) DO UPDATE SET status='running', out_path=excluded.out_path, out_bytes=NULL, detail=NULL",
                     (a["id"], preset, str(out)))
        conn.commit()
        cached = None
        try:
            cached = self.link.original(conn, a["id"], "video")
            if cached and self.window is not None:
                src = conn.execute("SELECT sha256 FROM resource WHERE asset_id=? "
                                   "AND role IN ('full_size_video','video') ORDER BY role,idx LIMIT 1",
                                   (a["id"],)).fetchone()
                if not src or src["sha256"] != media.sha256_file(cached):
                    cached.unlink(missing_ok=True)
                    cached = None
            result = server.fetch_then_shrink(self.ws, self.link, a, cached, out, preset,
                                              checkpoint=checkpoint if self.window is not None else None)
        except Exception as exc:
            result = server._finish(self.ws, a, preset, {"status": "failed", "detail": str(exc)})
            if isinstance(exc, Stop):
                if exc.state != "waiting_storage":
                    raise
                result = {"status": "failed", "detail": "The Mac reached the free-space floor."}
        finally:
            if self.window is not None:
                with self.link.lock:
                    self.link.cancel_fetch(a["id"])
                    if cached is None:
                        path = self.link.original(conn, a["id"], "video")
                        if path:
                            path.unlink(missing_ok=True)
        if result.get("status") != "ready":
            detail = str(result.get("detail") or "")
            if self.run.in_chunk and ("free-space floor" in detail or "No space left on device" in detail):
                if self.run.defer_for_storage(conn, "encode", a, detail):
                    raise Stop("waiting_storage", "Mac")
                self._fail(a["name"], "The Mac repeatedly refused this encode after reporting enough storage.")
                return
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
                self._tick()
                continue  # a running album with nothing new filed since last time
            filing = [a for a in members[d["id"]] if usable(a) and a not in leaving]
            if self.window is not None:
                current = conn.execute("SELECT name,tag FROM album WHERE id=?", (d["id"],)).fetchone()
                if not current or tuple(current) != (d["name"], d["tag"]):
                    self._fail(d["name"], "The draft changed after review.")
                    self._tick()
                    continue
                current_members = {r[0] for r in conn.execute("SELECT asset_id FROM album_item WHERE album_id=?", (d["id"],))}
                filing = [aid for aid in filing if aid in current_members]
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
            answer = self._ask("album", {"op": "album", "name": d["name"], "ids": ids, "tag": tag},
                               attempts=[("album", key, d["id"]) for key in ids])
            if answer is None:
                self._fail(d["name"], UNKNOWN)
                self._log(conn, batch, "album", "ambiguous", name=d["name"])
            elif not answer.get("ok"):
                self._fail(d["name"], f"The phone could not create the album: {answer.get('error')}")
                self._log(conn, batch, "album", "failed", name=d["name"], detail=answer.get("error"))
            else:
                # The album stays, with its tag: it is a running album, and whatever is filed in it
                # later goes into the same album on the phone. Only what was just filed is cleared.
                if answer.get("added") == len(ids):
                    conn.executemany("DELETE FROM album_item WHERE album_id=? AND asset_id=?", [(d["id"], a) for a in filing])
                self.now["results"]["albums"] += 1
                if (answer.get("added") or 0) < len(ids):
                    self._fail(d["name"], f"The album was created, but with {answer.get('added') or 0} of {len(ids)} items.")
                self._log(conn, batch, "album", "done", name=d["name"], detail=f"{answer.get('added')} items added")
            self._tick()

    # -- smaller video copies
    def _import_one(self, conn, batch, a, rec, s) -> None:
        choice = conn.execute("SELECT action,preset FROM decision WHERE asset_id=?", (a["id"],)).fetchone()
        if not choice or choice["action"] != "shrink" or choice["preset"] not in (None, s["preset"]):
            raise Problem("Its compression choice changed. Review it again.")
        job = self._ready_job(conn, a["id"], s["preset"])
        prior = conn.execute("SELECT * FROM replacement WHERE asset_key=?", (a["key"],)).fetchone()
        if trial_hold.held(conn, a["id"]):
            raise Problem(trial_hold.REASON)
        if prior and prior["state"] in ("verified", "original_removed"):
            raise Problem("A smaller copy of this video has already been saved.")
        if prior and (prior["src_fingerprint"] != a["fingerprint"] or prior["preset"] != s["preset"]):
            raise Problem("An earlier import belongs to another revision or setting. Its journal must be reconciled.")
        if prior:  # an earlier attempt whose outcome was not known: the same tag lets the phone find its copy
            tag, out = prior["tag"], Path(prior["out_path"])
        else:
            tag, out = "pc" + base64.b32encode(os.urandom(5)).decode().lower(), Path(job["out_path"])
        if self.window is not None and out.is_file() and out.stat().st_size > (s["out_bytes"] if s["ready"] else s["src_bytes"]):
            raise Problem("The output exceeds the reviewed transfer size.")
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
        # Any exit after dispatch can leave an unknown write. Only a completed, verified
        # import may join earlier verified copies in a deferred library refresh.
        previous_reread = self.reread
        self.reread = True
        try:
            answer = self._ask("import", {
                "op": "import_video", "tag": tag, "original": a["key"], "token": tag, "total": out.stat().st_size,
                **({"_choices": {a["key"]: "shrink"}, "_preset": s["preset"]} if self.window is not None else {}),
                "sha256": digest, "name": f"{stem}-{tag}{out.suffix or '.mov'}", "expect_modified": rec.get("modified")},
                extra=out.stat().st_size / 2e6, attempts=[("shrink", a["key"], 0)])  # a long transfer gets longer to finish
        finally:
            self.link.downloads.pop(tag, None)
        if answer is None:
            conn.execute("UPDATE replacement SET state='ambiguous', detail=? WHERE asset_key=?", (UNKNOWN, a["key"]))
            self._log(conn, batch, "import", "ambiguous", a)
            raise Problem(UNKNOWN)
        if not answer.get("ok"):
            why = answer.get("error") or "unknown problem"
            if prior or answer.get("ambiguous"):
                conn.execute("UPDATE replacement SET state='ambiguous', detail=? WHERE asset_key=?", (why, a["key"]))
                self._log(conn, batch, "import", "ambiguous", a, why)
            else:  # the phone says nothing was written, so a later attempt starts clean
                self.reread = previous_reread
                conn.execute("DELETE FROM replacement WHERE asset_key=?", (a["key"],))
                storage_refusal = answer.get("storage_device") == "iPhone" or why.startswith("Paused at the iPhone storage limit")
                if self.run.in_chunk and storage_refusal:
                    if not self.run.defer_for_storage(conn, "import", a, why):
                        self._log(conn, batch, "import", "failed", a, why)
                        raise Problem("The iPhone repeatedly refused this transfer after reporting enough storage.")
                    with self.link.lock:
                        if self.link.device:
                            self.link.device["batch_room"] = max(0, int(answer.get("batch_room") or 0))
                    raise Stop("waiting_storage", "iPhone")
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
        if new.get("id") == a["key"]:
            faults.append("the copy has the same identifier as the original")
        if not new.get("id"):
            faults.append("the phone did not say which item it is")
        if faults:
            why = "The copy was saved but did not pass the check (" + "; ".join(faults) + "). The original was left alone."
            conn.execute("UPDATE replacement SET state='ambiguous', new_key=?, detail=? WHERE asset_key=?",
                         (new.get("id"), why, a["key"]))
            self._log(conn, batch, "import", "failed", a, why)
            raise Problem(why)
        if self.window is not None and (answer.get("albums_failed") or any(
                new.get(k) != rec.get(k) for k in ("favorite", "lat", "lon"))):
            why = "The saved copy needs its albums, favourite or location checked. The original stays."
            conn.execute("UPDATE replacement SET state='ambiguous', new_key=?, detail=? WHERE asset_key=?",
                         (new["id"], why, a["key"]))
            self._log(conn, batch, "import", "failed", a, why)
            raise Problem(why)
        notes = []
        if answer.get("albums_failed"):
            notes.append(f"could not be added to: {', '.join(answer['albums_failed'])}")
        conn.execute("UPDATE replacement SET state='verified', new_key=?, detail=? WHERE asset_key=?",
                     (new["id"], json.dumps({"new": new, "albums_added": answer.get("albums_added"),
                                             "reused": bool(answer.get("reused"))}), a["key"]))
        conn.execute("DELETE FROM decision WHERE asset_id=? AND action='shrink' AND (preset IS NULL OR preset=?)",
                     (a["id"], s["preset"]))
        self.now["results"]["imported"] += 1
        if notes:
            self._fail(a["name"], "The copy was saved and checked, but it " + "; ".join(notes) + ".")
        if self.run.in_chunk:
            # A reconnect must refresh a deferred index even if unrelated changes happen to
            # leave Photos with the same item count and last-modified second.
            db.set_meta(conn, "listed_stamp", "")
            conn.execute("INSERT INTO run_import(run_id,asset_key,tag,new_key,digest) VALUES(?,?,?,?,?)",
                         (self.run.id, a["key"], tag, new["id"], digest))
        self._log(conn, batch, "import", "done", a, f"copy {new['id']}; " + ("; ".join(notes) or "albums and date carried over"))
        if self.window is not None and out.parent == self.ws / "derived":
            out.unlink(missing_ok=True)
            conn.execute("DELETE FROM shrink_job WHERE id=?", (job["id"],))
            conn.commit()
        if self.run.in_chunk:
            self.reread = previous_reread

    # -- removals
    def _removals(self, conn, batch, archive, removal_ids, replaced_ids, copies_of, heirs, assets, fresh, usable, group_survivors) -> str:
        targets = []
        for aid in removal_ids + replaced_ids:
            if not usable(aid):
                self._tick()
                if archive:
                    self._tick()
                continue
            a = assets[aid]
            decision = conn.execute("SELECT action,preset FROM decision WHERE asset_id=?", (aid,)).fetchone()
            if trial_hold.held(conn, aid):
                self._fail(a["name"], trial_hold.REASON)
            elif any(not usable(h) for h in group_survivors.get(aid, ())):
                self._fail(a["name"], "A reviewed group survivor could not be confirmed on the phone.")
            elif decision and decision["action"] == "protect":  # Protect wins, whatever else asked for removal
                self._fail(a["name"], "It is protected.")
            elif aid in removal_ids and (not decision or decision["action"] != "remove"):
                self._fail(a["name"], "Its removal choice changed.")
            elif aid in copies_of and decision and (decision["action"] == "keep" or
                    (decision["action"] == "remove" and self.window is None)):
                self._fail(a["name"], "Its choice changed since review.")
            elif aid in copies_of and self.window is not None and not conn.execute(
                    "SELECT 1 FROM replacement WHERE asset_key=? AND state='verified' AND src_fingerprint=? "
                    "AND new_key=? AND out_sha256=? AND (? IS NULL OR preset=?)",
                    (a["key"], a["fingerprint"], copies_of[aid], self.window["replacements"][aid][1],
                     decision["preset"] if decision else None, decision["preset"] if decision else None)).fetchone():
                self._fail(a["name"], "Its verified replacement or compression choice changed after review.")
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

        # Recheck the exact group confirmations after phone preflight.
        going = set(targets)
        confirmed = (self.window or {}).get("whole_groups", {})
        current = {g["id"]: g["token"] for g in whole_groups.reviewed(conn) if g["confirmed"]}
        for g in conn.execute("SELECT id FROM grp WHERE lens IN ('exact','similar')").fetchall():
            members = {r[0] for r in conn.execute("SELECT asset_id FROM grp_member WHERE grp_id=?", (g["id"],))}
            token = current.get(g["id"])
            if token in confirmed and members == set(confirmed[token]) and members <= set(removal_ids):
                continue
            if members and members <= going:
                for aid in members:
                    self._tick()
                    if archive:
                        self._tick()
                    self._fail(assets[aid]["name"], NO_SURVIVOR)
                    self._log(conn, batch, "delete", "skipped", assets[aid], NO_SURVIVOR)
                targets = [t for t in targets if t not in members]
                going -= members
        if not targets:
            return "Nothing was removed."

        # Carry album memberships added after import, including those on a copy approved in a trial.
        for aid in targets:
            if aid in copies_of:
                if self.window is not None:
                    heirs[aid] = self.window["replacements"][aid][2]
                    continue
                survivor = conn.execute("SELECT id FROM asset WHERE key=?", (copies_of[aid],)).fetchone()
                if survivor:
                    heirs[aid] = survivor["id"]
                    assets[survivor["id"]] = self._asset(conn, survivor["id"])
        targets = self._merge(conn, batch, targets, heirs, assets, fresh)
        for unit in whole_groups.units(confirmed.values()):
            if unit.intersection(targets) and not unit.issubset(targets):
                for aid in unit.intersection(targets):
                    self._fail(assets[aid]["name"], "Another member of its confirmed group could not be removed.")
                targets = [t for t in targets if t not in unit]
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
        cmd = {"op": "delete", "ids": [assets[t]["key"] for t in targets],
               "expect": {assets[t]["key"]: fresh[assets[t]["key"]].get("modified") for t in targets}}
        if self.window is not None:
            tokens = [token for token, ids in confirmed.items() if set(ids).issubset(targets)]
            if tokens:
                cmd["_whole_tokens"] = tokens
                cmd["_whole_memberships"] = self.window["whole_memberships"]
            cmd["_choices"] = {assets[t]["key"]: "replacement" if t in copies_of else "remove" for t in targets}
            cmd["group_survivors"] = {assets[t]["key"]: [assets[h]["key"] for h in group_survivors[t]]
                                       for t in targets if t in group_survivors}
            cmd["survivors"] = {assets[t]["key"]: assets[heirs[t]]["key"] for t in targets if t in heirs}
            survivor_keys = set(cmd["survivors"].values()).union(k for ks in cmd["group_survivors"].values() for k in ks)
            cmd["survivor_expect"] = {k: fresh[k].get("modified") for k in survivor_keys}
            cmd["digests"] = {assets[t]["key"]: self.window["replacements"][t][1] for t in targets if t in copies_of}
        answer = self._ask("delete", cmd, attempts=[("replaced" if aid in copies_of else "remove", assets[aid]["key"], 0)
                                                     for aid in targets])
        if answer is None:  # keep the archive copies: the items may well be gone
            for aid in targets:
                self._log(conn, batch, "delete", "ambiguous", assets[aid])
                self._record_archive(conn, batch, assets[aid], kept_files.get(aid))
            self.reread = True
            if self.run.in_chunk:
                for aid in targets:
                    self._fail(assets[aid]["name"], UNKNOWN)
                self._checkpoint()
                return "The removal outcome needs checking."
            raise Stop("failed", "No answer came back from the phone about the removal. Nothing was assumed: "
                                 "the library will be read again to see what is actually there.")
        if self.run.in_chunk and answer.get("changed_before_send"):
            # Nothing was delivered. Recompute eligibility for the other reviewed members.
            raise Stop("reselect", "A removal choice changed before delivery. Checking the remaining items.")
        if answer.get("cancelled") or not answer.get("ok"):
            self._discard_archive(conn, kept_files)
            event = "cancelled" if answer.get("cancelled") else "failed"
            for aid in targets:
                self._log(conn, batch, "delete", event, assets[aid], answer.get("error"))
            if answer.get("cancelled"):
                raise Stop("cancelled", "The removal was declined on the phone. Nothing was removed.")
            if self.run.in_chunk:
                for aid in targets:
                    self._fail(assets[aid]["name"], answer.get("error") or "The phone refused the removal.")
                return "The phone refused this batch of removals."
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
                                         "album_ids": list(w["albums"])},
                               attempts=[(self.now.get("kind"), assets[aid]["key"], 0) for aid in w["from"]])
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
            if self._archiving:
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
    if path == "/api/apply/run-review":
        return scope.capture(conn, a)[0], 200
    if path == "/api/apply/review":
        return a.review(conn), 200
    if path == "/api/apply/plan":
        return a.plan(conn), 200
    if path == "/api/apply/status":
        return a.status(conn), 200
    return {"error": "not found"}, 404


def http_post(workspace: Path, link: Link | None, conn, path: str, body: dict) -> tuple[dict, int]:
    a = applier_for(workspace, link)
    if path == "/api/apply/run":
        token = body.get("review_token")
        if not isinstance(token, str) or not token or body.get("archive") is not False:
            return {"error": "Review the run and confirm the Recently Deleted option first."}, 400
        out = a.run.start(body.get("kinds"), token)
        return out, 409 if "error" in out else 200
    if path == "/api/apply/batch":
        token = body.get("review_token")
        if not isinstance(token, str) or not token or body.get("archive") is not False:
            return {"error": "Review this batch first. This mode uses Recently Deleted."}, 400
        out = a.start(body.get("kinds") or [], False, token)
        return out, 409 if "error" in out else 200
    if path == "/api/apply":
        out = a.start(body.get("kinds") or [], bool(body.get("archive", True)))
        return out, 409 if "error" in out else 200
    if path == "/api/apply/cancel":
        return a.request_cancel(), 200
    return {"error": "not found"}, 404
