import base64
import json
import subprocess

import numpy as np
import pytest
from PIL import ImageOps

from photocleaner import db, groups, vision
from photocleaner.fixtures import scene
from photocleaner.scan import preview_name


def insert(conn, key, kind="photo"):
    conn.execute("INSERT INTO asset(key, fingerprint, signature, kind, bytes, taken_at) "
                 "VALUES(?,?,?, ?,1,0)", (key, key, key, kind))


def test_missing_helper_and_complete_link(tmp_path, monkeypatch):
    conn = db.connect(tmp_path)
    monkeypatch.setattr(vision, "helper", lambda: None)
    for i, value in enumerate([0, 0.10, 0.21, 0.10]):
        key = str(i)
        insert(conn, key)
        v = np.zeros(vision.DIM, "<f4")
        v[0] = value
        revision = 1 if i == 3 else 2
        blob = str(revision) + ":" + base64.b64encode(v.tobytes()).decode()
        conn.execute("UPDATE asset SET feature_print=? WHERE key=?", (blob, key))
    insert(conn, "missing")
    assert groups.build(conn)["similar"] == 1
    assert conn.execute("SELECT count(*) FROM grp_member JOIN grp ON grp_id=id WHERE lens='similar'").fetchone()[0] == 2
    assert "0.100" in conn.execute("SELECT reason FROM grp WHERE lens='similar'").fetchone()[0]
    assert not list(conn.execute("SELECT * FROM decision"))


def test_native_edits_and_cache(tmp_path, monkeypatch):
    binary = vision.helper()
    if not binary:
        pytest.skip("Apple Vision helper unavailable")
    conn = db.connect(tmp_path)
    im = scene(31)
    band = im.copy()
    band.paste((240, 230, 220), (0, 756, 1200, 900))
    images = [im, im.crop((60, 45, 1140, 855)), band, ImageOps.mirror(im), scene(1)]
    paths = []
    for i, img in enumerate(images):
        key = str(i)
        insert(conn, key, "live" if i == 0 else "photo")
        path = tmp_path / ("views" if i == 0 else "previews") / preview_name(key)
        path.parent.mkdir(exist_ok=True)
        img.save(path, quality=88)
        paths.append(path)
    conn.commit()
    result = subprocess.check_output([binary, "--verify"], text=True,
                                     input="".join(json.dumps(str(p)) + "\n" for p in paths))
    native = [json.loads(line)["distance"] for line in result.splitlines()]
    assert groups.build(conn)["similar"] >= 1
    vs = np.stack([vision.vector(r[0]) for r in conn.execute("SELECT feature_print FROM asset ORDER BY key")])
    np.testing.assert_allclose(np.linalg.norm(vs - vs[0], axis=1), native, atol=1e-6)
    assert max(native[1:4]) < vision.MAX_DISTANCE < native[4]
    monkeypatch.setattr(vision, "helper", lambda: pytest.fail("recomputed cached prints"))
    groups.build(conn)
