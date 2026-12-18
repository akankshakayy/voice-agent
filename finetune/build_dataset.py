"""Training dataset from the extracted real calls, ready for fine-tuning later.

Per call (cached in data/finetune/dataset/calls/<id>.json), one Claude CLI pass over the numbered transcript and
its extracted use cases returns, for each use case: masked CSP -> RM turn pairs (names -> [NAME]), the opening line,
the details a good RM collects, the right next action, priority and resolution time. Then, per tree branch:

  data/finetune/dataset/train.jsonl        chat format {"messages": [...], "meta": {...}}: CSP's words -> RM's reply
  data/finetune/dataset/scorecard_draft.jsonl / .csv   test cases from real openings and follow-ups (DRAFT)
  data/finetune/dataset/use_case_cards.json           per branch: details to collect, next action, priority, time
  data/finetune/dataset/review.md                     readable, for a person to check
  data/finetune/dataset/stats.json                    counts for docs/TRAINING_DATASET.md

Everything under data/ is git-ignored: it holds real (masked) transcript text.

    .venv/bin/python -m finetune.build_dataset [--workers 2] [--ids 897,901]
"""
import argparse
import collections
import concurrent.futures as cf
import csv
import json
import pathlib
import re
import subprocess
import tempfile
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from .build_tree import EXTRACTED, TREE
from .extract_calls import RAW, _cli_env, transcript_text

DIR = pathlib.Path("data/finetune/dataset")
CALLS = DIR / "calls"
MODEL = "opus"

ACTIONS = ["resolve_on_call", "check_and_call_back", "raise_ticket", "escalate", "guide_csp", "inform_only",
           "redirect_to_distributor", "get_commitment", "no_action"]

SYSTEM = """You turn a recorded Eko RM phone call into training data for an AI agent that will do the RM's job.
A CSP is a shopkeeper offering Eko's banking services; the RM supports them. The transcript is Hindi/Hinglish
speech-to-text with errors; personal numbers are already masked ([PHONE] etc.).

You get the numbered transcript and the use cases already found in it (with their line numbers). For EACH use case:
- turns: the CSP's words and the RM's next reply, as pairs in call order, from that use case's lines. Keep the
  original language and wording (fix only obvious speech-to-text garbage), merge consecutive lines of one speaker.
  Replace every person's name with [NAME], shop/village names with [PLACE]; keep masked values masked; never
  invent words. For each pair say in a few English words what the RM did, and whether a good RM would reply that
  way (good=false if the RM was rude, wrong, or vague where a clear answer was possible).
- opening: the first words that raise this use case (masked), and who said them.
- details_to_collect: detail names a good RM must get or confirm for this situation (e.g. amount, request time,
  transaction id, bank, scheme counts), whether or not this RM got them.
- next_action: one of the given values, the right next step after this use case; next_action_note: one line.
- priority: high (money stuck / service blocked / deadline today), medium, or low; with the basis in a few words.
- resolution_time: a time someone actually said in the call ("same day", "by month end"), else "not stated". Never
  infer one.
- next_action_note: what a good RM should do next. Write it as advice ("Raise a ticket for ..."), never as something
  that happened; do not claim anyone agreed, promised or sent anything unless a line says so, and do not add a
  callback, timeline or contact that the call gives no reason for.
- priority_basis: only facts said in the call.
Only use what the call supports. A garbled line is not evidence: leave it out of turns, or keep it as heard and never
"fix" it into words nobody said. If a use case is marked keep=false or has no usable CSP/RM exchange, return an empty
turns list."""


class Turn(BaseModel):
    csp: str
    rm: str
    rm_did: str
    good: bool


class UseCaseData(BaseModel):
    index: int = Field(description="Index of the use case in the given list, from 0")
    opening: str
    opening_by: Literal["CSP", "RM", "other"]
    turns: list[Turn]
    details_to_collect: list[str]
    next_action: Literal[tuple(ACTIONS)]
    next_action_note: str
    priority: Literal["high", "medium", "low"]
    priority_basis: str
    resolution_time: str


class CallData(BaseModel):
    use_cases: list[UseCaseData]


