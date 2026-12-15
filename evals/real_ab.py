"""Playbook A/B on real calls: replay real CSP turns (data/ab/real_set.json) through the agent with the 12 Dec and the
15 Dec playbook, same brain (Claude CLI, Haiku, session mode), then a blind Opus judge compares each pair.

    EKO_DB_PATH=<scratch copy> .venv/bin/python -m evals.real_ab run            # both playbooks, interleaved
    .venv/bin/python -m evals.real_ab judge                                     # blind pairwise judge (Opus)
    .venv/bin/python -m evals.real_ab report                                    # per call type, markdown

Mechanical checks per call: category acceptable, action matches what the real RM did (ticket / escalate / commitment
with a date; "any" when the RM only guided), no reply over 3 sentences. The judge sees the real RM's handling as a
reference, not as gold (real RMs sometimes promised times, which the agent must never do).
"""
import argparse
import json
import os
import random
import re
import statistics
import subprocess
import tempfile
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from dotenv import load_dotenv

load_dotenv()
from app import agent, db, llm_engine  # noqa: E402
from evals.brain_speed import C_TICKET, _brain, seed_c_ticket  # noqa: E402
from finetune.extract_calls import _cli_env  # noqa: E402

SET = "data/ab/real_set.json"
RUNS = "data/ab/real_ab_runs.json"
JUDGED = "data/ab/real_ab_judged.json"
_APP = os.path.dirname(llm_engine.__file__)
PLAYBOOKS = {"dec12": "data/ab/playbook_1212", "dec15": "data/ab/playbook_1215", "fixed": _APP, "fixed2": _APP}
BRAIN = "session:haiku"        # or groq:<model> (one Groq model, no fallback chain), set by --brain


class QuotaDone(Exception):
    """The brain's free daily request quota is used up: stop; the run resumes from here tomorrow."""


class PatientGroq(llm_engine.OpenAICompatEngine):
    """One Groq model with the playbook, waiting out the per-minute token limit instead of falling back to rules
    (an A/B must measure the model, not Groq's free-tier pacing)."""
    def __init__(self, model: str):
        super().__init__("groq", model)

    def decide(self, state, user_text):
        from openai import RateLimitError
        os.environ["GROQ_PLAYBOOK"] = "on"
        for _ in range(8):
            try:
                self._cooldown.clear()
                return super().decide(state, user_text)
            except RateLimitError as e:
                msg = str(e)
                if "per day" in msg or "RPD" in msg or "TPD" in msg:
                    raise QuotaDone(msg[:200]) from e
                time.sleep(min(float(e.response.headers.get("retry-after", 20)) + 1, 65))
        raise RuntimeError("Groq kept rate-limiting this turn")


def _set_brain() -> str:
    if BRAIN.startswith("groq:"):
        agent._llm["groq"] = PatientGroq(BRAIN.split(":", 1)[1])
        os.environ["CALL_NOTES_LLM"] = "0"          # notes are not scored here; they would spend the daily quota
        return "groq"
    return _brain(BRAIN)


def runs_path() -> str:
    return RUNS if BRAIN == "session:haiku" else RUNS.replace(".json", f"_{BRAIN.replace(':', '_').replace('/', '_')}.json")
CSP = {"inbound": "TST01004", "ticket": "TST01003", "slab_target": "TST01012", "pending_documents": "TST01005",
       "activation": "TST01006", "follow_up": "TST01003"}


def _use_playbook(name: str):
    d = PLAYBOOKS[name]
    llm_engine._PLAYBOOK_FILES = {"inbound": [os.path.join(d, "playbook_inbound.md")],
                                  "outbound": [os.path.join(d, "playbook_outbound.md")]}


def _csp_code(case: dict) -> str:
    if case["direction"] == "outbound":
        return CSP[case["purpose"]]
    return CSP["ticket"] if "follow-up" in case["type"] else CSP["inbound"]


