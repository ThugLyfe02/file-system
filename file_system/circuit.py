"""Persistent tenant/adapter circuit breakers with single-flight half-open probes."""
from .policy import require,Denied,Invalid,identifier
from .kernel import integer

WINDOW=300*10**9
COOLDOWN=30*10**9
THRESHOLD=2

def _row(db,p,kind,adapter):
    return db.execute("SELECT * FROM adapter_circuits WHERE tenant=? AND kind=? AND adapter=?",
                      (p.tenant,kind,adapter)).fetchone()

def admit(kernel,db,p,kind,adapter,request_id):
    """Call inside reservation transaction so a denied budget cannot strand a probe."""
    table,col,adapter_col,event_kind=("calls","call_id","service","service.reserve") if kind=="service" else ("model_runs","run_id","provider","inference.reserve")
    stale=db.execute(f"""SELECT 1 FROM {table} r JOIN events e ON e.tenant=r.tenant AND e.kind=?
        AND json_extract(e.payload,'$.{col}')=r.{col} WHERE r.tenant=? AND r.{adapter_col}=?
        AND r.state='reserved' AND e.at_ns<=? LIMIT 1""",(event_kind,p.tenant,adapter,kernel.clock()-WINDOW)).fetchone()
    if stale:
        raise Denied("adapter has an unresolved stale reservation")
    row=_row(db,p,kind,adapter)
    if not row or row["state"]=="closed":
        return
    if row["state"]=="half_open":
        raise Denied("adapter recovery probe already in flight")
    if kernel.clock()<row["retry_ns"]:
        raise Denied("adapter circuit open")
    db.execute("UPDATE adapter_circuits SET state='half_open',probe_id=?,updated_ns=? WHERE tenant=? AND kind=? AND adapter=?",
               (request_id,kernel.clock(),p.tenant,kind,adapter))
    kernel._event(db,p,"circuit.probe",{"kind":kind,"adapter":adapter,"request_id":request_id})

def failure(kernel,db,p,kind,adapter,request_id):
    row=_row(db,p,kind,adapter)
    now=kernel.clock()
    recent=bool(row and 0<=now-row["updated_ns"]<=WINDOW)
    fails=(row["failures"] if recent else 0)+1
    opened=fails>=THRESHOLD or bool(row and row["state"] in {"open","half_open"})
    state="open" if opened else "closed"
    retry=now+COOLDOWN if opened else 0
    db.execute("""INSERT INTO adapter_circuits VALUES(?,?,?,?,?,?,?,NULL)
        ON CONFLICT(tenant,kind,adapter) DO UPDATE SET state=excluded.state,failures=excluded.failures,
        retry_ns=excluded.retry_ns,updated_ns=excluded.updated_ns,probe_id=NULL""",
        (p.tenant,kind,adapter,state,fails,retry,now))
    kernel._event(db,p,"circuit.failure",{"kind":kind,"adapter":adapter,"request_id":request_id,
                                           "state":state,"failures":fails,"retry_ns":retry})

def success(kernel,db,p,kind,adapter,request_id):
    row=_row(db,p,kind,adapter)
    if not row:
        return
    if row["state"]=="open" or row["state"]=="half_open" and row["probe_id"]!=request_id:
        # A late success from a pre-open request cannot release the breaker.
        return
    if row["state"]=="closed" and row["failures"]==0:
        return
    db.execute("UPDATE adapter_circuits SET state='closed',failures=0,retry_ns=0,updated_ns=?,probe_id=NULL WHERE tenant=? AND kind=? AND adapter=?",
               (kernel.clock(),p.tenant,kind,adapter))
    kernel._event(db,p,"circuit.recovered",{"kind":kind,"adapter":adapter,"request_id":request_id})

def status(kernel,p):
    require(p,"admin","reviewer","orchestrator")
    with kernel.transaction(write=False) as db:
        return {"circuits":[dict(x) for x in db.execute("SELECT kind,adapter,state,failures,retry_ns,updated_ns,probe_id FROM adapter_circuits WHERE tenant=? ORDER BY kind,adapter",(p.tenant,))],
                "threshold":THRESHOLD,"window_seconds":WINDOW//10**9,"cooldown_seconds":COOLDOWN//10**9}
