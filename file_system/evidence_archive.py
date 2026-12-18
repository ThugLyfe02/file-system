"""Bounded local sealed archive codec with exact replay verification.

Archive bytes contain sensitive tenant journal records. They are not encrypted
by this codec and must never be published by the HTTP API. No deletion,
database cutover or restoration of live authority is performed.
"""
import hashlib
import json
import sqlite3
import zlib

from .kernel import Kernel,canonical,digest,integer
from .policy import require,Invalid,Conflict,IntegrityError
from .projection import replay,TABLES
from .decision_trace import _cursor
from .restore import EVENT_COLUMNS,JOURNAL_COLUMNS,_copy

VERSION="projection-dictionary-archive-v1"
MAGIC=b"FSARCH1\x00"
MAX_RAW=16*1024*1024
MAX_COMPRESSED=16*1024*1024
MAX_EVENTS=16384
MAX_JOURNAL=32768


def _state_digest(state):
    return digest({table:[rows[key] for key in sorted(rows)] for table,rows in sorted(state.items())})


def _bounded(value):
    raw=canonical(value).encode("ascii")
    if len(raw)>MAX_RAW:
        raise Conflict("archive exceeds uncompressed bound")
    return raw


def _encode(events,journal,head):
    # Intern exact SQL JSON strings rather than reserializing them. Repeated
    # before/after images are represented by one dictionary entry.
    dictionary=[]
    indices={}
    def intern(text):
        if text is None:
            return None
        if text not in indices:
            indices[text]=len(dictionary)
            dictionary.append(text)
        return indices[text]
    encoded=[]
    for row in journal:
        encoded.append([row["event_seq"],row["ordinal"],row["table_name"],
                        intern(row["before_json"]),intern(row["after_json"])])
    raw=_bounded({"version":VERSION,"head":head,"events":[[r[c] for c in EVENT_COLUMNS[1:]] for r in events],
                  "journal":encoded,"dictionary":dictionary})
    compressed=zlib.compress(raw,level=9)
    if len(compressed)>MAX_COMPRESSED:
        raise Conflict("archive exceeds compressed bound")
    return MAGIC+compressed,raw,len(dictionary)


def _decompress(blob):
    if not isinstance(blob,bytes) or not blob.startswith(MAGIC) or len(blob)>MAX_COMPRESSED+len(MAGIC):
        raise Invalid("invalid archive format or size")
    decoder=zlib.decompressobj()
    try:
        raw=decoder.decompress(blob[len(MAGIC):],MAX_RAW+1)
    except zlib.error as exc:
        raise IntegrityError("archive decompression failed") from exc
    if len(raw)>MAX_RAW or decoder.unconsumed_tail:
        raise Conflict("archive expansion exceeds bound")
    if not decoder.eof or decoder.unused_data:
        raise IntegrityError("archive truncated or has trailing bytes")
    return raw


def _decode(blob,expected):
    raw=_decompress(blob)
    try:
        data=json.loads(raw)
        if canonical(data).encode("ascii")!=raw:
            raise IntegrityError("noncanonical archive")
    except (ValueError,UnicodeError,RecursionError,Invalid) as exc:
        raise IntegrityError("invalid archive JSON") from exc
    if (not isinstance(data,dict) or set(data)!={"version","head","events","journal","dictionary"}
            or data["version"]!=VERSION or data["head"]!=expected):
        raise IntegrityError("archive head or envelope mismatch")
    dictionary=data["dictionary"]
    if (not isinstance(dictionary,list) or len(dictionary)>2*MAX_JOURNAL or
        any(not isinstance(x,str) for x in dictionary) or len(set(dictionary))!=len(dictionary)):
        raise IntegrityError("invalid archive dictionary")
    used=set()
    sizes=[len(value.encode("utf-8")) for value in dictionary]
    expanded=0
    def resolve(i):
        nonlocal expanded
        if i is None:
            return None
        if type(i) is not int or not 0<=i<len(dictionary):
            raise IntegrityError("invalid archive dictionary reference")
        expanded+=sizes[i]
        if expanded>MAX_RAW:
            raise Conflict("archive dictionary expanded rows exceed bound")
        used.add(i)
        return dictionary[i]
    # Bind tenant externally, and refuse row-count and schema ambiguity.
    tenant=expected["tenant"]
    events=[]
    rows=data["events"]
    if not isinstance(rows,list) or len(rows)!=expected["seq"] or not 1<=len(rows)<=MAX_EVENTS:
        raise IntegrityError("invalid archive event population")
    for seq,row in enumerate(rows,1):
        if (not isinstance(row,list) or len(row)!=len(EVENT_COLUMNS)-1 or type(row[0]) is not int
                or row[0]!=seq or type(row[1]) is not int or any(not isinstance(v,str) for v in row[2:])):
            raise IntegrityError("invalid archive event row")
        events.append(dict(zip(EVENT_COLUMNS,[tenant,*row])))
    journal=[]
    rows=data["journal"]
    if not isinstance(rows,list) or len(rows)>MAX_JOURNAL:
        raise IntegrityError("invalid archive journal population")
    previous=(0,-1)
    for row in rows:
        if (not isinstance(row,list) or len(row)!=5 or type(row[0]) is not int or type(row[1]) is not int
                or not 1<=row[0]<=expected["seq"] or row[1]<0 or not isinstance(row[2],str) or row[2] not in TABLES):
            raise IntegrityError("invalid archive journal row")
        key=tuple(row[:2])
        if key<=previous:
            raise IntegrityError("archive journal ordering mismatch")
        previous=key
        journal.append(dict(zip(JOURNAL_COLUMNS,[tenant,*row[:3],resolve(row[3]),resolve(row[4])])))
    if used!=set(range(len(dictionary))):
        raise IntegrityError("archive dictionary contains unused data")
    return events,journal,len(raw)


