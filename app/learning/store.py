"""Proposals of the learning agent: stored, listed, approved, denied, rolled back (docs/LEARNING_AGENT.md).

Who may do what (checked here, whatever route or script calls it):
- low tier: applied by the agent itself only in auto mode (harness/learning.py); in propose-only mode (the default)
  the product owner approves it like a medium one;
- medium: the product owner approves;
- high: the product owner AND a different admin approve; the same person twice counts once;
- anyone with the admin role may deny; ops can read only; nobody can approve a refused proposal;
- the learning agent (bridge key) can submit proposals and report what it did, never approve.
A proposal sent to the server (submit) also waits in the approvals inbox (app/approvals_step.py, the same rules): a
decision on either page is one decision, made in the inbox and mirrored here (from_inbox).
The product owner is PRODUCT_OWNER_EMAILS (comma-separated), or the first of ADMIN_EMAILS when that is not set.
"""
import hashlib
import json
import os
import time
import uuid

from app import db
from .tiers import required_approvals

JSON_COLS = ("tier_reasons", "target_files", "changes_json", "evidence", "feedback_ids", "test_before",
             "test_after", "approvals")
OPEN = ("proposed",)
DONE = ("auto_applied", "approved", "committed", "denied", "rolled_back", "refused", "stale")


class ProposalError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def owner_emails() -> set[str]:
    raw = os.environ.get("PRODUCT_OWNER_EMAILS", "").strip()
    if not raw:
        admins = [e.strip() for e in os.environ.get("ADMIN_EMAILS", "").split(",") if e.strip()]
        raw = admins[0] if admins else ""
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def is_owner(user: dict) -> bool:
    return user.get("role") == "admin" and (user.get("email") or "").lower() in owner_emails()


def changes_key(changes: list[dict]) -> str:
    """Same files with the same new contents = the same proposal (not proposed twice)."""
    h = hashlib.sha256()
    for c in sorted(changes, key=lambda c: c["path"]):
        h.update(c["path"].encode() + b"\0" + (c.get("after") or "").encode() + b"\0")
    return h.hexdigest()[:16]


def sha(text: str | None) -> str | None:
    return None if text is None else hashlib.sha256(text.encode()).hexdigest()


def _row(r: dict | None) -> dict | None:
    if not r:
        return None
    for k in JSON_COLS:
        try:
            r[k] = json.loads(r[k]) if r.get(k) else ([] if k in ("approvals", "tier_reasons", "target_files",
                                                                   "feedback_ids", "changes_json") else None)
        except ValueError:
            pass
    return r


def get(pid: int) -> dict | None:
    return _row(db.q("SELECT * FROM proposals WHERE id=?", (pid,), one=True))


def by_uid(uid: str) -> dict | None:
    return _row(db.q("SELECT * FROM proposals WHERE uid=?", (uid,), one=True))


def find_same(changes: list[dict]) -> dict | None:
    """An earlier proposal with exactly these changes that is still open, or was applied/approved."""
    key = changes_key(changes)
    return _row(db.q("SELECT * FROM proposals WHERE uid LIKE ? AND status NOT IN ('denied','stale','rolled_back') "
                     "ORDER BY id DESC LIMIT 1", (f"%:{key}",), one=True))


