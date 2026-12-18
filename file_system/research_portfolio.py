"""Evidence-directed research portfolio. Planning only; no compute dispatched.

Opportunity scores are transparent ordinal coverage proxies, not expected ROI
or estimated causal information gain. Budget units are operator estimates.
"""
import json

from .allocation import allocate
from .kernel import canonical,digest,integer,bounded_text
from .policy import require,identifier,CREWS,Denied,Conflict,Invalid,IntegrityError
from .projection import verify
from .forecast import _history

VERSION="research-coverage-v1"
AXES=["reliability","governance","adaptation"]
KINDS=("forecast-evidence","review-evidence","incident-evidence","shadow-evidence","challenge-evidence")
MAX_AGE=86400*10**9

def _opportunities(db,p,crews):
    options=[]
    for crew in crews:
        history,pins=_history(db,p,crew)
        supported=sum(x["supported"] for x in history)
        terminal=db.execute("""SELECT COUNT(*) FROM tasks t WHERE t.tenant=? AND t.crew=?
            AND t.state IN ('complete','failed') AND NOT EXISTS(SELECT 1 FROM task_reviews r
            WHERE r.tenant=t.tenant AND r.task_id=t.task_id AND r.fence=t.fence)""",(p.tenant,crew)).fetchone()[0]
        incidents=db.execute("""SELECT COUNT(*) FROM healing_incidents WHERE tenant=? AND kind='task'
             AND state IN ('open','contained') AND json_extract(evidence,'$.details.crew')=?""",
             (p.tenant,crew)).fetchone()[0]
        shadow=db.execute("""SELECT state,report_hash,spec FROM shadow_studies WHERE tenant=? AND crew=?
            ORDER BY json_extract(spec,'$.created_ns') DESC,study_id LIMIT 1""",(p.tenant,crew)).fetchone()
        if supported<50:
            gap=50-supported
            options.append({"id":crew+"-forecast","crew":crew,"kind":"forecast-evidence",
                            "facts":{"supported":supported,"target":50,"training_pins":pins},
                            "utility":{"reliability":min(50,gap),"governance":1,"adaptation":min(25,gap)}})
        if terminal:
            options.append({"id":crew+"-reviews","crew":crew,"kind":"review-evidence",
                            "facts":{"unreviewed_terminal":terminal},
                            "utility":{"reliability":min(30,terminal),"governance":min(50,terminal*4),"adaptation":min(30,terminal)}})
        if incidents:
            options.append({"id":crew+"-incidents","crew":crew,"kind":"incident-evidence",
                            "facts":{"open_or_contained":incidents},
                            "utility":{"reliability":min(50,incidents*5),"governance":min(40,incidents*3),"adaptation":min(20,incidents)}})
        if supported>=24 and (not shadow or shadow["state"]=="rejected"):
            options.append({"id":crew+"-shadow","crew":crew,"kind":"shadow-evidence",
                            "facts":{"supported":supported,"latest_study":shadow["state"] if shadow else None,
                                     "latest_report":shadow["report_hash"] if shadow else None},
                            "utility":{"reliability":15,"governance":8,"adaptation":30}})
    experiments=db.execute("""SELECT experiment_id,spec_hash,report_hash FROM improvement_runs i
        WHERE tenant=? AND state='endorsed' AND NOT EXISTS(SELECT 1 FROM qualification_runs q
        WHERE q.tenant=i.tenant AND q.experiment_id=i.experiment_id) ORDER BY experiment_id LIMIT 65""",(p.tenant,)).fetchall()
    if len(experiments)>64:
        raise Conflict("experiment backlog exceeds complete research planning bound")
    if experiments:
        options.append({"id":"global-challenges","crew":"oversight","kind":"challenge-evidence",
                        "facts":{"experiments":[dict(row) for row in experiments]},
                        "utility":{"reliability":min(40,len(experiments)*5),"governance":min(40,len(experiments)*5),
                                   "adaptation":min(50,len(experiments)*10)}})
    return options

def _costs(costs):
    if not isinstance(costs,dict) or set(costs)!=set(KINDS):
        raise Invalid("all five estimated research costs required")
    for value in costs.values():
        integer(value,1,10**9)
    return costs

