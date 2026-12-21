"""Pipeline guardian: keeps recordings flowing (docs/PIPELINE_GUARDIAN.md, harness/skills/pipeline_guardian.md).

Every 15 minutes (and at once when a provider refuses a request) it checks, in plain code:
  - upload gaps: a phone that usually uploads went quiet (or every phone at once);
  - the review backlog: stuck (nothing finishes) or growing faster than it is worked off;
  - failed transcriptions: a burst of new failures, grouped by error;
  - providers: a refused key (401/403/402) or a quota / rate limit (429, daily quota used up);
  - phones whose recordings are often cut short (> 30% too_short over 3 days).
Each finding is an incident (table guardian_incidents) with its evidence, likely cause (code templates; no model),
the action taken and a status. One alert email per incident (app/mailer.alert), a reminder at most daily.

What it may do by itself (skill file): retry a failed recording (at most 2 guardian retries per recording),
pause / resume the review backlog (a runtime setting the review loop honours, besides RECORDINGS_PAUSE), alert the
admins. Switching provider or model and re-processing more than 50 recordings are NEVER executed here: they are
written to guardian_proposals (status waiting_approval) and named in the alert.

Off unless GUARDIAN_ENABLED=1. No network calls of its own (mail goes through the mailer).

    python -m app.guardian check          # one run now, against DATA_DIR's database (prints the incidents)
    python -m app.guardian incidents
"""
import hashlib
import json
import logging
import math
import os
import re
import statistics
import threading
import time
from datetime import datetime, timedelta

from . import db

log = logging.getLogger("eko.guardian")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL_FILE = os.path.join(ROOT, "harness", "skills", "pipeline_guardian.md")


def _env_f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


INTERVAL_S = _env_f("GUARDIAN_INTERVAL_S", 900)                    # one check every 15 min
WORK_HOURS = os.environ.get("GUARDIAN_WORK_HOURS", "10:00-19:00")   # RMs' calling hours (RECORDINGS_TZ)
# Days whose calling hours count for upload gaps (0 = Monday). Saturdays are lighter and irregular, so by default a
# quiet Saturday is not counted: a phone that dies on Saturday is reported on Monday.
WORK_DAYS = {int(d) for d in os.environ.get("GUARDIAN_WORK_DAYS", "0,1,2,3,4").split(",") if d.strip().isdigit()}
GAP_MIN_H = _env_f("GUARDIAN_GAP_HOURS", 4)               # a phone quiet this many working hours (at least)...
GAP_LONGEST_X = 1.5                                       # ...or 1.5x its longest gap in the last 10 working days
GAP_HISTORY_DAYS = 10                                     # working days looked back to call a phone "usually uploads"
GAP_MIN_ACTIVE_DAYS = 5                                   # it uploaded on at least this many of them...
GAP_MIN_PER_DAY = 3                                       # ...with at least this many uploads on a typical day
STUCK_MIN = 3                                             # recordings waiting...
STUCK_AGE_S = 3600                                        # ...the oldest for an hour, with nothing finished in an hour
GROW_MIN = int(_env_f("GUARDIAN_BACKLOG_MIN", 30))        # a backlog this big that grew by half in 2 h
FAILED_BURST = int(_env_f("GUARDIAN_FAILED_BURST", 3))    # new failures in one hour
SHORT_SHARE = _env_f("GUARDIAN_SHORT_SHARE", 0.30)        # share of cut-short recordings per phone...
SHORT_MIN = 10                                            # ...out of at least this many uploads...
SHORT_WINDOW_S = 72 * 3600                                # ...in the last 3 days
RATE_429_MIN = 5                                          # 429s from one provider in an hour = rate-limited
ERROR_WINDOW_S = 3600
RETRY_MAX = 2                                             # guardian retries per recording
RETRY_AFTER_S = 1800                                      # a failure is retried 30 min after it was first seen
REPROCESS_LIMIT = 50                                      # more at once needs an admin's approval
RESOLVE_AFTER_S = 1800                                    # an incident closes after 30 min without the finding
REMIND_S = 86400                                          # at most one reminder a day per open incident
PROBE_AFTER_S = 2 * 3600                                  # a guardian pause for a refused key is lifted to test it
GATED = ("switch_provider_or_model", "reprocess_more_than_50")

SCHEMA = """
CREATE TABLE IF NOT EXISTS guardian_incidents (     -- one per problem found (app/guardian.py)
    id INTEGER PRIMARY KEY, kind TEXT, scope TEXT, key TEXT, status TEXT,   -- status: open | resolved
    opened_at REAL, last_seen_at REAL, closed_at REAL, evidence_json TEXT, cause_code TEXT, cause TEXT,
    actions_json TEXT, skill_version TEXT, agent_version TEXT, alerted_at REAL, reminded_at REAL, alert_sent INTEGER
);
CREATE INDEX IF NOT EXISTS guardian_incidents_key ON guardian_incidents(key, status);
CREATE TABLE IF NOT EXISTS guardian_proposals (     -- gated actions, never executed by the guardian
    id INTEGER PRIMARY KEY, incident_id INTEGER, action TEXT, params_json TEXT, reason TEXT,
    status TEXT, created_at REAL, decided_at REAL, decided_by TEXT
);
CREATE TABLE IF NOT EXISTS guardian_settings (      -- runtime settings (the review pause)
    key TEXT PRIMARY KEY, value TEXT, updated_at REAL, updated_by TEXT
);
CREATE TABLE IF NOT EXISTS guardian_retries (       -- guardian retries per recording (at most RETRY_MAX)
    recording_id INTEGER PRIMARY KEY, n INTEGER, last_at REAL
);
CREATE TABLE IF NOT EXISTS guardian_failures (      -- failures as first seen (a recording's row has no failed-at time)
    recording_id INTEGER PRIMARY KEY, first_seen_at REAL, category TEXT, error TEXT
);
CREATE TABLE IF NOT EXISTS guardian_provider_errors (   -- errors reported by the recordings pipeline
    id INTEGER PRIMARY KEY, at REAL, provider TEXT, status INTEGER, category TEXT, recording_id INTEGER, message TEXT
);
CREATE TABLE IF NOT EXISTS guardian_snapshots (     -- backlog size per run (to see it grow)
    at REAL PRIMARY KEY, new_total INTEGER
);
CREATE TABLE IF NOT EXISTS guardian_runs (
    id INTEGER PRIMARY KEY, at REAL, findings INTEGER, opened INTEGER, resolved INTEGER, retried INTEGER,
    took_ms INTEGER, error TEXT
);
"""
_schema_for: str | None = None
_schema_lock = threading.Lock()


