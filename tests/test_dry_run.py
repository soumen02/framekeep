"""Milestone 1 gate: the input is never modified, groups are right on known cases, decisions are safe."""
from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

import pytest

from photocleaner import db, fixtures, groups, media, scan, server


def snapshot(root: Path) -> dict:
    return {str(p.relative_to(root)): (p.stat().st_size, p.stat().st_mtime_ns, media.sha256_file(p))
            for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture(scope="module")
def lib(tmp_path_factory):
    base = tmp_path_factory.mktemp("lib")
    root = fixtures.build(base / "library")
    before = snapshot(root)
    ws = base / "workspace"
    result = scan.scan(root, ws)
    return {"root": root, "ws": ws, "before": before, "result": result}


@pytest.fixture()
def conn(lib):
    c = db.connect(lib["ws"])
    db.discard_all(c)
    groups.build(c)
    yield c
    c.close()


def members(conn, lens) -> list[set[str]]:
    out = []
    for g in conn.execute("SELECT id FROM grp WHERE lens=?", (lens,)).fetchall():
        out.append({r["key"] for r in conn.execute(
            "SELECT a.key FROM grp_member m JOIN asset a ON a.id=m.asset_id WHERE m.grp_id=?", (g["id"],))})
    return out


def aid(conn, key) -> int:
    return conn.execute("SELECT id FROM asset WHERE key=?", (key,)).fetchone()["id"]


def test_every_item_is_listed_and_readable(conn):
    kinds = dict(conn.execute("SELECT kind, COUNT(*) FROM asset GROUP BY kind").fetchall())
    assert kinds == {"photo": 20, "live": 2, "video": 5}
    assert conn.execute("SELECT COUNT(*) FROM asset WHERE error IS NOT NULL").fetchone()[0] == 0
    row = conn.execute("SELECT * FROM asset WHERE key='trip/IMG_1000.jpg'").fetchone()
    assert row["taken_src"] == "capture date" and round(row["lat"], 1) == 38.7 and round(row["lon"], 1) == -9.1


def test_exact_copies_require_every_file_to_match(conn):
    exact = members(conn, "exact")
    assert {"trip/IMG_1200.jpg", "trip/IMG_1200 copy.jpg", "saved/FullSizeRender.jpg"} in exact
    assert {"trip/IMG_1401.mov", "saved/IMG_1401 copy.mov"} in exact
    assert len(exact) == 2
    # Identical stills with different motion are two different Live Photos.
    assert not any("trip/IMG_1300.jpg" in g for g in exact)
    # Same picture with different sound is not a copy.
    assert not any("trip/IMG_1402.mov" in g for g in exact)


def test_exact_copies_are_ticked_and_one_survives(conn):
    ticked = {r["key"] for r in conn.execute(
        "SELECT a.key FROM decision d JOIN asset a ON a.id=d.asset_id WHERE d.action='remove' AND d.source='preticked'")}
    assert len(ticked) == 3
    assert len(ticked & {"trip/IMG_1200.jpg", "trip/IMG_1200 copy.jpg", "saved/FullSizeRender.jpg"}) == 2
    assert db.tray(conn)["blocked_groups"] == []


def test_similar_shots(conn):
    similar = members(conn, "similar")
    burst = {f"trip/IMG_{1100 + i}.jpg" for i in range(4)}
    assert burst in similar
    assert {"trip/IMG_1201.jpg", "saved/received_301.jpg"} in similar      # re-saved copy, months apart
    assert {"trip/IMG_1300.jpg", "trip/IMG_1301.jpg"} in similar           # Live Photos: compare, never auto-tick
    assert len(similar) == 3                                               # unrelated shots stay ungrouped
    keeper = conn.execute(
        "SELECT a.key FROM grp_member m JOIN asset a ON a.id=m.asset_id WHERE m.keeper=1 AND a.key LIKE 'trip/IMG_11%'"
    ).fetchone()["key"]
    assert keeper == "trip/IMG_1102.jpg"                                   # the sharp frame
    # Nothing outside exact copies is ever ticked.
    assert conn.execute("SELECT COUNT(*) FROM decision WHERE source='preticked' AND asset_id IN ("
                        "SELECT asset_id FROM grp_member m JOIN grp g ON g.id=m.grp_id WHERE g.lens='similar')"
                        ).fetchone()[0] == 0


def test_events_split_on_time_gaps(conn):
    events = members(conn, "event")
    home = {f"home/IMG_{2000 + i}.jpg" for i in range(4)}
    assert home in events
    assert any("trip/IMG_1000.jpg" in e and not (e & home) for e in events)


def test_video_classes_and_estimates(conn):
    from photocleaner import video
    big = dict(conn.execute("SELECT * FROM asset WHERE key='trip/IMG_1400.mov'").fetchone())
    assert (big["width"], big["height"], big["video_class"]) == (3840, 2160, "sdr")
    opts = {o["key"]: o for o in video.options(big)}
    # A 4K 30 fps clip: re-encode only, 1080p or 720p. No frame-rate option, because it is not above 30.
    assert list(opts) == ["source", "1080", "720"]
    assert opts["source"]["est_bytes"] > opts["1080"]["est_bytes"] > opts["720"]["est_bytes"]
    assert video.default_option(big)["key"] == "1080"
    fast = {o["key"] for o in video.options({**big, "fps": 60.0})}
    assert fast == {"source", "source@30", "1080", "1080@30", "720", "720@30"}
    hd = dict(conn.execute("SELECT * FROM asset WHERE key='trip/IMG_1401.mov'").fetchone())
    assert [o["key"] for o in video.options(hd)] == ["source", "720"]       # every option differs from the others
    small = dict(conn.execute("SELECT * FROM asset WHERE key='trip/IMG_1403.mov'").fetchone())
    assert video.default_option(small) is None and "efficient" in video.why_not(small)
    # HDR: with Apple's writer it can be compressed, and the suggestion keeps its size and frame rate.
    hdr = {**big, "video_class": "hdr", "codec": "hvc1", "width": 1920, "height": 1080, "fps": 60.0,
           "bitrate": 20_600_000, "duration": 220.0, "bytes": 578_000_000}
    video._helper[:] = [Path("/usr/bin/true")]
    pick = video.default_option(hdr)
    assert pick["key"] == "source" and "Dolby Vision kept" in pick["detail"]
    assert abs(video.plan(hdr, "source")["mbps"] - 9.0) < 0.01          # the recipe the owner accepted by eye
    video._helper[:] = [None]                                           # no Apple writer on this Mac: left alone
    assert video.options(hdr) == [] and "HDR" in video.why_not(hdr)
    video._helper.clear()


def test_an_hdr_clip_stays_hdr_with_dolby_vision(tmp_path):
    """Apple's writer on a made-up 10-bit HLG clip: the copy is smaller, still HDR, and carries Dolby Vision."""
    import shutil, subprocess
    from photocleaner import media, video
    video._helper.clear()
    if not shutil.which("ffmpeg") or video.helper() is None:
        pytest.skip("needs ffmpeg and Apple's writer")
    src, out = tmp_path / "hdr.mov", tmp_path / "small.mov"
    made = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=60:duration=2",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
         "-vf", "format=p010le,setparams=color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc",
         "-c:v", "hevc_videotoolbox", "-profile:v", "main10", "-b:v", "20M", "-tag:v", "hvc1", "-c:a", "aac", "-shortest", str(src)],
        capture_output=True)
    if made.returncode != 0:
        pytest.skip("this Mac cannot make a 10-bit test clip")
    info = media.analyse_video(src, None)
    assert info["video_class"] == "hdr"
    asset = {**info, "bytes": src.stat().st_size, "bitrate": 20_000_000}
    before = src.read_bytes()
    done = video.shrink(src, out, asset, "source")
    assert done["status"] == "ready", done
    assert "HDR and Dolby Vision kept" in done["detail"] and done["out_bytes"] < len(before) * 0.7
    copy = media.analyse_video(out, None)
    assert copy["transfer"] == "arib-std-b67" and copy["dolby_vision"] and round(copy["fps"]) == 60
    assert src.read_bytes() == before                                   # the original is only ever read


