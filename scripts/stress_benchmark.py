"""Reproducible paired synthetic scheduler experiments; not production metrics."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from file_system.counterfactual import compare,gate

def job(name,value,units,duration,success,deadline=None,depends=()):
    return {"id":name,"crew":"analyze","value":value,"units":units,"duration":duration,
            "jitter":duration//3,"success_ppm":success,"deadline":deadline,"depends":list(depends)}

def cases():
    return {
        "scarce_budget":{"jobs":[job("low",1,1,3,1000000),job("high",20,1,3,1000000)],
                         "capacity":{"analyze":1},"budget":1,"shock_ppm":200000,"shock_multiplier":3},
        "dependency_failure":{"jobs":[job("root",3,1,3,650000),job("dependent",40,2,5,900000,depends=("root",)),
                                      job("independent",20,2,3,1000000)],
                              "capacity":{"analyze":1},"budget":3,"shock_ppm":200000,"shock_multiplier":3},
        "deadline_pressure":{"jobs":[job("late-long",30,2,9,1000000,deadline=5),job("short",12,2,2,1000000,deadline=5),
                                     job("flexible",10,2,3,1000000)],
                             "capacity":{"analyze":1},"budget":4,"shock_ppm":200000,"shock_multiplier":2},
    }

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed",type=int,default=7301)
    parser.add_argument("--trials",type=int,default=128)
    args=parser.parse_args()
    output={}
    for name,scenario in cases().items():
        output[name]={}
        for policy in ("density","deadline","risk-adjusted"):
            result=compare(scenario,"fifo",policy,seed=args.seed,trials=args.trials)
            output[name][policy]={"paired":result["paired"],"gate":gate(result),
                                  "baseline":result["baseline_metrics"],"candidate":result["candidate_metrics"],
                                  "result_digest":result["result_digest"]}
    print(json.dumps(output,indent=2,sort_keys=True))
if __name__=="__main__":
    main()
