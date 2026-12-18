"""Temporal fact resolution over approved memory with explicit abstention.

Facts are data records, not executable prompts. Resolution deliberately declines
to choose truth when equally scoped current evidence contradicts itself.
"""
import json
from .policy import authorize, Denied, Invalid
from .kernel import bounded_text, integer, canonical, digest

FACT_KIND = "enterprise.fact.v1"

def fact_record(subject, predicate, value, *, valid_from_ns=0, valid_until_ns=None):
    subject = bounded_text(subject, 256)
    predicate = bounded_text(predicate, 128)
    integer(valid_from_ns, 0, 2**63-1)
    if valid_until_ns is not None:
        integer(valid_until_ns, valid_from_ns+1, 2**63-1)
    bounded_text(canonical(value), 4096)
    return canonical({"kind": FACT_KIND, "subject": subject, "predicate": predicate,
                      "value": value, "valid_from_ns": valid_from_ns,
                      "valid_until_ns": valid_until_ns})

def resolve(kernel, p, subject, predicate, *, valid_at_ns=None, known_at_ns=None):
    bounded_text(subject, 256)
    bounded_text(predicate, 128)
    now = kernel.clock()
    valid_at = now if valid_at_ns is None else integer(valid_at_ns, 0, 2**63-1)
    known_at = now if known_at_ns is None else integer(known_at_ns, 0, now)
    by_value = {}
    with kernel.transaction(write=False) as db:
        from .manifest import scope
        scope(kernel,db,p)
        # Transaction time is the write/promote event time. Select latest as known then.
        rows = db.execute("""SELECT m.* FROM memory m JOIN events e
                    ON e.tenant=m.tenant AND e.kind IN ('memory.write','memory.promote')
                    AND json_extract(e.payload,'$.path')=m.path
                    AND json_extract(e.payload,'$.version')=m.version
                    WHERE m.tenant=? AND e.at_ns<=?
                    ORDER BY m.path,m.version DESC""", (p.tenant, known_at))
        visited = set()
        for row in rows:
            path = row["path"]
            if path in visited:
                continue
            visited.add(path)
            try:
                authorize(p, path, "read")
                scope(kernel,db,p,"read",path)
            except Denied:
                continue
            if row["state"] != "trusted" or (row["expires_ns"] is not None and row["expires_ns"] <= now):
                continue
            from .freshness import current
            if not current(kernel,db,p,row):
                continue
            try:
                fact = json.loads(row["body"])
                if not isinstance(fact, dict) or fact.get("kind") != FACT_KIND:
                    continue
                validated = fact_record(fact["subject"], fact["predicate"], fact["value"],
                                        valid_from_ns=fact["valid_from_ns"], valid_until_ns=fact["valid_until_ns"])
                if canonical(fact) != validated:
                    continue
            except (ValueError, KeyError, TypeError):
                continue
            if fact["subject"] != subject or fact["predicate"] != predicate:
                continue
            if valid_at < fact["valid_from_ns"] or (fact["valid_until_ns"] is not None and valid_at >= fact["valid_until_ns"]):
                continue
            checksum = digest(fact["value"])
            group = by_value.setdefault(checksum, {"value": fact["value"], "evidence": []})
            group["evidence"].append({"path": path, "version": row["version"], "digest": row["digest"], "source": row["source"]})
    alternatives = list(by_value.values())
    status = "unknown" if not alternatives else "supported" if len(alternatives)==1 else "conflicted"
    return {"subject": subject, "predicate": predicate, "status": status,
            "value": alternatives[0]["value"] if status=="supported" else None,
            "alternatives": alternatives, "valid_at_ns": valid_at, "known_at_ns": known_at}
