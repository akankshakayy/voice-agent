"""The approval step (Phase 2): one inbox for every agent's gated actions (docs/APPROVAL_STEP.md).

    request(agent, action, payload, tier, summary, evidence)  -> a waiting request (emails the approvers)
    approve(id, user, via) / deny(id, user, note, via)         -> decided by people only
    gate(agent, action, payload, run=...)                      -> what an agent calls at run time: escalations and
                                                                  other never-gated actions run AT ONCE; gated ones wait

Who approves (decided here, in code, whatever page or script calls it):
- tier low (propose-only mode) and medium: the product owner;
- tier high: the product owner AND a different admin (the same person twice counts once; two admins without the
  owner are not enough);
- policy second_admin (the assistant's sensitive actions, unchanged): any admin other than the person who asked;
- never: ops, RMs, API keys (including the read-only analysis key), the bridge key, an agent (the assistant
  included: a person's Confirm click in the chat is that person's decision, recorded as "assistant-confirmed"),
  and never the person who asked for it.
The product owner is PRODUCT_OWNER_EMAILS (comma-separated), or the first of ADMIN_EMAILS when that is not set
(the same rule as the learning agent's store).

Tier when an agent gives none: the agent's registry `gated` list (harness/agents.json) -> medium, or high when the
action touches money, escalation, outbound calls or permissions. An action that is not on the agent's list still
waits (fail closed). Escalation and hand-over are never gated: gate() runs them at once and request() refuses them.

Execution: exactly once, after the last required approval, by the executor registered for (agent, action). A
request with no executor ends 'approved' and the agent reads its status. Every step is a row in approval_events
(who, when, from where: page | assistant-confirmed | system).
"""
import json
import logging
import os
import re
import threading
import time

from . import db

log = logging.getLogger("eko.approvals")

TIERS = ("low", "medium", "high")
NEEDED = {"low": 1, "medium": 1, "high": 2}
DEFAULT_EXPIRE_S = float(os.environ.get("APPROVALS_EXPIRE_DAYS", "7")) * 86400
OPEN = ("waiting",)
# Escalation / hand-over to a person: never waits, in any agent (docs/AGENTIC_ARCHITECTURE.md "Approval")
ESCALATION_ACTIONS = re.compile(r"^(escalat\w*|hand_?over\w*|handover\w*|transfer_to_(person|rm|human)\w*)$", re.I)
HIGH_WORDS = re.compile(r"money|settlement|refund|payment|payout|commission|charge|fee|reversal|"
                        r"escalat|handover|hand_over|outbound|dial|call_list|"
                        r"permission|role|user|key|secret|webhook", re.I)

SCHEMA = """
CREATE TABLE IF NOT EXISTS approval_requests (      -- the approvals inbox (app/approvals_step.py)
    id INTEGER PRIMARY KEY, agent TEXT, action TEXT, tier TEXT, policy TEXT, needed INTEGER,
    payload_json TEXT, summary TEXT, evidence_json TEXT, tier_reason TEXT,
    requested_by TEXT, requested_by_id INTEGER, requested_at REAL, expires_at REAL,
    status TEXT,              -- waiting | approved | executing | executed | approved_manual | failed | denied | expired | cancelled
    approvals_json TEXT, decided_at REAL, decided_by TEXT, note TEXT,
    executed_at REAL, result_json TEXT, source_ref TEXT UNIQUE, notified INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS approval_requests_status ON approval_requests(status, requested_at);
CREATE TABLE IF NOT EXISTS approval_events (        -- full audit: every request, approval, denial, run
    id INTEGER PRIMARY KEY, request_id INTEGER, at REAL, event TEXT, by_id INTEGER, by_name TEXT, by_email TEXT,
    via TEXT, note TEXT
);
CREATE INDEX IF NOT EXISTS approval_events_req ON approval_events(request_id);
"""
_schema_for: str | None = None
_schema_lock = threading.Lock()
_decide_lock = threading.RLock()     # one decision at a time: two admins clicking at once never lose an approval


class ApprovalError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def ensure_schema():
    global _schema_for
    if _schema_for == db.DB_PATH:
        return
    with _schema_lock:
        with db._lock:
            db.conn().executescript(SCHEMA)
            db.conn().commit()
        _schema_for = db.DB_PATH


# ---------------------------------------------------------------- registry and tiers

