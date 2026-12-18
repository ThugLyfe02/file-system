"""Prospective task-attempt reliability forecasts with immutable outcome labels.

Every forecast is captured before its observation window closes. Only settled
earlier cohorts train the next one. No automatic routing or authorization.
"""
from collections import Counter,defaultdict
from fractions import Fraction
import json

from .kernel import canonical,digest,integer
from .policy import require,identifier,CREWS,Denied,Conflict,Invalid,IntegrityError
from .projection import verify

SECOND=10**9
HORIZON=300*SECOND
MAX_TASKS=128
MAX_HISTORY=2048
MIN_HISTORY=20
VERSION="attempt-completion-300s-v1"

def _row(db,p,batch):
    row=db.execute("SELECT * FROM forecast_batches WHERE tenant=? AND batch_id=?",(p.tenant,batch)).fetchone()
    if not row:
        raise Denied("forecast unavailable")
    spec=json.loads(row["spec"])
    report=json.loads(row["report"]) if row["report"] else None
    if digest(spec)!=row["spec_hash"] or (report is not None and digest(report)!=row["report_hash"]):
        raise IntegrityError("forecast evidence mismatch")
    return row,spec,report

def _features(task,now):
    remaining=max(0,task["lease_ns"]-now)
    return {"retry":task["attempts"]>1,
            "lease_band":"short" if remaining<=30*SECOND else "medium" if remaining<=120*SECOND else "long",
            "dependency_band":"none" if not json.loads(task["dependencies"]) else "linked"}

def _stratum(features):
    return canonical(features)

def _ppm(value):
    return round(value*1_000_000)

def _fit(history):
    total=len(history)
    misses=sum(x["miss"] for x in history)
    base=Fraction(misses+1,total+2)
    groups=defaultdict(list)
    for sample in history:
        groups[_stratum(sample["features"])].append(sample["miss"])
    return base,groups

def _predict(features,base,groups,total):
    siblings=groups[_stratum(features)]
    # Hierarchical partial pooling: a group with no evidence equals the base.
    estimate=(sum(siblings)+8*base)/(len(siblings)+8)
    return {"baseline_ppm":_ppm(base),"risk_ppm":_ppm(estimate),
            "stratum_samples":len(siblings),
            "supported":total>=MIN_HISTORY and len(siblings)>=5}

def _history(db,p,crew):
    rows=db.execute("""SELECT * FROM forecast_batches WHERE tenant=? AND crew=? AND state='settled'
                      ORDER BY settled_seq DESC,batch_id LIMIT ?""",(p.tenant,crew,MAX_HISTORY)).fetchall()
    samples=[]
    pins=[]
    for row in rows:
        spec=json.loads(row["spec"]); report=json.loads(row["report"])
        if digest(spec)!=row["spec_hash"] or digest(report)!=row["report_hash"]:
            raise IntegrityError("historical forecast digest mismatch")
        if spec["version"]!=VERSION:
            continue
        # Keep complete batches, to prevent selection by favorable outcomes.
        if len(samples)+len(report["outcomes"])>MAX_HISTORY:
            break
        pins.append({"batch":row["batch_id"],"report_digest":row["report_hash"]})
        samples.extend(report["outcomes"])
    return samples,pins

def _clock_head(db,p,now):
    last=db.execute("SELECT seq,at_ns,digest FROM events WHERE tenant=? ORDER BY seq DESC LIMIT 1",(p.tenant,)).fetchone()
    if last and last["at_ns"]>now:
        raise Conflict("clock behind observed ledger")
    return dict(last) if last else {"seq":0,"at_ns":0,"digest":"0"*64}

def _score(outcomes):
    if not outcomes:
        return {"samples":0,"misses":0,"brier":None,"baseline_brier":None,"skill":None}
    n=len(outcomes)
    error=sum((x["risk_ppm"]-x["miss"]*1_000_000)**2 for x in outcomes)
    base_error=sum((x["baseline_ppm"]-x["miss"]*1_000_000)**2 for x in outcomes)
    return {"samples":n,"misses":sum(x["miss"] for x in outcomes),
            "brier":round(error/(n*10**12),8),"baseline_brier":round(base_error/(n*10**12),8),
            "skill":round(1-error/base_error,8) if base_error else None}

