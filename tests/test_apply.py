"""Applying changes, against a stand-in phone that keeps a made-up library and really changes it."""
from __future__ import annotations

import hashlib
import json
import threading
import time
import urllib.request
from pathlib import Path

import pytest

from photocleaner import apply as apply_api
from photocleaner import db, fixtures, media, scan, server
from photocleaner.apply import Applier
from photocleaner.link import Link
from test_link import FakePhone, jpeg

T0 = 1_780_000_000


class LivePhone(FakePhone):
    """Polls the Mac on its own thread, like the app, and carries out the changes it is sent."""

    def __init__(self, link: Link):
        super().__init__(link)
        self.albums: dict[str, dict] = {}       # id -> {title, members, can_add}
        self.journal: dict[str, str] = {}
        self.ops: list[dict] = []               # every change command received, in order
        self.decline = False                    # tap "Don't Allow" on the removal dialog
        self.lose: set[str] = set()             # ops whose answer never reaches the Mac (once)
        self.corrupt: set[str] = set()          # items whose bytes are damaged on the way to the Mac
        self.imports = 0
        self.app = "0.2"
        self.paused = threading.Event()
        self.stop = False
        self.thread: threading.Thread | None = None

    # -- the made-up library
    def add_video(self, key: str, path: Path, *, created: float, **extra):
        info = media.analyse_video(path, None)
        data = path.read_bytes()
        self.library[key] = {
            "rec": {"id": key, "type": "video", "created": created, "modified": created, "w": info["width"],
                    "h": info["height"], "duration": info["duration"], "subtypes": [], "favorite": False,
                    "edited": False, **extra, "resources": [{"type": "video", "name": f"{key}.mov", "size": len(data)}]},
            "files": [data], "preview": jpeg(40 + len(self.library))}

    def album(self, aid: str, title: str, members: list[str], can_add=True):
        self.albums[aid] = {"title": title, "members": set(members), "can_add": can_add}

    def rec(self, key: str) -> dict:
        refs = [{"id": a, "title": v["title"], "can_add": v["can_add"]}
                for a, v in self.albums.items() if key in v["members"]]
        return {**self.library[key]["rec"], "albums": [r["title"] for r in refs], "album_refs": refs}

    # -- the loop
    def start(self):
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        self.call({"op": "hello", "name": "Test iPhone", "os": "27.2", "access": "full", "free": 5 << 30,
                   "capacity": 9 << 30, "app": self.app})
        while not self.stop:
            if self.paused.is_set():
                time.sleep(0.01)
                continue
            cmd = self.call({"op": "poll"})
            self.commands.append(cmd["cmd"])
            if cmd["cmd"] == "wait":
                time.sleep(0.01)
            elif cmd["cmd"] == "manifest":
                self.call({"op": "manifest", "last": True, "access": "full"},
                          json.dumps([self.rec(k) for k in self.library]).encode())
            elif cmd["cmd"] == "renditions":
                for key in cmd["ids"]:
                    item = self.library.get(key)
                    if not item:
                        self.call({"op": "rendition", "id": key, "error": "No longer in the library."})
                        continue
                    header = {"op": "rendition", "id": key}
                    if item["rec"]["type"] == "video":
                        header["video"] = {"codec": "avc1", "fps": 30, "audio_tracks": 1, "video_tracks": 1}
                    self.call(header, item["preview"])
            elif cmd["cmd"] == "hash":
                self.call({"op": "hashes", "results": [
                    {"id": i["id"], "idx": i["idx"], "bytes": len(self.library[i["id"]]["files"][i["idx"]]),
                     "sha256": hashlib.sha256(self.library[i["id"]]["files"][i["idx"]]).hexdigest()}
                    for i in cmd["items"] if i["id"] in self.library]})
            elif cmd["cmd"] == "fetch":
                self.fetch(cmd)
            elif cmd["cmd"] == "apply":
                self.ops.append(cmd)
                reply, payload = self.change(cmd)
                if cmd["op"] in self.lose:
                    self.lose.discard(cmd["op"])    # the change happened; the answer is lost
                else:
                    self.call({"op": "applied", "step": cmd["step"], **reply}, payload)

    def fetch(self, cmd):
        problem = None
        for idx in cmd["idx"]:
            data = self.library[cmd["id"]]["files"][idx]
            sent = bytes([data[0] ^ 0xFF]) + data[1:] if cmd["id"] in self.corrupt else data
            reply = self.call({"op": "chunk", "id": cmd["id"], "idx": idx, "offset": 0, "total": len(data),
                               "last": True, "sha256": hashlib.sha256(data).hexdigest()}, sent)
            if reply.get("error"):
                problem = reply["error"]
                break
        self.call({"op": "fetched", "id": cmd["id"], **({"error": problem} if problem else {})})

    # -- the changes
    def change(self, cmd) -> tuple[dict, bytes]:
        op = cmd["op"]
        if op == "check":
            found = [self.rec(k) for k in cmd["ids"] if k in self.library]
            return {"ok": True, "missing": [k for k in cmd["ids"] if k not in self.library]}, json.dumps(found).encode()
        if op == "album":
            aid = self.journal.get(cmd["tag"])
            if aid is None:  # always a new album, whatever is already called this
                aid = self.journal[cmd["tag"]] = f"AL-new-{len(self.albums)}"
                self.album(aid, cmd["name"], [])
            self.albums[aid]["members"] |= {k for k in cmd["ids"] if k in self.library}
            return {"ok": True, "album_id": aid, "added": len(self.albums[aid]["members"] & set(cmd["ids"]))}, b""
        if op == "merge":
            key = cmd["survivor"]
            if key not in self.library:
                return {"ok": False, "error": "The copy that should stay is no longer in the library."}, b""
            added = []
            for aid in cmd["album_ids"]:
                if self.albums[aid]["can_add"]:
                    self.albums[aid]["members"].add(key)
                    added.append(aid)
            if cmd["favorite"]:
                self.library[key]["rec"]["favorite"] = True
                self.library[key]["rec"]["modified"] += 1     # marking a favourite counts as a change on the phone
            return {"ok": True, "added": added}, json.dumps([self.rec(key)]).encode()
        if op == "import_video":
            return self.import_video(cmd), b""
        if op == "delete":
            if self.decline:
                return {"ok": False, "cancelled": True, "error": "User cancelled [PHPhotosErrorDomain 3072]"}, b""
            deleted, skipped = [], []
            for key in cmd["ids"]:
                if key not in self.library:
                    skipped.append({"id": key, "why": "It is no longer in the library this app can see."})
                elif cmd["expect"].get(key) != self.library[key]["rec"]["modified"]:
                    skipped.append({"id": key, "why": "It changed on the phone after you reviewed it."})
                else:
                    del self.library[key]
                    for a in self.albums.values():
                        a["members"].discard(key)
                    deleted.append(key)
            return {"ok": True, "deleted": deleted, "skipped": skipped}, b""
        return {"ok": False, "error": "unknown"}, b""

    def import_video(self, cmd) -> dict:
        orig = self.library.get(cmd["original"])
        if not orig:
            return {"ok": False, "error": "The original is no longer in the library."}
        key = self.journal.get(cmd["tag"])
        reused = key is not None
        if key is None:
            data, offset = b"", 0
            while True:
                raw = self.link.handle(self.link.seal({"op": "download", "token": cmd["token"], "offset": offset,
                                                       "ts": time.time()}))
                head, block = self.link.open(raw)
                if head.get("error"):
                    return {"ok": False, "error": head["error"]}
                data += block
                offset += len(block)
                if head["last"]:
                    break
            if hashlib.sha256(data).hexdigest() != cmd["sha256"] or len(data) != cmd["total"]:
                return {"ok": False, "error": "The smaller copy did not arrive intact, so it was not saved."}
            self.imports += 1
            key = self.journal[cmd["tag"]] = f"NEW-{self.imports}"
            tmp = self.link.ws / f"phone-{key}.mov"
            tmp.write_bytes(data)
            info = media.analyse_video(tmp, None)
            tmp.unlink()
            o = orig["rec"]
            self.library[key] = {
                "rec": {"id": key, "type": "video", "created": o["created"], "modified": time.time(), "w": info["width"],
                        "h": info["height"], "duration": info["duration"], "subtypes": [], "favorite": o["favorite"],
                        "edited": False, "resources": [{"type": "video", "name": cmd["name"], "size": len(data)}]},
                "files": [data], "preview": orig["preview"]}
            for a in self.albums.values():
                if cmd["original"] in a["members"]:
                    a["members"].add(key)
        r = self.library[key]["rec"]
        return {"ok": True, "reused": reused, "albums_added": [], "albums_failed": [],
                "new": {"id": key, "created": r["created"], "duration": r["duration"], "w": r["w"], "h": r["h"],
                        "favorite": r["favorite"], "playable": True}}