_reg_cache: dict = {}


def _registry() -> dict:
    """harness/agents.json, re-read only when it changes (the check runs on every gate() call)."""
    try:
        from harness import REGISTRY
        m = REGISTRY.stat().st_mtime
    except (ImportError, OSError):
        return {}
    if _reg_cache.get("m") != m:
        _reg_cache.update(m=m, agents=json.loads(REGISTRY.read_text())["agents"])
    return _reg_cache["agents"]


def never_gated(agent: str, action: str) -> bool:
    """Escalation, hand-over and the agent's own never_gated list: run at once, never wait for anyone."""
    if ESCALATION_ACTIONS.match(action or ""):
        return True
    return action in ((_registry().get(agent) or {}).get("never_gated") or ())


def needs_approval(agent: str, action: str) -> bool:
    """The check an agent makes before an action. Anything that is not never-gated is treated as gated here: a caller
    asks only for actions it considers risky, and an action missing from the registry fails closed."""
    return not never_gated(agent, action)


def tier_for(agent: str, action: str) -> tuple[str, str]:
    """(tier, why) for an agent action given without a tier."""
    listed = action in ((_registry().get(agent) or {}).get("gated") or ())
    where = f"{agent}'s registry gated list" if listed else f"not on {agent}'s gated list (fail closed)"
    m = HIGH_WORDS.search(action or "")
    if m:
        return "high", f"{where}; touches money, escalation, outbound calls or permissions ({m.group(0)})"
    return "medium", where


def owner_emails() -> set[str]:
    raw = os.environ.get("PRODUCT_OWNER_EMAILS", "").strip()
    if not raw:
        admins = [e.strip() for e in os.environ.get("ADMIN_EMAILS", "").split(",") if e.strip()]
        raw = admins[0] if admins else ""
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def is_person_admin(user: dict | None) -> bool:
    """An admin signed in as a person: not an API key (read-only or not), the bridge, or an agent."""
    u = user or {}
    return (u.get("role") == "admin" and u.get("id") is not None and not u.get("api_key_id")
            and not u.get("read_only") and not u.get("service") and not u.get("bridge") and not u.get("agent"))


def is_owner(user: dict | None) -> bool:
    return is_person_admin(user) and (user.get("email") or "").strip().lower() in owner_emails()


# ---------------------------------------------------------------- rows and audit

def _row(r: dict | None) -> dict | None:
    if not r:
        return None
    for k, d in (("payload_json", {}), ("evidence_json", {}), ("approvals_json", []), ("result_json", None)):
        try:
            r[k.replace("_json", "")] = json.loads(r.pop(k)) if r.get(k) else d
        except (ValueError, TypeError):
            r[k.replace("_json", "")] = d
    return r


def get(rid: int) -> dict | None:
    ensure_schema()
    return _row(db.q("SELECT * FROM approval_requests WHERE id=?", (rid,), one=True))


def by_ref(source_ref: str) -> dict | None:
    ensure_schema()
    return _row(db.q("SELECT * FROM approval_requests WHERE source_ref=?", (source_ref,), one=True))


def close_ref(source_ref: str, status: str, note: str = ""):
    """The agent itself ended it: executed (it did an approved action) or cancelled (it withdrew the request). Never
    an approval: 'executed' is taken only from 'approved'."""
    if status not in ("executed", "cancelled"):
        raise ApprovalError(400, f"an agent can't set a request to {status}")
    r = by_ref(source_ref)
    if r and _claim(r["id"], ("approved",) if status == "executed" else ("waiting", "approved"), status,
                    **({"executed_at": time.time()} if status == "executed" else {"note": note[:500]})):
        _event(r["id"], status, {"agent": r["agent"]}, "system", note)


def events(rid: int) -> list[dict]:
    ensure_schema()
    return db.q("SELECT at, event, by_name, by_email, via, note FROM approval_events WHERE request_id=? ORDER BY id",
                (rid,))


def _event(rid: int, event: str, user: dict | None = None, via: str = "system", note: str = "", at: float | None = None):
    u = user or {}
    db.x("INSERT INTO approval_events(request_id, at, event, by_id, by_name, by_email, via, note) VALUES(?,?,?,?,?,?,?,?)",
         (rid, at or time.time(), event, u.get("id"), u.get("name") or u.get("email") or u.get("agent") or "",
          u.get("email") or "", via, (note or "")[:500]))


