"""Offline Ed25519 checkpoint signing via OpenSSL 3.

The private signing key is never loaded by the HTTP API. Trust in a witness
requires an independently pinned public key and an external checkpoint store.
"""
import base64
import hashlib
import subprocess
import tempfile
from pathlib import Path
from .kernel import canonical,integer
from .policy import Invalid,IntegrityError,require

DOMAIN=b"file-system/checkpoint/v1\x00"

def run_openssl(args):
    try:
        result=subprocess.run(["openssl",*args],capture_output=True,timeout=10,check=False)
    except (OSError,subprocess.TimeoutExpired) as exc:
        raise Invalid("OpenSSL unavailable or timed out") from exc
    if result.returncode:
        raise IntegrityError("OpenSSL operation failed")
    return result.stdout

def public_fingerprint(public_key):
    der=run_openssl(["pkey","-pubin","-in",str(public_key),"-outform","DER"])
    # DER SubjectPublicKeyInfo for Ed25519 is the fixed OID/length prefix plus 32 public bytes.
    if len(der)!=44 or der[:12]!=bytes.fromhex("302a300506032b6570032100"):
        raise Invalid("only Ed25519 witness keys supported")
    return hashlib.sha256(der).hexdigest()

def sign(kernel,p,*,private_key,public_key):
    require(p,"admin","reviewer")
    head=kernel.verify(p)
    data={"scheme":"ed25519-v1","key_id":public_fingerprint(public_key),**head}
    with tempfile.TemporaryDirectory() as folder:
        file=Path(folder)/"message"
        sig=Path(folder)/"signature"
        file.write_bytes(DOMAIN+canonical(data).encode())
        run_openssl(["pkeyutl","-sign","-rawin","-inkey",str(private_key),"-in",str(file),"-out",str(sig)])
        signature=sig.read_bytes()
    result=data|{"signature":base64.b64encode(signature).decode()}
    verify_signature(result,public_key)
    return result

def verify_signature(checkpoint,public_key):
    if not isinstance(checkpoint,dict) or set(checkpoint)!={"scheme","key_id","tenant","seq","digest","signature"}:
        raise Invalid("invalid witness checkpoint")
    data={k:v for k,v in checkpoint.items() if k!="signature"}
    if checkpoint["scheme"]!="ed25519-v1" or checkpoint["key_id"]!=public_fingerprint(public_key):
        raise IntegrityError("witness key mismatch")
    integer(checkpoint["seq"],0,2**63-1)
    if not isinstance(checkpoint["digest"],str) or len(checkpoint["digest"])!=64:
        raise Invalid("invalid checkpoint digest")
    if not isinstance(checkpoint["signature"],str) or len(checkpoint["signature"])!=88:
        raise Invalid("invalid signature length")
    try:
        signature=base64.b64decode(checkpoint["signature"],validate=True)
    except ValueError as exc:
        raise Invalid("invalid signature encoding") from exc
    if len(signature)!=64:
        raise Invalid("invalid Ed25519 signature")
    with tempfile.TemporaryDirectory() as folder:
        file=Path(folder)/"message"
        sig=Path(folder)/"signature"
        file.write_bytes(DOMAIN+canonical(data).encode())
        sig.write_bytes(signature)
        run_openssl(["pkeyutl","-verify","-rawin","-pubin","-inkey",str(public_key),"-in",str(file),"-sigfile",str(sig)])
    return data

def verify_prefix(kernel,p,checkpoint,*,public_key):
    require(p,"admin","reviewer")
    witness=verify_signature(checkpoint,public_key)
    if witness["tenant"]!=p.tenant:
        raise IntegrityError("witness tenant mismatch")
    kernel.verify(p)
    with kernel.transaction(write=False) as db:
        head=kernel._verify_ledger(db,p.tenant)
        row=db.execute("SELECT digest FROM events WHERE tenant=? AND seq=?",(p.tenant,witness["seq"])).fetchone()
        actual="0"*64 if witness["seq"]==0 else row["digest"] if row else None
        if actual!=witness["digest"] or witness["seq"]>head["seq"]:
            raise IntegrityError("witnessed prefix missing or changed")
    return head
