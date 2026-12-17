"""Independent synthetic qualification lifecycle, with no automatic deployment."""
import json
from .kernel import canonical,digest,integer,bounded_text
from .policy import require,identifier,Denied,Conflict,IntegrityError
from .counterfactual import compare,gate,VERSION

class ImprovementLab:
    def __init__(self,kernel):
        self.kernel=kernel

    def propose(self,p,experiment_id,scenario,baseline,candidate,*,seed,trials=128):
        require(p,"admin","orchestrator")
        identifier(experiment_id)
        # Compute outside write transaction, pin complete inputs and result.
        scenario=json.loads(canonical(scenario))
        development=compare(scenario,baseline,candidate,seed=seed,trials=trials)
        spec={"scenario":scenario,"baseline":baseline,"candidate":candidate,"seed":seed,
              "trials":trials,"development":development,"development_gate":gate(development)}
        checksum=digest(spec)
        with self.kernel.transaction() as db:
            if db.execute("SELECT 1 FROM improvement_runs WHERE tenant=? AND experiment_id=?",(p.tenant,experiment_id)).fetchone():
                raise Conflict("experiment id exists")
            db.execute("INSERT INTO improvement_runs VALUES(?,?,?,?,?,'proposed',NULL,NULL,NULL)",
                       (p.tenant,experiment_id,p.subject,canonical(spec),checksum))
            self.kernel._event(db,p,"improvement.propose",{"experiment_id":experiment_id,"digest":checksum,
                                                           "development_gate":spec["development_gate"]})
        return {"experiment_id":experiment_id,"digest":checksum,"development":development,"gate":spec["development_gate"]}

    def _get(self,db,p,experiment_id):
        row=db.execute("SELECT * FROM improvement_runs WHERE tenant=? AND experiment_id=?",(p.tenant,experiment_id)).fetchone()
        if not row or (p.role=="orchestrator" and row["author"]!=p.subject):
            raise Denied("experiment unavailable")
        spec=json.loads(row["spec"])
        if digest(spec)!=row["spec_hash"]:
            raise IntegrityError("experiment spec integrity mismatch")
        if row["report"] is not None:
            report=json.loads(row["report"])
            if digest(report)!=row["report_hash"]:
                raise IntegrityError("experiment report integrity mismatch")
        else:
            report=None
        return row,spec,report

    def get(self,p,experiment_id):
        require(p,"admin","reviewer","orchestrator")
        identifier(experiment_id)
        with self.kernel.transaction(write=False) as db:
            row,spec,report=self._get(db,p,experiment_id)
            return {"experiment_id":experiment_id,"spec":spec,"digest":row["spec_hash"],"state":row["state"],
                    "report":report,"report_digest":row["report_hash"]}

    def qualify(self,p,experiment_id,*,spec_hash,holdout_seed,reason):
        require(p,"admin","reviewer")
        identifier(experiment_id)
        integer(holdout_seed,0,2**63-1)
        bounded_text(reason,1024)
        with self.kernel.transaction(write=False) as db:
            row,spec,_=self._get(db,p,experiment_id)
            if row["state"]!="proposed" or row["spec_hash"]!=spec_hash:
                raise Conflict("experiment unavailable for review")
            if row["author"]==p.subject:
                raise Denied("independent reviewer required")
        if holdout_seed==spec["seed"]:
            raise Conflict("holdout seed must differ")
        if spec["development"]["version"]!=VERSION:
            raise Conflict("experiment version changed")
        # Recompute development; reviewer never accepts caller-supplied metrics.
        dev=compare(spec["scenario"],spec["baseline"],spec["candidate"],seed=spec["seed"],trials=spec["trials"])
        if dev!=spec["development"]:
            raise IntegrityError("development replay mismatch")
        holdout=compare(spec["scenario"],spec["baseline"],spec["candidate"],seed=holdout_seed,trials=spec["trials"])
        verdict=gate(holdout)
        qualified=gate(dev)["qualified"] and verdict["qualified"]
        report={"development_gate":gate(dev),"holdout":holdout,"holdout_gate":verdict,
                "qualified":qualified,"reason":reason,"effect":"advisory only"}
        checksum=digest(report)
        with self.kernel.transaction() as db:
            row,_,_=self._get(db,p,experiment_id)
            if row["state"]!="proposed" or row["spec_hash"]!=spec_hash:
                raise Conflict("experiment changed while reviewing")
            state="qualified" if qualified else "rejected"
            db.execute("UPDATE improvement_runs SET state=?,reviewer=?,report=?,report_hash=? WHERE tenant=? AND experiment_id=?",
                       (state,p.subject,canonical(report),checksum,p.tenant,experiment_id))
            self.kernel._event(db,p,"improvement.qualify",{"experiment_id":experiment_id,"report_digest":checksum,"state":state})
        return {"state":state,"report":report,"report_digest":checksum}

    def close(self,p,experiment_id,*,report_hash,reason):
        """Separate release authority archives a qualified recommendation; no runtime mutation."""
        require(p,"admin")
        identifier(experiment_id)
        bounded_text(reason,1024)
        with self.kernel.transaction() as db:
            row,_,_=self._get(db,p,experiment_id)
            if row["state"]!="qualified" or row["report_hash"]!=report_hash:
                raise Conflict("qualified recommendation unavailable")
            if p.subject in {row["author"],row["reviewer"]}:
                raise Denied("separate release authority required")
            db.execute("UPDATE improvement_runs SET state='endorsed' WHERE tenant=? AND experiment_id=?",(p.tenant,experiment_id))
            self.kernel._event(db,p,"improvement.endorse",{"experiment_id":experiment_id,"report_digest":report_hash,"reason":reason})
        return {"state":"endorsed","deployment":False}
