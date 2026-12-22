"""The approval step (app/approvals_step.py, docs/APPROVAL_STEP.md): one inbox for every agent's gated actions,
approver rules in code, expiry, exactly-once execution, escalations never wait, the guardian's proposals and the
assistant's sensitive actions in the same inbox, the API for signed-in people only. Synthetic data; no email."""
import hashlib
import json
import os
import tempfile
import threading
import time

import pytest

os.environ["AGENT_ENGINE"] = "rules"

OWNER = {"id": 1, "email": "owner@t.in", "name": "Owner", "role": "admin"}
ADMIN2 = {"id": 2, "email": "a2@t.in", "name": "Admin Two", "role": "admin"}
ADMIN3 = {"id": 3, "email": "a3@t.in", "name": "Admin Three", "role": "admin"}
OPS = {"id": 4, "email": "ops@t.in", "name": "Ops", "role": "ops"}
API_KEY = {"id": None, "api_key_id": 7, "name": "analysis (API)", "email": None, "role": "admin", "read_only": False}
READ_KEY = {"id": None, "api_key_id": 8, "name": "read (API)", "email": None, "role": "ops", "read_only": True}
BRIDGE = {"id": 9, "email": "bridge@t.in", "role": "admin", "bridge": True}
ASSISTANT = {"id": 10, "role": "admin", "agent": "assistant", "email": "assistant@t.in"}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    from app import approvals_step as S, db, guardian
    d = tempfile.mkdtemp()
    db.reset_connection(os.path.join(d, "t.db"))
    S._schema_for = None
    guardian._schema_for = None
    guardian._limits_cache.clear()
    monkeypatch.setenv("PRODUCT_OWNER_EMAILS", "owner@t.in")
    monkeypatch.delenv("ADMIN_EMAILS", raising=False)
    monkeypatch.setenv("APPROVALS_EMAIL", "0")
    for u in (OWNER, ADMIN2, ADMIN3, OPS):
        db.x("INSERT INTO users(id, email, name, password_hash, role, created_at) VALUES(?,?,?,?,?,?)",
             (u["id"], u["email"], u["name"], "x", u["role"], time.time()))
    yield
    S._executors.pop(("test_agent", "pay_out_money"), None)
    S._executors.pop(("test_agent", "close_ticket"), None)
    db.reset_connection(None)


def _counter(S, agent, action):
    ran = []
    S.register_executor(agent, action, lambda r, u, t: (ran.append(r["id"]) or "executed", {"ok": True}))
    return ran


def test_tiers_from_the_registry_and_escalation_never_gated():
    from app import approvals_step as S
    assert S.tier_for("voice_agent", "close_ticket")[0] == "medium"
    assert S.tier_for("voice_agent", "settlement_account_change")[0] == "high"     # money
    assert S.tier_for("voice_agent", "outbound_call_list")[0] == "high"            # outbound
    assert S.tier_for("pipeline_guardian", "reprocess_more_than_50")[0] == "medium"
    assert S.tier_for("pipeline_guardian", "switch_provider_or_model")[0] == "medium"
    assert S.tier_for("learning_agent", "card_change")[0] == "medium"
    assert "fail closed" in S.tier_for("voice_agent", "something_new")[1]
    assert S.never_gated("voice_agent", "escalate") and S.never_gated("follow_up_agent", "hand_over")
    assert not S.needs_approval("voice_agent", "escalate") and S.needs_approval("voice_agent", "close_ticket")
    with pytest.raises(S.ApprovalError):
        S.request("voice_agent", "escalate", {"call_id": 1})


def test_escalation_runs_at_once_and_writes_nothing():
    from app import approvals_step as S, db
    ran = []
    out = S.gate("voice_agent", "escalate", {"call_id": 5}, run=lambda p: ran.append(p) or "handed over")
    assert out == {"status": "done", "ran_now": True, "result": "handed over"} and ran == [{"call_id": 5}]
    S.ensure_schema()
    assert db.q("SELECT COUNT(*) n FROM approval_requests", one=True)["n"] == 0
    w = S.gate("voice_agent", "close_ticket", {"ticket_id": 3}, summary="CSP says solved")
    assert w["status"] == "waiting" and w["tier"] == "medium"


