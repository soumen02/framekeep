"""Workspace-local holds for Photos identities reconciled with an external trial.

Each original and each imported copy has its own meta entry. The key alone
enforces the hold. Its value records the evidence and confers no permission
to remove an original. A relist can change local row IDs and fingerprints.
"""

PREFIX = "trial.hold."
REASON = "This item belongs to the album trial. Compression and removal are on hold."


def held(conn, asset_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM asset a JOIN meta m ON m.key = ? || a.key "
        "WHERE a.id=? AND a.origin='phone'", (PREFIX, asset_id)
    ).fetchone() is not None


def filter_plan(conn, plan: dict) -> dict:
    ids = {row[0] for row in conn.execute(
        "SELECT a.id FROM meta m JOIN asset a ON a.key=substr(m.key, ?) "
        "WHERE m.key GLOB ? AND a.origin='phone'", (len(PREFIX) + 1, PREFIX + "*")
    )}
    if not ids:
        return plan
    result = dict(plan)
    result["trial_held"] = len(ids)
    for field in ("shrinks", "removals", "replaced"):
        result[field] = [row for row in plan[field] if row["id"] not in ids]
    result["remove_bytes"] = sum(row["bytes"] for row in result["removals"] if not row["blocked"])
    archive_bytes = result["remove_bytes"] + sum(row["bytes"] for row in result["replaced"])
    result["archive"] = {**plan["archive"], "bytes_needed": archive_bytes}
    return result
