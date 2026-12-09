"""Automatic apply against generated media and the sealed-protocol fixture phone."""
import json
import time

import pytest

from photocleaner import apply, batches, db, scope
from test_apply import clips, w


def wait_for(predicate, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(.02)
    assert predicate()


def approve(w, *kinds):
    w.ap.run.interval = .03
    w.link.device.setdefault("batch_room", 9 * batches.GB)
    plan, _ = scope.capture(w.conn, w.ap)
    started = w.ap.run.start(list(kinds), plan["review_token"])
    assert "run_id" in started, started
    return started["run_id"]


def finish(w):
    status = w.ap.wait(15)
    assert not w.ap.thread.is_alive(), status
    return status


def test_one_review_schedules_multiple_bounded_chunks_skipping_changed_items(w, monkeypatch):
    monkeypatch.setattr(batches, "ITEM_LIMIT", 1)
    w.tick("C", "D")
    w.phone.library["C"]["rec"]["modified"] += 1
    run = approve(w, "remove")
    final = finish(w)
    assert final["state"] == "done" and final["run_id"] == run
    assert final["results"]["removed"] == 2
    assert all(cmd["ids"] != ["C"] for cmd in w.sent("delete"))
    assert any(r["key"] == "C.jpg" for r in final["results"]["failed"]) or "no longer eligible" in final["message"]
    assert sum(len(cmd["ids"]) for cmd in w.sent("delete")) == 2


@pytest.mark.parametrize("remove_original", [False, True])
def test_upfront_replacement_choice_applies_to_this_runs_verified_output_only(w, remove_original):
    w.ready_copy()
    approve(w, *(["shrink", "replaced"] if remove_original else ["shrink"]))
    final = finish(w)
    assert final["state"] == "done" and final["results"]["imported"] == 1, final
    assert ("V" not in w.phone.library) == remove_original, final
    assert "NEW-1" in w.phone.library and not w.archive.exists()
    assert final["progress"] == {"done": 1 + int(remove_original), "total": 1 + int(remove_original)}


def test_storage_wait_notifies_phone_once_resumes_without_new_review(w):
    w.ready_copy()
    w.tick("C")
    w.link.device["batch_room"] = 0
    run = approve(w, "remove", "shrink")
    wait_for(lambda: w.ap.status(w.conn)["state"] == "waiting_storage")
    alert = w.ap.status(w.conn)["storage_alert"]
    assert w.ap.status(w.conn)["results"]["removed"] and "Recently Deleted" in alert["message"]
    assert alert["device"] == "iPhone" and alert["id"] and alert["message"]
    assert w.link._progress_reply({})["batch_progress"]["storage_alert"] == alert
    time.sleep(.1)
    assert w.ap.status(w.conn)["storage_alert"] == alert and not w.sent("import_video")
    assert "error" in w.ap.start(["remove"], False)
    w.link.device["batch_room"] = 9 * batches.GB
    final = finish(w)
    assert final["run_id"] == run and final["storage_alert"] is None and final["results"]["imported"] == 1


def test_deferred_large_video_does_not_rescan_between_smaller_imports(w, monkeypatch):
    from test_apply import T0

    for offset, key in enumerate(("W", "X"), 1):
        w.phone.add_video(key, w.clips["big"], created=T0 + 700 + offset)
    w.link.need_manifest = True
    w.link.wake.set()
    w.settle()
    small = w.ready_copy()
    for key, clip in (("W", small), ("X", w.clips["big"])):
        out = small.with_name(f"{w.id(key)}-720.mov")
        out.write_bytes(clip.read_bytes())
        w.conn.execute("INSERT INTO shrink_job(asset_id,preset,status,out_path,out_bytes) VALUES(?,'720','ready',?,?)",
                       (w.id(key), str(out), out.stat().st_size))
        w.tick(key, action="shrink", preset="720")

    scans = []
    change = w.phone.change
    def track(cmd):
        if cmd["op"] == "import_video":
            scans.append(w.phone.commands.count("manifest"))
            assert w.ap.run.view()["storage_alert"] is None
        return change(cmd)
    monkeypatch.setattr(w.phone, "change", track)
    monkeypatch.setattr(batches, "GB", small.stat().st_size)
    w.link.device["batch_room"] = 3 * small.stat().st_size
    run = approve(w, "shrink")
    wait_for(lambda: w.ap.status(w.conn)["state"] == "waiting_storage")
    assert len(scans) == 2 and scans[0] == scans[1]
    assert w.ap.status(w.conn)["storage_alert"] is None
    assert "Recently Deleted" not in w.ap.status(w.conn)["message"]
    assert w.phone.commands.count("manifest") > scans[-1]
    w.link.device["batch_room"] = 3 * w.clips["big"].stat().st_size
    final = finish(w)
    assert final["run_id"] == run and final["results"]["imported"] == 3, final


def test_mac_headroom_and_cancellation_survive_restart(w, monkeypatch):
    w.tick("V", action="shrink", preset="source")
    monkeypatch.setattr(batches, "room", lambda *args: 0)
    run = approve(w, "shrink")
    wait_for(lambda: w.ap.status(w.conn)["state"] == "waiting_storage")
    alert = w.ap.status(w.conn)["storage_alert"]
    assert alert["device"] == "Mac"
    w.ap.run.closing.set()
    w.ap.thread.join(5)
    assert not w.ap.thread.is_alive()
    w.ap = apply.Applier(w.ws, w.link)
    wait_for(lambda: w.ap.status(w.conn)["state"] == "waiting_storage")
    assert w.ap.status(w.conn)["storage_alert"] == alert
    assert w.ap.request_cancel()["running"] and finish(w)["state"] == "cancelled"
    w.ap = apply.Applier(w.ws, w.link)
    assert w.ap.status(w.conn)["run_id"] == run and w.ap.status(w.conn)["state"] == "cancelled"
    assert not w.sent("import_video")


@pytest.mark.parametrize("low_room", [False, True])
def test_prompt_for_verified_originals_when_space_is_needed(w, monkeypatch, low_room):
    from photocleaner import fixtures
    from test_apply import T0

    w.ready_copy()
    assert w.run(["shrink"], archive=False)["results"]["imported"] == 1
    other = w.ws.parent / "other.mov"
    fixtures.save_video(other, seconds=2, size="960x540", mbps=2)
    w.phone.add_video("W", other, created=T0 + 800)
    w.link.need_manifest = True
    w.link.wake.set()
    w.settle()
    out = w.ws / "derived" / f"{w.id('W')}-720.mov"
    fixtures.save_video(out, seconds=2, size="480x270", mbps=1)
    w.conn.execute("INSERT INTO shrink_job(asset_id,preset,status,out_path,out_bytes) VALUES(?,'720','ready',?,?)",
                   (w.id("W"), str(out), out.stat().st_size))
    w.tick("W", action="shrink", preset="720")
    w.link.device["batch_room"] = batches.GB // 2 if low_room else 9 * batches.GB
    monkeypatch.setattr(batches, "ITEM_LIMIT", 200 if low_room else 1)
    w.phone.ops.clear()
    approve(w, "shrink", "replaced")
    final = finish(w)
    changes = [cmd["op"] for cmd in w.phone.ops if cmd["op"] in ("import_video", "delete")]
    assert changes[0] == ("delete" if low_room else "import_video"), (changes, final)
    assert final["results"]["imported"] == 1 and final["results"]["removed"] == 2


def test_automatic_delete_keeps_waiting_while_phone_reports_a_live_prompt(w, monkeypatch):
    original = w.phone.change
    def wait_at_prompt(cmd):
        if cmd["op"] == "delete":
            for _ in range(7):
                w.phone.call({"op": "ping"})
                time.sleep(.05)
        return original(cmd)
    monkeypatch.setattr(w.phone, "change", wait_at_prompt)
    w.ap.patience["delete"] = .18
    w.tick("C")
    approve(w, "remove")
    final = finish(w)
    assert final["results"]["removed"] > 0 and not final["results"]["failed"], final
    assert len(w.sent("delete")) == 1


def test_run_waits_on_disconnect_and_reconciles_a_lost_write_without_replay(w, monkeypatch):
    monkeypatch.setattr(batches, "ITEM_LIMIT", 1)
    w.tick("C", "D")
    w.link.device["batch_room"] = 9*batches.GB
    w.phone.paused.set()
    time.sleep(.1)
    w.phone.lose = {"delete"}
    w.ap.patience["delete"] = .25
    run = approve(w, "remove")
    w.link.last_seen = 0
    wait_for(lambda: w.ap.status(w.conn)["state"] == "waiting_phone")
    assert w.link._progress_reply({})["batch_progress"]["run_id"] == run
    assert not w.sent("delete")
    w.phone.paused.clear()
    final = finish(w)
    ids = [c["ids"][0] for c in w.sent("delete")]
    assert len(ids) == len(set(ids)) == 3
    assert final["results"]["removed"] == 2 and any(f["why"] == apply.UNKNOWN for f in final["results"]["failed"])


def test_restart_preserves_write_intents_and_processes_untouched_members(w, monkeypatch):
    w.tick("C", "D")
    monkeypatch.setattr(batches, "ITEM_LIMIT", 1)
    real = w.phone.change
    def interrupt(cmd):
        if cmd["op"] == "delete":
            w.phone.lose.add("delete")
            w.ap.run.closing.set()
        return real(cmd)
    monkeypatch.setattr(w.phone, "change", interrupt)
    run = approve(w, "remove")
    w.ap.thread.join(5)
    assert not w.ap.thread.is_alive() and len(w.sent("delete")) == 1
    monkeypatch.setattr(w.phone, "change", real)
    w.ap = apply.Applier(w.ws, w.link)
    w.ap.run.interval = .05
    done = finish(w)
    assert done["run_id"] == run and done["state"] == "done"
    ids = [cmd["ids"][0] for cmd in w.sent("delete")]
    assert len(ids) == len(set(ids)) == 3
    assert done["results"]["removed"] == 2 and done["results"]["failed"]


def test_new_staging_and_changed_review_rejected(w, monkeypatch):
    monkeypatch.setattr(apply, "applier_for", lambda *args: w.ap)
    path = "/api/apply/run"
    def post(**body):
        return apply.http_post(w.ws, w.link, w.conn, path, body)
    w.link.device["batch_room"] = 9*batches.GB
    w.ap.run.interval = .03
    plan, code = apply.http_get(w.ws, w.link, w.conn, path+"-review")
    body = dict(kinds=["remove"], archive=False, review_token=plan["review_token"])
    assert code == 200 and post(**{**body, "archive":True})[1] == 400
    w.tick("C")
    assert post(**body)[1] == 409
    plan, _ = apply.http_get(w.ws, w.link, w.conn, path+"-review")
    w.phone.paused.set()
    assert post(**{**body, "review_token":plan["review_token"]})[1] == 200
    w.tick("D")
    w.phone.paused.clear()
    assert finish(w)["results"]["removed"] == 2 and "D" in w.phone.library


def test_definite_storage_refusal_can_retry_but_ambiguous_import_never_replays(w, monkeypatch):
    w.ready_copy()
    original = w.phone.change
    seen = []
    def low_then_unknown(cmd):
        if cmd["op"] == "import_video":
            seen.append(cmd)
            if len(seen) == 1:
                return {"ok": False, "storage_device": "iPhone", "batch_room": 0, "error": "Transfer refused"}, b""
            w.phone.lose.add(cmd["op"])
        return original(cmd)
    monkeypatch.setattr(w.phone, "change", low_then_unknown)
    w.ap.patience["import"] = .3
    approve(w, "shrink", "replaced")
    wait_for(lambda: w.ap.status(w.conn)["state"] == "waiting_storage")
    assert w.phone.imports == 0
    w.link.device["batch_room"] = 9*batches.GB
    done = finish(w)
    assert len(seen) == 2 and w.phone.imports == 1
    assert done["results"]["failed"] and "V" in w.phone.library and not w.sent("delete")
    assert w.conn.execute("SELECT state FROM replacement").fetchone()[0] == "ambiguous"


def test_crash_at_delivery_restores_from_durable_approval_without_mac_ui(w, monkeypatch):
    from photocleaner import server
    # Model abrupt process death after a delivered removal, before its result or receipt.
    w.tick("C", "D")
    w.link.device["batch_room"] = 9*batches.GB
    plan, manifest = scope.capture(w.conn, w.ap)
    assert plan["review_token"]
    run = w.conn.execute("INSERT INTO apply_run(started_at,kinds,manifest,total,state,message) VALUES(?,?,?,3,'sending','')",
                         (time.time(), json.dumps(["remove"]), json.dumps(manifest))).lastrowid
    batch = w.conn.execute("INSERT INTO batch(started_at,run_id,kinds,archive,state) VALUES(?,?,'remove',0,'sending')",
                           (time.time(), run)).lastrowid
    w.conn.execute("INSERT INTO run_attempt VALUES(?,'remove','C',0,?)", (run, batch))
    w.conn.execute("INSERT INTO ledger(batch_id,at,step,asset_key,event) VALUES(?,?,'delete','C','intent')",
                   (batch, time.time()))
    w.conn.commit()
    w.phone.stop = True
    w.phone.thread.join(3)
    engine = server.serve(w.ws, port=0, link_port=0)
    try:
        w.ap = engine.applier
        w.ap.run.interval = .03
        wait_for(lambda: w.ap.status(w.conn)["state"] == "waiting_phone")
        assert engine.link._progress_reply({})["batch_progress"]["run_id"] == run
        w.phone.link = engine.link
        engine.link.idle_wait = .02
        call = w.phone.call
        monkeypatch.setattr(w.phone, "call", lambda header, *args: call({"batch_room": 9 * batches.GB, **header}, *args))
        w.phone.stop = False
        w.phone.start()
        final = finish(w)
        assert final["run_id"] == run and final["results"]["removed"] == 2, final
        assert "C" in w.phone.library and {k for cmd in w.sent("delete") for k in cmd["ids"]} == {"A", "D"}
        assert any(f["key"] == "C" for f in final["results"]["failed"])
    finally:
        w.phone.stop = True
        w.phone.thread.join(3)
        engine.server_close()


@pytest.mark.parametrize("low_after_import", [False, True])
def test_multiple_video_chunks_accumulate_one_original_removal_prompt(w, monkeypatch, low_after_import):
    from photocleaner import fixtures
    from test_apply import T0
    # Different source files prevent the fixture group builder from staging them as exact copies.
    other = w.ws.parent / "other.mov"
    fixtures.save_video(other, seconds=2, size="960x540", mbps=2)
    w.phone.add_video("W", other, created=T0 + 700)
    w.link.need_manifest = True
    w.link.wake.set()
    w.settle()
    output = w.ready_copy()
    second = output.with_name(f"{w.id('W')}-720.mov")
    fixtures.save_video(second, seconds=2, size="480x270", mbps=1)
    w.conn.execute("INSERT INTO shrink_job(asset_id,preset,status,out_path,out_bytes) VALUES(?,'720','ready',?,?)",
                   (w.id("W"), str(second), second.stat().st_size))
    w.conn.commit()
    w.tick("W", action="shrink", preset="720")
    monkeypatch.setattr(batches, "BATCH_BYTES", max(output.stat().st_size, second.stat().st_size))
    changes = []
    change = w.phone.change
    def track_change(cmd):
        if cmd["op"] in ("import_video", "delete"):
            changes.append((cmd["op"], w.phone.commands.count("manifest")))
            if low_after_import and len(changes) == 1:
                w.link.device["batch_room"] = batches.GB // 2
        return change(cmd)
    monkeypatch.setattr(w.phone, "change", track_change)
    approve(w, "shrink", "replaced")
    done = finish(w)
    if low_after_import:
        assert [op for op, _ in changes] == ["import_video", "delete", "import_video", "delete"], done
        assert changes[1][1] > changes[0][1]
        assert done["results"]["imported"] == done["results"]["removed"] == 2
        return
    first, second, deletion = changes
    assert first[1] == second[1] and deletion[1] > second[1]
    assert done["results"]["imported"] == done["results"]["removed"] == 2, done
    assert [op["op"] for op in w.phone.ops if op["op"] in ("import_video", "delete")] == [
        "import_video", "import_video", "delete"]
    assert set(w.sent("delete")[0]["ids"]) == {"V", "W"}


def test_late_protect_preserves_one_member_and_other_approved_removals_finish(w, monkeypatch):
    w.tick("C", "D")
    send = w.link.send_apply
    def protect_before_delivery(cmd):
        if cmd["op"] == "delete" and "C" in cmd["ids"]:
            conn = db.connect(w.ws)
            try:
                aid = conn.execute("SELECT id FROM asset WHERE key='C'").fetchone()[0]
                db.decide(conn, [aid], "protect")
            finally:
                conn.close()
        return send(cmd)
    monkeypatch.setattr(w.link, "send_apply", protect_before_delivery)
    approve(w, "remove")
    final = finish(w)
    assert final["results"]["removed"] == 2 and "C" in w.phone.library
    assert final["state"] == "done" and "1 approved" in final["message"]
    assert len(w.sent("delete")) == 1 and set(w.sent("delete")[0]["ids"]) == {"A", "D"}


def confirm_current_groups(w):
    from photocleaner import whole_groups
    for g in whole_groups.reviewed(w.conn):
        assert g["eligible"]
        db.set_meta(w.conn, whole_groups.PREFIX + g["token"], "confirmed")
    w.conn.commit()


def test_confirmed_whole_group_is_one_phone_operation(w, monkeypatch):
    w.tick("B", "C")
    monkeypatch.setattr(batches, "ITEM_LIMIT", 2)
    before, _ = scope.capture(w.conn, w.ap)
    assert before["blocked"]
    confirm_current_groups(w)
    assert w.ap.plan(w.conn)["blocked"]  # legacy archive path still needs a survivor
    plan, _ = scope.capture(w.conn, w.ap)
    assert not plan["blocked"] and len(plan["whole_groups"]) == 1
    assert plan["review_token"] != before["review_token"]
    approve(w, "remove")
    final = finish(w)
    assert final["results"]["removed"] == 3, final
    cmds = w.sent("delete")
    assert [set(c["ids"]) for c in cmds] == [{"A", "B"}, {"C"}]
    assert cmds[0]["group_survivors"] == {} and not w.sent("merge")


def test_whole_group_does_not_expand_after_review(w, monkeypatch):
    w.tick("B")
    confirm_current_groups(w)
    _, manifest = scope.capture(w.conn, w.ap)
    monkeypatch.setattr(batches, "ITEM_LIMIT", 1)
    assert not scope.select(w.conn, w.ap, manifest, ["remove"])["removals"]
    monkeypatch.setattr(batches, "ITEM_LIMIT", 3)
    assert not scope.select(w.conn, w.ap, manifest, ["remove"], excluded=[("remove", "A", 0)])["removals"]
    w.conn.execute("UPDATE asset SET fingerprint=fingerprint || 'new' WHERE key='B'")
    assert not scope.select(w.conn, w.ap, manifest, ["remove"])["removals"]
    w.conn.rollback()
    w.tick("B", action="protect")
    assert not scope.select(w.conn, w.ap, manifest, ["remove"])["removals"]


def test_overlapping_group_keeps_its_survivor(w):
    w.tick("B")
    gid = w.conn.execute("INSERT INTO grp(lens,title) VALUES('similar','overlap')").lastrowid
    w.conn.executemany("INSERT INTO grp_member(grp_id,asset_id) VALUES(?,?)", [(gid, w.id(k)) for k in ("B","C")])
    confirm_current_groups(w)
    approve(w, "remove")
    assert finish(w)["results"]["removed"] == 2
    assert w.sent("delete")[0]["group_survivors"] == {"B": ["C"]}


def test_membership_change_while_waiting_for_delivery_invalidates_group(w):
    w.tick("B")
    confirm_current_groups(w)
    _, manifest = scope.capture(w.conn, w.ap)
    window = scope.select(w.conn, w.ap, manifest, ["remove"], execution=True)
    cmd = {"ids": ["A", "B"], "_whole_tokens": list(window["whole_groups"]),
           "_whole_memberships": window["whole_memberships"], "_choices": {"A": "remove", "B": "remove"}}
    assert w.link._current_choices(w.conn, cmd.copy())
    gid = w.conn.execute("INSERT INTO grp(lens,title) VALUES('similar','new overlap')").lastrowid
    w.conn.executemany("INSERT INTO grp_member(grp_id,asset_id) VALUES(?,?)", [(gid, w.id(k)) for k in ("B","D")])
    assert not w.link._current_choices(w.conn, cmd.copy())


def test_failed_preflight_keeps_other_members_of_confirmed_group(w):
    w.tick("B","C")
    confirm_current_groups(w)
    w.phone.library["B"]["rec"]["modified"] += 10
    approve(w, "remove")
    final = finish(w)
    assert final["results"]["removed"] == 1
    assert [c["ids"] for c in w.sent("delete")] == [["C"]]


def test_storage_pause_joins_overlapping_encoder_and_preserves_ready_copy(w, monkeypatch):
    from photocleaner import server
    from threading import Event
    from test_apply import T0

    w.phone.add_video("W", w.clips["big"], created=T0 + 700)
    w.link.need_manifest = True
    w.link.wake.set()
    w.settle()
    reviewed = w.ready_copy()
    w.tick("W", action="shrink", preset="source")
    preparing, stopped = Event(), Event()
    prepare = server.fetch_then_shrink

    def hold_worker(*args, checkpoint):
        if not stopped.is_set():
            preparing.set()
            try:
                while True:
                    checkpoint()
                    time.sleep(.01)
            finally:
                stopped.set()
        return prepare(*args, checkpoint=checkpoint)

    change = w.phone.change
    def refuse_once(cmd):
        if cmd["op"] == "import_video" and not stopped.is_set():
            assert preparing.wait(4)
            return {"ok": False, "storage_device": "iPhone", "batch_room": 0, "error": "Full"}, b""
        return change(cmd)

    monkeypatch.setattr(server, "fetch_then_shrink", hold_worker)
    monkeypatch.setattr(w.phone, "change", refuse_once)
    approve(w, "shrink")
    wait_for(lambda: w.ap.status(w.conn)["state"] == "waiting_storage")
    assert stopped.is_set() and reviewed.is_file() and w.phone.imports == 0
    assert not w.conn.execute("SELECT 1 FROM shrink_job WHERE status='running'").fetchone()
    w.link.device["batch_room"] = 9 * batches.GB
    final = finish(w)
    assert final["results"]["imported"] == 2 and w.phone.imports == 2, final


def test_prewrite_skip_does_not_force_scan_between_verified_imports(w, monkeypatch):
    from test_apply import T0

    for n, key in enumerate(("W", "X"), 1):
        w.phone.add_video(key, w.clips["big"], created=T0 + 500 + n)
    w.link.need_manifest = True
    w.link.wake.set()
    w.settle()
    first = w.ready_copy()
    for key in ("W", "X"):
        out = first.with_name(f"{w.id(key)}-720.mov")
        out.write_bytes(first.read_bytes())
        w.conn.execute("INSERT INTO shrink_job(asset_id,preset,status,out_path,out_bytes) VALUES(?,'720','ready',?,?)",
                       (w.id(key), str(out), out.stat().st_size))
        w.tick(key, action="shrink", preset="720")
    w.phone.library["V"]["rec"]["modified"] += 5
    scans = []
    change = w.phone.change
    def count_scans(cmd):
        if cmd["op"] == "import_video":
            scans.append(w.phone.commands.count("manifest"))
        return change(cmd)
    monkeypatch.setattr(batches, "ITEM_LIMIT", 2)
    monkeypatch.setattr(w.phone, "change", count_scans)
    approve(w, "shrink")
    receipt = finish(w)
    assert receipt["results"]["imported"] == 2 and receipt["results"]["failed"]
    assert len(scans) == 2 and scans[0] == scans[1]
    assert "V" in w.phone.library
