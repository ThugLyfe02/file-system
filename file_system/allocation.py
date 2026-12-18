"""Exact bounded robust allocation across stakeholder-defined utility scenarios.

Each option is indivisible, prerequisites must be specified earlier, all costs are
conservative upper bounds. No budget reservations or live work are created.
"""
from .kernel import digest,integer
from .policy import Invalid,identifier

def allocate(options,*,budget,scenario_ids,crew_limits=None):
    integer(budget,0,10**9)
    if not isinstance(scenario_ids,list) or not 1<=len(scenario_ids)<=8 or any(not isinstance(x,str) for x in scenario_ids) or len(set(scenario_ids))!=len(scenario_ids):
        raise Invalid("1..8 unique scenario ids")
    for x in scenario_ids:
        identifier(x)
    if not isinstance(options,list) or not 1<=len(options)<=18:
        raise Invalid("exact allocation accepts 1..18 options")
    if crew_limits is None:
        crew_limits={}
    if not isinstance(crew_limits,dict) or len(crew_limits)>20:
        raise Invalid("invalid crew limits")
    for crew,limit in crew_limits.items():
        identifier(crew)
        integer(limit,0,10**9)
    known={}
    normal=[]
    for option in options:
        if not isinstance(option,dict) or set(option)!={"id","crew","cost","utility","depends","eligible"}:
            raise Invalid("invalid allocation option")
        oid=identifier(option["id"])
        crew=identifier(option["crew"])
        if oid in known or type(option["eligible"]) is not bool:
            raise Invalid("duplicate option or invalid eligible flag")
        integer(option["cost"],1,10**9)
        if not isinstance(option["utility"],dict) or set(option["utility"])!=set(scenario_ids):
            raise Invalid("utility scenarios mismatch")
        utility=tuple(integer(option["utility"][x],-1000000,1000000) for x in scenario_ids)
        deps=option["depends"]
        if not isinstance(deps,list) or any(not isinstance(d,str) for d in deps) or len(set(deps))!=len(deps) or set(deps)-set(known):
            raise Invalid("dependencies must be unique earlier options")
        mask=sum(1<<known[d] for d in deps)
        known[oid]=len(normal)
        normal.append((oid,crew,option["cost"],utility,mask,option["eligible"]))
    # Enumerate all feasible subsets; exact for the bounded problem. Prefer low
    # costs and lexicographic order on ties. Include empty allocation (abstention).
    best=(0,0,0)
    best_ids=()
    best_util=(0,)*len(scenario_ids)
    leaves=0
    pruned=0
    usage={}
    def walk(i,mask,cost,utility,ids):
        nonlocal best,best_ids,best_util,leaves,pruned
        if i==len(normal):
            leaves+=1
            score=(min(utility),sum(utility),-cost)
            if score>best or (score==best and ids<best_ids):
                best,best_ids,best_util=score,ids,utility
            return
        oid,crew,units,values,deps,eligible=normal[i]
        walk(i+1,mask,cost,utility,ids)
        prior=usage.get(crew,0)
        if not eligible or mask&deps!=deps or cost+units>budget or prior+units>crew_limits.get(crew,budget):
            pruned+=1
            return
        usage[crew]=prior+units
        walk(i+1,mask|(1<<i),cost+units,tuple(a+b for a,b in zip(utility,values)),ids+(oid,))
        usage[crew]=prior
    walk(0,0,0,(0,)*len(scenario_ids),())
    return {"selected":list(best_ids),"cost":-best[2],"worst_utility":best[0],
            "utility_by_scenario":dict(zip(scenario_ids,best_util)),"feasible_subsets":leaves,"pruned":pruned,
            "input_digest":digest({"options":options,"budget":budget,"scenario_ids":scenario_ids,"crew_limits":crew_limits}),
            "method":"exact-maximin-then-total-then-min-cost","execution":False}