def ensure_schema():
    global _schema_for
    if _schema_for == db.DB_PATH:
        return
    with _schema_lock:
        with db._lock:
            db.conn().executescript(SCHEMA)
            db.conn().commit()
        _schema_for = db.DB_PATH


def enabled() -> bool:
    return os.environ.get("GUARDIAN_ENABLED", "").strip().lower() in ("1", "on", "true", "yes")


# ---------------------------------------------------------------- skill file and version

def load_skill(path: str = SKILL_FILE) -> dict:
    """Front matter of the skill file ({"skill_version": "2", ...}) and its body. The guardian's standing
    instructions; the learning agent may propose edits to it (medium tier)."""
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        return {"skill_version": None, "body": ""}
    meta, body = {}, text
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
    if m:
        body = m.group(2)
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
    return {**meta, "body": body}


SKILL = load_skill()


def agent_version() -> str | None:
    try:
        from harness.versions import version
        return version("pipeline_guardian")
    except Exception:  # noqa: BLE001 - the harness folder may not be in the image
        return None


_VERSION = {"v": None, "done": False}


def _agent_version() -> str | None:
    if not _VERSION["done"]:
        _VERSION.update(v=agent_version(), done=True)
    return _VERSION["v"]


# ---------------------------------------------------------------- time helpers

def _tz():
    from .recordings import TZ
    return TZ


def _work_window(day: datetime) -> tuple[datetime, datetime] | None:
    if day.weekday() not in WORK_DAYS:
        return None
    try:
        a, b = ((int(p.split(":")[0]), int(p.split(":")[1])) for p in WORK_HOURS.split("-"))
    except (ValueError, IndexError):
        a, b = (10, 0), (19, 0)
    return (day.replace(hour=a[0], minute=a[1], second=0, microsecond=0),
            day.replace(hour=b[0], minute=b[1], second=0, microsecond=0))


def working_seconds(start: float, end: float) -> float:
    """Seconds of calling hours between two times (nights, Sundays left out)."""
    if end <= start:
        return 0.0
    tz = _tz()
    total, day = 0.0, datetime.fromtimestamp(start, tz).replace(hour=0, minute=0, second=0, microsecond=0)
    last = datetime.fromtimestamp(end, tz)
    while day <= last:
        w = _work_window(day)
        if w:
            a, b = max(w[0].timestamp(), start), min(w[1].timestamp(), end)
            total += max(0.0, b - a)
        day = (day + timedelta(days=1, hours=2)).replace(hour=0)   # DST-safe step to the next day
    return total


def work_hours_per_day() -> float:
    w = _work_window(datetime(2026, 12, 21, tzinfo=_tz()))            # a Monday
    return (w[1] - w[0]).total_seconds() / 3600 if w else 9.0


# ---------------------------------------------------------------- errors: classify

def classify(text: str | None, status: int | None = None) -> str:
    """Error category: auth | credit | quota | rate_limit | audio_missing | no_key | review_failing | outage | other."""
    t = (text or "").lower()
    code = status
    if code is None:
        m = re.search(r"\((\d{3})\)", text or "") or re.search(r"\b(401|402|403|429|5\d\d)\b", text or "")
        code = int(m.group(1)) if m else None
    if code in (401, 403) or "invalid api key" in t or "unauthorized" in t or "permission denied" in t:
        return "auth"
    if code == 402 or "credit" in t or "payment" in t:
        return "credit"
    if "daily quota" in t or "quota is used up" in t or "out for the day" in t or ("quota" in t and "exceed" in t):
        return "quota"
    if code == 429 or "rate limit" in t or "ratelimit" in t or "too many requests" in t or "quota" in t:
        return "rate_limit"
    if "audio file is missing" in t:
        return "audio_missing"
    if "api_key is not set" in t or "no review model is configured" in t:
        return "no_key"
    if (code and 500 <= code < 600) or "timed out" in t or "timeout" in t or "overloaded" in t or "high demand" in t \
            or "connection" in t:
        return "outage"
    if "review not written" in t or "no model gave a usable answer" in t:
        return "review_failing"
    return "other"


def provider_of(text: str | None) -> str:
    t = (text or "").lower()
    for p in ("sarvam", "gemini", "groq", "openai", "selfhost"):
        if p in t:
            return p
    return "llm" if ("review" in t or "model" in t or "llm" in t) else "unknown"


def _short(text: str | None, n: int = 160) -> str:
    """Error text kept for evidence: digits runs longer than 6 (phone numbers, ids from a provider) are cut."""
    return re.sub(r"\d{7,}", "#", (text or "").replace("\n", " "))[:n]


# ---------------------------------------------------------------- runtime pause (honoured by recordings.paused())

def _setting(key: str) -> dict | None:
    ensure_schema()
    r = db.q("SELECT value, updated_at, updated_by FROM guardian_settings WHERE key=?", (key,), one=True)
    if not r:
        return None
    try:
        return {**json.loads(r["value"] or "null"), "updated_at": r["updated_at"], "updated_by": r["updated_by"]}
    except ValueError:
        return None


def _set(key: str, value: dict | None, by: str):
    ensure_schema()
    if value is None:
        db.x("DELETE FROM guardian_settings WHERE key=?", (key,))
    else:
        db.x("INSERT OR REPLACE INTO guardian_settings(key, value, updated_at, updated_by) VALUES(?,?,?,?)",
             (key, json.dumps(value), value.get("at", time.time()), by))


def review_pause() -> dict | None:
    """The runtime pause of the review backlog, if one is set: {"why", "at", "incident_id", "probe_at", ...}."""
    try:
        return _setting("review_pause")
    except Exception:  # noqa: BLE001
        return None


def pause_left(now: float | None = None) -> float:
    """Seconds the review backlog stays paused by the runtime setting (0 = not paused). Read by recordings.paused()."""
    if not enabled():
        return 0.0                      # guardian off: its pause is not honoured either
    p = review_pause()
    if not p:
        return 0.0
    now = now or time.time()
    if p.get("probe_at"):
        return max(0.0, p["probe_at"] - now)
    return 3600.0


def set_review_pause(why: str, by: str = "guardian", incident_id: int | None = None, probe_at: float | None = None,
                     fingerprint: str | None = None, now: float | None = None):
    _set("review_pause", {"why": why, "at": now or time.time(), "incident_id": incident_id, "probe_at": probe_at,
                          "key_fingerprint": fingerprint}, by)
    log.warning("Pipeline guardian: review backlog paused (%s)", why)


def clear_review_pause(by: str = "guardian"):
    if review_pause():
        _set("review_pause", None, by)
        log.warning("Pipeline guardian: review backlog resumed (%s)", by)
        try:
            from . import recordings
            recordings.wake()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------- live state (what the code can see right now)

