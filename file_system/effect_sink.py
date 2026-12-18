"""Separate local idempotent effect target with authenticated terminal receipts.

The only effect is appending a digest to a private local database. The target
serializes apply and seal on one idempotency key. It never contacts a network.
"""
import hashlib
import hmac
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from .kernel import canonical,digest,integer
from .policy import identifier,Invalid,Conflict,IntegrityError

DOMAIN=b"filesys-effect-receipt-v1\0"

class EffectSink:
    def __init__(self,path,sink_id,key,*,clock):
        self.path=str(Path(path).resolve())
        self.id=identifier(sink_id)
        if not isinstance(key,bytes) or len(key)<32:
            raise Invalid("at least 32 random receipt-key bytes required")
        self.key=key
        self.key_id=hashlib.sha256(key).hexdigest()
        self.clock=clock
        with self._transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS identity(id TEXT PRIMARY KEY,key_id TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS receipts(
                tenant TEXT NOT NULL,effect_id TEXT NOT NULL,request_hash TEXT NOT NULL,
                receipt TEXT NOT NULL,PRIMARY KEY(tenant,effect_id))""")
            rows=db.execute("SELECT * FROM identity").fetchall()
            if not rows:
                if db.execute("SELECT 1 FROM receipts LIMIT 1").fetchone():
                    raise IntegrityError("sink identity missing")
                db.execute("INSERT INTO identity VALUES(?,?)",(self.id,self.key_id))
            elif len(rows)!=1 or (rows[0]["id"],rows[0]["key_id"])!=(self.id,self.key_id):
                raise IntegrityError("sink identity or key mismatch")

    @contextmanager
    def _transaction(self):
        db=sqlite3.connect(self.path,isolation_level=None,timeout=10)
        db.row_factory=sqlite3.Row
        try:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _mac(self,body):
        return hmac.new(self.key,DOMAIN+canonical(body).encode(),hashlib.sha256).hexdigest()

    def verify(self,receipt,tenant,effect_id,request_hash):
        if not isinstance(receipt,dict) or set(receipt)!={"body","mac"}:
            raise IntegrityError("malformed target receipt")
        body=receipt["body"]
        if not isinstance(body,dict) or set(body)!={"version","sink","key_id","tenant","effect_id","request_hash","state","at_ns"}:
            raise IntegrityError("malformed target receipt body")
        if (body["version"],body["sink"],body["key_id"],body["tenant"],body["effect_id"],body["request_hash"])!=(1,self.id,self.key_id,tenant,effect_id,request_hash):
            raise IntegrityError("receipt binding mismatch")
        if body["state"] not in {"applied","sealed"} or type(body["at_ns"]) is not int or body["at_ns"]<0:
            raise IntegrityError("receipt disposition invalid")
        if not isinstance(receipt["mac"],str) or not hmac.compare_digest(receipt["mac"],self._mac(body)):
            raise IntegrityError("receipt authentication failed")
        return body

    def _terminal(self,tenant,effect_id,request_hash,*,mode,deadline=None):
        identifier(tenant)
        identifier(effect_id)
        if not isinstance(request_hash,str) or len(request_hash)!=64:
            raise Invalid("invalid request hash")
        try:
            bytes.fromhex(request_hash)
        except ValueError as exc:
            raise Invalid("invalid request hash") from exc
        with self._transaction() as db:
            row=db.execute("SELECT * FROM receipts WHERE tenant=? AND effect_id=?",(tenant,effect_id)).fetchone()
            if row:
                if row["request_hash"]!=request_hash:
                    raise Conflict("target idempotency key bound to another request")
                receipt=json.loads(row["receipt"])
                self.verify(receipt,tenant,effect_id,request_hash)
                return receipt
            now=self.clock()
            if mode=="apply":
                integer(deadline,1,2**63-1)
                # Expiry is checked on the target, not merely by the sender.
                state="applied" if now<deadline else "sealed"
            else:
                state="sealed"
            body={"version":1,"sink":self.id,"key_id":self.key_id,"tenant":tenant,"effect_id":effect_id,
                  "request_hash":request_hash,"state":state,"at_ns":now}
            receipt={"body":body,"mac":self._mac(body)}
            db.execute("INSERT INTO receipts VALUES(?,?,?,?)",(tenant,effect_id,request_hash,canonical(receipt)))
            return receipt

    def apply(self,tenant,effect_id,request_hash,*,deadline):
        return self._terminal(tenant,effect_id,request_hash,mode="apply",deadline=deadline)

    def seal(self,tenant,effect_id,request_hash):
        """Atomic tombstone or already-applied receipt; absence is never a no-effect proof."""
        return self._terminal(tenant,effect_id,request_hash,mode="seal")

    def lookup(self,tenant,effect_id,request_hash):
        with self._transaction() as db:
            row=db.execute("SELECT * FROM receipts WHERE tenant=? AND effect_id=?",(tenant,effect_id)).fetchone()
            if not row:
                return None
            if row["request_hash"]!=request_hash:
                raise Conflict("target request mismatch")
            receipt=json.loads(row["receipt"])
            self.verify(receipt,tenant,effect_id,request_hash)
            return receipt
