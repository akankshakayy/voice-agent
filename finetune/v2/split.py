"""Split real calls by call into train / validation / test, once, and freeze it in data/finetune/v2/split.json.

- test: every call in the 46-case real A/B set, plus 20% of each card's remaining real calls (at least 1 when the
  card has 2+ calls). NEVER used for training: no CSP line, opening or wording from a test call seeds a train or
  validation conversation.
- validation: 10% of the rest (at least 1 when a card has 5+ calls left).
- train: the rest.
- Calls with no business content (wrong numbers, broken audio) are split the same way (they seed the wrong-number
  and silence variants).
The split never changes once written (re-run with --force only on purpose: it would invalidate drafted data).
"""
import argparse
import collections
import random
import re

from finetune.build_cards import nodes
from .common import CALLS, REAL_SET, SPLIT, read, write

SEED = 20261217


def build() -> dict:
    cards_n = nodes()
    CARDS = sorted(cards_n)
    by_card = {cid: {int(i.split(".")[0]) for i in n["instances"]} for cid, n in cards_n.items()}
    carded = set().union(*by_card.values())
    noise_calls = set()
    for p in CALLS.glob("*.json"):
        d = read(p)
        if (d.get("not_business") or not d["use_cases"]) and d["id"] not in carded:
            noise_calls.add(d["id"])
    fixed_test = {int(m.group(1)) for c in read(REAL_SET) if (m := re.match(r"R(\d+)", str(c["id"])))}
    rng = random.Random(SEED)
    assign = {}                                  # call id -> split (a call in two cards keeps its first split)
    for c in sorted(fixed_test):
        assign[c] = "test"
    # small cards first, so a call shared by two cards counts toward the scarcer one's test share
    for cid in sorted(CARDS, key=lambda c: (len(by_card[c]), c)):
        rest = sorted(c for c in by_card[cid] if c not in assign)
        rng.shuffle(rest)
        n_test = max(1, round(len(rest) * 0.2)) if len(rest) >= 2 else 0
        for c in rest[:n_test]:
            assign[c] = "test"
        left = rest[n_test:]
        n_val = max(1, round(len(left) * 0.1)) if len(left) >= 5 else 0
        for c in left[:n_val]:
            assign[c] = "validation"
        for c in left[n_val:]:
            assign.setdefault(c, "train")
    noise = sorted(c for c in noise_calls if c not in assign)
    rng.shuffle(noise)
    for k, c in enumerate(noise):
        assign[c] = "test" if k % 5 == 0 else "validation" if k % 10 == 1 else "train"
    cards = {cid: {s: sorted(c for c in by_card[cid] if assign[c] == s) for s in ("train", "validation", "test")}
             for cid in CARDS}
    return {"seed": SEED, "fixed_test_calls": sorted(fixed_test), "assign": {str(k): v for k, v in sorted(assign.items())},
            "cards": cards, "noise_calls": {s: [c for c in noise if assign[c] == s] for s in ("train", "validation", "test")}}


def load() -> dict:
    return read(SPLIT)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    if SPLIT.exists() and not a.force:
        print(f"{SPLIT} exists; frozen. Use --force only on purpose.")
    else:
        write(SPLIT, build())
    s = load()
    print(f"{'card':60} train val test (real calls)")
    for cid, v in sorted(s["cards"].items(), key=lambda x: -sum(map(len, x[1].values()))):
        print(f"{cid:60} {len(v['train']):5} {len(v['validation']):3} {len(v['test']):4}")
    print("no-business calls:", {k: len(v) for k, v in s["noise_calls"].items()}, "| fixed test calls:", len(s["fixed_test_calls"]))


if __name__ == "__main__":
    main()
