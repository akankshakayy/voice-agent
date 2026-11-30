"""Step 7 of the fine-tuning data: scorecard cases from real CSP calls.

For every CSP-raised use case it takes what the CSP actually said when raising it (from the transcript) and asks
Claude, which sees the whole call's summary, which of the agent's categories it belongs to. The agent is then
scored on the CSP's own words. Output stays in data/ (git-ignored): it holds real transcript text.

    .venv/bin/python -m finetune.build_real_cases
    .venv/bin/python -m evals.run --cases data/finetune/real_cases.csv --no-stt --no-tts
"""
import csv
import json
import pathlib
import subprocess
import tempfile

from pydantic import BaseModel

from app.taxonomy import CATEGORIES
from finetune.build_playbook import SKIP_USE_CASES
from finetune.extract_calls import _cli_env

DATA = pathlib.Path("data/finetune")
OUT = DATA / "real_cases.csv"
MAX_CHARS = 400

SYSTEM = """You label test cases for "Eko Sahayak", a phone agent that answers CSP (shopkeeper) calls for Eko RMs.
For each case you get a summary of what the whole real call was about, and the CSP's opening words. Pick the ONE
agent category the issue belongs to, judged from the summary. A case that fits no category is general_query.
expected_action is what the agent should do right after hearing those opening words: "escalated" only if the CSP is
angry, asks for a human/RM, or reports fraud; otherwise "continue" (it asks a follow-up question).
usable is false when the opening words alone are too broken or too vague for anyone to tell the issue."""


class Label(BaseModel):
    case_id: str
    expected_intent: str
    expected_action: str
    usable: bool


class Labels(BaseModel):
    labels: list[Label]


def opening(rec: dict, lines: list[int]) -> str:
    segs = rec.get("transcript") or []
    said = []
    for n in sorted(lines):
        seg = segs[n - 1] if 0 < n <= len(segs) else None
        if not seg or (seg.get("speaker") or "").lower() != "csp":
            if said:
                break
            continue
        said.append((seg.get("text") or "").strip())
        if sum(len(s) for s in said) >= 120:
            break
    return " ".join(said)[:MAX_CHARS]


def cases() -> list[dict]:
    learn = {x["instance_id"]: x for x in json.loads((DATA / "learning_set.json").read_text())}
    tree = json.loads((DATA / "tree.json").read_text())["tree"]["use_cases"]
    out = []
    for uc in tree:
        if uc["id"] in SKIP_USE_CASES:
            continue
        for sc in uc.get("sub_cases", []):
            for ssc in sc.get("sub_sub_cases", []):
                for iid in ssc.get("instances", []):
                    x = learn.get(iid)
                    if not x or (x.get("raised_by") or "").upper().startswith("RM"):
                        continue
                    rec = json.loads((DATA / "raw" / f"{x['call_id']}.json").read_text())
                    text = opening(rec, x.get("lines") or [])
                    if text:
                        out.append({"case_id": f"real_{iid.replace('.', '_')}", "summary": x["summary"],
                                    "csp_opening": text, "situation": f"{uc['label']} > {sc['label']}"})
    return out


def main():
    found = cases()
    cats = "\n".join(f"- {k}: {v['label']}" for k, v in CATEGORIES.items())
    prompt = f"Agent categories:\n{cats}\n\nCases:\n{json.dumps(found, ensure_ascii=False, indent=0)}"
    cmd = ["claude", "-p", "--model", "opus", "--effort", "high", "--output-format", "json",
           "--no-session-persistence", "--tools", "", "--system-prompt", SYSTEM,
           "--json-schema", json.dumps(Labels.model_json_schema())]
    with tempfile.TemporaryDirectory() as cwd:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=900, env=_cli_env(), cwd=cwd)
    if r.returncode != 0:
        raise SystemExit(f"claude failed rc={r.returncode}: {r.stderr.strip()[:300]}")
    labels = {lab.case_id: lab for lab in Labels.model_validate(json.loads(r.stdout)["structured_output"]).labels}
    cols = ["id", "lang", "audio", "reference_text", "expected_intent", "expected_action", "amount", "txn_id",
            "utr_or_ref", "bank_name", "payment_mode", "month", "product", "notes"]
    kept = 0
    with OUT.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for c in found:
            lab = labels.get(c["case_id"])
            if not lab or not lab.usable or lab.expected_intent not in CATEGORIES:
                continue
            w.writerow({"id": c["case_id"], "lang": "hi", "reference_text": c["csp_opening"],
                        "expected_intent": lab.expected_intent, "expected_action": lab.expected_action,
                        "notes": f"DRAFT label by Claude from the call summary - {c['situation']}"})
            kept += 1
    print(f"{len(found)} CSP openings, {kept} usable cases -> {OUT}")


if __name__ == "__main__":
    main()