class World:
    def __init__(self, tmp_path: Path, clips: dict):
        self.ws = tmp_path / "ws"
        self.archive = tmp_path / "archive"
        self.link = Link(self.ws, 0)
        self.link.idle_wait = 0.02
        self.phone = p = LivePhone(self.link)
        same = jpeg(1)
        p.add("A", same, created=T0)
        p.add("B", same, created=T0 + 5, favorite=True)                # the favourite in an album: the one that stays
        p.add("C", jpeg(2), created=T0 + 100)
        p.add("D", jpeg(3), created=T0 + 200, subtypes=["screenshot"])
        for i in range(3):                                             # a burst
            p.add(f"E{i}", jpeg(9, shift=(i * 5, i * 2), nudge=i * 12), created=T0 + 300 + i)
        p.add_video("V", clips["big"], created=T0 + 400, favorite=True)
        p.album("AL1", "Lisbon", ["B", "V"])
        self.clips = clips
        self.conn = db.connect(self.ws)
        self.ap = Applier(self.ws, self.link, archive_root=self.archive)
        p.start()
        self.settle()

    def settle(self, timeout=30):
        """Wait until the Mac has read the library and has nothing left to ask for."""
        end = time.time() + timeout
        while time.time() < end:
            if self.link.device is not None and not self.link.need_manifest and self.link.stage == "ready" \
                    and "wait" in self.phone.commands[-2:]:
                self.conn.commit()
                return
            time.sleep(0.02)
        raise AssertionError(f"the Mac never settled: {self.link.stage}")

    def id(self, key: str) -> int:
        return self.conn.execute("SELECT id FROM asset WHERE key=?", (key,)).fetchone()["id"]

    def has(self, key: str) -> bool:
        return self.conn.execute("SELECT 1 FROM asset WHERE key=?", (key,)).fetchone() is not None

    def tick(self, *keys, action="remove", preset=None):
        return db.decide(self.conn, [self.id(k) for k in keys], action, preset)

    def run(self, kinds, archive=True, timeout=40) -> dict:
        out = self.ap.start(kinds, archive)
        assert "batch" in out, out
        done = self.ap.wait(timeout)
        assert not self.ap.thread.is_alive(), "the batch never finished"
        self.phone.commands.clear()
        self.settle()
        return done

    def sent(self, op: str) -> list[dict]:
        return [c for c in self.phone.ops if c["op"] == op]

    def archived(self) -> dict[str, dict]:
        path = self.archive / "manifest.jsonl"
        return {r["key"]: r for r in map(json.loads, path.read_text().splitlines())} if path.exists() else {}

    def ready_copy(self, preset="720") -> Path:
        """A finished smaller copy of V, as the shrink step leaves it."""
        out = self.ws / "derived" / f"{self.id('V')}-{preset}.mov"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(self.clips["small"].read_bytes())
        self.conn.execute("INSERT OR REPLACE INTO shrink_job(asset_id, preset, status, out_path, out_bytes) "
                          "VALUES(?,?,'ready',?,?)", (self.id("V"), preset, str(out), out.stat().st_size))
        self.conn.commit()
        self.tick("V", action="shrink", preset=preset)
        return out

    def close(self):
        self.phone.stop = True
        self.phone.thread.join(5)
        self.conn.close()


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    base = tmp_path_factory.mktemp("clips")
    fixtures.save_video(base / "big.mov", seconds=2, size="1280x720", mbps=4)
    fixtures.save_video(base / "small.mov", seconds=2, size="640x360", mbps=1)
    return {"big": base / "big.mov", "small": base / "small.mov"}


