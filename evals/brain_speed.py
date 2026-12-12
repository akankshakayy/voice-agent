"""Step 3 / step 10 of the demo plan: how fast (and how right) each agent brain is on use cases A-C (and D).

Plays scripted Hinglish calls through the real agent (app.agent.start_call / handle_turn) on test CSPs (TST codes
only) and records, per turn, the brain's own time, whether it fell back to rules, and at the end whether the use
case and its details came out right.

    .venv/bin/python -m evals.brain_speed --variants session:haiku,lean:haiku --runs 1
    .venv/bin/python -m evals.brain_speed --variants groq --runs 5 --out data/ab/groq.json

A variant is `groq`, `rules`, or `<cli mode>:<model>` for the Claude CLI (modes: session, lean, legacy; model:
haiku, sonnet, ... or `default` for the CLI's own default).
"""
import argparse
import json
import os
import statistics
import threading
import time

from dotenv import load_dotenv

load_dotenv(".env")

from app import agent, db  # noqa: E402
from app.llm_engine import ClaudeCodeEngine  # noqa: E402

# (name, test CSP code, direction, purpose, turns, check(call) -> {check: bool})
def _has(v, *parts):
    v = str(v or "").lower().replace(",", "")
    return all(p.lower() in v for p in parts)


SCRIPTS = {
    "A": ("TST01001", "inbound", "support", [
        "Madam, maine wallet se withdrawal request daali thi, paisa abhi tak bank mein nahi aaya",
        "Haan ji, wallet se toh kat gaya hai",
        "Subah 11 baje daali thi, 25000 rupaye ki",
        "Haan sahi hai, ticket bana dijiye"],
        lambda c: {"use_case": c["intent"] == "wallet_withdrawal",
                   "details": _has(c["slots"].get("amount"), "25000") and _has(c["slots"].get("request_time"), "11")
                   and _has(c["slots"].get("wallet_debited"), "y") or _has(c["slots"].get("wallet_debited"), "हाँ")}),
    "B": ("TST01002", "inbound", "support", [
        "Customer ka AePS se paisa kat gaya lekin cash nahi nikla",
        "Transaction ID 482913577 hai, 3000 rupaye, aaj subah ka, SBI ka khata hai",
        "Haan ji, raise kar dijiye"],
        lambda c: {"use_case": c["intent"] == "aeps_issue",
                   "details": _has(c["slots"].get("txn_id"), "482913577") and _has(c["slots"].get("amount"), "3000")
                   and (_has(c["slots"].get("bank_name"), "sbi") or _has(c["slots"].get("bank_name"), "state bank"))}),
    "C": ("TST01003", "inbound", "support", [
        "Maine pichle hafte ek request bheji thi, uska kya hua?",
        "Agreement wala, WhatsApp pe bheja tha",
        "Theek hai, dhanyavaad"],
        lambda c: {"use_case": c["intent"] == "ticket_status",
                   "details": any("EKO-" in (t or "") or "agreement" in (t or "").lower() or "एग्रीमेंट" in (t or "")
                                  for t in c["_agent_said"])}),
    "D": ("TST01012", "outbound", "slab_target", [
        "Haan madam, is hafte 3 PMJDY aur 4 PMJJBY kar dunga, shukravar tak",
        "APY bhi ek kar dunga, 20 tarikh tak",
        "Theek hai madam, dhanyavaad"],
        lambda c: {"use_case": c["intent"] == "slab_target",
                   "details": any("pmjdy" in (o.get("item") or "").lower() or "pmjjby" in (o.get("item") or "").lower()
                                  for o in c.get("open_items") or [])}),
}

# Facts the call notes must carry, per use case (lower-case substrings; any one spelling counts)
NOTE_FACTS = {"A": [["25000", "25,000"], ["11"], ["debit"], ["ticket", "eko-"]],
              "B": [["482913577"], ["3000", "3,000"], ["sbi", "state bank"], ["ticket", "eko-"]],
              "C": [["agreement"], ["whatsapp"], ["in progress", "pending", "awaiting", "waiting"]],
              "D": [["pmjdy"], ["pmjjby"], ["friday", "shukravar"], ["apy"]]}


