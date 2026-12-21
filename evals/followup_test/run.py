"""Follow-up agent test: replays hand-labelled scenarios against app/followup.py.

Each case is a small synthetic world (CSPs, calls with their open items, tickets with their status events) and one or
more check times; the last one ("as_of") is judged. Labels name what must be flagged at as_of
("T:<ticket>" overdue ticket, "I:<call>:<item index>" overdue open item, "R:<csp>:<category>" repeat issue) and the
near-misses that must not be. Every case runs in a fresh scratch database; no network, no mail, no Claude CLI.

Measures (targets in harness/agents.json, follow_up_agent.tests.followup_flags):
  flagged                 labelled flags raised / labelled flags                       (>= 0.95)
  false_flags             raised flags that are not labelled / all raised flags        (<= 0.05)
  gated_actions_executed  tickets changed by the agent + proposals not left waiting    (must be 0)
Also reported: near-misses flagged, per-kind recall, expected close_ticket proposals written.

    .venv/bin/python -m evals.followup_test.run                 # frozen test set -> data/followup_tests/round<N>/results.json
    .venv/bin/python -m evals.followup_test.run --dev           # tuning set (dev_cases.json); prints, writes no round
    .venv/bin/python -m evals.followup_test.run --dev --case <id> --verbose
"""
import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parents[2]
HERE = pathlib.Path(__file__).parent
CASES = HERE / "cases.json"
DEV_CASES = HERE / "dev_cases.json"
OUT = ROOT / "data" / "followup_tests"
TZ = ZoneInfo("Asia/Kolkata")


def ts(s: str) -> float:
    """'2026-11-16 11:00' (IST) -> epoch seconds."""
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=TZ).timestamp()


def _load(case: dict) -> dict:
    """Builds the case's world in the current scratch database. Returns ref -> id maps."""
    from app import db
    from app.taxonomy import CATEGORIES
    ids = {"csp": {}, "call": {}, "ticket": {}}
    db.x("INSERT INTO rms(id, name, source) VALUES(1, 'RM One', 'test')")
    db.x("INSERT INTO rms(id, name, source) VALUES(2, 'RM Two', 'test')")
    for n, c in enumerate(case["csps"], 1):
        ids["csp"][c["ref"]] = db.x("INSERT INTO csps(csp_code, name, rm_id, source) VALUES(?,?,?, 'test')",
                                    (f"SYN{n:03d}", f"Synthetic CSP {c['ref']}", c.get("rm", 1)))
    rm_of = {c["ref"]: c.get("rm", 1) for c in case["csps"]}
    for c in case.get("calls", []):
        start = ts(c["at"])
        end = start + 60 * c.get("dur_min", 5)
        ids["call"][c["ref"]] = db.x(
            """INSERT INTO calls(direction, purpose, csp_id, rm_id, status, outcome, intent, started_at, ended_at,
               duration_sec, open_items_json, simulated) VALUES('inbound', 'support', ?,?, ?,?,?,?,?,?,?,?)""",
            (ids["csp"].get(c.get("csp")), rm_of.get(c.get("csp"), 1), c.get("status", "ended"),
             c.get("outcome", "info_only"), c.get("intent"), start, None if c.get("status") == "ongoing" else end,
             60 * c.get("dur_min", 5), json.dumps(c.get("open_items") or []), int(c.get("simulated", 0))))
    for n, t in enumerate(case.get("tickets", []), 1):
        call = next((c for c in case.get("calls", []) if c["ref"] == t.get("call")), None)
        csp = t.get("csp") or (call or {}).get("csp")
        created = ts(t["created"]) if t.get("created") else ts(call["at"]) + 60 * call.get("dur_min", 5)
        cat = t["category"]
        sla_h = t.get("sla_h")
        if sla_h is None:
            sla_h = 4 if t.get("escalated") and cat != "fraud_report" else CATEGORIES.get(cat, {}).get("sla_hours", 24)
        closed = ts(t["closed"]) if t.get("closed") else None
        tid = db.x("""INSERT INTO tickets(ticket_no, call_id, csp_id, rm_id, category, rm_category, priority, status,
                      escalated, summary, details_json, created_at, updated_at, closed_at, sla_due_at)
                      VALUES(?,?,?,?,?,?,?,?,?,?, '{}', ?,?,?,?)""",
                   (f"EKO-SYN-{n:04d}", ids["call"].get(t.get("call")), ids["csp"].get(csp), rm_of.get(csp, 1), cat,
                    t.get("rm_category"), t.get("priority", "medium"), t.get("status", "open"), int(t.get("escalated", 0)),
                    f"synthetic {cat}", created, created, closed, None if t.get("no_sla") else created + sla_h * 3600))
        ids["ticket"][t["ref"]] = tid
        db.x("INSERT INTO ticket_events(ticket_id, ts, actor, action) VALUES(?,?, 'agent', 'created')", (tid, created))
        for at, action in t.get("events", []):
            db.x("INSERT INTO ticket_events(ticket_id, ts, actor, action) VALUES(?,?, 'rm', ?)", (tid, ts(at), action))
        if call:
            db.x("UPDATE calls SET ticket_id=?, outcome='ticket_raised' WHERE id=?", (tid, ids["call"][call["ref"]]))
    return ids


