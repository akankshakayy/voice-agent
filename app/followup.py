"""Follow-up agent: nothing from a call is forgotten (docs/FOLLOW_UP_AGENT.md, harness/skills/follow_up_agent.md).

Every hour (and about a minute after a call ends) it checks, in plain code:
  - overdue tickets: open / in progress past their SLA (restarted on a reopen);
  - overdue open items: what the voice agent noted as pending in a call, past the due time said in the call;
  - repeat issues: the same CSP raising the same issue category for the 3rd time within 30 days.
Each finding is a flag (table followup_flags) that clears by itself when the finding is gone. It writes nothing else:
closing a ticket (duplicates of a repeat issue) is only ever written to followup_proposals (waiting_approval).

Off unless FOLLOWUP_ENABLED=1. No model, no network (an optional daily digest to each RM goes through the mailer,
only with FOLLOWUP_EMAIL=1).

For the voice agent (a later change, not wired in): repeat_count(csp_id, category) says how often the CSP raised the
issue in the window, so a 3rd raise can be escalated at once.

    python -m app.followup check [--no-email]     # one run now against DATA_DIR's database
    python -m app.followup flags
"""
import calendar
import hashlib
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import db

log = logging.getLogger("eko.followup")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL_FILE = os.path.join(ROOT, "harness", "skills", "follow_up_agent.md")
TZ = ZoneInfo(os.environ.get("RECORDINGS_TZ", "Asia/Kolkata"))


def _env_f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


INTERVAL_S = _env_f("FOLLOWUP_INTERVAL_S", 3600)
REPEAT_N = int(_env_f("FOLLOWUP_REPEAT_N", 3))               # the 3rd raise of an issue...
REPEAT_DAYS = _env_f("FOLLOWUP_REPEAT_DAYS", 30)             # ...within this many days
ITEM_DAYS = _env_f("FOLLOWUP_ITEM_DAYS", 14)                 # an overdue open item stays flagged this long
DEFAULT_SLA_H = 24
NOT_AN_ISSUE = {"ticket_status", "general_query", "unclassified", "off_tree", "", None}
OPEN = ("open", "in_progress")
DONE = ("resolved", "closed")
GATED = ("close_ticket", "downgrade_ticket")
DIGEST_HOURS = (10, 19)                                       # the RM digest goes out in calling hours, Mon-Sat