def test_medium_needs_the_product_owner_only():
    from app import approvals_step as S
    ran = _counter(S, "test_agent", "close_ticket")
    r = S.request("test_agent", "close_ticket", {"ticket_id": 1}, "medium", "close it")
    for who in (ADMIN2, OPS, API_KEY, READ_KEY, BRIDGE, ASSISTANT):
        with pytest.raises(S.ApprovalError):
            S.approve(r["id"], who)
    assert S.get(r["id"])["status"] == "waiting" and ran == []
    out = S.approve(r["id"], OWNER)
    assert out["status"] == "executed" and ran == [r["id"]]
    ev = [e["event"] for e in S.events(r["id"])]
    assert ev == ["requested", "approved", "executed"]


def test_high_needs_owner_and_a_different_admin():
    from app import approvals_step as S
    ran = _counter(S, "test_agent", "pay_out_money")
    a = S.request("test_agent", "pay_out_money", {}, None, "refund 10")
    assert a["tier"] == "high" and a["needed"] == 2
    assert S.approve(a["id"], ADMIN2)["status"] == "waiting"          # admin first is fine...
    with pytest.raises(S.ApprovalError, match="product owner"):
        S.approve(a["id"], ADMIN3)                                     # ...but two admins without the owner are not
    assert S.approve(a["id"], OWNER)["status"] == "executed" and len(ran) == 1
    b = S.request("test_agent", "pay_out_money", {}, None, "refund 20")
    S.approve(b["id"], OWNER)
    with pytest.raises(S.ApprovalError, match="already approved"):
        S.approve(b["id"], OWNER)                                      # same person twice counts once
    assert S.get(b["id"])["status"] == "waiting" and len(ran) == 1


def test_requester_cannot_approve_and_owner_falls_back_to_first_admin(monkeypatch):
    from app import approvals_step as S
    r = S.request("test_agent", "close_ticket", {}, "medium", "x", requested_by=OWNER)
    with pytest.raises(S.ApprovalError, match="asked"):
        S.approve(r["id"], OWNER)
    monkeypatch.delenv("PRODUCT_OWNER_EMAILS")
    monkeypatch.setenv("ADMIN_EMAILS", "a2@t.in, owner@t.in")
    assert S.owner_emails() == {"a2@t.in"} and S.is_owner(ADMIN2) and not S.is_owner(OWNER)


def test_expiry_and_deny():
    from app import approvals_step as S
    r = S.request("test_agent", "close_ticket", {}, "medium", "x", expires_in=60, now=1000.0)
    with pytest.raises(S.ApprovalError, match="expired"):
        S.approve(r["id"], OWNER, now=1061.0)
    assert S.get(r["id"])["status"] == "expired"
    r2 = S.request("test_agent", "close_ticket", {}, "medium", "y", expires_in=60, now=1000.0)
    assert S.sweep(now=2000.0)["expired"] == 1 and S.get(r2["id"])["status"] == "expired"
    r3 = S.request("test_agent", "close_ticket", {}, "medium", "z")
    with pytest.raises(S.ApprovalError):
        S.deny(r3["id"], OPS)
    assert S.deny(r3["id"], ADMIN2, "not now")["status"] == "denied"
    with pytest.raises(S.ApprovalError):
        S.approve(r3["id"], OWNER)


def test_executed_exactly_once_under_replay_and_races():
    from app import approvals_step as S
    ran = _counter(S, "test_agent", "close_ticket")
    r = S.request("test_agent", "close_ticket", {}, "medium", "x")
    errs = []

    def go():
        try:
            S.approve(r["id"], OWNER)
        except S.ApprovalError as e:
            errs.append(e.status)
    ts = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert ran == [r["id"]] and len(errs) == 7
    with pytest.raises(S.ApprovalError):
        S.approve(r["id"], OWNER)                    # replayed later
    assert S._execute(r["id"], OWNER, "") ["status"] == "executed" and ran == [r["id"]]
    again = S.request("test_agent", "close_ticket", {}, "medium", "x", source_ref="t:1")
    assert S.request("test_agent", "close_ticket", {}, "medium", "x", source_ref="t:1")["id"] == again["id"]


def test_no_executor_ends_approved_for_the_agent_to_pick_up():
    from app import approvals_step as S
    r = S.request("learning_agent", "card_change", {"proposal_id": 4}, "medium", "card wording")
    assert S.approve(r["id"], OWNER)["status"] == "approved"