SHAPE = ('{"use_cases":[{"index":0,"opening":"...","opening_by":"CSP|RM|other","turns":[{"csp":"...","rm":"...",'
         '"rm_did":"...","good":true}],"details_to_collect":["..."],"next_action":"one of the values",'
         '"next_action_note":"...","priority":"high|medium|low","priority_basis":"...","resolution_time":"..."}]}')


def _branch_index() -> dict:
    t = json.loads(TREE.read_text())
    idx = {}
    for u in t["tree"]["use_cases"]:
        for s in u["sub_cases"]:
            for ss in s["sub_sub_cases"]:
                for i in ss["instances"]:
                    idx[i] = {"use_case": u["id"], "sub_case": s["id"], "sub_sub_case": ss["id"], "proposed": False,
                              "labels": f"{u['label']} > {s['label']} > {ss['label']}"}
    for p in t.get("proposed", []):
        for i in p["instances"]:
            idx[i] = {"use_case": p["use_case_id"], "sub_case": p["sub_case"]["id"], "sub_sub_case": p["id"],
                      "proposed": True, "labels": f"{p['use_case_label']} > {p['sub_case']['label']} > {p['label']} (proposed)"}
    return idx


def annotate(call_id: int, ext_dir: pathlib.Path = EXTRACTED, calls_dir: pathlib.Path = CALLS) -> str:
    out = calls_dir / f"{call_id}.json"
    if out.exists():
        return "cached"
    calls_dir.mkdir(parents=True, exist_ok=True)
    ext = json.loads((ext_dir / f"{call_id}.json").read_text())["extraction"]
    if not ext["is_real_conversation"] or not ext["use_cases"]:
        out.write_text(json.dumps({"id": call_id, "use_cases": [], "not_business": True}))
        return "ok"
    rec = json.loads((RAW / f"{call_id}.json").read_text())
    ucs = [{"index": k, "use_case": u["use_case"], "sub_case": u["sub_case"], "summary": u["summary"],
            "lines": u["lines"], **({"keep": False} if u.get("keep") is False else {}),
            **({"rm_actions": u["rm_actions"], "outcome": u.get("outcome")} if "claims" in u else {})}
           for k, u in enumerate(ext["use_cases"])]
    # The shape goes in the prompt, not --json-schema: with the schema flag the CLI's safeguard refused some calls
    # ("looked like a request for Claude's internal reasoning"); the same content as plain text passes.
    prompt = (f"Use cases found in this call:\n{json.dumps(ucs, ensure_ascii=False)}\n\nnext_action values: "
              f"{', '.join(ACTIONS)}\n\nAnswer with JSON only, in this shape:\n{SHAPE}\n\n"
              f"Transcript:\n{transcript_text(rec)}")
    cmd = ["claude", "-p", "--model", MODEL, "--effort", "medium", "--output-format", "json",
           "--no-session-persistence", "--tools", "", "--system-prompt", SYSTEM]
    with tempfile.TemporaryDirectory() as cwd:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=900, env=_cli_env(), cwd=cwd)
    res = json.loads(r.stdout) if r.stdout.strip().startswith("{") else {}
    if r.returncode != 0 or res.get("is_error"):
        return f"error cli rc={r.returncode} {str(res.get('result') or r.stderr)[:200]}"
    m = re.search(r"\{.*\}", res.get("result") or "", re.S)
    try:
        data = CallData.model_validate_json(m.group(0) if m else "")
    except ValidationError as e:
        return f"error invalid {str(e)[:200]}"
    out.write_text(json.dumps({"id": call_id, "use_cases": [u.model_dump() for u in data.use_cases]},
                              ensure_ascii=False, indent=1))
    return "ok"


def _safe(call_id):
    try:
        return annotate(call_id)
    except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError, KeyError) as e:
        return f"error {type(e).__name__} {e}"


AGENT_SYSTEM = ("You are an Eko Relationship Manager (RM) on a phone call with a CSP. Reply as a good RM would, in the "
                "CSP's language, briefly. Collect the details the situation needs and say the next step clearly.")

_NAME_RE = None


