"""Run the per-use-case test cases through the live agent code (laptop; scratch database copies).

    .venv/bin/python -m evals.cards_test.run --round 1 [--brain claude-code:haiku] [--workers 3] [--only <card>...]

Each case is a console call: the case's opening, then a simulated CSP (Claude CLI, separate from the agent's brain)
that knows only the case's fact sheet answers the agent until the call ends (max 8 CSP turns). Every agent turn is
logged with its reply, wall time, brain/model, the card and the slots after it. Output:
data/cards_tests/round<N>/runs.json (real call text: not in git). Score with evals.cards_test.report.
"""
import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
CASES = ROOT / "data" / "cards_tests" / "cases.json"
MAX_CSP_TURNS = 8

CSP_SYSTEM = """You play a CSP (an Eko shopkeeper offering banking services in a small Indian town) on a phone call
with Eko's AI assistant. Stay in character. Speak like a real CSP: short, spoken Hinglish, Hindi in Devanagari,
banking words in English letters. Rules:
- Know ONLY the facts below. Answer what the assistant asks, using these facts; do not volunteer the rest unless your
  behaviour says so. A fact marked "unknown": you don't know it, say so.
- Never invent numbers beyond the facts. One or two sentences.
- If the assistant closes the call (says a ticket is raised, thanks you, says goodbye) reply exactly: END
Reply with only your next words (or END)."""


def _cli_text(system: str, prompt: str, model: str = "haiku", timeout: int = 120) -> str:
    from finetune.extract_calls import _cli_env
    from app.llm_engine import _CLI_LEAN
    cmd = ["claude", "-p", "--model", model, "--output-format", "text", "--no-session-persistence",
           "--system-prompt", system, *_CLI_LEAN]
    r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, env=_cli_env(),
                       cwd=tempfile.gettempdir())
    if r.returncode:
        raise RuntimeError(f"CSP actor failed: {r.stderr[:200]}")
    return r.stdout.strip()


def csp_next(case: dict, convo: list[dict]) -> str:
    facts = "\n".join(f"- {k}: {v}" for k, v in case["facts"].items())
    prompt = (f"Your situation: {case.get('extra', '')}\nYour behaviour: {case['behaviour']}\nFacts:\n{facts}\n\n"
              "Conversation so far:\n" + "\n".join(f"{'Assistant' if t['who'] == 'agent' else 'You'}: {t['text']}"
                                                   for t in convo) + "\n\nYour next words:")
    return _cli_text(CSP_SYSTEM, prompt).splitlines()[0].strip().strip('"')


def run_case(case: dict, brain: str) -> dict:
    from app import agent, db
    csp = db.q("SELECT id FROM csps WHERE csp_code='TST01004'", one=True)
    db.x("UPDATE tickets SET status='closed' WHERE csp_id=? AND status IN ('open','in_progress')", (csp["id"],))
    r = agent.start_call("inbound", purpose="support", lang="hi", csp_id=csp["id"], brain=brain)
    cid = r["call_id"]
    for t in [t for t in threading.enumerate() if t.name == f"prewarm-{cid}"]:
        t.join(timeout=30)
    convo, turns = [{"who": "agent", "text": r["reply"]}], []
    text = case["opening"]
    for _ in range(MAX_CSP_TURNS):
        slots_before = dict(agent.public_call(cid)["slots"])
        t0 = time.perf_counter()
        res = agent.handle_turn(cid, text)
        wall = round((time.perf_counter() - t0) * 1000)
        c = db.q("SELECT card_id, control_json, slots_json FROM calls WHERE id=?", (cid,), one=True)
        tu = res.get("turn") or {}
        convo += [{"who": "csp", "text": text}, {"who": "agent", "text": res["reply"]}]
        turns.append({"csp": text, "reply": res["reply"], "wall_ms": wall, "brain_ms": tu.get("brain_ms"),
                      "engine": tu.get("engine"), "model": tu.get("model"), "fallback": bool(tu.get("fallback")),
                      "error": tu.get("error"), "control": tu.get("control"), "card": c["card_id"], "slots_before": slots_before,
                      "slots": {k: v for k, v in json.loads(c["slots_json"] or "{}").items() if not k.startswith("_")},
                      "ended": bool(res.get("ended"))})
        if res.get("ended"):
            break
        text = csp_next(case, convo)
        if text.upper().startswith("END"):
            break
    call = agent.public_call(cid)
    if call["status"] != "ended":
        agent.hangup(cid)
        call = agent.public_call(cid)
    t = db.q("SELECT category, escalated FROM tickets WHERE call_id=? ORDER BY id DESC LIMIT 1", (cid,), one=True)
    return {"case": case["id"], "card": case["card"], "brain": brain, "convo": convo, "turns": turns,
            "outcome": call["outcome"], "final_card": db.q("SELECT card_id FROM calls WHERE id=?", (cid,), one=True)["card_id"],
            "ticket_category": t["category"] if t else None, "slots": call["slots"]}


def worker(k: int, n: int, round_dir: pathlib.Path, brain: str, only: list[str]):
    """One process: its own scratch database, every n-th case."""
    from dotenv import load_dotenv
    load_dotenv()
    cases = [c for c in json.loads(CASES.read_text())["cases"] if not only or c["card"] in only]
    out = round_dir / f"runs_{k}.json"
    rows = json.loads(out.read_text()) if out.exists() else []
    done = {r["case"] for r in rows}
    for i, case in enumerate(cases):
        if i % n != k or case["id"] in done:
            continue
        try:
            row = run_case(case, brain)
        except Exception as e:  # noqa: BLE001 - recorded, the round goes on
            row = {"case": case["id"], "card": case["card"], "brain": brain, "error": f"{type(e).__name__}: {e}"[:300]}
        rows.append(row)
        out.write_text(json.dumps(rows, ensure_ascii=False, indent=1))
        print(f"[{k}] {case['id']} -> {row.get('outcome')} card={row.get('final_card')} "
              f"turns={len(row.get('turns') or [])}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--round", type=int, required=True)
    ap.add_argument("--brain", default="claude-code:haiku")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--only", nargs="*", default=[])
    ap.add_argument("--worker", type=int, default=None)
    a = ap.parse_args()
    round_dir = ROOT / "data" / "cards_tests" / f"round{a.round}"
    round_dir.mkdir(parents=True, exist_ok=True)
    if a.worker is not None:
        return worker(a.worker, a.workers, round_dir, a.brain, a.only)
    procs = []
    for k in range(a.workers):
        dbp = round_dir / f"scratch_{k}.db"
        if not dbp.exists():
            shutil.copy(ROOT / "data" / "eko_agent.db", dbp)
        env = {**os.environ, "EKO_DB_PATH": str(dbp), "PYTHONPATH": str(ROOT), "CALL_NOTES_LLM": "0", "TTS_WARM": "0"}
        procs.append(subprocess.Popen([sys.executable, "-m", "evals.cards_test.run", "--round", str(a.round),
                                       "--brain", a.brain, "--workers", str(a.workers), "--worker", str(k),
                                       "--only", *a.only], env=env, cwd=ROOT))
    for p in procs:
        p.wait()
    rows = []
    for f in sorted(round_dir.glob("runs_*.json")):
        rows += json.loads(f.read_text())
    (round_dir / "runs.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    from harness.versions import version
    meta = {"round": a.round, "brain": a.brain, "cases": len(rows), "finished": time.strftime("%Y-%m-%d %H:%M"),
            "versions": {"voice_agent": version("voice_agent")}}
    (round_dir / "meta.json").write_text(json.dumps(meta, indent=1))
    print(meta)


if __name__ == "__main__":
    main()
