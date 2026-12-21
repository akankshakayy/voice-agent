"""Insights agent: the weekly report (docs/INSIGHTS_AGENT.md, harness/skills/insights_agent.md).

Every Monday morning it writes a DRAFT report on the last full week (Monday 00:00 to Monday 00:00, India time) for
the product owner and their manager: calls, tickets, top issues, pipeline health, agent quality (feedback and the
harness's test results), what changed (releases) and its effect.

How it stays right:
- Code computes every number. Each figure keeps the query (or file and selector) that produced it, so a checker can
  run it again: `recheck()` (done at generation; the result is stored with the report).
- Totals only. No call text, no CSP names, numbers or codes, no per-person rows. `pii_scan()` checks the finished
  text by code against the database (phone-like strings, every CSP's name, shop name, code and phone, and 6-word
  runs of any call text from the weeks covered) before a report can be approved, and again before it is sent.
- A model only writes the short summary around the fixed numbers, and only when INSIGHTS_WRITER names a free model
  chain (default: template sentences, no model). Every sentence it writes is checked: a number that is not one of
  the computed figures, or anything the PII scan finds, drops the sentence; too few left -> the template summary.
  Never the Claude CLI on the server; no paid API.
- Status draft -> approved -> sent. Only the product owner (PRODUCT_OWNER_EMAILS, else the first of ADMIN_EMAILS,
  and an admin) approves, and sending refuses anything not approved, or changed since it was approved.

Off unless INSIGHTS_ENABLED=1 (the Monday draft). The API and `python -m app.insights draft` work regardless.

    python -m app.insights draft [--week 2026-12-14]     # build (or rebuild) the draft for a week
    python -m app.insights show <id>
"""
import hashlib
import json
import logging
import os
import re
import statistics
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import db

log = logging.getLogger("eko.insights")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL_FILE = os.path.join(ROOT, "harness", "skills", "insights_agent.md")
RELEASES_FILE = os.path.join(ROOT, "harness", "releases.jsonl")     # release-gate decisions with their measures
DEPLOYS_FILE = os.path.join(ROOT, "harness", "deploys.jsonl")       # one row per deploy (release, ts, versions)
DEPLOYED_FILE = os.path.join(ROOT, "harness", "deployed.json")      # the release now live (gate --mark-deployed)
TZ = ZoneInfo(os.environ.get("INSIGHTS_TZ") or os.environ.get("RECORDINGS_TZ") or "Asia/Kolkata")
WEEK = 7 * 86400
TOP_N = 5
APPROVAL_WEEKS = 4          # the product owner approves every report for at least this many sent weeks
DEFAULT_CHAIN = "groq:qwen/qwen3.8-27b,gemini:gemini-2.5-flash,ollama:gpt-oss:20b"
MIN_MODEL_SENTENCES = 2     # fewer checked sentences left from the model -> the template summary

SCHEMA = """
CREATE TABLE IF NOT EXISTS insights_reports (       -- one weekly report per week (app/insights.py)
    id INTEGER PRIMARY KEY, week_start TEXT UNIQUE, start_ts REAL, end_ts REAL,
    status TEXT,                -- draft | approved | sent | rejected
    created_at REAL, generated_by TEXT, figures_json TEXT, summary_json TEXT, text TEXT, text_hash TEXT,
    writer TEXT, writer_note TEXT, checks_json TEXT, skill_version TEXT, agent_version TEXT,
    approved_by TEXT, approved_at REAL, approved_hash TEXT, rejected_by TEXT, rejected_at REAL, reject_note TEXT,
    sent_at REAL, sent_to TEXT, send_error TEXT
);
CREATE TABLE IF NOT EXISTS insights_events (        -- every generate / approve / reject / send attempt (audit)
    id INTEGER PRIMARY KEY, ts REAL, report_id INTEGER, action TEXT, actor TEXT, ok INTEGER, note TEXT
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
    return os.environ.get("INSIGHTS_ENABLED", "").strip().lower() in ("1", "on", "true", "yes")


# ---------------------------------------------------------------- skill file and version

def load_skill(path: str = SKILL_FILE) -> dict:
    """Front matter of the skill file and its body: the agent's standing instructions. The 'Writing rules' section
    goes into the model's prompt; the learning agent may propose edits (medium tier)."""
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
        return version("insights_agent")
    except Exception:  # noqa: BLE001 - the harness folder may be missing
        return None


def _writing_rules() -> str:
    m = re.search(r"## Writing rules\n(.*?)(?:\n## |\Z)", SKILL.get("body") or "", re.S)
    return m.group(1).strip() if m else ""


# ---------------------------------------------------------------- weeks

def week_bounds(week_start: str) -> tuple[float, float]:
    d = datetime.strptime(week_start, "%Y-%m-%d").replace(tzinfo=TZ)
    if d.weekday() != 0:
        raise ValueError("a report week starts on a Monday")
    return d.timestamp(), (d + timedelta(days=7)).timestamp()