def _claim(rid: int, frm: tuple, to: str, **fields) -> bool:
    """Move a request from one of `frm` to `to` in ONE statement: only one caller ever wins (exactly-once)."""
    sets = ", ".join(["status=?"] + [f"{k}=?" for k in fields])
    vals = [to] + [json.dumps(v, ensure_ascii=False, default=str) if isinstance(v, (dict, list)) else v
                   for v in fields.values()]
    with db._lock:
        cur = db.conn().execute(f"UPDATE approval_requests SET {sets} WHERE id=? AND status IN "
                                f"({','.join('?' * len(frm))})", (*vals, rid, *frm))
        db.conn().commit()
        return cur.rowcount == 1


# ---------------------------------------------------------------- executors

_executors: dict = {}


def register_executor(agent: str, action: str, fn):
    """fn(request_row, approver_user, token) -> (status, result): status executed | approved_manual | failed."""
    _executors[(agent, action)] = fn


# ---------------------------------------------------------------- requests

def request(agent: str, action: str, payload: dict | None = None, tier: str | None = None, summary: str = "",
            evidence: dict | None = None, *, requested_by: dict | None = None, policy: str = "tier",
            expires_in: float | None = None, source_ref: str | None = None, now: float | None = None,
            notify: bool = True) -> dict:
    """A gated action waits here for people. Idempotent per source_ref (the same proposal is never asked twice)."""
    ensure_schema()
    if never_gated(agent, action):
        raise ApprovalError(400, f"{action} is never gated (escalation / hand-over): run it at once, never queue it")
    if policy not in ("tier", "second_admin"):
        raise ApprovalError(400, f"unknown policy {policy}")
    why = "given by the requesting agent"
    if policy == "second_admin":
        tier, why = "high", "the assistant's sensitive action: a different admin approves"
    elif tier is None:
        tier, why = tier_for(agent, action)
    if tier not in TIERS:
        raise ApprovalError(400, f"tier must be one of {TIERS} (a refused change is never queued)")
    if source_ref:
        old = db.q("SELECT id FROM approval_requests WHERE source_ref=?", (source_ref,), one=True)
        if old:
            return get(old["id"])
    now = now or time.time()
    u = requested_by or {}
    by = u.get("email") or u.get("name") or agent
    rid = db.x("""INSERT INTO approval_requests(agent, action, tier, policy, needed, payload_json, summary, evidence_json,
                  tier_reason, requested_by, requested_by_id, requested_at, expires_at, status, approvals_json, source_ref)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?, 'waiting', '[]', ?)""",
               (agent, action, tier, policy, 1 if policy == "second_admin" else NEEDED[tier],
                json.dumps(payload or {}, ensure_ascii=False, default=str), (summary or "")[:1000],
                json.dumps(evidence or {}, ensure_ascii=False, default=str), why, by, u.get("id"), now,
                now + (expires_in if expires_in is not None else DEFAULT_EXPIRE_S), source_ref))
    _event(rid, "requested", u or {"agent": agent}, "system", why, at=now)
    if notify:
        notify_approvers(rid)
    return get(rid)


def notify_approvers(rid: int, send=None) -> list[str]:
    """Email the people who can approve it (counts and ids only; never call text). Off without SMTP / in tests."""
    r = get(rid)
    if not r or r["notified"]:
        return []
    admins = [e.strip().lower() for e in os.environ.get("ADMIN_EMAILS", "").split(",") if e.strip()]
    to = sorted((owner_emails() | (set(admins) if r["tier"] == "high" else set())) if r["policy"] == "tier"
                else set(admins))
    to = [a for a in to if a != (r["requested_by"] or "").lower()]
    if os.environ.get("APPROVALS_EMAIL", "1") == "0" or not to:
        return []
    from . import mailer
    send = send or mailer.send
    base = mailer.base_url()
    who = {"low": "the product owner", "medium": "the product owner",
           "high": "the product owner and a second admin"}[r["tier"]] if r["policy"] == "tier" else "another admin"
    text = (f"{r['agent']} asks to: {r['action']}\n{r['summary']}\n\nTier: {r['tier']} ({r['tier_reason']}). "
            f"Needs: {who}.\nExpires: {time.strftime('%d %b %H:%M', time.localtime(r['expires_at']))}.\n"
            f"Approve or deny: {base}/harness?tab=approvals (request #{rid})")
    sent = [a for a in to if send(a, f"Sahayak: approval needed: {r['agent']} {r['action']}", text)]
    if sent:
        db.update("approval_requests", rid, notified=1)
    return sent


