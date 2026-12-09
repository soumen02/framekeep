"""The phone link, driven by a stand-in for the companion app that speaks the same sealed protocol."""
from __future__ import annotations

import hashlib
import io
import os
import time

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from photocleaner import db, fixtures, scan
from photocleaner.link import Link


def jpeg(seed: int, **kw) -> bytes:
    buf = io.BytesIO()
    fixtures.scene(seed, **kw).save(buf, "JPEG", quality=90)
    return buf.getvalue()


class FakePhone:
    """Holds a made-up library and answers the Mac's commands the way the app does."""

    def __init__(self, link: Link):
        self.link = link
        self.library: dict[str, dict] = {}
        self.commands: list[str] = []
        self.stamp: str | None = None      # what the newer app sends so an unchanged library is not listed twice
        self.app: str | None = None        # the phone app's version; from 0.4 it can make larger video frames

    def add(self, key, data: bytes, *, created, kind="image", role=None, **extra):
        role = role or ("video" if kind == "video" else "photo")
        self.library[key] = {
            "rec": {"id": key, "type": kind, "created": created, "modified": created, "w": 1200, "h": 900,
                    "subtypes": [], "albums": [], "favorite": False, "edited": False, **extra,
                    "resources": [{"type": role, "name": f"{key}.jpg", "size": len(data)}]},
            "files": [data], "preview": data}

    def call(self, header: dict, payload: bytes = b"") -> dict:
        raw = self.link.handle(self.link.seal({**header, "ts": time.time()}, payload))
        assert raw is not None
        return self.link.open(raw)[0]

    def run(self, limit=50):
        self.call({"op": "hello", "name": "Test iPhone", "os": "27.2", "access": "limited", "free": 1, "capacity": 2,
                   "stamp": self.stamp, **({"app": self.app} if self.app else {})})
        for _ in range(limit):
            cmd = self.call({"op": "poll"})
            self.commands.append(cmd["cmd"])
            if cmd["cmd"] == "wait":
                return
            if cmd["cmd"] == "manifest":
                import json
                self.call({"op": "manifest", "last": True, "access": "limited", "stamp": self.stamp},
                          json.dumps([v["rec"] for v in self.library.values()]).encode())
            elif cmd["cmd"] == "renditions":
                for key in cmd["ids"]:
                    item = self.library[key]
                    header = {"op": "rendition", "id": key}
                    if item["rec"]["type"] == "video":
                        header["video"] = {"codec": "avc1", "fps": 30, "audio_tracks": 1, "video_tracks": 1, **item.get("video", {})}
                    self.call(header, item["preview"])
            elif cmd["cmd"] == "frames":
                for key in cmd["ids"]:
                    self.call({"op": "frames", "id": key, "count": 8, "cols": 4}, b"a sheet of frames")
            elif cmd["cmd"] == "hash":
                self.call({"op": "hashes", "results": [
                    {"id": i["id"], "idx": i["idx"], "bytes": len(self.library[i["id"]]["files"][i["idx"]]),
                     "sha256": hashlib.sha256(self.library[i["id"]]["files"][i["idx"]]).hexdigest()}
                    for i in cmd["items"]]})
            elif cmd["cmd"] == "fetch":
                for idx in cmd["idx"]:
                    data = self.library[cmd["id"]]["files"][idx]
                    self.call({"op": "chunk", "id": cmd["id"], "idx": idx, "offset": 0, "total": len(data),
                               "last": True, "sha256": hashlib.sha256(data).hexdigest()}, data)
                self.call({"op": "fetched", "id": cmd["id"]})
        raise AssertionError("the Mac never ran out of work")


@pytest.fixture()
def rig(tmp_path):
    link = Link(tmp_path / "ws", 0)
    link.idle_wait = 0
    phone = FakePhone(link)
    t = 1_780_000_000
    same = jpeg(1)
    phone.add("A", same, created=t)
    phone.add("B", same, created=t + 5, favorite=True, albums=["Lisbon"])     # identical bytes, but the favourite
    phone.add("C", jpeg(2), created=t + 100)                                  # same size as nothing: never hashed
    phone.add("D", jpeg(3), created=t + 200, subtypes=["screenshot"])
    for i in range(3):                                                        # a burst
        phone.add(f"E{i}", jpeg(9, shift=(i * 5, i * 2), nudge=i * 12), created=t + 300 + i)
    conn = db.connect(tmp_path / "ws")
    yield link, phone, conn
    conn.close()