def key_fingerprint(provider: str = "sarvam") -> str | None:
    """8 hex characters of a hash of the provider's key: tells a changed key, never the key."""
    v = os.environ.get({"sarvam": "SARVAM_API_KEY", "gemini": "GEMINI_API_KEY",
                        "groq": "RECORDINGS_GROQ_API_KEY"}.get(provider, ""), "")
    return hashlib.sha256(v.encode()).hexdigest()[:8] if v else None


def live_state() -> dict:
    """Settings and in-memory provider state of this process (the replay test passes its own)."""
    from . import llm_chain, recordings, sarvam
    owner_pause = recordings.PAUSE if recordings.PAUSE else None
    q = dict(recordings._paused)
    try:
        out = {m: s.get("out_until") for m, s in llm_chain.status().items()}
    except Exception:  # noqa: BLE001
        out = {}
    return {"sarvam_key": sarvam.available(), "owner_pause": owner_pause,
            "owner_pause_left": recordings._window_left(owner_pause, datetime.now(recordings.TZ))
            if owner_pause and owner_pause not in ("1", "on", "true") else (3600.0 if owner_pause else 0.0),
            "quota_pause": q if q.get("until", 0) > time.time() else None, "llm_out": out,
            "fingerprints": {"sarvam": key_fingerprint("sarvam")}}


# ---------------------------------------------------------------- provider error hook

_wake = threading.Event()


def note_provider_error(provider: str, status: int | None, message: str, recording_id: int | None = None,
                        now: float | None = None, fingerprint: str | None = None) -> bool:
    """Called by the recordings pipeline when a provider refuses a request. Records it, wakes the guardian, and on a
    refused transcription key pauses the review backlog at once (every recording would fail on it). Returns True when
    the backlog is now paused, so the caller stops its batch."""
    ensure_schema()
    now = now or time.time()
    cat = classify(message, status)
    db.x("INSERT INTO guardian_provider_errors(at, provider, status, category, recording_id, message) VALUES(?,?,?,?,?,?)",
         (now, provider, status, cat, recording_id, _short(message)))
    _wake.set()
    if cat in ("auth", "credit") and provider == "sarvam":
        if not review_pause():
            set_review_pause(f"Sarvam refused the key ({status or cat})", probe_at=now + PROBE_AFTER_S,
                             fingerprint=fingerprint or key_fingerprint("sarvam"), now=now)
        return True
    return False


def on_provider_error(e: Exception, recording_id: int | None = None) -> bool:
    """recordings.py's hook: an exception from a provider. Never raises. True = the backlog is paused now."""
    if not enabled():
        return False
    try:
        status = getattr(e, "status_code", None)
        text = str(e)
        provider = "sarvam" if type(e).__name__ == "SarvamError" else provider_of(text)
        if type(e).__name__ == "RateLimited":
            provider = "sarvam" if "sarvam" in text.lower() else "llm"
            status = status or 429
        if classify(text, status) not in ("auth", "credit", "quota", "rate_limit", "outage"):
            return False
        return note_provider_error(provider, status, text, recording_id)
    except Exception:  # noqa: BLE001
        log.exception("Pipeline guardian: provider error hook failed")
        return False


# ---------------------------------------------------------------- the checks (plain code, all take `now`)

def _phones(since: float, until: float) -> dict:
    """{phone key: {"label", "token_id", "personal", "uploads": [uploaded_at...]}} for RM-mode uploads."""
    rows = db.q("""SELECT r.id, r.uploaded_at, r.token_id, r.rm_id, COALESCE(NULLIF(r.device_id, ''), '') AS device,
                          m.name AS rm_name, t.label, t.rm_id AS token_rm, t.last_used_at, t.revoked_at
                   FROM recordings r LEFT JOIN rms m ON m.id=r.rm_id LEFT JOIN upload_tokens t ON t.id=r.token_id
                   WHERE r.uploaded_at >= ? AND r.uploaded_at <= ? AND COALESCE(r.mode, 'rm')='rm'
                   ORDER BY r.uploaded_at""", (since, until))
    out = {}
    for r in rows:
        key = f"device:{r['device'][:16]}" if r["device"] else f"token{r['token_id']}-rm{r['rm_id']}"
        p = out.setdefault(key, {"label": f"{(r['rm_name'] or 'RM ' + str(r['rm_id'])).split(' ')[0]}'s phone"
                                          + (f" ({r['label']})" if r["label"] else ""),
                                 "token_id": r["token_id"], "personal": bool(r["token_rm"]), "uploads": [],
                                 "revoked": bool(r["revoked_at"]), "last_used_at": r["last_used_at"]})
        p["uploads"].append(r["uploaded_at"])
    return out


_limits_cache: dict = {}


def gap_limit_h(uploads: list[float], since: float, until: float) -> float:
    """How many working hours of silence are unusual for this phone: 1.5x its longest working-hours gap between uploads
    in the history window (gaps of a whole working day or more, a day off, are left out), at least GAP_MIN_H, at most
    one working day."""
    ups = sorted(u for u in uploads if since <= u < until)
    day_h = work_hours_per_day()
    gaps = [g for g in (working_seconds(a, b) / 3600 for a, b in zip(ups, ups[1:])) if g < day_h]
    longest = max(gaps) if gaps else 0.0
    return round(min(max(GAP_MIN_H, GAP_LONGEST_X * longest), day_h), 2)


