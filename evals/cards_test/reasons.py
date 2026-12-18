"""Why the judge scored a case low: each case below 3 gets its causes from a fixed list (an Opus pass over the
conversation, the card and the judge's note), counted per cause with 3 examples each.

    .venv/bin/python -m evals.cards_test.reasons --round 3            # -> data/cards_tests/round3/reasons.json
    .venv/bin/python -m evals.cards_test.reasons --compare 3 4        # markdown table, before vs after

Examples quote the judge's note (no CSP call text), so the table can go in git.
"""
import argparse
import collections
import concurrent.futures as cf
import json
import pathlib

from app import cards

ROOT = pathlib.Path(__file__).resolve().parents[2]
CASES = ROOT / "data" / "cards_tests" / "cases.json"

CAUSES = {
    "reasks_given_info": "asks for something the CSP already said (often after the CSP gave everything at once)",
    "off_card_question": "asks something the use case does not need",
    "missed_required_detail": "never gets a detail the use case needs before ending",
    "ignores_csp_words": "does not answer or acknowledge a question, request or fact the CSP said",
    "wrong_ending": "wrong end step (ticket when it should close, escalates when it should not, or the reverse)",
    "abrupt_or_dangling_close": "ends without a clear closing / next step, or the call is left hanging",
    "two_questions": "asks two things in one turn",
    "wrong_card": "follows the wrong use case",
    "false_or_invented_statement": "says something untrue (e.g. 'your number is noted' when it is not)",
    "robotic_wording": "stiff, template-like or unnatural Hindi",
    "wrong_tone_or_no_empathy": "cold, pushy or misses the CSP's worry",
    "too_long": "replies too long for a phone call",
    "other": "anything else",
}

SYSTEM = f"""You diagnose why test calls of an AI phone agent (Eko Sahayak, for CSP shopkeepers) were scored low by a
judge. For each case you get the use case card the agent had to follow (details, end step), the conversation, and
the judge's score and note. Pick the causes that really apply, from this list only, the MAIN one first:
{json.dumps(CAUSES, indent=1)}
Answer JSON only: {{"cases":[{{"case":"<id>","causes":["main cause","..."],"evidence":"<= 20 words: which agent turn
shows it"}}]}}"""


def _load(rnd: int):
    rd = ROOT / "data" / "cards_tests" / f"round{rnd}"
    scored = json.loads((rd / "scored.json").read_text())
    runs = {r["case"]: r for r in json.loads((rd / "runs.json").read_text())}
    return rd, scored, runs


def classify(rnd: int, below: float = 3):
    from finetune.v2.common import cli_json
    rd, scored, runs = _load(rnd)
    cases = {c["id"]: c for c in json.loads(CASES.read_text())["cases"]}
    low = [m for m in scored if m.get("judge") is not None and m["judge"] < below]
    out_p = rd / "reasons.json"
    done = json.loads(out_p.read_text()) if out_p.exists() else {}
    todo = [m for m in low if m["case"] not in done]

    def one(batch):
        items = []
        for m in batch:
            card = cards.get(m["card"]) or {}
            items.append({"case": m["case"], "card": {k: card.get(k) for k in ("title", "details", "end_step", "end_note")},
                          "csp_behaviour": cases[m["case"]]["behaviour"], "expected_end": cases[m["case"]]["expect_end"],
                          "outcome": m.get("outcome"), "judge_score": m["judge"], "judge_note": m.get("judge_note"),
                          "conversation": [f"{'AGENT' if t['who'] == 'agent' else 'CSP'}: {t['text']}"
                                           for t in runs[m["case"]].get("convo") or []]})
        res, _ = cli_json(SYSTEM, json.dumps({"cases": items}, ensure_ascii=False), model="opus")
        return res.get("cases") or []

    batches = [todo[i:i + 6] for i in range(0, len(todo), 6)]
    with cf.ThreadPoolExecutor(4) as ex:
        for res in ex.map(one, batches):
            for r in res:
                r["causes"] = [c for c in r.get("causes") or [] if c in CAUSES] or ["other"]
                done[r["case"]] = r
    for m in low:
        if m["case"] in done:
            done[m["case"]].update(judge=m["judge"], note=m.get("judge_note"), card=m["card"])
    out_p.write_text(json.dumps(done, ensure_ascii=False, indent=1))
    return done


def table(rnd: int) -> tuple[collections.Counter, collections.Counter, dict]:
    rd, scored, _ = _load(rnd)
    data = json.loads((rd / "reasons.json").read_text())
    low = {m["case"] for m in scored if m.get("judge") is not None and m["judge"] < 3}
    anyc, main, ex = collections.Counter(), collections.Counter(), collections.defaultdict(list)
    for k, r in data.items():
        if k not in low:
            continue
        main[r["causes"][0]] += 1
        for c in r["causes"]:
            anyc[c] += 1
            if len(ex[c]) < 3:
                ex[c].append(f"{r['card']} ({r['judge']}): {r.get('note') or r.get('evidence')}")
    return anyc, main, ex


def compare(a: int, b: int) -> str:
    ra, ma, ea = table(a)
    rb, mb, _ = table(b)
    _, sa, _ = _load(a)
    _, sb, _ = _load(b)
    mean = lambda s: sum(m["judge"] for m in s if m.get("judge")) / max(1, sum(1 for m in s if m.get("judge")))
    low = lambda s: sum(1 for m in s if m.get("judge") is not None and m["judge"] < 3)
    rows = [f"Judge mean {mean(sa):.2f} -> {mean(sb):.2f}; cases below 3: {low(sa)} -> {low(sb)} (of {len(sa)}).", "",
            f"| Cause (a case can have several) | Round {a}: cases | main cause | Round {b}: cases | main cause |",
            "|---|---|---|---|---|"]
    for c in sorted(CAUSES, key=lambda c: (-ra[c], -rb[c])):
        if ra[c] or rb[c]:
            rows.append(f"| {c.replace('_', ' ')} | {ra[c]} | {ma[c]} | {rb[c]} | {mb[c]} |")
    rows += ["", f"Examples (round {a}, the judge's notes):", ""]
    for c in sorted(ra, key=lambda c: -ra[c]):
        rows.append(f"- **{c.replace('_', ' ')}** ({ra[c]}): " + " · ".join(ea[c]))
    return "\n".join(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--round", type=int)
    ap.add_argument("--compare", type=int, nargs=2)
    a = ap.parse_args()
    if a.round:
        d = classify(a.round)
        anyc, main_, ex = table(a.round)
        print(len(d), "cases")
        for c, n in anyc.most_common():
            print(f"{n:3} (main {main_[c]:2})  {c}")
            for e in ex[c]:
                print("      ", e)
    if a.compare:
        print(compare(*a.compare))


if __name__ == "__main__":
    main()
