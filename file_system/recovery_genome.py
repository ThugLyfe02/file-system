"""Conservative, versioned recovery evidence for repeatable local retry incidents.

A qualified genome is a reviewed, non-executable recommendation. It cannot
restart a task, grant authority, or resolve an uncertain external effect.
"""
import json

from .kernel import canonical,digest,integer,bounded_text
from .policy import require,identifier,CREWS,Denied,Conflict,Invalid,IntegrityError
from .projection import verify
from .resilience_lab import release_evidence,MAX_AGE

VERSION="verified-retry-genome-v1"
MAX_INCIDENTS=1024
MIN_RECOVERIES=3

def _evidence(db,p,crew,attempt):
    rows=db.execute("""SELECT * FROM healing_incidents WHERE tenant=? AND kind='task'
      AND reason='expired_without_bound_dispatch' AND json_extract(evidence,'$.details.crew')=?
      AND json_extract(evidence,'$.details.attempts')=? ORDER BY opened_ns,incident_id LIMIT ?""",
      (p.tenant,crew,attempt,MAX_INCIDENTS+1)).fetchall()
    if len(rows)>MAX_INCIDENTS:
        raise Conflict("recovery evidence exceeds complete analysis bound")
    records=[]
    resources=set()
    duplicates=0
    for row in rows:
        e=json.loads(row["evidence"])
        if digest(e)!=row["evidence_hash"]:
            raise IntegrityError("recovery incident digest mismatch")
        if e["action"]!="requeued" or e["details"].get("dispatches") or e["details"].get("dispatch_list_truncated"):
            raise IntegrityError("retry incident is not effect-free")
        # Repeated incidents for a single task must not inflate evidence count.
        # Keep every incident and report distinct verified task support separately.
        if row["resource"] in resources:
            duplicates+=1
        resources.add(row["resource"])
        event=db.execute("""SELECT seq,digest,payload,actor FROM events WHERE tenant=? AND kind='healing.recovered'
          AND json_extract(payload,'$.incident_id')=? ORDER BY seq LIMIT 1""",(p.tenant,row["incident_id"])).fetchone()
        proof=None
        if event:
            # Closure can replace the live resolution. Read the authenticated
            # after-image at the original recovery transaction instead.
            commit=db.execute("""SELECT seq FROM events WHERE tenant=? AND kind='projection.commit' AND seq>?
                                 ORDER BY seq LIMIT 1""",(p.tenant,event["seq"])).fetchone()
            if not commit:
                raise IntegrityError("recovery proof lacks sealed projection")
            journal=db.execute("""SELECT after_json FROM projection_journal WHERE tenant=? AND event_seq=?
                AND table_name='healing_incidents' AND json_extract(after_json,'$.incident_id')=?""",
                (p.tenant,commit["seq"],row["incident_id"])).fetchall()
            if len(journal)!=1:
                raise IntegrityError("recovery proof projection ambiguous")
            original=json.loads(journal[0]["after_json"])
            proof=json.loads(original["resolution"])
            if original["state"]!="recovered" or original["reviewer"]!=event["actor"] or digest(proof)!=json.loads(event["payload"])["proof_digest"]:
                raise IntegrityError("recovery proof binding mismatch")
            if proof["task_id"]!=row["resource"] or proof["old_fence"]!=row["fence"] or proof["new_fence"]<=row["fence"]:
                raise IntegrityError("recovery fence binding mismatch")
            proof={"event_digest":event["digest"],"proof_digest":digest(proof),"reviewer":event["actor"]}
        records.append({"incident_id":row["incident_id"],"resource":row["resource"],"state":row["state"],
                        "evidence_digest":row["evidence_hash"],"proof":proof})
    verified={x["resource"] for x in records if x["proof"]}
    unresolved=[x["incident_id"] for x in records if not x["proof"]]
    return {"records":records,"distinct_tasks":len(resources),"distinct_verified":len(verified),
            "duplicate_task_incidents":duplicates,"unverified":unresolved,
            "eligible":len(verified)>=MIN_RECOVERIES and not unresolved}

