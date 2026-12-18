"""Paths and helpers shared by the v2 dataset steps."""
import json
import pathlib
import re
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
FT = ROOT / "data" / "finetune"
CALLS = FT / "dataset" / "calls"            # per-call annotation (masked turns) from finetune/build_dataset.py
REAL_SET = ROOT / "data" / "ab" / "real_set.json"   # the 46-case real A/B set: always test
OUT = FT / "v2"                              # not in git (real call text)
SPLIT = OUT / "split.json"
DRAFTS = OUT / "drafts"                      # one JSON per drafted conversation (canonical store)
OVERRIDES = OUT / "overrides"                # human-corrected agent turns, applied at render time
RENDERED = OUT / "rendered"

# Which model drafts the agent turns: written into every conversation's meta and the schema doc.
DRAFT_MODEL = "opus"                          # Claude CLI alias, resolved by the CLI; the exact id is logged per call
DRAFT_TOOL = "Claude Code CLI (claude -p), user's own login"


def read(p):
    return json.loads(pathlib.Path(p).read_text(encoding="utf-8"))


def write(p, obj):
    p = pathlib.Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def cli_json(system: str, prompt: str, model: str = DRAFT_MODEL, timeout: int = 900) -> tuple[dict, str]:
    """One Claude CLI call that must answer with a JSON object. Returns (object, exact model id used)."""
    from finetune.extract_calls import _cli_env
    cmd = ["claude", "-p", "--model", model, "--output-format", "json", "--no-session-persistence",
           "--tools", "", "--system-prompt", system]
    import os
    import time
    from harness.trace import record
    agent, t0 = os.environ.get("HARNESS_AGENT", "offline_scripts"), time.time()
    with tempfile.TemporaryDirectory() as cwd:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, env=_cli_env(), cwd=cwd)
    res = json.loads(r.stdout) if r.stdout.strip().startswith("{") else {}
    if r.returncode != 0 or res.get("is_error"):
        record(agent, model, (time.time() - t0) * 1000, False, note=str(res.get("result") or r.stderr)[:200],
               runtime="bridge")
        raise RuntimeError(f"cli rc={r.returncode} {str(res.get('result') or r.stderr)[:300]}")
    used = ",".join(sorted((res.get("modelUsage") or {}).keys())) or model
    record(agent, used, (time.time() - t0) * 1000, True, runtime="bridge", usd=res.get("total_cost_usd"))
    m = re.search(r"\{.*\}", res.get("result") or "", re.S)
    if not m:
        raise ValueError(f"no JSON in answer: {(res.get('result') or '')[:200]!r}")
    return json.loads(m.group(0)), used
