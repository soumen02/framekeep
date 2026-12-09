"""Schedule bounded batches under one durable, immutable approval."""
import json
import shutil
import threading
import time
import uuid
from contextlib import closing

from . import batches, db, log, scope, video_time
from .apply import FINISHED, KINDS, Stop


def empty_results():
    return dict(removed=0, imported=0, merged=0, archived=0, albums=0, failed=[])


def combine(receipts):
    result = empty_results()
    for receipt in receipts:
        for key in result:
            result[key] += receipt.get(key, [] if key == "failed" else 0)
    return result


def targets(window, kind):
    identities = window["identities"]
    if kind == "album":
        return [(kind, identities[aid][0], album) for album, members in window["draft_members"].items()
                for aid in members]
    return [(kind, identities[row["id"]][0], 0) for row in window[scope.FIELDS[kind]]]


class Coordinator:
    def __init__(self, applier):
        self.a = applier
        self.id = None
        self.snapshot = None
        self.in_chunk = False
        self.timing_interrupted = False
        self.closing = threading.Event()
        self.interval = 3.0
        self.storage_requirements = []
        self.unlisted_imports = 0
        self.last_selection = 0.0

    def view(self, *, include_results=True):
        status = self.snapshot
        # Keep the episode ID for reconnects. Only display the iPhone reclaim
        # instruction after eligibility has confirmed an actual storage pause.
        if (status and status.get("storage_alert") and status["storage_alert"]["device"] == "iPhone"
                and status["state"] != "waiting_storage"):
            status = {**status, "storage_alert": None}
        if status and self.in_chunk:
            chunk = self.a.now
            current = {**status, "state": chunk["state"], "message": chunk["message"]}
            live = chunk["results"]
            completed = live["imported"] + live["removed"]
            current["progress"] = {**status["progress"], "done": min(status["progress"]["total"],
                                                                      status["progress"]["done"] + completed)}
            if include_results:
                current["results"] = combine((status["results"], chunk["results"]))
            if not self.a.link.connected:
                current.update(state="waiting_phone", message="Reopen Framekeep Link to continue the approved run.")
            return current
        return status

    def restore(self, conn):
        row = conn.execute("SELECT * FROM apply_run ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            return
        if row["state"] in FINISHED and conn.execute(
                "SELECT 1 FROM batch WHERE run_id IS NULL AND started_at>? LIMIT 1", (row["started_at"],)).fetchone():
            return
        self.load(conn, row)
        if row["state"] not in FINISHED:
            if row["stop_requested"]:
                self.publish(conn, "cancelled", "The approved run was stopped.")
            elif self.a.link:
                with self.a.link.lock:
                    self.a.link.need_manifest = True
                    self.a.link.wake.set()
                self.launch()
            else:
                self.publish(conn, "waiting_phone", "Open Framekeep Link to continue this run.")

    def load(self, conn, row):
        self.id = row["id"]
        self.storage_requirements = []
        self.unlisted_imports = 0
        self.manifest = json.loads(row["manifest"])
        self.kinds = json.loads(row["kinds"])
        self.snapshot = {"run_id": self.id, "batch": None, "state": row["state"], "message": row["message"],
                         "results": empty_results(), "progress": {"done": 0, "total": row["total"]},
                         "storage_alert": json.loads(row["storage_alert"] or "null")}
        self.receipts(conn)
        if self.a.link:
            self.a.link.run_progress = lambda: self.view(include_results=False)

    def receipts(self, conn):
        results = []
        last = None
        for batch in conn.execute("SELECT id,results,message FROM batch WHERE run_id=? ORDER BY id", (self.id,)):
            last = batch["id"]
            if batch["results"]:
                results.append(json.loads(batch["results"]))
            else:
                # A process stopped between the write and the batch receipt. Only count journaled outcomes.
                receipt = empty_results()
                for step, field in (("import", "imported"), ("delete", "removed"), ("album", "albums"), ("merge", "merged")):
                    receipt[field] = conn.execute("SELECT COUNT(*) FROM ledger WHERE batch_id=? AND step=? AND event='done'",
                                                  (last, step)).fetchone()[0]
                completed = {(r["step"], r["asset_key"]) for r in conn.execute(
                    "SELECT step,asset_key FROM ledger WHERE batch_id=? AND event='done'", (last,))}
                for item in conn.execute("SELECT asset_key,kind FROM run_attempt WHERE batch_id=?", (last,)):
                    step = {"shrink": "import", "remove": "delete", "replaced": "delete", "album": "album"}[item["kind"]]
                    if (step, item["asset_key"]) not in completed:
                        receipt["failed"].append({"key": item["asset_key"], "why":
                            "The Mac restarted during this batch. Check its receipt before retrying."})
                conn.execute("UPDATE batch SET results=? WHERE id=?", (json.dumps(receipt), last))
                results.append(receipt)
        conn.commit()
        done = conn.execute("SELECT COUNT(*) FROM run_attempt WHERE run_id=?", (self.id,)).fetchone()[0]
        video = video_time.status(conn, self.id, self.manifest["shrink"]) if "shrink" in self.kinds else None
        self.snapshot = {**self.snapshot, "batch": last, "results": combine(results), "video_estimate": video,
                         "progress": {**self.snapshot["progress"], "done": done}}

    def start(self, kinds, token):
        a = self.a
        if not isinstance(kinds, list) or not kinds or any(k not in KINDS for k in kinds):
            return {"error": "Choose valid changes for the run."}
        kinds = [k for k in KINDS if k in kinds]
        if not a.link:
            return {"error": "Connect the phone to approve this run."}
        with a.guard, a.link.lock, closing(db.connect(a.ws)) as conn:
            if a.thread and a.thread.is_alive():
                return {"error": "A batch is already running."}
            if not a.link.connected or not batches.supported(a.link.device) or not a._can_change(a.link.device):
                return {"error": "Connect an updated Framekeep Link to approve this run."}
            if a.link.need_manifest or a.link.bad_lists:
                return {"error": "Wait for Framekeep Link to finish reading the library, then review again."}
            conn.execute("BEGIN IMMEDIATE")
            plan, manifest = scope.capture(conn, a)
            if token != plan["review_token"]:
                return {"error": "The reviewed changes are out of date. Open Review and Apply again."}
            scope.pin_albums(conn, manifest, kinds)
            total = sum(len(manifest[k]) for k in kinds if k != "album")
            if "album" in kinds:
                total += sum(len(d["members"]) for d in manifest["album"].values())
            if "replaced" in kinds and "shrink" in kinds:
                total += len(manifest["shrink"].keys() - manifest["replaced"].keys())
            if not total:
                return {"error": "There are no approved items for these choices."}
            conn.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('batch.mac_free_at_start',?)",
                         (str(shutil.disk_usage(a.ws).free),))
            run = conn.execute("INSERT INTO apply_run(started_at,kinds,manifest,total,state,message) "
                               "VALUES(?,?,?,?,'sending','Starting the approved run.')",
                               (time.time(), json.dumps(kinds), json.dumps(manifest), total)).lastrowid
            conn.commit()
            self.load(conn, conn.execute("SELECT * FROM apply_run WHERE id=?", (run,)).fetchone())
            self.launch()
            return a.status(conn)

    def launch(self):
        a = self.a
        a.cancel.clear()
        a.thread = threading.Thread(target=self.work, name="approved-photo-run", daemon=True)
        a.thread.start()

    def publish(self, conn, state, message, alert=None):
        status = self.snapshot
        if (state, message, alert) == (status["state"], status["message"], status["storage_alert"]):
            return
        conn.execute("UPDATE apply_run SET state=?,message=?,storage_alert=? WHERE id=?",
                     (state, message, json.dumps(alert) if alert else None, self.id))
        conn.commit()
        self.snapshot = {**status, "state": state, "message": message, "storage_alert": alert}
        if self.a.link:
            self.a.link.wake.set()

    def alert(self, device):
        current = self.snapshot["storage_alert"]
        if device == "iPhone":
            message = "The next transfer needs more room in Framekeep Link’s iPhone storage budget."
            if self.snapshot["results"]["removed"]:
                message += " In Photos → Recently Deleted, review the originals you are ready to erase permanently."
        else:
            message = "Framekeep is near its Mac workspace storage budget. Free space on the workspace volume."
        episode = current["id"] if current and current["device"] == device else uuid.uuid4().hex
        return {"id": episode, "device": device,
                "message": message + " The run resumes automatically when the next transfer fits."}

    def claim(self, conn, entries):
        conn.executemany("INSERT OR IGNORE INTO run_attempt(run_id,kind,asset_key,album_id,batch_id) VALUES(?,?,?,?,?)",
                         [(self.id, *entry, self.a.now["batch"]) for entry in entries])

    def defer_for_storage(self, conn, step, asset, detail):
        # A transfer selected with sufficient headroom may be refused after selection.
        # Repeated contradictions between live room and actual transfers remain per-item failures.
        count = conn.execute("SELECT COUNT(*) FROM ledger l JOIN batch b ON b.id=l.batch_id "
                             "WHERE b.run_id=? AND l.asset_key=? AND l.step=? AND l.event='deferred'",
                             (self.id, asset["key"], step)).fetchone()[0]
        if count >= 2:
            return False
        if step == "import":
            # Only a definite pre-write refusal may release a delivered import for retry.
            conn.execute("DELETE FROM run_attempt WHERE run_id=? AND kind='shrink' AND asset_key=?",
                         (self.id, asset["key"]))
        self.a._log(conn, self.a.now["batch"], step, "deferred", asset, detail)
        return True

    def exclusions(self, conn):
        excluded = {tuple(r) for r in conn.execute("SELECT kind,asset_key,album_id FROM run_attempt WHERE run_id=?", (self.id,))}
        if "shrink" in self.kinds and "replaced" in self.kinds:
            verified = {r[0] for r in conn.execute(
                "SELECT i.asset_key FROM run_import i JOIN replacement r ON r.asset_key=i.asset_key "
                "AND r.tag=i.tag AND r.new_key=i.new_key AND r.out_sha256=i.digest WHERE i.run_id=? AND r.state='verified'",
                (self.id,))}
            excluded.update(("replaced", key, 0) for key in self.manifest["shrink"]
                            if key not in verified and key not in self.manifest["replaced"])
        return excluded

    def refresh_library(self):
        # Caller owns the link lock. On engine restart restore() always requests a full list.
        self.a.link.dirty = self.a.link.need_manifest = True
        self.a.link.wake.set()
        self.unlisted_imports = 0

    def next_chunk(self, conn):
        a, link = self.a, self.a.link
        with link.lock:
            if not link.connected or not link.device:
                self.publish(conn, "waiting_phone", "Reopen Framekeep Link to continue the approved run.", self.snapshot["storage_alert"])
                return
            if not batches.supported(link.device):
                raise Stop("failed", "The reconnected phone needs an updated Framekeep Link.")
            if link.bad_lists >= 3:
                raise Stop("failed", "Framekeep Link could not confirm a complete library listing.")
            if link.need_manifest:
                self.publish(conn, "refreshing", "Framekeep Link is refreshing the Photos library. Cleanup will continue automatically.", self.snapshot["storage_alert"])
                return
            if (link.fetch_queue or any(f.get("state") == "fetching" for f in link.fetches.values())
                    or conn.execute("SELECT 1 FROM shrink_job WHERE status='running' LIMIT 1").fetchone()):
                self.publish(conn, "preparing", "Waiting for the current media job to finish.", self.snapshot["storage_alert"])
                return
            # A storage pause can last hours. Check only the two devices' room between full
            # eligibility checks, while periodically picking up edits made during the pause.
            if (self.snapshot["state"] == "waiting_storage" and not self.unlisted_imports
                    and self.storage_requirements and time.monotonic() - self.last_selection < 30):
                mac_room, phone_room = batches.room(conn, a.ws), link.device["batch_room"]
                if all(mac_room < mac or phone_room < phone for mac, phone in self.storage_requirements):
                    return
            self.storage_requirements = []
            self.last_selection = time.monotonic()
            low_phone = link.device["batch_room"] < batches.GB
            episode_key = f"run.{self.id}.low_phone_removal"
            grouped = db.get_meta(conn, episode_key) == "1"
            if grouped and not low_phone:
                db.set_meta(conn, episode_key, "0")
                conn.commit()
                grouped = False
            first_low_group = low_phone and not grouped and "replaced" in self.kinds
            if first_low_group and self.unlisted_imports:
                self.refresh_library()
                return
            conn.execute("BEGIN IMMEDIATE")
            window = scope.select(conn, a, self.manifest, self.kinds, execution=True, excluded=self.exclusions(conn))
            # Offer one group at the low-water crossing. While it stays low, let
            # smaller transfers finish without a new Photos prompt for each one.
            drain_originals = first_low_group or not window["shrinks"]
            order = ("remove", "album", "replaced", "shrink") if drain_originals else ("remove", "album", "shrink", "replaced")
            for kind in order:
                if kind not in self.kinds:
                    continue
                entries = targets(window, kind)
                if entries:
                    break
            else:
                kind = None
            # A larger clip can be deferred while the selected clips still fit.
            # Reconcile before changing operation or waiting for more space.
            if self.unlisted_imports and kind != "shrink":
                conn.rollback()
                self.refresh_library()
                return
            if kind is None:
                conn.rollback()
                device = window.get("storage_device")
                if device:
                    self.storage_requirements = window["storage_requirements"]
                    alert = self.alert(device)
                    # Framekeep Link shows Recently Deleted instructions for an iPhone
                    # alert. Only send that alert after an acknowledged removal.
                    actionable = device != "iPhone" or self.snapshot["results"]["removed"] > 0
                    self.publish(conn, "waiting_storage", alert["message"], alert if actionable else None)
                    return
                remaining = self.snapshot["progress"]["total"] - self.snapshot["progress"]["done"]
                message = "Finished the approved run."
                if remaining == 1:
                    message += " 1 approved action was no longer eligible."
                elif remaining:
                    message += f" {remaining} approved actions were no longer eligible."
                if self.snapshot["results"]["failed"]:
                    message += " See the items that need attention."
                if self.snapshot["results"]["removed"]:
                    message += " Removed items are in Recently Deleted."
                raise Stop("done", message)
            if kind in ("remove", "replaced") and link.dirty:
                # A completed manifest can still be waiting for duplicate analysis and regrouping.
                conn.rollback()
                self.publish(conn, "refreshing", "Checking the refreshed library before removing originals.", self.snapshot["storage_alert"])
                link.wake.set()
                return
            batch = conn.execute("INSERT INTO batch(run_id,started_at,state,kinds,archive) VALUES(?,?,'sending',?,0)",
                                 (self.id, time.time(), kind)).lastrowid
            conn.commit()
            a.window = window
            a.reread = False
            a._archiving = False
            a.now = {"batch": batch, "kind": kind, "state": "sending", "message": "Checking this batch on the phone.",
                     "results": empty_results(), "progress": {"done": 0, "total": 0}}
            link.batch_floor = batches.free_floor(conn)
            link.batch_sources = {r["id"]: r["src_bytes"] for r in window["shrinks"] if not r["ready"] and kind == "shrink"}
            near = None
            if window.get("storage_device") == "Mac" or (
                    window["mac_room"] < batches.GB and any(not r["ready"] for r in window["shrinks"])):
                near = "Mac"
            self.publish(conn, "sending", "Working through the approved run.", self.alert(near) if near else None)
            self.snapshot = {**self.snapshot, "batch": batch}
            self.in_chunk = True
        return batch, kind, entries

    def chunk(self, conn, batch, kind, entries):
        a = self.a
        state, message = "done", ""
        connection = a.link.hellos
        self.timing_interrupted = False
        started = time.monotonic()
        try:
            message = a._do(conn, batch, [kind], False)
            self.claim(conn, entries)
        except Stop as exc:
            state, message = exc.state, exc.message
            raise
        except Exception as exc:
            conn.rollback()
            state, message = "failed", str(exc)
            raise
        finally:
            try:
                clean_video = (kind == "shrink" and state == "done" and not a.now["results"]["failed"]
                               and a.now["results"]["imported"] == len(entries) and a.link.connected
                               and connection == a.link.hellos)
                conn.execute("UPDATE batch SET video_seconds=? WHERE id=?",
                             (time.monotonic() - started if clean_video and not self.timing_interrupted else None, batch))
                conn.execute("UPDATE batch SET state=?,finished_at=?,message=?,results=? WHERE id=?",
                             (state if state in FINISHED else "failed", time.time(), message, json.dumps(a.now["results"]), batch))
                if kind == "replaced" and a.now["results"]["removed"] and a.window["phone_room"] < batches.GB:
                    db.set_meta(conn, f"run.{self.id}.low_phone_removal", "1")
                conn.commit()
            finally:
                conn.rollback()
                with a.link.lock:
                    a.link.batch_sources = None
                    if kind == "shrink":
                        self.unlisted_imports += a.now["results"]["imported"]
                    if (a.reread or self.unlisted_imports >= batches.ITEM_LIMIT
                            or (self.unlisted_imports and (state != "done" or a.link.need_manifest))):
                        self.refresh_library()
                    a.link.wake.set()
                self.in_chunk = False
                a.window = None
            self.receipts(conn)

    def work(self):
        a = self.a
        with closing(db.connect(a.ws)) as conn:
            try:
                while not self.closing.is_set():
                    if a.cancel.is_set():
                        raise Stop("cancelled", "Stopped the approved run. Completed changes are in the receipt.")
                    chunk = self.next_chunk(conn)
                    if chunk:
                        try:
                            self.chunk(conn, *chunk)
                        except Stop as exc:
                            if exc.state == "reselect":
                                continue
                            if exc.state != "waiting_storage":
                                raise
                            if exc.message == "iPhone":
                                # A definite pre-write refusal updates the live room.
                                # Recheck eligible originals before asking for space.
                                continue
                            alert = self.alert(exc.message)
                            self.publish(conn, exc.state, alert["message"], alert)
                        else:
                            continue
                    a.cancel.wait(self.interval)
            except Stop as exc:
                conn.rollback()
                if self.closing.is_set() and not a.cancel.is_set() and exc.state == "interrupted":
                    return
                if a.cancel.is_set():
                    self.publish(conn, "cancelled", "Stopped the approved run. Completed changes are in the receipt.")
                else:
                    self.publish(conn, exc.state, exc.message)
            except Exception as exc:
                conn.rollback()
                log.problem("apply", "automatic run stopped", detail=str(exc))
                self.publish(conn, "failed", f"The approved run stopped: {exc}")
            finally:
                with a.link.lock:
                    if self.unlisted_imports:
                        self.refresh_library()