def verify_archive(p,blob,*,expected_head):
    """Verify against an independently retained exact sealed head.

    A head supplied by an untrusted archive itself is not an independent
    anchor. Local callers must authenticate and pin it separately.
    """
    require(p,"admin")
    if (not isinstance(expected_head,dict) or set(expected_head)!={"tenant","seq","digest"}
            or expected_head["tenant"]!=p.tenant or not isinstance(expected_head["digest"],str)
            or len(expected_head["digest"])!=64):
        raise Invalid("tenant-matched expected sealed head required")
    integer(expected_head["seq"],1,MAX_EVENTS)
    events,journal,raw_size=_decode(blob,expected_head)
    # Ephemeral, inert SQLite database: only append log tables exist. No
    # operational kernel, worker identity, or external effect adapter is loaded.
    db=sqlite3.connect(":memory:")
    db.row_factory=sqlite3.Row
    try:
        db.executescript("""CREATE TABLE events(tenant TEXT,seq INTEGER,at_ns INTEGER,actor TEXT,
             kind TEXT,payload TEXT,prev_hash TEXT,digest TEXT,PRIMARY KEY(tenant,seq));
             CREATE TABLE projection_journal(tenant TEXT,event_seq INTEGER,ordinal INTEGER,table_name TEXT,
             before_json TEXT,after_json TEXT,PRIMARY KEY(tenant,event_seq,ordinal));
             CREATE TABLE projection_pending(id INTEGER);""")
        _copy(db,"events",EVENT_COLUMNS,events)
        _copy(db,"projection_journal",JOURNAL_COLUMNS,journal)
        actual=Kernel._verify_ledger(None,db,p.tenant)
        if actual!=expected_head or events[-1]["kind"]!="projection.commit":
            raise IntegrityError("archive ledger fails sealed head verification")
        state=replay(db,p.tenant)
        checksum=_state_digest(state)
    except (sqlite3.DatabaseError,KeyError,TypeError,ValueError,RecursionError) as exc:
        raise IntegrityError("archive replay failed") from exc
    finally:
        db.close()
    return {"head":actual,"state_digest":checksum,"event_count":len(events),"journal_count":len(journal),
            "archive_digest":hashlib.sha256(blob).hexdigest(),"raw_bytes":raw_size,
            "compressed_bytes":len(blob),"disposition":"verified_inert_archive","execution":False}


def pack(kernel,p,*,through=None):
    """Local-only archive bytes plus verified metrics; no filesystem writes."""
    require(p,"admin")
    with kernel.transaction(write=False) as db:
        cursor=_cursor(kernel,db,p,through)
        head={"tenant":p.tenant,"seq":cursor["seq"],"digest":cursor["digest"]}
        if head["seq"]>MAX_EVENTS:
            raise Conflict("archive event count exceeds complete analysis bound")
        state=replay(db,p.tenant,through=head["seq"])
        # Check SQL string sizes before materializing rows into Python.
        sizes=db.execute("""SELECT COALESCE(SUM(length(CAST(payload AS BLOB))),0) FROM events
                            WHERE tenant=? AND seq<=?""",(p.tenant,head["seq"])).fetchone()[0]
        journal_meta=db.execute("""SELECT COUNT(*),COALESCE(SUM(COALESCE(length(CAST(before_json AS BLOB)),0)
                         +COALESCE(length(CAST(after_json AS BLOB)),0)),0) FROM projection_journal
                         WHERE tenant=? AND event_seq<=?""",(p.tenant,head["seq"])).fetchone()
        if journal_meta[0]>MAX_JOURNAL or sizes+journal_meta[1]>MAX_RAW:
            raise Conflict("archive source exceeds complete analysis bound")
        events=[dict(r) for r in db.execute("SELECT * FROM events WHERE tenant=? AND seq<=? ORDER BY seq",
                                            (p.tenant,head["seq"]))]
        journal=[dict(r) for r in db.execute("SELECT * FROM projection_journal WHERE tenant=? AND event_seq<=? ORDER BY event_seq,ordinal",
                                             (p.tenant,head["seq"]))]
        original=_bounded({"events":events,"journal":journal})
        blob,raw,unique=_encode(events,journal,head)
        report=verify_archive(p,blob,expected_head=head)
        if report["state_digest"]!=_state_digest(state):
            raise IntegrityError("archive round-trip projection mismatch")
        return blob,{**report,"original_json_bytes":len(original),"dictionary_entries":unique,
                     "dictionary_json_bytes":len(raw),"plain_zlib_bytes":len(zlib.compress(original,9)),
                     "sensitive_unencrypted":True,"live_data_removed":False}


def measure(kernel,p,*,through=None):
    # No byte content crosses the HTTP response.
    _,report=pack(kernel,p,through=through)
    return report