def open_items_ok(case: str, c: dict) -> bool:
    items = c.get("open_items") or []
    if case in ("A", "B"):     # the raised ticket is the RM's open item
        return any((o.get("owner") or "").upper() == "RM" and "EKO-" in (o.get("item") or "") for o in items) \
            if c.get("ticket_no") else any((o.get("owner") or "").upper() == "RM" for o in items)
    if case == "D":            # the commitment: owned by the CSP, with its date
        return any((o.get("owner") or "").upper() == "CSP" and (o.get("due") or "").strip() for o in items)
    return True                # C: answered from the existing ticket; nothing new is required


def notes_facts(case: str, notes: dict | None) -> float | None:
    if not notes:
        return None
    text = json.dumps(notes, ensure_ascii=False).lower()
    facts = NOTE_FACTS[case]
    return round(sum(any(v in text for v in alts) for alts in facts) / len(facts), 2)

C_TICKET = "Agreement copy sent on WhatsApp for verification; waiting for the RM to confirm"


def seed_c_ticket():
    """Use case C needs an existing, pending request on its test CSP (TST01003)."""
    csp = db.q("SELECT * FROM csps WHERE csp_code='TST01003'", one=True)
    if not csp:
        raise SystemExit("No test CSP TST01003: run `python -m app.synthetic` first")
    if not db.q("SELECT id FROM tickets WHERE csp_id=? AND summary=?", (csp["id"], C_TICKET), one=True):
        ts = time.time() - 6 * 86400
        tid = db.x("""INSERT INTO tickets(call_id,csp_id,rm_id,category,priority,status,escalated,summary,details_json,
                      slot_completeness,created_at,updated_at,sla_due_at) VALUES(NULL,?,?,?,?,?,0,?,?,1,?,?,?)""",
                   (csp["id"], csp["rm_id"], "kyc_onboarding", "medium", "in_progress", C_TICKET,
                    json.dumps({"issue_detail": "Agreement document sent on WhatsApp"}), ts, ts, ts + 48 * 3600))
        db.update("tickets", tid, ticket_no=f"EKO-{time.strftime('%y%m%d', time.localtime(ts))}-{tid:04d}")


def _brain(variant: str) -> str:
    variant, _, pb = variant.partition("@")          # "...@legacy": the old 43-call playbook, "@off": none
    os.environ["AGENT_PLAYBOOK"] = pb or "on"
    if variant in ("groq", "rules"):
        return variant
    mode, _, model = variant.partition(":")
    eng = ClaudeCodeEngine(mode=mode, model=None if model in ("", "default") else model)
    if model == "default":
        eng.model = "default"
    agent._llm["claude-code"] = eng
    return "claude-code"


def run_call(variant: str, name: str, think_s: float = 6.0) -> dict:
    code, direction, purpose, turns, check = SCRIPTS[name]
    csp = db.q("SELECT id FROM csps WHERE csp_code=?", (code,), one=True)
    # Every run starts from the same state: earlier test runs' tickets on this CSP are closed (C's seed stays open)
    db.x("UPDATE tickets SET status='closed', closed_at=? WHERE csp_id=? AND status IN ('open','in_progress') "
         "AND summary<>?", (time.time(), csp["id"], C_TICKET))
    db.x("UPDATE tickets SET status='in_progress' WHERE summary=?", (C_TICKET,))   # C's pending request stays pending
    brain = _brain(variant)
    r = agent.start_call(direction, purpose=purpose, lang="hi", csp_id=csp["id"], brain=brain)
    cid = r["call_id"]
    # The caller hears the greeting (~4-6 s) before speaking: the CLI session starts in that time
    warm = [t for t in threading.enumerate() if t.name == f"prewarm-{cid}"]
    t_wait = time.perf_counter()
    for t in warm:
        t.join(timeout=think_s)
    out = {"variant": variant, "use_case": name, "call_id": cid, "turns": [],
           "prewarm_wait_s": round(time.perf_counter() - t_wait, 2)}
    said = [r["reply"]]
    for text in turns:
        t0 = time.perf_counter()
        res = agent.handle_turn(cid, text)
        wall = (time.perf_counter() - t0) * 1000
        tu = res.get("turn") or {}
        out["turns"].append({"text": text, "reply": res["reply"], "wall_ms": round(wall), "brain_ms": tu.get("brain_ms"),
                             "engine": tu.get("engine"), "fallback": bool(tu.get("fallback")), "error": tu.get("error")})
        said.append(res["reply"])
        if res.get("ended"):
            break
    if not out["turns"] or not db.q("SELECT status FROM calls WHERE id=?", (cid,), one=True)["status"] == "ended":
        agent.hangup(cid)
    c = agent.public_call(cid)
    c["_agent_said"] = said
    out.update(check(c), intent=c["intent"], slots=c["slots"], outcome=c["outcome"], open_items=c["open_items"],
               open_ok=open_items_ok(name, c), ticket=c.get("ticket_no"))
    # The call notes are written in the background at call end: wait for them (they are part of the comparison)
    t0 = time.time()
    while time.time() - t0 < 120:
        n = agent.public_call(cid).get("notes")
        if n:
            break
        time.sleep(1)
    out.update(notes=n, notes_facts=notes_facts(name, n), notes_ms=(n or {}).get("ms"),
               notes_fallback=bool((n or {}).get("error")))
    return out


