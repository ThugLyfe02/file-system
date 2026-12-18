"""Historical incident experience with complete cohorts and evidenced recovery.

This is a read-only institutional learning surface. Closure is not recovery,
and analogous incidents never authorize replay or corrective execution.
"""
from collections import defaultdict, Counter
import json

from .kernel import digest, integer
from .policy import require, CREWS, Invalid, Conflict, IntegrityError
from .projection import replay
from .decision_trace import _cursor
from .knowledge_survival import survival_curve

MAX_INCIDENTS = 1024
MAX_EVENTS = 4096
VERSION = "incident-experience-v1"
NS = 10**9


def _commit_after(db, p, event, cursor):
    row = db.execute(
        """SELECT seq,digest FROM events WHERE tenant=? AND kind='projection.commit'
           AND seq>? AND seq<=? ORDER BY seq LIMIT 1""",
        (p.tenant, event["seq"], cursor["seq"]),
    ).fetchone()
    if not row:
        raise IntegrityError("incident transition lacks sealed projection")
    return row


def _original_transition(db, p, event, cursor, incident_id):
    seal = _commit_after(db,p,event,cursor)
    entries = db.execute(
        """SELECT after_json FROM projection_journal WHERE tenant=? AND event_seq=?
           AND table_name='healing_incidents' AND json_extract(after_json,'$.incident_id')=?""",
        (p.tenant,seal["seq"],incident_id),
    ).fetchall()
    if len(entries) != 1:
        raise IntegrityError("incident transition is not unique in sealed projection")
    return json.loads(entries[0]["after_json"]),seal["digest"]


def _record(db,p,cursor,row,events):
    evidence = json.loads(row["evidence"])
    if digest(evidence)!=row["evidence_hash"]:
        raise IntegrityError("incident evidence digest mismatch")
    expected = (row["kind"],row["resource"],row["fence"],row["reason"])
    if (evidence["kind"],evidence["resource"],evidence["fence"],evidence["reason"])!=expected:
        raise IntegrityError("incident identity mismatch")
    if digest(list(expected))!=row["incident_id"]:
        raise IntegrityError("incident identity digest mismatch")
    opening = events.get("healing.incident")
    if not opening or json.loads(opening["payload"])["evidence_digest"]!=row["evidence_hash"]:
        raise IntegrityError("incident opening event mismatch")
    if opening["at_ns"]<row["opened_ns"] or opening["at_ns"]>cursor["at_ns"]:
        raise Conflict("incident time evidence inconsistent")
    details=evidence["details"]
    signature={"kind":row["kind"],"crew":details.get("crew"),"reason":row["reason"],
               "attempt":details.get("attempts"),
               "bound_dispatch":bool(details.get("dispatches") or details.get("dispatch_list_truncated"))}
    info={"incident_id":row["incident_id"],"resource":row["resource"],"fence":row["fence"],
          "signature":signature,"signature_digest":digest(signature),"state":row["state"],
          "action":evidence["action"],"opening_digest":opening["digest"],
          "opened_ns":opening["at_ns"],"evidence_digest":row["evidence_hash"],
          "recovery":None,"closure":None}
    recovery=events.get("healing.recovered")
    closure=events.get("healing.close")
    if recovery:
        if not opening["seq"]<recovery["seq"] or not opening["at_ns"]<=recovery["at_ns"]<=cursor["at_ns"]:
            raise Conflict("recovery time evidence inconsistent")
        original,seal=_original_transition(db,p,recovery,cursor,row["incident_id"])
        proof=json.loads(original["resolution"])
        if (original["state"]!="recovered" or original["reviewer"]!=recovery["actor"] or
                digest(proof)!=json.loads(recovery["payload"])["proof_digest"] or
                proof["task_id"]!=row["resource"] or proof["old_fence"]!=row["fence"] or
                proof["new_fence"]<=row["fence"]):
            raise IntegrityError("recovery proof does not bind original task")
        info["recovery"]={"duration_ns":recovery["at_ns"]-opening["at_ns"],
                          "event_digest":recovery["digest"],"seal_digest":seal,
                          "proof_digest":digest(proof),"new_fence":proof["new_fence"]}
    if closure:
        if closure["seq"]<=opening["seq"] or not opening["at_ns"]<=closure["at_ns"]<=cursor["at_ns"]:
            raise Conflict("closure time evidence inconsistent")
        if recovery and (closure["seq"]<=recovery["seq"] or closure["at_ns"]<recovery["at_ns"]):
            raise IntegrityError("closure precedes verified recovery")
        original,seal=_original_transition(db,p,closure,cursor,row["incident_id"])
        if (original["state"]!="closed" or original["reviewer"]!=closure["actor"] or
                json.loads(closure["payload"])["evidence_digest"]!=row["evidence_hash"]):
            raise IntegrityError("closure proof mismatch")
        info["closure"]={"duration_ns":closure["at_ns"]-opening["at_ns"],
                         "event_digest":closure["digest"],"seal_digest":seal}
    if (row["state"]=="closed")!=bool(closure) or (row["state"]=="recovered" and not recovery):
        raise IntegrityError("incident disposition does not match event history")
    # A contained retry is eligible for the time-to-verified-recovery cohort.
    # Nonretry incidents have a different endpoint and must not be pooled.
    info["retry_eligible"]=(row["kind"]=="task" and evidence["action"]=="requeued"
                            and row["reason"]=="expired_without_bound_dispatch"
                            and not signature["bound_dispatch"])
    info["age_ns"]=cursor["at_ns"]-opening["at_ns"]
    return info