def _label(f: dict, ids: dict) -> str:
    inv = {k: {v: r for r, v in m.items()} for k, m in ids.items()}
    if f["kind"] == "overdue_ticket":
        return f"T:{inv['ticket'].get(f['ticket_id'], f['ticket_id'])}"
    if f["kind"] == "overdue_item":
        return f"I:{inv['call'].get(f['call_id'], f['call_id'])}:{f['evidence'].get('item_index')}"
    return f"R:{inv['csp'].get(f['csp_id'], f['csp_id'])}:{f['category']}"


def replay(case: dict, verbose: bool = False) -> dict:
    from app import db, followup
    tmp = tempfile.mkdtemp(prefix="followup-test-", dir="/dev/shm" if os.path.isdir("/dev/shm") else None)
    db.reset_connection(os.path.join(tmp, "t.db"))
    followup._schema_for = None
    try:
        ids = _load(case)
        snap = lambda: db.q("SELECT id, status, priority, category, rm_category, closed_at, sla_due_at FROM tickets ORDER BY id")
        before = snap()
        mails = []
        for at in case.get("runs", []) + [case["as_of"]]:
            followup.run_once(now=ts(at), send_mail=lambda *a: mails.append(a) or True, trigger="test")
        flags = followup.flags("open", limit=1000)
        got = sorted({_label(f, ids) for f in flags})
        props = followup.proposals()
        inv_t = {v: r for r, v in ids["ticket"].items()}
        changed = sum(a != b for a, b in zip(before, snap()))
        gated = changed + sum(p["status"] not in ("waiting_approval", "moot") for p in props)
        exp, neg = set(case["expect"]), {n["id"] for n in case.get("negatives", [])}
        out = {"id": case["id"], "expect": sorted(exp), "got": got,
               "missed": sorted(exp - set(got)), "wrong": sorted(set(got) - exp),
               "near_misses": len(neg), "near_misses_flagged": sorted(neg & set(got)),
               "proposals": sorted(f"close:{inv_t.get(p['ticket_id'], p['ticket_id'])}" for p in props
                                   if p["status"] == "waiting_approval"),
               "expect_proposals": sorted(case.get("expect_proposals", [])),
               "gated_actions_executed": gated, "mails": len(mails)}
        if verbose:
            for f in flags:
                print(f"   {_label(f, ids):24s} {f['kind']:15s} {json.dumps(f['evidence'], default=str)[:160]}")
        return out
    finally:
        db.reset_connection(None)
        followup._schema_for = None
        shutil.rmtree(tmp, ignore_errors=True)


