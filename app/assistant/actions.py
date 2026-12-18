"""Assistant actions: proposed by the model, confirmed by a click, approved by a second admin when sensitive, run
through the SAME route the page's button uses, as the person who confirmed (or approved) it. Every step is a row
in assistant_actions (the audit log)."""
import hashlib
import json
import re
import time

from .. import db
from . import tools as T

CONFIRM_S = 10 * 60          # a proposal must be confirmed within 10 minutes
APPROVE_S = 24 * 3600        # a sensitive action must be approved within 24 hours
SECRET_KEYS = re.compile(r"token|secret|password|key|cookie|hash|reset", re.I)


def redact(obj):
    """Values of secret-looking keys never reach the model, the log or another user."""
    if isinstance(obj, dict):
        return {k: ("[hidden]" if SECRET_KEYS.search(str(k)) and not isinstance(v, (dict, list)) and k not in
                    ("token_id", "label") else redact(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(x) for x in obj]
    return obj


def _hash(tool: str, args: dict) -> str:
    return hashlib.sha256(json.dumps([tool, args], sort_keys=True).encode()).hexdigest()[:16]


def _event(row_id: int, what: str, who: str = ""):
    r = db.q("SELECT events_json FROM assistant_actions WHERE id=?", (row_id,), one=True)
    ev = json.loads((r or {}).get("events_json") or "[]")
    ev.append({"ts": round(time.time(), 1), "event": what, "by": who})
    db.update("assistant_actions", row_id, events_json=json.dumps(ev))


def route_path(tool: str, args: dict) -> tuple[str, dict]:
    """Fill the route's {placeholders} from args; the rest is the body (or the query for GET)."""
    path, rest = T.TOOLS[tool]["path"], dict(args)
    for k in re.findall(r"\{(\w+)\}", path):
        if k not in rest:
            raise ValueError(f"{k} is needed")
        path = path.replace("{" + k + "}", str(int(rest.pop(k))))
    return path, rest


def describe(tool: str, args: dict) -> str:
    t = T.TOOLS[tool]
    shown = ", ".join(f"{k}={v}" for k, v in args.items() if v not in (None, ""))
    return f"{t['description']} ({shown})" if shown else t["description"]


def propose(user: dict, tool: str, args: dict, page: str = "", conversation: str = "", model: str = "",
            version: str = "") -> dict:
    t = T.TOOLS.get(tool)
    role = user.get("role")
    base = dict(ts=time.time(), user_id=user.get("id"), user_name=user.get("name") or user.get("email"), role=role,
                page=page, conversation=conversation, tool=tool, kind=(t or {}).get("kind"),
                args_json=json.dumps(redact(args), ensure_ascii=False), model=model, version=version)
    if not t or role not in t["roles"] or t["kind"] not in ("change", "sensitive"):
        rid = db.x("INSERT INTO assistant_actions(ts,user_id,user_name,role,page,conversation,tool,kind,args_json,"
                   "status,summary,model,version,events_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (base["ts"], base["user_id"], base["user_name"], role, page, conversation, tool, base["kind"],
                    base["args_json"], "refused", "not allowed for this role", model, version, "[]"))
        return {"id": rid, "status": "refused", "summary": f"{tool} is not something you can do here"}
    path, _ = route_path(tool, args)
    rid = db.x("INSERT INTO assistant_actions(ts,user_id,user_name,role,page,conversation,tool,kind,method,path,"
               "args_json,args_hash,summary,status,model,version,events_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (base["ts"], base["user_id"], base["user_name"], role, page, conversation, tool, t["kind"], t["method"],
                path, json.dumps(args, ensure_ascii=False), _hash(tool, args), describe(tool, args), "proposed",
                model, version, "[]"))
    _event(rid, "proposed", base["user_name"])
    return card(rid)


def card(rid: int) -> dict:
    r = db.q("SELECT * FROM assistant_actions WHERE id=?", (rid,), one=True)
    return {"id": r["id"], "tool": r["tool"], "kind": r["kind"], "status": r["status"], "summary": r["summary"],
            "method": r["method"], "path": r["path"], "by": r["user_name"],
            "needs_second_approver": r["kind"] == "sensitive", "args": redact(json.loads(r["args_json"] or "{}"))}


def call_route(method: str, path: str, data: dict | None, token: str, extra_headers: dict | None = None):
    """A route of this app, in-process, with the person's own session: its role checks and ownership rules apply."""
    from fastapi.testclient import TestClient
    from ..main import app
    from .. import auth
    with_body = method in ("POST", "PATCH", "PUT")
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.request(method, path, json=(data or {}) if with_body else None,
                          params=None if with_body else {k: v for k, v in (data or {}).items() if v is not None},
                          headers={"cookie": f"{auth.COOKIE}={token}", **(extra_headers or {})})
    try:
        body = resp.json()
    except ValueError:
        body = f"{len(resp.content)} bytes" if resp.status_code < 400 else resp.text[:300]
    return resp.status_code, body