@pytest.fixture()
def w(tmp_path, clips):
    world = World(tmp_path, clips)
    yield world
    world.close()


def reasons(done: dict) -> dict[str, str]:
    return {f["key"]: f["why"] for f in done["results"]["failed"]}


def test_removal_with_archive(w):
    originals = {k: w.phone.library[k]["files"][0] for k in "ACD"}
    w.tick("C", "D")                                    # A is the exact copy, already ticked
    plan = w.ap.plan(w.conn)
    assert {r["key"] for r in plan["removals"]} == {"A.jpg", "C.jpg", "D.jpg"} and plan["connected"]
    assert plan["remove_bytes"] == sum(len(d) for d in originals.values()) == plan["archive"]["bytes_needed"]
    assert next(r for r in plan["removals"] if r["key"] == "A.jpg")["reason"] == "Exact copy of B.jpg"
    assert plan["archive"] == {"default_on": True, "path": str(w.archive), "bytes_needed": plan["remove_bytes"]}
    previews = [w.ws / "previews" / scan.preview_name(k) for k in "ACD"]
    assert all(p.is_file() for p in previews)

    done = w.run(["remove"])
    assert done["state"] == "done" and done["results"]["removed"] == 3 and done["results"]["failed"] == []
    assert "Recently Deleted" in done["message"]
    assert set(w.phone.library) == {"B", "E0", "E1", "E2", "V"}
    assert len(w.sent("delete")) == 1 and set(w.sent("delete")[0]["ids"]) == {"A", "C", "D"}   # one dialog
    rows = w.archived()
    assert set(rows) == {"A", "C", "D"}
    for key, data in originals.items():
        res = rows[key]["resources"][0]
        assert res["sha256"] == hashlib.sha256(data).hexdigest() and res["role"] == "photo"
        assert (w.archive / res["path"]).read_bytes() == data
        assert rows[key]["name"] == f"{key}.jpg" and rows[key]["taken_at"] >= T0
    assert not any(w.has(k) for k in "ACD") and not any(p.exists() for p in previews)
    assert w.conn.execute("SELECT COUNT(*) FROM archive_item").fetchone()[0] == 3
    steps = [(r["step"], r["event"]) for r in w.conn.execute("SELECT step, event FROM ledger WHERE asset_key='C' ORDER BY id")]
    assert steps == [("archive", "done"), ("delete", "intent"), ("delete", "done")]   # intent before, outcome after
    assert w.ap.status(w.conn)["history"][0]["state"] == "done"
    assert not any((w.ws / "scratch").rglob("*.jpg"))      # the staging copies are gone too