def test_notify_emails_the_right_approvers(monkeypatch):
    from app import approvals_step as S
    monkeypatch.setenv("APPROVALS_EMAIL", "1")
    monkeypatch.setenv("ADMIN_EMAILS", "owner@t.in,a2@t.in")
    sent = []
    m = S.request("test_agent", "close_ticket", {}, "medium", "x", notify=False)
    assert S.notify_approvers(m["id"], send=lambda to, s, t: sent.append(to) or True) == ["owner@t.in"]
    h = S.request("test_agent", "pay_out_money", {}, None, "y", requested_by=ADMIN2, notify=False)
    sent.clear()
    assert S.notify_approvers(h["id"], send=lambda to, s, t: sent.append((to, t)) or True) == ["owner@t.in"]
    assert "harness?tab=approvals" in sent[0][1]


# ---------------------------------------------------------------- the pipeline guardian

def _guardian_failures(n):
    from app import db, guardian
    guardian.ensure_schema()
    for i in range(n):
        rid = db.x("""INSERT INTO recordings(sha256, rm_id, mode, file_path, uploaded_at, status, attempts, error)
                      VALUES(?, NULL, 'rm', 'x.m4a', ?, 'failed', 3, 'Sarvam 500 server error')""", (f"g{i}", 1000.0))
        db.x("INSERT INTO guardian_failures(recording_id, first_seen_at, category, error) VALUES(?,?,?,?)",
             (rid, 1000.0, "server", "500"))


def test_guardian_proposals_wait_in_the_inbox_and_run_bounded_after_approval(monkeypatch):
    from app import approvals_step as S, db, guardian
    _guardian_failures(60)
    iid = db.x("INSERT INTO guardian_incidents(kind, scope, key, status, opened_at, actions_json) VALUES(?,?,?,?,?,?)",
               ("failed_transcriptions", "transcription", "k", "open", 1000.0, "[]"))
    pid = guardian.propose(iid, "reprocess_more_than_50", {"recordings": 60}, "60 failed", time.time())
    sw = guardian.propose(iid, "switch_provider_or_model", {"provider": "groq"}, "quota", time.time())
    inbox = {r["action"]: r for r in S.listing("waiting")}
    assert set(inbox) == {"reprocess_more_than_50", "switch_provider_or_model"}
    assert inbox["reprocess_more_than_50"]["payload"]["guardian_proposal_id"] == pid
    assert db.q("SELECT COUNT(*) n FROM recordings WHERE status='failed'", one=True)["n"] == 60   # nothing ran
    with pytest.raises(S.ApprovalError):
        S.approve(inbox["reprocess_more_than_50"]["id"], ADMIN2)       # medium: the owner
    retried = []
    monkeypatch.setattr("app.recordings.reprocess", lambda i: retried.append(i) or True)
    out = S.approve(inbox["reprocess_more_than_50"]["id"], OWNER)
    assert out["status"] == "executed" and out["result"]["retried"] == 60 and len(retried) == 60
    assert db.q("SELECT status FROM guardian_proposals WHERE id=?", (pid,), one=True)["status"] == "done"
    assert "re-processed 60" in db.q("SELECT actions_json FROM guardian_incidents WHERE id=?", (iid,), one=True)["actions_json"]
    m = S.approve(inbox["switch_provider_or_model"]["id"], OWNER)
    assert m["status"] == "approved_manual" and "by hand" in m["result"]["instructions"]
    assert db.q("SELECT status FROM guardian_proposals WHERE id=?", (sw,), one=True)["status"] == "approved_by_hand"


def test_guardian_reprocess_is_bounded():
    from app import guardian
    _guardian_failures(5)
    got = []
    assert guardian.reprocess_approved(None, "Owner", 10**6, retry=lambda i: got.append(i) or True)["limit"] == 500
    assert len(got) == 5


def test_guardian_denied_proposal_is_marked():
    from app import approvals_step as S, db, guardian
    guardian.ensure_schema()
    pid = guardian.propose(1, "switch_provider_or_model", {"provider": "groq"}, "quota", time.time())
    rid = S.listing("waiting")[0]["id"]
    S.deny(rid, ADMIN2, "no")
    assert db.q("SELECT status FROM guardian_proposals WHERE id=?", (pid,), one=True)["status"] == "denied"


# ---------------------------------------------------------------- the assistant's sensitive actions