def rows(conn, sql, *args):
    return [dict(r) for r in conn.execute(sql, args)]


def test_unpaired_messages_are_ignored(rig):
    link, phone, conn = rig
    stranger = AESGCM(os.urandom(32))
    nonce = os.urandom(12)
    assert link.handle(nonce + stranger.encrypt(nonce, b"\x00\x00\x00\x02{}", None)) is None
    assert link.handle(b"hello") is None
    assert conn.execute("SELECT COUNT(*) FROM asset").fetchone()[0] == 0


def test_library_is_read_grouped_and_only_twins_are_hashed(rig):
    link, phone, conn = rig
    phone.run()
    assert link.stage == "ready" and phone.commands[:3] == ["manifest", "renditions", "hash"]
    assert conn.execute("SELECT COUNT(*) FROM asset WHERE analysed=1 AND error IS NULL").fetchone()[0] == 7
    hashed = {r["key"] for r in rows(conn, "SELECT a.key FROM resource r JOIN asset a ON a.id=r.asset_id WHERE r.sha256!=''")}
    assert hashed == {"A", "B"}                       # nothing else is read in full
    exact = rows(conn, "SELECT a.key, m.keeper FROM grp g JOIN grp_member m ON m.grp_id=g.id JOIN asset a ON a.id=m.asset_id "
                       "WHERE g.lens='exact'")
    assert sorted((r["key"], r["keeper"]) for r in exact) == [("A", 0), ("B", 1)]   # the favourite in an album stays
    ticked = rows(conn, "SELECT a.key FROM decision d JOIN asset a ON a.id=d.asset_id WHERE d.source='preticked'")
    assert [r["key"] for r in ticked] == ["A"]
    burst = rows(conn, "SELECT a.key FROM grp g JOIN grp_member m ON m.grp_id=g.id JOIN asset a ON a.id=m.asset_id "
                       "WHERE g.lens='similar'")
    assert {r["key"] for r in burst} == {"E0", "E1", "E2"}
    assert conn.execute("SELECT source FROM asset WHERE key='D'").fetchone()["source"] == "screenshot"
    assert link.status(conn)["device"]["access"] == "limited"


def test_a_favourite_copy_is_never_ticked(rig):
    link, phone, conn = rig
    phone.library["A"]["rec"]["favorite"] = True
    phone.run()
    assert conn.execute("SELECT COUNT(*) FROM decision").fetchone()[0] == 0


def test_change_on_the_phone_clears_earlier_choices_and_removal_disappears(rig):
    link, phone, conn = rig
    phone.run()
    c = conn.execute("SELECT id FROM asset WHERE key='C'").fetchone()["id"]
    db.decide(conn, [c], "remove")
    phone.library["C"]["rec"]["modified"] += 60       # edited on the phone after it was reviewed
    del phone.library["D"]                            # no longer visible, for example unselected under limited access
    phone.run()
    assert conn.execute("SELECT COUNT(*) FROM decision d JOIN asset a ON a.id=d.asset_id WHERE a.key='C'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM asset WHERE key='D'").fetchone()[0] == 0


def test_original_is_fetched_on_request_and_checked(rig):
    link, phone, conn = rig
    phone.run()
    c = conn.execute("SELECT id FROM asset WHERE key='C'").fetchone()["id"]
    assert link.original(conn, c, "photo") is None
    assert link.request(conn, c)["state"] == "queued"
    phone.run()
    path = link.original(conn, c, "photo")
    assert path.read_bytes() == phone.library["C"]["files"][0]
    assert link.request(conn, c)["state"] == "ready"

    e = conn.execute("SELECT id FROM asset WHERE key='E0'").fetchone()["id"]
    link.request(conn, e)
    good = phone.library["E0"]["files"][0]
    reply = phone.call({"op": "chunk", "id": "E0", "idx": 0, "offset": 0, "total": len(good), "last": True,
                        "sha256": "0" * 64}, good)
    assert reply.get("error") == "checksum mismatch" and link.original(conn, e, "photo") is None


def test_phone_goes_quiet(rig):
    link, phone, conn = rig
    phone.run()
    link.last_seen -= 120
    c = conn.execute("SELECT id FROM asset WHERE key='C'").fetchone()["id"]
    assert link.status(conn)["connected"] is False
    assert link.request(conn, c)["state"] == "offline"


