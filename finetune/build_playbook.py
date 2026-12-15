"""Step 6 of the fine-tuning data: turn the real calls into the playbook the live agent reads on every turn.

Uses the FULL use-case tree (data/finetune/tree.json: every use case, call and instance) with learning_set.json,
and splits it by who started the call:
- inbound  (CSP, customer or another caller rang the RM): app/playbook_inbound.md, per issue category
- outbound (the RM or Eko rang the CSP): app/playbook_outbound.md, per outbound purpose (slab target reminder,
  pending documents, follow-up, ...), including what CSPs push back with and how real RMs answered
The agent is given only the part that matches the call's direction, so the prompt stays short.

Claude writes both through the user's own Claude Code CLI. Nothing personal goes in: the learning set is already
name-free and the prompt forbids amounts, dates, IDs, names and places from real calls.

    .venv/bin/python -m finetune.build_playbook
"""
import json
import pathlib
import subprocess
import tempfile

from pydantic import BaseModel, Field

from app.taxonomy import CATEGORIES, OUTBOUND_PURPOSES
from finetune.extract_calls import _cli_env

DATA = pathlib.Path("data/finetune")
OUT_IN = pathlib.Path("app/playbook_inbound.md")
OUT_OUT = pathlib.Path("app/playbook_outbound.md")
MODEL = "opus"
# Who started the call (learning_set "raised_by"): the RM, Eko or bank-side staff -> outbound; everyone else inbound
OUTBOUND_BY = {"RM", "Eko caller", "Colleague", "Counterpart"}

RULES = """Rules for what you write:
- Ground every point in the given calls. Do not invent Eko policy, timelines, limits or fees.
- Never include amounts, counts, dates, IDs, phone numbers, places or names from the calls. General words only.
- The agent must never ask for OTP, PIN, password or Aadhaar number, and never promise a refund or a timeline.
- Short, imperative lines a phone agent can act on. English. Every `ask` item is one short question; every `do` is at
  most 30 words; every `avoid` at most 15 words. This text is read on every turn of a live call: cut anything the
  agent would do anyway (it already asks one question at a time and confirms before raising a ticket)."""

AGENT_CAN = """The agent can only: ask questions, note details and open items, explain simple process steps, read out
the CSP's existing tickets, raise a ticket for the RM team, or hand the call to the RM (escalate). It cannot look
anything up, check balances, map devices, reset passwords or move money."""

SYSTEM_IN = f"""You write the INBOUND playbook for "Eko Sahayak", a phone agent that answers calls from CSPs
(shopkeepers who offer Eko services) on behalf of their Relationship Manager (RM). You are given how real RMs handled
real calls that CSPs (or their customers) started. {AGENT_CAN} Translate what real RMs did into what this agent
should do.

{RULES}
- Map every call type to exactly one of the agent's category keys. A call type that fits no category goes to
  general_query. Skip a category if no call supports it."""

SYSTEM_OUT = f"""You write the OUTBOUND playbook for "Eko Sahayak", a phone agent that CALLS CSPs (shopkeepers who
offer Eko services) on behalf of their Relationship Manager (RM). You are given how real RMs handled calls that the RM
or Eko started (some are bank-side or internal calls about the same targets: use them only for why it matters). {AGENT_CAN}

For a slab target reminder the system itself speaks the CSP's exact slab status and the remaining enrolments per
scheme before the agent's first turn; the agent never states figures. Its job is to get a commitment (what, by when),
handle push-back the way real RMs did, and record the commitment as an open item with a date.

{RULES}
- Map every call type to exactly one of the outbound purpose keys. Skip a purpose if no call supports it.
- `pushback` lists what CSPs actually said back (few eligible customers, accounts not opening, shop was closed, ...)
  and how real RMs answered, e.g. offering the substitute scheme.
- How the agent runs these calls (a blind review of test calls found these failures; write the playbook to prevent
  them): ONE short question per turn, never a two-part "how many and by when" question. Never ask again what the CSP
  already answered; if an answer is unclear, rephrase once in simpler words, then move on. Keep EVERY scheme or
  document still pending in view; never narrow the talk to one scheme. If the CSP is ill, confused or upset:
  acknowledge it, explain in one simple line what is needed and why, and ask for a smaller commitment. If the CSP's
  own counts differ from what the system said, do not argue: note it for the RM. If someone else holds the CSP's
  documents (a coordinator, the branch), ask when the CSP will have them back. Every call ends with a commitment the
  agent repeats back, what and by which date, recorded as an open item for the CSP with that date; if the CSP will
  not commit, say the RM will call and record that."""


