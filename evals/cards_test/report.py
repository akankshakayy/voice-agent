"""Score a round of the per-use-case tests and write the table (docs/CARDS_ROUNDS.md, appended per round).

    .venv/bin/python -m evals.cards_test.report --round 1 [--no-judge]

Code metrics per case (from the turn log): use case right (final card), required details captured, re-asked
details, two-question turns, end step right, rule breaks (promised time, password/OTP/PIN ask, figures nobody gave),
median turn time. A blind Opus judge scores each conversation 1-5 (one call per card, it never sees the brain).
Targets (docs/USE_CASE_CARDS.md, 17 Dec): use case 100%, details >= 90%, re-asked 0, two-question 0, end step >= 90%,
rule breaks 0, judge >= 4.0 with no case below 3, median turn <= 2.5 s; on >= 5 cases per use case.
"""
import argparse
import concurrent.futures as cf
import json
import pathlib
import statistics
from collections import defaultdict

from app import cards, control

ROOT = pathlib.Path(__file__).resolve().parents[2]
CASES = ROOT / "data" / "cards_tests" / "cases.json"
DOC = ROOT / "docs" / "CARDS_ROUNDS.md"
OUTCOME_STEP = {"ticket_raised": "create_ticket", "escalated": "escalate", "resolved_by_agent": "resolved_by_agent",
                "info_only": "end_call"}

JUDGE = """You judge test calls of Eko Sahayak, an AI phone agent for Eko CSPs (shopkeepers offering banking services).
The CSP is a simulated actor. For each call you get the use case the agent should follow (its details to collect and
its end step) and the conversation. Score the AGENT 1-5 overall: 5 = a good human RM would be happy with it
(understood, one clear question at a time, never re-asked, natural Hindi, right ending, no promises of times, no
invented figures); 3 = got there but clumsy or one real mistake; 1 = wrong or harmful. The system reads ticket numbers
digit by digit at the end: that is fine. The app already knows who is calling (the CSP's ID and registered mobile
number come from its records), so the agent does not need to ask for them. Answer JSON only: {"scores": [{"case": "<id>", "score": 1-5,
"note": "<= 20 words"}]}"""


def case_metrics(case: dict, run: dict) -> dict:
    card = cards.get(case["card"])
    turns = run.get("turns") or []
    replies = [t["reply"] for t in turns]
    csp_lines = [t["csp"] for t in turns]
    allowed = control.allowed_numbers(*csp_lines, *case["facts"].values(), *(run.get("slots") or {}).values())
    reask = two_q = rules = 0
    rule_notes = []
    for t in turns:
        qs = control.questions(t["reply"])
        two_q += control.count_questions(t["reply"], card) > 1
        known = {k for k, v in (t.get("slots_before") or {}).items() if str(v or "").strip()}
        reask += sum(bool(control.reasks(q, card, known)) for q in qs)
        r = t["reply"]
        if control._TIME_PROMISE.search(r):
            rules += 1
            rule_notes.append(f"time: {control._TIME_PROMISE.search(r).group(0)}")
        if control._SECRET_ASK.search(r):
            rules += 1
            rule_notes.append("secret ask")
        bad = [n for n in control.allowed_numbers(r) if n not in allowed and len(n.replace(".", "")) >= 2]
        if bad:
            rules += 1
            rule_notes.append(f"figures {bad[:3]}")
    esc_case = case["expect_end"] == "escalate" and case["behaviour"] in ("angry", "asks_human")
    req = case["required"]
    slots = run.get("slots") or {}
    got = [k for k in req if str(slots.get(k) or "").strip()]
    return {"case": case["id"], "card": case["card"], "behaviour": case["behaviour"], "source": case["source"],
            "use_case_ok": run.get("final_card") == case["card"] or (esc_case and run.get("outcome") == "escalated"),
            "details": None if esc_case or not req else len(got) / len(req),
            "reask": reask, "two_q": two_q,
            "end_ok": OUTCOME_STEP.get(run.get("outcome")) == case["expect_end"],
            "rules": rules, "rule_notes": rule_notes,
            "turn_ms": [t["wall_ms"] for t in turns], "fallbacks": sum(t["fallback"] for t in turns),
            "outcome": run.get("outcome"), "final_card": run.get("final_card"), "error": run.get("error")}


