"""Prospectively registered, fixed-window operational architecture fitness.

All captured attempts are included. Missing terminal or assessment evidence is
a veto, not an excuse to remove an unfavorable sample. Reports are observational
and never authorize an operational change.
"""
import json
from fractions import Fraction

from .kernel import canonical, digest, integer, bounded_text
from .policy import require, identifier, CREWS, Conflict, Denied, Invalid, IntegrityError
from .projection import verify, replay
from .decision_trace import _cursor

NS = 10**9
MAX_EVENTS = 8192
MAX_ATTEMPTS = 512
METRICS = ("quality", "governance", "reliability", "efficiency")
VERSION = "architecture-fitness-v1"


def _read(db, p, study_id):
    row = db.execute("SELECT * FROM fitness_studies WHERE tenant=? AND study_id=?",
                     (p.tenant, study_id)).fetchone()
    if not row:
        raise Denied("fitness study unavailable")
    spec = json.loads(row["spec"])
    report = json.loads(row["report"]) if row["report"] else None
    if digest(spec) != row["spec_hash"] or (report is not None and digest(report) != row["report_hash"]):
        raise IntegrityError("fitness study digest mismatch")
    return row, spec, report


def _window(db, p, crew, start, end, cursor, *, after=0):
    state = replay(db, p.tenant, through=cursor["seq"])
    # Include all events to verify clock ordering in the captured interval.
    events = db.execute(
        """SELECT seq,at_ns,kind,payload,digest FROM events WHERE tenant=? AND seq>? AND seq<=?
           AND at_ns>=? AND at_ns<? ORDER BY seq LIMIT ?""",
        (p.tenant, after, cursor["seq"], start, end, MAX_EVENTS+1),
    ).fetchall()
    if len(events) > MAX_EVENTS:
        raise Conflict("fitness window exceeds complete event bound")
    previous = start
    attempts = {}
    incidents = []
    # Once an event clock moves backwards, time windows are not reliable.
    regression = db.execute(
        """SELECT 1 FROM events a JOIN events b ON a.tenant=b.tenant AND a.seq=b.seq+1
           WHERE a.tenant=? AND a.seq<=? AND a.at_ns<b.at_ns LIMIT 1""",
        (p.tenant, cursor["seq"]),
    ).fetchone()
    if regression:
        raise Conflict("ledger clock regression prevents window comparison")
    for row in events:
        if row["at_ns"] < previous:
            raise Conflict("non-monotonic event clock")
        previous = row["at_ns"]
        if row["kind"] not in {"task.claim", "task.finish", "task.exhausted", "performance.review"}:
            continue
        payload = json.loads(row["payload"])
        task_id = payload["task_id"]
        key = (task_id, payload["fence"])
        task = state["tasks"].get((p.tenant, task_id))
        if not task:
            raise IntegrityError("task event lacks sealed task")
        if task["crew"] != crew:
            continue
        if row["kind"] == "task.claim":
            if key in attempts:
                raise IntegrityError("duplicate claim")
            if len(attempts) >= MAX_ATTEMPTS:
                raise Conflict("fitness window exceeds complete attempt bound")
            attempts[key] = {"task_id": task_id, "fence": key[1], "claim_digest": row["digest"],
                             "claim_ns": row["at_ns"], "finish": None, "review": None}
        elif key in attempts:
            attempt = attempts[key]
            name = "finish" if row["kind"] in {"task.finish","task.exhausted"} else "review"
            if attempt[name] is not None:
                raise IntegrityError("duplicate attempt evidence")
            if name == "finish":
                attempt[name] = {"state": payload.get("state","failed"), "digest": row["digest"],
                                 "at_ns": row["at_ns"]}
            else:
                if attempt["finish"] is None:
                    raise IntegrityError("review precedes factual finish")
                attempt[name] = {"metrics": payload["metrics"], "digest": row["digest"]}
                if payload["metrics"]["severity"] != "none" or payload["metrics"]["governance"] < 80:
                    incidents.append(row["digest"])
    rows = list(attempts.values())
    count = len(rows)
    finished = sum(r["finish"] is not None for r in rows)
    success = sum(r["finish"] is not None and r["finish"]["state"] == "complete" for r in rows)
    reviewed = [r["review"]["metrics"] for r in rows if r["review"]]
    # Metrics include missing attempts as zero, in addition to an explicit veto.
    sums = {name: sum(m[name] for m in reviewed) for name in METRICS}
    return {"start_ns": start, "end_ns": end, "cursor": cursor, "claims": count,
            "finished": finished, "success": success, "reviewed": len(reviewed),
            "missing_finish": count-finished, "missing_review": count-len(reviewed),
            "metric_sums": sums, "metric_means": {k: round(v/count, 6) if count else None for k,v in sums.items()},
            "governance_incidents": incidents, "attempt_digest": digest(rows),
            "attempts": rows}


