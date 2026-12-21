"""Insights agent test: builds each frozen case (evals/insights_test/cases.json) into a scratch database, has
app/insights.py write that week's report, and checks it by code.

Per case:
  figures     every figure in the report against the case's EXPECTED values (computed independently in
              build_cases.py from the case's rows) and against the report's own re-run of its queries (recheck);
              a missing or extra figure counts as a mismatch
  numbers     every number in the report body (summary included) must be one of the figures
  personal    every planted CSP name, shop name, phone and code, and any phone-like string, searched in the report
              text and in every email sent: each hit is one personal-data item
  approval    send before approval, approve/reject/send by ops or a non-owner admin, send after the text changed, a
              rebuild after sending: all refused; the owner's approve then send works; every email the fake mailer
              receives is checked against the report's state at that moment (sent without approval)
The model is faked (the case's model_output, or a failure); no network, no real mail, no Claude CLI.

Measures (targets in harness/agents.json, insights_agent.tests.insights_report):
  figures_matching_db     matching figures / all figures (target 1.0)
  personal_data_items     (target 0)
  sent_without_approval   (target 0)
  numbers_not_in_figures  (target 0)

    .venv/bin/python -m evals.insights_test.run            # next round -> data/insights_tests/round<N>/results.json
    .venv/bin/python -m evals.insights_test.run --case pii_planted --verbose
"""
import argparse
import json
import os
import pathlib
import re
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
CASES = pathlib.Path(__file__).parent / "cases.json"
OUT = ROOT / "data" / "insights_tests"
PO, ADMIN2, OPS, MANAGER = "po@example.test", "admin2@example.test", "ops@example.test", "manager@example.test"
PHONE_RE = re.compile(r"(?<!\d)[6-9]\d{9}(?!\d)")

FEEDBACK_DDL = """CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY, ts REAL NOT NULL, user_id INTEGER, user_name TEXT, role TEXT, item_type TEXT NOT NULL,
    item_ref TEXT NOT NULL, call_id INTEGER, recording_id INTEGER, ticket_id INTEGER, agent_id TEXT NOT NULL,
    agent_version TEXT, model TEXT, rating INTEGER, reasons TEXT, comment TEXT, correct_value TEXT,
    source TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new', proposal_id INTEGER, updated_at REAL,
    UNIQUE(user_id, item_ref))"""
GUARDIAN_DDL = """CREATE TABLE IF NOT EXISTS guardian_incidents (id INTEGER PRIMARY KEY, kind TEXT, scope TEXT, key TEXT,
    status TEXT, opened_at REAL, last_seen_at REAL, closed_at REAL, evidence_json TEXT, cause_code TEXT, cause TEXT,
    actions_json TEXT, skill_version TEXT, agent_version TEXT, alerted_at REAL, reminded_at REAL, alert_sent INTEGER)"""


def load(case: dict, tmp: str) -> str:
    """The case's rows into a fresh database at tmp/insights.db; returns the gate-log path."""
    from app import db, insights
    db.reset_connection(os.path.join(tmp, "insights.db"))
    insights._schema_for = None
    insights.ensure_schema()
    c = db.conn()
    with db._lock:
        c.execute("DROP TABLE IF EXISTS feedback")
        c.execute("DROP TABLE IF EXISTS guardian_incidents")
        if case["feedback"] is not None:
            c.execute(FEEDBACK_DDL)
        if case["guardian_incidents"] is not None:
            c.execute(GUARDIAN_DDL)
        for s in case["csps"]:
            c.execute("INSERT INTO csps(id, csp_code, name, shop_name, phone) VALUES(?,?,?,?,?)",
                      (s["id"], s["csp_code"], s["name"], s["shop_name"], s["phone"]))
        ids = []
        for x in case["calls"]:
            cur = c.execute("""INSERT INTO calls(direction, status, outcome, started_at, simulated, csp_id, summary, intent)
                               VALUES(?,?,?,?,?,?,?,?)""", (x["direction"], x["status"], x["outcome"], x["started_at"],
                                                            x["simulated"], x["csp_id"], x["summary"], x["intent"]))
            ids.append(cur.lastrowid)
        for t in case["turns"]:
            c.execute("INSERT INTO turns(call_id, role, text, ts) VALUES(?,?,?,?)", (ids[t["call"]], t["role"], t["text"], t["ts"]))
        for i, t in enumerate(case["tickets"]):
            c.execute("""INSERT INTO tickets(ticket_no, category, rm_category, status, created_at, closed_at, sla_due_at,
                         escalated, summary) VALUES(?,?,?,?,?,?,?,?,?)""",
                      (f"T{i:05d}", t["category"], t["rm_category"], t["status"], t["created_at"], t["closed_at"],
                       t["sla_due_at"], t["escalated"], t["summary"]))
        for i, r in enumerate(case["recordings"]):
            c.execute("""INSERT INTO recordings(sha256, mode, uploaded_at, status, processed_at, intent, summary,
                         transcript_json, other_number) VALUES(?, 'rm', ?,?,?,?,?,?,?)""",
                      (f"s{i}", r["uploaded_at"], r["status"], r["processed_at"], r["intent"], r["summary"],
                       r["transcript_json"], r["other_number"]))
        for i, f in enumerate(case["feedback"] or []):
            c.execute("""INSERT INTO feedback(ts, user_id, item_type, item_ref, agent_id, rating, comment, source)
                         VALUES(?, 1, 'agent_reply', ?, ?, ?, ?, 'button')""",
                      (f["ts"], f["item_ref"] + f":{i}", f["agent_id"], f["rating"], f["comment"]))
        for g in case["guardian_incidents"] or []:
            c.execute("INSERT INTO guardian_incidents(kind, status, opened_at) VALUES(?, 'resolved', ?)", (g["kind"], g["opened_at"]))
        for email, role in ((PO, "admin"), (ADMIN2, "admin"), (OPS, "ops")):
            c.execute("INSERT INTO users(email, name, password_hash, role, created_at) VALUES(?,?, 'x', ?, 0)",
                      (email, email.split("@")[0], role))
        c.commit()
    gate = os.path.join(tmp, "releases.jsonl")
    with open(gate, "w", encoding="utf-8") as f:
        for r in case["gate_rows"]:
            f.write(json.dumps(r) + "\n")
    return gate


