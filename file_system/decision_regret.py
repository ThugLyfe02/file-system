"""Claim-time opportunity accounting; never fabricate counterfactual outcomes."""
import json
from fractions import Fraction

from .kernel import digest, integer
from .policy import require, identifier, Denied, Conflict, IntegrityError
from .projection import verify

MAX_OPTIONS = 128
VERSION = "decision-opportunity-v1"


def capture(kernel, db, p, selected, fence, rollout):
    """Record the exact, bounded first-attempt planned cohort before the lease.

    This is a diagnostic only: neither ranking nor eligibility is changed.
    Non-planned alternatives do not have comparable approved score metadata.
    """
    from .rsi import _plan_step
    from .workflow import validate_task_evidence

    cache = {}
    if selected["attempts"] or _plan_step(db, p, selected, cache=cache) is None:
        return
    rows = db.execute(
        "SELECT * FROM tasks WHERE tenant=? AND crew=? AND state='queued' ORDER BY task_id LIMIT ?",
        (p.tenant, p.crew, MAX_OPTIONS + 1),
    ).fetchall()
    snapshot = {
        "version": VERSION, "selected": selected["task_id"], "fence": fence,
        "crew": p.crew, "rollout": rollout["rollout_id"] if rollout else None,
        "scope": "eligible approved first-attempt planned tasks",
    }
    if len(rows) > MAX_OPTIONS:
        snapshot.update(state="abstain", reason="queue_bound", options=[])
    else:
        options = []
        for row in rows:
            if row["attempts"]:
                continue
            step = _plan_step(db, p, row, cache=cache)
            if step is None:
                continue
            states = [
                db.execute("SELECT state FROM tasks WHERE tenant=? AND task_id=?",
                           (p.tenant, dep)).fetchone()
                for dep in json.loads(row["dependencies"])
            ]
            if any(x is None or x["state"] != "complete" for x in states):
                continue
            try:
                validate_task_evidence(kernel, db, p, row)
            except (Denied, Conflict):
                continue
            options.append({
                "task_id": row["task_id"], "value": step["value"],
                "units": step["units"], "risk": step["risk"], "step_digest": digest(step),
            })
        if not any(x["task_id"] == selected["task_id"] for x in options):
            # Time-sensitive authorization/evidence could change during the scan.
            snapshot.update(state="abstain", reason="selected_not_reconfirmed", options=[])
        else:
            snapshot.update(state="captured", options=options)
    snapshot["snapshot_digest"] = digest(snapshot)
    kernel._event(db, p, "decision.snapshot", snapshot)


def _fraction(value):
    return {"numerator": value.numerator, "denominator": value.denominator}


