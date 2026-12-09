"""The local record: what was found, how it was grouped, and what you decided."""
from __future__ import annotations

from . import whole_groups

import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS asset (
    id INTEGER PRIMARY KEY,
    key TEXT UNIQUE NOT NULL,          -- path of the main file, relative to the scanned folder
    fingerprint TEXT NOT NULL,         -- names, sizes and modified times of its files, to detect change
    kind TEXT NOT NULL,                -- photo | live | video
    signature TEXT NOT NULL,           -- checksums of every file that makes up the item
    bytes INTEGER NOT NULL,
    taken_at REAL, taken_src TEXT,
    lat REAL, lon REAL,
    width INTEGER, height INTEGER,
    duration REAL, codec TEXT, fps REAL, bitrate INTEGER,
    video_class TEXT, audio_tracks INTEGER,
    camera TEXT, source TEXT,
    phash TEXT, sharp REAL,
    edited INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    name TEXT,                         -- file name to show
    origin TEXT NOT NULL DEFAULT 'folder',   -- folder | phone
    analysed INTEGER NOT NULL DEFAULT 1,
    favorite INTEGER NOT NULL DEFAULT 0,
    albums TEXT NOT NULL DEFAULT '[]', -- names of your own albums it is in
    subtypes TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS resource (
    id INTEGER PRIMARY KEY,
    asset_id INTEGER NOT NULL REFERENCES asset(id) ON DELETE CASCADE,
    role TEXT NOT NULL,                -- photo | video | paired_video | raw | sidecar
    relpath TEXT NOT NULL,
    bytes INTEGER NOT NULL,            -- 0 when the phone did not report a size
    sha256 TEXT NOT NULL,              -- empty until hashed
    idx INTEGER NOT NULL DEFAULT 0,    -- position among the item's files on the phone
    filename TEXT
);

CREATE TABLE IF NOT EXISTS grp (
    id INTEGER PRIMARY KEY,
    lens TEXT NOT NULL,                -- exact | similar
    title TEXT, reason TEXT
);
CREATE TABLE IF NOT EXISTS grp_member (
    grp_id INTEGER NOT NULL REFERENCES grp(id) ON DELETE CASCADE,
    asset_id INTEGER NOT NULL REFERENCES asset(id) ON DELETE CASCADE,
    keeper INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    PRIMARY KEY (grp_id, asset_id)
);

CREATE TABLE IF NOT EXISTS decision (
    asset_id INTEGER PRIMARY KEY REFERENCES asset(id) ON DELETE CASCADE,
    action TEXT NOT NULL,              -- remove | keep | protect | shrink
    source TEXT NOT NULL,              -- user | preticked
    updated_at REAL NOT NULL,
    preset TEXT                        -- for 'shrink': the chosen option, or NULL for the suggested one
);
CREATE TABLE IF NOT EXISTS decision_log (
    id INTEGER PRIMARY KEY,
    batch INTEGER NOT NULL,
    asset_id INTEGER NOT NULL,
    prev_action TEXT, prev_source TEXT, prev_preset TEXT
);

CREATE TABLE IF NOT EXISTS album (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS album_item (
    album_id INTEGER NOT NULL REFERENCES album(id) ON DELETE CASCADE,
    asset_id INTEGER NOT NULL REFERENCES asset(id) ON DELETE CASCADE,
    PRIMARY KEY (album_id, asset_id)
);

CREATE TABLE IF NOT EXISTS shrink_job (
    id INTEGER PRIMARY KEY,
    asset_id INTEGER NOT NULL REFERENCES asset(id) ON DELETE CASCADE,
    preset TEXT NOT NULL,
    status TEXT NOT NULL,              -- running | ready | discarded | failed
    out_path TEXT, out_bytes INTEGER,
    seconds REAL, detail TEXT,
    UNIQUE (asset_id, preset)
);

-- Changes sent to the phone. Assets are named by their key here, never by row id, because the
-- rows of removed items are deleted and these records must outlive them.
CREATE TABLE IF NOT EXISTS batch (
    id INTEGER PRIMARY KEY,
    started_at REAL NOT NULL, finished_at REAL,
    state TEXT NOT NULL,               -- archiving | sending | confirm_on_phone | verifying | done | failed | cancelled
    kinds TEXT NOT NULL, archive INTEGER NOT NULL,
    message TEXT, results TEXT
);
CREATE TABLE IF NOT EXISTS ledger (    -- append-only: intent is written before a change is sent, the outcome after
    id INTEGER PRIMARY KEY,
    batch_id INTEGER NOT NULL, at REAL NOT NULL,
    step TEXT NOT NULL,                -- check | album | merge | import | archive | delete
    asset_key TEXT, name TEXT, bytes INTEGER,
    event TEXT NOT NULL,               -- intent | done | skipped | failed | cancelled | ambiguous
    detail TEXT
);
CREATE TABLE IF NOT EXISTS apply_run (
    id INTEGER PRIMARY KEY, started_at REAL NOT NULL, kinds TEXT NOT NULL, manifest TEXT NOT NULL,
    total INTEGER NOT NULL, state TEXT NOT NULL, message TEXT NOT NULL,
    storage_alert TEXT, stop_requested INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS run_import (
    run_id INTEGER NOT NULL, asset_key TEXT NOT NULL, tag TEXT NOT NULL, new_key TEXT NOT NULL, digest TEXT NOT NULL,
    PRIMARY KEY(run_id,asset_key)
);
CREATE TABLE IF NOT EXISTS run_attempt (
    run_id INTEGER NOT NULL REFERENCES apply_run(id), kind TEXT NOT NULL, asset_key TEXT NOT NULL,
    album_id INTEGER NOT NULL, batch_id INTEGER NOT NULL, PRIMARY KEY(run_id,kind,asset_key,album_id)
);
CREATE TABLE IF NOT EXISTS batch_attempt (
    kind TEXT NOT NULL, asset_key TEXT NOT NULL, album_id INTEGER NOT NULL DEFAULT 0,
    batch_id INTEGER NOT NULL,
    PRIMARY KEY(kind, asset_key, album_id)
);
CREATE TABLE IF NOT EXISTS archive_item (
    id INTEGER PRIMARY KEY,
    batch_id INTEGER NOT NULL, asset_key TEXT NOT NULL, name TEXT,
    archived_at REAL NOT NULL, manifest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS replacement (   -- a smaller copy of a video saved to the phone
    id INTEGER PRIMARY KEY,
    asset_key TEXT UNIQUE NOT NULL,    -- the original
    tag TEXT UNIQUE NOT NULL,          -- travels with the copy so a repeat attempt never saves it twice
    preset TEXT, out_path TEXT, out_bytes INTEGER, out_sha256 TEXT, src_bytes INTEGER,
    src_fingerprint TEXT,              -- the original as it was when the copy was made from it
    new_key TEXT,                      -- the copy, once the phone has reopened and checked it
    state TEXT NOT NULL,               -- sent | verified | ambiguous | original_removed
    detail TEXT, created_at REAL NOT NULL
);
"""

MIGRATIONS = [
    ("batch", "run_id", "INTEGER"),
    ("batch", "video_seconds", "REAL"),
    ("asset", "feature_print", "TEXT"),
    ("asset", "name", "TEXT"), ("asset", "origin", "TEXT NOT NULL DEFAULT 'folder'"),
    ("asset", "analysed", "INTEGER NOT NULL DEFAULT 1"), ("asset", "favorite", "INTEGER NOT NULL DEFAULT 0"),
    ("asset", "albums", "TEXT NOT NULL DEFAULT '[]'"), ("asset", "subtypes", "TEXT NOT NULL DEFAULT ''"),
    ("decision", "preset", "TEXT"), ("decision_log", "prev_preset", "TEXT"),
    ("resource", "idx", "INTEGER NOT NULL DEFAULT 0"), ("resource", "filename", "TEXT"),
    ("asset", "album_refs", "TEXT NOT NULL DEFAULT '[]'"),   # the phone's own album ids, titles, and whether we may add
    ("replacement", "src_fingerprint", "TEXT"),
    ("album", "tag", "TEXT"),                                # so a repeated attempt never creates a draft album twice
    ("asset", "wanted", "INTEGER"),                          # 1 read it from the phone, 0 hold, NULL not decided yet
    ("asset", "edit_by", "TEXT"),                            # who made the edit the phone records: camera, photos, ? (unreadable); NULL not read yet
    ("asset", "edit_ops", "TEXT"),                           # what the edit is, e.g. Crop or Trim+Crop
    ("asset", "rendered_bytes", "INTEGER"),                  # an edited clip's edited version, kept by the phone as its own file
    ("asset", "frames", "TEXT"),                             # a clip's larger frames: 'count:across', '' none could be made
]

ACTIONS = {"remove", "keep", "protect", "shrink"}


def connect(workspace: Path) -> sqlite3.Connection:
    workspace.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(workspace / "cleaner.db", timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    for table, column, decl in MIGRATIONS:  # workspaces made by an earlier build
        if column not in {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
    # Looking for files of the same size is asked on every poll; without this it slows with the library.
    conn.execute("CREATE INDEX IF NOT EXISTS resource_twin ON resource(role, bytes)")
    conn.execute("CREATE INDEX IF NOT EXISTS resource_asset_role ON resource(asset_id, role)")
    return conn


def get_meta(conn, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(conn, key: str, value: str) -> None:
    conn.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, value))


# ---------------------------------------------------------------- decisions

def decide(conn, asset_ids: list[int], action: str | None, preset: str | None = None,
           batch: int | None = None) -> dict:
    """Record a choice for some items. `None` clears the choice.

    Protect wins: an item you protected cannot be staged for removal from anywhere.
    Returns the ids that were changed and the ids that were refused.
    """
    if action is not None and action not in ACTIONS:
        raise ValueError(f"unknown action {action!r}")
    # Several calls sharing one `batch` are undone together, as one step.
    batch = batch or (conn.execute("SELECT COALESCE(MAX(batch),0) FROM decision_log").fetchone()[0]) + 1
    changed, refused = [], []
    for aid in asset_ids:
        if not conn.execute("SELECT 1 FROM asset WHERE id=?", (aid,)).fetchone():
            continue
        cur = conn.execute("SELECT action, source, preset FROM decision WHERE asset_id=?", (aid,)).fetchone()
        if cur and cur["action"] == "protect" and action in ("remove", "shrink"):
            refused.append(aid)
            continue
        conn.execute("INSERT INTO decision_log(batch, asset_id, prev_action, prev_source, prev_preset) VALUES(?,?,?,?,?)",
                     (batch, aid, cur["action"] if cur else None, cur["source"] if cur else None,
                      cur["preset"] if cur else None))
        if action is None:
            conn.execute("DELETE FROM decision WHERE asset_id=?", (aid,))
        else:
            conn.execute(
                "INSERT INTO decision(asset_id, action, source, updated_at, preset) VALUES(?,?,?,?,?) "
                "ON CONFLICT(asset_id) DO UPDATE SET action=excluded.action, source='user', "
                "updated_at=excluded.updated_at, preset=excluded.preset",
                (aid, action, "user", time.time(), preset if action == "shrink" else None))
        changed.append(aid)
    conn.commit()
    return {"changed": changed, "refused": refused, "batch": batch}


def undo(conn) -> int:
    """Reverse the most recent choice. Returns how many items were restored."""
    batch = conn.execute("SELECT MAX(batch) FROM decision_log").fetchone()[0]
    if batch is None:
        return 0
    rows = conn.execute("SELECT * FROM decision_log WHERE batch=? ORDER BY id DESC", (batch,)).fetchall()
    for r in rows:
        if r["prev_action"] is None:
            conn.execute("DELETE FROM decision WHERE asset_id=?", (r["asset_id"],))
        else:
            conn.execute(
                "INSERT INTO decision(asset_id, action, source, updated_at, preset) VALUES(?,?,?,?,?) "
                "ON CONFLICT(asset_id) DO UPDATE SET action=excluded.action, source=excluded.source, "
                "updated_at=excluded.updated_at, preset=excluded.preset",
                (r["asset_id"], r["prev_action"], r["prev_source"], time.time(), r["prev_preset"]))
    conn.execute("DELETE FROM decision_log WHERE batch=?", (batch,))
    conn.commit()
    return len(rows)


def discard_all(conn) -> None:
    """Throw away every choice and every draft album. Pre-ticks come back on the next grouping."""
    conn.execute("DELETE FROM decision")
    conn.execute("DELETE FROM decision_log")
    conn.execute("DELETE FROM album")
    conn.commit()


def tray(conn) -> dict:
    """Everything staged, each item counted once, plus any group left with no survivor."""
    rows = conn.execute(
        "SELECT a.id, COALESCE(a.name, a.key) AS key, a.kind, a.bytes, d.action, d.source, d.preset FROM decision d JOIN asset a ON a.id=d.asset_id "
        "WHERE d.action IN ('remove','shrink','protect') ORDER BY a.bytes DESC").fetchall()
    items = [dict(r) for r in rows]
    groups = whole_groups.reviewed(conn)
    blocked = [{k: g[k] for k in ("id", "lens", "title")} for g in groups if not g["confirmed"]]
    shrink = conn.execute(
        "SELECT COALESCE(SUM(a.bytes - j.out_bytes),0) FROM decision d JOIN asset a ON a.id=d.asset_id "
        "JOIN shrink_job j ON j.asset_id=a.id AND j.status='ready' AND j.id = COALESCE("
        "  (SELECT id FROM shrink_job WHERE asset_id=a.id AND status='ready' AND preset=d.preset LIMIT 1), "
        "  (SELECT id FROM shrink_job WHERE asset_id=a.id AND status='ready' ORDER BY out_bytes, id LIMIT 1)) "
        "WHERE d.action='shrink'").fetchone()[0]
    albums = [dict(r) for r in conn.execute(
        "SELECT al.id, al.name, COUNT(ai.asset_id) AS items FROM album al LEFT JOIN album_item ai ON ai.album_id=al.id "
        "GROUP BY al.id ORDER BY al.name").fetchall()]
    return {
        "items": items,
        "remove_count": sum(1 for i in items if i["action"] == "remove"),
        "remove_bytes": sum(i["bytes"] for i in items if i["action"] == "remove"),
        "preticked_count": sum(1 for i in items if i["action"] == "remove" and i["source"] == "preticked"),
        "shrink_count": sum(1 for i in items if i["action"] == "shrink"),
        "shrink_bytes_measured": shrink,
        "protected_count": sum(1 for i in items if i["action"] == "protect"),
        "blocked_groups": blocked, "confirmed_group_count": sum(g["confirmed"] for g in groups),
        "albums": albums,
        "can_undo": conn.execute("SELECT 1 FROM decision_log LIMIT 1").fetchone() is not None,
    }
