"""Per-use-case test cases for the card-driven agent (docs/CARDS_TEST.md). Built once, frozen, never edited to pass.

    .venv/bin/python -m evals.cards_test.build            # writes data/cards_tests/cases.json (real call text: not in git)

Per card (not_for_agent cards excluded): real cases from TEST-split calls only (data/finetune/v2/split.json), 3 for a
frequent card (>= 15 calls), else 1 when it has a test call; scripted variants make it up to 5 (frequent) or 2.
Each case has a fact sheet (the details the simulated CSP knows) and a behaviour. One Opus pass per card writes them
from the card and the masked real calls; values the call never said are marked invented.
"""
import argparse
import concurrent.futures as cf
import json
import pathlib
import random

from finetune.build_cards import nodes
from finetune.cards_gen import _instance_text
from finetune.v2.common import cli_json

ROOT = pathlib.Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "cards_tests" / "cases.json"
SPLIT = ROOT / "data" / "finetune" / "v2" / "split.json"
FREQUENT = 15
BEHAVIOURS = {
    "plain": "answers each question simply",
    "vague_opening": "opens vaguely ('ek problem hai', 'paisa nahi aaya'), gives the topic only when asked",
    "all_at_once": "gives most details in the first message",
    "wrong_order": "answers the question asked but adds a different detail than asked first",
    "dont_know": "does not know one detail (marked unknown in facts) and says so",
    "angry": "is angry from the start and insists on talking to the RM",
    "asks_human": "is calm but asks to talk to a person / the RM after the first answer",
}
ESCALATE_BEHAVIOURS = {"angry", "asks_human"}

SYSTEM = """You write test cases for Eko Sahayak, an AI phone agent that handles CSP (Eko shopkeeper) calls by following
a "use-case card": it asks the card's details one by one, then takes the card's end step. A simulated CSP will play
each case using only the case's fact sheet.

You get the card and some real calls of this use case (masked). Write the requested cases. For a case based on a real
call ("source": "real:<instance>"), the opening and facts must come from that call: the CSP raising this topic in
their own words (Hinglish / Hindi in Devanagari, as CSPs speak; no names, phone or account numbers). If the RM raised
the topic in the real call, write how the CSP would raise it calling in. Facts: a value for EVERY card detail key; a
value the call never said is plausible and listed in "invented". For "dont_know" mark exactly one required detail's
value as "unknown". Scripted cases ("source": "scripted") are new, realistic situations of the same use case with
different wording and values.

Answer with JSON only: {"cases": [{"source": "...", "behaviour": "...", "opening": "the CSP's first words",
"facts": {"<detail key>": "value"}, "invented": ["<keys>"], "extra": "one sentence of situation for the CSP actor"}]}"""


def card_list():
    from app import cards
    return [c for c in cards.load().values() if not c.get("not_for_agent")]


def plan(card, ns, split, rng):
    node_ids = card.get("nodes") or [card["id"]]
    calls = sum((ns.get(n) or {}).get("calls", 0) for n in node_ids)
    test_calls = {c for n in node_ids for c in (split["cards"].get(n) or {}).get("test", [])}
    insts = sorted({i for n in node_ids for i in (ns.get(n) or {}).get("instances", [])
                    if int(i.split(".")[0]) in test_calls})
    frequent = calls >= FREQUENT
    n_real = min(3 if frequent else 1, len(insts))
    total = 5 if frequent else 2
    real = rng.sample(insts, n_real)
    behaviours = ["plain", "vague_opening", "all_at_once", "dont_know", "asks_human"] if frequent else ["plain", "all_at_once"]
    rng.shuffle(behaviours)
    want = [{"source": f"real:{i}", "behaviour": behaviours[k]} for k, i in enumerate(real)]
    want += [{"source": "scripted", "behaviour": behaviours[k]} for k in range(n_real, total)]
    return calls, real, want


def build_card(card, ns, split, seed):
    rng = random.Random(f"{seed}:{card['id']}")
    calls, real, want = plan(card, ns, split, rng)
    payload = {"card": {k: card.get(k) for k in ("id", "title", "summary", "csp_says", "details", "end_step")},
               "real_calls": [x for i in real if (x := _instance_text(i))],
               "write_these_cases": [{**w, "behaviour_means": BEHAVIOURS[w["behaviour"]]} for w in want]}
    out, model = cli_json(SYSTEM, json.dumps(payload, ensure_ascii=False), model="opus")
    cases = []
    keys = [d["key"] for d in card.get("details") or []]
    for k, (w, c) in enumerate(zip(want, out.get("cases") or [])):
        facts = {key: str((c.get("facts") or {}).get(key) or "unknown") for key in keys}
        cases.append({"id": f"{card['id']}#{k + 1}", "card": card["id"], "card_status": card.get("status"),
                      "card_calls": calls, "source": w["source"], "behaviour": w["behaviour"],
                      "opening": c.get("opening", ""), "facts": facts, "invented": c.get("invented") or [],
                      "extra": c.get("extra", ""),
                      "expect_end": "escalate" if w["behaviour"] in ESCALATE_BEHAVIOURS else card.get("end_step"),
                      "required": [d["key"] for d in card.get("details") or [] if d.get("required")],
                      "_model": model})
    if len(cases) != len(want):
        raise ValueError(f"{card['id']}: {len(cases)} cases for {len(want)} asked")
    return cases


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="rebuild cards already built (cases are frozen otherwise)")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    split = json.loads(SPLIT.read_text())
    ns = nodes()
    done = json.loads(OUT.read_text()) if OUT.exists() else {"seed": 20261217, "cases": []}
    have = {c["card"] for c in done["cases"]}
    todo = [c for c in card_list() if a.force or c["id"] not in have]
    with cf.ThreadPoolExecutor(a.workers) as ex:
        futs = {ex.submit(build_card, c, ns, split, done["seed"]): c["id"] for c in todo}
        for f in cf.as_completed(futs):
            try:
                cases = f.result()
            except Exception as e:  # noqa: BLE001
                print(f"{futs[f]}: FAILED {type(e).__name__}: {str(e)[:200]}", flush=True)
                continue
            done["cases"] = [c for c in done["cases"] if c["card"] != futs[f]] + cases
            OUT.parent.mkdir(parents=True, exist_ok=True)
            OUT.write_text(json.dumps(done, ensure_ascii=False, indent=1))
            print(f"{futs[f]}: {len(cases)} cases ({sum(c['source'] != 'scripted' for c in cases)} real)", flush=True)
    print(f"total {len(done['cases'])} cases for {len({c['card'] for c in done['cases']})} cards")


if __name__ == "__main__":
    main()