def summarize(rows: list[dict]) -> dict:
    by = {}
    for r in rows:
        by.setdefault(r["variant"], []).append(r)
    out = {}
    for v, rs in by.items():
        ms = [t["wall_ms"] for r in rs for t in r["turns"]]
        fb = sum(t["fallback"] for r in rs for t in r["turns"])
        nf = [r["notes_facts"] for r in rs if r.get("notes_facts") is not None]
        nm = [r["notes_ms"] for r in rs if r.get("notes_ms")]
        out[v] = {"calls": len(rs), "turns": len(ms), "median_ms": round(statistics.median(ms)) if ms else None,
                  "worst_ms": max(ms) if ms else None, "fallbacks": fb,
                  "use_case_right": f"{sum(r['use_case'] for r in rs)}/{len(rs)}",
                  "details_right": f"{sum(r['details'] for r in rs)}/{len(rs)}",
                  "open_items_right": f"{sum(r.get('open_ok', False) for r in rs)}/{len(rs)}",
                  "notes_facts_pct": round(100 * statistics.mean(nf)) if nf else None,
                  "notes_median_ms": round(statistics.median(nm)) if nm else None,
                  "notes_fell_back": sum(r.get("notes_fallback", False) for r in rs)}
        for case in sorted({r["use_case"] for r in rs}):
            cr = [r for r in rs if r["use_case"] == case]
            cms = [t["wall_ms"] for r in cr for t in r["turns"]]
            out[v][f"case_{case}"] = {"use_case": f"{sum(r['use_case'] for r in cr)}/{len(cr)}",
                                      "details": f"{sum(r['details'] for r in cr)}/{len(cr)}",
                                      "open_items": f"{sum(r.get('open_ok', False) for r in cr)}/{len(cr)}",
                                      "median_ms": round(statistics.median(cms)) if cms else None,
                                      "worst_ms": max(cms) if cms else None}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--variants", default="session:haiku")
    ap.add_argument("--cases", default="A,B,C,D")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--interleave", action="store_true", help="alternate variants call by call (same network)")
    ap.add_argument("--out")
    a = ap.parse_args()
    seed_c_ticket()
    rows = []
    plan = [(v, name) for v in a.variants.split(",") for _ in range(a.runs) for name in a.cases.split(",")]
    if a.interleave:
        plan = [(v, name) for _ in range(a.runs) for name in a.cases.split(",") for v in a.variants.split(",")]
    for v, name in plan:
            if True:
                r = run_call(v, name)
                rows.append(r)
                print(f"{v:16} {name} use_case={'✓' if r['use_case'] else '✗'} details={'✓' if r['details'] else '✗'} "
                      f"turn ms={[t['wall_ms'] for t in r['turns']]} fallbacks={sum(t['fallback'] for t in r['turns'])}"
                      f" intent={r['intent']} slots={r['slots']}", flush=True)
                for t in r["turns"]:
                    if t["fallback"]:
                        print("    fallback:", (t["error"] or "")[:160], flush=True)
    s = summarize(rows)
    print(json.dumps(s, indent=1))
    if a.out:
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        with open(a.out, "w") as f:
            json.dump({"summary": s, "rows": rows}, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