def last_full_week(now: float | None = None) -> str:
    d = datetime.fromtimestamp(now or time.time(), TZ)
    monday = (d - timedelta(days=d.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return (monday - timedelta(days=7)).strftime("%Y-%m-%d")


def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%d %b %Y")


# ---------------------------------------------------------------- figures (every number, with its source)

def _table(name: str) -> bool:
    return bool(db.q("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)))


def _cols(table: str) -> set:
    return {r["name"] for r in db.q(f"PRAGMA table_info({table})")} if _table(table) else set()


def run_sql(sql: str, args: list, reduce: str = "scalar"):
    rows = db.q(sql, tuple(args))
    if reduce == "median":
        vals = [list(r.values())[0] for r in rows if list(r.values())[0] is not None]
        return round(statistics.median(vals), 1) if vals else None
    if not rows:
        return None
    v = list(rows[0].values())[0]
    return round(v, 1) if isinstance(v, float) else v


def _pct(a, b):
    return round(100.0 * a / b, 1) if (a is not None and b) else None


def _diff(a, b):
    return None if a is None or b is None else round(a - b, 1) if isinstance(a, float) or isinstance(b, float) else a - b


DERIVED = {"pct": _pct, "diff": _diff}


class Figures:
    def __init__(self):
        self.items: list[dict] = []
        self.by_key: dict = {}

    def _add(self, f: dict) -> dict:
        if f["key"] in self.by_key:
            raise ValueError(f"duplicate figure {f['key']}")
        self.items.append(f)
        self.by_key[f["key"]] = f
        return f

    def sql(self, key, section, label, sql, args=(), unit="count", reduce="scalar"):
        return self._add({"key": key, "section": section, "label": label, "unit": unit,
                          "value": run_sql(sql, list(args), reduce), "source": {"sql": " ".join(sql.split()),
                                                                                  "args": list(args), "reduce": reduce}})

    def derived(self, key, section, label, op, a, b, unit=None):
        va, vb = self.by_key[a]["value"], self.by_key[b]["value"]
        return self._add({"key": key, "section": section, "label": label,
                          "unit": unit or ("pct" if op == "pct" else self.by_key[a]["unit"]),
                          "value": DERIVED[op](va, vb), "source": {"derived": op, "of": [a, b]}})

    def file(self, key, section, label, value, path, select, unit="measure"):
        return self._add({"key": key, "section": section, "label": label, "unit": unit, "value": value,
                          "source": {"file": os.path.relpath(path, ROOT) if path.startswith(ROOT) else path,
                                     "select": select}})


def fmt(v, unit: str = "count") -> str:
    if v is None:
        return "n/a"
    if isinstance(v, float) and v.is_integer() and unit not in ("pct", "min", "measure", "days"):
        v = int(v)
    s = f"{v:,}" if isinstance(v, int) else f"{v:,.1f}" if unit in ("pct", "min", "days") else f"{v:,}"
    return s + ("%" if unit == "pct" else "")


SAFE_ID = re.compile(r"^[a-z][a-z0-9_/]{0,60}$")     # agent, measure, incident kind names shown in the report
RELEASE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{0,19}$")


def _top(sql: str, args) -> list[tuple]:
    rows = db.q(sql, tuple(args))
    rows = sorted(((r["k"], r["n"]) for r in rows), key=lambda x: (-x[1], str(x[0])))
    return rows[:TOP_N]


def _known_issue_types() -> list[str]:
    from .taxonomy import CATEGORIES
    return sorted(CATEGORIES) + ["unclassified"]


def _issue_label(k: str) -> str:
    from .taxonomy import label
    return {"other": "other (not in the issue list)", "unclassified": "not classified"}.get(k) or label(k)


def _issue_filter(expr: str, k: str, known: list[str]) -> tuple[str, list]:
    if k == "other":
        return f"{expr} NOT IN ({','.join('?' * len(known))})", list(known)
    return f"{expr}=?", [k]


def _top_issues(expr: str, table: str, tcol: str, where: str, W: list, known: list[str]) -> list[str]:
    """The TOP_N issue types by count (ties: by key); unknown values are pooled as 'other'."""
    n = {}
    for r in db.q(f"SELECT {expr} k, COUNT(*) n FROM {table} WHERE {tcol}>=? AND {tcol}<? {where} GROUP BY k", tuple(W)):
        k = r["k"] if r["k"] in known else "other"
        n[k] = n.get(k, 0) + r["n"]
    return [k for k, _ in sorted(n.items(), key=lambda x: (-x[1], x[0]))[:TOP_N]]


def _read_jsonl(path: str) -> list[dict]:
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
    except OSError:
        pass
    return out


def _ts(s) -> float | None:
    """A harness timestamp ('2026-12-21 12:23:26' or '2026-12-20 23:00', India time) or epoch seconds."""
    if isinstance(s, (int, float)):
        return float(s)
    for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(str(s), f).replace(tzinfo=TZ).timestamp()
        except (TypeError, ValueError):
            continue
    return None


def load_deploys(deploys_path: str = DEPLOYS_FILE, deployed_path: str = DEPLOYED_FILE) -> list[dict]:
    """Deploys known to the harness, oldest first: harness/deploys.jsonl, plus harness/deployed.json if newer."""
    rows = [r for r in _read_jsonl(deploys_path) if r.get("release") and _ts(r.get("ts")) is not None]
    try:
        cur = json.loads(open(deployed_path, encoding="utf-8").read())
        if cur.get("release") and _ts(cur.get("ts")) is not None and cur["release"] not in {r["release"] for r in rows}:
            rows.append(cur)
    except (OSError, ValueError):
        pass
    return sorted(rows, key=lambda r: _ts(r["ts"]))


def compute(start: float, end: float, releases_path: str = RELEASES_FILE, deploys: list | None = None) -> Figures:
    """Every figure of the report for the week [start, end). Read-only."""
    F = Figures()
    p0 = start - WEEK
    W, P = [start, end], [p0, start]
    has_sim = "simulated" in _cols("calls")
    real = "COALESCE(simulated,0)=0" if has_sim else "1=1"

    # -- calls (voice agent). Test calls (console, simulator) are counted apart from real ones.
    F.sql("calls_real", "calls", "Real calls", f"SELECT COUNT(*) FROM calls WHERE started_at>=? AND started_at<? AND {real}", W)
    F.sql("calls_real_prev", "calls", "Real calls, week before",
          f"SELECT COUNT(*) FROM calls WHERE started_at>=? AND started_at<? AND {real}", P)
    F.derived("calls_real_change", "calls", "Real calls, change", "diff", "calls_real", "calls_real_prev")
    if has_sim:
        F.sql("calls_test", "calls", "Test calls (console and simulator)",
              "SELECT COUNT(*) FROM calls WHERE started_at>=? AND started_at<? AND simulated=1", W)
    F.sql("calls_real_inbound", "calls", "Real calls in (CSP called)",
          f"SELECT COUNT(*) FROM calls WHERE started_at>=? AND started_at<? AND {real} AND direction='inbound'", W)
    F.sql("calls_real_ended", "calls", "Real calls ended",
          f"SELECT COUNT(*) FROM calls WHERE started_at>=? AND started_at<? AND {real} AND status='ended'", W)
    for oc, lab in (("ticket_raised", "ticket raised"), ("resolved_by_agent", "solved by the agent"),
                    ("escalated", "handed to an RM"), ("not_understood", "not understood")):
        F.sql(f"calls_{oc}", "calls", f"Real calls ended: {lab}",
              f"SELECT COUNT(*) FROM calls WHERE started_at>=? AND started_at<? AND {real} AND status='ended' AND outcome=?",
              [*W, oc])
    F.derived("calls_escalated_pct", "calls", "Real calls handed to an RM, share of ended", "pct",
              "calls_escalated", "calls_real_ended")
    F.derived("calls_not_understood_pct", "calls", "Real calls not understood, share of ended", "pct",
              "calls_not_understood", "calls_real_ended")

    # -- tickets
    F.sql("tickets_created", "tickets", "Tickets created", "SELECT COUNT(*) FROM tickets WHERE created_at>=? AND created_at<?", W)
    F.sql("tickets_created_prev", "tickets", "Tickets created, week before",
          "SELECT COUNT(*) FROM tickets WHERE created_at>=? AND created_at<?", P)
    F.derived("tickets_created_change", "tickets", "Tickets created, change", "diff", "tickets_created", "tickets_created_prev")
    F.sql("tickets_closed", "tickets", "Tickets closed", "SELECT COUNT(*) FROM tickets WHERE closed_at>=? AND closed_at<?", W)
    F.sql("tickets_open_at_end", "tickets", "Tickets still open at the end of the week",
          "SELECT COUNT(*) FROM tickets WHERE created_at<? AND (closed_at IS NULL OR closed_at>=?)", [end, end])
    F.sql("tickets_escalated", "tickets", "Tickets created and escalated",
          "SELECT COUNT(*) FROM tickets WHERE created_at>=? AND created_at<? AND escalated=1", W)
    F.sql("tickets_sla_breached", "tickets", "Tickets created this week past their due time",
          "SELECT COUNT(*) FROM tickets WHERE created_at>=? AND created_at<? AND sla_due_at IS NOT NULL "
          "AND COALESCE(closed_at, ?)>sla_due_at", [*W, end])

    # -- top issues (counts per issue type; never the text). Only issue types from the taxonomy are named; anything
    #    else (free text someone typed) is counted as "other", so it can never carry a name into the report.
    known = _known_issue_types()
    cat = "COALESCE(NULLIF(rm_category,''), NULLIF(category,''), 'unclassified')"
    for k in _top_issues(cat, "tickets", "created_at", "", W, known):
        frag, fargs = _issue_filter(cat, k, known)
        F.sql(f"top_ticket_issue:{k}", "top_issues", f"Tickets: {_issue_label(k)}",
              f"SELECT COUNT(*) FROM tickets WHERE created_at>=? AND created_at<? AND {frag}", [*W, *fargs])
    rec_where = "AND status='done' AND intent IS NOT NULL AND intent!=''"
    for k in _top_issues("intent", "recordings", "uploaded_at", rec_where, W, known):
        frag, fargs = _issue_filter("intent", k, known)
        F.sql(f"top_recording_use_case:{k}", "top_issues", f"Recorded RM calls: {_issue_label(k)}",
              f"SELECT COUNT(*) FROM recordings WHERE uploaded_at>=? AND uploaded_at<? {rec_where} AND {frag}", [*W, *fargs])

    # -- pipeline health (recordings from the phones). Status as at the time of the report.
    F.sql("rec_uploaded", "pipeline", "Recordings uploaded", "SELECT COUNT(*) FROM recordings WHERE uploaded_at>=? AND uploaded_at<?", W)
    F.sql("rec_uploaded_prev", "pipeline", "Recordings uploaded, week before",
          "SELECT COUNT(*) FROM recordings WHERE uploaded_at>=? AND uploaded_at<?", P)
    F.derived("rec_uploaded_change", "pipeline", "Recordings uploaded, change", "diff", "rec_uploaded", "rec_uploaded_prev")
    for st, lab in (("done", "processed"), ("failed", "failed"), ("too_short", "too short to use")):
        F.sql(f"rec_{st}", "pipeline", f"Recordings uploaded this week: {lab}",
              "SELECT COUNT(*) FROM recordings WHERE uploaded_at>=? AND uploaded_at<? AND status=?", [*W, st])
    F.sql("rec_waiting", "pipeline", "Recordings uploaded this week: still waiting",
          "SELECT COUNT(*) FROM recordings WHERE uploaded_at>=? AND uploaded_at<? "
          "AND COALESCE(status,'new') NOT IN ('done','failed','too_short')", W)
    F.derived("rec_failed_pct", "pipeline", "Recordings failed, share of uploaded", "pct", "rec_failed", "rec_uploaded")
    F.sql("rec_failed_prev", "pipeline", "Recordings failed, week before",
          "SELECT COUNT(*) FROM recordings WHERE uploaded_at>=? AND uploaded_at<? AND status='failed'", P)
    F.derived("rec_failed_prev_pct", "pipeline", "Recordings failed, share of uploaded, week before", "pct",
              "rec_failed_prev", "rec_uploaded_prev")
    F.derived("rec_too_short_pct", "pipeline", "Recordings too short, share of uploaded", "pct", "rec_too_short", "rec_uploaded")
    F.sql("rec_median_min", "pipeline", "Median minutes from upload to processed",
          "SELECT (processed_at-uploaded_at)/60.0 FROM recordings WHERE uploaded_at>=? AND uploaded_at<? AND status='done' "
          "AND processed_at IS NOT NULL", W, unit="min", reduce="median")
    if _table("guardian_incidents"):
        F.sql("guardian_incidents", "pipeline", "Pipeline guardian incidents opened",
              "SELECT COUNT(*) FROM guardian_incidents WHERE opened_at>=? AND opened_at<?", W)
        for k, _n in _top("SELECT kind k, COUNT(*) n FROM guardian_incidents WHERE opened_at>=? AND opened_at<? "
                          "GROUP BY k", W):
            if not SAFE_ID.match(str(k)):
                continue
            F.sql(f"guardian_incidents:{k}", "pipeline", f"Guardian incidents: {str(k).replace('_', ' ')}",
                  "SELECT COUNT(*) FROM guardian_incidents WHERE opened_at>=? AND opened_at<? AND kind=?", [*W, k])

    # -- agent quality: people's feedback (thumbs) and the harness's test results
    if _table("feedback"):
        agents = [r["agent_id"] for r in db.q("SELECT DISTINCT agent_id FROM feedback WHERE ts>=? AND ts<? "
                                              "AND agent_id IS NOT NULL ORDER BY agent_id", (p0, end))
                  if SAFE_ID.match(r["agent_id"])]
        for a in agents:
            F.sql(f"fb_up:{a}", "quality", f"Thumbs up: {a.replace('_', ' ')}",
                  "SELECT COUNT(*) FROM feedback WHERE ts>=? AND ts<? AND agent_id=? AND rating=1", [*W, a])
            F.sql(f"fb_down:{a}", "quality", f"Thumbs down: {a.replace('_', ' ')}",
                  "SELECT COUNT(*) FROM feedback WHERE ts>=? AND ts<? AND agent_id=? AND rating=-1", [*W, a])
            F.sql(f"fb_down_prev:{a}", "quality", f"Thumbs down: {a.replace('_', ' ')}, week before",
                  "SELECT COUNT(*) FROM feedback WHERE ts>=? AND ts<? AND agent_id=? AND rating=-1", [*P, a])
    gate_rows = [(t, r) for r in _read_jsonl(releases_path) if (t := _ts(r.get("ts"))) is not None]
    latest, before = {}, {}
    for t, r in sorted(gate_rows, key=lambda x: x[0]):
        for name, ms in (r.get("measures") or {}).items():
            if t < end:
                latest[name] = (t, r, ms)
            if t < start:
                before[name] = (t, r, ms)
    for name in sorted(latest):
        t, r, ms = latest[name]
        if not SAFE_ID.match(name):
            continue
        if t < p0:                                  # nothing measured in the last two weeks: old news, left out
            continue
        for m in sorted(ms):
            v = ms[m]
            if m in ("cases", "source") or not SAFE_ID.match(m) or not isinstance(v, (int, float)) or isinstance(v, bool):
                continue
            F.file(f"q:{name}:{m}", "quality", f"Test result {name} {m} (latest)", v,
                   releases_path, {"ts": r.get("ts"), "measure": [name, m]})
            if name in before and before[name][0] != t and isinstance(before[name][2].get(m), (int, float)):
                F.file(f"q_prev:{name}:{m}", "quality", f"Test result {name} {m} (before the week)",
                       before[name][2][m], releases_path, {"ts": before[name][1].get("ts"), "measure": [name, m]})
    in_week = [r for t, r in gate_rows if start <= t < end]
    F.file("gate_runs", "changes", "Release gate runs", len(in_week), releases_path,
           {"count": "rows with ts in the week"}, unit="count")
    F.file("gate_blocked", "changes", "Release gate runs blocked", sum(r.get("decision") == "BLOCK" for r in in_week),
           releases_path, {"count": "rows with ts in the week and decision BLOCK"}, unit="count")

    # -- what changed (deploys in the week) and its effect: same-length windows before and after each deploy
    deps = load_deploys() if deploys is None else deploys
    in_wk = [d for d in deps if start <= _ts(d["ts"]) < end and RELEASE_RE.match(str(d["release"]))]
    F.file("deploys", "changes", "Releases deployed", len(in_wk), DEPLOYS_FILE, {"count": "deploys with ts in the week"},
           unit="count")
    for d in in_wk:
        rel, t = str(d["release"]), _ts(d["ts"])
        prev = [x for x in deps if _ts(x["ts"]) < t]
        pv, cv = (prev[-1].get("versions") or {}) if prev else {}, d.get("versions") or {}
        changed = sorted(a for a in cv if pv.get(a) != cv.get(a)) if prev else sorted(cv)
        names = [a for a in changed if SAFE_ID.match(a)]
        F.file(f"deploy:{rel}:agents_changed", "changes", f"{rel}: agents changed ({', '.join(names) or 'none'})",
               len(changed), DEPLOYS_FILE, {"release": rel}, unit="count")
        span = min(WEEK, end - t)
        F.file(f"deploy:{rel}:window_days", "changes", f"{rel}: days compared before and after", round(span / 86400, 1),
               DEPLOYS_FILE, {"release": rel, "window": "min(7 days, week end - deploy)"}, unit="days")
        B, A = [t - span, t], [t, t + span]
        for tag, win in (("before", B), ("after", A)):
            F.sql(f"deploy:{rel}:rec_uploaded_{tag}", "changes", f"{rel}: recordings uploaded {tag}",
                  "SELECT COUNT(*) FROM recordings WHERE uploaded_at>=? AND uploaded_at<?", win)
            F.sql(f"deploy:{rel}:rec_failed_{tag}", "changes", f"{rel}: recordings failed {tag}",
                  "SELECT COUNT(*) FROM recordings WHERE uploaded_at>=? AND uploaded_at<? AND status='failed'", win)
            F.derived(f"deploy:{rel}:rec_failed_pct_{tag}", "changes", f"{rel}: recordings failed share {tag}", "pct",
                      f"deploy:{rel}:rec_failed_{tag}", f"deploy:{rel}:rec_uploaded_{tag}")
            if _table("feedback"):
                F.sql(f"deploy:{rel}:thumbs_down_{tag}", "changes", f"{rel}: thumbs down {tag}",
                      "SELECT COUNT(*) FROM feedback WHERE ts>=? AND ts<? AND rating=-1", win)
    return F


def recheck(figures: list[dict], start: float, end: float, releases_path: str = RELEASES_FILE,
            deploys: list | None = None) -> list[dict]:
    """Run every figure's source again and compare. Returns the mismatches ([] = every figure matches)."""
    vals, bad = {}, []
    deps = load_deploys() if deploys is None else deploys
    gate_rows = _read_jsonl(releases_path)

    def dep(rel):
        return next((x for x in deps if str(x["release"]) == rel), None)
    for f in figures:
        s, k = f["source"], f["key"]
        if "sql" in s:
            v = run_sql(s["sql"], s["args"], s.get("reduce", "scalar"))
        elif "derived" in s:
            v = DERIVED[s["derived"]](vals.get(s["of"][0]), vals.get(s["of"][1]))
        elif "measure" in s["select"]:
            row = next((r for r in gate_rows if r.get("ts") == s["select"]["ts"]), {})
            v = ((row.get("measures") or {}).get(s["select"]["measure"][0]) or {}).get(s["select"]["measure"][1])
        elif k in ("gate_runs", "gate_blocked"):
            rows = [r for r in gate_rows if (t := _ts(r.get("ts"))) is not None and start <= t < end]
            v = len(rows) if k == "gate_runs" else sum(r.get("decision") == "BLOCK" for r in rows)
        elif k == "deploys":
            v = sum(start <= _ts(d["ts"]) < end and bool(RELEASE_RE.match(str(d["release"]))) for d in deps)
        elif k.endswith(":agents_changed") and (d := dep(s["select"]["release"])):
            prev = [x for x in deps if _ts(x["ts"]) < _ts(d["ts"])]
            pv, cv = (prev[-1].get("versions") or {}) if prev else {}, d.get("versions") or {}
            v = len([a for a in cv if pv.get(a) != cv.get(a)]) if prev else len(cv)
        elif k.endswith(":window_days") and (d := dep(s["select"]["release"])):
            v = round(min(WEEK, end - _ts(d["ts"])) / 86400, 1)
        else:
            v = "unknown source"
        vals[k] = v
        if v != f["value"]:
            bad.append({"key": k, "stored": f["value"], "recomputed": v})
    return bad


# ---------------------------------------------------------------- personal data check (by code)

PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
LONG_DIGITS_RE = re.compile(r"\d[\d\s-]{6,}\d")
WORD_RE = re.compile(r"[a-z0-9\u0900-\u097f]+")


def _shingles(text: str, n: int = 6) -> set:
    w = WORD_RE.findall((text or "").lower())
    return {" ".join(w[i:i + n]) for i in range(len(w) - n + 1)}


def _call_texts(since: float, until: float) -> list[str]:
    """Every piece of call text from the period: turns, call / ticket / recording summaries, transcripts, comments."""
    out = []
    for sql in ("SELECT t.text v FROM turns t JOIN calls c ON c.id=t.call_id WHERE c.started_at>=? AND c.started_at<?",
                "SELECT summary v FROM calls WHERE started_at>=? AND started_at<?",
                "SELECT summary v FROM tickets WHERE created_at>=? AND created_at<?",
                "SELECT details_json v FROM tickets WHERE created_at>=? AND created_at<?",
                "SELECT summary v FROM recordings WHERE uploaded_at>=? AND uploaded_at<?",
                "SELECT transcript_json v FROM recordings WHERE uploaded_at>=? AND uploaded_at<?"):
        try:
            out += [r["v"] for r in db.q(sql, (since, until)) if r["v"]]
        except Exception:  # noqa: BLE001 - an older table without the column
            continue
    if "report_md" in _cols("recordings"):
        out += [r["v"] for r in db.q("SELECT report_md v FROM recordings WHERE uploaded_at>=? AND uploaded_at<?",
                                     (since, until)) if r["v"]]
    if _table("feedback"):
        out += [r["v"] for r in db.q("SELECT comment v FROM feedback WHERE ts>=? AND ts<?", (since, until)) if r["v"]]
    texts = []
    for t in out:
        try:                                    # transcripts are JSON: keep only their words
            j = json.loads(t)
            t = " ".join(str(x) for x in _strings(j))
        except (TypeError, ValueError):
            pass
        texts.append(str(t))
    return texts


def _strings(j):
    if isinstance(j, str):
        yield j
    elif isinstance(j, dict):
        for v in j.values():
            yield from _strings(v)
    elif isinstance(j, list):
        for v in j:
            yield from _strings(v)


class Scanner:
    """Loads the CSP list and the call text of [since, until) once; scan(text) -> personal data found (masked)."""
    def __init__(self, since: float, until: float):
        self.csp = []
        if _table("csps"):
            for r in db.q("SELECT name, shop_name, csp_code, phone, alt_phone FROM csps"):
                for kind in ("name", "shop_name", "csp_code"):
                    v = (r.get(kind) or "").strip().lower()
                    if len(v) >= 4:
                        self.csp.append((f"csp_{kind}", v, re.compile(r"(?<![\w])" + re.escape(v) + r"(?![\w])")))
                for kind in ("phone", "alt_phone"):
                    digits = re.sub(r"\D", "", r.get(kind) or "")[-10:]
                    if len(digits) >= 8:
                        self.csp.append((f"csp_{kind}", digits, None))
        self.text = set()
        for t in _call_texts(since, until):
            self.text |= {hash(x) for x in _shingles(t)}

    def scan(self, text: str) -> list[dict]:
        found = []
        text = text or ""
        low, digits = text.lower(), re.sub(r"\D", "", text)
        for m in PHONE_RE.finditer(text):
            found.append({"kind": "phone_like", "sample": m.group(0)[:2] + "…"})
        for m in LONG_DIGITS_RE.finditer(text):
            if not PHONE_RE.search(m.group(0)) and len(re.sub(r"\D", "", m.group(0))) >= 8:
                found.append({"kind": "long_digits", "sample": m.group(0)[:2] + "…"})
        for kind, v, rx in self.csp:
            if (rx.search(low) if rx else v in digits):
                found.append({"kind": kind, "sample": v[:2] + "…"})
        found += [{"kind": "call_text", "sample": h.split()[0][:2] + "…"}
                  for h in sorted(_shingles(text)) if hash(h) in self.text]
        return found


def pii_scan(text: str, since: float, until: float) -> list[dict]:
    """Personal data found in the text (masked samples only): phone-like strings, long digit runs, any CSP's name,
    shop name, code or phone from the database, and 6-word runs of call text from [since, until)."""
    return Scanner(since, until).scan(text)


# ---------------------------------------------------------------- numbers in prose must be figures

NUM_RE = re.compile(r"(?<![A-Za-z0-9_.])\d[\d,]*(?:\.\d+)?")


def allowed_numbers(figures: list[dict]) -> set:
    ok = set()
    for f in figures:
        v = f["value"]
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            ok |= {round(float(v), 3), round(abs(float(v)), 3)}
    return ok


def numbers_in(text: str) -> list[float]:
    return [float(m.group(0).replace(",", "")) for m in NUM_RE.finditer(text or "")]


def check_sentences(sentences: list[str], figures: list[dict], scanner: Scanner) -> tuple[list, list]:
    """(kept sentences, dropped reasons): a sentence is kept only if every number in it is a computed figure and the
    personal-data scan finds nothing."""
    ok, kept, dropped = allowed_numbers(figures), [], []
    for i, s in enumerate(sentences):
        bad = [n for n in numbers_in(s) if round(n, 3) not in ok]
        pii = scanner.scan(s)
        if bad:
            dropped.append({"sentence": i + 1, "why": "number not in the figures", "numbers": bad[:5]})
        elif pii:
            dropped.append({"sentence": i + 1, "why": "personal data", "kinds": sorted({p["kind"] for p in pii})})
        else:
            kept.append(s.strip())
    return kept, dropped


# ---------------------------------------------------------------- the summary: template, or a free model

def _v(F: dict, k: str):
    return F[k]["value"] if k in F else None


def _f(F: dict, k: str) -> str:
    return fmt(F[k]["value"], F[k]["unit"]) if k in F else "n/a"


def _change(F: dict, k: str) -> str:
    v = _v(F, k)
    if v is None:
        return ""
    return "no change from the week before" if v == 0 else f"{'up' if v > 0 else 'down'} {fmt(abs(v), F[k]['unit'])} " \
                                                            f"from the week before"


def template_summary(F: dict) -> list[str]:
    s = []
    if _v(F, "calls_real") or _v(F, "calls_real_prev"):
        s.append(f"Real calls to the voice agent: {_f(F, 'calls_real')}, {_change(F, 'calls_real_change')}; "
                 f"{_f(F, 'calls_escalated')} were handed to an RM and {_f(F, 'calls_not_understood')} were not understood.")
    elif _v(F, "calls_test"):
        s.append(f"There were no real calls to the voice agent; {_f(F, 'calls_test')} test calls were made.")
    else:
        s.append("There were no calls to the voice agent.")
    s.append(f"Tickets created: {_f(F, 'tickets_created')} ({_change(F, 'tickets_created_change')}); closed: "
             f"{_f(F, 'tickets_closed')}; still open at the end of the week: {_f(F, 'tickets_open_at_end')}.")
    tops = [f for f in F.values() if f["section"] == "top_issues" and f["key"].startswith("top_ticket")]
    if tops:
        s.append(f"The most common ticket issue was {tops[0]['label'].split(': ', 1)[1]} ({fmt(tops[0]['value'])}).")
    uc = [f for f in F.values() if f["key"].startswith("top_recording_use_case")]
    if uc:
        s.append(f"In recorded RM calls the most common use case was {uc[0]['label'].split(': ', 1)[1]} ({fmt(uc[0]['value'])}).")
    if _v(F, "rec_uploaded") or _v(F, "rec_uploaded_prev"):
        prev = f", against {_f(F, 'rec_failed_prev_pct')} the week before" if _v(F, "rec_failed_prev_pct") is not None else ""
        share = f" ({_f(F, 'rec_failed_pct')}{prev})" if _v(F, "rec_failed_pct") is not None else ""
        s.append(f"Recordings uploaded: {_f(F, 'rec_uploaded')} ({_change(F, 'rec_uploaded_change')}); "
                 f"failed: {_f(F, 'rec_failed')}{share}; still waiting: {_f(F, 'rec_waiting')}.")
    else:
        s.append("No recordings were uploaded this week or the week before.")
    if _v(F, "guardian_incidents"):
        s.append(f"Pipeline guardian incidents opened: {_f(F, 'guardian_incidents')}.")
    downs = [(k.split(":", 1)[1], F[k]["value"]) for k in F if k.startswith("fb_down:") and F[k]["value"]]
    for a, n in downs:
        s.append(f"Thumbs down on the {a.replace('_', ' ')}: {fmt(n)} (the week before: {_f(F, 'fb_down_prev:' + a)}).")
    n_dep = _v(F, "deploys") or 0
    if n_dep:
        rels = [k.split(":")[1] for k in F if k.startswith("deploy:") and k.endswith(":agents_changed")]
        for r in rels:
            s.append(f"Release {r} went live; over {_f(F, f'deploy:{r}:window_days')} days before and after it, the "
                     f"share of failed recordings went from {_f(F, f'deploy:{r}:rec_failed_pct_before')} to "
                     f"{_f(F, f'deploy:{r}:rec_failed_pct_after')}.")
    else:
        s.append("No release went live this week.")
    return s


def _prompt(F: dict) -> tuple[str, str]:
    lines = [f"- {{{f['key']}}} = {fmt(f['value'], f['unit'])}  ({f['label']})" for f in F.values()]
    system = ("You write the short summary of a weekly operations report. You never write a number yourself: wherever "
              "a number goes, write the figure's placeholder in curly braces exactly as listed, e.g. {rec_uploaded}; "
              "code fills in the value. No digits at all outside placeholders, no new numbers, percentages, sums or "
              "dates. No names of people or shops, no phone numbers, no quotes from calls. 4 to 8 short plain-English "
              "sentences, one per line, no bullets, no headings.\n" + _writing_rules())
    return system, "Figures for the week (placeholder = value (what it is)):\n" + "\n".join(lines)


UP_RE = re.compile(r"\b(rose|rise|rising|up|increased?|increasing|grew|grow|growth|more|higher|improved?|better)\b")
DOWN_RE = re.compile(r"\b(fell|fall|falling|down|decreased?|decreasing|dropped|drop|declined?|fewer|less|lower|worse|"
                     r"worsened)\b")
PLACEHOLDER_RE = re.compile(r"\{([A-Za-z0-9_:/.-]+)\}")


def fill_placeholders(sentence: str, F: dict) -> tuple[str | None, str]:
    """(filled sentence, '') or (None, why): digits outside placeholders or an unknown placeholder drop the sentence."""
    bare = PLACEHOLDER_RE.sub("", sentence)
    if re.search(r"\d", bare):
        return None, "wrote a number itself"
    keys = PLACEHOLDER_RE.findall(sentence)
    if any(k not in F for k in keys):
        return None, "unknown figure"
    low = bare.lower()
    up, down = bool(UP_RE.search(low)), bool(DOWN_RE.search(low))
    if (up or down) and not keys:
        return None, "a trend without a figure"
    for k in keys:                              # a change figure must go the way the sentence says
        v = F[k]["value"]
        if k.endswith("_change") and v is not None and ((up and not down and v < 0) or (down and not up and v > 0)):
            return None, "trend word against the figure"
    return PLACEHOLDER_RE.sub(lambda m: fmt(F[m.group(1)]["value"], F[m.group(1)]["unit"]), sentence), ""


def _model_call(provider: str, model: str, system: str, user: str) -> str:
    from openai import OpenAI
    base = {"groq": "https://api.groq.com/openai/v1",
            "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
            "ollama": os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/") + "/v1"}[provider]
    key = {"groq": os.environ.get("INSIGHTS_GROQ_API_KEY") or os.environ.get("GROQ_API_KEY"),
           "gemini": os.environ.get("GEMINI_API_KEY"), "ollama": "ollama"}[provider]
    if not key:
        raise RuntimeError(f"no key for {provider}")
    c = OpenAI(api_key=key, base_url=base, timeout=180 if provider == "ollama" else 60, max_retries=0)
    r = c.chat.completions.create(model=model, temperature=0.2, max_tokens=900,
                                  messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
    return r.choices[0].message.content or ""


def writer_chain() -> list[tuple[str, str]]:
    w = (os.environ.get("INSIGHTS_WRITER") or "template").strip()
    if w in ("", "template", "off", "0"):
        return []
    if w in ("chain", "on", "1"):
        w = DEFAULT_CHAIN
    out = []
    for part in w.split(","):
        prov, _, model = part.strip().partition(":")
        if prov in ("groq", "gemini", "ollama") and model:
            out.append((prov, model))
    return out


def split_sentences(text: str) -> list[str]:
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    parts = []
    for line in text.splitlines():
        line = line.strip(" -*•\t")
        if line:
            parts += [p.strip() for p in re.split(r"(?<=[.!?])\s+(?=[A-Z])", line) if p.strip()]
    return parts


def write_summary(F: dict, scanner: Scanner, call=None) -> dict:
    """{"sentences", "writer", "note", "dropped"}: the model's checked sentences, or the template."""
    figures = list(F.values())
    chain = writer_chain()
    call = call or _model_call
    notes = []
    for prov, model in chain:
        try:
            system, user = _prompt(F)
            raw = split_sentences(call(prov, model, system, user))
            filled, dropped = [], []
            for i, sent in enumerate(raw):
                f, why = fill_placeholders(sent, F)
                if f is None:
                    dropped.append({"sentence": i + 1, "why": why})
                else:
                    filled.append(f)
            kept, dropped2 = check_sentences(filled, figures, scanner)
            dropped += dropped2
        except Exception as e:  # noqa: BLE001 - quota, network, a bad key: the next model, then the template
            notes.append(f"{prov}:{model} failed ({type(e).__name__})")
            continue
        if len(kept) >= MIN_MODEL_SENTENCES:
            return {"sentences": kept, "writer": f"{prov}:{model}", "dropped": dropped,
                    "note": "; ".join(notes + [f"{len(dropped)} sentence(s) dropped by the checks"])}
        notes.append(f"{prov}:{model}: only {len(kept)} sentence(s) passed the checks")
    kept, dropped = check_sentences(template_summary(F), figures, scanner)
    return {"sentences": kept, "writer": "template", "dropped": dropped,
            "note": "; ".join(notes) or ("template (INSIGHTS_WRITER not set)" if not chain else "")}


# ---------------------------------------------------------------- the report text

SECTIONS = [("calls", "Calls to the voice agent"), ("tickets", "Tickets"), ("top_issues", "Top issues"),
            ("pipeline", "Recordings pipeline"), ("quality", "Agent quality"), ("changes", "What changed")]


def render(week_start: str, start: float, end: float, figures: list[dict], sentences: list[str]) -> str:
    out = [f"Sahayak weekly report: {_day(start)} to {_day(end - 1)}", "",
           "Summary", *sentences, ""]
    for sec, title in SECTIONS:
        rows = [f for f in figures if f["section"] == sec]
        out.append(title)
        if not rows:
            out.append("  (nothing this week)")
        for f in rows:
            out.append(f"  {f['label']}: {fmt(f['value'], f['unit'])}")
        out.append("")
    out.append("Totals only: no call text and no CSP names, numbers or codes. Every figure is computed by code from "
               "the database or the harness logs and checked again before approval.")
    return "\n".join(out)


def body_numbers_ok(text: str, figures: list[dict]) -> list[float]:
    """Numbers in the report body (not the title line) that are not figures: must be []."""
    ok = allowed_numbers(figures)
    body = text.split("\n", 1)[1] if "\n" in text else ""
    return [n for n in numbers_in(body) if round(n, 3) not in ok]


# ---------------------------------------------------------------- generate / approve / send

def _event(rid, action, actor, ok, note=""):
    db.x("INSERT INTO insights_events(ts, report_id, action, actor, ok, note) VALUES(?,?,?,?,?,?)",
         (time.time(), rid, action, actor, 1 if ok else 0, note[:500]))


class InsightsError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def generate(week_start: str | None = None, now: float | None = None, by: str = "schedule",
             releases_path: str = RELEASES_FILE, deploys: list | None = None, call=None) -> dict:
    """Build (or rebuild) the DRAFT report for a week. A report already approved or sent is never rebuilt."""
    ensure_schema()
    now = now or time.time()
    week_start = week_start or last_full_week(now)
    start, end = week_bounds(week_start)
    if end > now:
        raise InsightsError(400, "that week has not ended yet")
    old = db.q("SELECT id, status FROM insights_reports WHERE week_start=?", (week_start,), one=True)
    if old and old["status"] in ("approved", "sent"):
        raise InsightsError(409, f"the report for that week is already {old['status']}")
    F = compute(start, end, releases_path, deploys)
    mism = recheck(F.items, start, end, releases_path, deploys)
    scanner = Scanner(start - WEEK, now)
    summ = write_summary(F.by_key, scanner, call)
    text = render(week_start, start, end, F.items, summ["sentences"])
    pii = scanner.scan(text)
    stray = body_numbers_ok(text, F.items)
    checks = {"figures": len(F.items), "figures_mismatched": mism, "pii_items": len(pii),
              "pii_kinds": sorted({p["kind"] for p in pii}), "numbers_not_in_figures": stray[:20],
              "dropped_sentences": summ["dropped"], "ok": not mism and not pii and not stray, "checked_at": now}
    row = dict(week_start=week_start, start_ts=start, end_ts=end, status="draft", created_at=now, generated_by=by,
               figures_json=json.dumps(F.items), summary_json=json.dumps(summ["sentences"]), text=text,
               text_hash=hashlib.sha256(text.encode()).hexdigest(), writer=summ["writer"], writer_note=summ["note"],
               checks_json=json.dumps(checks), skill_version=SKILL.get("skill_version"), agent_version=agent_version(),
               approved_by=None, approved_at=None, approved_hash=None, rejected_by=None, rejected_at=None,
               reject_note=None)
    if old:
        db.update("insights_reports", old["id"], **row)
        rid = old["id"]
    else:
        rid = db.x(f"INSERT INTO insights_reports({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))
    _event(rid, "generate", by, checks["ok"], f"{len(F.items)} figures, writer {summ['writer']}")
    return get(rid)


def get(rid: int, full: bool = True) -> dict | None:
    ensure_schema()
    r = db.q("SELECT * FROM insights_reports WHERE id=?", (rid,), one=True)
    if not r:
        return None
    r["checks"] = json.loads(r.pop("checks_json") or "{}")
    r["summary"] = json.loads(r.pop("summary_json") or "[]")
    figs = json.loads(r.pop("figures_json") or "[]")
    if full:
        r["figures"] = figs
    else:
        r.pop("text", None)
    return r


def reports(limit: int = 52) -> list[dict]:
    ensure_schema()
    ids = [x["id"] for x in db.q("SELECT id FROM insights_reports ORDER BY week_start DESC LIMIT ?", (limit,))]
    return [get(i, full=False) for i in ids]


def product_owners() -> list[str]:
    po = [e.strip().lower() for e in os.environ.get("PRODUCT_OWNER_EMAILS", "").split(",") if e.strip()]
    if po:
        return po
    admins = [e.strip().lower() for e in os.environ.get("ADMIN_EMAILS", "").split(",") if e.strip()]
    return admins[:1]


def is_product_owner(user: dict) -> bool:
    return user.get("role") == "admin" and (user.get("email") or "").strip().lower() in product_owners()


def _need_po(user: dict, rid: int, action: str):
    if not is_product_owner(user):
        _event(rid, action, user.get("email") or "?", False, "not the product owner")
        raise InsightsError(403, "Only the product owner can do this (PRODUCT_OWNER_EMAILS)")


def approve(rid: int, user: dict) -> dict:
    r = get(rid)
    if not r:
        raise InsightsError(404, "report not found")
    _need_po(user, rid, "approve")
    if r["status"] != "draft":
        _event(rid, "approve", user["email"], False, f"status {r['status']}")
        raise InsightsError(409, f"only a draft can be approved (this one is {r['status']})")
    if not r["checks"].get("ok"):
        _event(rid, "approve", user["email"], False, "checks failed")
        raise InsightsError(409, "this draft failed its checks (figures or personal data); rebuild it first")
    db.update("insights_reports", rid, status="approved", approved_by=user["email"], approved_at=time.time(),
              approved_hash=r["text_hash"])
    _event(rid, "approve", user["email"], True)
    return get(rid)


def reject(rid: int, user: dict, note: str = "") -> dict:
    r = get(rid)
    if not r:
        raise InsightsError(404, "report not found")
    _need_po(user, rid, "reject")
    if r["status"] != "draft":
        raise InsightsError(409, f"only a draft can be rejected (this one is {r['status']})")
    db.update("insights_reports", rid, status="rejected", rejected_by=user["email"], rejected_at=time.time(),
              reject_note=(note or "")[:500])
    _event(rid, "reject", user["email"], True, note)
    return get(rid)


def manager_emails() -> list[str]:
    return [e.strip() for e in os.environ.get("INSIGHTS_MANAGER_EMAILS", "").split(",") if e.strip()]


def _mail(to: list[str], subject: str, text: str) -> bool:
    from . import mailer
    if not mailer.configured():
        return False
    for addr in to:
        mailer._deliver(addr, subject, text)
    return True


def send(rid: int, user: dict | None, sender=None, auto: bool = False) -> dict:
    """Email an APPROVED report to the manager (INSIGHTS_MANAGER_EMAILS) and the product owner. Refuses anything not
    approved, or whose text changed since approval, or where the personal-data scan now finds something."""
    r = get(rid)
    if not r:
        raise InsightsError(404, "report not found")
    actor = "auto" if auto else (user or {}).get("email") or "?"
    if not auto:
        _need_po(user or {}, rid, "send")
    if r["status"] != "approved" or not r["approved_by"]:
        _event(rid, "send", actor, False, f"status {r['status']}")
        raise InsightsError(409, "only an approved report can be sent")
    if r["approved_hash"] != hashlib.sha256((r["text"] or "").encode()).hexdigest():
        _event(rid, "send", actor, False, "changed since approval")
        raise InsightsError(409, "the report changed after it was approved; approve it again")
    if pii_scan(r["text"], r["start_ts"] - WEEK, time.time()):
        _event(rid, "send", actor, False, "personal data found")
        raise InsightsError(409, "personal data found in the report; not sent")
    to = manager_emails()
    if not to:
        raise InsightsError(400, "no manager address: set INSIGHTS_MANAGER_EMAILS")
    to_all = to + [e for e in product_owners() if e not in {x.lower() for x in to}]
    subject = f"Sahayak weekly report: week of {_day(r['start_ts'])}"
    try:
        ok = (sender or _mail)(to_all, subject, r["text"])
    except Exception as e:  # noqa: BLE001
        ok, err = False, type(e).__name__
    else:
        err = "" if ok else "email is not configured on this server"
    if not ok:
        db.update("insights_reports", rid, send_error=err)
        _event(rid, "send", actor, False, err)
        raise InsightsError(502, f"not sent: {err}")
    db.update("insights_reports", rid, status="sent", sent_at=time.time(), sent_to=json.dumps(to_all), send_error=None)
    _event(rid, "send", actor, True, f"{len(to_all)} recipient(s)")
    return get(rid)


def approved_weeks_sent() -> int:
    ensure_schema()
    return db.q("SELECT COUNT(*) n FROM insights_reports WHERE status='sent' AND approved_by IS NOT NULL "
                "AND approved_by!='auto'", one=True)["n"]


def auto_send_allowed() -> bool:
    """After APPROVAL_WEEKS reports approved by the product owner and sent, and only with INSIGHTS_AUTO_SEND=1, a
    draft that passes every check may go out without the product owner's click (approved_by = 'auto')."""
    return os.environ.get("INSIGHTS_AUTO_SEND", "").strip() in ("1", "on", "true") and \
        approved_weeks_sent() >= APPROVAL_WEEKS


# ---------------------------------------------------------------- Monday schedule

def run_due(now: float | None = None, notify=None, sender=None) -> dict | None:
    """The Monday job: after INSIGHTS_HOUR (default 8) on Monday, build last week's draft if it doesn't exist, and tell
    the product owner a draft is waiting (a link only, no figures)."""
    ensure_schema()
    now = now or time.time()
    d = datetime.fromtimestamp(now, TZ)
    if d.weekday() != 0 or d.hour < int(os.environ.get("INSIGHTS_HOUR", "8")):
        return None
    wk = last_full_week(now)
    if db.q("SELECT id FROM insights_reports WHERE week_start=?", (wk,), one=True):
        return None
    r = generate(wk, now, by="schedule")
    if auto_send_allowed() and r["checks"].get("ok"):
        db.update("insights_reports", r["id"], status="approved", approved_by="auto", approved_at=now,
                  approved_hash=r["text_hash"])
        _event(r["id"], "approve", "auto", True, f"after {APPROVAL_WEEKS} approved weeks, INSIGHTS_AUTO_SEND=1")
        try:
            return send(r["id"], None, sender=sender, auto=True)
        except InsightsError:
            return get(r["id"])
    try:
        from . import mailer
        msg = (f"The Sahayak weekly report for the week of {_day(r['start_ts'])} is ready for your approval: "
               f"{mailer.base_url()}/insights?report={r['id']}\nIt goes to the manager only after you approve it.")
        for e in product_owners():
            (notify or mailer.send)(e, "Sahayak weekly report: draft ready", msg)
    except Exception:  # noqa: BLE001
        log.exception("insights: draft notice failed")
    return r


def loop(stop: threading.Event):
    if not enabled():
        return
    log.warning("Insights agent on: weekly draft on Monday after %s:00", os.environ.get("INSIGHTS_HOUR", "8"))
    stop.wait(120)
    while not stop.is_set():
        try:
            run_due()
        except Exception:  # noqa: BLE001
            log.exception("Insights agent run failed")
        stop.wait(1800)


def _cli():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["draft", "show", "list"])
    ap.add_argument("id", nargs="?", type=int)
    ap.add_argument("--week")
    a = ap.parse_args()
    if a.cmd == "draft":
        r = generate(a.week, by="cli")
        print(r["text"])
        print(json.dumps(r["checks"], indent=1))
    elif a.cmd == "show":
        print(get(a.id)["text"])
    else:
        print(json.dumps(reports(), indent=1, default=str))


if __name__ == "__main__":
    _cli()
