"""Offline consent-bound, signed evidence exchange between sovereign tenants.

No network transport, discovery, remote credentials or implicit trust transfer.
The destination imports into quarantine under an explicit administrator.
"""
import base64
import json
from .kernel import canonical,digest,bounded_text,integer
from .policy import require,identifier,canonical_path,authorize,Denied,Invalid,Conflict,IntegrityError

DOMAIN=b"file-system/federation/v1\0"
MAX_BUNDLE=90000

def b64(value):
    return base64.b64encode(value).decode("ascii")

def raw(value,size):
    if not isinstance(value,str) or len(value)!=4*((size+2)//3):
        raise Invalid("invalid signature encoding")
    try:
        result=base64.b64decode(value,validate=True)
    except ValueError as exc:
        raise Invalid("invalid signature encoding") from exc
    if len(result)!=size:
        raise Invalid("invalid signature size")
    return result

def sign_bytes(key,payload):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    if not isinstance(key,bytes) or len(key)!=32:
        raise Invalid("private Ed25519 seed required")
    return b64(Ed25519PrivateKey.from_private_bytes(key).sign(DOMAIN+canonical(payload).encode()))

def verify_bytes(key,payload,signature):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.exceptions import InvalidSignature
    if not isinstance(key,bytes) or len(key)!=32:
        raise Invalid("pinned Ed25519 public key required")
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(raw(signature,64),DOMAIN+canonical(payload).encode())
    except InvalidSignature as exc:
        raise IntegrityError("federation signature mismatch") from exc

class Federation:
    def __init__(self,kernel):
        self.kernel=kernel

    def export(self,p,bundle_id,target_tenant,paths,*,purpose,ttl_seconds,private_key):
        require(p,"admin")
        identifier(bundle_id)
        identifier(target_tenant)
        bounded_text(purpose,512)
        integer(ttl_seconds,1,86400)
        if p.tenant==target_tenant:
            raise Invalid("federation requires a distinct target tenant")
        if not isinstance(paths,list) or not 1<=len(paths)<=8 or any(not isinstance(x,str) for x in paths) or len(set(paths))!=len(paths):
            raise Invalid("1..8 unique source paths required")
        with self.kernel.transaction() as db:
            if db.execute("SELECT 1 FROM federation_bundles WHERE tenant=? AND bundle_id=? AND direction='export'",
                          (p.tenant,bundle_id)).fetchone():
                raise Conflict("export id already used")
            records=[]
            now=self.kernel.clock()
            expiry=now+ttl_seconds*10**9
            for path in paths:
                canonical_path(path)
                # No automatic redistribution of imported or consolidated cross-scope material.
                if not path.startswith("/company/shared/") or path.startswith(("/company/shared/federated/","/company/shared/consolidated/")):
                    raise Denied("only directly shared company evidence may be exported")
                authorize(p,path,"read")
                row=self.kernel._latest(db,p,path)
                if not row or row["state"]!="trusted" or (row["expires_ns"] is not None and row["expires_ns"]<=now):
                    raise Conflict("source unavailable")
                from .freshness import current
                if not current(self.kernel,db,p,row):
                    raise Conflict("source lineage stale")
                if row["expires_ns"] is not None:
                    expiry=min(expiry,row["expires_ns"])
                records.append({"path":path,"version":row["version"],"digest":row["digest"],
                                "body":row["body"],"source":row["source"],"expires_ns":row["expires_ns"]})
            payload={"version":1,"bundle_id":bundle_id,"issuer":p.tenant,"recipient":target_tenant,
                     "purpose":purpose,"issued_ns":now,"expires_ns":expiry,"records":records}
            bounded_text(canonical(payload),MAX_BUNDLE)
            bundle={"payload":payload,"signature":sign_bytes(private_key,payload)}
            checksum=digest(bundle)
            db.execute("INSERT INTO federation_bundles VALUES(?,?,?,?,?,?)",
                       (p.tenant,bundle_id,"export",target_tenant,checksum,now))
            self.kernel._event(db,p,"federation.export",{"bundle_id":bundle_id,"recipient":target_tenant,"digest":checksum})
        return bundle

    def import_bundle(self,p,bundle,*,pinned_peers):
        require(p,"admin")
        if not isinstance(bundle,dict) or set(bundle)!={"payload","signature"}:
            raise Invalid("invalid federation envelope")
        bounded_text(canonical(bundle),MAX_BUNDLE+1000)
        payload=bundle["payload"]
        if not isinstance(payload,dict) or set(payload)!={"version","bundle_id","issuer","recipient","purpose","issued_ns","expires_ns","records"}:
            raise Invalid("invalid federation payload")
        if payload["version"]!=1 or payload["recipient"]!=p.tenant:
            raise Denied("bundle recipient mismatch")
        issuer=identifier(payload["issuer"])
        bundle_id=identifier(payload["bundle_id"])
        if issuer==p.tenant or issuer not in pinned_peers:
            raise Denied("untrusted federation issuer")
        verify_bytes(pinned_peers[issuer],payload,bundle["signature"])
        bounded_text(payload["purpose"],512)
        issued=integer(payload["issued_ns"],0,2**63-1)
        expiry=integer(payload["expires_ns"],issued+1,2**63-1)
        now=self.kernel.clock()
        if not issued<=now<expiry or expiry-issued>86400*10**9:
            raise Denied("bundle expired or invalid validity window")
        records=payload["records"]
        if not isinstance(records,list) or not 1<=len(records)<=8:
            raise Invalid("invalid record count")
        checksum=digest(bundle)
        with self.kernel.transaction() as db:
            if db.execute("SELECT 1 FROM federation_bundles WHERE tenant=? AND bundle_id=? AND direction='import'",
                          (p.tenant,bundle_id)).fetchone():
                raise Conflict("bundle already imported")
            output=[]
            for i,entry in enumerate(records,1):
                if not isinstance(entry,dict) or set(entry)!={"path","version","digest","body","source","expires_ns"}:
                    raise Invalid("invalid federation record")
                path=canonical_path(entry["path"])
                if not path.startswith("/company/shared/") or path.startswith(("/company/shared/federated/","/company/shared/consolidated/")):
                    raise Denied("non-shareable record")
                integer(entry["version"],1,2**31-1)
                if not isinstance(entry["digest"],str) or len(entry["digest"])!=64:
                    raise Invalid("invalid source digest")
                body=bounded_text(entry["body"])
                bounded_text(entry["source"],512)
                if entry["expires_ns"] is not None and integer(entry["expires_ns"],0,2**63-1)<expiry:
                    raise Invalid("bundle extends source expiration")
                dest=f"/company/shared/federated/{issuer}/{bundle_id}/{i}"
                if self.kernel._latest(db,p,dest):
                    raise Conflict("destination exists")
                # Body is maintained verbatim; provenance is explicit and recipient approval is required.
                source=f"federation:{issuer}:{bundle_id}:{entry['digest']}"
                output.append(self.kernel._insert_memory(db,p,dest,body,source,"quarantined",1,expiry,"memory.write"))
            db.execute("INSERT INTO federation_bundles VALUES(?,?,?,?,?,?)",
                       (p.tenant,bundle_id,"import",issuer,checksum,now))
            self.kernel._event(db,p,"federation.import",{"bundle_id":bundle_id,"issuer":issuer,"digest":checksum})
        return {"bundle_id":bundle_id,"state":"quarantined","records":output}