def test_protect_wins_and_groups_keep_a_survivor(conn):
    burst = [aid(conn, f"trip/IMG_{1100 + i}.jpg") for i in range(4)]
    db.decide(conn, [burst[0]], "protect")
    assert db.decide(conn, burst, "remove")["refused"] == [burst[0]]
    assert db.tray(conn)["blocked_groups"] == []
    db.decide(conn, [burst[0]], None)
    db.decide(conn, [burst[0]], "remove")
    assert len(db.tray(conn)["blocked_groups"]) == 1
    # An item in several groups is counted once.
    t = db.tray(conn)
    assert t["remove_count"] == len({i["id"] for i in t["items"] if i["action"] == "remove"})


def test_decisions_survive_restart_undo_and_discard(lib, conn):
    a, b = aid(conn, "trip/IMG_1000.jpg"), aid(conn, "trip/IMG_1001.jpg")
    db.decide(conn, [a], "remove")
    db.decide(conn, [b], "protect")
    conn.close()
    again = db.connect(lib["ws"])
    got = dict(again.execute("SELECT asset_id, action FROM decision WHERE source='user'").fetchall())
    assert got == {a: "remove", b: "protect"}
    assert db.undo(again) == 1 and db.undo(again) == 1
    assert again.execute("SELECT COUNT(*) FROM decision WHERE source='user'").fetchone()[0] == 0
    db.decide(again, [a], "remove")
    db.discard_all(again)
    assert again.execute("SELECT COUNT(*) FROM decision").fetchone()[0] == 0
    again.close()


