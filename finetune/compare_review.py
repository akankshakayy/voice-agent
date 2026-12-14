"""How good is the recordings-page review? Compares a review variant with the Opus extraction of the same calls.

Sample: 30 extracted RM calls (fixed seed) whose live review was written by REVIEW_MODEL. Variants:
  live   the review stored on live (summary, is_csp_call, intent), from the downloaded copy in data/finetune/raw
  <name> any other review, one JSON per call in data/finetune/review_compare/<name>/<id>.json (same keys)
A Claude CLI (Opus) judge reads the numbered transcript, the Opus extraction and the review, and rates the summary,
is_csp_call and the issue type. Judgments are cached; the report goes to data/finetune/review_compare/report_<name>.md.

    .venv/bin/python -m finetune.compare_review --variant live
"""
import argparse
import collections
import concurrent.futures as cf
import json
import pathlib
import random
import subprocess
import sys
import tempfile

from app.taxonomy import CATEGORIES

from .extract_calls import OUT as EXTRACTED, RAW, _cli_env, transcript_text

DIR = pathlib.Path("data/finetune/review_compare")
IDS = DIR / "ids.json"
REVIEW_MODEL = "openai/gpt-oss-20b"
N, SEED = 30, 14

TYPES = "\n".join(f"- {k}: {v['label']}" for k, v in CATEGORIES.items())
SYSTEM = f"""You check an automatic review of a recorded Eko RM phone call. A CSP is a shopkeeper offering Eko's
banking services; the RM (Relationship Manager) supports them. The transcript is Hindi/Hinglish speech-to-text with
errors; numbers are masked. You get: the numbered transcript, a careful reference analysis of the call (use cases,
purpose), and the REVIEW to check: its summary, is_csp_call and issue type.

Judge from the transcript; use the reference analysis as a guide, not as truth.
- summary: "accurate" (main points right, nothing invented), "partly" (right topic but misses the main matter or
  has a wrong detail), "wrong" (wrong topic, invented facts, or says nothing useful about a real conversation).
- is_csp_call should be false ONLY for a wrong number, voicemail/IVR, a personal call, or no real conversation;
  any real work conversation of the RM (with a CSP, distributor, bank staff or colleague about CSP work) is true.
- issue type: does the review's type fit the call's main matter? "fits", "partly", "wrong". Separately name the
  best fitting type from this list, or "none" if no type in it fits the real matter:
{TYPES}
- severity 0-3: how misleading the review is for someone reading the recordings page (0 fine, 3 badly wrong).

Reply with ONLY this JSON, no other text:
{{"summary": "accurate|partly|wrong", "summary_problem": "<short, or empty>",
 "is_csp_call_should_be": true, "is_csp_call_reason": "<short>",
 "issue_type": "fits|partly|wrong", "best_type": "<key from the list or none>", "issue_type_note": "<short>",
 "severity": 0}}"""


def sample() -> list[int]:
    if IDS.exists():
        return json.loads(IDS.read_text())
    pool = []
    for p in sorted(EXTRACTED.glob("*.json"), key=lambda p: int(p.stem)):
        raw = json.loads((RAW / p.name).read_text())
        if raw.get("model") == REVIEW_MODEL and raw.get("transcript"):
            pool.append(int(p.stem))
    ids = sorted(random.Random(SEED).sample(pool, N))
    DIR.mkdir(parents=True, exist_ok=True)
    IDS.write_text(json.dumps(ids))
    return ids


def review(variant: str, rec_id: int) -> dict:
    if variant == "live":
        raw = json.loads((RAW / f"{rec_id}.json").read_text())
        return {"summary": raw.get("summary"), "is_csp_call": bool(raw.get("is_csp_call")), "intent": raw.get("intent"),
                "use_cases": None, "model": raw.get("model")}
    return json.loads((DIR / variant / f"{rec_id}.json").read_text())


