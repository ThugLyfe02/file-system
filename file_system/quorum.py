"""Offline multi-witness ledger certificates with durable anti-equivocation.

The trusted operator pins a roster and threshold. Individual witness stores
are separate local commit domains; deployment on independent hosts is external.
"""
import base64
import json
from pathlib import Path
import sqlite3

from .kernel import canonical,digest,integer
from .policy import identifier,require,Invalid,Conflict,IntegrityError

DOMAIN=b"filesys-quorum-v1\0"
ZERO="0"*64

def _crypto():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey,Ed25519PublicKey
    from cryptography.hazmat.primitives import serialization
    from cryptography.exceptions import InvalidSignature
    return Ed25519PrivateKey,Ed25519PublicKey,serialization,InvalidSignature

def public_key(seed):
    if not isinstance(seed,bytes) or len(seed)!=32:
        raise Invalid("32-byte witness seed required")
    private,_,serialization,_=_crypto()
    return private.from_private_bytes(seed).public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)

def _hex(value):
    if not isinstance(value,str) or len(value)!=64:
        raise Invalid("invalid digest")
    try:
        raw=bytes.fromhex(value)
    except ValueError as exc:
        raise Invalid("invalid digest") from exc
    if raw.hex()!=value:
        raise Invalid("noncanonical digest")
    return value