def test_declining_on_the_phone_removes_nothing(w):
    w.tick("C", "D")
    w.phone.decline = True
    done = w.run(["remove"])
    assert done["state"] == "cancelled" and done["results"]["removed"] == 0 and "Nothing was removed" in done["message"]
    assert {"A", "C", "D"} <= set(w.phone.library) and all(w.has(k) for k in "ACD")
    assert w.archived() == {} and not [f for f in w.archive.rglob("*") if f.is_file()]    # no copies left lying about
    assert w.conn.execute("SELECT COUNT(*) FROM decision WHERE action='remove'").fetchone()[0] == 3   # still staged
    assert w.conn.execute("SELECT COUNT(*) FROM ledger WHERE step='delete' AND event='cancelled'").fetchone()[0] == 3


def test_an_item_changed_since_review_is_skipped(w):
    w.tick("C", "D")
    w.phone.library["C"]["rec"]["modified"] += 60          # edited on the phone after the review
    done = w.run(["remove"])
    assert done["state"] == "done" and done["results"]["removed"] == 2
    assert reasons(done) == {"C.jpg": apply_api.CHANGED}
    assert "C" in w.phone.library and "C" not in w.sent("delete")[0]["ids"]
    assert "C" not in w.archived()


def test_a_protected_item_is_never_sent(w):
    w.tick("C", "D")
    stale = w.ap.plan(w.conn)                              # what the Apply screen was showing
    w.tick("C", action=None)
    w.tick("C", action="protect")
    assert w.tick("C")["refused"] == [w.id("C")]
    assert "C.jpg" not in {r["key"] for r in w.ap.plan(w.conn)["removals"]}
    w.ap.plan = lambda conn: stale                         # even a stale list cannot get it removed
    done = w.run(["remove"])
    assert "C" in w.phone.library and "C" not in w.sent("delete")[0]["ids"] and "C" not in w.archived()
    assert reasons(done) == {"C.jpg": "It is protected."}
    assert done["results"]["removed"] == 2