def _summary(records,horizon_ns):
    eligible=[r for r in records if r["retry_eligible"]]
    matured=[r for r in eligible if r["age_ns"]>=horizon_ns]
    observed=[r for r in matured if r["recovery"] and r["recovery"]["duration_ns"]<=horizon_ns]
    # Distinct task support prevents repeated incidents from pretending to be
    # independent samples. Keep the incident-level denominator visible.
    recovered_resources={r["resource"] for r in observed}
    mature_resources={r["resource"] for r in matured}
    episodes=[{"duration_ns":r["recovery"]["duration_ns"] if r["recovery"] else r["age_ns"],
               "cause":"verified" if r["recovery"] else "censored"} for r in eligible]
    return {"incidents":len(records),"distinct_resources":len({(r["signature"]["kind"],r["resource"]) for r in records}),
            "states":dict(Counter(r["state"] for r in records)),
            "verified_recoveries":sum(r["recovery"] is not None for r in records),
            "closed_without_verified_recovery":sum(r["closure"] is not None and not r["recovery"] for r in records),
            "retry_incidents":len(eligible),"mature_retry_incidents":len(matured),
            "recovered_within_horizon":len(observed),
            "mature_distinct_tasks":len(mature_resources),"recovered_distinct_tasks":len(recovered_resources),
            "horizon_fraction":{"numerator":len(observed),"denominator":len(matured)} if matured else None,
            "time_to_verified_recovery":survival_curve(episodes),
            "unverified_retry_incidents":len(eligible)-sum(r["recovery"] is not None for r in eligible)}


def inspect(kernel,p,*,crew=None,through=None,horizon_seconds=300,limit=128):
    require(p,"admin","reviewer","orchestrator")
    if crew is not None and crew not in CREWS:
        raise Invalid("invalid crew")
    integer(horizon_seconds,1,86400*30)
    integer(limit,1,256)
    with kernel.transaction(write=False) as db:
        cursor=_cursor(kernel,db,p,through)
        state=replay(db,p.tenant,through=cursor["seq"])
        rows=list(state["healing_incidents"].values())
        if len(rows)>MAX_INCIDENTS:
            raise Conflict("incident history exceeds complete analysis bound")
        event_rows=db.execute(
            """SELECT * FROM events WHERE tenant=? AND seq<=?
               AND kind IN ('healing.incident','healing.recovered','healing.close')
               ORDER BY seq LIMIT ?""",(p.tenant,cursor["seq"],MAX_EVENTS+1),
        ).fetchall()
        if len(event_rows)>MAX_EVENTS:
            raise Conflict("incident event history exceeds complete analysis bound")
        events=defaultdict(dict)
        for event in event_rows:
            incident_id=json.loads(event["payload"])["incident_id"]
            if event["kind"] in events[incident_id]:
                raise IntegrityError("duplicate incident transition")
            events[incident_id][event["kind"]]=event
        if set(events)!={r["incident_id"] for r in rows}:
            raise IntegrityError("incident event and projection population mismatch")
        records=[_record(db,p,cursor,r,events[r["incident_id"]]) for r in rows]
        records=[r for r in records if crew is None or r["signature"]["crew"]==crew]
        records.sort(key=lambda r:(r["opened_ns"],r["incident_id"]))
        groups=defaultdict(list)
        for r in records:
            groups[r["signature_digest"]].append(r)
        summaries=[]
        for key,cohort in sorted(groups.items()):
            summary=_summary(cohort,horizon_seconds*NS)
            summaries.append({"signature_digest":key,"signature":cohort[0]["signature"],
                              **summary,"evidence_digest":digest(cohort)})
        summaries.sort(key=lambda r:(-r["unverified_retry_incidents"],-r["incidents"],r["signature_digest"]))
        return {"version":VERSION,"cursor":cursor,"crew":crew,"horizon_seconds":horizon_seconds,
                "total":_summary(records,horizon_seconds*NS),"groups":summaries[:limit],
                "group_count":len(summaries),"groups_truncated":len(summaries)>limit,
                "records":records[-limit:],"records_truncated":len(records)>limit,
                "evidence_digest":digest(records),"execution":False,
                "limitations":"Incident-level descriptive outcomes; repeated tasks are correlated. Closure is not recovery. No automatic retry."}