SCHEMA = """
CREATE TABLE IF NOT EXISTS followup_flags (      -- one per finding (app/followup.py); clears when the finding is gone
    id INTEGER PRIMARY KEY, kind TEXT, key TEXT, status TEXT,     -- kind: overdue_ticket | overdue_item | repeat_issue
    csp_id INTEGER, rm_id INTEGER, ticket_id INTEGER, call_id INTEGER, category TEXT, due_at REAL, count INTEGER,
    evidence_json TEXT, opened_at REAL, last_seen_at REAL, cleared_at REAL, cleared_reason TEXT,
    skill_version TEXT, agent_version TEXT, notified_at REAL
);
CREATE INDEX IF NOT EXISTS followup_flags_key ON followup_flags(key, status);
CREATE INDEX IF NOT EXISTS followup_flags_rm ON followup_flags(rm_id, status);
CREATE TABLE IF NOT EXISTS followup_proposals (  -- gated actions, never executed by the follow-up agent
    id INTEGER PRIMARY KEY, flag_id INTEGER, action TEXT, ticket_id INTEGER, params_json TEXT, reason TEXT,
    status TEXT, created_at REAL, decided_at REAL, decided_by TEXT
);
CREATE TABLE IF NOT EXISTS followup_runs (
    id INTEGER PRIMARY KEY, at REAL, findings INTEGER, opened INTEGER, cleared INTEGER, took_ms INTEGER,
    trigger TEXT, error TEXT
);
CREATE TABLE IF NOT EXISTS followup_digests (    -- last digest per RM (at most one a day)
    rm_id INTEGER PRIMARY KEY, sent_at REAL, flags INTEGER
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
    return os.environ.get("FOLLOWUP_ENABLED", "").strip().lower() in ("1", "on", "true", "yes")


def _flag_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "on", "true", "yes")


# ---------------------------------------------------------------- skill file and version

def load_skill(path: str = SKILL_FILE) -> dict:
    """Front matter of the skill file ({"skill_version": "2", ...}) and its body."""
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
_VERSION = {"v": None, "done": False}


def agent_version() -> str | None:
    if not _VERSION["done"]:
        try:
            from harness.versions import version
            _VERSION["v"] = version("follow_up_agent")
        except Exception:  # noqa: BLE001 - the harness folder may not be in the image
            _VERSION["v"] = None
        _VERSION["done"] = True
    return _VERSION["v"]


# ---------------------------------------------------------------- categories and SLA

def _sla_hours(category: str | None) -> float | None:
    """SLA hours of a category: None for no due time (0 h, e.g. ticket_status)."""
    try:
        from .taxonomy import CATEGORIES
        h = (CATEGORIES.get(category) or {}).get("sla_hours", DEFAULT_SLA_H)
    except Exception:  # noqa: BLE001
        h = DEFAULT_SLA_H
    return None if not h else float(h)


def issue_category(t: dict) -> str | None:
    """The ticket's issue category: the RM's confirmed one when set."""
    return t.get("rm_category") or t.get("category")


def ticket_due(t: dict, events: list[dict]) -> tuple[float | None, float | None]:
    """(due time, reopened_at) of a ticket, by the rules in the skill file."""
    created = t.get("created_at")
    if t.get("sla_due_at") is not None and created is not None:
        length = t["sla_due_at"] - created
        due = t["sla_due_at"]
    else:
        h = 4.0 if t.get("escalated") and t.get("category") != "fraud_report" else _sla_hours(t.get("category"))
        if h is None or created is None:
            return None, None
        length, due = h * 3600, created + h * 3600
    if length <= 0:
        return None, None
    reopened, was_done = None, False
    for e in sorted(events, key=lambda e: e["ts"] or 0):
        a = e.get("action") or ""
        if a in ("status:resolved", "status:closed"):
            was_done = True
        elif a in ("status:open", "status:in_progress") and was_done:
            reopened, was_done = e["ts"], False
    if reopened is not None:
        due = reopened + length
    return due, reopened


# ---------------------------------------------------------------- due text of an open item

_WEEKDAYS = {"mon": 0, "monday": 0, "somvar": 0, "tue": 1, "tues": 1, "tuesday": 1, "mangalvar": 1,
             "wed": 2, "wednesday": 2, "budhvar": 2, "thu": 3, "thur": 3, "thurs": 3, "thursday": 3, "guruvar": 3,
             "fri": 4, "friday": 4, "shukravar": 4, "sat": 5, "saturday": 5, "shanivar": 5,
             "sun": 6, "sunday": 6, "ravivar": 6}
_MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
_MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_name) if m})
_VAGUE = re.compile(r"\b(soon|asap|as soon as|jaldi|turant|immediately|later|baad me|pending|not said|unknown|tbd|"
                    r"no date)\b")


def _eod(d: datetime) -> datetime:
    return d.replace(hour=23, minute=59, second=59, microsecond=0)


def _clock(text: str) -> tuple[int, int] | None:
    """A clock time in the text: '5 pm', '5:30 pm', '17:00', '5 baje' (1-7 baje = pm, calling hours)."""
    m = re.search(r"\b(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)", text)
    if m:
        h, mi = int(m.group(1)) % 12, int(m.group(2) or 0)
        if m.group(3).startswith("p"):
            h += 12
        return (h, mi) if h < 24 and mi < 60 else None
    m = re.search(r"\b(\d{1,2})[:.](\d{2})\b", text)
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"\b(\d{1,2})\s*baje\b", text)
    if m:
        h = int(m.group(1))
        return (h + 12 if 1 <= h <= 7 else h, 0) if h < 24 else None
    return None


def parse_due(text: str | None, base_ts: float) -> float | None:
    """When an open item is due, from its `due` text, relative to the end of the call (IST). None = no due time."""
    if not text or base_ts is None:
        return None
    t = " " + str(text).lower().replace(",", " ").strip() + " "
    if _VAGUE.search(t) and not re.search(r"\d", t):
        return None
    base = datetime.fromtimestamp(base_ts, TZ)
    clk = _clock(t)

    def at_day(d: datetime) -> float:
        if clk:
            return d.replace(hour=clk[0], minute=clk[1], second=0, microsecond=0).timestamp()
        return _eod(d).timestamp()

    # relative amounts
    m = re.search(r"\b(\d+(?:\.\d+)?)\s*(h|hr|hrs|hour|hours|ghante|ghanta)\b", t)
    if m:
        return base_ts + float(m.group(1)) * 3600
    m = re.search(r"\b(\d+)\s*(min|mins|minute|minutes)\b", t)
    if m:
        return base_ts + int(m.group(1)) * 60
    m = re.search(r"\b(\d+|a|one|two|three)\s*(working\s+)?(day|days|din)\b", t)
    if m:
        n = {"a": 1, "one": 1, "two": 2, "three": 3}.get(m.group(1)) or int(m.group(1))
        return _eod(base + timedelta(days=n)).timestamp()
    m = re.search(r"\b(\d+|a|one|two)\s*(week|weeks|hafte|hafta)\b", t)
    if m:
        n = {"a": 1, "one": 1, "two": 2}.get(m.group(1)) or int(m.group(1))
        return _eod(base + timedelta(days=7 * n)).timestamp()
    if re.search(r"\bnext week\b|\bagle hafte\b", t):
        sat = base + timedelta(days=(5 - base.weekday()) % 7 + 7)
        return _eod(sat).timestamp()
    if re.search(r"\b(month end|end of (the )?month|mahine ke ant)\b", t):
        last = calendar.monthrange(base.year, base.month)[1]
        return _eod(base.replace(day=last)).timestamp()
    # dates
    m = re.search(r"\b(20\d\d)-(\d{1,2})-(\d{1,2})\b", t)
    if m:
        return _date(int(m.group(1)), int(m.group(2)), int(m.group(3)), at_day)
    m = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", t)
    if m:
        y = int(m.group(3)) if m.group(3) else None
        y = (2000 + y if y and y < 100 else y) or _year_for(base, int(m.group(2)), int(m.group(1)))
        return _date(y, int(m.group(2)), int(m.group(1)), at_day)
    mon = "|".join(sorted(_MONTHS, key=len, reverse=True))
    m = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:of\s+)?({mon})\b", t) or None
    if m:
        d, mo = int(m.group(1)), _MONTHS[m.group(2)]
    else:
        m = re.search(rf"\b({mon})\s*(\d{{1,2}})(?:st|nd|rd|th)?\b", t)
        d, mo = (int(m.group(2)), _MONTHS[m.group(1)]) if m else (None, None)
    if d:
        return _date(_year_for(base, mo, d), mo, d, at_day)
    # a day of the month alone ("20th", "20th of this month", "20 tarikh"): this month, or next if it has passed
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)\b|\b(\d{1,2})\s*(?:tarikh|taarikh|tareekh)\b|"
                  r"\b(\d{1,2})\s*(?:of\s+)?(?:this|the)\s+month\b", t)
    if m:
        d = int(next(g for g in m.groups() if g))
        y, mo = base.year, base.month
        if d < base.day:
            y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
        if 1 <= d <= calendar.monthrange(y, mo)[1]:
            return _date(y, mo, d, at_day)
    # named days
    if re.search(r"\b(day after tomorrow|parso|parson)\b", t):
        return at_day(base + timedelta(days=2))
    if re.search(r"\b(tomorrow|tmrw|kal|next day)\b", t):
        return at_day(base + timedelta(days=1))
    if re.search(r"\b(today|aaj|tonight|eod|end of (the )?day|this evening|shaam)\b", t):
        return at_day(base)
    for w, i in sorted(_WEEKDAYS.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"\b{w}\b", t):
            return at_day(base + timedelta(days=(i - base.weekday()) % 7))
    if clk:                                      # a clock time alone: today, or tomorrow if it has passed
        d = base.replace(hour=clk[0], minute=clk[1], second=0, microsecond=0)
        return (d if d.timestamp() >= base_ts else d + timedelta(days=1)).timestamp()
    return None


def _year_for(base: datetime, month: int, day: int) -> int:
    """A date without a year: this year, or next year when it would be more than ~6 months in the past."""
    try:
        d = base.replace(month=month, day=day)
    except ValueError:
        return base.year
    return base.year + 1 if (base - d).days > 183 else base.year


def _date(y, mo, d, at_day) -> float | None:
    try:
        return at_day(datetime(y, mo, d, tzinfo=TZ))
    except ValueError:
        return None


def _norm(s: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", (s or "").lower())).strip()


def _is_ticket_item(o: dict) -> bool:
    return bool(re.match(r"\s*ticket\s+eko-", (o.get("item") or "").lower()))


# ---------------------------------------------------------------- the checks

def _sim_filter(alias: str = "c") -> str:
    return "" if _flag_env("FOLLOWUP_INCLUDE_SIMULATED") else f" AND COALESCE({alias}.simulated, 0)=0"


def _tickets() -> list[dict]:
    return db.q(f"""SELECT t.*, COALESCE(s.rm_id, t.rm_id) owner_rm FROM tickets t LEFT JOIN calls c ON c.id=t.call_id
                    LEFT JOIN csps s ON s.id=t.csp_id WHERE 1=1{_sim_filter()}""")


def _events() -> dict:
    out = {}
    for e in db.q("SELECT ticket_id, ts, action FROM ticket_events WHERE action LIKE 'status:%' ORDER BY ts"):
        out.setdefault(e["ticket_id"], []).append(e)
    return out


def check_overdue_tickets(now: float, tickets: list[dict], events: dict) -> list[dict]:
    out = []
    for t in tickets:
        if t["status"] not in OPEN:
            continue
        due, reopened = ticket_due(t, events.get(t["id"], []))
        if due is None or now <= due:
            continue
        out.append({"kind": "overdue_ticket", "key": f"overdue_ticket|{t['id']}", "csp_id": t["csp_id"],
                    "rm_id": t["owner_rm"], "ticket_id": t["id"], "call_id": t["call_id"],
                    "category": issue_category(t), "due_at": due, "count": None,
                    "evidence": {"ticket_no": t["ticket_no"], "status": t["status"], "priority": t["priority"],
                                 "escalated": bool(t["escalated"]), "due_at": due, "reopened_at": reopened,
                                 "hours_overdue": round((now - due) / 3600, 1)}})
    return out


def check_overdue_items(now: float, tickets: list[dict]) -> list[dict]:
    t_by_id = {t["id"]: t for t in tickets}
    calls = db.q(f"""SELECT c.id, c.csp_id, c.rm_id, c.started_at, c.ended_at, c.ticket_id, c.open_items_json,
                     COALESCE(s.rm_id, c.rm_id) owner_rm FROM calls c LEFT JOIN csps s ON s.id=c.csp_id
                     WHERE c.status='ended' AND c.open_items_json IS NOT NULL AND c.open_items_json NOT IN ('', '[]')
                     AND COALESCE(c.ended_at, c.started_at) >= ?{_sim_filter()}
                     ORDER BY COALESCE(c.ended_at, c.started_at)""", (now - (REPEAT_DAYS + ITEM_DAYS) * 86400,))
    latest = {}                       # (csp, item text) -> the latest mention
    for c in calls:
        base = c["ended_at"] or c["started_at"]
        if base is None or base > now:
            continue
        try:
            items = json.loads(c["open_items_json"]) or []
        except ValueError:
            continue
        for i, o in enumerate(items if isinstance(items, list) else []):
            if not isinstance(o, dict) or not o.get("item") or _is_ticket_item(o):
                continue
            k = (c["csp_id"] if c["csp_id"] is not None else f"call{c['id']}", _norm(o["item"]))
            latest[k] = (c, i, o, base)
    out = []
    for (_csp, _txt), (c, i, o, base) in latest.items():
        due = parse_due(o.get("due"), base)
        if due is None or now <= due or now - due > ITEM_DAYS * 86400:
            continue
        owner = (o.get("owner") or "").strip().upper()
        tk = t_by_id.get(c["ticket_id"])
        if owner in ("RM", "EKO") and tk and tk["status"] in DONE:
            continue
        h = hashlib.sha1(_norm(o["item"]).encode()).hexdigest()[:8]
        out.append({"kind": "overdue_item", "key": f"overdue_item|{c['id']}|{i}|{h}", "csp_id": c["csp_id"],
                    "rm_id": c["owner_rm"], "ticket_id": c["ticket_id"], "call_id": c["id"], "category": None,
                    "due_at": due, "count": None,
                    "evidence": {"item": (o.get("item") or "")[:160], "owner": owner or None, "due_text": o.get("due"),
                                 "due_at": due, "item_index": i, "hours_overdue": round((now - due) / 3600, 1)}})
    return out


def raises(now: float, tickets: list[dict] | None = None, csp_id: int | None = None) -> list[dict]:
    """Every raise of an issue in the window: {csp_id, category, at, call_id, ticket_id, via}."""
    tickets = tickets if tickets is not None else _tickets()
    lo = now - REPEAT_DAYS * 86400
    out, seen = [], set()
    for t in sorted(tickets, key=lambda t: t["created_at"] or 0):
        cat = issue_category(t)
        if t["csp_id"] is None or cat in NOT_AN_ISSUE or (csp_id is not None and t["csp_id"] != csp_id):
            continue
        if not (t["created_at"] is not None and lo <= t["created_at"] <= now):
            continue
        k = (t["call_id"] if t["call_id"] is not None else f"t{t['id']}", cat)
        if k in seen:
            continue
        seen.add(k)
        out.append({"csp_id": t["csp_id"], "category": cat, "at": t["created_at"], "call_id": t["call_id"],
                    "ticket_id": t["id"], "rm_id": t["owner_rm"], "via": "ticket"})
    # status calls about a ticket that was open at the time
    args = [lo, now] + ([csp_id] if csp_id is not None else [])
    chases = db.q(f"""SELECT c.id, c.csp_id, c.started_at FROM calls c WHERE c.ticket_id IS NULL AND c.intent='ticket_status'
                      AND c.csp_id IS NOT NULL AND c.started_at BETWEEN ? AND ?
                      {'AND c.csp_id=?' if csp_id is not None else ''}{_sim_filter()}""", tuple(args))
    by_csp = {}
    for t in tickets:
        by_csp.setdefault(t["csp_id"], []).append(t)
    for c in chases:
        at = c["started_at"]
        open_then = [t for t in by_csp.get(c["csp_id"], [])
                     if t["created_at"] is not None and t["created_at"] < at
                     and (t["closed_at"] is None or t["closed_at"] > at) and issue_category(t) not in NOT_AN_ISSUE]
        if not open_then:
            continue
        t = max(open_then, key=lambda t: t["created_at"])
        out.append({"csp_id": c["csp_id"], "category": issue_category(t), "at": at, "call_id": c["id"],
                    "ticket_id": t["id"], "rm_id": t["owner_rm"], "via": "status_call"})
    return out


def check_repeats(now: float, tickets: list[dict]) -> list[dict]:
    groups = {}
    for r in raises(now, tickets):
        groups.setdefault((r["csp_id"], r["category"]), []).append(r)
    out = []
    for (csp, cat), rs in groups.items():
        if len(rs) < REPEAT_N:
            continue
        rs.sort(key=lambda r: r["at"])
        open_t = sorted(t["id"] for t in tickets
                        if t["csp_id"] == csp and issue_category(t) == cat and t["status"] in OPEN)
        out.append({"kind": "repeat_issue", "key": f"repeat_issue|{csp}|{cat}", "csp_id": csp, "rm_id": rs[-1]["rm_id"],
                    "ticket_id": rs[-1]["ticket_id"], "call_id": rs[-1]["call_id"], "category": cat, "due_at": None,
                    "count": len(rs),
                    "evidence": {"raises": [{"at": r["at"], "via": r["via"], "ticket_id": r["ticket_id"],
                                             "call_id": r["call_id"]} for r in rs],
                                 "window_days": REPEAT_DAYS, "open_tickets": open_t}})
    return out


def findings(now: float) -> list[dict]:
    tickets = _tickets()
    return (check_overdue_tickets(now, tickets, _events()) + check_overdue_items(now, tickets)
            + check_repeats(now, tickets))


# ---------------------------------------------------------------- read function for the voice agent

def repeat_count(csp_id: int | None, category: str | None, now: float | None = None) -> int:
    """How many times this CSP raised this issue category in the last FOLLOWUP_REPEAT_DAYS (tickets, and status calls
    about an open ticket of the category). The voice agent may escalate at once when this is REPEAT_N - 1 or more
    before the new raise (a later voice-agent change; not wired in). Read-only; 0 when unknown."""
    if csp_id is None or category in NOT_AN_ISSUE:
        return 0
    now = now or time.time()
    try:
        return sum(r["category"] == category for r in raises(now, csp_id=csp_id))
    except Exception:  # noqa: BLE001 - a read helper never breaks a call
        log.exception("repeat_count failed")
        return 0


def is_repeat(csp_id: int | None, category: str | None, now: float | None = None) -> bool:
    """True when a NEW raise of this issue now would be the REPEAT_N-th (or later) in the window."""
    return repeat_count(csp_id, category, now) + 1 >= REPEAT_N


# ---------------------------------------------------------------- run

_run_lock = threading.Lock()
_wake = threading.Event()


def propose(flag_id: int, action: str, ticket_id: int, params: dict, reason: str, now: float) -> bool:
    """A gated action written for ops to approve: never executed here. One open proposal per action and ticket."""
    assert action in GATED
    if db.q("SELECT id FROM followup_proposals WHERE action=? AND ticket_id=? AND status='waiting_approval'",
            (action, ticket_id), one=True):
        return False
    db.x("""INSERT INTO followup_proposals(flag_id, action, ticket_id, params_json, reason, status, created_at)
            VALUES(?,?,?,?,?, 'waiting_approval', ?)""", (flag_id, action, ticket_id, json.dumps(params), reason, now))
    return True


def run_once(now: float | None = None, send_mail=None, trigger: str = "hourly") -> dict:
    """All checks, then flags (open / cleared) and proposals; an RM digest only with FOLLOWUP_EMAIL=1.
    `send_mail(to, subject, text)` is injected by tests."""
    ensure_schema()
    now = now or time.time()
    t0 = time.perf_counter()
    with _run_lock:
        found = findings(now)
        open_rows = {r["key"]: r for r in db.q("SELECT * FROM followup_flags WHERE status='open'")}
        opened, seen = [], set()
        for f in found:
            seen.add(f["key"])
            ev = json.dumps(f["evidence"], default=str)
            if f["key"] in open_rows:
                r = open_rows[f["key"]]
                db.update("followup_flags", r["id"], last_seen_at=now, evidence_json=ev, count=f["count"],
                          due_at=f["due_at"], rm_id=f["rm_id"], ticket_id=f["ticket_id"], call_id=f["call_id"])
                fid = r["id"]
            else:
                fid = db.x("""INSERT INTO followup_flags(kind, key, status, csp_id, rm_id, ticket_id, call_id, category,
                              due_at, count, evidence_json, opened_at, last_seen_at, skill_version, agent_version)
                              VALUES(?,?, 'open', ?,?,?,?,?,?,?,?,?,?,?,?)""",
                           (f["kind"], f["key"], f["csp_id"], f["rm_id"], f["ticket_id"], f["call_id"], f["category"],
                            f["due_at"], f["count"], ev, now, now, SKILL.get("skill_version"), agent_version()))
                opened.append(fid)
            if f["kind"] == "repeat_issue" and len(f["evidence"]["open_tickets"]) >= 2:
                keep = max(f["evidence"]["open_tickets"])
                for tid in f["evidence"]["open_tickets"]:
                    if tid != keep:
                        propose(fid, "close_ticket", tid, {"duplicate_of": keep, "category": f["category"]},
                                f"Same issue raised {f['count']} times: close as a duplicate of ticket {keep}", now)
        cleared = 0
        for k, r in open_rows.items():
            if k not in seen:
                db.update("followup_flags", r["id"], status="cleared", cleared_at=now, cleared_reason=_why_cleared(r))
                cleared += 1
        # proposals whose ticket is no longer open are moot (never executed either way)
        for p in db.q("""SELECT p.id FROM followup_proposals p JOIN tickets t ON t.id=p.ticket_id
                         WHERE p.status='waiting_approval' AND t.status NOT IN ('open', 'in_progress')"""):
            db.update("followup_proposals", p["id"], status="moot", decided_at=now, decided_by="follow-up agent")
        mailed = digest(now, send_mail) if _flag_env("FOLLOWUP_EMAIL") else 0
        took = int((time.perf_counter() - t0) * 1000)
        db.x("INSERT INTO followup_runs(at, findings, opened, cleared, took_ms, trigger) VALUES(?,?,?,?,?,?)",
             (now, len(found), len(opened), cleared, took, trigger))
        db.x("DELETE FROM followup_runs WHERE at < ?", (now - 30 * 86400,))
    if opened:
        log.info("Follow-up agent: %d new flag(s)", len(opened))
    return {"findings": len(found), "opened": opened, "cleared": cleared, "mailed": mailed}


def _why_cleared(r: dict) -> str:
    if r["kind"] == "overdue_ticket":
        t = db.q("SELECT status FROM tickets WHERE id=?", (r["ticket_id"],), one=True)
        return f"ticket {t['status']}" if t else "ticket gone"
    if r["kind"] == "overdue_item":
        return "item replaced, done or past the flag window"
    return "fewer raises in the window"


def digest(now: float, send_mail=None) -> int:
    """One email a day per RM with their flags opened since the last digest (Mon-Sat, calling hours). Ticket numbers,
    categories, CSP codes and counts; never call text or phone numbers."""
    d = datetime.fromtimestamp(now, TZ)
    if d.weekday() == 6 or not (DIGEST_HOURS[0] <= d.hour < DIGEST_HOURS[1]):
        return 0
    if send_mail is None:
        from . import mailer
        if not mailer.configured():
            return 0
        send_mail = mailer.send
    sent = 0
    for rm in db.q("SELECT DISTINCT rm_id FROM followup_flags WHERE status='open' AND notified_at IS NULL AND rm_id IS NOT NULL"):
        rid = rm["rm_id"]
        last = db.q("SELECT sent_at FROM followup_digests WHERE rm_id=?", (rid,), one=True)
        if last and now - last["sent_at"] < 20 * 3600:
            continue
        to = (db.q("SELECT email FROM users WHERE rm_id=? AND email IS NOT NULL", (rid,), one=True)
              or db.q("SELECT email FROM rms WHERE id=? AND email IS NOT NULL", (rid,), one=True) or {}).get("email")
        if not to:
            continue
        rows = flags("open", rm_id=rid, limit=200)
        new = [r for r in rows if not r.get("notified_at")]
        if not new:
            continue
        try:
            ok = send_mail(to, f"Sahayak follow-up: {len(new)} new item(s) for your CSPs", digest_text(new))
        except Exception:  # noqa: BLE001
            log.exception("Follow-up digest failed")
            ok = False
        if ok is False:
            continue
        for r in new:
            db.update("followup_flags", r["id"], notified_at=now)
        db.x("INSERT OR REPLACE INTO followup_digests(rm_id, sent_at, flags) VALUES(?,?,?)", (rid, now, len(new)))
        sent += 1
    return sent


def digest_text(rows: list[dict]) -> str:
    names = {"overdue_ticket": "Overdue ticket", "overdue_item": "Overdue open item", "repeat_issue": "Raised again"}
    lines = []
    for r in rows:
        what = names.get(r["kind"], r["kind"])
        if r["kind"] == "repeat_issue":
            lines.append(f"- {what}: CSP {r.get('csp_code') or r['csp_id']}, {r['category']}, {r['count']} times in "
                         f"{int(REPEAT_DAYS)} days")
        elif r["kind"] == "overdue_ticket":
            lines.append(f"- {what}: {r.get('ticket_no') or r['ticket_id']} (CSP {r.get('csp_code') or r['csp_id']}, "
                         f"{r['category']}), {r['evidence'].get('hours_overdue')} h past due")
        else:
            lines.append(f"- {what}: CSP {r.get('csp_code') or r['csp_id']}, owner {r['evidence'].get('owner') or '-'}, "
                         f"{r['evidence'].get('hours_overdue')} h past due (call {r['call_id']})")
    return "\n".join(lines + ["", "Details on the RM page (Follow-up)."])


# ---------------------------------------------------------------- reading (API)

def flags(status: str | None = "open", rm_id: int | None = None, kind: str | None = None, limit: int = 200) -> list[dict]:
    """Flags with ticket number and CSP code/name. rm_id scopes to that RM's CSPs (the CSP's current RM)."""
    ensure_schema()
    where, args = ["1=1"], []
    if status and status != "all":
        where.append("f.status=?"); args.append(status)
    if kind:
        where.append("f.kind=?"); args.append(kind)
    if rm_id is not None:
        where.append("COALESCE(s.rm_id, f.rm_id)=?"); args.append(rm_id)
    rows = db.q(f"""SELECT f.*, t.ticket_no, t.status ticket_status, s.csp_code, s.name csp_name,
                    COALESCE(s.rm_id, f.rm_id) owner_rm
                    FROM followup_flags f LEFT JOIN tickets t ON t.id=f.ticket_id LEFT JOIN csps s ON s.id=f.csp_id
                    WHERE {' AND '.join(where)} ORDER BY f.opened_at DESC LIMIT ?""", (*args, int(limit)))
    for r in rows:
        r["evidence"] = json.loads(r.pop("evidence_json") or "{}")
    return rows


def proposals(status: str | None = None, limit: int = 200) -> list[dict]:
    ensure_schema()
    where, args = ("WHERE p.status=?", (status,)) if status else ("", ())
    rows = db.q(f"""SELECT p.*, t.ticket_no FROM followup_proposals p LEFT JOIN tickets t ON t.id=p.ticket_id {where}
                    ORDER BY p.created_at DESC LIMIT ?""", (*args, int(limit)))
    for r in rows:
        r["params"] = json.loads(r.pop("params_json") or "{}")
    return rows


def status() -> dict:
    ensure_schema()
    last = db.q("SELECT at, findings, took_ms, trigger FROM followup_runs ORDER BY at DESC LIMIT 1", one=True)
    return {"enabled": enabled(), "last_run": last, "skill_version": SKILL.get("skill_version"),
            "agent_version": agent_version(), "repeat_n": REPEAT_N, "repeat_days": REPEAT_DAYS}


# ---------------------------------------------------------------- background loop (started by app.main)

def note_call_ended(call_id: int | None = None):
    """Called when a call ends (app/integrations.call_ended): a run about a minute later."""
    if enabled():
        _wake.set()


def loop(stop: threading.Event):
    """Every INTERVAL_S, and about a minute after a call ends (at most once a minute)."""
    if not enabled():
        return
    log.warning("Follow-up agent on: a check every %d min", INTERVAL_S // 60)
    stop.wait(120)
    trigger = "start"
    while not stop.is_set():
        try:
            run_once(trigger=trigger)
        except Exception:  # noqa: BLE001
            log.exception("Follow-up run failed")
        woke = _wake.wait(INTERVAL_S)
        _wake.clear()
        trigger = "call_ended" if woke else "hourly"
        if woke:
            stop.wait(60)


def _cli():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check", "flags", "proposals"])
    ap.add_argument("--no-email", action="store_true")
    a = ap.parse_args()
    if a.cmd == "check":
        print(json.dumps(run_once(send_mail=(lambda *x: False) if a.no_email else None, trigger="cli"), indent=1))
    elif a.cmd == "flags":
        print(json.dumps(flags("all"), indent=1, default=str))
    else:
        print(json.dumps(proposals(), indent=1, default=str))


if __name__ == "__main__":
    _cli()