class RecoveryGenome:
    def __init__(self,kernel):
        self.kernel=kernel

    def propose(self,p,genome_id,crew,*,attempt,drill_id):
        require(p,"admin","orchestrator")
        identifier(genome_id)
        if crew not in CREWS:
            raise Invalid("invalid crew")
        integer(attempt,1,2)
        with self.kernel.transaction() as db:
            verify(db,p.tenant)
            head=self.kernel._verify_ledger(db,p.tenant)
            drill=release_evidence(self.kernel,db,p,drill_id)
            if not drill:
                raise Conflict("independently qualified recovery drill required")
            evidence=_evidence(db,p,crew,attempt)
            if not evidence["eligible"]:
                raise Conflict("three distinct verified recoveries and no unverified matches required")
            if db.execute("SELECT 1 FROM recovery_genomes WHERE tenant=? AND genome_id=?",(p.tenant,genome_id)).fetchone():
                raise Conflict("genome id exists")
            spec={"version":VERSION,"crew":crew,"attempt":attempt,"head":head,"drill":drill,"evidence":evidence,
                  "created_ns":self.kernel.clock(),"advice":"inspect current lease and existing watchdog recovery conditions; independently review the recovered outcome"}
            checksum=digest(spec)
            db.execute("INSERT INTO recovery_genomes VALUES(?,?,?,?,?,'proposed',NULL,NULL)",
                       (p.tenant,genome_id,p.subject,canonical(spec),checksum))
            self.kernel._event(db,p,"genome.propose",{"genome_id":genome_id,"spec_digest":checksum})
        return {"state":"proposed","digest":checksum,"spec":spec}

    def _read(self,db,p,genome_id):
        row=db.execute("SELECT * FROM recovery_genomes WHERE tenant=? AND genome_id=?",(p.tenant,genome_id)).fetchone()
        if not row:
            raise Denied("recovery genome unavailable")
        spec=json.loads(row["spec"])
        if digest(spec)!=row["spec_hash"]:
            raise IntegrityError("recovery genome evidence mismatch")
        return row,spec

    def review(self,p,genome_id,*,spec_hash,accept,reason):
        require(p,"admin","reviewer")
        identifier(genome_id)
        bounded_text(reason,512)
        if type(accept) is not bool:
            raise Invalid("invalid genome review")
        with self.kernel.transaction() as db:
            verify(db,p.tenant)
            self.kernel._verify_ledger(db,p.tenant)
            row,spec=self._read(db,p,genome_id)
            if row["author"]==p.subject:
                raise Denied("independent genome review required")
            if row["state"]!="proposed" or row["spec_hash"]!=spec_hash:
                raise Conflict("genome review mismatch")
            state="rejected"
            if accept:
                if not 0<=self.kernel.clock()-spec["created_ns"]<=MAX_AGE:
                    raise Conflict("genome evidence expired")
                current=_evidence(db,p,spec["crew"],spec["attempt"])
                if current!=spec["evidence"] or not current["eligible"]:
                    raise Conflict("recovery evidence changed; prepare a new genome")
                if release_evidence(self.kernel,db,p,spec["drill"]["drill_id"])!=spec["drill"]:
                    raise IntegrityError("recovery drill changed")
                state="qualified"
            db.execute("UPDATE recovery_genomes SET state=?,reviewer=?,reason=? WHERE tenant=? AND genome_id=?",
                       (state,p.subject,reason,p.tenant,genome_id))
            self.kernel._event(db,p,"genome.review",{"genome_id":genome_id,"spec_digest":spec_hash,"state":state})
        return {"state":state,"execution":False}

    def status(self,p,genome_id):
        require(p,"admin","reviewer","orchestrator")
        identifier(genome_id)
        with self.kernel.transaction(write=False) as db:
            verify(db,p.tenant)
            self.kernel._verify_ledger(db,p.tenant)
            row,spec=self._read(db,p,genome_id)
            current=_evidence(db,p,spec["crew"],spec["attempt"])
            # Drill author and reviewer can query the status but cannot release
            # the genome. Status performs no authorizing mutation.
            source=db.execute("SELECT state,spec_hash,report_hash,spec FROM recovery_drills WHERE tenant=? AND drill_id=?",
                              (p.tenant,spec["drill"]["drill_id"])).fetchone()
            drill_current=source and source["state"]=="qualified" and source["spec_hash"]==spec["drill"]["spec_digest"] and source["report_hash"]==spec["drill"]["report_digest"] and 0<=self.kernel.clock()-json.loads(source["spec"])["created_ns"]<=MAX_AGE
            fresh=row["state"]=="qualified" and current==spec["evidence"] and current["eligible"] and drill_current and 0<=self.kernel.clock()-spec["created_ns"]<=MAX_AGE
            return {"state":row["state"],"digest":row["spec_hash"],"spec":spec,
                    "disposition":"advisory_current" if fresh else "abstain",
                    "recommendation":spec["advice"] if fresh else None,"execution":False,
                    "current_distinct_verified":current["distinct_verified"],"current_unverified":len(current["unverified"])}
