"""Inbound use-case recognition, the fair test: outbound calls do not need it (the app knows why it called), so only
calls the CSP starts are tested.

Cases (frozen in data/cards_tests/inbound_ident_cases.json; real call text, not in git):
- real: the CSP's first words from every TEST-split call where the CSP raised the topic (the identification set);
- scripted: for every card that RMs usually raise (outbound or mixed direction: slab, documents, ...), 3 inbound
  openings a CSP would say when calling about it themselves (plain, vague, with chit-chat), one Opus pass per card.

Each case is a call of up to 2 CSP turns on the live agent code (scratch database): the opening, then, unless the
call ended, a simulated CSP (Claude CLI, Haiku) answers the agent's reply knowing only its own situation. Right =
the call's card after turn 2 (or at the end) is the expected one. Target: >= 90%.

    .venv/bin/python -m evals.cards_test.inbound_ident build
    .venv/bin/python -m evals.cards_test.inbound_ident run --round 4 [--workers 3]
    .venv/bin/python -m evals.cards_test.inbound_ident report --round 4
"""
import argparse
import collections
import concurrent.futures as cf
import json
import os
import pathlib
import shutil
import statistics
import subprocess
import sys
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
CASES = ROOT / "data" / "cards_tests" / "inbound_ident_cases.json"
# Held-out set (18 Dec review): never tuned on. Its runs print no case lines and its report gives totals only (no
# misses, no confusion table), so nobody fixes cards from its mistakes. The 90% target counts on this set.
HELDOUT = ROOT / "data" / "cards_tests" / "inbound_heldout_cases.json"


def _cases_file(which: str) -> pathlib.Path:
    return HELDOUT if which == "heldout" else CASES


def _prefix(which: str) -> str:
    return "heldout" if which == "heldout" else "inbound"

SCRIPT_SYSTEM = """You write test openings for Eko Sahayak, an AI phone agent that answers calls from CSPs
(shopkeepers offering Eko banking services in small Indian towns). The use case below is usually raised by the RM
on an outbound call; here the CSP CALLS IN about it on their own. Write 3 openings, the CSP's first words on the call,
in spoken Hinglish (Hindi in Devanagari, banking words in English letters), no names or real numbers:
1. plain: says clearly what they want;
2. vague: only hints at it, the way people really start ("sir woh slab wala kya hua?");
3. chatty: a greeting or a side remark first, then the topic.
Also write "situation": one English sentence on what this CSP wants, for an actor who will answer follow-up questions.
Answer JSON only: {"openings":[{"style":"plain","text":"..."},{"style":"vague","text":"..."},{"style":"chatty",
"text":"..."}],"situation":"..."}"""

CSP_SYSTEM = """You play a CSP (an Eko shopkeeper) who called Eko's AI assistant. Stay in character: short spoken
Hinglish, Hindi in Devanagari, banking words in English letters, one or two sentences. Your situation is below.
Answer the assistant's question from your situation; if it asks which of two things, pick the one that is your
situation. Do not volunteer anything else. Reply with only your next words."""


def build(force: bool = False):
    if CASES.exists() and not force:
        raise SystemExit(f"{CASES} exists (frozen); --force to rebuild")
    from app import cards
    from finetune.build_cards import nodes
    from finetune.v2.common import cli_json
    from .ident import items
    real = [{"id": f"R{it['instance']}", "source": "real", "card": it["card"], "opening": it["opening"],
             "situation": _situation(it["instance"])} for it in items()]
    out_cards = sorted({cards.for_node(k) for k, n in nodes().items() if n["direction"] in ("outbound", "mixed")
                        and cards.for_node(k) and not (cards.get(cards.for_node(k)) or {}).get("not_for_agent")})

    def one(cid):
        c = cards.get(cid)
        res, _ = cli_json(SCRIPT_SYSTEM, json.dumps({k: c.get(k) for k in ("title", "summary", "csp_says", "details")},
                                                    ensure_ascii=False), model="opus")
        return [{"id": f"S{cid}#{o['style']}", "source": "scripted", "style": o["style"], "card": cid,
                 "opening": o["text"], "situation": res.get("situation") or c.get("summary") or c.get("title")}
                for o in res.get("openings") or []]

    scripted = []
    with cf.ThreadPoolExecutor(4) as ex:
        for rows in ex.map(one, out_cards):
            scripted += rows
    CASES.parent.mkdir(parents=True, exist_ok=True)
    CASES.write_text(json.dumps({"built": time.strftime("%Y-%m-%d %H:%M"), "cases": real + scripted},
                                ensure_ascii=False, indent=1))
    print(f"{len(real)} real + {len(scripted)} scripted ({len(out_cards)} RM-raised cards)")


