#!/usr/bin/env python3
"""Local synthetic decision-capture overhead benchmark, not a CI latency gate.

Alternating independent fixtures compare the existing claim path with and
without diagnostic capture. The patch is confined to this process and only
applies to a temporary database. No live configuration is changed.
"""
import argparse
import json
from pathlib import Path
from statistics import median
import tempfile
from time import perf_counter_ns
from unittest.mock import patch

from file_system import Kernel,Principal
from file_system.planner import Planner


def fixture(size, enabled):
    with tempfile.TemporaryDirectory(prefix="fs-evidence-bench-") as d:
        k=Kernel(Path(d)/"state.db")
        manager=Principal("benchmark","manager","orchestrator","coordinate")
        admin=Principal("benchmark","admin","admin")
        worker=Principal("benchmark","worker","agent","analyze")
        reviewer=Principal("benchmark","reviewer","reviewer")
        planner=Planner(k)
        # Existing planner has a bounded individual plan capacity; use
        # independent equally-sized batches to build the synthetic queue.
        for start in range(0,size,8):
            steps=[{"id":f"t{i:03}","crew":"analyze","objective":"synthetic benchmark",
                    "units":1,"value":i+1,"risk":"read","depends":[],"evidence":[]}
                   for i in range(start,min(start+8,size))]
            plan_id=f"plan-{start:03}"
            proposed=planner.propose(manager,plan_id,steps,budget=len(steps))
            planner.approve(reviewer,plan_id,spec_hash=proposed["spec_hash"])
            planner.commit(manager,plan_id,spec_hash=proposed["spec_hash"])
        start_head=k.verify(admin)
        if enabled:
            start=perf_counter_ns()
            claim=k.claim(worker)
            elapsed=perf_counter_ns()-start
        else:
            # Control for the same real kernel and claim behavior, except its
            # additive diagnostic. Not a supported runtime switch.
            with patch("file_system.decision_regret.capture",return_value=None):
                start=perf_counter_ns()
                claim=k.claim(worker)
                elapsed=perf_counter_ns()-start
        end_head=k.verify(admin)
        if claim is None:
            raise RuntimeError("fixture claim missing")
        return {"claim_ns":elapsed,"selected":claim["task_id"],"fence":claim["fence"],
                "ledger_event_delta":end_head["seq"]-start_head["seq"]}


def benchmark(sizes=(8,32,128),rounds=3):
    if not 1<=rounds<=10 or not 1<=len(sizes)<=8 or any(not 1<=s<=128 for s in sizes):
        raise ValueError("synthetic benchmark bound exceeded")
    cases=[]
    for size in sizes:
        pairs=[]
        for index in range(rounds):
            results={}
            for enabled in ([False,True] if index%2==0 else [True,False]):
                results["capture" if enabled else "control"]=fixture(size,enabled)
            a,b=results["control"],results["capture"]
            if (a["selected"],a["fence"])!=(b["selected"],b["fence"]):
                raise RuntimeError("diagnostic changed scheduler selection")
            pairs.append(results)
        control=median(p["control"]["claim_ns"] for p in pairs)
        capture=median(p["capture"]["claim_ns"] for p in pairs)
        cases.append({"queue_size":size,"rounds":rounds,"control_median_ns":control,
                      "capture_median_ns":capture,"median_ratio":round(capture/control,4),
                      "same_first_claim":True,"raw_pairs":pairs})
    return {"cases":cases,"limitations":"Local temporary SQLite, first claim only, no production or tail-latency claim."}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes",nargs="+",type=int,default=[8,32,128])
    parser.add_argument("--rounds",type=int,default=3)
    args=parser.parse_args()
    print(json.dumps(benchmark(args.sizes,args.rounds),indent=2))
