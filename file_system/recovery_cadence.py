"""Paired, deterministic real-kernel watchdog cadence research.

A fixed local synthetic fixture is the only workload. No production databases,
external adapters, process manipulation, or live watchdog configuration.
"""
import tempfile
from pathlib import Path
from fractions import Fraction

from .kernel import Kernel,digest,integer
from .policy import Principal,require,Conflict,Invalid
from .healing import Healing
from .vibe import Performance

VERSION="recovery-cadence-v1"
NS=10**9
# Fixed paired worlds; lease and phase are both varied rather than choosing
# only alignment-friendly recovery times for the candidate.
WORLDS=tuple((lease,phase) for lease in (2,5,9,13) for phase in (0,1,2))


def _run(lease,phase,cadence):
    with tempfile.TemporaryDirectory(prefix="fs-cadence-") as directory:
        time=[10**15]
        base=time[0]
        k=Kernel(Path(directory)/"fixture.db",clock=lambda:time[0])
        plan=Principal("fixture","planner","orchestrator","coordinate")
        worker=Principal("fixture","worker","agent","analyze")
        successor=Principal("fixture","successor","agent","analyze")
        admin=Principal("fixture","watchdog","admin")
        reviewer=Principal("fixture","reviewer","reviewer")
        k.submit(plan,"task","analyze",{},[])
        old=k.claim(worker,lease_seconds=lease)
        sweeps=0
        # The worker is modeled as unavailable until the next supervisor tick
        # requeues the expired lease. This isolates detection latency; real
        # worker polling can independently trigger recovery.
        tick=phase
        detected=None
        incident=None
        while tick<=lease+cadence+phase:
            time[0]=base+tick*NS
            outcome=Healing(k).sweep(admin)
            sweeps+=1
            if outcome["actions"]:
                actions=[x for x in outcome["actions"] if x.get("task_id")=="task"]
                if len(actions)!=1 or actions[0]["state"]!="queued":
                    raise Conflict("unexpected synthetic recovery action")
                incident=actions[0]["incident_id"]
                detected=tick
                break
            tick+=cadence
        if detected is None:
            raise Conflict("synthetic lease not recovered")
        old_rejected=False
        try:
            k.complete(worker,"task",old["fence"],{"stale":True})
        except Conflict:
            old_rejected=True
        new=k.claim(successor,lease_seconds=5)
        time[0]+=NS
        k.complete(successor,"task",new["fence"],{"fixture":True})
        Performance(k).review(reviewer,"task",quality=95,governance=95,collaboration=95,
                              target_seconds=3,evidence="synthetic cadence assessment")
        item=next(x for x in Healing(k).list(admin)["items"] if x["incident_id"]==incident)
        proof=Healing(k).verify_recovery(reviewer,incident,evidence_hash=item["digest"])
        head=k.verify(admin)
        checks={"old_fence_rejected":old_rejected,"fence_advanced":new["fence"]>old["fence"],
                "independent_recovery":proof["state"]=="recovered",
                "completed":k.task_status(admin,"task")["state"]=="complete",
                "ledger_verified":head["seq"]>0}
        return {"lease_seconds":lease,"tick_phase_seconds":phase,"cadence_seconds":cadence,
                "detection_delay_seconds":detected-lease,"time_to_completion_seconds":detected+1,
                "sweep_count":sweeps,"checks":checks,"passed":all(checks.values()),
                "evidence_digest":digest({"head":head,"proof":proof,"checks":checks})}


def _fraction(num,den):
    value=Fraction(num,den)
    return {"numerator":value.numerator,"denominator":value.denominator}


def _summary(pairs):
    delays=[p["candidate"]["detection_delay_seconds"]-p["baseline"]["detection_delay_seconds"] for p in pairs]
    sweeps=[p["candidate"]["sweep_count"]-p["baseline"]["sweep_count"] for p in pairs]
    all_passed=all(p["candidate"]["passed"] and p["baseline"]["passed"] for p in pairs)
    result={"worlds":len(pairs),"all_safety_checks_passed":all_passed,
            "candidate_faster":sum(x<0 for x in delays),"candidate_slower":sum(x>0 for x in delays),
            "mean_delay_change":_fraction(sum(delays),len(delays)),
            "worst_delay_change_seconds":max(delays),
            "mean_sweep_count_change":_fraction(sum(sweeps),len(sweeps)),
            "baseline_worst_delay_seconds":max(p["baseline"]["detection_delay_seconds"] for p in pairs),
            "candidate_worst_delay_seconds":max(p["candidate"]["detection_delay_seconds"] for p in pairs)}
    # Pareto guard: no weighted score that hides overhead or slower worlds.
    result["dominates_in_fixture"]=(all_passed and all(x<=0 for x in delays) and
                                    all(x<=0 for x in sweeps) and
                                    any(x<0 for x in delays+sweeps))
    result["disposition"]="synthetic_dominance" if result["dominates_in_fixture"] else (
        "synthetic_tradeoff" if all_passed else "failed_safety_fixture")
    return result


def compare(p,*,baseline_seconds,candidate_seconds):
    require(p,"admin","reviewer","orchestrator")
    integer(baseline_seconds,1,30)
    integer(candidate_seconds,1,30)
    if baseline_seconds==candidate_seconds:
        raise Invalid("distinct cadences required")
    pairs=[]
    for lease,phase in WORLDS:
        a=_run(lease,phase,baseline_seconds)
        b=_run(lease,phase,candidate_seconds)
        pairs.append({"world":{"lease_seconds":lease,"tick_phase_seconds":phase},
                      "baseline":a,"candidate":b})
    return {"version":VERSION,"pairs":pairs,"comparison":_summary(pairs),
            "fixture_digest":digest([list(w) for w in WORLDS]),"report_digest":digest(pairs),
            "limitations":"Synthetic single-task leases with fixed unavailable-worker model. Sweep count is a workload proxy, not measured CPU. No production policy change.",
            "execution":False}
