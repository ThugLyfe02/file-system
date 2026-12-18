#!/usr/bin/env python3
"""Reproduce the local Phase 12 sealed archive size observation."""
import argparse
import json
from pathlib import Path
import tempfile

from file_system import Kernel,Principal
from file_system.evidence_archive import measure


def benchmark(revisions=20):
    if type(revisions) is not int or not 1<=revisions<=100:
        raise ValueError("one to one hundred synthetic revisions required")
    with tempfile.TemporaryDirectory(prefix="fs-archive-bench-") as directory:
        k=Kernel(Path(directory)/"fixture.db")
        a=Principal("alpha","admin","admin")
        w=Principal("alpha","worker","agent","analyze")
        r=Principal("alpha","reviewer","reviewer")
        for i in range(revisions):
            k.put(w,"/company/analyze/input",("synthetic-record-"+str(i)+" ")*300,
                  source="benchmark",expected_version=i*2)
            k.promote(r,"/company/analyze/input",expected_version=i*2+1,reason="fixture")
        k.set_budget(a,"worker",100)
        for n in range(20):
            k.set_budget(a,"worker",100-n)
        return measure(k,a)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revisions",type=int,default=20)
    args=parser.parse_args()
    print(json.dumps(benchmark(args.revisions),indent=2))