def test_a_big_library_is_listed_first_and_read_only_where_chosen(rig, monkeypatch):
    """Listing is cheap; reading sends a picture of every item. Past a size, nothing is read until chosen."""
    from photocleaner import link as link_module
    link, phone, conn = rig
    monkeypatch.setattr(link_module, "AUTO_HOLD", 5)
    phone.run()
    counts = link.counts(conn)
    assert counts == {"items": 7, "analysed": 0, "queued": 0, "held": 7}
    assert "renditions" not in phone.commands and "hash" not in phone.commands
    status = link.status(conn)
    assert status["policy"] == "chosen" and status["stage"] == "waiting for your choice"
    # Sizes, dates and kinds are already there for the timeline, from the listing alone.
    assert conn.execute("SELECT COUNT(*) FROM asset WHERE bytes>0 AND taken_at>0").fetchone()[0] == 7

    month = conn.execute("SELECT strftime('%Y-%m', taken_at, 'unixepoch', 'localtime') FROM asset WHERE key='E0'").fetchone()[0]
    chosen = [r["id"] for r in rows(conn, "SELECT id FROM asset WHERE key IN ('E0','E1','E2')")]
    assert link.want(conn, ids=chosen) == 3
    phone.run()
    assert link.counts(conn) == {"items": 7, "analysed": 3, "queued": 0, "held": 4}
    assert {r["key"] for r in rows(conn, "SELECT key FROM asset WHERE analysed=1")} == {"E0", "E1", "E2"}

    # A later listing keeps the choice: nothing new is read without being asked.
    phone.add("F", jpeg(4), created=1_800_000_000)
    phone.run()
    assert link.counts(conn)["held"] == 5
    assert link.want(conn, months=(month, month)) == 4          # the rest of that month, not the new item elsewhere
    phone.run()
    assert link.counts(conn) == {"items": 8, "analysed": 7, "queued": 0, "held": 1}
    assert {r["key"] for r in rows(conn, "SELECT a.key FROM resource r JOIN asset a ON a.id=r.asset_id WHERE r.sha256!=''")} \
        == {"A", "B"}                                            # twins are checked once either of them is chosen


def test_work_queued_while_the_phone_asks_is_not_slept_through(rig):
    """A job queued between the Mac looking for work and going to sleep used to wait a full idle period."""
    import threading
    link, phone, conn = rig
    phone.run()
    link.idle_wait = 5
    real = link._next
    def slow_look(c):                      # the fetch is queued while the look is still under way
        out = real(c)
        if out is None and not link.fetch_queue:
            link.request(db.connect(link.ws), conn.execute("SELECT id FROM asset WHERE key='C'").fetchone()[0])
        return out
    link._next = slow_look
    started = time.time()
    cmd = phone.call({"op": "poll"})
    assert cmd["cmd"] == "fetch" and time.time() - started < 2


def test_an_unchanged_library_is_not_listed_again_and_the_phone_is_never_kept_waiting(rig):
    """The phone gives up on a request after a minute and reconnects. Listing 23,000 items on every
    reconnect, with an answer slower than the phone's patience, once made it list for ever."""
    link, phone, conn = rig
    phone.stamp = f"{len(phone.library)}:100"
    phone.run()
    assert "manifest" in phone.commands
    phone.commands.clear()
    phone.run()                                   # the app reconnects; nothing on the phone changed
    assert "manifest" not in phone.commands
    phone.stamp = f"{len(phone.library)}:200"     # a photo was edited
    phone.run()
    assert "manifest" in phone.commands

    link.idle_wait = 1
    started = time.time()
    assert phone.call({"op": "poll"})["cmd"] == "wait" and time.time() - started < 2


def test_a_list_that_arrives_short_deletes_nothing(rig):
    """A request left over from before the phone app restarted once reset a listing half way. The Mac
    took the 5,100 items missing from it as deleted on the phone and dropped them with their choices."""
    import json
    link, phone, conn = rig
    phone.run()
    count = lambda table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    before = count("asset")
    db.decide(conn, [conn.execute("SELECT id FROM asset WHERE key='A'").fetchone()[0]], "keep")
    conn.commit()

    phone.call({"op": "hello", "name": "Test iPhone", "os": "27.2", "access": "full", "stamp": "500:1"})
    assert phone.call({"op": "poll"})["cmd"] == "manifest"
    some = [v["rec"] for v in phone.library.values()][:1]
    phone.call({"op": "manifest", "last": True, "access": "full", "stamp": "500:1"}, json.dumps(some).encode())
    assert count("asset") == before and count("decision") == 1
    assert phone.call({"op": "poll"})["cmd"] == "manifest"          # it asks again