def gate(agent: str, action: str, payload: dict | None = None, run=None, **kw) -> dict:
    """What an agent calls when it wants to act. Never-gated actions (escalate, hand-over) run here and now, with no
    database write and no wait; everything else becomes a waiting request (its registered executor runs it after the
    approvals). {"status": "done", "result": ...} or the waiting request."""
    if never_gated(agent, action):
        return {"status": "done", "ran_now": True, "result": run(payload or {}) if run else None}
    return request(agent, action, payload, **kw)


# ---------------------------------------------------------------- decisions (people)

def _check_open(r: dict | None, now: float) -> dict:
    if not r:
        raise ApprovalError(404, "approval request not found")
    if r["status"] == "waiting" and now > (r["expires_at"] or 0):
        if _claim(r["id"], OPEN, "expired", decided_at=now):
            _event(r["id"], "expired", at=now)
            _on_closed(get(r["id"]), "expired", None)
        raise ApprovalError(409, "This request expired: the agent must ask again")
    if r["status"] != "waiting":
        raise ApprovalError(409, f"This request is {r['status']}, not waiting for a decision")
    return r


def _is_requester(r: dict, user: dict) -> bool:
    if r.get("requested_by_id") is not None and r["requested_by_id"] == user.get("id"):
        return True
    return bool(user.get("email")) and (r.get("requested_by") or "").lower() == user["email"].lower()


def approve(rid: int, user: dict, via: str = "page", note: str = "", token: str = "", now: float | None = None) -> dict:
    """One person's approval. Runs the action (once) when the last required approval arrives."""
    now = now or time.time()
    with _decide_lock:
        r = _check_open(get(rid), now)
        if not is_person_admin(user):
            raise ApprovalError(403, "Only an admin signed in as a person can approve (not ops, an API key, the bridge "
                                     "or an agent)")
        if _is_requester(r, user):
            raise ApprovalError(409, "The person who asked for it can't approve it")
        apps = r["approvals"] or []
        if any(a.get("user_id") == user.get("id") for a in apps):
            raise ApprovalError(409, "You already approved this; a second approval must come from a different admin")
        owner = is_owner(user)
        have_owner = any(a.get("as") == "owner" for a in apps)
        if r["policy"] == "tier":
            if r["tier"] in ("low", "medium") and not owner:
                raise ApprovalError(403, "The product owner approves this tier")
            if r["tier"] == "high" and not owner and not have_owner and len(apps) >= 1:
                raise ApprovalError(409, "The product owner's approval is still missing")
        apps.append({"user_id": user.get("id"), "name": user.get("name") or user.get("email"), "email": user.get("email"),
                     "as": "owner" if owner and not have_owner else "admin", "at": now, "via": via})
        done = len(apps) >= (r["needed"] or 1) and (r["policy"] == "second_admin" or any(a["as"] == "owner" for a in apps))
        if done:
            if not _claim(rid, OPEN, "approved", approvals_json=apps, decided_at=now,
                          decided_by=", ".join(a["name"] or "" for a in apps)):
                raise ApprovalError(409, "Someone decided this a moment ago")
        else:
            db.update("approval_requests", rid, approvals_json=apps)
            _on_closed(get(rid), "waiting", user)      # 1 of 2: the agent's own table shows it too
        _event(rid, "approved" + ("" if done else f" ({len(apps)} of {r['needed']})"), user, via, note, at=now)
    return _execute(rid, user, token) if done else get(rid)