def _assistant_action(user, status="awaiting_approval"):
    from app import db
    return db.x("""INSERT INTO assistant_actions(ts, user_id, user_name, role, tool, kind, method, path, args_json,
                   args_hash, summary, status, confirmed_at, events_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (time.time(), user["id"], user["name"], "admin", "delete_user", "sensitive", "DELETE", "/api/users/4",
                 "{}", "h", "Delete user 4", status, time.time(), "[]"))


def test_assistant_sensitive_actions_show_in_the_inbox_and_keep_their_rule(monkeypatch):
    from app import approvals_step as S, db
    from app.assistant import actions as A
    aid = _assistant_action(ADMIN2)
    assert S.sweep()["mirrored"] == 1 and S.sweep()["mirrored"] == 0
    r = S.listing("waiting")[0]
    assert r["agent"] == "assistant" and r["policy"] == "second_admin" and r["needs"].startswith("another admin")
    with pytest.raises(S.ApprovalError, match="asked"):
        S.approve(r["id"], ADMIN2)                                      # the requester
    with pytest.raises(S.ApprovalError):
        S.approve(r["id"], OPS)
    calls = []

    def fake_execute(rid, user, token):
        calls.append((rid, user["id"]))
        db.update("assistant_actions", rid, status="executed")
        return {**A.card(rid), "result_status": 200}
    monkeypatch.setattr(A, "execute", fake_execute)
    out = S.approve(r["id"], ADMIN3)                                    # any other admin: the existing rule
    assert out["status"] == "executed" and calls == [(aid, ADMIN3["id"])]
    # decided on the assistant's own (old) route: the mirror closes
    aid2 = _assistant_action(ADMIN2)
    S.sweep()
    db.update("assistant_actions", aid2, status="denied")
    S.sweep()
    assert [x["status"] for x in S.listing("all") if x["payload"].get("assistant_action_id") == aid2] == ["denied"]


# ---------------------------------------------------------------- API

def _client_as(c, user):
    from app import db
    tok = f"t-{user['id']}"
    db.x("INSERT OR IGNORE INTO sessions(token_hash, user_id, created_at, expires_at) VALUES(?,?,?,?)",
         (hashlib.sha256(tok.encode()).hexdigest(), user["id"], time.time(), time.time() + 3600))
    c.cookies.set("eko_session", tok)


def test_api_signed_in_people_only(monkeypatch):
    from fastapi.testclient import TestClient
    from app import approvals_step as S, main
    ran = _counter(S, "test_agent", "close_ticket")
    r = S.request("test_agent", "close_ticket", {}, "medium", "x")
    c = TestClient(main.app)
    assert c.get("/api/approvals-inbox").status_code == 401
    _client_as(c, OPS)
    assert c.get("/api/approvals-inbox").json()["requests"][0]["id"] == r["id"]
    assert c.post(f"/api/approvals-inbox/{r['id']}/approve").status_code == 403
    _client_as(c, ADMIN2)
    assert c.post(f"/api/approvals-inbox/{r['id']}/approve").status_code == 403         # not the owner
    _client_as(c, OWNER)
    # the assistant's header without a confirmed action of this person: refused
    assert c.post(f"/api/approvals-inbox/{r['id']}/approve", headers={"x-assistant-action": "99"}).status_code == 403
    j = c.post(f"/api/approvals-inbox/{r['id']}/approve", json={"note": "ok"})
    assert j.status_code == 200 and j.json()["status"] == "executed" and ran == [r["id"]]
    assert j.json()["events"][1]["via"] == "page"
    assert c.post(f"/api/approvals-inbox/{r['id']}/approve").status_code == 409
    monkeypatch.setattr("app.integrations.service_for_key", lambda k: dict(API_KEY))
    c2 = TestClient(main.app)
    assert c2.get("/api/approvals-inbox", headers={"authorization": "Bearer k"}).status_code == 403
    assert c2.post(f"/api/approvals-inbox/{r['id']}/approve", headers={"authorization": "Bearer k"}).status_code == 403


def test_api_assistant_confirmed_approval_is_recorded():
    from fastapi.testclient import TestClient
    from app import approvals_step as S, db, main
    ran = _counter(S, "test_agent", "close_ticket")
    r = S.request("test_agent", "close_ticket", {}, "medium", "x")
    aid = db.x("""INSERT INTO assistant_actions(ts, user_id, user_name, role, tool, kind, status, confirmed_at, events_json)
                  VALUES(?,?,?,?,?,?,?,?,?)""", (time.time(), OWNER["id"], "Owner", "admin", "approve_request", "change",
                                                 "proposed", time.time(), "[]"))
    c = TestClient(main.app)
    _client_as(c, OWNER)
    j = c.post(f"/api/approvals-inbox/{r['id']}/approve", headers={"x-assistant-action": str(aid)})
    assert j.status_code == 200 and j.json()["events"][1]["via"] == f"assistant-confirmed (action #{aid})"
    assert ran == [r["id"]]