def test_resuming_a_listing_after_a_mac_restart_requires_a_new_connection(rig):
    import json
    link, phone, conn = rig
    phone.run()
    before = rows(conn, "SELECT id,key FROM asset ORDER BY id")
    phone.link = Link(link.ws, 0)
    phone.link.idle_wait = 0
    tail = [item["rec"] for item in list(phone.library.values())[1:]]
    reply = phone.call({"op": "manifest", "last": True, "stamp": "7:1"}, json.dumps(tail).encode())
    assert "error" in reply and not phone.link.pages
    assert rows(conn, "SELECT id,key FROM asset ORDER BY id") == before
    phone.commands.clear()
    phone.run()
    assert "manifest" in phone.commands
    assert rows(conn, "SELECT id,key FROM asset ORDER BY id") == before


def test_a_request_from_before_the_phone_reconnected_is_given_no_work(rig):
    import threading
    link, phone, conn = rig
    phone.run()
    link.idle_wait = 3
    got = {}
    old = threading.Thread(target=lambda: got.update(phone.call({"op": "poll"})))
    old.start()                                   # the old connection sits waiting for work
    time.sleep(0.3)
    phone.call({"op": "hello", "name": "Test iPhone", "os": "27.2", "access": "full", "stamp": "9:9"})
    link.wake.set()
    old.join()
    assert got["cmd"] == "wait"                   # the listing goes to the new connection instead
    assert phone.call({"op": "poll"})["cmd"] == "manifest"


def test_the_plan_counts_progress_in_space_and_a_sitting_reads_only_its_own_items(rig, monkeypatch):
    """Home: the library cut into sittings by where the space is; an item counts once it carries a choice."""
    from photocleaner import link as link_module, plan
    link, phone, conn = rig
    monkeypatch.setattr(link_module, "AUTO_HOLD", 5)
    for i in range(60):                                    # enough video for a heavy half to exist
        phone.add(f"V{i}", jpeg(i, nudge=i) * (2 + i), created=1_600_000_000 + i * 90_000, kind="video", duration=8.0)
    phone.add("S1", jpeg(99), created=1_600_000_500, subtypes=["screenshot"])
    phone.run(limit=400)

    before = plan.overview(conn, link)
    heavy = next(s for s in before["sittings"] if s["key"] == "heavy")
    rest = next(s for s in before["sittings"] if s["key"] == "videos")
    assert heavy["items"] < rest["items"] and heavy["bytes"] >= rest["bytes"] * 0.9   # few clips, half the space
    assert heavy["unread"] == heavy["items"] and before["settled_items"] == 0

    assert plan.start(conn, link, "heavy")["reading"] == heavy["items"]
    phone.run(limit=400)
    after = plan.overview(conn, link)
    assert next(s for s in after["sittings"] if s["key"] == "heavy")["unread"] == 0
    assert next(s for s in after["sittings"] if s["key"] == "videos")["unread"] == rest["items"]   # nothing else was read

    one = conn.execute(f"SELECT id, bytes FROM asset WHERE {plan.where(conn, 'heavy')} ORDER BY bytes DESC").fetchone()
    db.decide(conn, [one["id"]], "remove")
    assert plan.overview(conn, link)["staged_bytes"] == one["bytes"]
    assert plan.finish(conn, "heavy") == {"ok": True, "kept": heavy["items"] - 1, "unread": 0}
    done = next(s for s in plan.overview(conn, link)["sittings"] if s["key"] == "heavy")
    assert done["settled"] == done["items"] and done["settled_bytes"] == done["bytes"]
    assert plan.where(conn, "year:2020; DROP TABLE asset") is None


def test_larger_video_frames_come_after_reading_and_only_from_a_phone_that_can_make_them(rig):
    link, phone, conn = rig
    phone.add("V", jpeg(4) * 3, created=1_780_000_900, kind="video", duration=12.0)
    phone.run()                                           # an older phone app: reads everything, is never asked for frames
    assert "frames" not in phone.commands
    assert conn.execute("SELECT frames FROM asset WHERE key='V'").fetchone()[0] is None

    phone.app, phone.commands = "0.4", []
    phone.run()
    assert phone.commands.count("frames") == 1            # asked once, for the one video, and not for photos
    assert conn.execute("SELECT frames FROM asset WHERE key='V'").fetchone()[0] == "8:4"
    assert (link.ws / "skims" / scan.preview_name("V")).read_bytes() == b"a sheet of frames"
    assert link.status(conn)["frames_left"] == 0

    phone.commands = []
    phone.run()
    assert "frames" not in phone.commands                 # nothing is asked twice


