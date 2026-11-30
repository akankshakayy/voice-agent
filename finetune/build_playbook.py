"""Step 6 of the fine-tuning data: turn the real calls into a short playbook the live agent reads on every turn.

Reads data/finetune/tree.json and learning_set.json (CSP-raised use cases only: that is the agent's inbound job)
and asks Claude, through the user's own Claude Code CLI, to say for each of the agent's issue categories how real
RMs handle it. Writes app/playbook.md, which is committed and deployed with the app. Nothing personal goes in:
the learning set is already name-free and the prompt forbids amounts, dates and IDs from real calls.

    .venv/bin/python -m finetune.build_playbook
"""
import json
import pathlib
import subprocess
import tempfile

from pydantic import BaseModel, Field

from app.taxonomy import CATEGORIES
from finetune.extract_calls import _cli_env

DATA = pathlib.Path("data/finetune")
OUT = pathlib.Path("app/playbook.md")
MODEL = "opus"
SKIP_USE_CASES = {"slab_target", "not_business"}  # RM-initiated pushes and wrong numbers: not inbound support

SYSTEM = """You write the playbook for "Eko Sahayak", a phone agent that answers calls from CSPs (shopkeepers who
offer Eko services) on behalf of their Relationship Manager (RM). You are given how real RMs handled real CSP calls.

The agent can only: ask questions, note details, explain simple process steps, read out the CSP's existing tickets,
raise a ticket for the RM team, or hand the call to the RM (escalate). It cannot look anything up, check balances,
map devices, reset passwords or move money. Translate what real RMs did into what this agent should do.

Rules for what you write:
- Ground every point in the given calls. Do not invent Eko policy, timelines, limits or fees.
- Never include amounts, dates, IDs, phone numbers, places or names from the calls. General words only.
- The agent must never ask for OTP, PIN, password or Aadhaar number, and never promise a refund or a timeline.
- Short, imperative lines a phone agent can act on. English. Every `ask` item is one short question; every `do` is at
  most 30 words; every `avoid` at most 15 words. The whole playbook is read on every turn of a live call, so cut
  anything the agent would do anyway.
- The agent already knows the CSP from their phone number and asks for a CSP ID only when the caller is unknown, and
  it already asks one question at a time and confirms before raising a ticket. Do not repeat those rules.
- Map every call type to exactly one of the agent's category keys. A call type that fits no category goes to
  general_query.
- Skip a category if no call supports it."""


class CallType(BaseModel):
    name: str = Field(description="How CSPs describe it, in a few plain words, e.g. 'withdrawal not reached bank'")
    category: str = Field(description="One of the agent's category keys")
    ask: list[str] = Field(description="The 1-3 things to find out, in the order real RMs asked them")
    do: str = Field(description="What the agent does once it knows: ticket, escalate, or explain a step")
    avoid: str | None = Field(description="A mistake to avoid seen in these calls, else null")


class Playbook(BaseModel):
    call_types: list[CallType]
    general_lessons: list[str] = Field(description="3-6 lessons that apply to every CSP call, from these calls")


def inbound_instances() -> list[dict]:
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
                    out.append({"use_case": uc["label"], "situation": sc["label"], "summary": x["summary"],
                                "rm_actions": x["rm_actions"], "outcome": x["outcome"], "csp_mood": x.get("csp_mood")})
    return out


def render(pb: Playbook, n_calls: int) -> str:
    lines = [f"HOW REAL RMs HANDLE THESE CALLS (learned from {n_calls} real CSP calls; use it to choose the category "
             "and the next question, never to quote figures)"]
    for key in CATEGORIES:
        types = [t for t in pb.call_types if t.category == key]
        if not types:
            continue
        lines.append(f"{key}:")
        for t in types:
            line = f"  - \"{t.name}\": ask {'; then '.join(t.ask)}. Then {t.do}."
            if t.avoid:
                line += f" Avoid: {t.avoid}."
            lines.append(line.replace("..", "."))
    lines.append("Lessons from real calls:")
    lines += [f"  - {g}" for g in pb.general_lessons]
    return "\n".join(lines) + "\n"


def main():
    calls = inbound_instances()
    cats = "\n".join(f"- {k}: {v['label']} (details collected: {', '.join(v['slots']) or 'none'})"
                     for k, v in CATEGORIES.items())
    prompt = f"Agent categories:\n{cats}\n\nReal CSP calls ({len(calls)}):\n{json.dumps(calls, ensure_ascii=False, indent=0)}"
    cmd = ["claude", "-p", "--model", MODEL, "--effort", "high", "--output-format", "json",
           "--no-session-persistence", "--tools", "", "--system-prompt", SYSTEM,
           "--json-schema", json.dumps(Playbook.model_json_schema())]
    with tempfile.TemporaryDirectory() as cwd:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=900, env=_cli_env(), cwd=cwd)
    if r.returncode != 0:
        raise SystemExit(f"claude failed rc={r.returncode}: {r.stderr.strip()[:300]}")
    res = json.loads(r.stdout)
    pb = Playbook.model_validate(res["structured_output"])
    bad = [t.category for t in pb.call_types if t.category not in CATEGORIES]
    if bad:
        raise SystemExit(f"unknown categories from Claude: {bad}")
    OUT.write_text(render(pb, len(calls)))
    (DATA / "playbook.json").write_text(json.dumps(pb.model_dump(), ensure_ascii=False, indent=1))
    print(f"{len(calls)} calls -> {len(pb.call_types)} call types, {OUT} ({len(OUT.read_text())} chars)")


if __name__ == "__main__":
    main()