def check_upload_gaps(now: float) -> list[dict]:
    """A phone that usually uploads (on >= 5 of the last 10 working days, >= 3 a day) and has been quiet for longer
    than its own limit (gap_limit_h), counting calling hours only."""
    tz = _tz()
    phones = _phones(now - 21 * 86400, now)
    today = datetime.fromtimestamp(now, tz).replace(hour=0, minute=0, second=0, microsecond=0)
    quiet = []
    eligible = 0
    for key, p in phones.items():
        if p["revoked"]:
            continue
        per_day: dict = {}
        for u in p["uploads"]:
            d = datetime.fromtimestamp(u, tz).date()
            per_day[d] = per_day.get(d, 0) + 1
        days, d = [], today.date() - timedelta(days=1)
        while len(days) < GAP_HISTORY_DAYS and d > today.date() - timedelta(days=21):
            if d.weekday() in WORK_DAYS:
                days.append(d)
            d -= timedelta(days=1)
        active = [per_day[x] for x in days if per_day.get(x)]
        if len(active) < GAP_MIN_ACTIVE_DAYS or statistics.median(active) < GAP_MIN_PER_DAY:
            continue
        eligible += 1
        since = datetime.combine(days[-1], datetime.min.time(), tz).timestamp()
        ck = (key, today.timestamp(), len(p["uploads"]) and min(p["uploads"]))
        if ck not in _limits_cache:
            if len(_limits_cache) > 500:
                _limits_cache.clear()
            _limits_cache[ck] = gap_limit_h(p["uploads"], since, today.timestamp())
        limit_h = _limits_cache[ck]
        last = max(p["uploads"])
        quiet_h = working_seconds(last, now) / 3600
        if quiet_h >= limit_h:
            app_alive = p["personal"] and (p["last_used_at"] or 0) > last + 600 and (p["last_used_at"] or 0) > now - 3 * 3600
            quiet.append({"key": key, "label": p["label"], "last_upload_at": round(last), "quiet_work_h": round(quiet_h, 1),
                          "limit_h": limit_h, "usual_per_day": statistics.median(active),
                          "app_last_seen_at": round(p["last_used_at"]) if p["last_used_at"] else None,
                          "app_alive": app_alive, "personal_token": p["personal"]})
    if eligible >= 3 and len(quiet) >= max(3, math.ceil(0.75 * eligible)):
        return [{"kind": "upload_gap", "scope": "all phones", "cause_code": "upload_route_down",
                 "evidence": {"phones_quiet": len(quiet), "phones_watched": eligible,
                              "quiet_work_h": max(q["quiet_work_h"] for q in quiet),
                              "phones": [{k: q[k] for k in ("label", "last_upload_at", "quiet_work_h")} for q in quiet]}}]
    out = []
    for q in quiet:
        cause = "phone_no_recordings" if q["app_alive"] else ("phone_app_silent" if q["personal_token"] else "phone_quiet")
        out.append({"kind": "upload_gap", "scope": f"phone {q['key']}", "cause_code": cause,
                    "evidence": {k: v for k, v in q.items() if k != "key"}})
    return out


def _backlog(now: float) -> dict:
    new = db.q("""SELECT COUNT(*) AS n, MIN(CASE WHEN COALESCE(next_try_at, 0) <= ? THEN uploaded_at END) AS oldest_due,
                         SUM(CASE WHEN COALESCE(next_try_at, 0) <= ? THEN 1 ELSE 0 END) AS due
                  FROM recordings WHERE status='new'""", (now, now), one=True)
    finished = db.q("SELECT COUNT(*) AS n FROM recordings WHERE processed_at >= ? AND processed_at <= ?",
                    (now - 3600, now), one=True)["n"]
    failed = db.q("SELECT COUNT(*) AS n FROM guardian_failures WHERE first_seen_at >= ?", (now - 3600,), one=True)["n"]
    uploads = db.q("SELECT COUNT(*) AS n FROM recordings WHERE uploaded_at >= ? AND uploaded_at <= ?",
                   (now - 7200, now), one=True)["n"]
    return {"waiting": new["n"] or 0, "due": new["due"] or 0,
            "oldest_due_age_min": round((now - new["oldest_due"]) / 60) if new["oldest_due"] else 0,
            "finished_last_hour": finished, "new_failures_last_hour": failed, "uploads_last_2h": uploads}


def check_backlog(now: float, state: dict) -> list[dict]:
    b = _backlog(now)
    if state.get("owner_pause") and state.get("owner_pause_left", 0) > 0:
        return []                       # paused on purpose (RECORDINGS_PAUSE): waiting is expected
    gp = review_pause()
    if gp and gp.get("updated_by") not in (None, "guardian"):
        return []                       # an admin paused it
    if gp or state.get("quota_pause"):
        return []                       # the guardian's own pause / a quota pause: their incidents cover it
    out = []
    if b["due"] >= STUCK_MIN and b["oldest_due_age_min"] * 60 >= STUCK_AGE_S and not b["finished_last_hour"] \
            and not b["new_failures_last_hour"]:
        cause = "no_transcription_key" if not state.get("sarvam_key", True) else "processing_stopped"
        errs = [classify(r["error"]) for r in db.q("SELECT error FROM recordings WHERE status='new' AND "
                                                   "COALESCE(next_try_at, 0) <= ?", (now,)) if r["error"]]
        if cause == "processing_stopped" and len(errs) * 2 >= b["due"]:      # they wait after failed tries
            top = max(set(errs), key=errs.count)
            cause = {"auth": "key_refused", "credit": "account_out_of_credit", "outage": "provider_outage",
                     "review_failing": "review_failing"}.get(top, cause)
        out.append({"kind": "backlog_stuck", "scope": "review backlog", "cause_code": cause, "evidence": b})
    else:
        prev = db.q("SELECT new_total FROM guardian_snapshots WHERE at <= ? AND at >= ? ORDER BY at DESC LIMIT 1",
                    (now - 7200, now - 7200 - 1800), one=True)
        if prev and b["waiting"] >= GROW_MIN and b["waiting"] >= 1.5 * max(prev["new_total"], 1):
            out.append({"kind": "backlog_growing", "scope": "review backlog",
                        "cause_code": "processing_slower_than_uploads",
                        "evidence": {**b, "waiting_2h_ago": prev["new_total"]}})
    return out


def _track_failures(now: float, first_run: bool):
    """Remember when each failure was first seen (recordings have no failed-at time). On the very first run,
    failures already there are taken as old (seen at 0), so turning the guardian on raises no burst."""
    rows = db.q("""SELECT r.id, r.error FROM recordings r LEFT JOIN guardian_failures g ON g.recording_id=r.id
                   WHERE g.recording_id IS NULL AND r.error IS NOT NULL AND r.error != ''
                     AND (r.status='failed' OR (r.status='new' AND r.attempts > 0))""")
    for r in rows:
        db.x("INSERT OR IGNORE INTO guardian_failures(recording_id, first_seen_at, category, error) VALUES(?,?,?,?)",
             (r["id"], 0 if first_run else now, classify(r["error"]), _short(r["error"])))
    # a recording that recovered and failed again later counts again
    db.x("""DELETE FROM guardian_failures WHERE recording_id IN (SELECT id FROM recordings WHERE status IN ('done', 'too_short')
            OR error IS NULL OR error = '')""")