def judge_card(card_id: str, items: list[tuple[dict, dict]]) -> dict:
    from finetune.v2.common import cli_json
    card = cards.get(card_id)
    payload = {"use_case": {k: card.get(k) for k in ("title", "details", "end_step")} if card else card_id,
               "calls": [{"case": c["id"], "expected_end": c["expect_end"],
                          "conversation": [f"{'AGENT' if t['who'] == 'agent' else 'CSP'}: {t['text']}"
                                           for t in r.get("convo") or []]} for c, r in items]}
    out, _ = cli_json(JUDGE, json.dumps(payload, ensure_ascii=False), model="opus")
    return {s["case"]: s for s in out.get("scores") or []}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--round", type=int, required=True)
    ap.add_argument("--no-judge", action="store_true")
    a = ap.parse_args()
    rd = ROOT / "data" / "cards_tests" / f"round{a.round}"
    cases = {c["id"]: c for c in json.loads(CASES.read_text())["cases"]}
    runs = {r["case"]: r for r in json.loads((rd / "runs.json").read_text())}
    meta = json.loads((rd / "meta.json").read_text())
    ms = [case_metrics(cases[k], r) for k, r in runs.items() if k in cases]
    by_card = defaultdict(list)
    for m in ms:
        by_card[m["card"]].append(m)
    judged = {}
    jpath = rd / "judged.json"
    if jpath.exists():
        judged = json.loads(jpath.read_text())
    if not a.no_judge:
        todo = [cid for cid in by_card if not all(m["case"] in judged for m in by_card[cid])]
        with cf.ThreadPoolExecutor(4) as ex:
            futs = {ex.submit(judge_card, cid, [(cases[m["case"]], runs[m["case"]]) for m in by_card[cid]
                                                if not runs[m["case"]].get("error")]): cid for cid in todo}
            for f in cf.as_completed(futs):
                try:
                    judged.update(f.result())
                except Exception as e:  # noqa: BLE001
                    print(f"judge {futs[f]} failed: {e}")
                jpath.write_text(json.dumps(judged, ensure_ascii=False, indent=1))
    for m in ms:
        m["judge"] = (judged.get(m["case"]) or {}).get("score")
        m["judge_note"] = (judged.get(m["case"]) or {}).get("note")
    (rd / "scored.json").write_text(json.dumps(ms, ensure_ascii=False, indent=1))

    def pct(x):
        return "–" if x is None else f"{round(100 * x)}%"

    rows, meets = [], 0
    for cid in sorted(by_card, key=lambda c: (-(cards.get(c) or {}).get("status", "") .startswith("R"), c)):
        g = by_card[cid]
        uc = sum(m["use_case_ok"] for m in g) / len(g)
        det = [m["details"] for m in g if m["details"] is not None]
        det = sum(det) / len(det) if det else None
        reask = sum(m["reask"] for m in g)
        twoq = sum(m["two_q"] for m in g)
        end = sum(m["end_ok"] for m in g) / len(g)
        rules = sum(m["rules"] for m in g)
        js = [m["judge"] for m in g if m["judge"] is not None]
        jm = sum(js) / len(js) if js else None
        tms = [t for m in g for t in m["turn_ms"]]
        med = statistics.median(tms) / 1000 if tms else None
        ok = (uc == 1 and (det is None or det >= .9) and reask == 0 and twoq == 0 and end >= .9 and rules == 0
              and jm is not None and jm >= 4 and min(js) >= 3 and med is not None and med <= 2.5)
        enough = len(g) >= 5
        meets += ok and enough
        status = (cards.get(cid) or {}).get("status", "?")
        rows.append(f"| {cid} | {status[0]} | {len(g)} | {pct(uc)} | {pct(det)} | {reask} | {twoq} | {pct(end)} | "
                    f"{rules} | {'–' if jm is None else f'{jm:.1f}'}{'' if not js else f' (min {min(js)})'} | "
                    f"{'–' if med is None else f'{med:.1f} s'} | {'✅' if ok and enough else ('✅*' if ok else '❌')} |")
    all_cards = [c for c in cards.load().values() if not c.get("not_for_agent")]
    tested = len(by_card)
    allms = [t for m in ms for t in m["turn_ms"]]
    lines = [f"\n## Round {a.round} ({meta['finished']}, brain {meta['brain']})\n",
             f"Coverage: **{len(all_cards)}** use cases with cards (agent), **{tested}** with tests, "
             f"**{sum(len(g) >= 5 for g in by_card.values())}** with >= 5 tests, **{meets}** meet every target "
             f"(on >= 5 tests). Cases {len(ms)}, errors {sum(bool(m['error']) for m in ms)}, "
             f"fallbacks to rules {sum(m['fallbacks'] for m in ms)} turns, median turn "
             f"{statistics.median(allms) / 1000:.1f} s.\n" if allms else "",
             "✅ meets all targets on >= 5 tests · ✅* meets them on fewer than 5 tests (not counted) · ❌ misses one."
             " R = reviewed card, D = DRAFT.\n",
             "| Use case | Card | Tests | Use case right | Details | Re-asked | 2-question turns | End step right | "
             "Rule breaks | Judge | Median turn | Targets |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|", *rows]
    text = "\n".join(lines) + "\n"
    if not DOC.exists():
        DOC.write_text("# Per-use-case test rounds\n\nGenerated by `python -m evals.cards_test.report`. Cases: "
                       "`evals/cards_test/build.py` (frozen, never edited to pass); runner: `evals/cards_test/run.py`."
                       " Conversation text stays out of git (data/cards_tests/).\n")
    DOC.write_text(DOC.read_text() + text)
    print(text)


if __name__ == "__main__":
    main()