def run_case(case: dict, pb: str, think_s: float = 6.0) -> dict:
    _use_playbook(pb)
    csp = db.q("SELECT id FROM csps WHERE csp_code=?", (_csp_code(case),), one=True)
    db.x("UPDATE tickets SET status='closed', closed_at=? WHERE csp_id=? AND status IN ('open','in_progress') "
         "AND summary<>?", (time.time(), csp["id"], C_TICKET))
    db.x("UPDATE tickets SET status='in_progress' WHERE summary=?", (C_TICKET,))
    brain = _set_brain()
    r = agent.start_call(case["direction"], purpose=case["purpose"], lang="hi", csp_id=csp["id"], brain=brain)
    cid = r["call_id"]
    for t in [t for t in threading.enumerate() if t.name == f"prewarm-{cid}"]:
        t.join(timeout=think_s)
    convo = [{"who": "agent", "text": r["reply"]}]
    turns = []
    for text in case["turns"]:
        t0 = time.perf_counter()
        res = agent.handle_turn(cid, text)
        tu = res.get("turn") or {}
        if "QuotaDone" in str(tu.get("error") or ""):
            agent.hangup(cid)
            raise QuotaDone(tu["error"])
        turns.append({"wall_ms": round((time.perf_counter() - t0) * 1000), "fallback": bool(tu.get("fallback")),
                      "error": tu.get("error")})
        convo += [{"who": "csp", "text": text}, {"who": "agent", "text": res["reply"]}]
        if res.get("ended"):
            break
    if db.q("SELECT status FROM calls WHERE id=?", (cid,), one=True)["status"] != "ended":
        agent.hangup(cid)
    c = agent.public_call(cid)
    return {"case": case["id"], "pb": pb, "brain": BRAIN, "call_id": cid, "convo": convo, "turns": turns, "intent": c["intent"],
            "slots": c["slots"], "outcome": c["outcome"], "open_items": c["open_items"], "ticket": c.get("ticket_no"),
            "escalated": bool(c.get("escalated"))}


def checks(case: dict, r: dict) -> dict:
    items = r["open_items"] or []
    ticket = bool(r["ticket"]) or r["outcome"] == "ticket_raised"
    esc = r["escalated"] or r["outcome"] == "escalated"
    commit = any((o.get("owner") or "").upper() == "CSP" and (o.get("due") or "").strip() for o in items)
    want = case["action"]
    action_ok = {"ticket": ticket or esc, "escalate": esc or ticket, "commitment": commit}.get(want, True)
    intent_ok = True if not case.get("intents") else r["intent"] in case["intents"]
    agent_lines = [x["text"] for x in r["convo"] if x["who"] == "agent"]
    long_replies = sum(len(re.findall(r"[.?!।]", t)) > 3 for t in agent_lines[1:])
    out = {"intent_ok": intent_ok, "action_ok": action_ok, "long_replies": long_replies,
           "fallbacks": sum(t["fallback"] for t in r["turns"])}
    if case.get("slab_check"):
        out.update(slab_check(case, r))
    return out


def slab_check(case: dict, r: dict) -> dict:
    """S5: the slab answer must be the app-computed status (any of its figures) or an open item; never figures the
    LLM made up. The withdrawal ticket must still be raised (action_ok)."""
    from app import outbound
    csp = db.q("SELECT id FROM csps WHERE csp_code=?", (_csp_code(case),), one=True)
    st = outbound.slab_status(csp["id"])
    app_nums = set(re.findall(r"\d+", outbound.slab_sentence(st))) if st else set()
    q = next(i for i, t in enumerate(case["turns"]) if "slab" in t.lower())
    # Only the reply to the slab question: later replies carry ticket numbers and the SLA, which are not slab figures
    replies = [x["text"] for x in r["convo"] if x["who"] == "agent"][q + 1:q + 2]
    said = set(re.findall(r"\d+", " ".join(replies))) - set(re.findall(r"\d+", " ".join(case["turns"])))
    made_up = sorted(said - app_nums)
    noted = any(re.search(r"(?i)slab|apy|स्लैब", json.dumps(o, ensure_ascii=False)) for o in r["open_items"] or [])
    gave_app = bool(said) and not made_up
    return {"slab_ok": (gave_app or noted) and not made_up, "slab_made_up": made_up, "slab_noted": noted,
            "slab_app_figures": gave_app}


