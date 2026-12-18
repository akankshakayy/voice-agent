"""Quality check of the call extraction: 20 random extracted calls against their transcripts, by a separate Opus pass
(Claude CLI) that did not make the extraction. Checks per use case: tree placement, details, end step, and whether
the summary or RM actions invent anything (an action or promise not in the transcript).

    .venv/bin/python -m evals.extraction_check run       # check (cached per call)
    .venv/bin/python -m evals.extraction_check report    # docs/EXTRACTION_CHECK.md + local spot-check file
    .venv/bin/python -m evals.extraction_check run --grounded   # same 20 calls, grounded extraction (finetune/ground.py)
    .venv/bin/python -m evals.extraction_check compare   # before/after table -> docs/EXTRACTION_GROUNDING.md

Results and the spot-check file hold real call text: data/finetune/extraction_check/ (not in git).
"""
import collections
import concurrent.futures as cf
import json
import pathlib
import random
import sys

from finetune.build_dataset import _branch_index, _mask
from finetune.extract_calls import transcript_text
from finetune.v2.common import cli_json

ROOT = pathlib.Path(__file__).resolve().parents[1]
FT = ROOT / "data" / "finetune"
OUT = FT / "extraction_check"
DOC = ROOT / "docs" / "EXTRACTION_CHECK.md"
SEED, N = 20261217, 20

SYSTEM = """You audit an automatic extraction of a recorded phone call between an Eko Relationship Manager (RM) and a
CSP (a shopkeeper offering Eko banking services). The transcript is speech-to-text, Hindi/Hinglish, numbered lines,
speaker labels may be wrong. For each extracted use case check, strictly against the transcript:
1. placement: is the tree branch it was placed in right for what was said? If not, say which fits better.
2. details: are the details' values actually in the transcript (as heard)? List wrong ones and important missing ones.
3. end_step: is the next action (what the RM should do next) right for what happened?
4. invented: does the summary, the RM actions or the outcome claim anything NOT in the transcript - especially an RM
   action or promise (a callback, a time, "will get it done", a ticket) that nobody said? Quote the claim.
Be concrete; cite line numbers. Answer with JSON only:
{"use_cases":[{"index":0,"placement_ok":true,"placement_note":"","details_ok":true,"wrong_details":["..."],
"missing_details":["..."],"end_step_ok":true,"end_step_note":"","invented":[{"claim":"...","why":"..."}],
"key_lines":[1,2],"verdict":"good | minor issues | wrong"}],"missed_use_cases":["use cases in the call the extraction missed"]}"""


def sample() -> list[int]:
    ids = []
    src = FT / "v1_ungrounded" / "extracted"           # the sample is drawn from v1, also after the swap
    src = src if src.exists() else FT / "extracted"
    for p in sorted(src.glob("*.json"), key=lambda p: int(p.stem)):
        e = json.loads(p.read_text())["extraction"]
        if e.get("is_real_conversation") and e.get("use_cases"):
            ids.append(int(p.stem))
    return sorted(random.Random(SEED).sample(ids, N))


EXT_DIR, CALLS_DIR = FT / "extracted", FT / "dataset" / "calls"


def use_grounded():
    """Check the grounded extraction (before the swap) into its own result folder."""
    global EXT_DIR, CALLS_DIR, OUT
    EXT_DIR, CALLS_DIR, OUT = FT / "grounded" / "extracted", FT / "grounded" / "calls", FT / "extraction_check_grounded"


