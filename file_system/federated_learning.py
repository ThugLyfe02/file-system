"""Offline signed aggregate RSI outcome exchange; no raw task or identity transfer."""
import base64
import hashlib
import json
from .kernel import canonical,digest,integer,bounded_text
from .policy import require,identifier,Denied,Conflict,Invalid,IntegrityError,CREWS
from .rsi import _observe,_spec,LIVE

DOMAIN=b"file-system/aggregate-rsi/v1\0"
METRICS=("quality","reliability","governance","efficiency")

def _summary(kernel,db,p,row):
    observations=_observe(kernel,db,p,row)
    spec=_spec(row)
    if observations["reviewed"]<3:
        raise Conflict("at least three reviewed outcomes required for aggregate sharing")
    # No task identifiers, source data, worker names, individual ratings or speculative results.
    return {"generation":row["generation"],"crew":row["crew"],"policy":spec["candidate"],
            "state":row["state"],"reviewed":observations["reviewed"],"exposures":observations["canary_claims"]+observations["promoted_claims"],
            "means":{k:round(observations["means"][k],2) for k in METRICS},
            "baseline_means":{k:round(spec["baseline"]["means"][k],2) for k in METRICS},
            "fault_count":len(observations["faults"]),"observation_digest":digest(observations)}

def _validate(summary):
    if not isinstance(summary,dict) or set(summary)!={"generation","crew","policy","state","reviewed","exposures","means","baseline_means","fault_count","observation_digest"}:
        raise Invalid("invalid aggregate summary")
    integer(summary["generation"],1,2**31-1)
    if summary["crew"] not in CREWS or summary["policy"]!="density" or summary["state"] not in {"completed","rolled_back"}:
        raise Invalid("invalid rollout aggregate")
    integer(summary["exposures"],3,112)
    integer(summary["reviewed"],3,summary["exposures"])
    integer(summary["fault_count"],0,1000)
    for key in ("means","baseline_means"):
        if not isinstance(summary[key],dict) or set(summary[key])!=set(METRICS):
            raise Invalid("missing aggregate metric")
        for value in summary[key].values():
            if type(value) not in {int,float} or not 0<=value<=100:
                raise Invalid("metric out of range")
    checksum=summary["observation_digest"]
    if not isinstance(checksum,str) or len(checksum)!=64:
        raise Invalid("invalid observation digest")
    try:
        bytes.fromhex(checksum)
    except ValueError as exc:
        raise Invalid("invalid observation digest") from exc