class CallType(BaseModel):
    name: str = Field(description="How CSPs describe it, in a few plain words, e.g. 'withdrawal not reached bank'")
    category: str = Field(description="One of the agent's category keys")
    ask: list[str] = Field(description="The 1-3 things to find out, in the order real RMs asked them")
    do: str = Field(description="What the agent does once it knows: ticket, escalate, or explain a step")
    avoid: str | None = Field(description="A mistake to avoid seen in these calls, else null")


class InboundPlaybook(BaseModel):
    call_types: list[CallType]
    general_lessons: list[str] = Field(description="3-6 lessons that apply to every inbound call, from these calls")


class Pushback(BaseModel):
    csp_says: str = Field(description="What the CSP says back, a few words")
    respond: str = Field(description="How real RMs answered, at most 25 words")


class OutboundType(BaseModel):
    name: str = Field(description="The situation in a few plain words")
    purpose: str = Field(description="One of the outbound purpose keys")
    ask: list[str] = Field(description="The 1-3 things to ask, in the order real RMs asked them")
    pushback: list[Pushback] = Field(description="What CSPs pushed back with and the RM's answer (0-4)")
    do: str = Field(description="How the call ends: what is recorded as an open item, ticket or escalation")
    avoid: str | None = Field(description="A mistake to avoid seen in these calls, else null")


class OutboundPlaybook(BaseModel):
    call_types: list[OutboundType]
    general_lessons: list[str] = Field(description="3-5 lessons for every outbound call, from these calls")


def _extracted() -> dict:
    """Instances from the full extraction (data/finetune/extracted/<call>.json), keyed "<call>.<index>" like the tree."""
    out = {}
    for f in (DATA / "extracted").glob("*.json"):
        e = json.loads(f.read_text()).get("extraction") or {}
        for i, u in enumerate(e.get("use_cases") or []):
            out[f"{f.stem}.{i}"] = {**u, "csp_mood": e.get("csp_mood")}
    return out


def instances() -> tuple[list[dict], list[dict], dict]:
    # The 491-call extraction the current tree was built from; the old learning set (66 calls, Nov) only fills gaps
    learn = {x["instance_id"]: x for x in json.loads((DATA / "learning_set.json").read_text())}
    learn.update(_extracted())
    tree = json.loads((DATA / "tree.json").read_text())["tree"]["use_cases"]
    inbound, outbound, counts = [], [], {"use_cases": 0, "calls": set(), "instances": 0}
    for uc in tree:
        counts["use_cases"] += uc["id"] != "not_business"
        for sc in uc.get("sub_cases", []):
            for ssc in sc.get("sub_sub_cases", []):
                for iid in ssc.get("instances", []):
                    x = learn.get(iid)
                    if not x:
                        continue
                    counts["instances"] += 1
                    counts["calls"].add(iid.split(".")[0])
                    row = {"use_case": uc["label"], "situation": sc["label"], "detail": ssc["label"],
                           "summary": x["summary"], "rm_actions": x["rm_actions"], "outcome": x["outcome"],
                           "csp_mood": x.get("csp_mood")}
                    (outbound if (x.get("raised_by") or "") in OUTBOUND_BY else inbound).append(row)
    counts["calls"] = len(counts["calls"])
    return inbound, outbound, counts


