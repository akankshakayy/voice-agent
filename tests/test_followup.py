"""Follow-up agent (app/followup.py): due-time parsing, overdue tickets and open items, repeat issues, flags that clear,
gated actions only proposed, the RM digest, and the read-only API with RMs limited to their own CSPs. Synthetic data
only; no network."""
import hashlib
import json
import os
import tempfile
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

os.environ["AGENT_ENGINE"] = "rules"
TZ = ZoneInfo("Asia/Kolkata")


def at(s: str) -> float:
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=TZ).timestamp()


@pytest.fixture(autouse=True)
def fresh_db(monkeypatch):
    from app import db, followup
    d = tempfile.mkdtemp()
    db.reset_connection(os.path.join(d, "t.db"))
    followup._schema_for = None
    for k in ("FOLLOWUP_EMAIL", "FOLLOWUP_INCLUDE_SIMULATED"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("FOLLOWUP_ENABLED", "1")
    db.x("INSERT INTO rms(id, name, email) VALUES(1, 'RM One', 'rm1@example.test')")
    db.x("INSERT INTO rms(id, name, email) VALUES(2, 'RM Two', 'rm2@example.test')")
    db.x("INSERT INTO csps(id, csp_code, name, rm_id) VALUES(10, 'SYN010', 'Synthetic A', 1)")
    db.x("INSERT INTO csps(id, csp_code, name, rm_id) VALUES(20, 'SYN020', 'Synthetic B', 2)")
    yield d
    db.reset_connection(None)
    followup._schema_for = None


def _call(csp=10, when="2026-11-16 11:00", intent=None, items=None, simulated=0, rm=None):
    from app import db
    t = at(when)
    return db.x("""INSERT INTO calls(direction, csp_id, rm_id, status, outcome, intent, started_at, ended_at,
                   open_items_json, simulated) VALUES('inbound', ?,?, 'ended', 'info_only', ?,?,?,?,?)""",
                (csp, rm or (1 if csp == 10 else 2), intent, t, t + 300, json.dumps(items or []), simulated))


def _ticket(call_id, category="dmt_failed", status="open", sla_h=24, created=None, rm_category=None, csp=None,
            closed=None):
    from app import db
    c = db.q("SELECT * FROM calls WHERE id=?", (call_id,), one=True)
    t0 = at(created) if created else c["ended_at"]
    tid = db.x("""INSERT INTO tickets(ticket_no, call_id, csp_id, rm_id, category, rm_category, priority, status, escalated,
                  summary, created_at, updated_at, closed_at, sla_due_at) VALUES(?,?,?,?,?,?, 'medium', ?, 0, 's', ?,?,?,?)""",
               (f"EKO-T-{call_id}", call_id, csp or c["csp_id"], c["rm_id"], category, rm_category, status, t0, t0,
                at(closed) if closed else None, t0 + sla_h * 3600))
    db.x("UPDATE calls SET ticket_id=? WHERE id=?", (tid, call_id))
    return tid


def _run(when, mails=None):
    from app import followup
    return followup.run_once(now=at(when), send_mail=lambda *a: (mails.append(a) if mails is not None else None) or True)


def _open(kind=None):
    from app import followup
    return followup.flags("open", kind=kind)


# ---------------------------------------------------------------- skill, switch

def test_skill_file_is_loaded_with_its_version():
    from app import followup
    s = followup.load_skill()
    assert s["agent"] == "follow_up_agent" and int(s["skill_version"]) >= 2 and "## Permissions" in s["body"]


def test_loop_returns_at_once_when_off(monkeypatch):
    from app import followup
    monkeypatch.delenv("FOLLOWUP_ENABLED")
    t = threading.Thread(target=followup.loop, args=(threading.Event(),))
    t.start()
    t.join(2)
    assert not t.is_alive()


def test_call_end_hook_never_raises(monkeypatch):
    from app import integrations
    integrations.call_ended(999999)       # no such call: still fine


# ---------------------------------------------------------------- due text

@pytest.mark.parametrize("text,expect", [
    ("within 24 h", "2026-11-17 11:05"), ("4 hours", "2026-11-16 15:05"), ("tomorrow", "2026-11-17 23:59"),
    ("kal", "2026-11-17 23:59"), ("today", "2026-11-16 23:59"), ("aaj shaam", "2026-11-16 23:59"),
    ("day after tomorrow", "2026-11-18 23:59"), ("2 days", "2026-11-18 23:59"), ("Friday", "2026-11-20 23:59"),
    ("Monday", "2026-11-16 23:59"), ("next week", "2026-11-28 23:59"), ("25 Nov", "2026-11-25 23:59"),
    ("Nov 25", "2026-11-25 23:59"), ("25/11", "2026-11-25 23:59"), ("2026-12-01", "2026-12-01 23:59"),
    ("by 5 pm", "2026-11-16 17:00"), ("tomorrow 11 am", "2026-11-17 11:00"), ("5 baje", "2026-11-16 17:00"),
    ("month end", "2026-11-30 23:59"), ("a week", "2026-11-23 23:59"), ("20th", "2026-11-20 23:59"),
    ("20th of this month", "2026-11-20 23:59"), ("16 tarikh", "2026-11-16 23:59"), ("10th", "2026-12-10 23:59"),
])
def test_parse_due(text, expect):
    from app import followup
    got = followup.parse_due(text, at("2026-11-16 11:05"))          # a Monday
    assert got is not None and abs(got - at(expect)) < 60, (text, datetime.fromtimestamp(got, TZ) if got else None)


@pytest.mark.parametrize("text", [None, "", "soon", "asap", "jaldi", "later", "not said"])
def test_vague_due_is_no_due(text):
    from app import followup
    assert followup.parse_due(text, at("2026-11-16 11:05")) is None


def test_clock_time_already_past_means_tomorrow():
    from app import followup
    assert abs(followup.parse_due("by 10 am", at("2026-11-16 11:05")) - at("2026-11-17 10:00")) < 60


def test_january_date_said_in_december_is_next_year():
    from app import followup
    assert abs(followup.parse_due("5 Jan", at("2026-12-20 11:00")) - at("2027-01-05 23:59")) < 60


# ---------------------------------------------------------------- overdue tickets

def test_overdue_ticket_strictly_after_due():
    c = _call()
    _ticket(c)                                  # created 11:05, due Tue 11:05
    _run("2026-11-17 11:05")
    assert not _open()
    _run("2026-11-17 11:06")
    f = _open("overdue_ticket")
    assert len(f) == 1 and f[0]["ticket_no"] == f"EKO-T-{c}" and f[0]["csp_code"] == "SYN010"


def test_flag_clears_when_ticket_resolved_and_ticket_untouched():
    from app import agent, db
    c = _call()
    tid = _ticket(c)
    _run("2026-11-18 11:00")
    before = db.q("SELECT status, priority, category, closed_at FROM tickets WHERE id=?", (tid,), one=True)
    assert len(_open()) == 1
    after_run = db.q("SELECT status, priority, category, closed_at FROM tickets WHERE id=?", (tid,), one=True)
    assert before == after_run
    agent.update_ticket(tid, "RM One", status="resolved", ts=at("2026-11-18 12:00"))
    _run("2026-11-18 13:00")
    assert not _open()
    from app import followup
    cl = followup.flags("cleared")
    assert cl and cl[0]["cleared_reason"] == "ticket resolved"


def test_reopened_ticket_gets_a_fresh_sla():
    from app import agent
    c = _call()
    tid = _ticket(c)
    agent.update_ticket(tid, "RM One", status="resolved", ts=at("2026-11-17 09:00"))
    agent.update_ticket(tid, "RM One", status="open", ts=at("2026-11-19 10:00"))
    _run("2026-11-20 09:59")
    assert not _open()
    _run("2026-11-20 10:01")
    assert len(_open("overdue_ticket")) == 1


def test_in_progress_without_resolve_is_not_a_reopen():
    from app import agent
    c = _call()
    tid = _ticket(c)
    agent.update_ticket(tid, "RM One", status="in_progress", ts=at("2026-11-17 10:00"))
    _run("2026-11-17 12:00")                     # due Tue 11:05 from creation
    assert len(_open("overdue_ticket")) == 1


def test_simulated_calls_are_left_out_unless_asked(monkeypatch):
    c = _call(simulated=1)
    _ticket(c)
    _run("2026-11-18 11:00")
    assert not _open()
    monkeypatch.setenv("FOLLOWUP_INCLUDE_SIMULATED", "1")
    _run("2026-11-18 12:00")
    assert len(_open()) == 1


# ---------------------------------------------------------------- open items

def test_overdue_item_and_replaced_by_later_mention():
    c1 = _call(items=[{"item": "Send the shop photo", "owner": "CSP", "due": "tomorrow"}])
    _run("2026-11-18 09:00")
    assert len(_open("overdue_item")) == 1
    _call(when="2026-11-18 10:00", items=[{"item": "send the  shop photo!", "owner": "CSP", "due": "Friday"}])
    _run("2026-11-18 11:00")
    assert not _open("overdue_item")             # the later mention (due Fri) replaces the earlier one
    assert c1


def test_item_flag_lapses_after_14_days():
    _call(items=[{"item": "Banner visit", "owner": "RM", "due": "tomorrow"}])
    _run("2026-11-20 10:00")
    assert len(_open("overdue_item")) == 1
    _run("2026-12-02 10:00")
    assert not _open("overdue_item")


def test_rm_item_done_when_ticket_resolved_but_csp_item_stays():
    c = _call(items=[{"item": "Check the refund", "owner": "RM", "due": "today"},
                     {"item": "Send the passbook copy", "owner": "CSP", "due": "today"}])
    _ticket(c, status="resolved", closed="2026-11-16 18:00")
    _run("2026-11-17 10:00")
    f = _open("overdue_item")
    assert [x["evidence"]["owner"] for x in f] == ["CSP"]
    assert "passbook" in f[0]["evidence"]["item"]


# ---------------------------------------------------------------- repeat issues

def _three(category="dmt_failed", csp=10, days=("2026-11-02", "2026-11-09", "2026-11-16")):
    out = []
    for d in days:
        c = _call(csp=csp, when=f"{d} 11:00", intent=category)
        out.append(_ticket(c, category, status="closed", closed=f"{d} 17:00"))
    return out


def test_third_raise_flags_and_repeat_count():
    from app import followup
    _three()
    assert followup.repeat_count(10, "dmt_failed", now=at("2026-11-16 12:00")) == 3
    assert followup.repeat_count(10, "aeps_issue", now=at("2026-11-16 12:00")) == 0
    assert followup.repeat_count(20, "dmt_failed", now=at("2026-11-16 12:00")) == 0
    assert followup.is_repeat(10, "dmt_failed", now=at("2026-11-09 12:00"))       # 2 so far: a new one is the 3rd
    _run("2026-11-16 12:00")
    f = _open("repeat_issue")
    assert len(f) == 1 and f[0]["count"] == 3 and f[0]["category"] == "dmt_failed"


def test_raises_outside_the_window_do_not_count():
    _three(days=("2026-10-16", "2026-11-09", "2026-11-16"))      # the first is 31 days before
    _run("2026-11-16 12:00")
    assert not _open("repeat_issue")


def test_different_category_or_csp_is_not_a_repeat():
    for d, cat in (("2026-11-02", "dmt_failed"), ("2026-11-09", "aeps_issue"), ("2026-11-16", "dmt_failed")):
        _ticket(_call(when=f"{d} 11:00"), cat, status="closed", closed=f"{d} 17:00")
    _ticket(_call(csp=20, when="2026-11-12 11:00"), "dmt_failed", status="closed", closed="2026-11-12 17:00")
    _run("2026-11-16 12:00")
    assert not _open("repeat_issue")


def test_not_an_issue_categories_never_repeat():
    _three(category="general_query")
    _run("2026-11-16 12:00")
    assert not _open("repeat_issue")


def test_duplicates_are_only_proposed_never_closed():
    from app import db, followup
    ids = []
    for d in ("2026-11-16 10:00", "2026-11-16 14:00", "2026-11-17 10:00"):
        ids.append(_ticket(_call(when=d, intent="wallet_topup"), "wallet_topup", sla_h=12))
    _run("2026-11-17 11:00")
    _run("2026-11-17 12:00")                      # a second run does not duplicate proposals
    p = followup.proposals("waiting_approval")
    assert sorted(x["ticket_id"] for x in p) == ids[:2] and all(x["action"] == "close_ticket" for x in p)
    assert all(t["status"] == "open" for t in db.q("SELECT status FROM tickets"))


# ---------------------------------------------------------------- digest

def test_digest_only_when_switched_on_and_without_call_text(monkeypatch):
    c = _call(items=[{"item": "Secret-ish item text", "owner": "CSP", "due": "today"}])
    _ticket(c)
    mails = []
    _run("2026-11-18 11:00", mails)
    assert mails == []
    monkeypatch.setenv("FOLLOWUP_EMAIL", "1")
    _run("2026-11-18 11:30", mails)
    assert len(mails) == 1 and mails[0][0] == "rm1@example.test"
    assert "EKO-T-" in mails[0][2] and "Secret-ish" not in mails[0][2]
    _run("2026-11-18 15:00", mails)               # at most one a day
    assert len(mails) == 1


def test_no_digest_on_sunday_or_at_night(monkeypatch):
    monkeypatch.setenv("FOLLOWUP_EMAIL", "1")
    _ticket(_call(when="2026-11-20 11:00"))
    mails = []
    _run("2026-11-22 12:00", mails)               # Sunday
    _run("2026-11-23 07:00", mails)               # Monday early
    assert mails == []
    _run("2026-11-23 10:30", mails)
    assert len(mails) == 1


# ---------------------------------------------------------------- API

def _login(client, role, rm_id=None):
    from app import db
    uid = db.x("INSERT INTO users(email, name, password_hash, role, rm_id, created_at) VALUES(?,?,?,?,?,?)",
               (f"{role}{rm_id or ''}@t.in", role, "x", role, rm_id, time.time()))
    tok = f"t-{role}-{rm_id}"
    db.x("INSERT INTO sessions(token_hash, user_id, created_at, expires_at) VALUES(?,?,?,?)",
         (hashlib.sha256(tok.encode()).hexdigest(), uid, time.time(), time.time() + 3600))
    client.cookies.set("eko_session", tok)


def test_api_read_only_and_rm_sees_only_own_csps():
    from fastapi.testclient import TestClient
    from app import main
    _ticket(_call(csp=10))
    _ticket(_call(csp=20))
    _run("2026-11-18 11:00")
    c = TestClient(main.app)
    assert c.get("/api/followup/flags").status_code == 401
    _login(c, "admin")
    r = c.get("/api/followup/flags")
    assert r.status_code == 200 and len(r.json()["flags"]) == 2 and r.json()["followup"]["enabled"]
    assert c.get("/api/followup/proposals").status_code == 200
    assert c.post("/api/followup/flags").status_code == 405
    assert c.get("/api/followup/flags?status=bogus").status_code == 400
    _login(c, "ops")
    assert len(c.get("/api/followup/flags").json()["flags"]) == 2
    _login(c, "rm", 1)
    mine = c.get("/api/followup/flags").json()["flags"]
    assert [f["csp_code"] for f in mine] == ["SYN010"]
    assert [f["csp_code"] for f in c.get("/api/followup/flags?rm_id=2").json()["flags"]] == ["SYN010"]
    assert c.get("/api/followup/proposals").status_code == 403
    _login(c, "rm", 2)
    assert [f["csp_code"] for f in c.get("/api/followup/flags").json()["flags"]] == ["SYN020"]


def test_rm_scope_follows_the_csps_current_rm():
    """A CSP moved to another RM: its flags go with it."""
    from fastapi.testclient import TestClient
    from app import db, main
    _ticket(_call(csp=10))
    _run("2026-11-18 11:00")
    db.x("UPDATE csps SET rm_id=2 WHERE id=10")
    c = TestClient(main.app)
    _login(c, "rm", 1)
    assert c.get("/api/followup/flags").json()["flags"] == []
    _login(c, "rm", 2)
    assert len(c.get("/api/followup/flags").json()["flags"]) == 1


def test_replay_of_one_dev_case():
    from evals.followup_test import run
    cases = json.loads(run.DEV_CASES.read_text())["cases"]
    r = run.replay(next(c for c in cases if c["id"] == "dev_repeat_duplicates_proposal"))
    assert not r["missed"] and not r["wrong"] and r["gated_actions_executed"] == 0
    assert r["proposals"] == ["close:t1", "close:t2"]
