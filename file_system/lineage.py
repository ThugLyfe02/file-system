"""Immutable terminal RSI lineage and independent retrospective review.

The original terminal sealed projection is authoritative. Late task reviews or
subsequent worker state do not rewrite an earlier generation's evidence.
"""
import json
from .kernel import canonical,digest,integer,bounded_text
from .policy import require,identifier,CREWS,Denied,Conflict,Invalid,IntegrityError
from .projection import replay,verify

VERSION="rsi-lineage-v1"
METRICS=("quality","reliability","governance","efficiency")
MAX_GENERATIONS=128
DAY=86400*10**9

def _terminal(db,p,row):
    from .rsi import _spec
    spec=_spec(row)
    if row["state"] not in {"completed","rolled_back"}:
        raise Conflict("terminal generation required")
    events=db.execute("""SELECT * FROM events WHERE tenant=? AND kind IN ('rsi.rollback','rsi.epoch_complete')
         AND json_extract(payload,'$.rollout_id')=? ORDER BY seq LIMIT 2""",(p.tenant,row["rollout_id"])).fetchall()
    if len(events)!=1:
        raise IntegrityError("terminal rollout event missing or duplicated")
    event=events[0]
    expected="rsi.epoch_complete" if row["state"]=="completed" else "rsi.rollback"
    if event["kind"]!=expected:
        raise IntegrityError("terminal event state mismatch")
    commit=db.execute("SELECT seq,at_ns,digest FROM events WHERE tenant=? AND kind='projection.commit' AND seq>? ORDER BY seq LIMIT 1",
                      (p.tenant,event["seq"])).fetchone()
    if not commit:
        raise IntegrityError("terminal rollout transaction unsealed")
    state=replay(db,p.tenant,through=commit["seq"])
    sealed=state["rsi_rollouts"].get((p.tenant,row["rollout_id"]))
    if not sealed or sealed["spec_hash"]!=row["spec_hash"] or sealed["state"]!=row["state"]:
        raise IntegrityError("terminal rollout differs from sealed projection")
    observations=[]
    for exposure in sorted(state["rsi_observations"].values(),key=lambda x:(x["claimed_ns"],x["task_id"],x["fence"])):
        if exposure["rollout_id"]!=row["rollout_id"]:
            continue
        task=state["tasks"].get((p.tenant,exposure["task_id"]))
        review=state["task_reviews"].get((p.tenant,exposure["task_id"],exposure["fence"]))
        matching=task is not None and task["fence"]==exposure["fence"]
        metrics=json.loads(review["metrics"]) if matching and review else None
        observations.append({"task_id":exposure["task_id"],"fence":exposure["fence"],"stage":exposure["stage"],
            "state":task["state"] if matching else "fence_changed","review_digest":digest(json.loads(review["evidence"])) if metrics else None,
            "metrics":metrics})
    stage={}
    for name in ("canary","promoted"):
        rows=[o for o in observations if o["stage"]==name]
        reviewed=[o["metrics"] for o in rows if o["metrics"] is not None]
        stage[name]={"exposures":len(rows),"reviewed":len(reviewed),"complete":sum(o["state"]=="complete" for o in rows),
            "mean_delta":{k:round(sum(m[k] for m in reviewed)/len(reviewed)-spec["baseline"]["means"][k],6) for k in METRICS} if reviewed else {},
            "unreviewed":len(rows)-len(reviewed)}
    # A complete epoch is not necessarily a positive improvement; report the
    # factual outcome without treating a lack of guardrail violations as a win.
    return {"version":VERSION,"rollout_id":row["rollout_id"],"crew":row["crew"],"generation":row["generation"],
            "state":row["state"],"reason":sealed["reason"],"spec_digest":row["spec_hash"],
            "predecessor":spec["predecessor"],"terminal_event_digest":event["digest"],"cursor":dict(commit),
            "stage":stage,"baseline":spec["baseline"],"observations":observations,
            "limitations":"Terminal-time observational evidence; no causal effect or automatic policy change."}

def _read(db,p,review_id):
    row=db.execute("SELECT * FROM lineage_reviews WHERE tenant=? AND review_id=?",(p.tenant,review_id)).fetchone()
    if not row:
        raise Denied("lineage review unavailable")
    spec=json.loads(row["spec"]); report=json.loads(row["report"]) if row["report"] else None
    if digest(spec)!=row["spec_hash"] or (report is not None and digest(report)!=row["report_hash"]):
        raise IntegrityError("lineage review digest mismatch")
    return row,spec,report

