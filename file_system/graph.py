"""Evidence-backed typed graph exploration over independently approved facts."""
from collections import defaultdict,deque
import json
from .knowledge import FACT_KIND,fact_record
from .kernel import bounded_text,integer,canonical,digest
from .hybrid import visible

def edges_from(rows,at_ns):
    groups=defaultdict(dict)
    for row in rows:
        try:
            fact=json.loads(row["body"])
            if not isinstance(fact,dict) or fact.get("kind")!=FACT_KIND:
                continue
            validated=fact_record(fact["subject"],fact["predicate"],fact["value"],
                                 valid_from_ns=fact["valid_from_ns"],valid_until_ns=fact["valid_until_ns"])
            if canonical(fact)!=validated:
                continue
            if at_ns<fact["valid_from_ns"] or (fact["valid_until_ns"] is not None and at_ns>=fact["valid_until_ns"]):
                continue
        except (ValueError,TypeError,KeyError):
            continue
        group=groups[(fact["subject"],fact["predicate"])]
        value=fact["value"]
        alternative=group.setdefault(digest(value),{"value":value,"evidence":[]})
        alternative["evidence"].append({"path":row["path"],"version":row["version"],"digest":row["digest"],"source":row["source"]})
    return groups

def explore(kernel,p,subject,*,max_depth=2,max_edges=50):
    bounded_text(subject,256)
    integer(max_depth,0,5)
    integer(max_edges,1,200)
    with kernel.transaction(write=False) as db:
        groups=edges_from(visible(kernel,db,p),kernel.clock())
    by_subject=defaultdict(list)
    for (start,predicate),values in groups.items():
        by_subject[start].append((predicate,list(values.values())))
    queue=deque([(subject,0)])
    seen={subject}
    edges=[]
    conflicts=[]
    truncated=False
    while queue:
        start,depth=queue.popleft()
        if depth>=max_depth:
            continue
        for predicate,alternatives in sorted(by_subject[start],key=lambda pair:pair[0]):
            if len(edges)+len(conflicts)>=max_edges:
                truncated=True
                break
            if len(alternatives)!=1:
                conflicts.append({"subject":start,"predicate":predicate,"alternatives":alternatives})
                continue
            value=alternatives[0]["value"]
            edge={"subject":start,"predicate":predicate,"value":value,"evidence":alternatives[0]["evidence"],"depth":depth+1}
            edges.append(edge)
            # Explicit typed reference, never treat arbitrary string as entity relation.
            if isinstance(value,dict) and set(value)=={"entity_ref"} and isinstance(value["entity_ref"],str):
                target=value["entity_ref"]
                if target not in seen and 0<len(target)<=256:
                    seen.add(target)
                    queue.append((target,depth+1))
        if truncated:
            break
    return {"root":subject,"edges":edges,"conflicts":conflicts,"visited":sorted(seen),"truncated":truncated}