def check_failures(now: float) -> list[dict]:
    rows = db.q("""SELECT g.recording_id, g.category, g.error FROM guardian_failures g
                   WHERE g.first_seen_at >= ? ORDER BY g.first_seen_at""", (now - ERROR_WINDOW_S,))
    if len(rows) < FAILED_BURST:
        return []
    cats: dict = {}
    for r in rows:
        cats.setdefault(r["category"], []).append(r)
    if set(cats) <= {"auth", "credit", "quota", "rate_limit"}:
        return []                                   # the provider incident explains them
    top = max((c for c in cats if c not in ("auth", "credit", "quota", "rate_limit")), key=lambda c: len(cats[c]))
    code = {"audio_missing": "audio_missing", "outage": "provider_outage", "review_failing": "review_failing",
            "no_key": "no_transcription_key"}.get(top, "unknown_error")
    return [{"kind": "failed_transcriptions", "scope": "transcription", "cause_code": code,
             "evidence": {"failures_last_hour": len(rows), "by_category": {c: len(v) for c, v in cats.items()},
                          "recording_ids": [r["recording_id"] for r in rows][:20],
                          "example_error": cats[top][0]["error"]}}]


def check_providers(now: float, state: dict) -> list[dict]:
    out = []
    errs = db.q("SELECT provider, status, category, at FROM guardian_provider_errors WHERE at >= ?",
                (now - ERROR_WINDOW_S,))
    rec_errs = db.q("""SELECT g.category, g.error FROM guardian_failures g WHERE g.first_seen_at >= ?
                       AND g.category IN ('auth', 'credit')""", (now - ERROR_WINDOW_S,))
    auth: dict = {}
    for e in errs:
        if e["category"] in ("auth", "credit"):
            auth.setdefault(e["provider"], []).append(e)
    for r in rec_errs:
        auth.setdefault(provider_of(r["error"]), []).append({"status": None, "category": r["category"]})
    gp = review_pause()
    if gp and gp.get("updated_by") == "guardian" and "refused" in (gp.get("why") or "") and "sarvam" not in auth:
        auth["sarvam"] = [{"status": None, "category": "auth", "paused": True}]      # still paused for it
    for prov, es in auth.items():
        credit = any(e["category"] == "credit" for e in es)
        out.append({"kind": "provider_auth", "scope": f"provider {prov}",
                    "cause_code": "account_out_of_credit" if credit else "key_refused",
                    "evidence": {"errors_last_hour": len(es),
                                 "statuses": sorted({e["status"] for e in es if e.get("status")}),
                                 "backlog_paused": bool(gp)}})
    # quota: every free model out for the day (the queue pauses itself until the reset), or a pile of 429s
    qp = state.get("quota_pause")
    outs = {m: u for m, u in (state.get("llm_out") or {}).items() if u and u > now}
    if qp or (outs and len(outs) == len(state.get("llm_out") or {})):
        until = (qp or {}).get("until") or min(outs.values())
        out.append({"kind": "provider_quota", "scope": "provider llm", "cause_code": "daily_quota_used",
                    "evidence": {"models_out": sorted(outs), "resets_at": round(until),
                                 "why": _short((qp or {}).get("why"), 120)}})
    lim: dict = {}
    for e in errs:
        if e["category"] in ("rate_limit", "quota"):
            lim.setdefault(e["provider"], []).append(e)
    for prov, es in lim.items():
        if any(o["scope"] == f"provider {prov}" for o in out if o["kind"] == "provider_quota"):
            continue
        if any(e["category"] == "quota" for e in es) and not (prov == "llm" and any(o["kind"] == "provider_quota" for o in out)):
            out.append({"kind": "provider_quota", "scope": f"provider {prov}", "cause_code": "daily_quota_used",
                        "evidence": {"errors_last_hour": len(es)}})
        elif len(es) >= RATE_429_MIN:
            out.append({"kind": "provider_quota", "scope": f"provider {prov}", "cause_code": "rate_limited_repeatedly",
                        "evidence": {"errors_429_last_hour": len(es)}})
    return out


def check_cut_short(now: float) -> list[dict]:
    rows = db.q("""SELECT r.id, r.status, r.duration_sec, r.token_id, r.rm_id, COALESCE(NULLIF(r.device_id, ''), '') AS device,
                          m.name AS rm_name, t.label,
                          CASE WHEN r.status='too_short' THEN json_extract(r.stt_json, '$.too_short.audio_s') END AS audio_s
                   FROM recordings r LEFT JOIN rms m ON m.id=r.rm_id LEFT JOIN upload_tokens t ON t.id=r.token_id
                   WHERE r.uploaded_at >= ? AND r.uploaded_at <= ? AND COALESCE(r.mode, 'rm')='rm'
                     AND r.status IN ('done', 'too_short', 'failed', 'new')""", (now - SHORT_WINDOW_S, now))
    by: dict = {}
    for r in rows:
        key = f"device:{r['device'][:16]}" if r["device"] else f"token{r['token_id']}-rm{r['rm_id']}"
        by.setdefault(key, {"rows": [], "label": f"{(r['rm_name'] or 'RM ' + str(r['rm_id'])).split(' ')[0]}'s phone"
                                                  + (f" ({r['label']})" if r["label"] else "")})["rows"].append(r)
    out = []
    for key, p in by.items():
        rs = p["rows"]
        short = [r for r in rs if r["status"] == "too_short"]
        if len(rs) < SHORT_MIN or len(short) / len(rs) <= SHORT_SHARE:
            continue
        phone_s = [r["duration_sec"] for r in short if r["duration_sec"] is not None]
        med_phone = statistics.median(phone_s) if phone_s else None
        cause = "recorder_cuts_audio" if med_phone is not None and med_phone >= 15 else "calls_really_short"
        out.append({"kind": "cut_short", "scope": f"phone {key}", "cause_code": cause,
                    "evidence": {"label": p["label"], "uploads_3d": len(rs), "cut_short": len(short),
                                 "share": round(len(short) / len(rs), 2),
                                 "median_call_length_phone_s": med_phone,
                                 "median_audio_s": statistics.median([r["audio_s"] for r in short if r["audio_s"] is not None] or [0]),
                                 "recording_ids": [r["id"] for r in short][:20]}})
    return out


# ---------------------------------------------------------------- cause notes (templates; no model)

