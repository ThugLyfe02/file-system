"""Deterministic, non-effectful counterfactual scheduling simulator.

A discrete-event experiment evaluates queue policies against the same task set.
It never claims leases, dispatches tools, or alters live state.
"""
from dataclasses import dataclass
from collections import Counter
from .policy import identifier,Invalid
from .kernel import integer,digest

@dataclass(frozen=True)
class Job:
    id:str
    crew:str
    duration:int
    units:int
    value:int
    depends:tuple[str,...]=()
    deadline:int|None=None

    def __post_init__(self):
        identifier(self.id)
        identifier(self.crew)
        integer(self.duration,1,100000)
        integer(self.units,1,100000)
        integer(self.value,0,100000)
        if not isinstance(self.depends,tuple) or len(self.depends)!=len(set(self.depends)):
            raise Invalid("invalid dependency set")
        for dependency in self.depends:
            identifier(dependency)
        if self.deadline is not None:
            integer(self.deadline,1,10000000)

def validate(jobs,capacity):
    if not isinstance(jobs,(list,tuple)) or not jobs or len(jobs)>500:
        raise Invalid("scenario must contain 1..500 jobs")
    if not isinstance(capacity,dict) or not capacity:
        raise Invalid("missing crew capacity")
    for crew,n in capacity.items():
        identifier(crew)
        integer(n,1,64)
    known={}
    for job in jobs:
        if not isinstance(job,Job) or job.id in known or job.crew not in capacity:
            raise Invalid("invalid or duplicate job")
        if set(job.depends)-set(known):
            raise Invalid("jobs must be in topological order")
        known[job.id]=job

def simulate(jobs,capacity,budget,*,strategy="fifo"):
    validate(jobs,capacity)
    integer(budget,0,10**9)
    if strategy not in {"fifo","value-density","deadline"}:
        raise Invalid("unknown simulation strategy")
    order={j.id:i for i,j in enumerate(jobs)}
    pending=list(jobs)
    running=[]
    completed=set()
    spent=0
    now=0
    trace=[]
    deadline_misses=0
    value=0
    while pending or running:
        finished=[entry for entry in running if entry[0]==now]
        for end,job in finished:
            completed.add(job.id)
            value+=job.value
            deadline_misses+=int(job.deadline is not None and end>job.deadline)
            trace.append({"time":now,"job":job.id,"event":"finish"})
        running=[entry for entry in running if entry[0]!=now]
        used=Counter(j.crew for _,j in running)
        eligible=[j for j in pending if set(j.depends)<=completed]
        if strategy=="value-density":
            eligible.sort(key=lambda j:(-j.value/j.units,j.duration,order[j.id]))
        elif strategy=="deadline":
            eligible.sort(key=lambda j:(j.deadline if j.deadline is not None else 10**12,order[j.id]))
        for job in eligible:
            if used[job.crew]>=capacity[job.crew] or spent+job.units>budget:
                continue
            used[job.crew]+=1
            spent+=job.units
            pending.remove(job)
            running.append((now+job.duration,job))
            trace.append({"time":now,"job":job.id,"event":"start","units":job.units})
        if running:
            now=min(end for end,_ in running)
        else:
            break
    return {"strategy":strategy,"scenario":digest([j.__dict__ for j in jobs]),"elapsed":now,
            "completed":len(completed),"uncompleted":[j.id for j in pending],"value":value,
            "spent":spent,"deadline_misses":deadline_misses,"trace":trace}

def compare(jobs,capacity,budget):
    runs=[simulate(jobs,capacity,budget,strategy=mode) for mode in ("fifo","value-density","deadline")]
    return {"runs":runs,"note":"Synthetic deterministic estimates; not live performance or strategy promotion."}
