"""Preregistered prospective champion/challenger research for reliability forecasts.

All challengers observe the same immutable cohorts, with training restricted to
previously settled cohorts. No challenger changes live scheduling or risk gates.
"""
from collections import defaultdict
import json

from .kernel import canonical,digest,integer,bounded_text
from .policy import require,identifier,CREWS,Denied,Conflict,Invalid,IntegrityError
from .projection import verify

VERSION="forecast-shadow-v1"
MODELS=("incumbent","global","shrink-2","shrink-32","lease-hierarchy")
MAX_AGE=30*86400*10**9

def _read(db,p,study_id):
    row=db.execute("SELECT * FROM shadow_studies WHERE tenant=? AND study_id=?",(p.tenant,study_id)).fetchone()
    if not row:
        raise Denied("shadow study unavailable")
    spec=json.loads(row["spec"])
    report=json.loads(row["report"]) if row["report"] else None
    if digest(spec)!=row["spec_hash"] or (report is not None and digest(report)!=row["report_hash"]):
        raise IntegrityError("shadow study evidence mismatch")
    if spec["version"]!=VERSION or spec["crew"]!=row["crew"] or spec["expires_ns"]!=row["expires_ns"]:
        raise IntegrityError("shadow study specification binding mismatch")
    return row,spec,report

def _predictions(history,members):
    from .forecast import _fit,_stratum,_ppm
    base,groups=_fit(history)
    by_lease=defaultdict(list)
    for row in history:
        by_lease[row["features"]["lease_band"]].append(row["miss"])
    result=[]
    for member in members:
        features=member["features"]
        exact=groups[_stratum(features)]
        lease=by_lease[features["lease_band"]]
        intermediate=(sum(lease)+16*base)/(len(lease)+16)
        scores={"incumbent":member["risk_ppm"],"global":_ppm(base),
                "shrink-2":_ppm((sum(exact)+2*base)/(len(exact)+2)),
                "shrink-32":_ppm((sum(exact)+32*base)/(len(exact)+32)),
                "lease-hierarchy":_ppm((sum(exact)+8*intermediate)/(len(exact)+8))}
        result.append({"task_id":member["task_id"],"fence":member["fence"],"predictions_ppm":scores})
    return result

def attach(kernel,db,p,crew,batch_id,history,members):
    """Called within the existing forecast capture transaction; no optional dropout."""
    row=db.execute("SELECT study_id FROM shadow_studies WHERE tenant=? AND crew=? AND state='active'",
                   (p.tenant,crew)).fetchone()
    if not row:
        return None
    row,spec,_=_read(db,p,row["study_id"])
    if kernel.clock()>=row["expires_ns"]:
        return None
    count=db.execute("SELECT COUNT(*) FROM shadow_members WHERE tenant=? AND study_id=?",
                     (p.tenant,row["study_id"])).fetchone()[0]
    if count>=spec["cohorts"]:
        return None
    batch={"study_id":row["study_id"],"study_digest":row["spec_hash"],"ordinal":count+1,
           "predictions":_predictions(history,members)}
    # Batch foreign key is intentionally deferred; forecast.capture inserts the
    # immutable parent in the same transaction.
    db.execute("INSERT INTO shadow_members VALUES(?,?,?,?)",(p.tenant,row["study_id"],batch_id,count+1))
    return batch

def _errors(batch,outcomes):
    keys={(x["task_id"],x["fence"]):x for x in outcomes}
    preds=batch["predictions"]
    if len(keys)!=len(outcomes) or len(preds)!=len(keys):
        raise IntegrityError("shadow outcome membership mismatch")
    seen=set()
    errors={name:0 for name in MODELS}
    for entry in preds:
        key=(entry["task_id"],entry["fence"])
        if key in seen or key not in keys or set(entry["predictions_ppm"])!=set(MODELS):
            raise IntegrityError("shadow prediction membership mismatch")
        seen.add(key)
        target=integer(keys[key]["miss"],0,1)*1000000
        if entry["predictions_ppm"]["incumbent"]!=keys[key]["risk_ppm"]:
            raise IntegrityError("incumbent prediction mismatch")
        for name,prediction in entry["predictions_ppm"].items():
            integer(prediction,0,1000000)
            errors[name]+=(prediction-target)**2
    return errors