def _execute(rid: int, user: dict, token: str) -> dict:
    """approved -> executing happens once (one UPDATE wins); the executor runs only for that winner."""
    if not _claim(rid, ("approved",), "executing"):
        return get(rid)
    r = get(rid)
    # every assistant tool runs through actions.decide: its own route, as the approver
    fn = _assistant_run if r["agent"] == "assistant" else _executors.get((r["agent"], r["action"]))
    if not fn:
        db.update("approval_requests", rid, status="approved")   # the agent reads its status and does it
        _event(rid, "approved: no executor here; the agent picks it up")
        _on_closed(get(rid), "approved", user)
        return get(rid)
    try:
        status, result = fn(r, user, token)
    except Exception as e:  # noqa: BLE001
        log.exception("Approved action %s/%s failed", r["agent"], r["action"])
        status, result = "failed", {"error": type(e).__name__}
    db.update("approval_requests", rid, status=status, executed_at=time.time(),
              result_json=json.dumps(result, ensure_ascii=False, default=str)[:4000])
    _event(rid, status, user, "system", json.dumps(result, ensure_ascii=False, default=str)[:300])
    return get(rid)


def deny(rid: int, user: dict, note: str = "", via: str = "page", now: float | None = None) -> dict:
    now = now or time.time()
    with _decide_lock:
        r = _check_open(get(rid), now)
        if not is_person_admin(user):
            raise ApprovalError(403, "Only an admin signed in as a person can deny")
        if r["agent"] == "assistant" and _is_requester(r, user):
            raise ApprovalError(409, "Cancel your own request in the chat; another admin decides it")
        if not _claim(rid, OPEN, "denied", decided_at=now, decided_by=user.get("name") or user.get("email"),
                      note=(note or "")[:500]):
            raise ApprovalError(409, "Someone decided this a moment ago")
        _event(rid, "denied", user, via, note, at=now)
    if r["agent"] == "assistant" and r["payload"].get("assistant_action_id"):
        from .assistant import actions as A
        A.decide(int(r["payload"]["assistant_action_id"]), user, "", False)   # its own row and audit, as before
    _on_closed(get(rid), "denied", user)
    return get(rid)


def sweep(now: float | None = None) -> dict:
    """Expire what waited too long; bring the assistant's sensitive actions into the inbox."""
    ensure_schema()
    now = now or time.time()
    n = 0
    for r in db.q("SELECT id FROM approval_requests WHERE status='waiting' AND expires_at < ?", (now,)):
        if _claim(r["id"], OPEN, "expired", decided_at=now):
            _event(r["id"], "expired", at=now)
            _on_closed(get(r["id"]), "expired", None)
            n += 1
    return {"expired": n, **sync_assistant(now)}


def listing(status: str | None = None, limit: int = 200) -> list[dict]:
    ensure_schema()
    sql, args = "SELECT * FROM approval_requests", []
    if status and status != "all":
        st = [s for s in status.split(",") if s]
        sql += f" WHERE status IN ({','.join('?' * len(st))})"
        args += st
    rows = [_row(r) for r in db.q(sql + " ORDER BY requested_at DESC, id DESC LIMIT ?", (*args, int(limit)))]
    for r in rows:
        r["events"] = events(r["id"])
        r["needs"] = ("another admin (not the person who asked)" if r["policy"] == "second_admin" else
                      "the product owner + a second admin" if r["tier"] == "high" else "the product owner")
    return rows


def _on_closed(r: dict | None, status: str, user: dict | None):
    """Tell the agent's own table how it stands (denied / expired / approved without an executor / waiting for the
    second approval)."""
    if not r:
        return
    ref = r.get("source_ref") or ""
    if ref.startswith("guardian_proposals:"):
        if status == "waiting":
            return
        db.x("UPDATE guardian_proposals SET status=?, decided_at=?, decided_by=? WHERE id=? AND status='waiting_approval'",
             (status, time.time(), (user or {}).get("name") or (user or {}).get("email") or "system",
              int(ref.split(":")[1])))
    elif ref.startswith("proposals:"):
        from .learning import store
        store.from_inbox(int(ref.split(":")[1]), r, status, user)
    elif ref.startswith("assistant_actions:") and status == "expired":
        from .assistant import actions as A
        aid = int(ref.split(":")[1])
        if db.q("SELECT id FROM assistant_actions WHERE id=? AND status='awaiting_approval'", (aid,), one=True):
            db.update("assistant_actions", aid, status="expired")
            A._event(aid, "expired")


# ---------------------------------------------------------------- the pipeline guardian

GUARDIAN_EXPIRE_S = 72 * 3600


