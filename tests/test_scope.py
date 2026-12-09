import json
from types import SimpleNamespace

import pytest

from photocleaner import batches, db, scope
from photocleaner.apply import Applier


@pytest.fixture
def library(tmp_path):
    device = {"app": "0.5", "batch_protocol": 1, "batch_room": 9 * batches.GB}
    applier = Applier(tmp_path, SimpleNamespace(device=device, connected=True))
    c = db.connect(tmp_path)
    for key in "ABCD":
        c.execute("INSERT INTO asset(key,fingerprint,kind,signature,name,bytes,origin) "
                  "VALUES(?,?,'photo',?,?,50,'phone')", (key, "revision-" + key, key, key))
    c.execute("INSERT INTO asset(key,fingerprint,kind,signature,name,bytes,origin) "
              "VALUES('V','source-revision','video','video','movie.mov',200,'phone')")
    c.execute("INSERT INTO resource(asset_id,role,relpath,bytes,sha256) VALUES(5,'video','',200,'')")
    db.decide(c, [1,2], "remove")
    db.decide(c, [5], "shrink", "source")
    try:
        yield c, applier
    finally:
        c.close()


def test_run_review_scope_ignores_space_and_does_not_follow_new_choices(library, monkeypatch):
    c, a = library
    monkeypatch.setattr(batches, "ITEM_LIMIT", 1)
    public, approved = scope.capture(c, a)
    assert len(public["removals"]) == 2 and len(public["shrinks"]) == 1
    a.link.device["batch_room"] = 0
    assert scope.capture(c, a)[0]["review_token"] == public["review_token"]
    db.decide(c, [3], "remove")
    db.decide(c, [1], "protect")
    assert scope.capture(c, a)[0]["review_token"] != public["review_token"]
    window = scope.select(c, a, json.loads(json.dumps(approved)), ["shrink", "remove"])
    assert [r["key"] for r in window["removals"]] == ["B"]
    assert not window["shrinks"]
    a.link.device["batch_room"] = 9 * batches.GB
    assert len(scope.select(c, a, approved, ["shrink"])["shrinks"]) == 1


def test_run_preserves_required_group_survivor_after_reindex(library):
    c, a = library
    c.execute("INSERT INTO grp(id,lens,title) VALUES(9,'exact','copies')")
    c.executemany("INSERT INTO grp_member(grp_id,asset_id,keeper) VALUES(9,?,?)", [(1,0),(2,0),(4,1)])
    c.commit()
    _, approved = scope.capture(c, a)
    c.execute("DELETE FROM asset WHERE id=2")
    assert [r["key"] for r in scope.select(c, a, approved, ["remove"])["removals"]] == ["A"]
    c.execute("DELETE FROM asset WHERE id=4")
    c.execute("DELETE FROM grp WHERE id=9")
    assert not scope.select(c, a, approved, ["remove"])["removals"]


def test_run_album_destinations_and_members_do_not_expand(library):
    c, a = library
    c.execute("INSERT INTO album(id,name) VALUES(7,'Selected')")
    c.execute("INSERT INTO album_item(album_id,asset_id) VALUES(7,3)")
    _, approved = scope.capture(c, a)
    scope.pin_albums(c, approved, ["album"])
    c.execute("INSERT INTO album_item(album_id,asset_id) VALUES(7,4)")
    selected = scope.select(c, a, approved, ["album"], execution=True)
    assert selected["draft_members"] == {7:[3]} and selected["albums"][0]["count"] == 1
    c.execute("UPDATE album SET tag='changed' WHERE id=7")
    assert not scope.select(c, a, approved, ["album"], execution=True)["draft_members"]


def test_future_original_requires_upfront_opt_in_and_matching_verified_receipt(library):
    c, a = library
    _, approved = scope.capture(c, a)
    c.execute("INSERT INTO replacement(asset_key,tag,preset,new_key,state,src_fingerprint,out_sha256,created_at) "
              "VALUES('V','import-tag','source','D','verified','source-revision','checked-digest',0)")
    c.execute("DELETE FROM decision WHERE asset_id=5")
    assert not scope.select(c, a, approved, ["shrink"])["replaced"]
    assert not scope.select(c, a, approved, ["replaced"])["replaced"]
    assert [r["id"] for r in scope.select(c, a, approved, ["shrink","replaced"])["replaced"]] == [5]
    db.decide(c, [5], "keep")
    assert not scope.select(c, a, approved, ["shrink","replaced"])["replaced"]


def test_automatic_removal_groups_identifiers_without_reserving_video_space(library, monkeypatch):
    c, a = library
    monkeypatch.setattr(batches, "BATCH_BYTES", 10)
    a.link.device["batch_room"] = 0
    _, approved = scope.capture(c, a)
    window = scope.select(c, a, approved, ["remove"])
    assert len(window["removals"]) == 2
    assert window["remove_bytes"] == 100
    assert len(a.review(c)["removals"]) == 1


def test_run_token_pins_prepared_output(library):
    c, a = library
    path = a.ws / "prepared.mov"
    path.write_bytes(b"first!")
    c.execute("INSERT INTO shrink_job(asset_id,preset,status,out_path,out_bytes) VALUES(5,'source','ready',?,6)", (str(path),))
    preview, approved = scope.capture(c, a)
    new = a.ws / "other.mov"
    new.write_bytes(b"second")
    new.replace(path)
    assert scope.capture(c, a)[0]["review_token"] != preview["review_token"]
    assert not scope.select(c, a, approved, ["shrink"])["shrinks"]