def _summarize(batches,minimum):
    valid=[b for b in batches if b["state"]=="settled"]
    total=sum(b["samples"] for b in valid)
    totals={name:sum(b["errors"][name] for b in valid) for name in MODELS}
    base=totals["incumbent"]
    stats={}
    for name in MODELS:
        error=totals[name]
        wins=sum(b["errors"][name]<b["errors"]["incumbent"] for b in valid)
        harms=sum(b["errors"][name]>b["errors"]["incumbent"] for b in valid)
        stats[name]={"brier":round(error/(total*10**12),8) if total else None,
                     "relative_skill":round(1-error/base,8) if base else None,
                     "cohort_wins":wins,"cohort_regressions":harms}
    eligible=[name for name in MODELS if name!="incumbent" and total>=minimum and len(valid)==len(batches)
              and len(valid)>=3 and stats[name]["cohort_regressions"]==0 and stats[name]["cohort_wins"]>=2
              and base>0 and 100*(base-totals[name])>=2*base]
    champion=min(eligible,key=lambda name:(totals[name],name)) if eligible else None
    return {"samples":total,"settled_cohorts":len(valid),"cohorts":batches,"model_scores":stats,
            "recommended_challenger":champion,"qualified":champion is not None,
            "limitations":"Prospective paired model scoring; not independent workload sampling or statistical significance. No model activation."}