CAUSES = {
    "upload_route_down": "Several phones stopped uploading at the same time, so the phones are probably fine: check the "
                         "server's upload route (/api/uploader/recordings), the server's disk and the network. A holiday "
                         "looks the same.",
    "phone_app_silent": "This phone's uploader app has not contacted the server since its last upload: the phone may be "
                        "off or out of network, the app stopped by battery saving, or its token revoked. Or the RM is "
                        "on leave. Ask the RM to open the uploader app.",
    "phone_no_recordings": "The uploader app on this phone still contacts the server but sends no recordings: call "
                           "recording is probably off in the dialer, or the RM is not calling.",
    "phone_quiet": "This phone stopped uploading (it shares an upload token, so the app's own last contact is not "
                   "known): the phone may be off, the app stopped, or the RM not calling.",
    "processing_stopped": "Recordings wait and none has finished in the last hour, with no errors: the processing "
                          "thread looks stopped or stuck. A restart of the app starts it again; the guardian nudged it.",
    "no_transcription_key": "SARVAM_API_KEY is not set on the server, so nothing can be transcribed: set the secret "
                            "and restart.",
    "processing_slower_than_uploads": "Recordings arrive faster than they are processed (free-tier minute limits or "
                                      "slow transcription): the backlog keeps growing. Spreading the work or another "
                                      "free model needs an admin's approval (proposal).",
    "audio_missing": "Recordings failed because their audio file is missing on the server: check the data volume "
                     "(DATA_DIR / RECORDINGS_DIR) and the last deploy.",
    "provider_outage": "The transcription or review provider is failing or timing out (5xx / timeouts): an outage on "
                       "their side. Failed recordings are retried 30 min later (at most twice each).",
    "review_failing": "Recordings are transcribed but no model gives a usable review: check the review models' "
                      "errors on the recordings; they are retried automatically.",
    "unknown_error": "Recordings are failing with an error the guardian does not know: see the example error.",
    "key_refused": "The provider refused our key (401/403): the key is wrong, expired or revoked. Set a new key in the "
                   "server's secrets and restart; the guardian paused the transcription backlog so recordings are not "
                   "failed meanwhile (it resumes when the key changes).",
    "account_out_of_credit": "The provider says the account is out of credit (402): top up or use another free "
                             "account (admin).",
    "daily_quota_used": "Every free model's daily quota is used up: the queue waits for the reset and nothing is "
                        "failed. If this happens often, another free model or account is proposed for approval.",
    "rate_limited_repeatedly": "The provider rate-limited us many times in an hour (429): requests come too fast for "
                               "the free tier. Recordings are retried later; nothing is lost.",
    "recorder_cuts_audio": "Most of this phone's short recordings are long calls with only a few seconds of audio: the "
                           "phone's recorder cuts the audio (call-recording setting, battery saving, or the dialer). "
                           "See docs/CUT_SHORT_RECORDINGS.md.",
    "calls_really_short": "This phone has many very short calls (the phone also says they were short): unanswered or "
                          "dropped calls, not a recorder problem.",
}


def cause_note(f: dict) -> str:
    return CAUSES.get(f["cause_code"], f["cause_code"])


# ---------------------------------------------------------------- actions

def retry_failed(now: float, blocked_providers: set, retry=None) -> dict:
    """Retry failed recordings once their failure is 30 min old, at most RETRY_MAX guardian retries each. Not while
    their provider's key is refused or quota is out, not for missing audio. More than REPROCESS_LIMIT at once is a
    proposal instead (nothing retried)."""
    rows = db.q("""SELECT r.id, r.error, g.category, COALESCE(t.n, 0) AS n, t.last_at FROM recordings r
                   JOIN guardian_failures g ON g.recording_id=r.id LEFT JOIN guardian_retries t ON t.recording_id=r.id
                   WHERE r.status='failed' AND g.first_seen_at <= ? AND COALESCE(t.n, 0) < ?""",
                (now - RETRY_AFTER_S, RETRY_MAX))
    pick = [r for r in rows if r["category"] not in ("audio_missing", "no_key")
            and not (r["category"] in ("auth", "credit", "quota", "rate_limit") and provider_of(r["error"]) in blocked_providers)
            and not (r["category"] in ("auth", "credit") and "sarvam" in blocked_providers)
            and (not r["last_at"] or r["last_at"] <= now - RETRY_AFTER_S)]
    if len(pick) > REPROCESS_LIMIT:
        return {"retried": [], "too_many": len(pick)}
    if retry is None:
        from .recordings import reprocess as retry
    done = []
    for r in pick:
        if retry(r["id"]):
            db.x("""INSERT INTO guardian_retries(recording_id, n, last_at) VALUES(?, 1, ?)
                    ON CONFLICT(recording_id) DO UPDATE SET n=n+1, last_at=excluded.last_at""", (r["id"], now))
            db.x("DELETE FROM guardian_failures WHERE recording_id=?", (r["id"],))
            done.append(r["id"])
    return {"retried": done, "too_many": 0}


def propose(incident_id: int, action: str, params: dict, reason: str, now: float) -> int | None:
    """A gated action: written down for an admin, never executed here. One waiting proposal per incident+action."""
    assert action in GATED
    if db.q("SELECT id FROM guardian_proposals WHERE incident_id=? AND action=? AND status='waiting_approval'",
            (incident_id, action), one=True):
        return None
    pid = db.x("""INSERT INTO guardian_proposals(incident_id, action, params_json, reason, status, created_at)
                  VALUES(?,?,?,?, 'waiting_approval', ?)""", (incident_id, action, json.dumps(params), reason, now))
    try:        # the approvals inbox (app/approvals_step.py): people decide there; never the guardian
        from . import approvals_step
        approvals_step.from_guardian(pid, incident_id, action, params, reason, now)
    except Exception:  # noqa: BLE001 - the inbox never stops a guardian run
        log.exception("Could not put guardian proposal %s in the approvals inbox", pid)
    return pid


APPROVED_REPROCESS_MAX = 500          # even an approved re-processing is bounded


def reprocess_approved(proposal_id: int | None, by: str, count: int, retry=None) -> dict:
    """An admin approved 'reprocess_more_than_50' in the approvals inbox: retry the failed recordings the guardian
    would retry (not missing audio, not a missing key, under RETRY_MAX guardian retries), at most the number approved
    and never more than APPROVED_REPROCESS_MAX. Run by app/approvals_step.py, once; logged on the incident."""
    ensure_schema()
    limit = max(0, min(int(count or 0), APPROVED_REPROCESS_MAX))
    rows = db.q("""SELECT r.id FROM recordings r JOIN guardian_failures g ON g.recording_id=r.id
                   LEFT JOIN guardian_retries t ON t.recording_id=r.id
                   WHERE r.status='failed' AND g.category NOT IN ('audio_missing', 'no_key') AND COALESCE(t.n, 0) < ?
                   ORDER BY r.id LIMIT ?""", (RETRY_MAX, limit))
    if retry is None:
        from .recordings import reprocess as retry
    now, done = time.time(), []
    for r in rows:
        if retry(r["id"]):
            db.x("""INSERT INTO guardian_retries(recording_id, n, last_at) VALUES(?, 1, ?)
                    ON CONFLICT(recording_id) DO UPDATE SET n=n+1, last_at=excluded.last_at""", (r["id"], now))
            db.x("DELETE FROM guardian_failures WHERE recording_id=?", (r["id"],))
            done.append(r["id"])
    p = db.q("SELECT incident_id FROM guardian_proposals WHERE id=?", (proposal_id,), one=True) if proposal_id else None
    if proposal_id:
        db.x("UPDATE guardian_proposals SET status='done', decided_at=?, decided_by=? WHERE id=?", (now, by, proposal_id))
    if p and p["incident_id"]:
        inc = db.q("SELECT actions_json FROM guardian_incidents WHERE id=?", (p["incident_id"],), one=True)
        if inc:
            db.update("guardian_incidents", p["incident_id"], actions_json=json.loads(inc["actions_json"] or "[]")
                      + [f"{_fmt(now)} re-processed {len(done)} recordings (approved by {by})"])
    log.warning("Approved re-processing by %s: %d of %d recordings queued again", by, len(done), limit)
    return {"retried": len(done), "limit": limit, "ids": done[:50]}


