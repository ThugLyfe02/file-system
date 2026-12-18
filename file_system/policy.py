"""Fail-closed, operation-specific access policy. Scores never grant permissions."""
from dataclasses import dataclass
import re

class Denied(Exception):
    pass

class Invalid(ValueError):
    pass

class Conflict(Exception):
    pass

class IntegrityError(Exception):
    pass

ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}\Z")
SEGMENT = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}\Z")
ROLES = frozenset({"admin", "reviewer", "orchestrator", "agent", "reader"})
CREWS = frozenset({"coordinate", "communicate", "operate", "analyze", "oversight"})
ZONES = frozenset({"platform", "audit", "company", "personal", "customers", "team", "monitoring"})

def identifier(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise Invalid("invalid identifier")
    return value

def canonical_path(path):
    if not isinstance(path, str) or not path.startswith("/") or len(path) > 512:
        raise Invalid("invalid absolute logical path")
    parts = path[1:].split("/")
    if len(parts) < 2 or parts[0] not in ZONES or any(not SEGMENT.fullmatch(s) for s in parts):
        raise Invalid("invalid path segments")
    return "/" + "/".join(parts)

@dataclass(frozen=True)
class Principal:
    """Trusted identity supplied by authentication middleware, never request JSON."""
    tenant: str
    subject: str
    role: str
    crew: str = "operate"

    def __post_init__(self):
        identifier(self.tenant)
        identifier(self.subject)
        if self.role not in ROLES or self.crew not in CREWS:
            raise Invalid("invalid principal role or crew")

def require(p, *roles):
    if p.role not in roles:
        raise Denied("operation not permitted")

def authorize(p, path, action):
    parts = canonical_path(path)[1:].split("/")
    zone, owner = parts[:2]
    if action not in {"read", "write", "promote"}:
        raise Denied("unknown operation")
    if zone == "audit":
        raise Denied("use audit interface")
    if zone == "personal":
        if p.role != "admin" or owner != p.subject:
            raise Denied("personal namespace")
    elif zone == "team":
        if owner != p.subject and p.role != "admin":
            raise Denied("team namespace")
    elif zone == "customers":
        if owner != p.tenant:
            raise Denied("tenant namespace")
    elif zone == "company":
        if p.role not in {"admin", "reviewer", "orchestrator"} and owner not in {p.crew, "shared"}:
            raise Denied("crew namespace")
        if action == "write" and owner == "shared" and p.role not in {"admin", "reviewer"}:
            raise Denied("shared knowledge requires review")
    if action == "read":
        return
    if action == "promote":
        require(p, "reviewer", "admin")
    elif zone == "platform":
        require(p, "admin")
    else:
        require(p, "admin", "reviewer", "orchestrator", "agent")

def trust_score(metrics, critical=False):
    weights = {"quality": 30, "reliability": 20, "efficiency": 20,
               "governance": 15, "collaboration": 15}
    if not isinstance(metrics, dict) or set(metrics) != set(weights):
        raise Invalid("five trust dimensions required")
    for v in metrics.values():
        if type(v) is not int or not 0 <= v <= 100:
            raise Invalid("trust metrics must be integers from 0 to 100")
    score = 0 if critical or metrics["governance"] < 70 else sum(weights[k]*metrics[k] for k in weights)/100
    level = 5 if score >= 92 else 4 if score >= 85 else 3 if score >= 78 else 2 if score >= 60 else 1
    return score, level
