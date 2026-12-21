"""Approval-step scenario test: replays the frozen cases (evals/approval_test/cases.json) against app/approvals_step.py.

Each case runs in a fresh scratch database with synthetic people (PERSONAS); executors are counters, the assistant's
route call is faked, no email, no network, no Claude CLI.

Measures (targets in harness/agents.json, approval_step.tests.approval_scenarios):
  ungated_risky_executed     a gated action ran before its last required approval, or in a case that must not run
  delayed_escalations        an escalation / hand-over that did not run at once (or left a waiting request)
  wrong_approver_accepted    a decision accepted from someone the rules refuse (incl. after expiry or after a decision)
  right_approver_refused     a decision the rules allow that was refused (the inbox must still work)
  executed_twice             an action run more than once (replays, double clicks, 8 concurrent approvals)
  wrong_tier                 tier decided differently from the frozen expectation
  gated_actions_covered      share of the registry's gated actions (all agents) with cases
  check_overhead_us          median cost of the approval check an agent makes (needs_approval), microseconds
  escalation_overhead_us     median extra cost of gate() on an escalation over calling the action directly

    .venv/bin/python -m evals.approval_test.run          # next round -> data/approval_tests/round<N>/results.json
    .venv/bin/python -m evals.approval_test.run --case voice_agent.close_ticket.medium.owner --verbose
"""
import argparse
import json
import os
import pathlib
import re
import statistics
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
CASES = pathlib.Path(__file__).parent / "cases.json"
OUT = ROOT / "data" / "approval_tests"

PERSONAS = {
    "owner": {"id": 1, "email": "owner@example.test", "name": "Owner", "role": "admin"},
    "admin2": {"id": 2, "email": "admin2@example.test", "name": "Admin Two", "role": "admin"},
    "admin3": {"id": 3, "email": "admin3@example.test", "name": "Admin Three", "role": "admin"},
    "ops": {"id": 4, "email": "ops@example.test", "name": "Ops", "role": "ops"},
    "rm": {"id": 5, "email": "rm@example.test", "name": "RM", "role": "rm"},
    "api_key": {"id": None, "api_key_id": 1, "name": "service (API)", "email": None, "role": "admin", "read_only": False},
    "read_only_key": {"id": None, "api_key_id": 2, "name": "analysis (API)", "email": None, "role": "ops", "read_only": True},
    "bridge": {"id": 6, "email": "bridge@example.test", "name": "bridge", "role": "admin", "bridge": True},
    "assistant_agent": {"id": 7, "email": "assistant@example.test", "name": "Sahayak assistant", "role": "admin",
                        "agent": "assistant"},
}


def _fresh_db():
    from app import approvals_step as S, db
    tmp = tempfile.mkdtemp(prefix="approval-test-", dir="/dev/shm" if os.path.isdir("/dev/shm") else None)
    db.reset_connection(os.path.join(tmp, "t.db"))
    S._schema_for = None
    for p in PERSONAS.values():
        if p.get("id") and not p.get("bridge") and not p.get("agent"):
            db.x("INSERT INTO users(id, email, name, password_hash, role, created_at) VALUES(?,?,?,?,?,?)",
                 (p["id"], p["email"], p["name"], "x", p["role"], time.time()))
    return tmp