# ---------------------------------------------------------------- one run

_run_lock = threading.Lock()


def run_once(now: float | None = None, state: dict | None = None, send_alert=None, retry=None, nudge=None) -> dict:
    """All checks, then incidents, actions and alerts. `state`, `send_alert`, `retry`, `nudge` are injected by tests."""
    ensure_schema()
    now = now or time.time()
    state = state if state is not None else live_state()
    if send_alert is None:
        from .mailer import alert as send_alert
    t0 = time.perf_counter()
    with _run_lock:
        first = not db.q("SELECT id FROM guardian_runs LIMIT 1", one=True)
        _track_failures(now, first)
        prov = check_providers(now, state)
        auth = [f for f in prov if f["kind"] == "provider_auth"]
        findings = (prov + ([] if auth else check_backlog(now, state)) + check_failures(now)   # a refused key explains a stuck backlog
                    + check_upload_gaps(now) + check_cut_short(now))
        b = _backlog(now)
        db.x("INSERT OR REPLACE INTO guardian_snapshots(at, new_total) VALUES(?,?)", (now, b["waiting"]))
        db.x("DELETE FROM guardian_snapshots WHERE at < ?", (now - 3 * 86400,))
        db.x("DELETE FROM guardian_provider_errors WHERE at < ?", (now - 7 * 86400,))
        opened, actions_by_key = [], {}
        # -------- actions the guardian may take by itself
        gp = review_pause()
        if gp and gp.get("updated_by") == "guardian":
            fp_now = (state.get("fingerprints") or {}).get("sarvam")
            if gp.get("key_fingerprint") and fp_now and fp_now != gp["key_fingerprint"]:
                clear_review_pause("guardian: the Sarvam key changed")
                actions_by_key.setdefault("provider_auth|provider sarvam", []).append("resumed the review backlog (key changed)")
            elif gp.get("probe_at") and now >= gp["probe_at"]:
                clear_review_pause("guardian: testing the key again")
                actions_by_key.setdefault("provider_auth|provider sarvam", []).append("resumed the review backlog to test the key")
        for f in findings:
            k = f"{f['kind']}|{f['scope']}"
            if f["kind"] == "provider_auth" and f["scope"] == "provider sarvam" and not review_pause() \
                    and not any("resumed" in a for a in actions_by_key.get(k, [])):
                set_review_pause("Sarvam refused the key", probe_at=now + PROBE_AFTER_S,
                                 fingerprint=(state.get("fingerprints") or {}).get("sarvam"), now=now)
                actions_by_key.setdefault(k, []).append("paused the review backlog")
            if f["kind"] == "backlog_stuck" and f["cause_code"] == "processing_stopped":
                try:
                    (nudge or _nudge)()
                    actions_by_key.setdefault(k, []).append("nudged the processing loop")
                except Exception:  # noqa: BLE001
                    pass
        blocked = {f["scope"].split(" ", 1)[1] for f in findings if f["kind"] in ("provider_auth", "provider_quota")}
        rr = retry_failed(now, blocked, retry)
        # -------- incidents
        open_rows = {r["key"]: r for r in db.q("SELECT * FROM guardian_incidents WHERE status='open'")}
        seen = set()
        for f in findings:
            k = f"{f['kind']}|{f['scope']}"
            seen.add(k)
            acts = actions_by_key.get(k, [])
            if k in open_rows:
                r = open_rows[k]
                old = json.loads(r["actions_json"] or "[]")
                db.update("guardian_incidents", r["id"], last_seen_at=now, evidence_json=f["evidence"],
                          cause_code=f["cause_code"], cause=cause_note(f),
                          actions_json=old + [f"{_fmt(now)} {a}" for a in acts])
                continue
            iid = db.x("""INSERT INTO guardian_incidents(kind, scope, key, status, opened_at, last_seen_at, evidence_json,
                          cause_code, cause, actions_json, skill_version, agent_version, alert_sent)
                          VALUES(?,?,?, 'open', ?,?,?,?,?,?,?,?, 0)""",
                       (f["kind"], f["scope"], k, now, now, json.dumps(f["evidence"], default=str), f["cause_code"],
                        cause_note(f), json.dumps([f"{_fmt(now)} {a}" for a in acts]), SKILL.get("skill_version"),
                        _agent_version()))
            opened.append(iid)
            if f["kind"] == "provider_quota" and f["cause_code"] == "daily_quota_used":
                propose(iid, "switch_provider_or_model", {"provider": f["scope"].split(" ", 1)[1]},
                        "Free daily quota used up: add another free model or account to the chain", now)
            if f["kind"] == "backlog_growing":
                propose(iid, "switch_provider_or_model", {"provider": "review chain"},
                        "Backlog grows faster than it is processed: another free model would add capacity", now)
        announce = set()
        if rr["too_many"]:
            iid = _incident_for("failed_transcriptions|transcription", now, rr, seen, opened)
            if propose(iid, "reprocess_more_than_50", {"recordings": rr["too_many"]},
                       f"{rr['too_many']} failed recordings could be retried: more than {REPROCESS_LIMIT} at once needs approval",
                       now):
                announce.add(iid)          # a new proposal on an incident already alerted: say so
        if rr["retried"]:
            r = db.q("SELECT id, actions_json FROM guardian_incidents WHERE status='open' AND kind='failed_transcriptions'"
                     " ORDER BY id DESC LIMIT 1", one=True)
            if r:
                db.update("guardian_incidents", r["id"], actions_json=json.loads(r["actions_json"] or "[]")
                          + [f"{_fmt(now)} retried recordings {rr['retried'][:20]}"])
        resolved = 0
        for k, r in open_rows.items():
            if k not in seen and now - (r["last_seen_at"] or 0) >= RESOLVE_AFTER_S:
                db.update("guardian_incidents", r["id"], status="resolved", closed_at=now)
                resolved += 1
        # -------- alerts: one per new incident, a reminder at most daily
        for r in db.q("SELECT * FROM guardian_incidents WHERE status='open'"):
            due = not r["alerted_at"] or r["id"] in announce or (now - (r["reminded_at"] or r["alerted_at"]) >= REMIND_S)
            if not due:
                continue
            props = db.q("SELECT action, reason FROM guardian_proposals WHERE incident_id=? AND status='waiting_approval'",
                         (r["id"],))
            first_alert = not r["alerted_at"]
            subject = f"Sahayak pipeline: {r['kind'].replace('_', ' ')} ({r['scope']})" + (
                "" if first_alert else " (needs your approval)" if r["id"] in announce else " (still open)")
            sent = False
            try:
                sent = bool(send_alert(subject, alert_text(r, props)))
            except Exception:  # noqa: BLE001
                log.exception("Pipeline guardian alert failed")
            db.update("guardian_incidents", r["id"], alert_sent=int(sent) + (r["alert_sent"] or 0),
                      **({"alerted_at": now} if first_alert else {"reminded_at": now}))
        took = int((time.perf_counter() - t0) * 1000)
        db.x("INSERT INTO guardian_runs(at, findings, opened, resolved, retried, took_ms) VALUES(?,?,?,?,?,?)",
             (now, len(findings), len(opened), resolved, len(rr["retried"]), took))
        db.x("DELETE FROM guardian_runs WHERE at < ?", (now - 14 * 86400,))
    if opened:
        log.warning("Pipeline guardian: %d new incident(s): %s", len(opened), ", ".join(
            f"{r['kind']} ({r['scope']})" for r in db.q(f"SELECT kind, scope FROM guardian_incidents WHERE id IN "
                                                        f"({','.join('?' * len(opened))})", tuple(opened))))
    return {"findings": findings, "opened": opened, "resolved": resolved, "retried": rr["retried"],
            "too_many_to_retry": rr["too_many"]}


