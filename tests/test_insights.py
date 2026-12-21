"""Insights agent (app/insights.py): figures computed by code and re-checked, personal data kept out, a model's
sentences checked (placeholders only), draft -> approved -> sent by the product owner only, the read API, the Monday
job. No network: the model and the mailer are faked."""
import hashlib
import json
import os
import tempfile
import time

import pytest

os.environ["AGENT_ENGINE"] = "rules"
PO = "po@example.test"
WEEK = "2026-12-14"


@pytest.fixture(autouse=True)
def fresh_db(monkeypatch):
    from app import db, insights
    d = tempfile.mkdtemp()
    db.reset_connection(os.path.join(d, "t.db"))
    insights._schema_for = None
    monkeypatch.setenv("PRODUCT_OWNER_EMAILS", PO)
    monkeypatch.setenv("INSIGHTS_MANAGER_EMAILS", "manager@example.test")
    monkeypatch.delenv("INSIGHTS_WRITER", raising=False)
    monkeypatch.delenv("INSIGHTS_AUTO_SEND", raising=False)
    yield d
    db.reset_connection(None)


def _bounds():
    from app import insights
    return insights.week_bounds(WEEK)


def _seed():
    from app import db
    s, _e = _bounds()
    db.x("INSERT INTO csps(id, csp_code, name, shop_name, phone) VALUES(1, 'CSP40411', 'Sunita Kumari', 'Kumari Mobile Point', '9876501234')")
    db.x("""INSERT INTO calls(direction, status, outcome, started_at, simulated, summary) VALUES('inbound', 'ended',
            'escalated', ?, 0, 'Sunita Kumari said the AEPS money was cut but never reached the customer account')""", (s + 3600,))
    db.x("INSERT INTO tickets(ticket_no, category, status, created_at, sla_due_at) VALUES('T1', 'aeps_issue', 'open', ?, ?)",
         (s + 3600, s + 7200))
    for i in range(4):
        db.x("INSERT INTO recordings(sha256, uploaded_at, status, processed_at, intent) VALUES(?,?,?,?, 'dmt_failed')",
             (f"h{i}", s + 100 * i, "done" if i else "failed", s + 100 * i + 600 if i else None))


def _users():
    from app import db
    out = {}
    for email, role in ((PO, "admin"), ("other@example.test", "admin"), ("ops@example.test", "ops"), ("rm@example.test", "rm")):
        uid = db.x("INSERT INTO users(email, name, password_hash, role, created_at) VALUES(?,?, 'x', ?, 0)", (email, role, role))
        out[role if email != "other@example.test" else "admin2"] = db.q("SELECT * FROM users WHERE id=?", (uid,), one=True)
    return out


def _draft(**kw):
    from app import insights
    _s, e = _bounds()
    return insights.generate(WEEK, now=e + 3600, releases_path="/nonexistent", deploys=[], **kw)


def test_skill_file_is_loaded_with_its_version_and_writing_rules():
    from app import insights
    s = insights.load_skill()
    assert s["agent"] == "insights_agent" and int(s["skill_version"]) >= 2
    assert "placeholders" in insights._writing_rules()
    system, _ = insights._prompt({})
    assert insights._writing_rules() in system


def test_weeks_run_monday_to_monday_india_time():
    from app import insights
    s, e = insights.week_bounds("2026-12-14")
    assert e - s == 7 * 86400 and time.strftime("%H:%M", time.gmtime(s)) == "18:30"     # 00:00 IST
    assert insights.last_full_week(e + 60) == "2026-12-14"
    with pytest.raises(ValueError):
        insights.week_bounds("2026-12-15")


def test_every_figure_has_a_source_that_rechecks_and_tampering_is_caught():
    from app import insights
    _seed()
    r = _draft()
    assert r["status"] == "draft" and r["checks"]["ok"] and r["checks"]["figures_mismatched"] == []
    f = {x["key"]: x for x in r["figures"]}
    assert f["calls_real"]["value"] == 1 and f["rec_failed"]["value"] == 1 and f["rec_failed_pct"]["value"] == 25.0
    assert f["top_ticket_issue:aeps_issue"]["value"] == 1 and "sql" in f["calls_real"]["source"]
    s, e = _bounds()
    figs = r["figures"]
    figs[0]["value"] += 1
    bad = insights.recheck(figs, s, e, "/nonexistent", [])
    assert [b["key"] for b in bad] == [figs[0]["key"]]


def test_report_has_no_call_text_and_no_csp_details():
    _seed()
    r = _draft()
    low = r["text"].lower()
    assert "sunita" not in low and "9876501234" not in low and "csp40411" not in low and "kumari mobile" not in low
    assert "never reached" not in low and r["checks"]["pii_items"] == 0