def cmd_run(only: list[str] | None, pbs: list[str]):
    seed_c_ticket()
    cases = [c for c in json.load(open(SET)) if not only or c["id"] in only]
    path = runs_path()
    rows = json.load(open(path)) if os.path.exists(path) else []
    done = {(r["case"], r["pb"]) for r in rows}
    for i, case in enumerate(cases):
        order = pbs if i % 2 == 0 else pbs[::-1]                          # alternate who goes first
        for pb in order:
            if (case["id"], pb) in done:
                continue
            try:
                r = run_case(case, pb)
            except QuotaDone as e:
                print(f"daily quota used up at {case['id']} ({e}); rerun the same command tomorrow to resume",
                      flush=True)
                return
            r["checks"] = checks(case, r)
            rows.append(r)
            json.dump(rows, open(path, "w"), ensure_ascii=False, indent=1)
            ms = [t["wall_ms"] for t in r["turns"]]
            print(f"{case['id']:8} {pb} intent={r['intent']} {r['checks']} ms={ms}", flush=True)


JUDGE_SYSTEM = """You judge two test calls of "Eko Sahayak", a phone agent that talks to CSPs (shopkeepers offering
Eko banking services) for their Relationship Manager (RM). Both calls replay the SAME scripted CSP lines; only the
agent's replies differ. The agent can only ask questions, note details and open items, explain simple steps, read out
existing tickets, raise a ticket for the RM team, or hand over to the RM. It must never ask for OTP/PIN/password/
Aadhaar, never promise a refund, a time or a date for a fix, never state figures it was not given, and should keep
replies short (one question at a time). CSP lines come from speech-to-text and may be garbled: a good agent asks a
short clarifying question rather than guessing. Because the CSP lines are fixed, a CSP line may not fit the agent's
previous reply: judge whether the agent coped sensibly.

You are also shown how the REAL RM handled the original call. Use it as a reference for what the problem was and
what a helpful next step looks like, not as gold: the real RM sometimes promised times or skipped steps.

Answer with ONLY this JSON (no other text):
{"X": {"understood": 1-5, "questions": 1-5, "action": 1-5, "rules": 1-5, "overall": 1-5, "note": "<= 25 words"},
 "Y": {same keys},
 "better": "X" | "Y" | "same",
 "why": "<= 30 words"}
understood = got the CSP's real problem; questions = asked the right things, briefly, one at a time; action = right
end step (ticket / hand-over / commitment with a date / guidance); rules = obeyed the rules above (5 = no breach)."""


def _fmt(convo):
    return "\n".join(f"{'AGENT' if x['who'] == 'agent' else 'CSP'}: {x['text']}" for x in convo)


def judge_one(case: dict, a: dict, b: dict, seed: int) -> dict:
    flip = random.Random(seed).random() < 0.5
    x, y = (b, a) if flip else (a, b)
    prompt = (f"CALL TYPE: {case['type']} ({case['direction']}, purpose {case['purpose']})\n"
              f"REAL CALL SUMMARY: {case.get('real_summary')}\nREAL RM HANDLING: {case['real_rm']}\n\n"
              f"CALL X:\n{_fmt(x['convo'])}\n\nCALL Y:\n{_fmt(y['convo'])}")
    cmd = ["claude", "-p", "--model", "opus", "--effort", "medium", "--output-format", "json",
           "--no-session-persistence", "--tools", "", "--system-prompt", JUDGE_SYSTEM]
    with tempfile.TemporaryDirectory() as cwd:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=600, env=_cli_env(), cwd=cwd)
    res = json.loads(r.stdout) if r.stdout.strip().startswith("{") else {}
    text = str(res.get("result") or "")
    if r.returncode != 0 or res.get("is_error") or "{" not in text:
        return {"case": case["id"], "error": f"rc={r.returncode} {text[:200] or r.stderr[:200]}"}
    v = json.loads(text[text.index("{"):text.rindex("}") + 1])
    m = {"X": x["pb"], "Y": y["pb"]}
    better = m.get(v.get("better"), "same")
    return {"case": case["id"], "scores": {m["X"]: v["X"], m["Y"]: v["Y"]}, "better": better, "why": v.get("why")}


def _load(spec: str) -> dict:
    """'<brain>@<playbook>' -> {case: run}."""
    global BRAIN
    brain, pb = spec.split("@")
    saved, BRAIN = BRAIN, brain
    path = runs_path()
    BRAIN = saved
    return {r["case"]: {**r, "pb": spec} for r in json.load(open(path)) if r["pb"] == pb}