def _claude(system: str, prompt: str, schema: type[BaseModel]) -> BaseModel:
    cmd = ["claude", "-p", "--model", MODEL, "--effort", "high", "--output-format", "json",
           "--no-session-persistence", "--tools", "", "--system-prompt", system,
           "--json-schema", json.dumps(schema.model_json_schema())]
    with tempfile.TemporaryDirectory() as cwd:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=900, env=_cli_env(), cwd=cwd)
    if r.returncode != 0:
        raise SystemExit(f"claude failed rc={r.returncode}: {r.stderr.strip()[:300]}")
    return schema.model_validate(json.loads(r.stdout)["structured_output"])


def render_inbound(pb: InboundPlaybook, n: int) -> str:
    lines = [f"HOW REAL RMs HANDLE CALLS FROM CSPs (learned from {n} real inbound call parts; use it to choose the "
             "category and the next question, never to quote figures)"]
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


def render_outbound(pb: OutboundPlaybook, n: int) -> str:
    lines = [f"HOW REAL RMs RUN CALLS TO CSPs (learned from {n} real outbound call parts; never quote figures: the "
             "system speaks any figures itself)"]
    for key in OUTBOUND_PURPOSES:
        types = [t for t in pb.call_types if t.purpose == key]
        if not types:
            continue
        lines.append(f"{key}:")
        for t in types:
            line = f"  - \"{t.name}\": ask {'; then '.join(t.ask)}."
            if t.pushback:
                line += " If the CSP says " + "; if ".join(f"\"{p.csp_says}\": {p.respond.rstrip('.')}"
                                                         for p in t.pushback) + "."
            line += f" Then {t.do}."
            if t.avoid:
                line += f" Avoid: {t.avoid}."
            lines.append(line.replace("..", "."))
    lines.append("Lessons from real outbound calls:")
    lines += [f"  - {g}" for g in pb.general_lessons]
    return "\n".join(lines) + "\n"


def main():
    import sys
    only_out = "--only-outbound" in sys.argv          # rebuild just the outbound half; the inbound file is kept
    inbound, outbound, counts = instances()
    cats = "\n".join(f"- {k}: {v['label']} (details collected: {', '.join(v['slots']) or 'none'})"
                     for k, v in CATEGORIES.items())
    purposes = "\n".join(f"- {k}: {v['label']}" for k, v in OUTBOUND_PURPOSES.items())
    if only_out:
        pin = InboundPlaybook.model_validate(json.loads((DATA / "playbook.json").read_text())["inbound"])
    else:
        pin = _claude(SYSTEM_IN, f"Agent categories:\n{cats}\n\nReal inbound calls ({len(inbound)}):\n"
                                 f"{json.dumps(inbound, ensure_ascii=False, indent=0)}", InboundPlaybook)
    bad = [t.category for t in pin.call_types if t.category not in CATEGORIES]
    if bad:
        raise SystemExit(f"unknown categories from Claude: {bad}")
    pout = _claude(SYSTEM_OUT, f"Outbound purposes:\n{purposes}\n\nReal outbound calls ({len(outbound)}):\n"
                               f"{json.dumps(outbound, ensure_ascii=False, indent=0)}", OutboundPlaybook)
    bad = [t.purpose for t in pout.call_types if t.purpose not in OUTBOUND_PURPOSES]
    if bad:
        raise SystemExit(f"unknown purposes from Claude: {bad}")
    if not only_out:
        OUT_IN.write_text(render_inbound(pin, len(inbound)))
    OUT_OUT.write_text(render_outbound(pout, len(outbound)))
    (DATA / "playbook.json").write_text(json.dumps({"inbound": pin.model_dump(), "outbound": pout.model_dump(),
                                                    "source": counts}, ensure_ascii=False, indent=1))
    print(f"tree: {counts['use_cases']} use cases, {counts['calls']} calls, {counts['instances']} instances")
    print(f"inbound: {len(inbound)} instances -> {len(pin.call_types)} call types, {OUT_IN} ({len(OUT_IN.read_text())} chars)")
    print(f"outbound: {len(outbound)} instances -> {len(pout.call_types)} call types, {OUT_OUT} ({len(OUT_OUT.read_text())} chars)")


if __name__ == "__main__":
    main()