def _preview(db,p,crews,budget,costs,crew_limits):
    opportunities=_opportunities(db,p,crews)
    if len(opportunities)>18:
        raise Conflict("select fewer crews for bounded exact allocation")
    options=[{"id":o["id"],"crew":o["crew"],"cost":costs[o["kind"]],"utility":o["utility"],
              "depends":[],"eligible":True} for o in opportunities]
    result=allocate(options,budget=budget,scenario_ids=AXES,crew_limits=crew_limits) if options else {
        "selected":[],"cost":0,"worst_utility":0,"utility_by_scenario":dict.fromkeys(AXES,0),
        "method":"empty_opportunity_set","execution":False}
    facts={"version":VERSION,"crews":crews,"opportunities":opportunities}
    return {"facts":facts,"facts_digest":digest(facts),"allocation":result,
            "budget_units":budget,"estimated_cost":result["cost"],"cost_estimates":costs,"crew_limits":crew_limits,
            "limitations":"Ordinal gap-coverage proxies and operator cost estimates; no compute reservation or financial value estimate."}

class ResearchPortfolio:
    def __init__(self,kernel):
        self.kernel=kernel

    def propose(self,p,portfolio_id,crews,*,budget,costs,crew_limits=None):
        require(p,"admin","orchestrator")
        identifier(portfolio_id)
        if not isinstance(crews,list) or not 1<=len(crews)<=len(CREWS) or any(not isinstance(x,str) or x not in CREWS for x in crews) or len(set(crews))!=len(crews):
            raise Invalid("unique research crews required")
        crews=sorted(crews)
        integer(budget,0,10**9)
        costs=_costs(costs)
        crew_limits={} if crew_limits is None else crew_limits
        if not isinstance(crew_limits,dict) or set(crew_limits)-CREWS:
            raise Invalid("invalid research crew limits")
        for val in crew_limits.values():
            integer(val,0,10**9)
        with self.kernel.transaction() as db:
            verify(db,p.tenant)
            self.kernel._verify_ledger(db,p.tenant)
            if db.execute("SELECT 1 FROM research_portfolios WHERE tenant=? AND portfolio_id=?",(p.tenant,portfolio_id)).fetchone():
                raise Conflict("portfolio id exists")
            spec=_preview(db,p,crews,budget,costs,crew_limits)|{"created_ns":self.kernel.clock()}
            checksum=digest(spec)
            db.execute("INSERT INTO research_portfolios VALUES(?,?,?,?,?,'proposed',NULL,NULL)",
                       (p.tenant,portfolio_id,p.subject,canonical(spec),checksum))
            self.kernel._event(db,p,"research.propose",{"portfolio_id":portfolio_id,"digest":checksum})
        return {"state":"proposed","digest":checksum,"spec":spec}

    def _read(self,db,p,portfolio_id):
        row=db.execute("SELECT * FROM research_portfolios WHERE tenant=? AND portfolio_id=?",(p.tenant,portfolio_id)).fetchone()
        if not row:
            raise Denied("research portfolio unavailable")
        spec=json.loads(row["spec"])
        if digest(spec)!=row["spec_hash"]:
            raise IntegrityError("research portfolio digest mismatch")
        return row,spec

    def review(self,p,portfolio_id,*,spec_hash,accept,reason):
        require(p,"admin","reviewer")
        identifier(portfolio_id)
        bounded_text(reason,512)
        if type(accept) is not bool:
            raise Invalid("review decision must be boolean")
        with self.kernel.transaction() as db:
            verify(db,p.tenant)
            self.kernel._verify_ledger(db,p.tenant)
            row,spec=self._read(db,p,portfolio_id)
            if row["author"]==p.subject:
                raise Denied("independent research review required")
            if row["state"]!="proposed" or row["spec_hash"]!=spec_hash:
                raise Conflict("research portfolio review mismatch")
            state="rejected"
            if accept:
                if not 0<=self.kernel.clock()-spec["created_ns"]<=MAX_AGE:
                    raise Conflict("research evidence expired")
                current=_preview(db,p,spec["facts"]["crews"],spec["budget_units"],spec["cost_estimates"],spec["crew_limits"])
                if current["facts_digest"]!=spec["facts_digest"] or current["allocation"]!=spec["allocation"]:
                    raise Conflict("research opportunities changed; prepare a new portfolio")
                state="endorsed"
            db.execute("UPDATE research_portfolios SET state=?,reviewer=?,reason=? WHERE tenant=? AND portfolio_id=?",
                       (state,p.subject,reason,p.tenant,portfolio_id))
            self.kernel._event(db,p,"research.review",{"portfolio_id":portfolio_id,"digest":spec_hash,"state":state,"reason":reason})
        return {"state":state,"execution":False,"selected":spec["allocation"]["selected"] if accept else []}

    def status(self,p,portfolio_id):
        require(p,"admin","reviewer","orchestrator")
        identifier(portfolio_id)
        with self.kernel.transaction(write=False) as db:
            row,spec=self._read(db,p,portfolio_id)
            return {"state":row["state"],"spec":spec,"digest":row["spec_hash"],"reason":row["reason"],"execution":False}