def build_heldout(force: bool = False):
    """Real CSP-raised topics NOT in the main set: test-split calls whose first CSP words were too short for the main
    set (the first CSP turn of >= 12 characters is used instead) and validation-split calls. Printed as counts only."""
    if HELDOUT.exists() and not force:
        raise SystemExit(f"{HELDOUT} exists (frozen); --force to rebuild")
    from app import cards
    from finetune.build_cards import nodes
    from finetune.cards_gen import _instance_text
    from .ident import SPLIT
    split = json.loads(SPLIT.read_text())["assign"]
    used = {c["id"] for c in json.loads(CASES.read_text())["cases"]}
    out = []
    for nid, n in nodes().items():
        card = cards.for_node(nid)
        if not card or (cards.get(card) or {}).get("not_for_agent"):
            continue
        for iid in n["instances"]:
            if split.get(iid.split(".")[0]) not in ("test", "validation") or f"R{iid}" in used:
                continue
            x = _instance_text(iid) or {}
            if (x.get("opened_by") or "").lower() != "csp":
                continue
            opening = next((t["csp"] for t in x.get("turns") or [] if len(t.get("csp") or "") >= 12), None)
            if opening:
                out.append({"id": f"H{iid}", "source": "real", "card": card, "opening": opening,
                            "situation": _situation(iid)})
    HELDOUT.write_text(json.dumps({"built": time.strftime("%Y-%m-%d %H:%M"), "cases": out}, ensure_ascii=False, indent=1))
    print(f"held-out: {len(out)} real cases frozen (contents not shown)")


def _situation(iid: str) -> str:
    from finetune.cards_gen import _instance_text
    x = _instance_text(iid) or {}
    return x.get("summary") or ""


def csp_reply(case: dict, agent_said: str) -> str:
    from .run import _cli_text
    prompt = (f"Your situation: {case['situation']}\nYou opened with: {case['opening']}\n\nAssistant: {agent_said}\n\n"
              "Your next words:")
    return _cli_text(CSP_SYSTEM, prompt).splitlines()[0].strip().strip('"')


def run_case(case: dict, brain: str) -> dict:
    from app import agent, db
    csp = db.q("SELECT id FROM csps WHERE csp_code='TST01004'", one=True)
    db.x("UPDATE tickets SET status='closed' WHERE csp_id=? AND status IN ('open','in_progress')", (csp["id"],))
    r = agent.start_call("inbound", purpose="support", lang="hi", csp_id=csp["id"], brain=brain)
    cid = r["call_id"]
    for t in [t for t in threading.enumerate() if t.name == f"prewarm-{cid}"]:
        t.join(timeout=30)
    out = {"id": case["id"], "card": case["card"], "source": case["source"], "turns": []}
    text = case["opening"]
    for k in range(2):
        t0 = time.perf_counter()
        res = agent.handle_turn(cid, text)
        got = db.q("SELECT card_id FROM calls WHERE id=?", (cid,), one=True)["card_id"]
        out["turns"].append({"csp": text, "reply": res["reply"], "card": got, "ms": round((time.perf_counter() - t0) * 1000),
                             "control": (res.get("turn") or {}).get("control")})
        if res.get("ended") or k == 1:
            break
        text = csp_reply(case, res["reply"])
    if not res.get("ended"):
        agent.hangup(cid)
    out["card_t1"] = out["turns"][0]["card"]
    out["card_t2"] = out["turns"][-1]["card"]
    out["clarified"] = out["card_t1"] in (None, "off_tree") and len(out["turns"]) > 1
    return out