def judge(variant: str, rec_id: int) -> dict | str:
    out = DIR / f"judge_{variant}" / f"{rec_id}.json"
    if out.exists():
        return json.loads(out.read_text())
    raw = json.loads((RAW / f"{rec_id}.json").read_text())
    ext = json.loads((EXTRACTED / f"{rec_id}.json").read_text())["extraction"]
    ref = {k: ext[k] for k in ("call_purpose", "counterpart", "is_real_conversation", "quality_note")}
    ref["use_cases"] = [{k: u[k] for k in ("use_case", "sub_case", "sub_sub_case", "summary", "outcome")}
                        for u in ext["use_cases"]]
    rv = review(variant, rec_id)
    shown = {"summary": rv["summary"], "is_csp_call": rv["is_csp_call"]}
    if rv.get("use_cases"):
        shown["use_cases"] = rv["use_cases"]
    shown["issue_type"] = rv.get("intent")
    prompt = (f"TRANSCRIPT ({raw.get('duration_sec') or 0:.0f} s):\n{transcript_text(raw)}\n\n"
              f"REFERENCE ANALYSIS:\n{json.dumps(ref, ensure_ascii=False, indent=1)}\n\n"
              f"REVIEW TO CHECK:\n{json.dumps(shown, ensure_ascii=False, indent=1)}")
    cmd = ["claude", "-p", "--model", "opus", "--effort", "medium", "--output-format", "json",
           "--no-session-persistence", "--tools", "", "--system-prompt", SYSTEM]
    with tempfile.TemporaryDirectory() as cwd:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=600, env=_cli_env(), cwd=cwd)
    res = json.loads(r.stdout) if r.stdout.strip().startswith("{") else {}
    if r.returncode != 0 or res.get("is_error"):
        return f"error cli rc={r.returncode} {str(res.get('result') or r.stderr)[:200]}"
    text = str(res.get("result") or "")
    try:
        verdict = json.loads(text[text.index("{"):text.rindex("}") + 1])
    except ValueError:
        return f"error unparsable {text[:200]}"
    verdict.update(id=rec_id, review=shown)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(verdict, ensure_ascii=False, indent=1))
    return verdict


def report(variant: str, verdicts: list[dict]) -> str:
    n = len(verdicts)
    c = lambda key: collections.Counter(v.get(key) for v in verdicts)
    wrong_csp = [v for v in verdicts if bool(v["review"]["is_csp_call"]) != bool(v.get("is_csp_call_should_be"))]
    best = c("best_type")
    lines = [f"# Review check: {variant} ({n} calls, judged by Opus against transcript + Opus extraction)", "",
             "| Measure | Count |", "|---|---|",
             *(f"| Summary {k} | {c('summary')[k]} |" for k in ("accurate", "partly", "wrong")),
             f"| is_csp_call wrong | {len(wrong_csp)} (marked not-CSP but real: "
             f"{sum(1 for v in wrong_csp if not v['review']['is_csp_call'])}) |",
             *(f"| Issue type {k} | {c('issue_type')[k]} |" for k in ("fits", "partly", "wrong")),
             f"| No type in today's list fits the call | {best['none']} |",
             f"| Mean severity (0-3) | {sum(v.get('severity', 0) for v in verdicts) / max(n, 1):.2f} |", "",
             "Best-fitting type per call: " + ", ".join(f"{k} {m}" for k, m in best.most_common()), "",
             "## 5 worst", ""]
    for v in sorted(verdicts, key=lambda v: (-v.get("severity", 0), v["id"]))[:5]:
        rv = v["review"]
        lines += [f"**#{v['id']}** severity {v.get('severity')}: summary {v.get('summary')}, issue type "
                  f"{rv.get('issue_type')} ({v.get('issue_type')}), is_csp_call {rv['is_csp_call']}",
                  f"- Review summary: {rv['summary']}",
                  f"- Problem: {v.get('summary_problem') or '-'}; type: {v.get('issue_type_note') or '-'}; "
                  f"CSP call: {v.get('is_csp_call_reason') or '-'}", ""]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--variant", default="live")
    ap.add_argument("--workers", type=int, default=3)
    args = ap.parse_args()
    ids = sample()
    with cf.ThreadPoolExecutor(args.workers) as ex:
        results = dict(zip(ids, ex.map(lambda i: judge(args.variant, i), ids)))
    errors = {i: r for i, r in results.items() if isinstance(r, str)}
    for i, r in errors.items():
        print(i, r, file=sys.stderr)
    text = report(args.variant, [r for r in results.values() if isinstance(r, dict)])
    (DIR / f"report_{args.variant}.md").write_text(text)
    print(text)
    if errors:
        print(f"\n{len(errors)} calls not judged", file=sys.stderr)


if __name__ == "__main__":
    main()