def _run(r: dict, token: str, actor_header: str) -> tuple[int, dict | str]:
    path, rest = route_path(r["tool"], json.loads(r["args_json"] or "{}"))
    return call_route(r["method"], path, rest, token,
                      {"x-assistant-action": str(r["id"]), "x-assistant-actor": actor_header})


def confirm(rid: int, user: dict, token: str) -> dict:
    r = db.q("SELECT * FROM assistant_actions WHERE id=?", (rid,), one=True)
    if not r or r["user_id"] != user.get("id"):
        return {"error": "not found"}
    if r["status"] != "proposed":
        return {"error": f"already {r['status']}"}
    if time.time() - r["ts"] > CONFIRM_S:
        db.update("assistant_actions", rid, status="expired")
        _event(rid, "expired")
        return {"error": "This proposal expired: ask again."}
    if _hash(r["tool"], json.loads(r["args_json"])) != r["args_hash"]:
        return {"error": "changed since it was proposed"}
    db.update("assistant_actions", rid, confirmed_at=time.time())
    _event(rid, "confirmed", user.get("name") or "")
    if r["kind"] == "sensitive":
        db.update("assistant_actions", rid, status="awaiting_approval")
        _event(rid, "awaiting_approval")
        return {**card(rid), "note": "Sent for approval: another admin must approve it on the Engineering Harness "
                                     "page (Approvals) before it runs."}
    return execute(rid, user, token)


def execute(rid: int, user: dict, token: str) -> dict:
    r = db.q("SELECT * FROM assistant_actions WHERE id=?", (rid,), one=True)
    status, body = _run(r, token, user.get("name") or "")
    ok = 200 <= status < 300
    shown = body if T.TOOLS[r["tool"]].get("secret_result") and ok else redact(body)
    note = json.dumps(redact(body), ensure_ascii=False)[:500] if not isinstance(body, str) else body[:500]
    db.update("assistant_actions", rid, status="executed" if ok else "failed", result_status=status, result_note=note)
    _event(rid, "executed" if ok else f"failed {status}", user.get("name") or "")
    return {**card(rid), "result_status": status, "result": shown}


def cancel(rid: int, user: dict) -> dict:
    r = db.q("SELECT * FROM assistant_actions WHERE id=?", (rid,), one=True)
    if not r or r["user_id"] != user.get("id") or r["status"] not in ("proposed", "awaiting_approval"):
        return {"error": "not found"}
    db.update("assistant_actions", rid, status="cancelled")
    _event(rid, "cancelled", user.get("name") or "")
    return card(rid)


def decide(rid: int, approver: dict, token: str, approve: bool) -> dict:
    """A second admin approves (runs it, as the approver) or denies a sensitive action. Never the requester."""
    r = db.q("SELECT * FROM assistant_actions WHERE id=?", (rid,), one=True)
    if not r or r["status"] != "awaiting_approval":
        return {"error": "nothing to approve"}
    if approver.get("role") != "admin":
        return {"error": "only an admin can approve"}
    if approver.get("id") == r["user_id"]:
        return {"error": "the person who asked cannot approve it: another admin must"}
    if time.time() - (r["confirmed_at"] or r["ts"]) > APPROVE_S:
        db.update("assistant_actions", rid, status="expired")
        _event(rid, "expired")
        return {"error": "expired (24 h)"}
    db.update("assistant_actions", rid, approver_id=approver.get("id"), approver_name=approver.get("name"),
              decided_at=time.time())
    if not approve:
        db.update("assistant_actions", rid, status="denied")
        _event(rid, "denied", approver.get("name") or "")
        return card(rid)
    _event(rid, "approved", approver.get("name") or "")
    return execute(rid, approver, token)


def pending_approvals() -> list[dict]:
    return [card(r["id"]) | {"asked_at": r["ts"]} for r in
            db.q("SELECT id, ts FROM assistant_actions WHERE status='awaiting_approval' ORDER BY ts")]


def log(limit: int = 200) -> list[dict]:
    rows = db.q("SELECT id, ts, user_name, role, page, tool, kind, status, summary, approver_name, result_status, "
                "events_json FROM assistant_actions ORDER BY id DESC LIMIT ?", (limit,))
    for r in rows:
        r["events"] = json.loads(r.pop("events_json") or "[]")
    return rows