def _calibration(outcomes):
    buckets=defaultdict(list)
    for x in outcomes:
        buckets[min(4,x["risk_ppm"]//200000)].append(x)
    return [{"bin":i,"samples":len(rows),"mean_risk_ppm":round(sum(x["risk_ppm"] for x in rows)/len(rows)),
             "observed_miss_ppm":round(1_000_000*sum(x["miss"] for x in rows)/len(rows))}
            for i,rows in sorted(buckets.items())]

class Forecast:
    def __init__(self,kernel):
        self.kernel=kernel

    def capture(self,p,batch_id,crew):
        require(p,"admin","orchestrator")
        identifier(batch_id)
        if crew not in CREWS:
            raise Invalid("invalid crew")
        with self.kernel.transaction() as db:
            verify(db,p.tenant)
            self.kernel._verify_ledger(db,p.tenant)
            now=self.kernel.clock()
            head=_clock_head(db,p,now)
            if db.execute("SELECT 1 FROM forecast_batches WHERE tenant=? AND (batch_id=? OR (crew=? AND state='pending'))",
                          (p.tenant,batch_id,crew)).fetchone():
                raise Conflict("batch exists or previous cohort unresolved")
            tasks=db.execute("""SELECT t.* FROM tasks t WHERE t.tenant=? AND t.crew=? AND t.state='running'
                AND t.lease_ns>? AND NOT EXISTS(SELECT 1 FROM forecast_members m WHERE m.tenant=t.tenant
                AND m.task_id=t.task_id AND m.fence=t.fence) ORDER BY task_id LIMIT ?""",
                (p.tenant,crew,now,MAX_TASKS+1)).fetchall()
            if not tasks or len(tasks)>MAX_TASKS:
                raise Conflict("cohort empty or exceeds bounded complete capture")
            history,pins=_history(db,p,crew)
            base,groups=_fit(history)
            members=[]
            for task in tasks:
                features=_features(task,now)
                members.append({"task_id":task["task_id"],"fence":task["fence"],"features":features,
                                **_predict(features,base,groups,len(history))})
            spec={"version":VERSION,"crew":crew,"cutoff":head,"created_ns":now,"due_ns":now+HORIZON,
                  "training_samples":len(history),"training_pins":pins,"members":members}
            from .shadow_study import attach
            shadow=attach(self.kernel,db,p,crew,batch_id,history,members)
            if shadow is not None:
                spec["shadow"]=shadow
            checksum=digest(spec)
            db.execute("INSERT INTO forecast_batches VALUES(?,?,?,?,?,?,'pending',NULL,NULL,NULL,NULL,?)",
                       (p.tenant,batch_id,crew,p.subject,canonical(spec),checksum,now+HORIZON))
            for item in members:
                db.execute("INSERT INTO forecast_members VALUES(?,?,?,?)",
                           (p.tenant,batch_id,item["task_id"],item["fence"]))
            self.kernel._event(db,p,"forecast.capture",{"batch_id":batch_id,"digest":checksum,"count":len(members)})
        return {"batch_id":batch_id,"digest":checksum,"spec":spec,"disposition":"advisory_only"}

    def settle(self,p,batch_id,*,spec_hash):
        require(p,"admin","reviewer")
        identifier(batch_id)
        with self.kernel.transaction() as db:
            verify(db,p.tenant)
            head=self.kernel._verify_ledger(db,p.tenant)
            row,spec,_=_row(db,p,batch_id)
            if row["author"]==p.subject:
                raise Denied("independent outcome evaluation required")
            if row["state"]!="pending" or row["spec_hash"]!=spec_hash:
                raise Conflict("forecast mismatch or already settled")
            now=self.kernel.clock()
            _clock_head(db,p,now)
            if now<spec["due_ns"]:
                raise Conflict("forecast horizon has not elapsed")
            # The full time interval must be ordered. A rollback makes attribution
            # unsafe, even if a later event has a plausible timestamp.
            previous=spec["cutoff"]["at_ns"]
            finishes={}
            for event in db.execute("SELECT * FROM events WHERE tenant=? AND seq>? ORDER BY seq",
                                    (p.tenant,spec["cutoff"]["seq"])):
                if not previous<=event["at_ns"]<=now:
                    raise IntegrityError("nonmonotonic forecast observation clock")
                previous=event["at_ns"]
                if event["kind"]!="task.finish" or event["at_ns"]>spec["due_ns"]:
                    continue
                payload=json.loads(event["payload"])
                key=(payload["task_id"],payload["fence"])
                if key in finishes:
                    raise IntegrityError("duplicate attempt terminal event")
                finishes[key]=(payload["state"],event["digest"])
            outcomes=[]
            for member in spec["members"]:
                terminal=finishes.get((member["task_id"],member["fence"]))
                miss=int(not terminal or terminal[0]!="complete")
                outcomes.append(member|{"miss":miss,"finish_digest":terminal[1] if terminal else None})
            report={"version":VERSION,"spec_digest":spec_hash,"observation_head":head,"outcomes":outcomes,
                    "score":_score(outcomes),"supported_score":_score([x for x in outcomes if x["supported"]]),
                    "calibration":_calibration(outcomes),"meaning":"No successful completion at the forecast fence within 300 seconds."}
            checksum=digest(report)
            seq=self.kernel._event(db,p,"forecast.settle",{"batch_id":batch_id,"report_digest":checksum})
            db.execute("""UPDATE forecast_batches SET state='settled',reviewer=?,report=?,report_hash=?,settled_seq=?
                          WHERE tenant=? AND batch_id=?""",(p.subject,canonical(report),checksum,seq,p.tenant,batch_id))
        return {"batch_id":batch_id,"state":"settled","report_digest":checksum,"report":report}

    def invalidate(self,p,batch_id,*,spec_hash):
        """Release a stuck cohort only on demonstrable clock regression.

        Membership tombstones remain, preventing the same attempt from being
        recaptured after an unfavorable or unusable observation.
        """
        require(p,"admin","reviewer")
        identifier(batch_id)
        with self.kernel.transaction() as db:
            verify(db,p.tenant)
            head=self.kernel._verify_ledger(db,p.tenant)
            row,spec,_=_row(db,p,batch_id)
            if row["author"]==p.subject:
                raise Denied("independent invalidation required")
            if row["state"]!="pending" or row["spec_hash"]!=spec_hash:
                raise Conflict("forecast mismatch or already terminal")
            previous=spec["cutoff"]["at_ns"]
            proof=None
            for event in db.execute("SELECT seq,at_ns,digest FROM events WHERE tenant=? AND seq>? ORDER BY seq",
                                    (p.tenant,spec["cutoff"]["seq"])):
                if event["at_ns"]<previous:
                    proof={"prior_at_ns":previous,"event":dict(event)}
                    break
                previous=event["at_ns"]
            if proof is None:
                raise Conflict("no immutable clock regression evidence")
            report={"version":VERSION,"spec_digest":spec_hash,"observation_head":head,
                    "reason":"clock_regression","proof":proof}
            checksum=digest(report)
            seq=self.kernel._event(db,p,"forecast.invalidate",{"batch_id":batch_id,"report_digest":checksum})
            db.execute("""UPDATE forecast_batches SET state='invalidated',reviewer=?,report=?,report_hash=?,settled_seq=?
                          WHERE tenant=? AND batch_id=?""",(p.subject,canonical(report),checksum,seq,p.tenant,batch_id))
        return {"batch_id":batch_id,"state":"invalidated","report_digest":checksum,"report":report}

    def status(self,p,batch_id):
        require(p,"admin","reviewer","orchestrator")
        identifier(batch_id)
        with self.kernel.transaction(write=False) as db:
            row,spec,report=_row(db,p,batch_id)
            return {"state":row["state"],"spec":spec,"digest":row["spec_hash"],"report":report,"report_digest":row["report_hash"]}

    def calibration(self,p,crew):
        require(p,"admin","reviewer","orchestrator")
        if crew not in CREWS:
            raise Invalid("invalid crew")
        with self.kernel.transaction(write=False) as db:
            history,pins=_history(db,p,crew)
            supported=[x for x in history if x["supported"]]
            score=_score(supported)
            # This readiness flag is descriptive, not statistical confidence:
            # independent real-world workload correlation is unknown.
            supported_batches=sum(any(x["supported"] for x in json.loads(db.execute(
                "SELECT report FROM forecast_batches WHERE tenant=? AND batch_id=?",(p.tenant,pin["batch"])).fetchone()["report"])["outcomes"])
                for pin in pins)
            readiness="insufficient" if len(supported)<50 or supported_batches<3 else (
                "outperformed_baseline" if score["skill"] is not None and score["skill"]>0 else "not_better_than_baseline")
            return {"crew":crew,"batches":pins,"all":_score(history),"supported":score,
                    "supported_batches":supported_batches,"readiness":readiness,
                    "reliability":_calibration(supported),
                    "disposition":"advisory_only",
                    "limitations":"Prospective scoring on observed attempts, not causal inference; overlapping workloads can be correlated."}
