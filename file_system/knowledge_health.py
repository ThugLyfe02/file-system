"""Institutional knowledge health: evidence gaps, contradiction and empirical revision cadence."""
import json
from collections import defaultdict
from .kernel import digest,integer,bounded_text
from .policy import require,authorize,canonical_path,Denied,Invalid
from .freshness import current
from .knowledge import FACT_KIND,fact_record

def inspect(kernel,p,*,paths,expected_facts=None,limit=128):
    require(p,"admin","reviewer","orchestrator")
    integer(limit,1,256)
    if not isinstance(paths,list) or len(paths)>limit or any(not isinstance(x,str) for x in paths) or len(set(paths))!=len(paths):
        raise Invalid("invalid knowledge path set")
    expected_facts=[] if expected_facts is None else expected_facts
    if not isinstance(expected_facts,list) or len(expected_facts)>64:
        raise Invalid("invalid expected fact set")
    expected=set()
    for entry in expected_facts:
        if not isinstance(entry,dict) or set(entry)!={"subject","predicate"}:
            raise Invalid("invalid fact expectation")
        expected.add((bounded_text(entry["subject"],256),bounded_text(entry["predicate"],128)))
    findings=[]
    groups=defaultdict(lambda:defaultdict(list))
    with kernel.transaction(write=False) as db:
        now=kernel.clock()
        for path in paths:
            canonical_path(path)
            authorize(p,path,"read")
            row=kernel._latest(db,p,path)
            if not row:
                findings.append({"path":path,"status":"missing"})
                continue
            kernel._check_record(row)
            if not current(kernel,db,p,row):
                findings.append({"path":path,"status":"stale_or_untrusted","version":row["version"]})
                continue
            revisions=db.execute("""SELECT e.at_ns,m.body FROM memory m JOIN events e ON e.tenant=m.tenant
                AND e.kind IN ('memory.write','memory.promote') AND json_extract(e.payload,'$.path')=m.path
                AND json_extract(e.payload,'$.version')=m.version WHERE m.tenant=? AND m.path=? AND m.state='trusted'
                ORDER BY m.version DESC LIMIT 16""",(p.tenant,path)).fetchall()
            # Trusted revisions with genuinely different body hashes, not promote duplicates.
            changes=[]
            previous=None
            for item in reversed(revisions):
                h=digest(item["body"])
                if h!=previous:
                    changes.append(item["at_ns"])
                    previous=h
            intervals=sorted(b-a for a,b in zip(changes,changes[1:]) if b>a)
            if len(intervals)>=3 and now>=changes[-1]:
                # Conservative empirical lower quartile, no probability calibration.
                cadence=intervals[(len(intervals)-1)//4]
                if now-changes[-1]>=cadence:
                    findings.append({"path":path,"status":"review_due","observed_intervals":len(intervals),
                                     "age_ns":now-changes[-1],"review_interval_ns":cadence})
            try:
                fact=json.loads(row["body"])
                if not isinstance(fact,dict) or fact.get("kind")!=FACT_KIND:
                    continue
                validated=fact_record(fact["subject"],fact["predicate"],fact["value"],valid_from_ns=fact["valid_from_ns"],valid_until_ns=fact["valid_until_ns"])
                if json.loads(validated)!=fact or fact["valid_from_ns"]>now or fact["valid_until_ns"] is not None and fact["valid_until_ns"]<=now:
                    continue
                groups[(fact["subject"],fact["predicate"])][digest(fact["value"])].append({"path":path,"version":row["version"],"digest":row["digest"]})
            except (ValueError,KeyError,TypeError):
                continue
        for key,values in sorted(groups.items()):
            if len(values)>1:
                findings.append({"subject":key[0],"predicate":key[1],"status":"contradiction","alternatives":list(values.values())})
        for subject,predicate in sorted(expected-set(groups)):
            findings.append({"subject":subject,"predicate":predicate,"status":"coverage_gap"})
    return {"checked_paths":len(paths),"findings":findings,"scope":"Only the explicitly selected authorized paths; no automatic fact changes."}
