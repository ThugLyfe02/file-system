"""Exhaustive small-state reference model of independent effect commit domains.

This is a specification check, not a proof about SQLite, clocks or the adapter.
Real integration tests separately exercise crash and concurrent receipt paths.
"""
from collections import deque
from dataclasses import dataclass,replace

@dataclass(frozen=True)
class State:
    kernel: str="queued"
    target: str="absent"
    lease: bool=True
    authority: bool=True
    sent: bool=False
    commits: int=0

def transitions(s):
    if s.lease:
        yield "lease expires",replace(s,lease=False)
    if s.authority:
        yield "authority revoked",replace(s,authority=False)
    if s.kernel=="queued":
        if s.authority and s.lease:
            yield "claim committed",replace(s,kernel="dispatching",sent=True)
        yield "contain queued",replace(s,kernel="ambiguous")
    if s.kernel=="dispatching":
        yield "response lost",replace(s,kernel="ambiguous")
        if not s.lease:
            yield "watchdog",replace(s,kernel="ambiguous")
    if s.sent and s.target=="absent":
        if s.lease:
            yield "target commit",replace(s,target="applied",commits=s.commits+1)
        else:
            yield "expired target request",replace(s,target="sealed")
    if s.kernel=="ambiguous" or s.kernel=="dispatching" and not s.lease:
        if s.target=="absent":
            yield "reviewer seals",replace(s,target="sealed")
        else:
            yield "reviewer records",replace(s,kernel=_disposition(s))
    if s.kernel=="dispatching" and s.target!="absent":
        yield "dispatcher records",replace(s,kernel=_disposition(s))

def _disposition(s):
    if s.target=="sealed":
        return "sealed"
    return "confirmed" if s.authority and s.lease else "confirmed_stale"

def invariant(s):
    if s.commits>1:
        return "duplicate target effect"
    if (s.target=="applied")!=(s.commits==1):
        return "target commitment mismatch"
    if s.kernel in {"confirmed","confirmed_stale"} and s.target!="applied":
        return "false positive receipt"
    if s.kernel=="sealed" and s.target!="sealed":
        return "false negative receipt"
    if s.target=="applied" and not s.sent:
        return "unclaimed effect"
    return None

def verify_model():
    start=State()
    queue=deque([(start,[])])
    seen={start}
    edges=0
    terminals=set()
    while queue:
        state,trace=queue.popleft()
        problem=invariant(state)
        if problem:
            return {"verified":False,"problem":problem,"witness":trace,"states":len(seen),"edges":edges}
        if state.kernel in {"confirmed","confirmed_stale","sealed"}:
            terminals.add(state.kernel)
        for name,new in transitions(state):
            edges+=1
            if state.target!="absent" and new.target!=state.target:
                return {"verified":False,"problem":"target receipt changed","witness":trace+[name]}
            if state.kernel in {"confirmed","confirmed_stale","sealed"} and new.kernel!=state.kernel:
                return {"verified":False,"problem":"kernel disposition changed","witness":trace+[name]}
            if new not in seen:
                seen.add(new)
                queue.append((new,trace+[name]))
    return {"verified":True,"states":len(seen),"edges":edges,"terminals":sorted(terminals),
            "scope":"finite reference model; not implementation verification"}