def test_an_edited_clip_is_compressed_from_its_edited_version_and_stays_marked_edited(rig, tmp_path):
    import shutil
    from photocleaner import server, video
    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    link, phone, conn = rig
    fixtures.save_video(tmp_path / "original.mov", seconds=3, mbps=12)
    fixtures.save_video(tmp_path / "edited.mov", seconds=2, mbps=8, pattern="smptebars")      # trimmed, say
    original, shown = (tmp_path / "original.mov").read_bytes(), (tmp_path / "edited.mov").read_bytes()
    phone.add("V", original, created=1_780_000_900, kind="video", duration=2.0, w=1920, h=1080, edited=True)
    item = phone.library["V"]
    item["rec"]["resources"] = [{"type": "video", "name": "IMG_1.MOV", "size": len(original)},
                                {"type": "adjustment_data", "name": "Adjustments.plist", "size": 900},
                                {"type": "full_size_video", "name": "FullSizeRender.mov", "size": len(shown)}]
    item["files"] = [original, b"x" * 900, shown]
    phone.run()
    asset = dict(conn.execute("SELECT * FROM asset WHERE key='V'").fetchone())
    assert asset["video_class"] == "edited" and asset["rendered_bytes"] == len(shown)
    assert asset["bytes"] == len(original) + 900 + len(shown)

    link.request(conn, asset["id"])
    phone.run()
    src = link.original(conn, asset["id"], "video")
    assert src.read_bytes() == shown                                   # the edited version is what was fetched
    # Asked for every file, the untouched original and the phone's record of the edit come too.
    assert link.request(conn, asset["id"], every=True)["state"] == "queued"
    phone.run()
    assert link.request(conn, asset["id"], every=True)["state"] == "ready"
    folder = link.ws / "scratch" / str(asset["id"])
    assert (folder / "0.mov").read_bytes() == original and (folder / "1.plist").read_bytes() == b"x" * 900
    assert link.original(conn, asset["id"], "video").read_bytes() == shown   # and what is shown stays what is shown

    kept = server.fetch_then_shrink(link.ws, link, asset, src, tmp_path / "asis.mov", "asis")
    assert kept["status"] == "ready" and (tmp_path / "asis.mov").read_bytes() == shown
    smaller = server.fetch_then_shrink(link.ws, link, asset, src, tmp_path / "source.mov", "source")
    assert smaller["status"] == "ready" and smaller["out_bytes"] < len(shown)
    assert conn.execute("SELECT video_class FROM asset WHERE key='V'").fetchone()[0] == "edited"


def test_prores_and_slow_motion_from_the_phone_are_flagged_listed_and_counted_apart(rig):
    from photocleaner import plan, server, video
    link, phone, conn = rig
    phone.add("P", jpeg(21) * 400, created=1_780_001_000, kind="video", duration=6.0, w=2160, h=3840)
    phone.library["P"]["video"] = {"codec": "apch"}
    # Slow motion as the phone keeps it when nobody rendered it: marked edited, one file, 240 frames a second.
    phone.add("S", jpeg(22) * 40, created=1_780_001_100, kind="video", duration=3.0, w=1080, h=1920, edited=True, subtypes=["slomo"])
    phone.library["S"]["video"] = {"codec": "hvc1", "fps": 240}
    phone.add("N", jpeg(23) * 40, created=1_780_001_200, kind="video", duration=3.0, w=1920, h=1080)
    phone.run()
    rows = {r["key"]: dict(r) for r in conn.execute("SELECT * FROM asset WHERE kind='video'")}
    assert rows["P"]["video_class"] == "prores" and video.flagged(rows["P"]) == "prores"
    assert rows["S"]["video_class"] == "edited" and video.flagged(rows["S"]) == "slomo" and not video.shown_file(rows["S"])
    assert video.flagged(rows["N"]) is None
    picked = {r["key"] for r in conn.execute(f"SELECT key FROM asset WHERE kind='video' AND {video.FLAGGED_SQL}")}
    assert picked == {"P", "S"}
    shown = server._asset_json(conn, conn.execute("SELECT * FROM asset WHERE key='P'").fetchone())
    assert shown["flag"] == "prores" and shown["suggested"] is None
    over = plan.overview(conn, link)
    assert (over["single_items"], over["edited_items"]) == (2, 0)
    assert over["single_bytes"] == rows["P"]["bytes"] + rows["S"]["bytes"]
    # Staged on the owner's say-so, with nothing chosen: the gentlest option is what counts.
    db.decide(conn, [rows["P"]["id"]], "shrink")
    conn.commit()
    after = plan.overview(conn, link)
    assert after["single_items"] == 1 and after["staged_bytes"] > over["staged_bytes"]