class ShadowStudy:
    def __init__(self,kernel):
        self.kernel=kernel

    def register(self,p,study_id,crew,*,cohorts=3,min_samples=50,ttl_seconds=604800):
        require(p,"admin","orchestrator")
        identifier(study_id)
        if crew not in CREWS:
            raise Invalid("invalid crew")
        integer(cohorts,3,8)
        integer(min_samples,24,min(512,cohorts*128))
        integer(ttl_seconds,1800,MAX_AGE//10**9)
        with self.kernel.transaction() as db:
            self.kernel._verify_ledger(db,p.tenant)
            verify(db,p.tenant)
            if db.execute("SELECT 1 FROM shadow_studies WHERE tenant=? AND (study_id=? OR (crew=? AND state IN ('registered','active')))",
                          (p.tenant,study_id,crew)).fetchone():
                raise Conflict("study exists or crew has open study")
            now=self.kernel.clock()
            spec={"version":VERSION,"crew":crew,"models":list(MODELS),"cohorts":cohorts,"min_samples":min_samples,
                  "created_ns":now,"expires_ns":now+ttl_seconds*10**9,
                  "gate":{"min_relative_improvement_pct":2,"min_cohort_wins":2,"max_regressing_cohorts":0}}
            checksum=digest(spec)
            db.execute("INSERT INTO shadow_studies VALUES(?,?,?,?,?,?,'registered',NULL,NULL,NULL,NULL,?)",
                       (p.tenant,study_id,crew,p.subject,canonical(spec),checksum,spec["expires_ns"]))
            self.kernel._event(db,p,"shadow.register",{"study_id":study_id,"digest":checksum})
        return {"study_id":study_id,"state":"registered","digest":checksum,"spec":spec}

    def approve(self,p,study_id,*,spec_hash):
        require(p,"admin","reviewer")
        identifier(study_id)
        with self.kernel.transaction() as db:
            row,spec,_=_read(db,p,study_id)
            if p.subject==row["author"]:
                raise Denied("independent preregistration approval required")
            if row["state"]!="registered" or row["spec_hash"]!=spec_hash or self.kernel.clock()>=row["expires_ns"]:
                raise Conflict("shadow study unavailable for approval")
            if self.kernel.clock()<spec["created_ns"]:
                raise Conflict("clock behind registration")
            db.execute("UPDATE shadow_studies SET state='active',approver=? WHERE tenant=? AND study_id=?",
                       (p.subject,p.tenant,study_id))
            self.kernel._event(db,p,"shadow.approve",{"study_id":study_id,"digest":spec_hash})
        return {"state":"active"}

    def close(self,p,study_id,*,spec_hash,reason):
        require(p,"admin","reviewer")
        identifier(study_id)
        bounded_text(reason,512)
        with self.kernel.transaction() as db:
            verify(db,p.tenant)
            head=self.kernel._verify_ledger(db,p.tenant)
            row,spec,_=_read(db,p,study_id)
            if p.subject in {row["author"],row["approver"]}:
                raise Denied("separate study evaluator required")
            if row["state"] not in {"registered","active"} or row["spec_hash"]!=spec_hash:
                raise Conflict("shadow study review mismatch")
            members=db.execute("""SELECT m.ordinal,b.* FROM shadow_members m JOIN forecast_batches b
                ON m.tenant=b.tenant AND m.batch_id=b.batch_id WHERE m.tenant=? AND m.study_id=? ORDER BY m.ordinal""",
                (p.tenant,study_id)).fetchall()
            expired=self.kernel.clock()>=row["expires_ns"]
            if len(members)<spec["cohorts"] and not expired:
                raise Conflict("preregistered enrollment not complete")
            if any(m["state"]=="pending" for m in members):
                raise Conflict("all enrolled cohorts require terminal disposition")
            if len(members)>spec["cohorts"]:
                raise IntegrityError("shadow enrollment overflow")
            batches=[]
            for ordinal,member in enumerate(members,1):
                batch=json.loads(member["spec"]); report=json.loads(member["report"])
                if digest(batch)!=member["spec_hash"] or digest(report)!=member["report_hash"]:
                    raise IntegrityError("forecast batch evidence mismatch")
                shadow=batch.get("shadow")
                if not shadow or shadow["study_id"]!=study_id or shadow["study_digest"]!=spec_hash or shadow["ordinal"]!=ordinal or member["ordinal"]!=ordinal:
                    raise IntegrityError("shadow enrollment binding mismatch")
                base={"batch_id":member["batch_id"],"spec_digest":member["spec_hash"],"report_digest":member["report_hash"],"state":member["state"]}
                if member["state"]=="settled":
                    if report["spec_digest"]!=member["spec_hash"]:
                        raise IntegrityError("forecast report binding mismatch")
                    outcomes=report["outcomes"]
                    errors=_errors(shadow,outcomes)
                    batches.append(base|{"samples":len(outcomes),"errors":errors})
                elif member["state"]=="invalidated":
                    batches.append(base|{"samples":0})
                else:
                    raise IntegrityError("unexpected forecast disposition")
            report=_summarize(batches,spec["min_samples"])
            if len(batches)!=spec["cohorts"]:
                report.update(qualified=False,recommended_challenger=None,incomplete_enrollment=True)
            report.update(reason=reason,head=head,spec_digest=spec_hash)
            checksum=digest(report)
            state="qualified" if report["qualified"] else "rejected"
            db.execute("UPDATE shadow_studies SET state=?,evaluator=?,report=?,report_hash=? WHERE tenant=? AND study_id=?",
                       (state,p.subject,canonical(report),checksum,p.tenant,study_id))
            self.kernel._event(db,p,"shadow.close",{"study_id":study_id,"state":state,"report_digest":checksum})
        return {"state":state,"report":report,"report_digest":checksum}

    def status(self,p,study_id):
        require(p,"admin","reviewer","orchestrator")
        identifier(study_id)
        with self.kernel.transaction(write=False) as db:
            row,spec,report=_read(db,p,study_id)
            members=[dict(x) for x in db.execute("""SELECT m.batch_id,m.ordinal,b.state FROM shadow_members m
                JOIN forecast_batches b ON b.tenant=m.tenant AND b.batch_id=m.batch_id
                WHERE m.tenant=? AND m.study_id=? ORDER BY m.ordinal""",(p.tenant,study_id))]
            return {"state":row["state"],"spec":spec,"digest":row["spec_hash"],"members":members,
                    "report":report,"report_digest":row["report_hash"]}