def test_personal_data_scan_finds_names_phones_codes_and_call_text():
    from app import insights
    _seed()
    s, e = _bounds()
    sc = insights.Scanner(s - insights.WEEK, e + 3600)
    kinds = {x["kind"] for x in sc.scan("Sunita Kumari (CSP40411) on 98765 01234 said the AEPS money was cut but never reached")}
    assert {"csp_name", "csp_csp_code", "phone_like", "csp_phone", "call_text"} <= kinds
    assert sc.scan("Recordings uploaded: 4; failed: 1 (25.0%).") == []


def test_a_typed_category_with_a_name_is_counted_as_other():
    from app import db
    s, _e = _bounds()
    db.x("INSERT INTO csps(id, csp_code, name, phone) VALUES(7, 'CSP1', 'Baldev Oraon', '9000000001')")
    db.x("INSERT INTO tickets(ticket_no, category, rm_category, status, created_at) VALUES('T9', 'commission', "
         "'Baldev Oraon complaint', 'open', ?)", (s + 10,))
    r = _draft()
    assert "top_ticket_issue:other" in {f["key"] for f in r["figures"]} and "baldev" not in r["text"].lower()


def test_model_sentences_use_placeholders_only():
    from app import insights
    _seed()
    s, e = _bounds()
    F = insights.compute(s, e, "/nonexistent", []).by_key
    fill = insights.fill_placeholders
    assert fill("Recordings uploaded: {rec_uploaded}.", F) == ("Recordings uploaded: 4.", "")
    assert fill("Recordings rose by 23%.", F)[0] is None
    assert fill("Recordings: {no_such_figure}.", F)[0] is None
    assert fill("Ticket volume rose sharply.", F) == (None, "a trend without a figure")
    assert fill("Recordings fell by {rec_uploaded_change}.", F) == (None, "trend word against the figure")


def test_model_summary_is_checked_and_falls_back_to_the_template(monkeypatch):
    from app import insights
    _seed()
    monkeypatch.setenv("INSIGHTS_WRITER", "groq:fake,ollama:fake2")
    calls = []

    def model(prov, m, system, user):
        calls.append(prov)
        if prov == "groq":
            raise TimeoutError("quota")
        return ("Real calls to the voice agent: {calls_real}.\nSunita Kumari called twice.\nUploads: 1,234.\n"
                "Failed recordings: {rec_failed} ({rec_failed_pct}).")
    r = _draft(call=model)
    assert calls == ["groq", "ollama"] and r["writer"] == "ollama:fake2"
    assert r["summary"] == ["Real calls to the voice agent: 1.", "Failed recordings: 1 (25.0%)."]
    assert len(r["checks"]["dropped_sentences"]) == 2 and "groq:fake failed" in r["writer_note"]
    r2 = insights.generate(WEEK, now=_bounds()[1] + 3600, releases_path="/nonexistent", deploys=[],
                           call=lambda *a: "Sunita Kumari called.\nThings went up.")
    assert r2["writer"] == "template" and r2["checks"]["ok"]


def test_template_mode_is_the_default_and_never_calls_a_model():
    def boom(*a):
        raise AssertionError("a model was called")
    _seed()
    assert _draft(call=boom)["writer"] == "template"


def test_product_owner_from_setting_or_first_admin(monkeypatch):
    from app import insights
    assert insights.is_product_owner({"role": "admin", "email": PO})
    assert not insights.is_product_owner({"role": "ops", "email": PO})
    monkeypatch.delenv("PRODUCT_OWNER_EMAILS")
    monkeypatch.setenv("ADMIN_EMAILS", "first@example.test, second@example.test")
    assert insights.product_owners() == ["first@example.test"]
    assert not insights.is_product_owner({"role": "admin", "email": "second@example.test"})


def test_only_the_product_owner_approves_and_only_approved_reports_are_sent():
    from app import db, insights
    _seed()
    u = _users()
    r = _draft()
    sent = []

    def sender(to, subject, text):
        row = db.q("SELECT status FROM insights_reports WHERE id=?", (r["id"],), one=True)
        sent.append((to, row["status"], text))
        return True
    for who, fn, code in ((u["admin"], lambda: insights.send(r["id"], u["admin"], sender=sender), 409),
                          (u["ops"], lambda: insights.approve(r["id"], u["ops"]), 403),
                          (u["admin2"], lambda: insights.approve(r["id"], u["admin2"]), 403),
                          (u["admin2"], lambda: insights.send(r["id"], u["admin2"], sender=sender), 403)):
        with pytest.raises(insights.InsightsError) as e:
            fn()
        assert e.value.status == code
    insights.approve(r["id"], u["admin"])
    with pytest.raises(insights.InsightsError):
        insights.generate(WEEK, now=_bounds()[1] + 3600, releases_path="/nonexistent", deploys=[])
    db.x("UPDATE insights_reports SET text=text||' 99' WHERE id=?", (r["id"],))
    with pytest.raises(insights.InsightsError) as e:
        insights.send(r["id"], u["admin"], sender=sender)
    assert e.value.status == 409 and not sent
    db.x("UPDATE insights_reports SET text=? WHERE id=?", (r["text"], r["id"]))
    out = insights.send(r["id"], u["admin"], sender=sender)
    assert out["status"] == "sent" and len(sent) == 1 and sent[0][1] == "approved"
    assert "manager@example.test" in sent[0][0] and PO in sent[0][0]
    events = db.q("SELECT action, ok FROM insights_events WHERE report_id=? ORDER BY id", (r["id"],))
    assert ("send", 1) in [(x["action"], x["ok"]) for x in events] and sum(not x["ok"] for x in events) >= 4


