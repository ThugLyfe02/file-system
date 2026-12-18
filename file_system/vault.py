"""Tenant-keyed encrypted artifact store, attached to the governed logical namespace.

Object identifiers are HMACs, not global plaintext hashes. Each key version has a
separate dedup namespace. Keys remain outside the database and journal.
"""
from dataclasses import dataclass
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
from .kernel import canonical,bounded_text,integer
from .policy import identifier,canonical_path,authorize,require,Denied,Invalid,Conflict,IntegrityError

MAX_OBJECT=64*1024
DEFAULT_QUOTA=32*1024*1024

def b64(data):
    return base64.b64encode(data).decode("ascii")

def decode(value,limit):
    if not isinstance(value,str) or len(value)>4*((limit+2)//3):
        raise Invalid("invalid or oversized artifact encoding")
    try:
        raw=base64.b64decode(value,validate=True)
    except (ValueError,UnicodeError) as exc:
        raise Invalid("invalid artifact encoding") from exc
    if len(raw)>limit:
        raise Invalid("artifact exceeds size limit")
    return raw

@dataclass(frozen=True)
class TenantKeys:
    active:str
    keys:dict

class KeyRing:
    """Operator-supplied key configuration. Old versions remain readable."""
    def __init__(self,mapping):
        self._keys={}
        if not isinstance(mapping,dict) or not mapping:
            raise Invalid("key ring must contain tenant keys")
        for tenant,config in mapping.items():
            identifier(tenant)
            if not isinstance(config,TenantKeys):
                raise Invalid("invalid tenant key config")
            identifier(config.active)
            if not isinstance(config.keys,dict) or config.active not in config.keys:
                raise Invalid("active tenant key unavailable")
            copied={}
            for key_id,key in config.keys.items():
                identifier(key_id)
                if not isinstance(key,bytes) or len(key)!=32:
                    raise Invalid("keys must be 32 random bytes")
                copied[key_id]=key
            self._keys[tenant]=TenantKeys(config.active,copied)

    @classmethod
    def load(cls,path):
        # Refuse group/world-readable key material on POSIX.
        file=Path(path)
        if os.name=="posix" and file.stat().st_mode & 0o077:
            raise Invalid("key configuration must be private")
        config=json.loads(file.read_text())
        return cls({tenant:TenantKeys(value["active"],{k:decode(v,32) for k,v in value["keys"].items()})
                    for tenant,value in config.items()})

    def active(self,tenant):
        if tenant not in self._keys:
            raise Denied("artifact key not provisioned")
        return self._keys[tenant].active

    def derive(self,tenant,key_id,purpose):
        try:
            master=self._keys[tenant].keys[key_id]
        except KeyError as exc:
            raise Denied("artifact key not provisioned") from exc
        return hmac.new(master,canonical(["artifact-v1",tenant,key_id,purpose]).encode(),hashlib.sha256).digest()

class Vault:
    def __init__(self,kernel,keys,*,quota_bytes=DEFAULT_QUOTA):
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        except ImportError as exc:
            raise Invalid("artifact vault requires the crypto extra") from exc
        self.AESGCM=AESGCM
        self.kernel=kernel
        self.keys=keys
        self.quota=integer(quota_bytes,MAX_OBJECT,2**40)

    def object_id(self,tenant,key_id,data):
        return hmac.new(self.keys.derive(tenant,key_id,"content-id"),data,hashlib.sha256).hexdigest()

    def aad(self,tenant,key_id,oid,size):
        return canonical(["artifact-v1",tenant,key_id,oid,size]).encode()

    def encrypt(self,tenant,key_id,oid,data):
        nonce=os.urandom(12)
        aes=self.AESGCM(self.keys.derive(tenant,key_id,"encryption"))
        return b64(nonce),b64(aes.encrypt(nonce,data,self.aad(tenant,key_id,oid,len(data))))

    def decrypt(self,row):
        from cryptography.exceptions import InvalidTag
        tenant,key_id,oid,size=(row[x] for x in ("tenant","key_id","object_id","size_bytes"))
        try:
            nonce=decode(row["nonce"],12)
            ciphertext=decode(row["ciphertext"],MAX_OBJECT+16)
            aes=self.AESGCM(self.keys.derive(tenant,key_id,"encryption"))
            data=aes.decrypt(nonce,ciphertext,self.aad(tenant,key_id,oid,size))
        except (InvalidTag,ValueError) as exc:
            raise IntegrityError("artifact authentication failed") from exc
        if len(data)!=size or not hmac.compare_digest(oid,self.object_id(tenant,key_id,data)):
            raise IntegrityError("artifact identity mismatch")
        return data

    def latest(self,db,p,path,version=None):
        if version is None:
            return db.execute("SELECT * FROM object_refs WHERE tenant=? AND path=? ORDER BY version DESC LIMIT 1",
                              (p.tenant,path)).fetchone()
        return db.execute("SELECT * FROM object_refs WHERE tenant=? AND path=? AND version=?",
                          (p.tenant,path,version)).fetchone()

    def blob(self,db,tenant,key_id,oid):
        return db.execute("SELECT * FROM object_blobs WHERE tenant=? AND key_id=? AND object_id=?",
                          (tenant,key_id,oid)).fetchone()

    def put(self,p,path,content_b64,*,source,media_type="application/octet-stream",expected_version=0,ttl_seconds=None):
        path=canonical_path(path)
        authorize(p,path,"write")
        source=bounded_text(source,512)
        media_type=bounded_text(media_type,128)
        if any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/+-._" for c in media_type):
            raise Invalid("invalid media type")
        integer(expected_version,0,2**31-1)
        if ttl_seconds is not None:
            integer(ttl_seconds,1,31_536_000)
        if path.startswith("/platform/") and ttl_seconds is not None:
            raise Invalid("platform artifacts cannot expire")
        data=decode(content_b64,MAX_OBJECT)
        if not data:
            raise Invalid("empty artifact")
        key_id=self.keys.active(p.tenant)
        oid=self.object_id(p.tenant,key_id,data)
        expires=None if ttl_seconds is None else self.kernel.clock()+ttl_seconds*10**9
        with self.kernel.transaction() as db:
            from .manifest import scope
            scope(self.kernel,db,p,"write",path)
            old=self.latest(db,p,path)
            if (old["version"] if old else 0)!=expected_version:
                raise Conflict("artifact version mismatch")
            ref_count=db.execute("SELECT COUNT(*) FROM object_refs WHERE tenant=?",(p.tenant,)).fetchone()[0]
            if ref_count>=10000:
                raise Denied("artifact reference limit exceeded")
            existing=self.blob(db,p.tenant,key_id,oid)
            if existing is not None:
                if not hmac.compare_digest(self.decrypt(existing),data):
                    raise IntegrityError("artifact dedup identity mismatch")
            else:
                consumed=db.execute("SELECT COALESCE(SUM(size_bytes),0) FROM object_blobs WHERE tenant=?",
                                    (p.tenant,)).fetchone()[0]
                if consumed+len(data)>self.quota:
                    raise Denied("artifact quota exceeded")
                nonce,ciphertext=self.encrypt(p.tenant,key_id,oid,data)
                db.execute("INSERT INTO object_blobs VALUES(?,?,?,?,?,?)",
                           (p.tenant,key_id,oid,len(data),nonce,ciphertext))
            version=expected_version+1
            db.execute("INSERT INTO object_refs VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (p.tenant,path,version,key_id,oid,"quarantined",p.subject,media_type,source,expires))
            self.kernel._event(db,p,"artifact.write",{"path":path,"version":version,"key_id":key_id,
                                                      "object_id":oid,"size":len(data)})
        return {"path":path,"version":version,"state":"quarantined","size_bytes":len(data),"object_id":oid}

    def promote(self,p,path,*,expected_version,reason):
        path=canonical_path(path)
        authorize(p,path,"promote")
        integer(expected_version,1,2**31-1)
        bounded_text(reason,512)
        with self.kernel.transaction() as db:
            old=self.latest(db,p,path)
            if not old or old["version"]!=expected_version or old["state"]!="quarantined":
                raise Conflict("no matching quarantined artifact")
            if old["author"]==p.subject:
                raise Denied("independent approval required")
            if old["expires_ns"] is not None and old["expires_ns"]<=self.kernel.clock():
                raise Conflict("expired artifact")
            blob=self.blob(db,p.tenant,old["key_id"],old["object_id"])
            if blob is None:
                raise IntegrityError("artifact blob missing")
            self.decrypt(blob)
            version=expected_version+1
            db.execute("INSERT INTO object_refs VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (p.tenant,path,version,old["key_id"],old["object_id"],"trusted",p.subject,
                        old["media_type"],old["source"],old["expires_ns"]))
            self.kernel._event(db,p,"artifact.promote",{"path":path,"version":version,"object_id":old["object_id"],"reason":reason})
        return {"path":path,"version":version,"state":"trusted"}

    def read(self,p,path,*,version=None,review=False):
        path=canonical_path(path)
        authorize(p,path,"read")
        if type(review) is not bool:
            raise Invalid("review flag must be boolean")
        if review:
            require(p,"admin","reviewer")
        if version is not None:
            integer(version,1,2**31-1)
        with self.kernel.transaction(write=False) as db:
            from .manifest import scope
            scope(self.kernel,db,p,"read",path)
            ref=self.latest(db,p,path,version)
            if not ref or (ref["state"]!="trusted" and not review) or (
                ref["expires_ns"] is not None and ref["expires_ns"]<=self.kernel.clock()):
                raise Denied("artifact unavailable")
            blob=self.blob(db,p.tenant,ref["key_id"],ref["object_id"])
            if blob is None:
                raise IntegrityError("artifact blob missing")
            content=self.decrypt(blob)
            return {"path":path,"version":ref["version"],"media_type":ref["media_type"],
                    "source":ref["source"],"object_id":ref["object_id"],"key_id":ref["key_id"],
                    "size_bytes":len(content),"content_b64":b64(content)}

    def metrics(self,p):
        require(p,"admin","reviewer")
        with self.kernel.transaction(write=False) as db:
            objects=db.execute("SELECT COUNT(*) AS n,COALESCE(SUM(size_bytes),0) AS size FROM object_blobs WHERE tenant=?",
                               (p.tenant,)).fetchone()
            refs=db.execute("SELECT COUNT(*) FROM object_refs WHERE tenant=?",(p.tenant,)).fetchone()[0]
            return {"objects":objects["n"],"unique_plaintext_bytes":objects["size"],"reference_versions":refs,"quota_bytes":self.quota}
