"""Measured association between prior reviewed evidence use and later outcomes.

Classify every candidate-window claim using only successful independent
assessments recorded strictly before that claim. The pinned revision is the
unit of experience, not semantic equivalence or a learned causal effect.
"""
from collections import defaultdict, Counter
import json

from .kernel import digest, integer
from .policy import require, identifier, authorize, Denied, Conflict, IntegrityError
from .projection import verify,replay
from .fitness import _read,_window
from .fitness_attribution import _profile,_compare_groups
from .temporal_intelligence import _visible

VERSION="learning-yield-v1"
MAX_EVENTS=8192
MAX_PINS=32768


def _pins(kernel,p,state,task,profile):
    if profile is None:
        return None
    payload=json.loads(task["payload"])
    refs=payload["evidence"]
    if not isinstance(refs,list) or len(refs)>20:
        raise IntegrityError("invalid planned evidence")
    values=[]
    for ref in refs:
        if not isinstance(ref,dict) or set(ref)!={"path","version","digest"}:
            raise IntegrityError("invalid exact evidence pin")
        if not _visible(p,ref["path"]):
            return None
        row=state["memory"].get((p.tenant,ref["path"],ref["version"]))
        if not row or row["digest"]!=ref["digest"] or row["state"]!="trusted":
            raise IntegrityError("claimed evidence revision missing")
        kernel._check_record(row)
        values.append(digest(ref))
    if len(set(values))!=len(values):
        raise IntegrityError("duplicate pinned evidence")
    return values


def _experience(kernel,db,p,crew,cursor,window,state):
    events=db.execute(
        """SELECT * FROM events WHERE tenant=? AND seq<=? AND kind IN
           ('task.claim','task.finish','task.exhausted','performance.review') ORDER BY seq LIMIT ?""",
        (p.tenant,cursor["seq"],MAX_EVENTS+1),
    ).fetchall()
    if len(events)>MAX_EVENTS:
        raise Conflict("learning history exceeds complete analysis bound")
    wanted={a["claim_digest"]:a for a in window["attempts"]}
    prior=defaultdict(dict)
    claims={}
    finishes={}
    assessed=set()
    labels=[]
    groups={"first_use":defaultdict(list),"reused":defaultdict(list)}
    profiles={}
    counts=Counter()
    support_count=0
    for event in events:
        payload=json.loads(event["payload"])
        key=(payload["task_id"],payload["fence"])
        task=state["tasks"].get((p.tenant,key[0]))
        if not task or task["crew"]!=crew:
            continue
        kind=event["kind"]
        if kind=="task.claim":
            if key in claims:
                raise IntegrityError("duplicate historical attempt")
            attempt={"task_id":key[0],"fence":key[1]}
            profile=_profile(state,p.tenant,attempt)
            pins=_pins(kernel,p,state,task,profile)
            claims[key]={"pins":pins,"claim":event["digest"],"actor":event["actor"],"profile":profile}
            if event["digest"] not in wanted:
                continue
            # A prior retry of the same logical task does not count toward
            # independent cross-task reuse.
            support={pin:sorted(v for tid,v in prior[pin].items() if tid!=key[0])
                     for pin in pins or []}
            supported=sum(bool(v) for v in support.values())
            classification=("unsupported" if pins is None else "no_pins" if not pins else
                            "reused" if supported==len(pins) else "first_use" if not supported else "partial_reuse")
            counts[classification]+=1
            label={"claim_digest":event["digest"],"task_id":key[0],"fence":key[1],
                   "classification":classification,"pin_count":len(pins or []),
                   "supported_pins":supported,"support_digest":digest(support)}
            labels.append(label)
            if classification in groups:
                profile_key=digest(profile)
                profiles[profile_key]=profile
                groups[classification][profile_key].append(wanted[event["digest"]])
        elif kind in {"task.finish","task.exhausted"}:
            if key not in claims or key in finishes:
                raise IntegrityError("unbound or duplicate terminal attempt")
            finishes[key]=(event["digest"],payload.get("state","failed"))
        elif kind=="performance.review":
            if key not in claims or key not in finishes or key in assessed:
                raise IntegrityError("invalid historical assessment order")
            assessed.add(key)
            review=state["task_reviews"].get((p.tenant,key[0],key[1]))
            if not review:
                raise IntegrityError("review projection unavailable")
            metrics=json.loads(review["metrics"])
            facts=json.loads(review["evidence"])
            if (metrics!=payload["metrics"] or digest(facts)!=payload["evidence_digest"] or
                facts["claim_digest"]!=claims[key]["claim"] or facts["finish_digest"]!=finishes[key][0] or
                review["reviewer"]!=event["actor"] or review["reviewer"]==claims[key]["actor"]):
                raise IntegrityError("review proof does not bind assessed attempt")
            if (finishes[key][1]!="complete" or metrics["severity"]!="none" or
                    metrics["quality"]<70 or metrics["governance"]<80):
                continue
            for pin in claims[key]["pins"] or []:
                if key[0] not in prior[pin]:
                    support_count+=1
                prior[pin][key[0]]=event["digest"]
            if support_count>MAX_PINS:
                raise Conflict("learning support exceeds complete analysis bound")
    if len(labels)!=len(wanted):
        raise IntegrityError("candidate claim population mismatch")
    return groups,profiles,counts,labels


def analyze(kernel,p,study_id,*,min_per_profile=2):
    require(p,"admin","reviewer","orchestrator")
    identifier(study_id)
    integer(min_per_profile,2,128)
    with kernel.transaction(write=False) as db:
        kernel._verify_ledger(db,p.tenant)
        verify(db,p.tenant)
        row,spec,report=_read(db,p,study_id)
        if row["state"]!="evaluated" or not report:
            raise Conflict("evaluated prospective study required")
        window=report["candidate"]
        pinned=_window(db,p,spec["crew"],window["start_ns"],window["end_ns"],window["cursor"],
                       after=spec["baseline"]["cursor"]["seq"])
        if digest(pinned)!=report["candidate_digest"]:
            raise IntegrityError("candidate cohort reconstruction mismatch")
        state=replay(db,p.tenant,through=window["cursor"]["seq"])
        groups,profiles,counts,labels=_experience(kernel,db,p,spec["crew"],window["cursor"],pinned,state)
        result=_compare_groups(groups["first_use"],groups["reused"],profiles,min_per_profile,
                               counts["first_use"],counts["reused"])
        excluded=sum(counts[x] for x in ("unsupported","no_pins","partial_reuse"))
        return {"version":VERSION,"study_id":study_id,"report_digest":row["report_hash"],
                "population":len(labels),"classifications":dict(counts),"excluded_from_contrast":excluded,
                "labels":labels,"labels_digest":digest(labels),"contrast":result,
                "whole_window_supported":result["cohort_wide_comparison"] and excluded==0,
                "interpretation":"Reused minus first-use within recorded workload profiles; earlier successful reviewed use is a proxy for experience, not proof of information transfer or knowledge-caused benefit.",
                "execution":False}
