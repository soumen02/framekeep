"""Optional, local Apple Vision feature prints. Revision 2 uses 768 little-endian floats."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import numpy as np

from .scan import preview_name

REVISION = 2
DIM = 768
# Across 40 fixture scenes the closest cross-scene pair was 0.1539. At 0.145,
# 30/40 crops, 1/40 bands and 39/40 mirrors qualified. Not calibrated on real photos.
MAX_DISTANCE = 0.145
BATCH = 128


def helper():
    if sys.platform != "darwin" or not shutil.which("swiftc"):
        return None
    source = Path(__file__).resolve().parents[2] / "tools/featureprint/main.swift"
    try:
        cache = Path.home() / "Library/Caches/LocalPhotoCleaner/featureprint"
        target = cache / hashlib.sha256(source.read_bytes()).hexdigest()
        if not target.is_file():
            cache.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=cache) as tmp:
                binary = Path(tmp) / "featureprint"
                subprocess.run(["swiftc", "-O", str(source), "-o", str(binary)], check=True,
                               capture_output=True, timeout=120)
                os.replace(binary, target)
        return target
    except (OSError, subprocess.SubprocessError):
        return None


def backfill(conn):
    dbpath = conn.execute("PRAGMA database_list").fetchone()[2]
    if not dbpath:
        return
    workspace = Path(dbpath).parent
    rows = conn.execute("SELECT id, key, fingerprint FROM asset WHERE feature_print IS NULL "
                        "AND analysed=1 AND kind IN ('photo','live')").fetchall()
    binary = helper() if rows else None
    if not binary:
        return
    checkpoint = not conn.in_transaction
    for start in range(0, len(rows), BATCH):
        batch = rows[start:start + BATCH]
        paths = []
        for row in batch:
            name = preview_name(row["key"])
            path = workspace / "views" / name
            paths.append(path if path.is_file() else workspace / "previews" / name)
        try:
            result = subprocess.run([binary], input="".join(json.dumps(str(p)) + "\n" for p in paths),
                                    capture_output=True, text=True, timeout=120, check=True)
            lines = result.stdout.splitlines()
            if len(lines) != len(batch):
                return
            updates = []
            for row, line in zip(batch, lines):
                record = json.loads(line)
                if record and record["revision"] == REVISION:
                    data = base64.b64decode(record["data"], validate=True)
                    if len(data) == 4 * DIM and np.isfinite(np.frombuffer(data, "<f4")).all():
                        updates.append((f"{REVISION}:{record['data']}", *row))
            conn.executemany("UPDATE asset SET feature_print=? WHERE id=? AND key=? AND fingerprint=? "
                             "AND feature_print IS NULL", updates)
            if checkpoint:
                conn.commit()
        except (OSError, subprocess.SubprocessError, ValueError, KeyError):
            return


def vector(blob):
    if isinstance(blob, str) and blob.startswith(f"{REVISION}:"):
        try:
            data = base64.b64decode(blob.split(":", 1)[1], validate=True)
        except ValueError:
            return None
        if len(data) == 4 * DIM:
            return np.frombuffer(data, "<f4")
    return None


def candidates(items):
    """Exact Euclidean radius search. Only one block of pair distances is resident at a time."""
    vectors, indices = [], []
    for i, item in enumerate(items):
        v = vector(item["feature_print"])
        if v is not None:
            indices.append(i)
            vectors.append(v)
    if len(indices) < 2:
        return
    matrix = np.stack(vectors)
    norms = np.einsum("ij,ij->i", matrix, matrix)
    for start in range(0, len(indices), 256):
        end = min(start + 256, len(indices))
        dots = matrix[start:end] @ matrix[start:].T
        squared = norms[start:end, None] + norms[None, start:] - 2 * dots
        # Exact float-vector check on candidates near the matrix-product rounding boundary.
        for a, b in zip(*np.nonzero(np.triu(squared <= MAX_DISTANCE**2 + 1e-5, k=1))):
            i, j = start + a, start + b
            distance = float(np.linalg.norm(matrix[i] - matrix[j]))
            if distance <= MAX_DISTANCE:
                yield indices[i], indices[j], distance
