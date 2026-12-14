"""Step 1 of the fine-tuning data: describe every real call in its own words, without a fixed list of issue types.

Reads recordings downloaded to data/finetune/raw/<id>.json and writes one JSON per call to
data/finetune/extracted/<id>.json. Only the numbered transcript lines and their speaker roles are sent to Claude;
personal numbers are already masked by the recordings pipeline and no CSP name or phone number is sent.
Claude runs through the user's own Claude Code CLI (`claude -p`, its own login), not an API key.

    .venv/bin/python -m finetune.extract_calls --ids data/finetune/trial_ids.json
    .venv/bin/python -m finetune.extract_calls --ids data/finetune/usable_ids.json
"""
import argparse
import concurrent.futures as cf
import json
import os
import pathlib
import subprocess
import tempfile

from pydantic import BaseModel, Field, ValidationError

RAW = pathlib.Path("data/finetune/raw")
OUT = pathlib.Path("data/finetune/extracted")
MODEL = "opus"

SYSTEM = """You analyse recorded phone calls of Eko Relationship Managers (RMs) in India, to build training data
for an AI agent that will handle these calls like a good RM.

Vocabulary only (to help you read the transcript; it is NOT a list of categories): a CSP is a shopkeeper who offers
Eko's services at their shop. Terms you may hear: DMT (money transfer), AePS (Aadhaar cash withdrawal with a
fingerprint scanner), BBPS (bill payment), recharge, wallet/e-value, PMJDY, PMJJBY ("JBY"), PMSBY ("SBY"), APY,
slab, commission, KYC, ID/login.

The transcript is Hindi/Hinglish speech-to-text of a phone call. It has mistakes. Personal numbers are masked, e.g.
[PHONE]. Each line has a number and a speaker label (RM, CSP, OTHER, or a voice letter if unknown).

Everything you return must come from this conversation. There is no predefined list of issue types, outcomes or
moods: name them yourself from what is said.
- A call can contain several use cases. List each one separately, in the order they come up.
- use_case is the broad matter, sub_case the specific situation within it, sub_sub_case a finer detail if the call
  shows one (else null). Write each as a short, general English label that would also fit other calls about the same
  thing. Never put amounts or dates into the labels.
- Never write any person's name anywhere in your answer (say "the RM", "the CSP", "a customer").
- rm_actions: what the RM actually said or did for this use case, as short steps a new RM could copy.
- Only state what the transcript supports. If it is too broken or too short to tell, say so in quality_note and
  return an empty use_cases list."""


class Detail(BaseModel):
    name: str = Field(description="Generic detail name, e.g. 'amount', 'transaction id', 'bank', 'scheme', 'count'")
    value: str = Field(description="Value as said in the call (masked values stay masked)")


class UseCase(BaseModel):
    use_case: str
    sub_case: str
    sub_sub_case: str | None
    raised_by: str = Field(description="Who brought it up, in a word or two")
    summary: str = Field(description="One sentence: the situation and what is asked or needed")
    details: list[Detail]
    rm_actions: list[str]
    outcome: str = Field(description="How this use case ended on the call, in a short phrase")
    lines: list[int] = Field(description="Transcript line numbers that show this use case")


class CallExtraction(BaseModel):
    call_purpose: str = Field(description="One sentence: why this call happened")
    initiated_by: str = Field(description="Who placed the call, judged from the conversation")
    counterpart: str = Field(description="Who the RM is talking to, judged from the conversation")
    is_real_conversation: bool
    use_cases: list[UseCase]
    csp_mood: str = Field(description="The other person's mood, in a word or two")
    products_mentioned: list[str]
    quality_note: str | None = Field(description="Transcript problems that limit what can be said, else null")


def transcript_text(rec: dict) -> str:
    lines = []
    for n, seg in enumerate(rec.get("transcript") or [], 1):
        spk = (seg.get("speaker") or "unknown").lower()
        label = spk.upper() if spk in ("rm", "csp", "other") else f"voice {seg.get('voice') or '?'}"
        lines.append(f"{n} [{label}] {(seg.get('text') or '').strip()}")
    return "\n".join(lines)


def _cli_env() -> dict:
    env = os.environ.copy()
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_MODEL", "GROQ_API_KEY"):
        env.pop(k, None)
    return env


def cli_error(r: subprocess.CompletedProcess) -> str:
    """The CLI's own error text. A usage limit comes in stdout's JSON `result`, with stderr empty."""
    try:
        msg = json.loads(r.stdout).get("result") if r.stdout.strip().startswith("{") else None
    except ValueError:
        msg = None
    return str(msg or r.stderr or r.stdout).strip()[:200]


def is_limit(error: str) -> bool:
    return "limit" in error.lower()


def extract(rec_id: int) -> str:
    out = OUT / f"{rec_id}.json"
    if out.exists():
        return "cached"
    rec = json.loads((RAW / f"{rec_id}.json").read_text())
    prompt = f"Call transcript ({rec.get('duration_sec') or 0:.0f} s):\n\n{transcript_text(rec)}"
    cmd = ["claude", "-p", "--model", MODEL, "--effort", "medium", "--output-format", "json",
           "--no-session-persistence", "--tools", "", "--system-prompt", SYSTEM,
           "--json-schema", json.dumps(CallExtraction.model_json_schema())]
    with tempfile.TemporaryDirectory() as cwd:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=600, env=_cli_env(), cwd=cwd)
    if r.returncode != 0:
        return f"error cli rc={r.returncode} {cli_error(r)}"
    res = json.loads(r.stdout)
    if res.get("is_error") or not res.get("structured_output"):
        return f"error {res.get('subtype')} {res.get('stop_reason')} {str(res.get('result'))[:200]}"
    try:
        ext = CallExtraction.model_validate(res["structured_output"])
    except ValidationError as e:
        return f"error invalid {str(e)[:200]}"
    models = list((res.get("modelUsage") or {}).keys())
    out.write_text(json.dumps({"id": rec_id, "model": models[0] if models else MODEL, "extraction": ext.model_dump(),
                               "seconds": round(res.get("duration_ms", 0) / 1000, 1),
                               "usd_equivalent": res.get("total_cost_usd")}, ensure_ascii=False, indent=1))
    return "ok"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", required=True, help="JSON file with a list of recording ids")
    ap.add_argument("--workers", type=int, default=3)
    args = ap.parse_args()
    ids = json.loads(pathlib.Path(args.ids).read_text())
    OUT.mkdir(parents=True, exist_ok=True)
    with cf.ThreadPoolExecutor(args.workers) as ex:
        results = dict(zip(ids, ex.map(_safe, ids)))
    for i, r in results.items():
        if r not in ("ok", "cached"):
            print(i, r)
    print({s: sum(1 for r in results.values() if r.split()[0] == s) for s in {r.split()[0] for r in results.values()}})


def _safe(rec_id):
    try:
        return extract(rec_id)
    except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError) as e:
        return f"error {type(e).__name__} {e}"


if __name__ == "__main__":
    main()