def create(p: dict) -> dict:
    """Store a proposal: p has kind, tier, base_tier, tier_reasons, title, rationale, changes (full before/after),
    diff, evidence, feedback_ids, test_before/after/verdict, status, cycle, proposer, versions."""
    changes = p["changes"]
    uid = p.get("uid") or f"{uuid.uuid4().hex[:10]}:{changes_key(changes)}"
    row = {"uid": uid, "ts": p.get("ts") or time.time(), "cycle": p.get("cycle"), "kind": p["kind"],
           "tier": p["tier"], "base_tier": p.get("base_tier") or p["tier"], "tier_reasons": p.get("tier_reasons") or [],
           "title": p.get("title"), "rationale": p.get("rationale"),
           "target_files": sorted({c["path"] for c in changes}), "diff": p.get("diff"),
           "changes_json": [{"path": c["path"], "before_sha": sha(c.get("before")), "after": c.get("after")}
                            for c in changes],
           "evidence": p.get("evidence") or {}, "feedback_ids": p.get("feedback_ids") or [],
           "test_before": p.get("test_before"), "test_after": p.get("test_after"),
           "test_verdict": p.get("test_verdict") or "untested", "status": p.get("status") or "proposed",
           "approvals": [], "needed_approvals": required_approvals(p["tier"]) if p["tier"] != "low" else 1,
           "proposer": p.get("proposer"), "agent_version": p.get("agent_version"),
           "skill_version": str(p.get("skill_version") or ""), "model": p.get("model"), "updated_at": time.time()}
    if p["tier"] == "refused":
        row["status"] = "refused"
    vals = [json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for v in row.values()]
    pid = db.x(f"INSERT INTO proposals({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(vals))
    for fid in row["feedback_ids"]:
        db.x("UPDATE feedback SET status='used_in_proposal', proposal_id=? WHERE id=? AND status='new'", (pid, fid))
    return get(pid)


def set_fields(pid: int, **fields):
    fields["updated_at"] = time.time()
    db.update("proposals", pid, **fields)
    return get(pid)


def listing(status: str | None = None, limit: int = 200) -> list[dict]:
    sql, args = "SELECT * FROM proposals", []
    if status:
        sql += f" WHERE status IN ({','.join('?' * len(status.split(',')))})"
        args += status.split(",")
    rows = [_row(r) for r in db.q(sql + " ORDER BY id DESC LIMIT ?", (*args, limit))]
    for r in rows:
        r["changes_json"] = [{"path": c["path"], "before_sha": c.get("before_sha")} for c in r["changes_json"] or []]
    return rows


# ------------------------------------------------------------------ decisions (people)

def approve(pid: int, user: dict, note: str = "") -> dict:
    p = get(pid)
    if not p:
        raise ProposalError(404, "proposal not found")
    if user.get("role") != "admin" or user.get("read_only") or user.get("api_key_id"):
        raise ProposalError(403, "Only an admin, signed in as a person, can approve proposals")
    if p["status"] != "proposed":
        raise ProposalError(409, f"This proposal is {p['status']}, not waiting for approval")
    if p["tier"] == "refused":
        raise ProposalError(409, "A refused change can never be approved")
    apps = p["approvals"] or []
    if any(a.get("user_id") == user.get("id") for a in apps):
        raise ProposalError(409, "You already approved this; a second approval must come from a different admin")
    if (p.get("proposer") or "").lower() in {(user.get("email") or "").lower(), str(user.get("id"))}:
        raise ProposalError(409, "The person who proposed a change can't approve it")
    owner = is_owner(user)
    have_owner = any(a.get("as") == "owner" for a in apps)
    if p["tier"] in ("low", "medium") and not owner:
        raise ProposalError(403, "The product owner approves this tier")
    if p["tier"] == "high" and not owner and not have_owner and len(apps) >= 1:
        raise ProposalError(409, "The product owner's approval is still missing")
    if _inbox_decide("approve", pid, user, note):
        return get(pid)
    apps.append({"user_id": user.get("id"), "name": user.get("name") or user.get("email"),
                 "email": user.get("email"), "as": "owner" if owner and not have_owner else "admin", "at": time.time(),
                 "note": note[:500]})
    need = p["needed_approvals"] or 1
    done = len(apps) >= need and any(a["as"] == "owner" for a in apps)
    fields = {"approvals": apps}
    if done:
        fields.update(status="approved", decided_at=time.time(), decision_note=note[:500])
    return set_fields(pid, **fields)


def deny(pid: int, user: dict, note: str = "") -> dict:
    p = get(pid)
    if not p:
        raise ProposalError(404, "proposal not found")
    if user.get("role") != "admin" or user.get("read_only") or user.get("api_key_id"):
        raise ProposalError(403, "Only an admin, signed in as a person, can deny proposals")
    if p["status"] != "proposed":
        raise ProposalError(409, f"This proposal is {p['status']}, not waiting for a decision")
    if _inbox_decide("deny", pid, user, note):
        return get(pid)
    out = set_fields(pid, status="denied", denied_by=user.get("name") or user.get("email"), decided_at=time.time(),
                     decision_note=note[:500])
    _release_feedback(pid)
    return out


def _release_feedback(pid: int):
    db.x("UPDATE feedback SET status='new', proposal_id=NULL WHERE proposal_id=? AND status='used_in_proposal'", (pid,))


# ------------------------------------------------------------------ the approvals inbox (app/approvals_step.py)

INBOX_EXPIRE_S = 30 * 86400     # four weekly cycles; then the proposal is stale and its feedback counts again
CARD_KINDS = ("card_wording", "new_card", "recognition_phrasing", "taxonomy_change")   # last: the taxonomy curator (laptop)


def _ref(pid: int) -> str:
    return f"proposals:{pid}"


def to_inbox(p: dict) -> dict | None:
    """A proposal that waits for people is one request in the approvals inbox (ids and file names only, no call text)."""
    from app import approvals_step
    if p["status"] != "proposed" or p["tier"] == "refused":
        return None
    action = "card_change" if p["kind"] in CARD_KINDS else "playbook_change"    # the registry's gated actions
    return approvals_step.request(
        "learning_agent", action, {"proposal_id": p["id"], "kind": p["kind"], "files": p["target_files"]}, p["tier"],
        f"Proposal #{p['id']} ({p['kind']}): {p['title'] or ''} (diff, evidence and tests: Proposals tab)",
        {"proposal_id": p["id"], "test_verdict": p["test_verdict"]},
        requested_by={"name": p.get("proposer") or "learning_agent"}, expires_in=INBOX_EXPIRE_S, source_ref=_ref(p["id"]))


def _inbox_decide(what: str, pid: int, user: dict, note: str) -> bool:
    """Decide the proposal's inbox request, when it has a waiting one. False: a laptop-only proposal, decided here."""
    from app import approvals_step
    r = approvals_step.by_ref(_ref(pid))
    if not r or r["status"] != "waiting":
        return False
    try:
        getattr(approvals_step, what)(r["id"], user, note=note)
    except approvals_step.ApprovalError as e:
        raise ProposalError(e.status, str(e))
    return True


def from_inbox(pid: int, r: dict, status: str, user: dict | None):
    """The inbox's decision, mirrored on the proposal: waiting (1 of 2 approvals) | approved | denied | expired."""
    p = get(pid)
    if not p or p["status"] != "proposed":
        return
    if status in ("waiting", "approved"):
        f = {"approvals": r["approvals"]}
        if status == "approved":
            f.update(status="approved", decided_at=time.time())
        set_fields(pid, **f)
    elif status in ("denied", "expired"):
        by = (user or {}).get("name") or (user or {}).get("email")
        set_fields(pid, decided_at=time.time(),
                   **({"status": "denied", "denied_by": by, "decision_note": r.get("note") or ""} if status == "denied" else
                      {"status": "stale", "decision_note": "nobody decided it in time"}))
        _release_feedback(pid)


def request_rollback(pid: int, user: dict, note: str = "") -> dict:
    """One click on /harness: the previous file version comes back (the bridge restores it, harness/learning.py)."""
    p = get(pid)
    if not p:
        raise ProposalError(404, "proposal not found")
    if user.get("role") != "admin" or user.get("read_only") or user.get("api_key_id"):
        raise ProposalError(403, "Only an admin can roll back")
    if p["status"] != "auto_applied":
        raise ProposalError(409, "Only an auto-applied low-tier change is rolled back here; an approved change lives "
                                 "on its own branch and is reverted with a normal release")
    return set_fields(pid, status="rollback_requested", decision_note=f"rollback asked by "
                      f"{user.get('name') or user.get('email')}: {note}"[:500], decided_at=time.time())


# ------------------------------------------------------------------ the bridge (HARNESS_SUBMIT_KEY)

BRIDGE_FIELDS = ("status", "test_before", "test_after", "test_verdict", "applied_at", "applied_by", "rollback_ref",
                 "branch", "commit_sha")
BRIDGE_STATUSES = ("proposed", "auto_applied", "committed", "rolled_back", "refused", "stale")
# What the bridge may change on a proposal the server already has. Its own copy can be older than a decision made here
# (it sends first, then fetches decisions), so a status it may not set is ignored, never applied.
BRIDGE_MOVES = {"proposed": ("auto_applied", "refused", "stale"), "approved": ("committed", "stale"),
                "auto_applied": ("rolled_back",), "rollback_requested": ("rolled_back",)}


def submit(rows: list[dict]) -> dict:
    """Proposals sent by the laptop bridge. New ones are stored as sent (tier recomputed here from the changes);
    known ones only get the bridge's own fields: it can never write approvals or mark something approved."""
    from .tiers import classify
    made, updated = 0, 0
    for r in rows[:200]:
        old = by_uid(r.get("uid") or "")
        if not old:
            ch = [{"path": c["path"], "before": c.get("before"), "after": c.get("after")} for c in r.get("changes") or []]
            t = classify(ch)
            # the server never lowers a tier: the bridge may have raised a low change to medium (tests got worse)
            tier = max((r.get("tier") or "low", t["tier"]), key=lambda x: {"low": 0, "medium": 1, "high": 2, "refused": 3}[x])
            new = create({**r, "changes": ch, "tier": tier, "tier_reasons": t["reasons"] + (r.get("tier_reasons") or []),
                    "status": "proposed" if r.get("status") not in BRIDGE_STATUSES else r["status"]})
            to_inbox(new)
            made += 1
        else:
            f = {k: r[k] for k in BRIDGE_FIELDS if k in r}
            if f.get("status") and (f["status"] not in BRIDGE_MOVES.get(old["status"], ()) or
                                    (f["status"] == "auto_applied" and old["tier"] != "low")):
                f.pop("status")
            if f:
                set_fields(old["id"], **f)
                updated += 1
            if f.get("status"):
                from app import approvals_step
                approvals_step.close_ref(_ref(old["id"]), "executed" if f["status"] == "committed" else "cancelled",
                                         f"proposal {f['status']} by the learning agent's bridge")
    return {"created": made, "updated": updated}


# ------------------------------------------------------------------ the low tier's track record

def clean_cycles() -> int:
    """Most recent weekly cycles in a row (cycles without low-tier proposals are skipped) in which the owner accepted
    every low-tier proposal made in propose-only mode. The low tier auto-applies only after 2."""
    rows = db.q("SELECT cycle, status, approvals FROM proposals WHERE base_tier='low' AND cycle IS NOT NULL "
                "ORDER BY cycle DESC, id")
    by = {}
    for r in rows:
        by.setdefault(r["cycle"], []).append(r)
    n = 0
    for cyc in sorted(by, reverse=True):
        rs = by[cyc]
        ok = all(r["status"] in ("approved", "committed", "auto_applied") and
                 (r["status"] == "auto_applied" or any(a.get("as") == "owner" for a in json.loads(r["approvals"] or "[]")))
                 for r in rs)
        if any(r["status"] == "rolled_back" for r in rs) or not ok:
            break
        n += 1
    return n