def _incident_for(key: str, now: float, rr: dict, seen: set, opened: list) -> int:
    r = db.q("SELECT id FROM guardian_incidents WHERE key=? AND status='open'", (key,), one=True)
    if r:
        db.update("guardian_incidents", r["id"], last_seen_at=now)
        seen.add(key)
        return r["id"]
    kind, scope = key.split("|")
    iid = db.x("""INSERT INTO guardian_incidents(kind, scope, key, status, opened_at, last_seen_at, evidence_json, cause_code,
                  cause, actions_json, skill_version, agent_version, alert_sent) VALUES(?,?,?, 'open', ?,?,?,?,?, '[]', ?,?, 0)""",
               (kind, scope, key, now, now, json.dumps({"failed_to_retry": rr["too_many"]}), "many_failed",
                f"{rr['too_many']} failed recordings wait for a retry: re-processing more than {REPROCESS_LIMIT} at once "
                "needs an admin's approval.", SKILL.get("skill_version"), _agent_version()))
    seen.add(key)
    opened.append(iid)
    return iid


def _nudge():
    from . import recordings
    recordings.wake()


def _fmt(t: float) -> str:
    return datetime.fromtimestamp(t, _tz()).strftime("%d %b %H:%M")


def alert_text(r: dict, props: list[dict]) -> str:
    """Counts, ids and the cause only: never call text or CSP details."""
    ev = json.loads(r["evidence_json"] or "{}")
    lines = [f"What: {r['kind'].replace('_', ' ')} ({r['scope']})", f"Since: {_fmt(r['opened_at'])}",
             f"Likely cause: {r['cause']}", "Evidence: " + json.dumps(ev, default=str)[:900]]
    acts = json.loads(r["actions_json"] or "[]")
    if acts:
        lines.append("Done by the guardian: " + "; ".join(acts[-5:]))
    for p in props:
        lines.append(f"Waiting for your approval (not done): {p['action']}: {p['reason']}")
    if props:
        lines.append("Approve or deny: /harness?tab=approvals")
    lines.append("Open incidents: /monitor (Pipeline guardian). Skill version "
                 f"{r['skill_version']}, guardian version {r['agent_version']}.")
    return "\n".join(lines)


# ---------------------------------------------------------------- reading (API)

def incidents(status: str | None = "open", limit: int = 100) -> list[dict]:
    ensure_schema()
    where, args = ("WHERE status=?", (status,)) if status and status != "all" else ("", ())
    rows = db.q(f"SELECT * FROM guardian_incidents {where} ORDER BY opened_at DESC LIMIT ?", (*args, int(limit)))
    for r in rows:
        r["evidence"] = json.loads(r.pop("evidence_json") or "{}")
        r["actions"] = json.loads(r.pop("actions_json") or "[]")
    return rows


def proposals(status: str | None = None, limit: int = 100) -> list[dict]:
    ensure_schema()
    where, args = ("WHERE status=?", (status,)) if status else ("", ())
    rows = db.q(f"SELECT * FROM guardian_proposals {where} ORDER BY created_at DESC LIMIT ?", (*args, int(limit)))
    for r in rows:
        r["params"] = json.loads(r.pop("params_json") or "{}")
    return rows


def status() -> dict:
    ensure_schema()
    last = db.q("SELECT at, findings, took_ms FROM guardian_runs ORDER BY at DESC LIMIT 1", one=True)
    return {"enabled": enabled(), "last_run": last, "review_pause": review_pause(),
            "skill_version": SKILL.get("skill_version"), "agent_version": _agent_version()}


# ---------------------------------------------------------------- background loop (started by app.main)

def loop(stop: threading.Event):
    """Every INTERVAL_S, and soon after a provider error (at most once a minute)."""
    if not enabled():
        return
    log.warning("Pipeline guardian on: a check every %d min", INTERVAL_S // 60)
    stop.wait(90)                       # let start-up finish (sweeps, requeues)
    while not stop.is_set():
        try:
            run_once()
        except Exception:  # noqa: BLE001
            log.exception("Pipeline guardian run failed")
        woke = _wake.wait(INTERVAL_S)
        _wake.clear()
        if woke:
            stop.wait(60)               # a burst of errors makes one run, not many


def _cli():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check", "incidents", "proposals"])
    ap.add_argument("--no-email", action="store_true")
    a = ap.parse_args()
    if a.cmd == "check":
        res = run_once(send_alert=(lambda s, t: False) if a.no_email else None)
        print(json.dumps(res, indent=1, default=str))
    elif a.cmd == "incidents":
        print(json.dumps(incidents("all"), indent=1, default=str))
    else:
        print(json.dumps(proposals(), indent=1, default=str))


if __name__ == "__main__":
    _cli()