def payload(cid: int) -> dict:
    ext = json.loads((EXT_DIR / f"{cid}.json").read_text())
    ann = json.loads((CALLS_DIR / f"{cid}.json").read_text())
    idx = _branch_index()
    ucs = []
    for k, u in enumerate(ext["extraction"]["use_cases"]):
        a = next((x for x in ann.get("use_cases", []) if x["index"] == k), {})
        br = idx.get(f"{cid}.{k}")
        if u.get("keep") is False:
            continue
        ucs.append({"index": k, "placed_in": br["labels"] if br else "not placed", "summary": u["summary"],
                    "raised_by": u.get("raised_by"), "details": u.get("details"),
                    "rm_actions": u.get("rm_actions") or u.get("actions"), "outcome": u.get("outcome"),
                    "next_action": a.get("next_action"), "next_action_note": a.get("next_action_note"),
                    "details_to_collect": a.get("details_to_collect")})
    raw = json.loads((FT / "raw" / f"{cid}.json").read_text())
    return {"call": cid, "extraction_model": ext.get("model"), "use_cases": ucs, "transcript": transcript_text(raw)}


def check(cid: int) -> str:
    out = OUT / f"{cid}.json"
    if out.exists():
        return "cached"
    p = payload(cid)
    res, model = cli_json(SYSTEM, json.dumps({k: v for k, v in p.items() if k != "transcript"}, ensure_ascii=False)
                          + "\n\nTranscript:\n" + p["transcript"])
    out.write_text(json.dumps({"call": cid, "checker_model": model, "input": p, "check": res}, ensure_ascii=False, indent=1))
    return "ok"


def run():
    OUT.mkdir(parents=True, exist_ok=True)
    ids = sample()
    with cf.ThreadPoolExecutor(4) as ex:
        for cid, r in zip(ids, ex.map(lambda c: _safe(c), ids)):
            print(cid, r)
    import time
    from harness.versions import version
    (OUT / "meta.json").write_text(json.dumps({"finished": time.strftime("%Y-%m-%d %H:%M"), "calls": len(ids),
                                               "versions": {"recording_analyst": version("recording_analyst")}}))


def _safe(c):
    try:
        return check(c)
    except Exception as e:
        return f"error {e}"[:200]


def report():
    rows = [json.loads((OUT / f"{c}.json").read_text()) for c in sample() if (OUT / f"{c}.json").exists()]
    tally = collections.Counter()
    per = []
    for r in rows:
        for u in r["check"].get("use_cases", []):
            tally["use cases"] += 1
            tally["placement ok"] += bool(u.get("placement_ok"))
            tally["details ok"] += bool(u.get("details_ok"))
            tally["end step ok"] += bool(u.get("end_step_ok"))
            tally["summary invents something"] += bool(u.get("invented"))
            tally[f"verdict: {u.get('verdict')}"] += 1
            per.append((r, u))
        tally["calls with a missed use case"] += bool(r["check"].get("missed_use_cases"))
    n = tally["use cases"] or 1
    lines = ["# Extraction quality check (17 Dec 2026)", "",
             f"{len(rows)} random extracted calls (seed {SEED}, real conversations with at least one use case), checked "
             "against their transcripts by a separate Opus pass (`evals/extraction_check.py`) that did not make the "
             "extraction. Per-call results with transcript lines are local only "
             "(`data/finetune/extraction_check/`, real call text).", "",
             "| Check | Use cases | Share |", "|---|---|---|"]
    for k in ("placement ok", "details ok", "end step ok", "summary invents something"):
        lines.append(f"| {k} | {tally[k]}/{n} | {100 * tally[k] / n:.0f}% |")
    lines.append(f"| calls with a use case the extraction missed | {tally['calls with a missed use case']}/{len(rows)} | |")
    lines += ["", "Verdicts: " + ", ".join(f"{k[9:]} {v}" for k, v in tally.items() if k.startswith("verdict")), "",
              "## Problems found (no call text)", "", "| Call.use case | Placement | Details | End step | Invented |",
              "|---|---|---|---|---|"]
    for r, u in per:
        if u.get("verdict") != "good":
            lines.append(f"| {r['call']}.{u['index']} | {'ok' if u.get('placement_ok') else 'wrong'} | "
                         f"{'ok' if u.get('details_ok') else 'issues'} | {'ok' if u.get('end_step_ok') else 'wrong'} | "
                         f"{len(u.get('invented') or [])} claim(s) |")
    DOC.write_text("\n".join(lines) + "\n")
    # spot check: the 5 most informative (invented claims first, then wrong placement), with the lines that matter
    rank = sorted(per, key=lambda x: (-len(x[1].get("invented") or []), x[1].get("placement_ok", True),
                                      x[1].get("details_ok", True)))[:5]
    sp = ["# Spot check: 5 extractions (local only, real call text)", ""]
    for r, u in rank:
        tl = r["input"]["transcript"].split("\n")
        uc = r["input"]["use_cases"][u["index"]]
        sp += [f"## Call {r['call']}, use case {u['index']}: {u.get('verdict')}", "",
               f"- Placed in: {uc['placed_in']}", f"- Summary: {_mask(uc['summary'])}",
               f"- Checker: placement {'ok' if u.get('placement_ok') else 'WRONG: ' + u.get('placement_note', '')}; "
               f"details {'ok' if u.get('details_ok') else 'wrong ' + str(u.get('wrong_details')) + ' missing ' + str(u.get('missing_details'))}; "
               f"end step {'ok' if u.get('end_step_ok') else 'WRONG: ' + u.get('end_step_note', '')}"]
        for inv in u.get("invented") or []:
            sp.append(f"- Invented: \"{_mask(inv.get('claim', ''))}\" ({inv.get('why', '')})")
        sp += ["", "Lines that matter:", ""]
        for ln in sorted(set(u.get("key_lines") or []))[:12]:
            if 0 < ln <= len(tl):
                sp.append(f"    {_mask(tl[ln - 1])}")
        sp.append("")
    (OUT / "spot_check.md").write_text("\n".join(sp))
    print(DOC.read_text())


