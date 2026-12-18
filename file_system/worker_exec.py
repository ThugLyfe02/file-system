"""Isolated-process execution for fixed pure capabilities.

This is not a hostile-code sandbox. No caller-provided code, shell, path,
environment variable or command is accepted. POSIX resource limits are a
defense-in-depth measure; operating-system isolation is a separate deploy gate.
"""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
from .kernel import bounded_text,canonical,integer
from .policy import Invalid,Conflict

WORKER=Path(__file__).with_name("_pure_worker.py").resolve()
CAPABILITIES=frozenset({"checksum","word-count","extract-terms"})

def execute(name,payload,*,timeout_seconds=3):
    if name not in CAPABILITIES:
        raise Invalid("unknown pure capability")
    integer(timeout_seconds,1,10)
    body=bounded_text(canonical({"name":name,"payload":payload}),32_000).encode()
    with tempfile.TemporaryDirectory() as folder:
        try:
            result=subprocess.run([sys.executable,"-I","-S",str(WORKER)],
                                  input=body,cwd=folder,env={"PYTHONIOENCODING":"utf-8"},
                                  capture_output=True,timeout=timeout_seconds,check=False)
        except (OSError,subprocess.TimeoutExpired) as exc:
            raise Conflict("isolated capability failed") from exc
    if result.returncode!=0 or len(result.stdout)>32_000:
        raise Conflict("isolated capability failed")
    try:
        value=json.loads(result.stdout)
    except ValueError as exc:
        raise Conflict("isolated capability returned invalid output") from exc
    return value
