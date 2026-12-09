"""Tray savings must work on SQLite versions used by supported Python builds."""

from contextlib import closing

import pytest

from photocleaner import db


@pytest.mark.parametrize("preset,expected", [("source", 400), ("720", 800), (None, 800)])
def test_tray_prefers_the_staged_setting_then_smallest_ready_copy(tmp_path, preset, expected):
    with closing(db.connect(tmp_path)) as conn:
        aid = conn.execute(
            "INSERT INTO asset(key,fingerprint,kind,signature,bytes) VALUES('clip','fp','video','sig',1000)"
        ).lastrowid
        db.decide(conn, [aid], "shrink", preset=preset)
        conn.executemany(
            "INSERT INTO shrink_job(asset_id,preset,status,out_bytes) VALUES(?,?,?,?)",
            [(aid, "source", "ready", 600), (aid, "1080", "ready", 200),
             (aid, "720", "failed", 100)],
        )
        conn.commit()
        assert db.tray(conn)["shrink_bytes_measured"] == expected