class Roster:
    """Intersection constraint: two valid certificates share > f signers."""
    def __init__(self,keys,threshold,faults):
        if not isinstance(keys,dict) or not 3<=len(keys)<=15:
            raise Invalid("three to fifteen independently provisioned keys required")
        integer(faults,0,(len(keys)-1)//3)
        integer(threshold,1,len(keys))
        if 2*threshold<=len(keys)+faults or threshold>len(keys)-faults:
            raise Invalid("threshold lacks honest intersection or tolerated-fault availability")
        if any(not isinstance(key,bytes) or len(key)!=32 for key in keys.values()):
            raise Invalid("invalid pinned Ed25519 public key")
        if len(set(keys.values()))!=len(keys):
            raise Invalid("duplicate witness key")
        self.keys={identifier(name):key for name,key in keys.items()}
        self.threshold=threshold
        self.faults=faults
        self.id=digest({"threshold":threshold,"faults":faults,
                        "keys":{name:key.hex() for name,key in self.keys.items()}})

    def descriptor(self):
        return {"id":self.id,"threshold":self.threshold,"faults":self.faults,
                "keys":{name:key.hex() for name,key in self.keys.items()}}

def _head(value):
    if not isinstance(value,dict) or set(value)!={"tenant","seq","digest"}:
        raise Invalid("invalid checkpoint head")
    identifier(value["tenant"])
    integer(value["seq"],0,2**63-1)
    _hex(value["digest"])
    if (value["seq"]==0)!=(value["digest"]==ZERO):
        raise Invalid("invalid genesis head")
    return value

def _verify_vote(roster,vote):
    if not isinstance(vote,dict) or set(vote)!={"body","signature"}:
        raise Invalid("invalid witness vote")
    body=vote["body"]
    if not isinstance(body,dict) or set(body)!={"version","roster","witness","head","previous"}:
        raise Invalid("invalid witness vote body")
    if body["version"]!=1 or body["roster"]!=roster.id or body["witness"] not in roster.keys:
        raise IntegrityError("vote identity or roster mismatch")
    head=_head(body["head"])
    previous=_head(body["previous"])
    if head["tenant"]!=previous["tenant"] or previous["seq"]>head["seq"]:
        raise IntegrityError("invalid witness predecessor")
    if previous["seq"]==head["seq"] and previous!=head:
        raise IntegrityError("equivocating vote")
    if not isinstance(vote["signature"],str) or len(vote["signature"])!=88:
        raise Invalid("invalid signature encoding")
    _,public,_,bad_signature=_crypto()
    try:
        signature=base64.b64decode(vote["signature"],validate=True)
        public.from_public_bytes(roster.keys[body["witness"]]).verify(signature,DOMAIN+canonical(body).encode())
    except (ValueError,bad_signature) as exc:
        raise IntegrityError("witness signature mismatch") from exc
    return body

def certificate(roster,votes):
    if not isinstance(votes,list) or not roster.threshold<=len(votes)<=len(roster.keys):
        raise Invalid("insufficient or excessive witness votes")
    names=set()
    head=None
    for vote in votes:
        body=_verify_vote(roster,vote)
        if body["witness"] in names:
            raise Conflict("duplicate witness vote")
        names.add(body["witness"])
        if head is None:
            head=body["head"]
        if head!=body["head"]:
            raise Conflict("votes do not certify identical history")
    ordered=sorted(votes,key=lambda v:v["body"]["witness"])
    return {"version":1,"roster":roster.id,"head":head,"votes":ordered}

def verify_certificate(roster,bundle):
    if not isinstance(bundle,dict) or set(bundle)!={"version","roster","head","votes"}:
        raise Invalid("invalid quorum certificate")
    expected=certificate(roster,bundle["votes"])
    if expected!=bundle:
        raise IntegrityError("certificate envelope mismatch")
    return bundle["head"]

def compare_certificates(roster,first,second):
    a=verify_certificate(roster,first); b=verify_certificate(roster,second)
    if a["tenant"]!=b["tenant"]:
        raise Conflict("different tenant histories")
    if a==b:
        return {"relation":"identical","equivocators":[]}
    if a["seq"]!=b["seq"]:
        return {"relation":"different_height_requires_prefix_proof","equivocators":[]}
    witnesses={v["body"]["witness"] for v in first["votes"]}&{v["body"]["witness"] for v in second["votes"]}
    return {"relation":"conflicting_same_height","equivocators":sorted(witnesses)}

class Witness:
    """Persist each signed high-water mark before releasing the vote."""
    def __init__(self,path,roster,name,seed):
        self.path=Path(path).resolve()
        self.roster=roster
        self.name=identifier(name)
        if name not in roster.keys or public_key(seed)!=roster.keys[name]:
            raise IntegrityError("private witness key does not match pinned roster")
        private,_,_,_=_crypto()
        self.key=private.from_private_bytes(seed)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS identity(name TEXT PRIMARY KEY,roster TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS marks(tenant TEXT PRIMARY KEY,seq INTEGER NOT NULL,
                          digest TEXT NOT NULL,vote TEXT NOT NULL)""")
            identity=db.execute("SELECT * FROM identity").fetchall()
            if not identity:
                if db.execute("SELECT 1 FROM marks LIMIT 1").fetchone():
                    raise IntegrityError("witness identity missing")
                db.execute("INSERT INTO identity VALUES(?,?)",(self.name,self.roster.id))
            elif len(identity)!=1 or tuple(identity[0])!=(self.name,self.roster.id):
                raise IntegrityError("witness store identity mismatch")
            db.commit()

    def _connect(self):
        # sqlite connection context does not close automatically; the custom
        # connection class explicitly closes after commit or rollback.
        class Closing(sqlite3.Connection):
            def __exit__(self,*exc):
                try:
                    return super().__exit__(*exc)
                finally:
                    self.close()
        db=sqlite3.connect(self.path,isolation_level=None,timeout=10,factory=Closing)
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA synchronous=FULL")
        return db

    def vote(self,kernel,p):
        require(p,"admin","reviewer")
        if Path(kernel.database).resolve()==self.path or self.path.samefile(kernel.database):
            raise Invalid("independent witness database required")
        from .projection import verify
        with kernel.transaction(write=False) as source:
            current=kernel._verify_ledger(source,p.tenant)
            verify(source,p.tenant)
            with self._connect() as db:
                db.execute("BEGIN IMMEDIATE")
                identity=db.execute("SELECT * FROM identity").fetchall()
                if len(identity)!=1 or tuple(identity[0])!=(self.name,self.roster.id):
                    raise IntegrityError("witness store identity changed")
                mark=db.execute("SELECT * FROM marks WHERE tenant=?",(p.tenant,)).fetchone()
                previous={"tenant":p.tenant,"seq":0,"digest":ZERO}
                if mark:
                    old=json.loads(mark["vote"])
                    body=_verify_vote(self.roster,old)
                    previous={"tenant":p.tenant,"seq":mark["seq"],"digest":mark["digest"]}
                    if body["head"]!=previous or body["witness"]!=self.name:
                        raise IntegrityError("witness high-water mismatch")
                    if current["seq"]<previous["seq"]:
                        raise Conflict("witness refuses history rollback")
                    if current==previous:
                        return old
                    recorded=source.execute("SELECT digest FROM events WHERE tenant=? AND seq=?",
                                           (p.tenant,previous["seq"])).fetchone()
                    actual=ZERO if previous["seq"]==0 else recorded["digest"] if recorded else None
                    if actual!=previous["digest"]:
                        raise Conflict("witness refuses nonextending history")
                body={"version":1,"roster":self.roster.id,"witness":self.name,"head":current,"previous":previous}
                vote={"body":body,"signature":base64.b64encode(self.key.sign(DOMAIN+canonical(body).encode())).decode()}
                db.execute("""INSERT INTO marks VALUES(?,?,?,?) ON CONFLICT(tenant) DO UPDATE SET
                          seq=excluded.seq,digest=excluded.digest,vote=excluded.vote""",
                           (p.tenant,current["seq"],current["digest"],canonical(vote)))
                db.commit()
                return vote
