"""Offline, pinned-key attestation of a specific sealed decision trace."""
import base64
import hashlib
from .kernel import canonical,digest
from .policy import require,Invalid,IntegrityError
from .decision_trace import explain_task

DOMAIN=b"file-system/decision-attestation/v1\0"

def _public_bytes(key):
    from cryptography.hazmat.primitives import serialization
    return key.public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)

def sign(kernel,p,task_id,*,private_key,through=None,max_nodes=128):
    require(p,"admin","reviewer")
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    if not isinstance(private_key,bytes) or len(private_key)!=32:
        raise Invalid("32-byte private seed required")
    trace=explain_task(kernel,p,task_id,through=through,max_nodes=max_nodes)
    if trace["truncated"]:
        raise Invalid("cannot attest incomplete decision trace")
    key=Ed25519PrivateKey.from_private_bytes(private_key)
    body={"scheme":"decision-ed25519-v1","key_id":hashlib.sha256(_public_bytes(key.public_key())).hexdigest(),
          "tenant":p.tenant,"task_id":task_id,"cursor":trace["cursor"],"trace_digest":digest(trace),"max_nodes":max_nodes}
    return {"payload":body,"signature":base64.b64encode(key.sign(DOMAIN+canonical(body).encode())).decode()}

def verify(kernel,p,bundle,*,public_key):
    require(p,"admin","reviewer")
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.exceptions import InvalidSignature
    if not isinstance(public_key,bytes) or len(public_key)!=32 or not isinstance(bundle,dict) or set(bundle)!={"payload","signature"}:
        raise Invalid("invalid attestation envelope")
    body=bundle["payload"]
    if not isinstance(body,dict) or set(body)!={"scheme","key_id","tenant","task_id","cursor","trace_digest","max_nodes"}:
        raise Invalid("invalid attestation payload")
    if body["tenant"]!=p.tenant or body["scheme"]!="decision-ed25519-v1" or body["key_id"]!=hashlib.sha256(public_key).hexdigest():
        raise IntegrityError("attestation identity mismatch")
    try:
        signature=base64.b64decode(bundle["signature"],validate=True)
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature,DOMAIN+canonical(body).encode())
    except (ValueError,TypeError,InvalidSignature) as exc:
        raise IntegrityError("attestation signature mismatch") from exc
    trace=explain_task(kernel,p,body["task_id"],through=body["cursor"]["seq"],max_nodes=body["max_nodes"])
    if trace["truncated"] or trace["cursor"]!=body["cursor"] or digest(trace)!=body["trace_digest"]:
        raise IntegrityError("attested decision differs from recorded history")
    return {"verified":True,"cursor":trace["cursor"],"trace_digest":body["trace_digest"]}