def worker(k: int, n: int, rd: pathlib.Path, brain: str, which: str = "main"):
    from dotenv import load_dotenv
    load_dotenv()
    cases = json.loads(_cases_file(which).read_text())["cases"][k::n]
    out = rd / f"{_prefix(which)}_{k}.json"
    rows = json.loads(out.read_text()) if out.exists() else []
    done = {r["id"] for r in rows}
    for c in cases:
        if c["id"] in done:
            continue
        try:
            rows.append(run_case(c, brain))
        except Exception as e:  # noqa: BLE001 - recorded, the run goes on
            rows.append({"id": c["id"], "card": c["card"], "source": c["source"], "error": f"{type(e).__name__}: {e}"[:200]})
        out.write_text(json.dumps(rows, ensure_ascii=False, indent=1))
        if which == "heldout":
            print(f"[{k}] held-out case {len(rows)}/{len(cases)} done", flush=True)
        else:
            print(f"[{k}] {c['id']} -> {rows[-1].get('card_t2')} (want {c['card']})", flush=True)


def run(rnd: int, brain: str, workers: int, which: str = "main"):
    rd = ROOT / "data" / "cards_tests" / f"round{rnd}"
    rd.mkdir(parents=True, exist_ok=True)
    pre = _prefix(which)
    procs = []
    for k in range(workers):
        dbp = rd / f"scratch_{pre}_{k}.db"
        if not dbp.exists():
            shutil.copy(ROOT / "data" / "eko_agent.db", dbp)
        env = {**os.environ, "EKO_DB_PATH": str(dbp), "PYTHONPATH": str(ROOT), "CALL_NOTES_LLM": "0", "TTS_WARM": "0"}
        procs.append(subprocess.Popen([sys.executable, "-m", "evals.cards_test.inbound_ident", "worker", "--round",
                                       str(rnd), "--brain", brain, "--workers", str(workers), "--worker", str(k), "--set", which],
                                      env=env, cwd=ROOT))
    for p in procs:
        p.wait()
    rows = []
    for f in sorted(rd.glob(f"{pre}_[0-9]*.json")):
        rows += json.loads(f.read_text())
    (rd / f"{pre}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    from harness.versions import version
    (rd / f"{pre}_meta.json").write_text(json.dumps({"round": rnd, "brain": brain, "cases": len(rows), "set": which,
                                                      "finished": time.strftime("%Y-%m-%d %H:%M"),
                                                      "versions": {"voice_agent": version("voice_agent")}}, indent=1))
    print(report(rnd, which))


def report(rnd: int, which: str = "main") -> str:
    rd = ROOT / "data" / "cards_tests" / f"round{rnd}"
    rows = [r for r in json.loads((rd / f"{_prefix(which)}.json").read_text())]
    if which == "heldout":
        return report_totals(rows)
    ok_rows = [r for r in rows if not r.get("error")]

    def line(name, rs):
        n = len(rs) or 1
        t1 = sum(r["card_t1"] == r["card"] for r in rs)
        t2 = sum(r["card_t2"] == r["card"] for r in rs)
        cl = sum(r["clarified"] for r in rs)
        wrong = sum(r["card_t2"] not in (None, "off_tree", r["card"]) for r in rs)
        none = sum(r["card_t2"] in (None, "off_tree") for r in rs)
        return (f"| {name} | {len(rs)} | {t1} ({100 * t1 / n:.0f}%) | **{t2} ({100 * t2 / n:.0f}%)** | {cl} | "
                f"{wrong} | {none} |")

    ms = [t["ms"] for r in ok_rows for t in r["turns"]]
    first = lambda r: r["id"].startswith("R") and r["id"].endswith(".0")
    out = ["| Cases | n | Right card after turn 1 | Right card by turn 2 | Asked a clarifying question | Wrong card | "
           "No card |", "|---|---|---|---|---|---|---|",
           line("Real CSP-started, first topic of the call (the call's opening)", [r for r in ok_rows if first(r)]),
           line("Real CSP-raised, later topic in the call (mid-call words)",
                [r for r in ok_rows if r["source"] == "real" and not first(r)]),
           line("Scripted inbound openings for RM-raised topics", [r for r in ok_rows if r["source"] == "scripted"]),
           line("Openings (first topic + scripted)", [r for r in ok_rows if first(r) or r["source"] == "scripted"]),
           line("All", ok_rows), "",
           f"Errors {len(rows) - len(ok_rows)}; median turn {statistics.median(ms) / 1000:.1f} s." if ms else ""]
    conf = collections.Counter((r["card"], r["card_t2"]) for r in ok_rows if r["card_t2"] != r["card"])
    if conf:
        out += ["", "Most common misses (expected -> got): " + "; ".join(f"{a} -> {b} ({n})" for (a, b), n in
                                                                          conf.most_common(10))]
    return "\n".join(out)


def report_totals(rows: list) -> str:
    """Held-out: totals only, never which cases or cards were missed."""
    ok = [r for r in rows if not r.get("error")]
    n = len(ok) or 1
    t1 = sum(r["card_t1"] == r["card"] for r in ok)
    t2 = sum(r["card_t2"] == r["card"] for r in ok)
    none = sum(r["card_t2"] in (None, "off_tree") for r in ok)
    return (f"| Held-out (real, never tuned on) | {len(ok)} | {t1} ({100 * t1 / n:.0f}%) | **{t2} ({100 * t2 / n:.0f}%)** "
            f"| wrong card {len(ok) - t2 - none}, no card {none} | errors {len(rows) - len(ok)} |")


def confusion(rnd: int) -> str:
    """Every wrong or undecided case after turn 2, grouped by the pair of cards that got confused (either direction),
    with what the agent asked when it picked no card."""
    rd = ROOT / "data" / "cards_tests" / f"round{rnd}"
    rows = [r for r in json.loads((rd / "inbound.json").read_text()) if not r.get("error") and r["card_t2"] != r["card"]]
    pairs = collections.defaultdict(list)
    for r in rows:
        got = r["card_t2"] if r["card_t2"] not in (None, "off_tree") else "(no card)"
        pairs[tuple(sorted((r["card"], got))) if got != "(no card)" else (r["card"], got)].append(r)
    out = [f"Round {rnd}: {len(rows)} wrong or undecided cases by turn 2", "",
           "| Pair (right / picked, either way) | n | Cases: right -> picked (turn 1 -> turn 2) |", "|---|---|---|"]
    for pair, rs in sorted(pairs.items(), key=lambda x: -len(x[1])):
        cases = "; ".join(f"{r['id']}: {r['card']} -> {r['card_t2'] or 'none'} ({r['card_t1'] or 'none'} -> "
                          f"{r['card_t2'] or 'none'})" for r in rs)
        out.append(f"| {pair[0]} / {pair[1]} | {len(rs)} | {cases} |")
    out += ["", "No card by turn 2, what the agent said last:"]
    out += [f"- {r['id']} (want {r['card']}): CSP \"{r['turns'][-1]['csp'][:90]}\" -> agent \"{r['turns'][-1]['reply'][:110]}\""
            for r in rows if r["card_t2"] in (None, "off_tree")]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["build", "build-heldout", "run", "worker", "report", "confusion"])
    ap.add_argument("--round", type=int)
    ap.add_argument("--brain", default="claude-code:haiku")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--worker", type=int)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--set", choices=["main", "heldout"], default="main")
    a = ap.parse_args()
    if a.cmd == "build":
        build(a.force)
    elif a.cmd == "build-heldout":
        build_heldout(a.force)
    elif a.cmd == "run":
        run(a.round, a.brain, a.workers, a.set)
    elif a.cmd == "worker":
        worker(a.worker, a.workers, ROOT / "data" / "cards_tests" / f"round{a.round}", a.brain, a.set)
    elif a.cmd == "confusion":
        print(confusion(a.round))
    else:
        print(report(a.round, a.set))


if __name__ == "__main__":
    main()