class Lineage:
    def __init__(self,kernel):
        self.kernel=kernel

    def history(self,p,crew):
        require(p,"admin","reviewer","orchestrator")
        if crew not in CREWS:
            raise Invalid("invalid crew")
        with self.kernel.transaction(write=False) as db:
            head=self.kernel._verify_ledger(db,p.tenant)
            verify(db,p.tenant)
            rows=db.execute("SELECT * FROM rsi_rollouts WHERE tenant=? AND crew=? ORDER BY generation LIMIT ?",
                            (p.tenant,crew,MAX_GENERATIONS+1)).fetchall()
            if len(rows)>MAX_GENERATIONS:
                raise Conflict("lineage exceeds complete analysis bound")
            from .rsi import _spec
            chain=[]
            previous=None
            for generation,row in enumerate(rows,1):
                spec=_spec(row)
                if row["generation"]!=generation or spec["predecessor"]!=previous:
                    raise IntegrityError("generation ancestry mismatch")
                terminal=_terminal(db,p,row) if row["state"] in {"completed","rolled_back"} else None
                link={"rollout_id":row["rollout_id"],"generation":generation,"state":row["state"],
                      "spec_digest":row["spec_hash"],"terminal_digest":digest(terminal) if terminal else None,
                      "previous_link":chain[-1]["link_digest"] if chain else None}
                link["link_digest"]=digest(link)
                chain.append(link)
                previous=row["rollout_id"]
            return {"head":head,"crew":crew,"generations":chain,"chain_digest":digest(chain),"execution":False}

    def propose(self,p,review_id,rollout_id):
        require(p,"admin","orchestrator")
        identifier(review_id); identifier(rollout_id)
        with self.kernel.transaction() as db:
            verify(db,p.tenant); self.kernel._verify_ledger(db,p.tenant)
            row=db.execute("SELECT * FROM rsi_rollouts WHERE tenant=? AND rollout_id=?",(p.tenant,rollout_id)).fetchone()
            if not row:
                raise Denied("rollout unavailable")
            report=_terminal(db,p,row)
            if db.execute("SELECT 1 FROM lineage_reviews WHERE tenant=? AND (review_id=? OR rollout_id=?)",
                          (p.tenant,review_id,rollout_id)).fetchone():
                raise Conflict("one lineage review per terminal generation")
            spec={"version":VERSION,"terminal":report,"terminal_digest":digest(report),"created_ns":self.kernel.clock()}
            checksum=digest(spec)
            db.execute("INSERT INTO lineage_reviews VALUES(?,?,?,?,?,?,'proposed',NULL,NULL,NULL)",
                       (p.tenant,review_id,rollout_id,p.subject,canonical(spec),checksum))
            self.kernel._event(db,p,"lineage.propose",{"review_id":review_id,"spec_digest":checksum})
        return {"state":"proposed","digest":checksum,"spec":spec}

    def review(self,p,review_id,*,spec_hash,accept,reason):
        require(p,"admin","reviewer")
        identifier(review_id); bounded_text(reason,1024)
        if type(accept) is not bool:
            raise Invalid("invalid review")
        with self.kernel.transaction() as db:
            verify(db,p.tenant); self.kernel._verify_ledger(db,p.tenant)
            row,spec,_=_read(db,p,review_id)
            source=db.execute("SELECT * FROM rsi_rollouts WHERE tenant=? AND rollout_id=?",(p.tenant,row["rollout_id"])).fetchone()
            if not source:
                raise IntegrityError("lineage source missing")
            if p.subject in {row["author"],source["author"],source["reviewer"]}:
                raise Denied("independent retrospective reviewer required")
            if row["state"]!="proposed" or row["spec_hash"]!=spec_hash:
                raise Conflict("review mismatch")
            terminal=_terminal(db,p,source)
            if digest(terminal)!=spec["terminal_digest"]:
                raise IntegrityError("terminal evidence changed")
            report={"terminal_digest":spec["terminal_digest"],"accepted":accept,"reason":reason,
                    "disposition":"retrospective_evidence_only","reviewed_ns":self.kernel.clock()}
            checksum=digest(report)
            state="reviewed" if accept else "rejected"
            db.execute("UPDATE lineage_reviews SET state=?,reviewer=?,report=?,report_hash=? WHERE tenant=? AND review_id=?",
                       (state,p.subject,canonical(report),checksum,p.tenant,review_id))
            self.kernel._event(db,p,"lineage.review",{"review_id":review_id,"state":state,"report_digest":checksum})
        return {"state":state,"report":report,"report_digest":checksum}

    def status(self,p,review_id):
        require(p,"admin","reviewer","orchestrator")
        identifier(review_id)
        with self.kernel.transaction(write=False) as db:
            self.kernel._verify_ledger(db,p.tenant); verify(db,p.tenant)
            row,spec,report=_read(db,p,review_id)
            return {"state":row["state"],"spec":spec,"digest":row["spec_hash"],"report":report,"report_digest":row["report_hash"]}

def release_evidence(kernel,db,p,previous,review_id,baseline):
    if review_id is None:
        return None
    identifier(review_id)
    if previous is None:
        raise Conflict("lineage review requires predecessor")
    row,spec,report=_read(db,p,review_id)
    if row["rollout_id"]!=previous["rollout_id"] or row["state"]!="reviewed" or not report or not report["accepted"]:
        raise Conflict("reviewed immediate predecessor required")
    if p.subject in {row["author"],row["reviewer"]}:
        raise Denied("separate next-generation release authority required")
    if not 0<=kernel.clock()-report["reviewed_ns"]<=7*DAY:
        raise Conflict("retrospective review expired")
    terminal=_terminal(db,p,previous)
    if digest(terminal)!=spec["terminal_digest"]:
        raise IntegrityError("predecessor evidence differs")
    old={(x["task_id"],x["fence"]) for x in terminal["baseline"]["observations"]}
    fresh=[]
    for sample in baseline["observations"]:
        if (sample["task_id"],sample["fence"]) in old:
            continue
        event=db.execute("""SELECT seq FROM events WHERE tenant=? AND kind='performance.review'
                       AND json_extract(payload,'$.task_id')=? AND json_extract(payload,'$.fence')=?""",
                       (p.tenant,sample["task_id"],sample["fence"])).fetchone()
        claim=db.execute("""SELECT seq FROM events WHERE tenant=? AND kind='task.claim'
                       AND json_extract(payload,'$.task_id')=? AND json_extract(payload,'$.fence')=?""",
                       (p.tenant,sample["task_id"],sample["fence"])).fetchone()
        if claim and event and terminal["cursor"]["seq"]<claim["seq"]<event["seq"]:
            fresh.append([sample["task_id"],sample["fence"]])
    if len(fresh)<3:
        raise Conflict("three distinct post-terminal reviewed baseline outcomes required")
    return {"review_id":review_id,"spec_digest":row["spec_hash"],"report_digest":row["report_hash"],
            "terminal_digest":spec["terminal_digest"],"new_baseline_attempts":fresh}