def test_a_group_with_no_survivor_is_blocked(w):
    w.tick("E0", "E1", "E2", "D")
    plan = w.ap.plan(w.conn)
    assert len(plan["blocked"]) == 1 and set(plan["blocked"][0]["ids"]) == {w.id(f"E{i}") for i in range(3)}
    assert {r["key"] for r in plan["removals"] if r["blocked"]} == {"E0.jpg", "E1.jpg", "E2.jpg"}
    assert plan["remove_bytes"] == sum(r["bytes"] for r in plan["removals"] if not r["blocked"])
    done = w.run(["remove"])
    assert {"E0", "E1", "E2"} <= set(w.phone.library) and set(w.sent("delete")[0]["ids"]) == {"A", "D"}
    assert all(reasons(done)[f"E{i}.jpg"] == apply_api.NO_SURVIVOR for i in range(3))


def test_an_exact_copy_hands_its_albums_and_favourite_to_the_survivor(w):
    w.tick("A", action="keep")                             # you would rather keep A
    w.tick("B")                                            # B is the favourite, and the one in the album
    assert not w.phone.library["A"]["rec"]["favorite"] and "A" not in w.phone.albums["AL1"]["members"]
    done = w.run(["remove"])
    assert done["state"] == "done" and done["results"] == {**done["results"], "removed": 1, "merged": 1, "failed": []}
    ops = [c["op"] for c in w.phone.ops]
    assert ops.index("merge") < ops.index("delete")
    merge = w.sent("merge")[0]
    assert (merge["survivor"], merge["favorite"], merge["album_ids"]) == ("A", True, ["AL1"])
    assert "B" not in w.phone.library and w.phone.library["A"]["rec"]["favorite"]
    assert w.phone.albums["AL1"]["members"] == {"A", "V"}
    row = w.conn.execute("SELECT favorite, albums FROM asset WHERE key='A'").fetchone()
    assert row["favorite"] == 1 and json.loads(row["albums"]) == ["Lisbon"]


def test_a_copy_in_an_album_that_cannot_be_changed_is_left_alone(w):
    w.phone.albums["AL1"]["can_add"] = False               # the Mac learns this when it re-checks, not before
    w.tick("A", action="keep")
    w.tick("B")
    done = w.run(["remove"])
    assert "B" in w.phone.library and not w.sent("merge") and not w.sent("delete")
    assert "cannot be changed" in reasons(done)["B.jpg"]


def test_a_damaged_archive_copy_drops_that_item(w):
    w.tick("C", "D")
    w.phone.corrupt = {"C"}
    done = w.run(["remove"])
    assert done["state"] == "done" and done["results"]["removed"] == 2 and done["results"]["archived"] == 2
    assert "C" in w.phone.library and "C" not in w.sent("delete")[0]["ids"]
    assert "could not be archived" in reasons(done)["C.jpg"] and set(w.archived()) == {"A", "D"}
    assert w.has("C")


