"""Short-lived signed single-use operation capabilities; keys never sent to workers."""
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
from .kernel import canonical,digest,bounded_text,integer
from .policy import require,identifier,Principal,Denied,Conflict,Invalid
from .manifest import scope
from .workflow import active_lease

DOMAIN=b"filesys-capability-v1\0"

def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

def decode(text,limit):
    if not isinstance(text,str) or len(text)>limit or not text:
        raise Invalid("invalid capability encoding")
    try:
        data=base64.b64decode(text+"="*(-len(text)%4),altchars=b"-_",validate=True)
    except (ValueError,UnicodeError) as exc:
        raise Invalid("invalid capability encoding") from exc
    if encode(data)!=text:
        raise Invalid("noncanonical capability encoding")
    return data

class CapabilityBroker:
    """Signed request digest, subject/tenant/call/task fence binding and atomic consumption."""
    def __init__(self,kernel,key,*,services=frozenset({"checksum-governed"})):
        if not isinstance(key,bytes) or len(key)<32:
            raise Invalid("at least 32 random signing-key bytes required")
        self.kernel=kernel
        self._key=key
        self.services=frozenset(services)
        for service in self.services:
            identifier(service)

    @classmethod
    def load(cls,kernel,path):
        file=Path(path)
        if os.name=="posix" and file.stat().st_mode&0o077:
            raise Invalid("capability key must be private")
        return cls(kernel,file.read_bytes())

    def _sign(self,claims):
        body=canonical(claims).encode()
        mac=hmac.new(self._key,DOMAIN+body,hashlib.sha256).digest()
        return encode(body)+"."+encode(mac)

    def _parse(self,token):
        if not isinstance(token,str) or len(token)>4096 or token.count(".")!=1:
            raise Denied("invalid capability")
        body,signature=token.split(".")
        try:
            data=decode(body,3800)
            signature=decode(signature,100)
            expected=hmac.new(self._key,DOMAIN+data,hashlib.sha256).digest()
            if not hmac.compare_digest(signature,expected):
                raise Denied("capability signature invalid")
            claims=json.loads(data)
            if canonical(claims).encode()!=data:
                raise Denied("capability is noncanonical")
        except (ValueError,TypeError,UnicodeError) as exc:
            raise Denied("invalid capability") from exc
        return claims

    def issue(self,p,grant_id,subject,service,call_id,task_id,fence,payload,*,ttl_seconds=60):
        require(p,"admin","reviewer")
        for item in (grant_id,subject,service,call_id,task_id):
            identifier(item)
        integer(fence,1,2**31-1)
        integer(ttl_seconds,1,300)
        bounded_text(canonical(payload),32000)
        if service not in self.services or p.subject==subject:
            raise Denied("capability issuance denied")
        with self.kernel.transaction() as db:
            task=db.execute("SELECT * FROM tasks WHERE tenant=? AND task_id=?",(p.tenant,task_id)).fetchone()
            if not task:
                raise Denied("task unavailable")
            agent=Principal(p.tenant,subject,"agent",task["crew"])
            active_lease(self.kernel,db,agent,task_id,fence)
            scope(self.kernel,db,agent,"service",service)
            expiry=min(task["lease_ns"],self.kernel.clock()+ttl_seconds*10**9)
            if db.execute("SELECT 1 FROM capability_grants WHERE tenant=? AND grant_id=?",(p.tenant,grant_id)).fetchone():
                raise Conflict("grant id already used")
            claims={"version":1,"tenant":p.tenant,"subject":subject,"crew":task["crew"],"grant_id":grant_id,
                    "service":service,"call_id":call_id,"task_id":task_id,"fence":fence,
                    "request_hash":digest(payload),"expires_ns":expiry}
            token=self._sign(claims)
            token_hash=hashlib.sha256(token.encode()).hexdigest()
            db.execute("INSERT INTO capability_grants VALUES(?,?,?,?,?,'issued')",
                       (p.tenant,grant_id,subject,canonical(claims),token_hash))
            self.kernel._event(db,p,"capability.issue",{"grant_id":grant_id,"claims_digest":digest(claims),"subject":subject})
        return {"capability":token,"grant_id":grant_id,"expires_ns":expiry}

    def consume(self,db,p,token,*,service,call_id,task_id,fence,request_hash):
        claims=self._parse(token)
        for key,value in {"version":1,"tenant":p.tenant,"subject":p.subject,"crew":p.crew,"service":service,
                          "call_id":call_id,"task_id":task_id,"fence":fence,"request_hash":request_hash}.items():
            if not isinstance(claims,dict) or claims.get(key)!=value:
                raise Denied("capability binding mismatch")
        if type(claims.get("expires_ns")) is not int or claims["expires_ns"]<=self.kernel.clock():
            raise Denied("capability expired")
        grant_id=identifier(claims.get("grant_id"))
        row=db.execute("SELECT * FROM capability_grants WHERE tenant=? AND grant_id=?",(p.tenant,grant_id)).fetchone()
        if not row or row["state"]!="issued" or row["subject"]!=p.subject or row["claims"]!=canonical(claims) or not hmac.compare_digest(row["token_hash"],hashlib.sha256(token.encode()).hexdigest()):
            raise Denied("capability unavailable")
        active_lease(self.kernel,db,p,task_id,fence)
        db.execute("UPDATE capability_grants SET state='consumed' WHERE tenant=? AND grant_id=?",(p.tenant,grant_id))
        self.kernel._event(db,p,"capability.consume",{"grant_id":grant_id,"call_id":call_id})

    def revoke(self,p,grant_id):
        require(p,"admin","reviewer")
        identifier(grant_id)
        with self.kernel.transaction() as db:
            row=db.execute("SELECT state FROM capability_grants WHERE tenant=? AND grant_id=?",(p.tenant,grant_id)).fetchone()
            if not row or row["state"]!="issued":
                raise Conflict("capability not revocable")
            db.execute("UPDATE capability_grants SET state='revoked' WHERE tenant=? AND grant_id=?",(p.tenant,grant_id))
            self.kernel._event(db,p,"capability.revoke",{"grant_id":grant_id})
        return {"grant_id":grant_id,"state":"revoked"}
