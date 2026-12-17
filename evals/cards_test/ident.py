"""Whole-tree identification test: the real CSP's first words (TEST-split calls where the CSP raised the topic), one
agent turn each; did the agent pick the right card out of all of them?

    EKO_DB_PATH=<scratch copy> .venv/bin/python -m evals.cards_test.ident --round 1 [--brain claude-code:haiku]
"""
import argparse
import json
import pathlib
import statistics
import threading
import time
from collections import Counter

from dotenv import load_dotenv

load_dotenv()
from app import agent, cards, db  # noqa: E402
from finetune.build_cards import nodes  # noqa: E402
from finetune.cards_gen import _instance_text  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]
SPLIT = ROOT / "data" / "finetune" / "v2" / "split.json"


def items():
    split = json.loads(SPLIT.read_text())
    test_calls = {int(k) for k, v in split["assign"].items() if v == "test"}
    out = []
    for nid, n in nodes().items():
        card = cards.for_node(nid)
        if not card or (cards.get(card) or {}).get("not_for_agent"):
            continue
        for iid in n["instances"]:
            if int(iid.split(".")[0]) not in test_calls:
                continue
            x = _instance_text(iid)
            if not x or (x.get("opened_by") or "").lower() != "csp" or not x["turns"] or len(x["turns"][0]["csp"]) < 12:
                continue
            out.append({"instance": iid, "node": nid, "card": card, "opening": x["turns"][0]["csp"]})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--round", type=int, required=True)
    ap.add_argument("--brain", default="claude-code:haiku")
    a = ap.parse_args()
    out = ROOT / "data" / "cards_tests" / f"round{a.round}" / "ident.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = json.loads(out.read_text()) if out.exists() else []
    done = {r["instance"] for r in rows}
    csp = db.q("SELECT id FROM csps WHERE csp_code='TST01004'", one=True)
    for it in items():
        if it["instance"] in done:
            continue
        r = agent.start_call("inbound", purpose="support", lang="hi", csp_id=csp["id"], brain=a.brain)
        for t in [t for t in threading.enumerate() if t.name == f"prewarm-{r['call_id']}"]:
            t.join(timeout=30)
        t0 = time.perf_counter()
        res = agent.handle_turn(r["call_id"], it["opening"])
        got = db.q("SELECT card_id FROM calls WHERE id=?", (r["call_id"],), one=True)["card_id"]
        if not res.get("ended"):
            agent.hangup(r["call_id"])
        rows.append({**it, "got": got, "ok": got == it["card"], "ms": round((time.perf_counter() - t0) * 1000),
                     "reply": res["reply"]})
        out.write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    ok = sum(r["ok"] for r in rows)
    none = sum(r["got"] in (None, "off_tree") for r in rows)
    print(f"identification: {ok}/{len(rows)} right ({round(100 * ok / max(1, len(rows)))}%), {none} with no card after "
          f"turn 1; median {statistics.median([r['ms'] for r in rows]) / 1000:.1f} s")
    print("most common confusions:", Counter((r["card"], r["got"]) for r in rows if not r["ok"]).most_common(8))


if __name__ == "__main__":
    main()