def test_smaller_copy_then_separate_approval_to_remove_the_original(w):
    out = w.ready_copy()
    original = w.phone.library["V"]["files"][0]
    plan = w.ap.plan(w.conn)
    assert plan["shrinks"] == [{"id": w.id("V"), "key": "V.mov", "preset": "720", "src_bytes": len(original),
                                "out_bytes": out.stat().st_size, "ready": True}]
    assert plan["replaced"] == []

    done = w.run(["shrink"])
    assert done["state"] == "done" and done["results"]["imported"] == 1 and done["results"]["failed"] == []
    assert "V" in w.phone.library, "saving a copy must not touch the original"
    copy = w.phone.library["NEW-1"]
    assert copy["rec"]["created"] == w.phone.library["V"]["rec"]["created"]      # it sits where the original sits
    assert copy["rec"]["favorite"] and "NEW-1" in w.phone.albums["AL1"]["members"]
    assert copy["files"][0] == out.read_bytes()
    assert copy["rec"]["resources"][0]["name"].startswith("V-pc")
    rep = w.conn.execute("SELECT * FROM replacement").fetchone()
    assert (rep["state"], rep["new_key"], rep["asset_key"]) == ("verified", "NEW-1", "V")
    assert w.conn.execute("SELECT COUNT(*) FROM decision WHERE action='shrink'").fetchone()[0] == 0

    plan = w.ap.plan(w.conn)
    assert [r["key"] for r in plan["replaced"]] == ["V.mov"] and plan["shrinks"] == [] and w.has("NEW-1")
    done = w.run(["remove"])                               # approving removals does not cover the original
    assert "V" in w.phone.library

    done = w.run(["replaced"])
    assert done["state"] == "done" and done["results"]["removed"] == 1
    assert "V" not in w.phone.library and "NEW-1" in w.phone.library
    res = w.archived()["V"]["resources"][0]
    assert (w.archive / res["path"]).read_bytes() == original
    assert w.conn.execute("SELECT state FROM replacement").fetchone()["state"] == "original_removed"
    assert w.ap.plan(w.conn)["replaced"] == []


def test_the_original_stays_if_its_copy_has_gone(w):
    w.ready_copy()
    w.run(["shrink"])
    del w.phone.library["NEW-1"]                           # the copy was removed on the phone meanwhile
    done = w.run(["replaced"])
    assert "V" in w.phone.library and not w.sent("delete")
    assert "smaller copy is no longer in the library" in reasons(done)["V.mov"]


def test_a_lost_answer_never_saves_the_copy_twice(w):
    w.ready_copy()
    w.phone.lose = {"import_video"}
    w.ap.patience["import"] = 0.5
    done = w.run(["shrink"])
    assert done["results"]["imported"] == 0 and reasons(done) == {"V.mov": apply_api.UNKNOWN}
    assert w.phone.imports == 1                            # it did happen; the Mac just never heard
    rep = w.conn.execute("SELECT * FROM replacement").fetchone()
    assert rep["state"] == "ambiguous" and w.ap.plan(w.conn)["replaced"] == []
    assert w.conn.execute("SELECT event FROM ledger WHERE step='import' ORDER BY id").fetchall()[-1]["event"] == "ambiguous"

    done = w.run(["shrink"])                               # you press Apply again
    assert done["results"]["imported"] == 1 and done["results"]["failed"] == []
    assert w.phone.imports == 1 and sum(k.startswith("NEW") for k in w.phone.library) == 1
    assert [c["tag"] for c in w.sent("import_video")] == [rep["tag"]] * 2      # the same job, not a new one
    assert w.conn.execute("SELECT state, new_key FROM replacement").fetchone()["new_key"] == "NEW-1"


def test_a_draft_album_is_always_a_new_album(w):
    for name, keys in (("Lisbon", ["C", "D"]),):
        w.conn.execute("INSERT INTO album(name) VALUES(?)", (name,))
        album = w.conn.execute("SELECT id FROM album WHERE name=?", (name,)).fetchone()["id"]
        w.conn.executemany("INSERT INTO album_item VALUES(?,?)", [(album, w.id(k)) for k in keys])
    w.conn.commit()
    assert w.ap.plan(w.conn)["albums"] == [{"name": "Lisbon", "count": 2, "new": True, "same_title_exists": True}]
    done = w.run(["album"])
    assert done["state"] == "done" and done["results"]["albums"] == 1 and done["results"]["failed"] == []
    lisbons = {a: v for a, v in w.phone.albums.items() if v["title"] == "Lisbon"}
    assert len(lisbons) == 2 and lisbons["AL1"]["members"] == {"B", "V"}        # the old one is untouched
    assert next(v for a, v in lisbons.items() if a != "AL1")["members"] == {"C", "D"}
    # It is a running album now: it stays on the Mac, empty, and nothing more is offered for it.
    assert w.conn.execute("SELECT COUNT(*) FROM album").fetchone()[0] == 1
    assert w.conn.execute("SELECT COUNT(*) FROM album_item").fetchone()[0] == 0
    assert w.ap.plan(w.conn)["albums"] == []
    # Something filed in it later goes into the same album on the phone, not a third "Lisbon".
    w.conn.execute("INSERT INTO album_item VALUES(?,?)", (album, w.id("B")))
    w.conn.commit()
    again = w.run(["album"])
    assert again["state"] == "done" and again["results"]["failed"] == []
    lisbons = {a: v for a, v in w.phone.albums.items() if v["title"] == "Lisbon"}
    assert len(lisbons) == 2 and next(v for a, v in lisbons.items() if a != "AL1")["members"] == {"B", "C", "D"}
    assert set(w.phone.library) >= {"C", "D"} and not w.sent("delete")


