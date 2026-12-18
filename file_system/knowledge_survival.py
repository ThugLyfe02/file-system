"""Censor-aware empirical survival of exact trusted memory revisions.

An episode ends when the exact revision stops being the latest trusted revision
or reaches its own TTL. This is not a measurement of semantic truth or accuracy.
"""
import json
from collections import Counter, defaultdict
from fractions import Fraction

from .decision_trace import _cursor
from .kernel import digest
from .policy import require, authorize, canonical_path, Invalid, Conflict, IntegrityError
from .projection import replay

MAX_PATHS = 64
MAX_REVISIONS = 512
MAX_EPISODES = 4096


def survival_curve(episodes):
    """Kaplan-Meier with failures before censoring at tied durations."""
    times = defaultdict(Counter)
    for episode in episodes:
        times[episode["duration_ns"]]["censored" if episode["cause"] == "censored" else "failed"] += 1
    risk = len(episodes)
    survival = Fraction(1)
    median = None
    curve = []
    for duration, events in sorted(times.items()):
        failures = events["failed"]
        censored = events["censored"]
        if risk < failures + censored or risk <= 0:
            raise IntegrityError("inconsistent survival risk set")
        survival *= Fraction(risk - failures, risk)
        if median is None and survival <= Fraction(1, 2):
            median = duration
        curve.append({"duration_ns": duration, "at_risk": risk, "losses": failures,
                      "censored": censored, "survival": round(float(survival), 8)})
        risk -= failures + censored
    if risk:
        raise IntegrityError("risk set did not close")
    return {"episodes": len(episodes), "losses": sum(e["cause"] != "censored" for e in episodes),
            "median_ns": median, "curve": curve,
            "cause_counts": dict(Counter(e["cause"] for e in episodes))}


def _episodes(kernel, db, p, cursor, rows, path):
    if len(rows) > MAX_REVISIONS:
        raise Conflict("revision history exceeds complete analysis bound")
    events = db.execute(
        """SELECT seq,at_ns,payload FROM events WHERE tenant=? AND seq<=?
           AND kind IN ('memory.write','memory.promote') AND json_extract(payload,'$.path')=?
           ORDER BY seq LIMIT ?""",
        (p.tenant, cursor["seq"], path, MAX_REVISIONS + 1),
    ).fetchall()
    if len(rows) != len(events):
        raise IntegrityError("revision evidence count mismatch")
    starts = []
    for index, (row, event) in enumerate(zip(rows, events), 1):
        kernel._check_record(row)
        payload = json.loads(event["payload"])
        if (row["version"] != index or payload["version"] != index or
                payload["digest"] != row["digest"] or payload["state"] != row["state"]):
            raise IntegrityError("revision evidence mismatch")
        if (starts and starts[-1] > event["at_ns"]) or event["at_ns"] > cursor["at_ns"]:
            raise Conflict("non-monotonic revision clock")
        starts.append(event["at_ns"])
    episodes = []
    for index, row in enumerate(rows):
        if row["state"] != "trusted":
            continue
        start = starts[index]
        stop = cursor["at_ns"]
        cause = "censored"
        if index + 1 < len(rows):
            stop, cause = starts[index + 1], "superseded"
        expiry = row["expires_ns"]
        if expiry is not None and expiry <= stop:
            stop, cause = expiry, "expired"
        if stop < start:
            raise IntegrityError("trusted revision expired before inception")
        episodes.append({"version": row["version"], "revision_digest": row["digest"],
                         "duration_ns": stop - start, "cause": cause})
    return episodes


def inspect(kernel, p, *, paths, through=None):
    require(p, "admin", "reviewer", "orchestrator")
    if not isinstance(paths, list) or not 1 <= len(paths) <= MAX_PATHS or any(
            not isinstance(path, str) for path in paths) or len(set(paths)) != len(paths):
        raise Invalid("invalid distinct path set")
    for path in paths:
        canonical_path(path)
        authorize(p, path, "read")
    with kernel.transaction(write=False) as db:
        cursor = _cursor(kernel, db, p, through)
        state = replay(db, p.tenant, through=cursor["seq"])
        by_path = defaultdict(list)
        for row in state["memory"].values():
            if row["path"] in paths:
                by_path[row["path"]].append(row)
        pooled = []
        findings = []
        for path in sorted(paths):
            rows = sorted(by_path[path], key=lambda r: r["version"])
            episodes = _episodes(kernel, db, p, cursor, rows, path)
            pooled.extend(episodes)
            if len(pooled) > MAX_EPISODES:
                raise Conflict("episode count exceeds complete analysis bound")
            summary = survival_curve(episodes)
            current_age = next((e["duration_ns"] for e in episodes if e["cause"] == "censored"), None)
            due = (summary["losses"] >= 5 and summary["median_ns"] is not None and
                   current_age is not None and current_age >= summary["median_ns"])
            findings.append({"path": path, **summary, "current_age_ns": current_age,
                             "review_due": due, "episode_digest": digest(episodes),
                             "latest_state": rows[-1]["state"] if rows else "absent"})
        return {"cursor": cursor, "findings": findings, "pooled": survival_curve(pooled),
                "limitations": ["Exact latest trusted revision tenure, not semantic truth.",
                                "Own TTL and supersession only; dependency invalidation is separate.",
                                "Correlated revisions; pooled curve is descriptive, not calibrated.",
                                "Advisory review recommendations only."],
                "execution": False}