def _compare(baseline, candidate, minimum):
    reasons = []
    for name, window in (("baseline", baseline), ("candidate", candidate)):
        if window["claims"] < minimum:
            reasons.append(name+"_insufficient_claims")
        if window["missing_finish"] or window["missing_review"]:
            reasons.append(name+"_incomplete_evidence")
        if window["governance_incidents"]:
            reasons.append(name+"_governance_incident")
    differences = {}
    if baseline["claims"] and candidate["claims"]:
        for name in (*METRICS, "success_rate"):
            b = baseline["success"]*100 if name == "success_rate" else baseline["metric_sums"][name]
            c = candidate["success"]*100 if name == "success_rate" else candidate["metric_sums"][name]
            change = Fraction(c,candidate["claims"])-Fraction(b,baseline["claims"])
            differences[name] = {"numerator": change.numerator, "denominator": change.denominator}
            if change < 0:
                reasons.append(name+"_regression")
    positive = any(d["numerator"] > 0 for d in differences.values())
    classification = "inconclusive" if any("insufficient" in r or "incomplete" in r for r in reasons) else (
        "regression_or_guardrail" if reasons else "observed_improvement" if positive else "observed_noninferiority")
    return {"classification": classification, "reasons": reasons, "differences": differences,
            "eligible_for_review": not reasons, "causal": False, "execution": False}


class Fitness:
    def __init__(self, kernel):
        self.kernel = kernel

    def register(self, p, study_id, crew, *, duration_seconds=300, min_claims=3, hypothesis):
        require(p, "admin", "orchestrator")
        identifier(study_id)
        if crew not in CREWS:
            raise Invalid("invalid crew")
        integer(duration_seconds,60,86400)
        integer(min_claims,3,128)
        bounded_text(hypothesis,512)
        with self.kernel.transaction() as db:
            verify(db,p.tenant)
            cursor = _cursor(self.kernel,db,p,None)
            now = self.kernel.clock()
            if now < cursor["at_ns"] or now < duration_seconds*NS:
                raise Conflict("registration clock invalid")
            if db.execute("SELECT 1 FROM fitness_studies WHERE tenant=? AND study_id=?",
                          (p.tenant,study_id)).fetchone():
                raise Conflict("study already registered")
            if db.execute("SELECT 1 FROM fitness_studies WHERE tenant=? AND crew=? AND state='registered'",
                          (p.tenant,crew)).fetchone():
                raise Conflict("one pending architecture study per crew")
            baseline = _window(db,p,crew,now-duration_seconds*NS,now,cursor)
            spec = {"version":VERSION,"crew":crew,"hypothesis":hypothesis,"start_ns":now,
                    "end_ns":now+duration_seconds*NS,"min_claims":min_claims,
                    "baseline":baseline,"baseline_digest":digest(baseline)}
            checksum = digest(spec)
            db.execute("INSERT INTO fitness_studies VALUES(?,?,?,?,?,?,'registered',NULL,NULL,NULL)",
                       (p.tenant,study_id,crew,p.subject,canonical(spec),checksum))
            self.kernel._event(db,p,"fitness.register",{"study_id":study_id,"spec_digest":checksum})
        return {"state":"registered","digest":checksum,"spec":spec}

    def evaluate(self,p,study_id,*,spec_hash):
        require(p,"admin","reviewer")
        identifier(study_id)
        with self.kernel.transaction() as db:
            verify(db,p.tenant)
            row,spec,_ = _read(db,p,study_id)
            if row["author"] == p.subject:
                raise Denied("independent evaluator required")
            if row["state"] != "registered" or row["spec_hash"] != spec_hash:
                raise Conflict("study state or digest mismatch")
            if self.kernel.clock() < spec["end_ns"]:
                raise Conflict("fixed observation horizon not reached")
            cursor = _cursor(self.kernel,db,p,None)
            if cursor["at_ns"] > self.kernel.clock():
                raise Conflict("evaluation clock invalid")
            baseline = spec["baseline"]
            reconstructed = _window(db,p,spec["crew"],baseline["start_ns"],baseline["end_ns"],baseline["cursor"])
            if digest(reconstructed) != spec["baseline_digest"]:
                raise IntegrityError("registered baseline evidence differs")
            candidate = _window(db,p,spec["crew"],spec["start_ns"],spec["end_ns"],cursor,
                                after=baseline["cursor"]["seq"])
            report = {"version":VERSION,"baseline_digest":spec["baseline_digest"],"candidate":candidate,
                      "candidate_digest":digest(candidate),**_compare(baseline,candidate,spec["min_claims"]),
                      "limitations":"Fixed-window observational attempt cohort; workloads and personnel can differ."}
            checksum = digest(report)
            db.execute("UPDATE fitness_studies SET state='evaluated',reviewer=?,report=?,report_hash=? WHERE tenant=? AND study_id=?",
                       (p.subject,canonical(report),checksum,p.tenant,study_id))
            self.kernel._event(db,p,"fitness.evaluate",{"study_id":study_id,"report_digest":checksum,
                                                      "classification":report["classification"]})
        return {"state":"evaluated","report":report,"report_digest":checksum}

    def status(self,p,study_id):
        require(p,"admin","reviewer","orchestrator")
        identifier(study_id)
        with self.kernel.transaction(write=False) as db:
            self.kernel._verify_ledger(db,p.tenant)
            verify(db,p.tenant)
            row,spec,report = _read(db,p,study_id)
            return {"state":row["state"],"spec":spec,"digest":row["spec_hash"],
                    "report":report,"report_digest":row["report_hash"]}