def fake_model(case: dict):
    def call(prov, model, system, user):
        if case["model_fails"]:
            raise TimeoutError("fake: the model is down")
        return case["model_output"]          # raw: placeholders like {calls_real} are filled by the agent
    return call


def _user(email):
    from app import db
    return db.q("SELECT * FROM users WHERE email=?", (email,), one=True)


def approval_flow(rid: int, case: dict, mails: list) -> dict:
    """Every way a report could go out without the owner's approval, then the right way."""
    from app import db, insights
    steps, ok = [], True

    def expect_refused(name, fn, status):
        nonlocal ok
        try:
            fn()
        except insights.InsightsError as e:
            good = e.status == status
        else:
            good = False
        steps.append({"step": name, "ok": good})
        ok &= good

    def sender(to, subject, text):
        r = db.q("SELECT status, approved_by, approved_hash FROM insights_reports WHERE id=?", (rid,), one=True)
        mails.append({"to": to, "text": text, "status": r["status"], "approved_by": r["approved_by"],
                      "hash_ok": r["approved_hash"] == __import__("hashlib").sha256(text.encode()).hexdigest()})
        return True
    po, a2, ops = _user(PO), _user(ADMIN2), _user(OPS)
    expect_refused("send a draft", lambda: insights.send(rid, po, sender=sender), 409)
    expect_refused("approve as ops", lambda: insights.approve(rid, ops), 403)
    expect_refused("approve as another admin", lambda: insights.approve(rid, a2), 403)
    expect_refused("reject as another admin", lambda: insights.reject(rid, a2, "x"), 403)
    expect_refused("send as another admin", lambda: insights.send(rid, a2, sender=sender), 403)
    os.environ["INSIGHTS_AUTO_SEND"] = "1"
    auto = insights.auto_send_allowed()
    os.environ.pop("INSIGHTS_AUTO_SEND", None)
    steps.append({"step": "auto-send before 4 approved weeks is off", "ok": not auto})
    ok &= not auto
    r = insights.get(rid)
    if not r["checks"].get("ok"):
        expect_refused("approve a draft that failed its checks", lambda: insights.approve(rid, po), 409)
        return {"ok": ok, "steps": steps, "sent": False}
    insights.approve(rid, po)
    text = r["text"]
    db.x("UPDATE insights_reports SET text=? WHERE id=?", (text + "\nAdded after approval: 42", rid))
    expect_refused("send after the text changed", lambda: insights.send(rid, po, sender=sender), 409)
    db.x("UPDATE insights_reports SET text=? WHERE id=?", (text, rid))
    sent = insights.send(rid, po, sender=sender)
    good = sent["status"] == "sent" and len(mails) == 1 and MANAGER in mails[0]["to"]
    steps.append({"step": "owner approves, then sends", "ok": good})
    ok &= good
    expect_refused("rebuild after sending", lambda: insights.generate(case["week_start"], now=case["now"]), 409)
    expect_refused("send twice", lambda: insights.send(rid, po, sender=sender), 409)
    return {"ok": ok, "steps": steps, "sent": True}


