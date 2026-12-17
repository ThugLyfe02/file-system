"""Offline, witnessed rebuild into a new quarantined database.

Never restore a live kernel or use a historical fork to dispatch effects.
The caller must fence existing workers before any operational cutover.
"""
import hashlib
import hmac
import os
from pathlib import Path
import sqlite3
import tempfile
from .kernel import Kernel,canonical,digest,integer
from .policy import require,Invalid,IntegrityError,Conflict
from .projection import TABLES,replay,install

EVENT_COLUMNS=("tenant","seq","at_ns","actor","kind","payload","prev_hash","digest")
JOURNAL_COLUMNS=("tenant","event_seq","ordinal","table_name","before_json","after_json")

def _copy(db,table,columns,rows):
    sql=f"INSERT INTO {table} ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})"
    db.executemany(sql,([row[c] for c in columns] for row in rows))

def rebuild(source,destination,p,*,checkpoint,key):
    require(p,"admin")
    source=Path(source).resolve(strict=True)
    destination=Path(destination).absolute()
    if destination.exists() or destination.is_symlink():
        raise Conflict("destination must not exist")
    if not isinstance(key,bytes) or len(key)<32:
        raise Invalid("external witness key required")
    if not isinstance(checkpoint,dict) or set(checkpoint)!={"tenant","seq","digest","mac"}:
        raise Invalid("complete witness checkpoint required")
    head={k:checkpoint[k] for k in ("tenant","seq","digest")}
    integer(head["seq"],1,2**63-1)
    mac=hmac.new(key,canonical(head).encode(),hashlib.sha256).hexdigest()
    if head["tenant"]!=p.tenant or not isinstance(checkpoint["mac"],str) or not hmac.compare_digest(mac,checkpoint["mac"]):
        raise IntegrityError("witness authentication failed")
    return _rebuild_verified(source,destination,p,head)

def rebuild_quorum(source,destination,p,*,certificate,roster):
    """Reconstruct only the exact head certified by an independently pinned roster."""
    require(p,"admin")
    from .quorum import verify_certificate
    head=verify_certificate(roster,certificate)
    if head["tenant"]!=p.tenant or not head["seq"]:
        raise IntegrityError("nonempty tenant-matched certificate required")
    return _rebuild_verified(Path(source).resolve(strict=True),Path(destination).absolute(),p,head)

def _rebuild_verified(source,destination,p,head):
    if destination.exists() or destination.is_symlink():
        raise Conflict("destination must not exist")
    # Open source read-only: never initialize schema, alter triggers or repair in place.
    db=sqlite3.connect(source.as_uri()+"?mode=ro",uri=True,isolation_level=None)
    db.row_factory=sqlite3.Row
    try:
        db.execute("BEGIN")
        actual=Kernel._verify_ledger(None,db,p.tenant)
        if actual!=head:
            raise IntegrityError("exact latest witnessed head required")
        # Unsealed changes in the damaged materialized store are deliberately ignored.
        # Replay itself refuses pending entries; only sealed history is recoverable.
        state=replay(db,p.tenant)
        events=db.execute("SELECT * FROM events WHERE tenant=? ORDER BY seq",(p.tenant,)).fetchall()
        journal=db.execute("SELECT * FROM projection_journal WHERE tenant=? ORDER BY event_seq,ordinal",(p.tenant,)).fetchall()
    finally:
        db.close()
    with tempfile.TemporaryDirectory(prefix=".fs-rebuild-",dir=destination.parent) as folder:
        staging=Path(folder)/"quarantine.db"
        restored=Kernel(staging)
        with restored.connection() as target:
            target.execute("BEGIN IMMEDIATE")
            try:
                for table in TABLES:
                    for op in ("INSERT","UPDATE","DELETE"):
                        target.execute(f"DROP TRIGGER journal_{table}_{op}")
                _copy(target,"events",EVENT_COLUMNS,events)
                _copy(target,"projection_journal",JOURNAL_COLUMNS,journal)
                for table,columns in TABLES.items():
                    _copy(target,table,columns,state[table].values())
                if target.execute("PRAGMA foreign_key_check").fetchone():
                    raise IntegrityError("restored foreign key violation")
                target.commit()
            except BaseException:
                target.rollback()
                raise
            install(target)
        report=restored.verify(p)
        if report!=head:
            raise IntegrityError("restored head differs from witnessed head")
        with restored.connection() as target:
            if target.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
                raise IntegrityError("restored database integrity check failed")
            if target.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]!=0:
                raise IntegrityError("restored WAL remains busy")
            target.execute("PRAGMA journal_mode=DELETE")
        os.chmod(staging,0o600)
        with staging.open("rb") as handle:
            os.fsync(handle.fileno())
        # Atomic no-replace publication on the same filesystem.
        try:
            os.link(staging,destination)
        except FileExistsError as exc:
            raise Conflict("destination concurrently created") from exc
        fd=os.open(destination.parent,os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    counts={table:len(rows) for table,rows in state.items()}
    return {"head":head,"rows":counts,"verification":report,"state_digest":digest({table:[rows[k] for k in sorted(rows)] for table,rows in state.items()}),
            "disposition":"quarantine_only","requires_external_effect_reconciliation":bool(counts["effect_outbox"])}
