"""Offline verified backup and restore drill.

The database-wide copy is a host-operator capability, not a tenant-facing API.
Backups contain all tenants and raw memory; protect with filesystem/encryption
controls. No production database or existing backup is ever overwritten.
"""
import os
from pathlib import Path
import sqlite3
import tempfile
from .kernel import Kernel,Principal,digest
from .policy import Invalid,IntegrityError

def validate_database(path):
    kernel=Kernel(path)
    with kernel.connection() as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
            raise IntegrityError("SQLite integrity check failed")
        tenants=[row[0] for row in db.execute("SELECT DISTINCT tenant FROM events ORDER BY tenant")]
        # Detect tenant projections without any evidence as well.
        from .projection import TABLES,pending_empty
        pending_empty(db)
        for table in TABLES:
            for row in db.execute(f"SELECT DISTINCT tenant FROM {table}"):
                if row[0] not in tenants:
                    raise IntegrityError("tenant projection without ledger")
    return {tenant:kernel.verify(Principal(tenant,"offline-verifier","admin")) for tenant in tenants}

def backup(source,destination):
    src=Path(source).resolve()
    dest=Path(destination).resolve()
    if not src.is_file() or src==dest or dest.exists() or not dest.parent.is_dir():
        raise Invalid("source must exist; destination must be new")
    fd,temporary=tempfile.mkstemp(prefix=".verified-backup-",dir=dest.parent)
    os.close(fd)
    tmp=Path(temporary)
    try:
        source_db=sqlite3.connect(src.as_uri()+"?mode=ro",uri=True)
        try:
            copy_db=sqlite3.connect(tmp)
            try:
                source_db.backup(copy_db)
            finally:
                copy_db.close()
        finally:
            source_db.close()
        heads=validate_database(tmp)
        # All verification connections are closed; stabilize in rollback journal mode.
        db=sqlite3.connect(tmp,isolation_level=None)
        try:
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            db.execute("PRAGMA journal_mode=DELETE")
        finally:
            db.close()
        with tmp.open("rb") as stream:
            os.fsync(stream.fileno())
        # Atomic no-overwrite publication in the same directory.
        os.link(tmp,dest)
        if os.name=="posix":
            directory=os.open(dest.parent,os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        return {"tenants":len(heads),"heads":heads,"head_digest":digest(heads)}
    finally:
        tmp.unlink(missing_ok=True)
        for suffix in ("-wal","-shm"):
            Path(str(tmp)+suffix).unlink(missing_ok=True)