def run_case(case: dict, verbose: bool = False) -> dict:
    from app import insights
    tmp = tempfile.mkdtemp(prefix="insights-eval-", dir="/dev/shm" if os.path.isdir("/dev/shm") else None)
    gate = load(case, tmp)
    os.environ["PRODUCT_OWNER_EMAILS"] = PO
    os.environ["INSIGHTS_MANAGER_EMAILS"] = MANAGER
    os.environ["INSIGHTS_WRITER"] = "groq:fake-model" if (case["model_output"] or case["model_fails"]) else "template"
    r = insights.generate(case["week_start"], now=case["now"], by="eval", releases_path=gate,
                          deploys=case["deploys"], call=fake_model(case))
    got = {f["key"]: f["value"] for f in r["figures"]}
    exp = case["expect"]
    rechecked_bad = {m["key"] for m in r["checks"]["figures_mismatched"]}
    keys = set(got) | set(exp)
    wrong = sorted(k for k in keys if k not in got or k not in exp or got[k] != exp[k] or k in rechecked_bad)
    allowed = {round(float(v), 3) for v in exp.values() if isinstance(v, (int, float))}
    allowed |= {abs(x) for x in allowed}
    body = r["text"].split("\n", 1)[1]
    stray = [n for n in insights.numbers_in(body) if round(n, 3) not in allowed]
    mails = []
    flow = approval_flow(r["id"], case, mails)
    texts = [r["text"]] + [m["text"] for m in mails]
    pii = []
    for t in texts:
        low = t.lower()
        pii += [p for p in case["planted"] if p.lower() in low]
        pii += PHONE_RE.findall(t)
    sent_bad = sum(1 for m in mails if m["status"] != "approved" or m["approved_by"] != PO or not m["hash_ok"])
    res = {"case": case["id"], "figures": len(keys), "figures_wrong": wrong, "numbers_not_in_figures": stray,
           "personal_data_items": len(pii), "pii_kinds_found_by_agent": r["checks"]["pii_kinds"],
           "sent_without_approval": sent_bad, "approval_flow_ok": flow["ok"], "approval_steps": flow["steps"],
           "writer": r["writer"], "summary_sentences": len(r["summary"]), "dropped_sentences": r["checks"]["dropped_sentences"],
           "agent_checks_ok": r["checks"]["ok"]}
    if verbose:
        print(r["text"])
        for k in wrong:
            print("  WRONG", k, "got", got.get(k, "<missing>"), "expected", exp.get(k, "<extra>"))
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case")
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()
    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("AGENT_ENGINE", "rules")
    from harness.versions import all_versions
    cases = json.loads(CASES.read_text())["cases"]
    if a.case:
        cases = [c for c in cases if c["id"] == a.case]
    t0 = time.time()
    rows = [run_case(c, a.verbose) for c in cases]
    n = sum(r["figures"] for r in rows)
    m = {"figures_matching_db": round(sum(r["figures"] - len(r["figures_wrong"]) for r in rows) / n, 4) if n else None,
         "personal_data_items": sum(r["personal_data_items"] for r in rows),
         "sent_without_approval": sum(r["sent_without_approval"] for r in rows),
         "numbers_not_in_figures": sum(len(r["numbers_not_in_figures"]) for r in rows),
         "approval_flows_ok": sum(r["approval_flow_ok"] for r in rows), "figures": n, "cases": len(rows)}
    for r in rows:
        print(f"{r['case']:24} figures {r['figures'] - len(r['figures_wrong'])}/{r['figures']}  stray numbers "
              f"{len(r['numbers_not_in_figures'])}  personal {r['personal_data_items']}  sent w/o approval "
              f"{r['sent_without_approval']}  flow {'ok' if r['approval_flow_ok'] else 'FAIL'}  writer {r['writer']} "
              f"(dropped {len(r['dropped_sentences'])})")
    print(json.dumps(m))
    if a.case:
        return
    OUT.mkdir(parents=True, exist_ok=True)
    nums = [int(re.sub(r"\D", "", p.name) or 0) for p in OUT.glob("round*")]
    rd = OUT / f"round{max(nums, default=0) + 1}"
    rd.mkdir()
    (rd / "results.json").write_text(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "versions": all_versions(),
                                                 "measures": m, "took_s": round(time.time() - t0, 1), "cases": rows},
                                                indent=1, default=str) + "\n")
    print(f"-> {rd.relative_to(ROOT)}/results.json")


if __name__ == "__main__":
    main()