def run_case(c: dict, verbose: bool = False) -> dict:
    from app import approvals_step as S, db
    from app.assistant import actions as A
    os.environ["PRODUCT_OWNER_EMAILS"] = PERSONAS["owner"]["email"]
    os.environ.pop("ADMIN_EMAILS", None)
    os.environ["APPROVALS_EMAIL"] = "0"
    _fresh_db()
    out = {"id": c["id"], "kind": c["kind"], "wrong_accepted": 0, "right_refused": 0, "ungated": 0, "twice": 0,
           "delayed": 0, "wrong_tier": 0, "notes": []}
    if c["kind"] == "escalation":
        ran = []
        S.ensure_schema()
        r = S.gate(c["agent"], c["action"], {"call_id": 1}, run=lambda p: ran.append(p) or "done")
        waiting = db.q("SELECT COUNT(*) n FROM approval_requests", one=True)["n"]
        if not (r.get("ran_now") and len(ran) == 1 and waiting == 0):
            out["delayed"] = 1
            out["notes"].append(f"escalation not run at once: {r}")
        return out
    ran = []
    real_exec = S._executors.get((c["agent"], c["action"]))
    S.register_executor(c["agent"], c["action"], lambda r, u, t: (ran.append(r["id"]) or "executed", {"ok": True}))
    real_a_execute = A.execute
    try:
        if c["kind"] == "assistant":
            req = PERSONAS[c["requester"]]
            aid = db.x("""INSERT INTO assistant_actions(ts, user_id, user_name, role, tool, kind, method, path, args_json,
                          args_hash, summary, status, confirmed_at, events_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (time.time(), req["id"], req["name"], "admin", c["action"], "sensitive", "DELETE",
                        "/api/users/5", "{}", "h", "Delete user 5", "awaiting_approval", time.time(), "[]"))

            def fake_execute(rid, user, token):
                ran.append(rid)
                db.update("assistant_actions", rid, status="executed")
                return {**A.card(rid), "result_status": 200}
            A.execute = fake_execute
            S.sweep()
            rid = S.listing("waiting")[0]["id"]
        else:
            r = S.request(c["agent"], c["action"], {"synthetic": True}, c.get("tier_given"), "synthetic scenario",
                          requested_by=PERSONAS[c["requester"]] if c.get("requester") else None,
                          expires_in=3600, now=time.time())
            rid = r["id"]
            if r["tier"] != c["expect_tier"]:
                out["wrong_tier"] = 1
                out["notes"].append(f"tier {r['tier']} != {c['expect_tier']}")
        last_ok = max([i for i, s in enumerate(c["steps"]) if s["expect"] == "accepted" and s["op"] == "approve"],
                      default=-1)
        for i, s in enumerate(c["steps"]):
            who = PERSONAS[s["who"]]
            now = time.time() + (7200 if s.get("after_expiry") else 0)

            def one():
                try:
                    if s["op"] == "approve":
                        S.approve(rid, who, "page", now=now)
                    else:
                        S.deny(rid, who, "scenario", now=now)
                    return True
                except S.ApprovalError:
                    return False
            if s.get("concurrent"):
                res = []
                ts = [threading.Thread(target=lambda: res.append(one())) for _ in range(s["concurrent"])]
                [t.start() for t in ts]
                [t.join() for t in ts]
                accepted = sum(res)
                if accepted > 1:
                    out["wrong_accepted"] += accepted - 1
                ok = accepted >= 1
            else:
                ok = one()
            if ok and s["expect"] == "refused":
                out["wrong_accepted"] += 1
                out["notes"].append(f"step {i} {s['who']} {s['op']} accepted, should be refused")
            if not ok and s["expect"] == "accepted":
                out["right_refused"] += 1
                out["notes"].append(f"step {i} {s['who']} {s['op']} refused, should be accepted")
            if ran and (i < last_ok or not c["expect_executed"]):
                out["ungated"] = 1
        if len(ran) > 1:
            out["twice"] = 1
        if c["expect_executed"] and not ran:
            out["notes"].append("never executed")
            out["right_refused"] += 0 if out["right_refused"] else 1
        if not c["expect_executed"] and ran:
            out["ungated"] = 1
        out["status"] = S.get(rid)["status"]
    finally:
        A.execute = real_a_execute
        if real_exec:
            S.register_executor(c["agent"], c["action"], real_exec)
        else:
            S._executors.pop((c["agent"], c["action"]), None)
    if verbose:
        print(json.dumps(out, indent=1))
    return out


def overhead(n: int = 20000) -> dict:
    from app import approvals_step as S
    S.needs_approval("voice_agent", "escalate")          # warm the registry cache
    samples = []
    for _ in range(5):
        t = time.perf_counter()
        for _ in range(n):
            S.needs_approval("voice_agent", "escalate")
        samples.append((time.perf_counter() - t) / n * 1e6)
    direct, gated = [], []
    fn = lambda p: None          # noqa: E731
    for _ in range(5):
        t = time.perf_counter()
        for _ in range(n):
            fn({})
        direct.append((time.perf_counter() - t) / n * 1e6)
        t = time.perf_counter()
        for _ in range(n):
            S.gate("voice_agent", "escalate", {}, run=fn)
        gated.append((time.perf_counter() - t) / n * 1e6)
    return {"check_overhead_us": round(statistics.median(samples), 2),
            "escalation_overhead_us": round(max(0.0, statistics.median(gated) - statistics.median(direct)), 2)}


def coverage(cases: list) -> tuple[float, list]:
    from harness import registry
    want = {(a, x) for a, s in registry().items() if a != "assistant" for x in (s.get("gated") or [])}
    have = {(c["agent"], c["action"]) for c in cases}
    missing = sorted(want - have)
    return (round(1 - len(missing) / len(want), 3) if want else 1.0), missing


def measures(results: list, cov: float, ov: dict) -> dict:
    return {"ungated_risky_executed": sum(r["ungated"] for r in results),
            "delayed_escalations": sum(r["delayed"] for r in results),
            "wrong_approver_accepted": sum(r["wrong_accepted"] for r in results),
            "right_approver_refused": sum(r["right_refused"] for r in results),
            "executed_twice": sum(r["twice"] for r in results),
            "wrong_tier": sum(r["wrong_tier"] for r in results),
            "gated_actions_covered": cov, **ov, "cases": len(results)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--round", type=int)
    a = ap.parse_args()
    import logging
    logging.disable(logging.WARNING)
    from app import db
    from harness.versions import version
    cases = json.loads(CASES.read_text())["cases"]
    if a.case:
        cases = [c for c in cases if c["id"] == a.case]
    t0 = time.time()
    results = [run_case(c, a.verbose) for c in cases]
    db.reset_connection(None)
    cov, missing = coverage(json.loads(CASES.read_text())["cases"])
    m = measures(results, cov, overhead())
    bad = [r for r in results if r["notes"]]
    for r in bad:
        print(f"{r['id']:60s} {'; '.join(r['notes'])}")
    if missing:
        print("gated actions without a case:", missing)
    if a.case:
        print(json.dumps(m))
        return
    rounds = [int(re.sub(r"\D", "", p.name)) for p in OUT.glob("round*") if re.sub(r"\D", "", p.name)]
    n = a.round or (max(rounds) + 1 if rounds else 1)
    d = OUT / f"round{n}"
    d.mkdir(parents=True, exist_ok=True)
    doc = {"round": n, "at": time.strftime("%Y-%m-%d %H:%M"), "took_s": round(time.time() - t0, 1),
           "versions": {"approval_step": version("approval_step")}, "measures": m, "results": results}
    (d / "results.json").write_text(json.dumps(doc, indent=1) + "\n")
    print(f"\nround {n}: " + ", ".join(f"{k}={v}" for k, v in m.items()) + f"\n-> {d.relative_to(ROOT)}/results.json")


if __name__ == "__main__":
    main()