def test_unticking_a_copy_survives_regrouping(conn):
    ticked = conn.execute("SELECT asset_id FROM decision WHERE source='preticked'").fetchone()["asset_id"]
    db.decide(conn, [ticked], "keep")
    groups.build(conn)
    assert conn.execute("SELECT action FROM decision WHERE asset_id=?", (ticked,)).fetchone()["action"] == "keep"


def test_second_scan_changes_nothing(lib, conn):
    before = [sorted(g) for g in members(conn, "similar") + members(conn, "exact") + members(conn, "event")]
    conn.close()
    result = scan.scan(lib["root"], lib["ws"])
    assert result["analysed"] == 0 and result["gone"] == 0
    c = db.connect(lib["ws"])
    assert [sorted(g) for g in members(c, "similar") + members(c, "exact") + members(c, "event")] == before
    c.close()


def test_workspace_must_be_outside_the_input(lib):
    with pytest.raises(SystemExit):
        scan.scan(lib["root"], lib["root"] / "ws")


def test_review_screens_and_shrink_leave_the_input_untouched(lib, conn):
    """Runs last in spirit: drive the real server, encode a smaller copy, then compare every input byte."""
    httpd = server.serve(lib["ws"], 0)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    get = lambda p: urllib.request.urlopen(base + p).read()

    def post(p, body):
        req = urllib.request.Request(base + p, json.dumps(body).encode(), {"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(req).read())

    assert b"Photo Cleaner" in get("/")
    summary = json.loads(get("/api/summary"))
    assert summary["total_items"] == 27 and summary["exact_copy_bytes"] > 0
    vids = json.loads(get("/api/videos"))
    big = vids[0]
    assert big["key"] == "trip/IMG_1400.mov"
    assert get(big["thumb"])[:2] == b"\xff\xd8"
    photo = aid(conn, "trip/IMG_1000.jpg")
    assert get(f"/full/{photo}")[:2] == b"\xff\xd8"
    req = urllib.request.Request(f"{base}/media/{big['id']}", headers={"Range": "bytes=0-99"})
    with urllib.request.urlopen(req) as r:
        assert r.status == 206 and len(r.read()) == 100
    for lens in ("exact", "similar", "event"):
        assert json.loads(get(f"/api/groups?lens={lens}"))

    src = lib["root"] / big["key"]
    out = lib["ws"] / "derived" / f"{big['id']}-1080.mov"
    conn.execute("INSERT OR REPLACE INTO shrink_job(asset_id, preset, status, out_path) VALUES(?,?,'running',?)",
                 (big["id"], "1080", str(out)))
    conn.commit()
    asset = dict(conn.execute("SELECT * FROM asset WHERE id=?", (big["id"],)).fetchone())
    result = server.run_shrink(lib["ws"], asset, src, out, "1080")
    assert result["status"] == "ready", result
    assert result["out_bytes"] < asset["bytes"] * 0.5
    new = media.analyse_video(out, None)
    assert (new["width"], new["height"], new["codec"]) == (1920, 1080, "hevc")
    job = json.loads(get("/api/videos"))[0]["jobs"][0]
    assert job["status"] == "ready" and get(f"/derived/{job['id']}")[4:8] == b"ftyp"

    post("/api/decide", {"asset_ids": [big["id"]], "action": "shrink", "preset": "1080"})
    items = json.loads(get("/api/items?kind=video&sort=bytes"))
    assert items[0]["preset"] == "1080" and items[0]["suggested"] == "1080" and len(items) == 5
    assert json.loads(get("/api/decisions"))[str(big["id"])]["action"] == "shrink"
    months = json.loads(get("/api/timeline"))
    assert sum(m["items"] for m in months) == 27 and {m["kind"] for m in months} >= {"Photos", "Videos"}
    assert len(json.loads(get("/api/items?from=2026-05&to=2026-05&kind=photo"))) > 0
    assert get(f"/view/{photo}")[:2] == b"\xff\xd8"
    post("/api/album", {"name": "Lisbon", "asset_ids": [photo]})
    assert json.loads(get("/api/tray"))["shrink_bytes_measured"] == asset["bytes"] - result["out_bytes"]
    post("/api/discard", {})
    httpd.shutdown()

    assert snapshot(lib["root"]) == lib["before"], "the scanned folder changed"


def test_an_edited_clip_is_offered_but_never_suggested(conn):
    from photocleaner import plan, video
    big = dict(conn.execute("SELECT * FROM asset WHERE key='trip/IMG_1400.mov'").fetchone())
    # The phone holds two files for it: a 450 MB original and the 350 MB edited version it shows.
    edited = {**big, "video_class": "edited", "subtypes": "", "bytes": 800_000_000, "rendered_bytes": 350_000_000,
              "duration": 180.0, "width": 1920, "height": 1080, "fps": 30.0}
    assert not video.convertible(edited) and video.overridable(edited)
    opts = video.options(edited)
    assert opts[0]["key"] == "asis" and opts[0]["est_bytes"] == 350_000_000      # first: nothing re-encoded
    assert abs(opts[0]["saving"] - 0.5625) < 0.001                               # the unedited original is what goes
    assert all(o["est_bytes"] < 350_000_000 for o in opts[1:]) and len(opts) > 1  # judged against the edited version
    assert video.default_option(edited) is None and video.why_not(edited) is None
    assert video.chosen_option(edited, None)["key"] == "asis"                    # overriding without choosing is the gentlest
    assert plan.likely_saving(edited) == 0                                       # never counted until you say so
    # Not offered: an edit with no edited file of its own, and the kinds nobody has checked yet.
    assert video.options({**edited, "rendered_bytes": None}) == []
    assert video.options({**edited, "subtypes": "cinematic"}) == [] and "Edited" in video.why_not({**edited, "subtypes": "cinematic"})