def _analyze(db, p, event):
    snapshot = json.loads(event["payload"])
    checksum = snapshot.pop("snapshot_digest")
    if digest(snapshot) != checksum or snapshot["version"] != VERSION:
        raise IntegrityError("decision snapshot digest mismatch")
    claim = db.execute("SELECT * FROM events WHERE tenant=? AND seq=?",
                       (p.tenant, event["seq"] + 1)).fetchone()
    if not claim or claim["kind"] != "task.claim" or claim["actor"] != event["actor"]:
        raise IntegrityError("snapshot not adjacent to corresponding claim")
    body = json.loads(claim["payload"])
    task_id, fence = snapshot["selected"], snapshot["fence"]
    if (body["task_id"], body["fence"]) != (task_id, fence):
        raise IntegrityError("snapshot claim mismatch")
    factual = {}
    for kind in ("task.finish", "task.exhausted", "performance.review"):
        matches = db.execute(
            """SELECT * FROM events WHERE tenant=? AND kind=? AND seq>?
               AND json_extract(payload,'$.task_id')=? AND json_extract(payload,'$.fence')=?
               ORDER BY seq LIMIT 2""",
            (p.tenant, kind, claim["seq"], task_id, fence),
        ).fetchall()
        if len(matches) > 1:
            raise IntegrityError("duplicate attempt outcome")
        if matches:
            payload = json.loads(matches[0]["payload"])
            factual[kind] = {"event_digest": matches[0]["digest"],
                             "state": payload.get("state","failed")} if kind in {"task.finish","task.exhausted"} else {
                "event_digest": matches[0]["digest"], "metrics": payload["metrics"]}
    result = {
        "snapshot": snapshot, "snapshot_digest": checksum, "claim_digest": claim["digest"],
        "factual": factual, "counterfactual_outcomes": None, "execution": False,
    }
    if snapshot["state"] == "abstain":
        return result
    options = snapshot["options"]
    if len({o["task_id"] for o in options}) != len(options):
        raise IntegrityError("duplicate choice")
    chosen = next((o for o in options if o["task_id"] == task_id), None)
    if not chosen:
        raise IntegrityError("claimed choice missing")
    density = lambda o: Fraction(o["value"], o["units"])
    best = min(options, key=lambda o: (-density(o), o["task_id"]))
    value = max(o["value"] for o in options)
    result["opportunity"] = {
        "best_density_choice": best["task_id"], "fifo_choice": min(o["task_id"] for o in options),
        "declared_value_gap": value - chosen["value"],
        "declared_density_gap": _fraction(density(best) - density(chosen)),
        "comparable_choices": len(options), "unique_density_optimum": sum(
            density(o) == density(best) for o in options) == 1,
        "interpretation": "Approved immediate priority only, not realized regret or policy superiority.",
    }
    return result


def analyze(kernel, p, task_id, fence=1):
    require(p, "admin", "reviewer", "orchestrator")
    identifier(task_id)
    integer(fence, 1, 2**31 - 1)
    with kernel.transaction(write=False) as db:
        kernel._verify_ledger(db, p.tenant)
        verify(db, p.tenant)
        events = db.execute(
            """SELECT * FROM events WHERE tenant=? AND kind='decision.snapshot'
               AND json_extract(payload,'$.selected')=? AND json_extract(payload,'$.fence')=?
               ORDER BY seq LIMIT 2""", (p.tenant, task_id, fence),
        ).fetchall()
        if not events:
            raise Denied("claim-time evidence unavailable")
        if len(events) != 1:
            raise IntegrityError("decision evidence duplicated")
        return _analyze(db, p, events[0])


def cohort(kernel, p, crew, *, max_claims=128):
    from .policy import CREWS, Invalid
    require(p, "admin", "reviewer", "orchestrator")
    integer(max_claims, 1, 256)
    if crew not in CREWS:
        raise Invalid("invalid crew")
    with kernel.transaction(write=False) as db:
        head = kernel._verify_ledger(db, p.tenant)
        verify(db, p.tenant)
        rows = db.execute(
            """SELECT * FROM events WHERE tenant=? AND kind='decision.snapshot'
               AND json_extract(payload,'$.crew')=? ORDER BY seq DESC LIMIT ?""",
            (p.tenant, crew, max_claims + 1),
        ).fetchall()
        reports = [_analyze(db, p, row) for row in rows[:max_claims]]
        observed = [r for r in reports if "opportunity" in r]
        gaps = [Fraction(r["opportunity"]["declared_density_gap"]["numerator"],
                         r["opportunity"]["declared_density_gap"]["denominator"]) for r in observed]
        return {
            "head": head, "crew": crew, "captured": len(observed), "abstained": len(reports)-len(observed),
            "more_history": len(rows) > max_claims,
            "with_review": sum("performance.review" in r["factual"] for r in reports),
            "positive_declared_gap": sum(g > 0 for g in gaps),
            "mean_declared_density_gap": _fraction(sum(gaps, Fraction()) / len(gaps)) if gaps else None,
            "claim_digests": [r["claim_digest"] for r in reports],
            "scope": "Recent captured planned claims only; no inference about uncaptured claims.",
        }