def test_cancel_before_the_phone_is_asked(w):
    w.tick("C")
    w.phone.paused.set()
    time.sleep(0.1)
    assert "batch" in w.ap.start(["remove"], True)
    assert w.ap.start(["remove"], True) == {"error": "A batch is already running."}
    w.ap.request_cancel()
    done = w.ap.wait(10)
    assert done["state"] == "cancelled" and not w.phone.ops and not w.link.apply_queue
    w.phone.paused.clear()
    assert "C" in w.phone.library


def test_an_older_phone_app_is_refused_at_once(w):
    w.tick("C")
    w.link.device["app"] = "0.1"                           # the build that could only read
    assert w.ap.plan(w.conn)["needs_phone_update"] is True
    assert w.ap.start(["remove"], True) == {"error": apply_api.OLD_APP}
    assert not w.phone.ops and "C" in w.phone.library


def test_the_three_endpoints(tmp_path, clips):
    httpd = server.serve(tmp_path / "ws", 0, link_port=0)
    link = httpd.link
    link.idle_wait = 0.02
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    conn = db.connect(tmp_path / "ws")
    db.set_meta(conn, "archive_path", str(tmp_path / "archive"))
    conn.commit()
    phone = LivePhone(link)
    phone.add("C", jpeg(2), created=T0)
    phone.add("D", jpeg(3), created=T0 + 500)
    phone.start()

    def get(path):
        return json.loads(urllib.request.urlopen(base + path).read())

    def post(path, body):
        req = urllib.request.Request(base + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(req).read())

    end = time.time() + 20
    while time.time() < end and not (link.stage == "ready" and conn.execute("SELECT COUNT(*) FROM asset").fetchone()[0] == 2):
        time.sleep(0.02)
    post("/api/decide", {"asset_ids": [conn.execute("SELECT id FROM asset WHERE key='C'").fetchone()["id"]], "action": "remove"})
    plan = get("/api/apply/plan")
    assert set(plan) == {"connected", "removals", "remove_bytes", "albums", "shrinks", "replaced", "blocked", "archive",
                         "phone_free", "needs_phone_update"}
    assert plan["connected"] and plan["phone_free"] == 5 << 30 and set(plan["archive"]) == {"default_on", "path", "bytes_needed"}
    assert set(plan["removals"][0]) == {"id", "key", "kind", "bytes", "source", "reason", "blocked"}
    idle = get("/api/apply/status")
    assert idle["state"] == "idle" and idle["batch"] is None and idle["history"] == []

    batch = post("/api/apply", {"kinds": ["remove"], "archive": True})["batch"]
    while (status := get("/api/apply/status"))["state"] not in ("done", "failed", "cancelled") and time.time() < end:
        time.sleep(0.02)
    assert set(status) == {"batch", "state", "message", "progress", "results", "history"}
    assert (status["batch"], status["state"], status["progress"]) == (batch, "done", {"done": 3, "total": 3})
    assert status["results"] == {"removed": 1, "albums": 0, "imported": 0, "archived": 1, "merged": 0, "failed": []}
    assert status["history"][0]["batch"] == batch and "C" not in phone.library
    assert post("/api/apply/cancel", {}) == {"ok": True, "running": False}
    assert (tmp_path / "archive" / "manifest.jsonl").is_file()
    phone.stop = True
    phone.thread.join(5)
    httpd.shutdown()
    conn.close()