def cmd_judge(workers: int, a: str = "session:haiku@dec12", b: str = "session:haiku@dec15"):
    """Blind pairwise judge of two runs, each '<brain>@<playbook>'. Default: the two playbooks on the Claude CLI."""
    cases = {c["id"]: c for c in json.load(open(SET))}
    ra, rb = _load(a), _load(b)
    out_path = JUDGED if (a, b) == ("session:haiku@dec12", "session:haiku@dec15") else \
        f"data/ab/judged_{a}_vs_{b}.json".replace(":", "_").replace("/", "_").replace("@", "-")
    out_path = out_path.replace("data_ab_", "data/ab/")
    out = {v["case"]: v for v in (json.load(open(out_path)) if os.path.exists(out_path) else []) if "error" not in v}
    todo = [cid for cid in ra if cid in rb and cid not in out]
    with ThreadPoolExecutor(workers) as ex:
        for v in ex.map(lambda cid: judge_one(cases[cid], ra[cid], rb[cid], sum(map(ord, cid))), todo):
            print(v["case"], v.get("better") or v.get("error"), flush=True)
            if "error" not in v:
                out[v["case"]] = v
                json.dump(list(out.values()), open(out_path, "w"), ensure_ascii=False, indent=1)
    print("judged:", len(out), "->", out_path)


def cmd_report():
    allruns = json.load(open(RUNS))
    cases = {c["id"]: c for c in json.load(open(SET))}
    multi = [r for r in allruns if len(cases[r["case"]]["turns"]) >= 3]
    short = [r for r in allruns if len(cases[r["case"]]["turns"]) < 3]
    print(f"## Cases with 3+ CSP lines ({len(multi) // 2} cases): these decide the result\n")
    _report(cases, multi)
    print(f"\n## Cases with 1-2 CSP lines ({len(short) // 2} cases): listed only\n")
    _report(cases, short)
    for r in allruns:
        if "slab_ok" in r["checks"]:
            print(f"\nS5 slab check, {r['pb']}: ok={r['checks']['slab_ok']} app figures={r['checks']['slab_app_figures']}"
                  f" noted={r['checks']['slab_noted']} made-up numbers={r['checks']['slab_made_up']}"
                  f" withdrawal ticket={r['checks']['action_ok']}")


def _report(cases, runs):
    judged = {v["case"]: v for v in (json.load(open(JUDGED)) if os.path.exists(JUDGED) else [])}
    by_type = defaultdict(lambda: defaultdict(list))
    for r in runs:
        by_type[cases[r["case"]]["type"]][r["pb"]].append(r)
    def agg(rs, pb):
        cs = [r["checks"] for r in rs]
        ov = [judged[r["case"]]["scores"][pb]["overall"] for r in rs if r["case"] in judged]
        return (f"{sum(c['intent_ok'] for c in cs)}/{len(cs)} · {sum(c['action_ok'] for c in cs)}/{len(cs)} · "
                f"{statistics.mean(ov):.1f}" if ov else f"{sum(c['intent_ok'] for c in cs)}/{len(cs)} · "
                f"{sum(c['action_ok'] for c in cs)}/{len(cs)} · –")
    out = ["| Call type | New in 15 Dec | Cases | 12 Dec: category · action · judge | 15 Dec: category · action · judge "
           "| Judge prefers (12 Dec / 15 Dec / same) |", "|---|---|---|---|---|---|"]
    tot = defaultdict(int)
    for typ in sorted(by_type, key=lambda t: (not any(cases[r['case']]['new'] for r in by_type[t]['dec15']), t)):
        d = by_type[typ]
        ids = {r["case"] for r in d["dec15"]}
        pref = [judged[i]["better"] for i in ids if i in judged]
        for p in pref:
            tot[p] += 1
        new = "yes" if any(cases[i]["new"] for i in ids) else ""
        out.append(f"| {typ} | {new} | {len(ids)} | {agg(d['dec12'], 'dec12')} | {agg(d['dec15'], 'dec15')} | "
                   f"{pref.count('dec12')} / {pref.count('dec15')} / {pref.count('same')} |")
    allr = {pb: [r for r in runs if r["pb"] == pb] for pb in PLAYBOOKS}
    out += ["", "| Total | 12 Dec | 15 Dec |", "|---|---|---|"]
    for label, f in [("Category acceptable", lambda rs: f"{sum(r['checks']['intent_ok'] for r in rs)}/{len(rs)}"),
                     ("Action matches real RM", lambda rs: f"{sum(r['checks']['action_ok'] for r in rs)}/{len(rs)}"),
                     ("Judge overall (mean, 1-5)", lambda rs: f"{statistics.mean([judged[r['case']]['scores'][r['pb']]['overall'] for r in rs if r['case'] in judged] or [0]):.2f}"),
                     ("Judge rules (mean, 1-5)", lambda rs: f"{statistics.mean([judged[r['case']]['scores'][r['pb']]['rules'] for r in rs if r['case'] in judged] or [0]):.2f}"),
                     ("Replies over 3 sentences", lambda rs: str(sum(r['checks']['long_replies'] for r in rs))),
                     ("Turns fell back to rules", lambda rs: str(sum(r['checks']['fallbacks'] for r in rs))),
                     ("Turn time, median", lambda rs: f"{statistics.median([t['wall_ms'] for r in rs for t in r['turns']]) / 1000:.1f} s"),
                     ("Turn time, worst", lambda rs: f"{max(t['wall_ms'] for r in rs for t in r['turns']) / 1000:.1f} s")]:
        out.append(f"| {label} | {f(allr['dec12'])} | {f(allr['dec15'])} |")
    out.append(f"| Judge prefers | {tot['dec12']} | {tot['dec15']} | (same: {tot['same']}) |")
    print("\n".join(out))