def _mask(s: str) -> str:
    """Belt and braces after the CLI's masking: every RM and CSP name the recordings know is replaced too."""
    global _NAME_RE
    if _NAME_RE is None:
        names = set()
        for p in RAW.glob("*.json"):
            d = json.loads(p.read_text())
            for k in ("rm_name", "csp_name"):
                names.update(w for w in str(d.get(k) or "").split() if len(w) > 2)
        _NAME_RE = re.compile(r"\b(?:" + "|".join(map(re.escape, sorted(names, key=len, reverse=True))) + r")\b", re.I) \
            if names else re.compile(r"(?!x)x")
    return _NAME_RE.sub("[NAME]", s)


def assemble() -> dict:
    idx = _branch_index()
    train, score, cards = [], [], collections.defaultdict(lambda: {
        "labels": "", "proposed": False, "instances": 0, "calls": set(), "pairs": 0, "good_pairs": 0,
        "details": collections.Counter(), "next_action": collections.Counter(), "priority": collections.Counter(),
        "resolution_time": collections.Counter()})
    review = collections.defaultdict(list)
    for p in sorted(CALLS.glob("*.json"), key=lambda p: int(p.stem)):
        d = json.loads(p.read_text())
        for u in d["use_cases"]:
            iid = f"{d['id']}.{u['index']}"
            br = idx.get(iid)
            if not br or br["use_case"].startswith("not_business"):
                continue
            c = cards[br["sub_sub_case"]]
            c.update(labels=br["labels"], proposed=br["proposed"])
            c["instances"] += 1
            c["calls"].add(d["id"])
            c["details"].update(x.strip().lower() for x in u["details_to_collect"])
            c["next_action"][u["next_action"]] += 1
            c["priority"][u["priority"]] += 1
            c["resolution_time"][u["resolution_time"].strip().lower()] += 1
            meta = {"call": d["id"], "instance": iid, **{k: br[k] for k in ("use_case", "sub_case", "sub_sub_case", "proposed")},
                    "details_to_collect": u["details_to_collect"], "next_action": u["next_action"],
                    "priority": u["priority"], "resolution_time": u["resolution_time"]}
            history = []
            for k, t in enumerate(u["turns"]):
                csp, rm = _mask(t["csp"]).strip(), _mask(t["rm"]).strip()
                if not csp or not rm:
                    continue
                c["pairs"] += 1
                if t["good"]:
                    c["good_pairs"] += 1
                    train.append({"messages": [{"role": "system", "content": AGENT_SYSTEM}, *history,
                                               {"role": "user", "content": csp}, {"role": "assistant", "content": rm}],
                                  "meta": {**meta, "turn": k, "rm_did": t["rm_did"]}})
                score.append({"id": f"{iid}.t{k}", "status": "DRAFT", "turn_type": "opening" if k == 0 else "follow_up",
                              "context": [m["content"] for m in history][-4:], "csp_says": csp,
                              "expected_use_case": br["use_case"], "expected_sub_case": br["sub_case"],
                              "expected_sub_sub_case": br["sub_sub_case"], "expected_details": u["details_to_collect"],
                              "expected_next_action": u["next_action"], "reference_rm_reply": rm, "rm_reply_good": t["good"]})
                history += [{"role": "user", "content": csp}, {"role": "assistant", "content": rm}]
            review[br["sub_sub_case"]].append((iid, u))
    DIR.mkdir(parents=True, exist_ok=True)
    with open(DIR / "train.jsonl", "w") as f:
        for r in train:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(DIR / "scorecard_draft.jsonl", "w") as f:
        for r in score:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(DIR / "scorecard_draft.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "status", "turn_type", "csp_says", "expected_use_case", "expected_sub_case",
                    "expected_sub_sub_case", "expected_details", "expected_next_action", "reference_rm_reply"])
        for r in score:
            w.writerow([r["id"], r["status"], r["turn_type"], r["csp_says"], r["expected_use_case"], r["expected_sub_case"],
                        r["expected_sub_sub_case"], "; ".join(r["expected_details"]), r["expected_next_action"],
                        r["reference_rm_reply"]])
    out_cards = {}
    for k, c in sorted(cards.items()):
        out_cards[k] = {"labels": c["labels"], "proposed": c["proposed"], "instances": c["instances"],
                        "calls": len(c["calls"]), "pairs": c["pairs"], "good_pairs": c["good_pairs"],
                        "details_to_collect": [d for d, n in c["details"].most_common() if n >= max(1, c["instances"] // 3)][:8],
                        "next_action": c["next_action"].most_common(1)[0][0],
                        "next_action_votes": dict(c["next_action"]), "priority": c["priority"].most_common(1)[0][0],
                        "priority_votes": dict(c["priority"]),
                        "resolution_time": [t for t, _ in c["resolution_time"].most_common(3)]}
    (DIR / "use_case_cards.json").write_text(json.dumps(out_cards, ensure_ascii=False, indent=1))
    (DIR / "review.md").write_text(_review_md(out_cards, review))
    stats = {"calls_annotated": len(list(CALLS.glob("*.json"))), "train_examples": len(train),
             "scorecard_cases": len(score), "openings": sum(1 for r in score if r["turn_type"] == "opening"),
             "branches": {k: {kk: v[kk] for kk in ("labels", "proposed", "instances", "calls", "pairs", "good_pairs")}
                          for k, v in out_cards.items()},
             "bad_pairs_excluded": sum(1 for r in score if not r["rm_reply_good"])}
    (DIR / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1))
    return stats


def _review_md(cards: dict, review: dict) -> str:
    out = ["# Training dataset: review copy (real, masked call text; never commit)\n",
           "Check per branch: are names masked, is the RM reply good, are details/next action/priority right?\n"]
    for k, c in sorted(cards.items(), key=lambda kv: -kv[1]["instances"]):
        out += [f"\n## {c['labels']} `{k}`", f"{c['instances']} instances, {c['calls']} calls, {c['pairs']} turn pairs "
                f"({c['good_pairs']} good). Next action: **{c['next_action']}** {c['next_action_votes']}. "
                f"Priority: **{c['priority']}** {c['priority_votes']}. Resolution: {', '.join(c['resolution_time'])}.",
                f"Details to collect: {', '.join(c['details_to_collect']) or '-'}\n"]
        for iid, u in review[k][:3]:
            out.append(f"- **{iid}** opening ({u['opening_by']}): {_mask(u['opening'])}")
            for t in u["turns"][:4]:
                out.append(f"  - CSP: {_mask(t['csp'])}\n    RM{'' if t['good'] else ' (not good)'}: {_mask(t['rm'])}"
                           f"  _({t['rm_did']})_")
    return "\n".join(out) + "\n"


def run(ids: list[int], workers: int = 2) -> dict:
    CALLS.mkdir(parents=True, exist_ok=True)
    with cf.ThreadPoolExecutor(workers) as ex:
        res = dict(zip(ids, ex.map(_safe, ids)))
    errs = {i: r for i, r in res.items() if r not in ("ok", "cached")}
    for i, r in errs.items():
        print(i, r)
    return {"ok": sum(r == "ok" for r in res.values()), "cached": sum(r == "cached" for r in res.values()), "errors": len(errs)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--ids", help="comma-separated call ids (default: every extracted call)")
    args = ap.parse_args()
    ids = [int(x) for x in args.ids.split(",")] if args.ids else sorted(int(p.stem) for p in EXTRACTED.glob("*.json"))
    print(run(ids, args.workers))
    stats = assemble()
    write_doc(stats, len(list(EXTRACTED.glob("*.json"))))
    print(json.dumps({k: v for k, v in stats.items() if k != "branches"}))


if __name__ == "__main__":
    main()


DOC = pathlib.Path("docs/TRAINING_DATASET.md")


def write_doc(stats: dict, extracted_calls: int):
    import datetime
    br = stats["branches"]
    by_uc = collections.defaultdict(lambda: [0, 0, 0, 0])
    for k, v in br.items():
        uc = v["labels"].split(" > ")[0]
        for n, f in enumerate(("instances", "calls", "pairs", "good_pairs")):
            by_uc[uc][n] += v[f]
    thin = sorted((v["labels"] for v in br.values() if v["good_pairs"] < 3), key=str)
    out = [
        "# Training dataset for the agent\n",
        f"**Updated:** {datetime.datetime.now():%d %b %Y %H:%M}, by `finetune/build_dataset.py` (rebuilt after every "
        "extraction batch by `finetune/run_batches.py`). The data itself is in `data/finetune/dataset/` and is "
        "**not in git**: it holds real call text (masked).\n",
        "## What is in it\n",
        "| File (data/finetune/dataset/) | What | Count |", "|---|---|---|",
        f"| `train.jsonl` | Chat-format fine-tuning examples: system, earlier turns of the same use case, the CSP's words "
        f"(user) → what the RM said next (assistant); `meta` has the tree branch, details, next action, priority, "
        f"resolution time | {stats['train_examples']} |",
        f"| `scorecard_draft.jsonl` / `.csv` | Test cases: real openings and follow-up turns with the expected branch, "
        f"details and next action. **DRAFT** until a person reviews them | {stats['scorecard_cases']} "
        f"({stats['openings']} openings) |",
        f"| `use_case_cards.json` | Per branch: details to collect, right next action, priority, resolution time "
        f"(majority over its calls, with the votes) | {len(br)} branches |",
        "| `review.md` | Readable copy for a person to check, up to 3 calls per branch | – |",
        "| `calls/<id>.json` | Per-call annotation cache (one Claude CLI pass per call) | "
        f"{stats['calls_annotated']} of {extracted_calls} extracted calls |", "",
        "## Examples per use case\n",
        "| Use case | Instances | Calls | Turn pairs | Good pairs (in train.jsonl) |", "|---|---|---|---|---|",
    ]
    for uc, (i, c, p, g) in sorted(by_uc.items(), key=lambda kv: -kv[1][0]):
        out.append(f"| {uc} | {i} | {c} | {p} | {g} |")
    out += [
        f"\nTurn pairs a reviewer-model judged not good (vague, wrong, incomplete reply) stay in the scorecard as "
        f"context but are left out of `train.jsonl`: {stats['bad_pairs_excluded']}.\n",
        "## How it was built\n",
        "1. RM recordings with at least 5 s of speech, Sarvam transcripts first (`finetune/run_batches.py`).",
        "2. `finetune/extract_calls.py`: Claude CLI (Opus) lists each call's use cases, details, RM actions, outcome "
        "and the transcript lines, in its own words.",
        "3. `finetune/place_into_tree.py`: each new use case goes into the reviewed tree "
        "([USE_CASE_TREE.md](USE_CASE_TREE.md)) or a *proposed* branch.",
        "4. `finetune/build_dataset.py`: one Claude CLI pass per call over the transcript and its use cases returns "
        "the CSP → RM turn pairs (names → [NAME], places → [PLACE], numbers stay masked), whether each RM reply is "
        "good, the opening, the details a good RM collects, the next action (fixed list: "
        f"{', '.join(ACTIONS)}), priority and resolution time. Names known to the recordings (RM and CSP names) are "
        "masked again in code.",
        "5. Assembly into the files above. Everything runs on the user's Claude CLI login, no API key.\n",
        "## Needs a person's check\n",
        "- Every scorecard case (status DRAFT): expected branch, details and next action are the model's labels.",
        "- Masking: spot-check `review.md` for names or places the model missed.",
        "- \"Good reply\" judgments: a reply marked good is training target text.",
        "- Proposed branches in the tree (their examples are in the dataset, flagged `proposed: true`).",
        "- Priority and resolution time where calls disagree (votes in `use_case_cards.json`).\n",
        "## What is missing\n",
        "- Branches with fewer than 3 good turn pairs (too thin to train on): "
        + (", ".join(thin) if thin else "none") + ".",
        "- Recordings transcribed only by the older Whisper model are noisier; the Sarvam re-transcription of the "
        "rest is on the live server and is fetched once the read-only analysis key is live.",
        "- Outbound calls are few; the RM's own speech dominates them, so CSP → RM pairs are short.",
        "- No audio: the dataset is text only (speech-to-text output), so it trains the brain, not the voice.",
    ]
    DOC.write_text("\n".join(out) + "\n")
