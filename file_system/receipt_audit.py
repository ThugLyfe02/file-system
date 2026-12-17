"""Cross-domain recovery inspection for a local effect sink.

Read both independent stores, establish a consistent target snapshot, and
report contradictions. The inspector never applies or seals any effect.
"""
import json
from .kernel import digest,integer
from .policy import require,IntegrityError,Conflict
from .projection import verify

TERMINAL={"confirmed","confirmed_stale","sealed"}

def inspect(kernel,p,sink,*,limit=1024):
    require(p,"admin","reviewer")
    integer(limit,1,4096)
    with kernel.transaction(write=False) as db:
        head=kernel._verify_ledger(db,p.tenant)
        verify(db,p.tenant)
        rows=db.execute("SELECT * FROM effect_outbox WHERE tenant=? ORDER BY effect_id LIMIT ?",
                        (p.tenant,limit+1)).fetchall()
        if len(rows)>limit:
            raise Conflict("effect inventory exceeds complete audit limit")
        # The target uses its transaction to serialize against apply/seal. The
        # kernel snapshot may predate this target snapshot; mismatches are
        # advisory until the operator quiesces both commit domains.
        with sink._transaction() as target:
            identity=target.execute("SELECT id,key_id FROM identity").fetchall()
            if len(identity)!=1 or tuple(identity[0])!=(sink.id,sink.key_id):
                raise IntegrityError("configured effect target store identity changed")
            receipts=target.execute("SELECT * FROM receipts WHERE tenant=? ORDER BY effect_id LIMIT ?",
                                    (p.tenant,limit+1)).fetchall()
            if len(receipts)>limit:
                raise Conflict("receipt inventory exceeds complete audit limit")
            by_id={}
            for entry in receipts:
                receipt=json.loads(entry["receipt"])
                sink.verify(receipt,p.tenant,entry["effect_id"],entry["request_hash"])
                by_id[entry["effect_id"]]=receipt
        findings=[]
        for row in rows:
            eid=row["effect_id"]
            if (row["sink"],row["key_id"])!=(sink.id,sink.key_id):
                findings.append({"effect_id":eid,"finding":"different_configured_sink"})
                continue
            receipt=by_id.pop(eid,None)
            local=json.loads(row["receipt"]) if row["receipt"] else None
            if local:
                sink.verify(local,p.tenant,eid,row["request_hash"])
            if receipt and receipt["body"]["request_hash"]!=row["request_hash"]:
                findings.append({"effect_id":eid,"finding":"request_binding_conflict"})
            elif row["state"] in TERMINAL and receipt is None:
                findings.append({"effect_id":eid,"finding":"terminal_receipt_missing"})
            elif row["state"] in TERMINAL and local!=receipt:
                findings.append({"effect_id":eid,"finding":"terminal_receipt_divergence"})
            elif row["state"]=="queued" and receipt:
                findings.append({"effect_id":eid,"finding":"receipt_for_undispatched_intent"})
            elif row["state"] in {"dispatching","ambiguous"}:
                findings.append({"effect_id":eid,"finding":"receipt_requires_reconciliation" if receipt else "uncertain_no_receipt"})
            elif row["state"] in TERMINAL:
                expected="sealed" if row["state"]=="sealed" else "applied"
                if not receipt or receipt["body"]["state"]!=expected:
                    findings.append({"effect_id":eid,"finding":"terminal_disposition_conflict"})
        for eid in sorted(by_id):
            findings.append({"effect_id":eid,"finding":"orphan_target_receipt"})
        return {"head":head,"sink":sink.id,"key_id":sink.key_id,"kernel_count":len(rows),
                "target_count":len(receipts),"findings":findings,
                "receipt_inventory_digest":digest([json.loads(x["receipt"]) for x in receipts]),
                "disposition":"review_required" if findings else "consistent_snapshot",
                "limitations":"Independent snapshots are not globally atomic. Quiesce both stores before cutover."}