class LearningExchange:
    def __init__(self,kernel):
        self.kernel=kernel

    def export(self,p,rollout_id,bundle_id,recipient,*,private_key,ttl_seconds=3600):
        require(p,"admin")
        for identity in (rollout_id,bundle_id,recipient):
            identifier(identity)
        integer(ttl_seconds,1,86400)
        if recipient==p.tenant or not isinstance(private_key,bytes) or len(private_key)!=32:
            raise Invalid("distinct recipient and 32-byte signing seed required")
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        with self.kernel.transaction() as db:
            row=db.execute("SELECT * FROM rsi_rollouts WHERE tenant=? AND rollout_id=?",(p.tenant,rollout_id)).fetchone()
            if not row or row["state"] not in {"completed","rolled_back"}:
                raise Conflict("terminal rollout required")
            if db.execute("SELECT 1 FROM learning_bundles WHERE tenant=? AND bundle_id=? AND direction='export'",(p.tenant,bundle_id)).fetchone():
                raise Conflict("bundle id already used")
            summary=_summary(self.kernel,db,p,row)
            _validate(summary)
            now=self.kernel.clock()
            payload={"version":1,"issuer":p.tenant,"recipient":recipient,"bundle_id":bundle_id,"issued_ns":now,
                     "expires_ns":now+ttl_seconds*10**9,"summary":summary}
            signed=Ed25519PrivateKey.from_private_bytes(private_key).sign(DOMAIN+canonical(payload).encode())
            bundle={"payload":payload,"signature":base64.b64encode(signed).decode()}
            checksum=digest(bundle)
            db.execute("INSERT INTO learning_bundles VALUES(?,?,?,?,?,?,'exported',?,NULL)",(p.tenant,bundle_id,"export",recipient,canonical(payload),checksum,p.subject))
            self.kernel._event(db,p,"learning.export",{"bundle_id":bundle_id,"recipient":recipient,"digest":checksum})
        return bundle

    def import_bundle(self,p,bundle,*,pinned_peers):
        require(p,"admin")
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        from cryptography.exceptions import InvalidSignature
        if not isinstance(bundle,dict) or set(bundle)!={"payload","signature"}:
            raise Invalid("invalid learning bundle")
        bounded_text(canonical(bundle),12000)
        payload=bundle["payload"]
        if not isinstance(payload,dict) or set(payload)!={"version","issuer","recipient","bundle_id","issued_ns","expires_ns","summary"}:
            raise Invalid("invalid learning payload")
        if payload["version"]!=1 or payload["recipient"]!=p.tenant:
            raise Denied("incorrect recipient")
        issuer=identifier(payload["issuer"])
        bundle_id=identifier(payload["bundle_id"])
        if issuer==p.tenant or issuer not in pinned_peers:
            raise Denied("untrusted peer")
        pub=pinned_peers[issuer]
        if not isinstance(pub,bytes) or len(pub)!=32:
            raise Invalid("invalid pinned key")
        try:
            sig=base64.b64decode(bundle["signature"],validate=True)
            Ed25519PublicKey.from_public_bytes(pub).verify(sig,DOMAIN+canonical(payload).encode())
        except (ValueError,TypeError,InvalidSignature) as exc:
            raise IntegrityError("learning signature mismatch") from exc
        now=self.kernel.clock()
        issued=integer(payload["issued_ns"],0,2**63-1)
        expiry=integer(payload["expires_ns"],issued+1,2**63-1)
        if not issued<=now<expiry or expiry-issued>86400*10**9:
            raise Denied("learning bundle expired")
        _validate(payload["summary"])
        checksum=digest(bundle)
        with self.kernel.transaction() as db:
            if db.execute("SELECT 1 FROM learning_bundles WHERE tenant=? AND bundle_id=? AND direction='import'",(p.tenant,bundle_id)).fetchone():
                raise Conflict("learning bundle replay")
            # Store the signature as well, so local reviewers can reverify offline.
            db.execute("INSERT INTO learning_bundles VALUES(?,?,?,?,?,?,'quarantined',?,NULL)",
                       (p.tenant,bundle_id,"import",issuer,canonical(bundle),checksum,p.subject))
            self.kernel._event(db,p,"learning.import",{"bundle_id":bundle_id,"issuer":issuer,"digest":checksum})
        return {"bundle_id":bundle_id,"digest":checksum,"state":"quarantined"}

    def review(self,p,bundle_id,*,bundle_hash,approve,reason):
        require(p,"admin","reviewer")
        identifier(bundle_id)
        bounded_text(reason,1024)
        if type(approve) is not bool:
            raise Invalid("boolean decision required")
        with self.kernel.transaction() as db:
            row=db.execute("SELECT * FROM learning_bundles WHERE tenant=? AND bundle_id=? AND direction='import'",(p.tenant,bundle_id)).fetchone()
            if not row or row["state"]!="quarantined" or row["bundle_hash"]!=bundle_hash:
                raise Conflict("learning review mismatch")
            if row["author"]==p.subject:
                raise Denied("independent learning review required")
            bundle=json.loads(row["content"])
            if digest(bundle)!=bundle_hash:
                raise IntegrityError("learning digest mismatch")
            if approve and bundle["payload"]["expires_ns"]<=self.kernel.clock():
                raise Conflict("learning bundle expired")
            state="reviewed" if approve else "rejected"
            db.execute("UPDATE learning_bundles SET state=?,reviewer=? WHERE tenant=? AND bundle_id=? AND direction='import'",
                       (state,p.subject,p.tenant,bundle_id))
            self.kernel._event(db,p,"learning.review",{"bundle_id":bundle_id,"digest":bundle_hash,"state":state,"reason":reason})
        return {"state":state,"local_authority_changed":False}