def _edit_record(bundle: str, *steps: str) -> bytes:
    """The record the phone keeps beside an edited item, in the form the Camera and Photos write it."""
    import json, plistlib, zlib
    body = json.dumps({"formatVersion": 1, "adjustments": [{"identifier": s, "enabled": True, "settings": {}} for s in steps]})
    squeeze = zlib.compressobj(wbits=-15)
    return plistlib.dumps({"adjustmentEditorBundleID": bundle, "adjustmentFormatIdentifier": "com.apple.photo",
                           "adjustmentData": squeeze.compress(body.encode()) + squeeze.flush()})


def test_a_clip_the_camera_cropped_is_told_apart_from_one_edited_by_hand(rig):
    from photocleaner import plan, server, video
    link, phone, conn = rig

    def two_files(key, record, **extra):
        data = jpeg(len(phone.library) + 30) * 60
        phone.add(key, data, created=1_780_002_000 + len(phone.library), kind="video", duration=4.0, edited=True, **extra)
        item = phone.library[key]
        shown = data[: len(data) * 3 // 4]
        item["rec"]["resources"] = [{"type": "video", "name": f"{key}.MOV", "size": len(data)},
                                    {"type": "adjustment_data", "name": "Adjustments.plist", "size": len(record)},
                                    {"type": "full_size_video", "name": "FullSizeRender.mov", "size": len(shown)}]
        item["files"] = [data, record, shown]

    two_files("Q", _edit_record("com.apple.camera", "Crop"), w=1440, h=1920)             # held shutter in Photo mode
    two_files("T", _edit_record("com.apple.mobileslideshow", "Trim", "Crop"), w=1080, h=1920)   # trimmed and cropped in Photos
    two_files("C", _edit_record("com.apple.camera", "Trim"), w=1080, h=1920)             # trimmed from the Camera's own preview
    two_files("X", b"not a record at all", w=1440, h=1920)
    phone.run(limit=200)
    rows = {r["key"]: dict(r) for r in conn.execute("SELECT * FROM asset WHERE kind='video'")}
    assert (rows["Q"]["edit_by"], rows["Q"]["edit_ops"]) == ("camera", "Crop")
    assert (rows["T"]["edit_by"], rows["T"]["edit_ops"]) == ("photos", "Trim+Crop")
    assert (rows["X"]["edit_by"], rows["X"]["edit_ops"]) == ("?", "?")
    assert [video.flagged(rows[k]) for k in "QTCX"] == ["cropped", "edited", "edited", "edited"]   # only a lone Camera crop counts
    assert video.tags(rows["Q"]) == ["Quick video", "1080p", "30 fps", "H.264", "cropped by camera"]
    assert video.tags(rows["T"])[-1] == "edited by you" and video.tags(rows["X"])[0] == "Quick video"
    assert {r["key"] for r in conn.execute(f"SELECT key FROM asset WHERE {video.CROPPED_SQL}")} == {"Q"}
    opts = video.options(rows["Q"])
    assert opts[0]["key"] == "asis" and "un-cropped" in opts[0]["detail"] and video.default_option(rows["Q"]) is None
    assert not (link.ws / "scratch" / str(rows["Q"]["id"])).exists()        # the record was read and not kept
    over = plan.overview(conn, link)
    assert (over["cropped_items"], over["edited_items"], over["edits_unread"]) == (1, 3, 0)
    assert over["cropped_spare"] == rows["Q"]["bytes"] - rows["Q"]["rendered_bytes"]
    assert link.status(conn)["edits_left"] == 0 and link.stage == "ready"
    shown = server._asset_json(conn, conn.execute("SELECT * FROM asset WHERE key='Q'").fetchone())
    assert shown["flag"] == "cropped" and "Quick video" in shown["tags"]
