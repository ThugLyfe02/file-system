"""Reproducible synthetic reference-kernel benchmark; no external services."""
import argparse
import json
from pathlib import Path
import statistics
import sys
import tempfile
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from file_system import Kernel,Principal
from file_system.hybrid import retrieve
from file_system.evaluation import Case,evaluate,qualify

def measure(fn,repetitions):
    samples=[]
    for _ in range(repetitions):
        start=time.perf_counter_ns()
        fn()
        samples.append((time.perf_counter_ns()-start)/1e6)
    ordered=sorted(samples)
    return {"median_ms":round(statistics.median(samples),3),
            "p95_ms":round(ordered[int(.95*(len(ordered)-1))],3),
            "max_ms":round(max(samples),3),"samples":len(samples)}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--documents",type=int,default=100)
    p.add_argument("--repetitions",type=int,default=20)
    args=p.parse_args()
    if not 10<=args.documents<=1000 or not 5<=args.repetitions<=100:
        p.error("documents 10..1000; repetitions 5..100")
    with tempfile.TemporaryDirectory() as tmp:
        kernel=Kernel(Path(tmp)/"benchmark.db")
        a=Principal("bench","agent","agent","analyze")
        r=Principal("bench","review","reviewer")
        start=time.perf_counter_ns()
        for i in range(args.documents):
            path=f"/company/analyze/document-{i}"
            kernel.put(a,path,f"Project codeword{i} procurement analysis document number {i}. Evidence summary and renewal obligations.",
                       source="synthetic-benchmark",expected_version=0)
            kernel.promote(r,path,expected_version=1,reason="synthetic fixture")
        ingestion_ms=(time.perf_counter_ns()-start)/1e6
        cases=[Case(f"codeword{i}",(f"/company/analyze/document-{i}",)) for i in range(min(10,args.documents))]
        base=evaluate(kernel,a,cases,mode="lexical",k=5)
        candidate=evaluate(kernel,a,cases,mode="hybrid",k=5)
        query=f"codeword{args.documents//2} renewal"
        results={"documents":args.documents,"ingestion_ms":round(ingestion_ms,3),
                 "lexical":measure(lambda:retrieve(kernel,a,query,mode="lexical"),args.repetitions),
                 "hybrid":measure(lambda:retrieve(kernel,a,query),args.repetitions),
                 "full_verification":measure(lambda:kernel.verify(r),args.repetitions),
                 "lexical_metrics":base["metrics"],"hybrid_metrics":candidate["metrics"],
                 "qualification":qualify(base,candidate),
                 "scope":"Synthetic local workload; not an enterprise SLA or semantic benchmark."}
        print(json.dumps(results,indent=2))
if __name__=="__main__":
    main()