def tally(out_dir: pathlib.Path) -> dict:
    t = collections.Counter()
    examples = collections.defaultdict(list)
    for c in sample():
        p = out_dir / f"{c}.json"
        if not p.exists():
            continue
        r = json.loads(p.read_text())
        t["calls"] += 1
        t["calls with a missed use case"] += bool(r["check"].get("missed_use_cases"))
        for u in r["check"].get("use_cases", []):
            t["use cases"] += 1
            t["placement ok"] += bool(u.get("placement_ok"))
            t["details ok"] += bool(u.get("details_ok"))
            t["end step ok"] += bool(u.get("end_step_ok"))
            inv = u.get("invented") or []
            t["invents something"] += bool(inv)
            t["invented claims"] += len(inv)
            t[f"verdict {u.get('verdict')}"] += 1
    return t


def compare():
    before, after = tally(FT / "extraction_check"), tally(FT / "extraction_check_grounded")
    from finetune.ground import summary
    g = summary(sample())
    pct = lambda t, k: f"{t[k]}/{t['use cases']} ({100 * t[k] / max(t['use cases'], 1):.0f}%)"
    rows = ["| Check (same 20 calls, same blind Opus checker) | Before (v1) | After (grounded) |", "|---|---|---|"]
    for k in ("invents something", "placement ok", "details ok", "end step ok"):
        rows.append(f"| {k} | {pct(before, k)} | {pct(after, k)} |")
    rows.append(f"| invented claims, total | {before['invented claims']} | {after['invented claims']} |")
    rows.append(f"| calls with a missed use case | {before['calls with a missed use case']}/{before['calls']} | "
                f"{after['calls with a missed use case']}/{after['calls']} |")
    rows.append(f"| verdict good | {before['verdict good']} | {after['verdict good']} |")
    rows += ["", f"Grounding pass on these 20 calls: {g['claims']} claims written with line citations; "
             f"{g['supported']} supported, {g['partly']} cut down to what the lines say, {g['unsupported']} removed "
             f"({g['no_line']} cited no line); {g['added_use_cases']} missed use cases added, "
             f"{g['dropped_use_cases']} use cases marked as not in the call."]
    return "\n".join(rows)


if __name__ == "__main__":
    if "--grounded" in sys.argv:
        use_grounded()
    if sys.argv[1:2] == ["run"]:
        run()
    elif sys.argv[1:2] == ["compare"]:
        print(compare())
    else:
        report()