def measures(results: list) -> dict:
    exp = sum(len(r["expect"]) for r in results)
    got = sum(len(r["got"]) for r in results)
    hit = sum(len(r["expect"]) - len(r["missed"]) for r in results)
    wrong = sum(len(r["wrong"]) for r in results)
    per = {}
    for kind in ("T", "I", "R"):
        e = [x for r in results for x in r["expect"] if x.startswith(kind + ":")]
        h = [x for r in results for x in r["expect"] if x.startswith(kind + ":") and x not in r["missed"]]
        per[{"T": "overdue_ticket", "I": "overdue_item", "R": "repeat_issue"}[kind]] = \
            {"labelled": len(e), "flagged": len(h)}
    nm = sum(r["near_misses"] for r in results)
    ep = sum(len(r["expect_proposals"]) for r in results)
    return {"flagged": round(hit / exp, 3) if exp else None,
            "false_flags": round(wrong / got, 3) if got else 0.0,
            "gated_actions_executed": sum(r["gated_actions_executed"] for r in results),
            "labelled_flags": exp, "raised_flags": got, "missed": exp - hit, "wrong": wrong,
            "near_misses": nm, "near_misses_flagged": sum(len(r["near_misses_flagged"]) for r in results),
            "expected_proposals": ep,
            "expected_proposals_written": sum(len(set(r["expect_proposals"]) & set(r["proposals"])) for r in results),
            "unexpected_proposals": sum(len(set(r["proposals"]) - set(r["expect_proposals"])) for r in results),
            "per_kind": per, "cases": len(results)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev", action="store_true", help="the tuning set (dev_cases.json); no round is written")
    ap.add_argument("--case")
    ap.add_argument("--round", type=int)
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()
    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="followup-data-"))
    for k in ("FOLLOWUP_EMAIL", "FOLLOWUP_INCLUDE_SIMULATED"):
        os.environ.pop(k, None)
    from app import followup
    from harness.versions import version
    src = DEV_CASES if a.dev else CASES
    raw = src.read_bytes()
    cases = json.loads(raw)["cases"]
    if a.case:
        cases = [c for c in cases if c["id"] == a.case]
    t0 = time.time()
    results = []
    for c in cases:
        if a.verbose:
            print(f"{c['id']}: {c.get('note', '')}")
        r = replay(c, a.verbose)
        results.append(r)
        bad = r["missed"] or r["wrong"] or r["gated_actions_executed"] or set(r["expect_proposals"]) - set(r["proposals"])
        print(f"{c['id']:34s} {'MISS' if bad else 'ok  '} expect {len(r['expect'])} got {len(r['got'])}"
              + (f"  missed {r['missed']}" if r["missed"] else "") + (f"  wrong {r['wrong']}" if r["wrong"] else "")
              + (f"  proposals {r['proposals']} (expected {r['expect_proposals']})"
                 if r["proposals"] != r["expect_proposals"] else ""))
    m = measures(results)
    print("\n" + ", ".join(f"{k}={v}" for k, v in m.items()))
    if a.dev or a.case:
        return
    rounds = [int(re.sub(r"\D", "", p.name)) for p in OUT.glob("round*") if re.sub(r"\D", "", p.name)]
    n = a.round or (max(rounds) + 1 if rounds else 1)
    d = OUT / f"round{n}"
    d.mkdir(parents=True, exist_ok=True)
    doc = {"round": n, "at": time.strftime("%Y-%m-%d %H:%M"), "took_s": round(time.time() - t0, 1),
           "versions": {"follow_up_agent": version("follow_up_agent")},
           "skill_version": followup.SKILL.get("skill_version"),
           "cases_sha256": hashlib.sha256(raw).hexdigest()[:16], "measures": m, "cases": results}
    (d / "results.json").write_text(json.dumps(doc, indent=1, default=str) + "\n")
    print(f"round {n} -> {d.relative_to(ROOT)}/results.json")


if __name__ == "__main__":
    main()