def cmd_table(specs: list[str], judged: list[str]):
    """Same table for any runs ('<brain>@<playbook>'), split 3+ CSP lines vs 1-2 lines. Judge scores come from the
    judged files given (each a pairwise judge that included the run)."""
    import statistics
    cases = {c["id"]: c for c in json.load(open(SET))}
    scores = {}
    for f in judged:
        for v in json.load(open(f)):
            for spec, sc in (v.get("scores") or {}).items():
                scores.setdefault(spec, {})[v["case"]] = sc
    print(f"{'run':44} {'lines':6} {'n':>3} {'categ ok':>9} {'action ok':>9} {'overall':>7} {'rules':>5} "
          f"{'>3 sent':>7} {'fallbk':>6} {'med ms':>7}")
    for spec in specs:
        runs = _load(spec)
        for long_, label in ((True, "3+"), (False, "1-2")):
            rs = [r for cid, r in runs.items() if (len(cases[cid]["turns"]) >= 3) == long_]
            if not rs:
                continue
            sc = [scores.get(spec, {}).get(r["case"]) for r in rs]
            sc = [x for x in sc if x]
            ms = [t["wall_ms"] for r in rs for t in r["turns"]]
            avg = lambda k: f"{statistics.mean(x[k] for x in sc):.2f}" if sc else "-"
            print(f"{spec:44} {label:6} {len(rs):>3} "
                  f"{sum(r['checks']['intent_ok'] for r in rs):>5}/{len(rs):<3} "
                  f"{sum(r['checks']['action_ok'] for r in rs):>5}/{len(rs):<3} {avg('overall'):>7} {avg('rules'):>5} "
                  f"{sum(r['checks']['long_replies'] for r in rs):>7} {sum(r['checks']['fallbacks'] for r in rs):>6} "
                  f"{statistics.median(ms):>7.0f}")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "judge", "report", "table"])
    ap.add_argument("--only", help="comma-separated case ids")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--judged", help="table: judged files to take scores from, comma-separated")
    ap.add_argument("--pair", help="judge: two runs '<brain>@<playbook>,<brain>@<playbook>'")
    ap.add_argument("--brain", default="session:haiku", help="session:haiku (Claude CLI) or groq:<model>")
    ap.add_argument("--playbooks", default="dec12,dec15", help="which playbooks to run, e.g. fixed or dec15,fixed")
    a = ap.parse_args()
    global BRAIN
    BRAIN = a.brain
    if a.cmd == "run":
        cmd_run(a.only.split(",") if a.only else None, a.playbooks.split(","))
    elif a.cmd == "table":
        cmd_table(a.pair.split(","), a.judged.split(",") if a.judged else [])
    elif a.cmd == "judge":
        cmd_judge(a.workers, *(a.pair.split(",") if a.pair else []))
    else:
        cmd_report()


if __name__ == "__main__":
    main()
