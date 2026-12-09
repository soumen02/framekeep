"""Workspace confirmations for deleting every member of a specific reviewed Photos group."""
import hashlib
import json

PREFIX = "apply.whole_group."


def reviewed(conn):
    """Find all-remove groups. A confirmation follows Photos identities across index rebuilds."""
    rows = conn.execute("""
        SELECT g.id,g.lens,g.title,m.asset_id,a.key,a.fingerprint,a.origin,d.source,d.updated_at,
               EXISTS(SELECT 1 FROM replacement r WHERE r.asset_key=a.key)
               OR EXISTS(SELECT 1 FROM meta t WHERE t.key='trial.hold.' || a.key) AS held
        FROM grp g JOIN grp_member m ON m.grp_id=g.id JOIN asset a ON a.id=m.asset_id
        JOIN decision d ON d.asset_id=a.id
        WHERE g.lens IN ('similar','exact') AND NOT EXISTS (
            SELECT 1 FROM grp_member other LEFT JOIN decision choice ON choice.asset_id=other.asset_id
            WHERE other.grp_id=g.id AND COALESCE(choice.action,'')!='remove')
        ORDER BY g.id,a.key
    """)
    groups = {}
    for gid, lens, title, aid, key, fp, origin, source, updated, held in rows:
        group = groups.setdefault(gid, dict(id=gid, lens=lens, title=title, ids=[], choices=[], eligible=True))
        group["ids"].append(aid)
        # Automatic exact-copy ticks are recreated on each regroup. User choices have stable edit times.
        group["choices"].append((key, fp, source, updated if source == "user" else None))
        if origin != "phone" or held:
            group["eligible"] = False
    saved = {r[0] for r in conn.execute("SELECT key FROM meta WHERE key GLOB ?", (PREFIX + "*",))}
    for group in groups.values():
        signature = json.dumps([group["lens"], group["choices"]], separators=(",", ":"))
        group["token"] = hashlib.sha256(signature.encode()).hexdigest()
        group["confirmed"] = group["eligible"] and PREFIX + group["token"] in saved
    # A confirmed group sharing a member with a held group cannot be selected in full.
    held_ids = {aid for g in groups.values() if not g["confirmed"] for aid in g["ids"]}
    for unit in units(g["ids"] for g in groups.values() if g["confirmed"]):
        if unit & held_ids:
            held_ids.update(unit)
    for group in groups.values():
        if not held_ids.isdisjoint(group["ids"]):
            group["confirmed"] = False
    return list(groups.values())


def units(groups):
    """Overlapping whole-group approvals share one deletion window."""
    components = []
    for ids in groups:
        joined = set(ids)
        separate = []
        for component in components:
            if component.isdisjoint(joined):
                separate.append(component)
            else:
                joined.update(component)
        components = separate + [joined]
    return components