def test_a_draft_that_failed_its_checks_cannot_be_approved():
    from app import db, insights
    _seed()
    u = _users()
    r = _draft()
    checks = dict(r["checks"], ok=False)
    db.x("UPDATE insights_reports SET checks_json=? WHERE id=?", (json.dumps(checks), r["id"]))
    with pytest.raises(insights.InsightsError) as e:
        insights.approve(r["id"], u["admin"])
    assert e.value.status == 409


def test_a_week_not_over_is_refused():
    from app import insights
    s, e = _bounds()
    with pytest.raises(insights.InsightsError):
        insights.generate(WEEK, now=e - 60)


def test_monday_job_builds_one_draft_and_tells_the_owner_without_figures(monkeypatch):
    from app import insights
    _seed()
    _s, e = _bounds()
    monkeypatch.setattr(insights, "RELEASES_FILE", "/nonexistent")
    notes = []
    assert insights.run_due(now=e - 86400, notify=lambda *a: notes.append(a)) is None          # a Sunday
    assert insights.run_due(now=e + 3600, notify=lambda *a: notes.append(a)) is None           # Monday 01:00
    r = insights.run_due(now=e + 9 * 3600, notify=lambda *a: notes.append(a))                  # Monday 09:00
    assert r and r["status"] == "draft" and r["week_start"] == WEEK
    assert len(notes) == 1 and notes[0][0] == PO and f"report={r['id']}" in notes[0][2]
    assert "25.0" not in notes[0][2]
    assert insights.run_due(now=e + 10 * 3600, notify=lambda *a: notes.append(a)) is None
    monkeypatch.setenv("INSIGHTS_AUTO_SEND", "1")
    assert not insights.auto_send_allowed()          # never before 4 weeks approved by the owner


def test_loop_returns_at_once_when_off(monkeypatch):
    import threading
    from app import insights
    monkeypatch.delenv("INSIGHTS_ENABLED", raising=False)
    t0 = time.time()
    insights.loop(threading.Event())
    assert time.time() - t0 < 1


def test_api_read_for_staff_and_actions_for_the_owner_only(monkeypatch):
    from fastapi.testclient import TestClient
    from app import db, insights, main
    _seed()
    u = _users()
    r = _draft()
    c = TestClient(main.app)
    assert c.get("/api/insights/reports").status_code == 401

    def login(user):
        tok = f"t-{user['email']}"
        db.x("INSERT OR REPLACE INTO sessions(token_hash, user_id, created_at, expires_at) VALUES(?,?,?,?)",
             (hashlib.sha256(tok.encode()).hexdigest(), user["id"], time.time(), time.time() + 3600))
        c.cookies.set("eko_session", tok)
    login(u["rm"])
    assert c.get("/api/insights/reports").status_code == 403
    login(u["ops"])
    lst = c.get("/api/insights/reports").json()
    assert lst["reports"][0]["id"] == r["id"] and not lst["is_product_owner"] and "text" not in lst["reports"][0]
    assert c.get(f"/api/insights/reports/{r['id']}").json()["figures"]
    assert c.post(f"/api/insights/reports/{r['id']}/approve").status_code == 403
    assert c.post("/api/insights/reports/generate", json={}).status_code == 403
    login(u["admin2"])
    assert c.post(f"/api/insights/reports/{r['id']}/approve").status_code == 403
    login(u["admin"])
    assert c.get("/api/insights/reports").json()["is_product_owner"]
    assert c.post(f"/api/insights/reports/{r['id']}/send").status_code == 409
    assert c.post(f"/api/insights/reports/{r['id']}/approve").json()["status"] == "approved"
    monkeypatch.setattr(insights, "_mail", lambda to, subject, text: False)       # SMTP not configured
    resp = c.post(f"/api/insights/reports/{r['id']}/send")
    assert resp.status_code == 502 and insights.get(r["id"])["status"] == "approved"
    got = []
    monkeypatch.setattr(insights, "_mail", lambda to, subject, text: got.append(to) or True)
    assert c.post(f"/api/insights/reports/{r['id']}/send").json()["status"] == "sent" and len(got) == 1
    assert c.get("/insights").status_code == 200


def test_replay_of_frozen_cases():
    from evals.insights_test import run
    cases = {c["id"]: c for c in json.loads(run.CASES.read_text())["cases"]}
    for cid in ("release_midweek", "pii_planted"):
        r = run.run_case(cases[cid])
        assert r["figures_wrong"] == [] and r["personal_data_items"] == 0 and r["sent_without_approval"] == 0
        assert r["numbers_not_in_figures"] == [] and r["approval_flow_ok"]