def from_guardian(proposal_id: int, incident_id: int, action: str, params: dict, reason: str, now: float) -> dict:
    """Called by guardian.propose: its gated proposal waits here (the guardian's alert already went to the admins)."""
    return request("pipeline_guardian", action, {"guardian_proposal_id": proposal_id, "incident_id": incident_id,
                                                 **(params or {})}, None, reason, {"incident_id": incident_id},
                   expires_in=GUARDIAN_EXPIRE_S, source_ref=f"guardian_proposals:{proposal_id}", now=now, notify=False)


def _guardian_reprocess(r: dict, user: dict, token: str):
    from . import guardian
    res = guardian.reprocess_approved(r["payload"].get("guardian_proposal_id"), user.get("name") or user.get("email"),
                                      int(r["payload"].get("recordings") or 0))
    return "executed", res


SWITCH_HOW = ("Approved, to be done by hand: the app never changes its own settings. On the server, add another free "
              "model or account to the chain for {provider} (for the review chain: RECORDINGS_LLM_CHAIN; for "
              "transcription: the STT provider settings), then release it through the gate (python -m harness.gate, "
              "scripts/deploy.sh). Note the release number on the incident.")


def _guardian_switch(r: dict, user: dict, token: str):
    pid = r["payload"].get("guardian_proposal_id")
    by = user.get("name") or user.get("email")
    db.x("UPDATE guardian_proposals SET status='approved_by_hand', decided_at=?, decided_by=? WHERE id=?",
         (time.time(), by, pid))
    return "approved_manual", {"instructions": SWITCH_HOW.format(provider=r["payload"].get("provider") or "the provider")}


register_executor("pipeline_guardian", "reprocess_more_than_50", _guardian_reprocess)
register_executor("pipeline_guardian", "switch_provider_or_model", _guardian_switch)


# ---------------------------------------------------------------- the assistant's sensitive actions

def sync_assistant(now: float | None = None) -> dict:
    """Sensitive assistant actions waiting for a second admin show in this inbox (app/assistant/actions.py keeps its
    own rules and audit; a decision here goes through actions.decide, the same as its old route)."""
    ensure_schema()
    try:
        from .assistant import actions as A
    except Exception:  # noqa: BLE001
        return {"mirrored": 0}
    made = closed = 0
    for a in db.q("SELECT id, ts, confirmed_at, user_id, user_name, tool, summary, path, method FROM assistant_actions "
                  "WHERE status='awaiting_approval'"):
        ref = f"assistant_actions:{a['id']}"
        if db.q("SELECT id FROM approval_requests WHERE source_ref=?", (ref,), one=True):
            continue
        u = db.q("SELECT id, email, name FROM users WHERE id=?", (a["user_id"],), one=True) or {"id": a["user_id"],
                                                                                              "name": a["user_name"]}
        started = a["confirmed_at"] or a["ts"]
        request("assistant", a["tool"], {"assistant_action_id": a["id"], "route": f"{a['method']} {a['path']}"}, None,
                a["summary"], {}, requested_by=u, policy="second_admin", expires_in=A.APPROVE_S, source_ref=ref,
                now=started)
        made += 1
    # decided on the assistant's own route (or cancelled / expired there): close the mirror
    for r in db.q("SELECT q.id, a.status FROM approval_requests q JOIN assistant_actions a ON "
                  "q.source_ref = 'assistant_actions:' || a.id WHERE q.status='waiting' AND a.status != 'awaiting_approval'"):
        st = {"executed": "executed", "failed": "failed", "denied": "denied", "cancelled": "cancelled"}.get(r["status"],
                                                                                                         "expired")
        if _claim(r["id"], OPEN, st, decided_at=time.time()):
            _event(r["id"], f"{st} on the assistant's own route")
            closed += 1
    return {"mirrored": made, "closed": closed}


def _assistant_run(r: dict, user: dict, token: str):
    from .assistant import actions as A
    out = A.decide(int(r["payload"]["assistant_action_id"]), user, token, True)
    if out.get("error"):
        return "failed", {"error": out["error"]}
    return ("executed" if out.get("status") == "executed" else "failed"), {
        "status": out.get("status"), "result_status": out.get("result_status")}




# ---------------------------------------------------------------- background (started by app.main)

def loop(stop: threading.Event, every_s: float = 60):
    stop.wait(30)
    while not stop.is_set():
        try:
            sweep()
        except Exception:  # noqa: BLE001
            log.exception("Approvals sweep failed")
        stop.wait(every_s)
