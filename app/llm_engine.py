"""LLM-powered conversation engine (Claude, or a free OpenAI-compatible provider like Groq or Gemini).

Every turn the model is forced to call a single `agent_turn` tool, so its output
is always structured: the spoken reply + intent + extracted details + the next
action. The orchestrator (agent.py) applies hard safety rules on top.
"""
import contextvars
import json
import logging
import os
import re
import shutil
import tempfile
import time
from contextlib import contextmanager

from . import misheard, spoken
from .taxonomy import CATEGORIES, SLOT_LABELS, INTENT_CONFIDENCE_MIN

log = logging.getLogger("eko.llm_engine")

_APP = os.path.dirname(__file__)
_PLAYBOOK_FILES = {"inbound": [os.path.join(_APP, "playbook_inbound.md"), os.path.join(_APP, "playbook.md")],
                   "outbound": [os.path.join(_APP, "playbook_outbound.md")]}


def playbook(direction: str = "inbound") -> str:
    """Built from real RM calls by finetune/build_playbook.py: only the part for this call's direction, so the prompt
    stays short. AGENT_PLAYBOOK=off runs without it for comparison."""
    mode = os.environ.get("AGENT_PLAYBOOK", "on").lower()
    if mode == "off":
        return ""
    files = _PLAYBOOK_FILES.get(direction, _PLAYBOOK_FILES["inbound"])
    if mode == "legacy":   # the old 43-call playbook, to compare against
        files = [os.path.join(_APP, "playbook.md")] if direction == "inbound" else []
    for path in files:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return f.read()
    return ""


# Per-tier token accounting (estimate: ~4 chars per token)
def _estimate_tokens(text: str) -> int:
    """Simple token estimation: ~4 chars = 1 token. For real accounting, use tiktoken."""
    return max(1, len(str(text)) // 4)

MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-haiku-4-5")
CLI_MODEL = os.environ.get("CLAUDE_CLI_MODEL", "haiku")   # the Claude CLI brain: fastest that got A-C right (step 3)

# Tokens the LLM really used (from the API's own usage numbers), added up per model while count_usage() is open.
# Used for the per-call token and cost figures on the recordings page.
_usage = contextvars.ContextVar("llm_usage", default=None)


def record_usage(model: str | None, tokens_in: int | None, tokens_out: int | None):
    u = _usage.get()
    if u is None:
        return
    m = u.setdefault(model or "unknown", {"input": 0, "output": 0, "requests": 0})
    m["input"] += int(tokens_in or 0)
    m["output"] += int(tokens_out or 0)
    m["requests"] += 1


@contextmanager
def count_usage():
    """with count_usage() as used: ... -> used = {model: {"input", "output", "requests"}} for the calls inside."""
    used = {}
    token = _usage.set(used)
    try:
        yield used
    finally:
        _usage.reset(token)

# Free OpenAI-compatible providers. Each needs only its own API key.
PROVIDERS = {
    "groq": {"label": "Groq", "key_env": "GROQ_API_KEY", "base_url": "https://api.groq.com/openai/v1",
             # Comma-separated fallback chain: each model has its own free-tier rate limit
             "model": os.environ.get("GROQ_MODEL", "qwen/qwen3.8-27b,openai/gpt-oss-120b,openai/gpt-oss-20b")},
    "gemini": {"label": "Gemini", "key_env": "GEMINI_API_KEY",
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
               "model": os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")},
    "claude-code": {"label": "Claude Code", "key_env": None, "model": "claude-code"},  # No key needed, uses CLI
    # Self-hosted Ollama (OpenAI-compatible; no key). OLLAMA_URL is the server's address as seen by the app
    "ollama": {"label": "Ollama", "key_env": None, "base_url": os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/") + "/v1",
               "model": "gpt-oss:20b"},
}

# The live agent's Groq chain (separate from GROQ_MODEL, which recordings review and reports use, so the two
# don't share a model's daily token limit): gpt-oss-120b with low reasoning effort, qwen3.8-27b as the fallback.
AGENT_GROQ_MODEL = os.environ.get("AGENT_GROQ_MODEL", "openai/gpt-oss-120b,qwen/qwen3.8-27b")
# Per-model reasoning effort: gpt-oss "thinks" before every answer unless told to keep it low.
REASONING = {"openai/gpt-oss-120b": "low", "openai/gpt-oss-20b": "low", "qwen/qwen3.8-27b": "none"}

# The brains the call console can pick for a call. A brain id is "<provider>:<model>" (one model, no fallback chain,
# so manual comparisons are fair); the bare provider ids ("groq", "claude-code") stay valid for the server default.
BRAINS = {"groq": "Groq", "claude-code": "Claude CLI", "gemini": "Gemini API", "ollama": "Ollama (self-hosted)",
          "claude": "Claude API", "rules": "Rules"}
CLI_MODELS = ["haiku", "sonnet"]
GEMINI_BRAIN_MODELS = [m.strip() for m in os.environ.get("GEMINI_BRAIN_MODELS", "gemma-4-31b-it").split(",") if m.strip()]
# Models whose free daily quota ran out today: {"groq:<model>": (until, message)}, set by the engines
QUOTA_OUT: dict[str, tuple[float, str]] = {}
_OLLAMA = {"at": 0.0, "models": [], "why": ""}


def cli_available() -> bool:
    """The Claude CLI is used only on the laptop, for the owner's own testing (its subscription login is for
    individual use, not a service): never on the server."""
    return bool(shutil.which("claude")) and os.environ.get("CLAUDE_CLI_BRAIN", "on").lower() != "off" \
        and not os.environ.get("SAHAYAK_SERVER")


def claude_api_on() -> bool:
    """The Claude API brain needs a key configured for this app on purpose (CLAUDE_API_BRAIN=on), not a key that
    happens to be in someone's shell."""
    return bool(os.environ.get("ANTHROPIC_API_KEY")) and os.environ.get("CLAUDE_API_BRAIN", "off").lower() == "on"


def ollama_models(max_age: float = 60) -> tuple[list[str], str]:
    """Models in the self-hosted Ollama that can call tools (embedding models left out), or why none can be listed."""
    if time.time() - _OLLAMA["at"] < max_age:
        return _OLLAMA["models"], _OLLAMA["why"]
    import httpx
    base = PROVIDERS["ollama"]["base_url"][:-3]
    try:
        tags = httpx.get(f"{base}/api/tags", timeout=2).json().get("models") or []
        models = [m["name"] for m in tags if "tools" in (m.get("capabilities") or ["tools"])
                  and "embed" not in m["name"] and "bge" not in m["name"]]
        why = "" if models else f"no model with tool calling in Ollama at {base}"
    except Exception as e:
        models, why = [], f"Ollama not reachable at {base} ({type(e).__name__})"
    _OLLAMA.update(at=time.time(), models=sorted(m.removesuffix(":latest") for m in models), why=why)
    return _OLLAMA["models"], _OLLAMA["why"]


def _quota_why(bid: str) -> str:
    until, msg = QUOTA_OUT.get(bid, (0, ""))
    return f"daily quota used up ({msg})" if until > time.time() else ""


def available_brains(all_: bool = False) -> list[dict]:
    """Every brain candidate, one per model: {id, label, model, available, why}. all_=False: only the runnable ones."""
    out = []

    def add(bid, model, why=""):
        prov = bid.split(":", 1)[0]
        why = why or _quota_why(bid)
        out.append({"id": bid, "label": BRAINS[prov], "provider": prov, "model": model, "available": not why,
                    "why": why})

    cli_why = "" if cli_available() else (
        "not on the server (Claude CLI is for the owner's own testing on the laptop)" if os.environ.get("SAHAYAK_SERVER")
        else "Claude CLI not installed")
    for m in CLI_MODELS:
        add(f"claude-code:{m}", m, cli_why)
    for m in AGENT_GROQ_MODEL.split(","):
        add(f"groq:{m.strip()}", m.strip(), "" if os.environ.get("GROQ_API_KEY") else "no GROQ_API_KEY")
    for m in GEMINI_BRAIN_MODELS:
        add(f"gemini:{m}", m, "" if os.environ.get("GEMINI_API_KEY") else "no GEMINI_API_KEY")
    models, why = ollama_models()
    for m in models:
        add(f"ollama:{m}", m)
    if not models:
        add("ollama:-", "gpt-oss:20b, qwen2.5:7b", why)
    add(f"claude:{MODEL}", MODEL, "" if claude_api_on() else "no ANTHROPIC_API_KEY configured for this app")
    add("rules", "rules-v1")
    return out if all_ else [b for b in out if b["available"]]


def brain_ok(bid: str) -> tuple[bool, str]:
    """Can this brain id run here? (False, why) if not. Bare provider ids are the server's default chains."""
    if bid in ("groq", "claude-code", "gemini", "claude", "rules"):
        legacy = {"groq": bool(os.environ.get("GROQ_API_KEY")), "claude-code": cli_available(),
                  "gemini": bool(os.environ.get("GEMINI_API_KEY")), "claude": claude_api_on(),
                  "rules": True}
        return (True, "") if legacy[bid] else (False, f"{BRAINS[bid]} is not available here")
    b = next((x for x in available_brains(all_=True) if x["id"] == bid), None)
    if b is None:
        return False, f"unknown brain {bid}"
    return b["available"], b["why"]

INTENTS = list(CATEGORIES.keys()) + ["unknown"]

AGENT_TURN_TOOL = {
    "name": "agent_turn",
    "description": "Return the agent's next spoken reply and its structured understanding of the call so far.",
    "input_schema": {
        "type": "object",
        "properties": {
            "reply": {"type": "string",
                      "description": "What the agent says next, read aloud by a voice. Short (max 2 sentences), "
                                     "polite, in the call language and script given in the instructions."},
            "understood": {"type": "boolean",
                           "description": "False if the caller's last message was unclear, garbled or off-topic."},
            "language": {"type": "string", "enum": ["hi", "hinglish", "en", "other"]},
            "intent": {"type": "string", "enum": INTENTS},
            "use_case": {"type": "string",
                         "description": "Card id from USE CASES for what the caller is talking about now; 'off_tree' "
                                        "if the topic is in no card; 'unknown' if not clear yet."},
            "other_use_cases": {"type": "array", "items": {"type": "string"},
                                "description": "Other card ids the caller raised in this call, still to handle."},
            "intent_confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "slots": {"type": "object", "additionalProperties": {"type": "string"},
                      "description": "All issue details collected so far (cumulative), using the slot keys listed."},
            "sentiment": {"type": "string", "enum": ["positive", "neutral", "frustrated", "angry"]},
            "action": {"type": "string",
                       "enum": ["continue", "create_ticket", "escalate", "resolved_by_agent", "end_call"]},
            "escalation_reason": {"type": "string", "description": "Only when action=escalate; at most 12 words."},
            "summary": {"type": "string",
                        "description": "English summary of the issue for the RM's ticket, at most 20 words."},
            "open_items": {"type": "array", "description": "Everything still pending (cumulative), see OPEN ITEMS.",
                           "items": {"type": "object", "properties": {
                               "item": {"type": "string", "description": "What is pending, in short English"},
                               "owner": {"type": "string", "enum": ["CSP", "RM", "Eko"]},
                               "due": {"type": "string", "description": "By when, if said; else empty"}},
                               "required": ["item", "owner"]}},
        },
        "required": ["reply", "understood", "intent", "intent_confidence", "slots", "action", "sentiment"],
    },
}


def _language_rules(lang: str | None) -> str:
    from .tts import ACKS
    if lang == "en":
        return ("LANGUAGE: The caller chose English. Reply only in simple, clear Indian English, even if the caller "
                "mixes in Hindi words. Address them respectfully (e.g. 'Ramesh ji'). Start every reply with exactly "
                f"one of these short sentences: {' / '.join(ACKS['en-IN'])}")
    return ("LANGUAGE: The caller chose Hindi. Write every reply in Hindi using DEVANAGARI script - it is read "
            "aloud by a Hindi voice, and Roman-script Hindi is mispronounced. Keep banking/app terms in English "
            "letters as people say them: DMT, AePS, transaction ID, UTR, OTP, KYC, app, ticket, RM, bank, UPI. "
            "Use 'जी' and 'आप'. You are a woman: use feminine first-person forms (समझ गई, कर रही हूँ, नोट कर लेती हूँ). "
            "Address the CSP with the respectful plural (आप ... करेंगे, बताइए); never guess their gender from the name. "
            "Example: 'समझ गई जी, DMT transfer fail हुआ है। कृपया transaction ID बताइए।' "
            "Never write Hindi in Roman script. If the caller asks to switch to English, reply in English. "
            f"Start every reply with exactly one of these short sentences: {' / '.join(ACKS['hi-IN'])}")


# Phone calls (app/callflow.py): every word of the answer is waiting time, and the card's own questions are already audio
LIVE_CALL = """- LIVE PHONE CALL. Reply = the short acknowledgement, then at most one short sentence only if it helps (sympathy, or
  an answer you are allowed to give), then the NEXT question copied WORD FOR WORD from CALL STATE. Do not repeat what the
  caller said, do not say what you noted: the system reads the details back at the end.
- TWO PROBLEMS: when the caller raised more than one and the last message is about the other one (naming it, or giving its
  details), set use_case to THAT one now and put the earlier one in other_use_cases. The caller chooses which goes first.
- Answer JSON with only: reply, understood, use_case, action, sentiment, slots (only NEW or CHANGED details, in the
  caller's own words), and when they apply: other_use_cases, escalation_reason, intent ("fraud_report" for fraud only),
  open_items (only a new commitment or document), summary (only when action is not continue). Leave every other key out.
"""


def _first_name(name: str | None) -> str:
    # Real CSP/RM records stay on our server: the LLM provider only ever sees a first name and the CSP code.
    return (name or "").split()[0] if (name or "").strip() else ""


def _system_prompt(state: dict, split: bool = False, with_playbook: bool = True):
    """Return (system_prompt_text, tier_tokens_dict) for token accounting.

    Tier structure for context accounting:
    - HIGH (fixed): Instructions, categories, slot definitions, language rules, style
    - MEDIUM (variable): CSP context (tickets, name, code, RM)
    - LOW (grows): Call history
    - OUTPUT: Model's response size budget
    """
    outbound = state.get("direction") == "outbound"
    purpose = state.get("purpose") or "support"
    cats = "\n".join(
        f"- {k}: {v['label']} | required details: {', '.join(v['slots']) or 'none'} | priority {v['priority']}"
        + (" | ALWAYS escalate" if v.get("always_escalate") else "")
        + (" | self-serve: answer from the CSP's ticket list, action=resolved_by_agent" if v.get("self_serve") else "")
        for k, v in CATEGORIES.items()
        if not v.get("outbound_only") or (outbound and k == purpose))

    # split=True (the Claude CLI session): the fixed part becomes the session's system prompt and everything that
    # changes during a call (language, CSP context, current understanding) is sent with each turn instead.
    lang_rules = "LANGUAGE: given with each turn (CALL STATE)." if split else _language_rules(state.get("lang"))
    slot_keys = ", ".join(f"{k} ({v})" for k, v in SLOT_LABELS.items())
    misheard_hint = misheard.hint()

    use_cards = cards_on()
    if use_cards and not outbound:
        job = """YOUR JOB ON THIS CALL
1. Identify the use case from USE CASES below (set use_case to its id). As soon as the caller's words point to a use
   case, pick the closest one, even if unsure: you can change it on a later turn. use_case=unknown only when there is
   no topic at all yet (a greeting, a garbled line). A caller can raise several: handle the current one, list the
   rest in other_use_cases. A topic in no card at all: use_case=off_tree.
2. CALL STATE tells you the card for the current use case: its details in order, which are KNOWN, and the NEXT one
   to ask. Record every detail the caller gives in slots. Ask exactly ONE question per reply, never a known detail.
3. When CALL STATE says all required details are in, take the end step it names, with one short closing sentence.
4. Escalate (action=escalate, give escalation_reason) at once when the CSP is angry, asks for a person or their RM,
   reports fraud, mis-selling or harassment, threatens to close the centre or go to the police or bank.
5. Never improvise an answer you were not given. Unclear message: understood=false and ask them to repeat once."""
    elif outbound:
        from .taxonomy import OUTBOUND_PURPOSES
        goal = OUTBOUND_PURPOSES.get(purpose, OUTBOUND_PURPOSES["support"])
        job = f"""YOU CALLED THIS CSP. Purpose: {goal['label']}. The system has already greeted them and said why you are
calling (any figures in it were computed and spoken by the system).
1. {goal['goal']}
2. If the CSP raises a problem of their own, handle it with the categories below: collect its details one
   question at a time, read back a short summary, and after they confirm -> action=create_ticket.
3. Escalate (action=escalate, give escalation_reason) when the CSP asks for their RM, is angry, or you cannot make
   progress.
4. When the purpose is done (commitment noted, follow-up answered) and nothing else is open, thank them briefly
   -> action=end_call. Never state counts, amounts or targets yourself."""
    else:
        job = """YOUR JOB ON THIS CALL
1. Understand the CSP's issue and classify it into exactly one category below.
2. Collect the required details for that category, ONE question at a time.
3. Once all details are present, read back a very short summary and ask the CSP to confirm.
4. After the CSP confirms -> action=create_ticket (the system will tell them the ticket number).
5. Escalate (action=escalate, give escalation_reason) when: the CSP asks for a human/their RM, the CSP is
   angry, the issue is suspected fraud, the issue is outside these categories, or you cannot make progress.
6. For ticket_status questions, answer from the CSP's existing tickets below -> action=resolved_by_agent.
7. If the caller only says thanks/bye with no issue -> action=end_call."""

    # TIER 1: System instructions (fixed per version)
    tier_high = f"""You are "Eko Sahayak", a voice assistant that answers and makes phone calls on behalf of
Eko Relationship Managers (RMs). You talk to CSPs (Customer Service Points - retailers/shopkeepers who
offer Eko services like DMT money transfer, AePS cash withdrawal, BBPS bill payment and recharge).

{job}
OPEN ITEMS: keep `open_items` as the full, cumulative list of everything still pending after this call: each with
what is pending, who owns it (CSP, RM or Eko) and by when if a date or time was said. A ticket you raise, a
commitment the CSP makes, a document to send, a callback promised: each is an open item. Drop an item once it is done.

CATEGORIES
{cats}

{_cards_menu() if use_cards else (playbook("outbound" if outbound else "inbound") if with_playbook else "")}
DETAIL (SLOT) KEYS: {slot_keys}{chr(10) + "When CALL STATE shows a use-case card, use the CARD's detail keys instead (its SLOTS line)." if use_cards else ""}
Record in `slots` EVERY detail the caller has stated anywhere in the call, starting with their very first
message - e.g. "I deposited 10000 by NEFT, UTR 412398765432" -> amount=10000, payment_mode=NEFT,
utr_or_ref=412398765432. Use exactly these keys with just the value. Never ask for a detail already given.
If the CSP says they do not know a transaction ID / UTR, store "not known" and move on.

STYLE: You are speaking on a phone line. Replies must be 1-2 short sentences, warm and respectful.
{lang_rules}
No markdown, lists or emojis. Never ask for OTP, PIN, password or Aadhaar number. Never promise a refund
amount or timeline you do not know - say the RM team will check.
Never say a ticket number yourself - when you set action=create_ticket the system reads out the real number.
If the last message was unclear or garbled, set understood=false and politely ask them to repeat.
{misheard_hint}
"""

    # TIER 2: CSP context (variable but smaller)
    csp = state.get("csp") or {}
    tickets = state.get("csp_tickets") or []
    tlist = "\n".join(f"  - {t['ticket_no']}: {t['category']} | status {t['status']} | {t['summary']}"
                      for t in tickets) or "  (none)"
    tier_medium = f"""CALL CONTEXT
- Direction: {state.get('direction')} | Purpose: {state.get('purpose')}
- CSP: {_first_name(csp.get('name')) or 'UNKNOWN - ask for CSP ID'} ({csp.get('csp_code', '-')})
- RM: {_first_name(state.get('rm_name')) or '-'}
- CSP's recent tickets:
{tlist}
"""
    if outbound and purpose == "slab_target" and csp.get("id"):
        from .outbound import slab_status
        st = slab_status(csp["id"])
        if st:
            tier_medium += (f"- Slab status (already spoken by the system; do not repeat figures): slab {st['slab']}, "
                            f"next {st['next_slab'] or 'none'}, still needed {json.dumps(st['needed'])}, "
                            f"{st['days_left']} days left this month\n")
    if state.get("open_items"):
        tier_medium += f"- Open items so far: {json.dumps(state['open_items'], ensure_ascii=False)}\n"

    # TIER 3: Current state (grows with each turn)
    slots = {k: v for k, v in (state.get("slots") or {}).items() if not k.startswith("_")}
    if state.get("control_text"):
        tier_medium += f"{state['control_text']}\n"
    if state.get("examples_text"):
        tier_medium += f"{state['examples_text']}\n"
    tier_low = f"""- Current understanding: intent={state.get('intent')} confidence={state.get('intent_confidence')} details={json.dumps(slots, ensure_ascii=False)}
- Confirmation already asked: {'yes' if (state.get('slots') or {}).get('_asked') == '_confirm' else 'no'}
- Intent confidence below {INTENT_CONFIDENCE_MIN} means you should ask a clarifying question instead of guessing.
"""

    if state.get("flow_json"):
        tier_low += LIVE_CALL
    if split:
        return tier_high, f"CALL STATE\n{_language_rules(state.get('lang'))}\n{tier_medium}{tier_low}"
    prompt = tier_high + tier_medium + tier_low

    # Token accounting per tier
    tier_tokens = {
        "system": _estimate_tokens(tier_high),
        "context": _estimate_tokens(tier_medium),
        "history": _estimate_tokens(tier_low),
        "output": 150,  # conservative estimate for response
    }

    return prompt, tier_tokens


def cards_on() -> bool:
    """AGENT_CARDS=off runs the old playbook prompt, for comparison."""
    return os.environ.get("AGENT_CARDS", "on").lower() != "off"


def _cards_menu() -> str:
    from . import cards
    return "USE CASES (id: title | what CSPs typically say):\n" + cards.menu() + "\n"


def _build_messages(state: dict, user_text: str) -> list[dict]:
    messages = [{"role": "user", "content": "[Call connected]"}]
    for turn in state.get("history", []):
        role = "assistant" if turn["role"] == "agent" else "user"
        if messages[-1]["role"] == role:  # keep strict alternation
            messages[-1]["content"] += "\n" + turn["text"]
        else:
            messages.append({"role": role, "content": turn["text"]})
    if messages[-1]["role"] == "user":
        messages[-1]["content"] += "\n" + user_text
    else:
        messages.append({"role": "user", "content": user_text})
    return messages


ID_SLOTS = ("txn_id", "utr_or_ref")
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def normalize_id(value: str) -> str:
    """IDs read out in pieces come back as "TXN 482-913-577" or "४१२ ३९८"; joined up they match the real ID.
    Anything that isn't an ID once joined ("not known") is left alone."""
    joined = "".join(str(value).translate(_DEVANAGARI_DIGITS).split()).replace("-", "").replace(".", "").upper()
    return joined if len(joined) >= 6 and joined.isalnum() and any(ch.isdigit() for ch in joined) else str(value).strip()


def _clean_slots(raw) -> dict:
    """Models sometimes garble a key ("payment_mode NEFT"); map it back to the slot it starts with."""
    out = {}
    for k, v in (raw if isinstance(raw, dict) else {}).items():
        if v in (None, ""):
            continue
        key = str(k).strip()
        if key not in SLOT_LABELS:
            key = next((s for s in SLOT_LABELS if key.lower().startswith(s)), key)
        out[key] = normalize_id(v) if key in ID_SLOTS else str(v).strip()
    # Speech-to-text bends names ("NAFT", "EMS", "FBI"): map them onto the known payment modes and banks
    if out.get("payment_mode"):
        out["payment_mode"] = spoken.canonical_mode(out["payment_mode"])
    if out.get("bank_name"):
        out["bank_name"] = spoken.canonical_bank(out["bank_name"])
    return out


def _ack_first(reply: str) -> str:
    """'समझ गई जी, wallet...' -> 'समझ गई जी। wallet...': the acknowledgement becomes its own, already-synthesised
    sentence, so the caller hears it at once while the rest is synthesised."""
    from .tts import ACKS
    r = (reply or "").strip()
    for ack in ACKS["hi-IN"] + ACKS["en-IN"]:
        base = ack.rstrip("।.")
        for sep in (",", " -", "!", ";"):
            if r.startswith(base + sep):
                return f"{ack} {r[len(base) + len(sep):].strip()}"
    return r


def _clean_items(raw, prev) -> list[dict]:
    """The model's cumulative open-items list; if it sent none, the call keeps the ones it had."""
    if not isinstance(raw, list):
        return prev or []
    out = []
    for x in raw:
        if isinstance(x, dict) and str(x.get("item") or "").strip():
            out.append({"item": str(x["item"]).strip()[:200], "owner": str(x.get("owner") or "RM")[:10],
                        "due": str(x.get("due") or "").strip()[:60]})
    return out[:10]


def _parse(out: dict, state: dict, engine: str, latency: float, tin: int, tout: int, model: str | None = None) -> dict:
    slots = _clean_slots(out.get("slots"))
    prev = state.get("slots") or {}
    merged = {**{k: v for k, v in prev.items() if not k.startswith("_")}, **slots}
    reply_l = (out.get("reply") or "").lower()
    if out.get("action") == "continue" and any(w in reply_l for w in ("confirm", "raise kar", "sahi hai", "सही है",
                                                                      "raise कर", "shall i raise", "is that correct")):
        merged["_asked"] = "_confirm"
    intent = out.get("intent", "unknown")
    live, items = bool(state.get("flow_json")), out.get("open_items")
    if live and isinstance(items, list):                 # a live call sends only new items: keep the earlier ones
        old = state.get("open_items") or []
        items = old + [x for x in items if isinstance(x, dict) and x.get("item") not in [o.get("item") for o in old]]
    return {
        "engine": engine,
        "reply": _ack_first(out.get("reply", "")),
        "understood": bool(out.get("understood", True)),
        "language": out.get("language", "hinglish"),
        "intent": intent if intent in INTENTS else "unknown",
        "use_case": str(out.get("use_case") or "unknown"),
        "other_use_cases": [str(x) for x in (out.get("other_use_cases") or []) if x],
        "intent_confidence": float(out.get("intent_confidence") or (0.9 if live and out.get("intent") else 0)),
        "slots": merged,
        "sentiment": out.get("sentiment", "neutral"),
        "action": out.get("action", "continue"),
        "escalation_reason": out.get("escalation_reason"),
        "summary": out.get("summary"),
        "open_items": _clean_items(items, state.get("open_items")),
        "latency_ms": round(latency, 1),
        "input_tokens": tin,
        "output_tokens": tout,
        "model": model,
    }


class ClaudeEngine:
    name = "claude"

    def __init__(self, api_key: str | None = None, model: str = MODEL):
        import anthropic
        self.client = anthropic.Anthropic(api_key=api_key or os.environ.get("ANTHROPIC_API_KEY"))
        self.model = model

    def decide(self, state: dict, user_text: str) -> dict:
        t0 = time.perf_counter()
        system, tier_tokens = _system_prompt(state)
        messages = _build_messages(state, user_text)
        resp = self.client.messages.create(
            model=self.model,
            max_tokens=600,
            system=system,
            messages=messages,
            tools=[AGENT_TURN_TOOL],
            tool_choice={"type": "tool", "name": "agent_turn"},
        )
        latency = (time.perf_counter() - t0) * 1000
        block = next(b for b in resp.content if b.type == "tool_use")
        d = _parse(dict(block.input), state, self.name, latency, resp.usage.input_tokens, resp.usage.output_tokens,
                   self.model)
        d["trace"] = {"system": system, "messages": messages, "raw": dict(block.input), "tier_tokens": tier_tokens}
        return d


def _compat_tool() -> dict:
    """agent_turn in OpenAI function format. Slots get explicit properties because some
    providers (Gemini) reject an object schema with no properties."""
    params = json.loads(json.dumps(AGENT_TURN_TOOL["input_schema"]))
    params["properties"]["slots"] = {
        "type": "object", "description": params["properties"]["slots"]["description"],
        "properties": {k: {"type": "string", "description": v} for k, v in SLOT_LABELS.items()}}
    return {"type": "function", "function": {"name": AGENT_TURN_TOOL["name"],
                                             "description": AGENT_TURN_TOOL["description"], "parameters": params}}


def _salvage(failed: str | None) -> dict | None:
    """agent_turn arguments from a rejected tool call's generated text, when it holds a usable reply."""
    if not failed:
        return None
    try:
        data = json.loads(failed[failed.index("{"):failed.rindex("}") + 1])
    except ValueError:
        return None
    for d in (data, data.get("arguments"), data.get("parameters")) if isinstance(data, dict) else ():
        if isinstance(d, str):
            try:
                d = json.loads(d)
            except ValueError:
                continue
        if isinstance(d, dict) and isinstance(d.get("reply"), str) and d["reply"].strip() and d.get("action"):
            return d
    return None


class OpenAICompatEngine:
    """Groq / Gemini through their OpenAI-compatible APIs (free tiers, rate-limited).

    The model setting can be a comma-separated chain. When one model hits its rate limit
    the turn goes straight to the next one (no waiting), and that model is skipped until
    its limit resets. A model that answers without calling the tool also hands over to the
    next one. If every model fails, the error falls through to the rules engine.
    """

    def __init__(self, provider: str, models: str | None = None):
        from openai import OpenAI
        cfg = PROVIDERS[provider]
        self.name = provider
        self.models = [m.strip() for m in (models or cfg["model"]).split(",") if m.strip()]
        self.model = self.models[0]
        self.client = OpenAI(api_key=os.environ.get(cfg["key_env"]) if cfg["key_env"] else "none",
                             base_url=cfg["base_url"], timeout=120 if provider == "ollama" else 30 if provider == "gemini"
                             else 15, max_retries=0)
        self.tool = _compat_tool()
        self._cooldown: dict[str, float] = {}
        self._no_effort: set[str] = set()

    def decide(self, state: dict, user_text: str) -> dict:
        from openai import BadRequestError, RateLimitError
        # Groq's free tier allows 8,000 tokens a minute per model; with the playbook (~1,700 tokens) a turn is ~4,000,
        # so two turns a minute exhaust a model and the rules engine answers. GROQ_PLAYBOOK=on puts it back.
        system, tier_tokens = _system_prompt(state, with_playbook=os.environ.get("GROQ_PLAYBOOK", "off") == "on")
        messages = [{"role": "system", "content": system}] + _build_messages(state, user_text)
        now = time.time()
        ready = [m for m in self.models if self._cooldown.get(m, 0) <= now] or self.models[-1:]
        t0 = time.perf_counter()
        for i, model in enumerate(ready):
            try:
                kw = {"reasoning_effort": REASONING[model]} if model in REASONING and model not in self._no_effort else {}
                try:
                    resp = self.client.chat.completions.create(
                        model=model,
                        max_tokens=900,
                        temperature=0.3,
                        messages=messages,
                        tools=[self.tool],
                        tool_choice={"type": "function", "function": {"name": "agent_turn"}},
                        **kw,
                    )
                except BadRequestError as e:
                    if not kw or "reasoning" not in str(e).lower():
                        raise
                    self._no_effort.add(model)   # this model doesn't take the setting: ask again without it
                    resp = self.client.chat.completions.create(
                        model=model, max_tokens=900, temperature=0.3, messages=messages, tools=[self.tool],
                        tool_choice={"type": "function", "function": {"name": "agent_turn"}})
                break
            except RateLimitError as e:
                wait = float(e.response.headers.get("retry-after", 20)) if e.response is not None else 20
                self._cooldown[model] = time.time() + min(max(wait, 5), 60)
                text = str(e)
                if "per day" in text or "RPD" in text or "TPD" in text or "quota" in text.lower():
                    QUOTA_OUT[f"{self.name}:{model}"] = (time.time() + 3600, "free tier, resets daily")
                if i == len(ready) - 1:
                    raise
            except BadRequestError as e:
                # The model answered without calling agent_turn, called it by a wrong name ("agent Turn",
                # "agent_thinking": gpt-oss on Groq, intermittent) or broke its schema. Use what it generated if
                # that holds a reply; else ask the same model once more, then the next one.
                msg = str(e).lower()
                if not ("tool_use_failed" in msg or "tool call validation" in msg):
                    raise
                out = _salvage((e.body or {}).get("failed_generation") if isinstance(e.body, dict) else None)
                if out:
                    d = _parse(out, state, self.name, (time.perf_counter() - t0) * 1000, 0, 0, model)
                    d["trace"] = {"system": system, "messages": messages[1:], "raw": out, "tier_tokens": tier_tokens}
                    return d
                try:
                    resp = self.client.chat.completions.create(
                        model=model, max_tokens=900, temperature=0.3, messages=messages, tools=[self.tool],
                        tool_choice={"type": "function", "function": {"name": "agent_turn"}}, **kw)
                    if resp.choices[0].message.tool_calls:
                        break
                except (BadRequestError, RateLimitError):
                    pass
                if i == len(ready) - 1:
                    raise
        latency = (time.perf_counter() - t0) * 1000
        calls = resp.choices[0].message.tool_calls
        if not calls:
            raise ValueError("model returned no agent_turn tool call")
        out = json.loads(calls[0].function.arguments)
        usage = resp.usage
        d = _parse(out, state, self.name, latency,
                   usage.prompt_tokens if usage else 0, usage.completion_tokens if usage else 0, model)
        d["trace"] = {"system": system, "messages": messages[1:], "raw": out, "tier_tokens": tier_tokens}
        return d


def provider() -> str | None:
    """Which LLM to use: LLM_PROVIDER if set, else first available.

    claude-code needs no API key (uses Claude Code CLI).
    Others: groq, gemini, claude (require API keys).
    """
    want = os.environ.get("LLM_PROVIDER", "auto").lower()
    if want == "claude-code":
        return "claude-code" if cli_available() else None   # never on the server
    keys = {"groq": "GROQ_API_KEY", "gemini": "GEMINI_API_KEY", "claude": "ANTHROPIC_API_KEY"}
    if want in keys:
        return want if os.environ.get(keys[want]) else None
    # auto: try claude-code first (no key needed), then others with keys
    if want == "auto":
        # The server image has no Claude Code CLI; picking it there made every LLM call fail
        cli = ["claude-code"] if cli_available() else []
        providers = cli + [p for p, env in keys.items() if os.environ.get(env) and (p != "claude" or claude_api_on())]
        return next(iter(providers), None)
    return None


def model_for(p: str | None) -> str:
    if p and ":" in p:
        return p.split(":", 1)[1]
    if p == "claude":
        return MODEL
    if p == "claude-code":
        return "claude-code"
    return PROVIDERS[p]["model"].split(",")[0].strip() if p in PROVIDERS else "rules-v1"


def label_for(p: str | None) -> str:
    if p and ":" in p:
        return BRAINS.get(p.split(":", 1)[0], p)
    if p == "claude-code":
        return "Claude CLI"
    if p == "claude":
        return "Claude"
    return PROVIDERS[p]["label"] if p in PROVIDERS else "Rules"


def _cli_env() -> dict:
    env = os.environ.copy()
    for k in ("ANTHROPIC_API_KEY", "GROQ_API_KEY", "GEMINI_API_KEY"):   # the CLI uses its own login, never a key
        env.pop(k, None)
    env["MAX_THINKING_TOKENS"] = "0"   # otherwise Haiku "thinks" for 600-6000 tokens a turn: 80-90% of its time
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    return env


_CLI_CWD = os.path.join(tempfile.gettempdir(), "sahayak-cli")   # empty folder: no CLAUDE.md or project to read
# One plain model call: our prompt replaces Claude Code's own system prompt; no tools, MCP servers, plugins,
# settings, slash commands or saved sessions.
# Thinking off: MAX_THINKING_TOKENS=0 alone did not stop it (Haiku still thought for 170-420 tokens a turn); this
# setting together with low effort does (0 thinking tokens, about half the output, measured 12 Dec 2026).
_CLI_LEAN = ["--tools", "", "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands",
             "--no-session-persistence", "--settings", '{"alwaysThinkingEnabled": false}', "--effort", "low"]


def _json_out(text: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.split("```")[1]
        text = text[4:] if text.startswith("json") else text
    i, j = text.find("{"), text.rfind("}")
    body = text[i:j + 1] if i >= 0 else text
    for _ in range(12):
        try:
            return json.loads(body, strict=False)   # strict=False: raw newlines in strings
        except json.JSONDecodeError as e:
            # The usual break: an unescaped quote inside a Hindi reply ("...कहा "ठीक है"..."). Escape the quote just
            # before where parsing failed and try again.
            k = body.rfind('"', 0, e.pos)
            if k <= 0 or body[k - 1] == "\\":
                raise
            body = body[:k] + '\\"' + body[k + 1:]
    return json.loads(body, strict=False)


class SessionEnded(RuntimeError):
    """The CLI process is gone (not slow): a fresh one can answer the same turn."""


class CliSession:
    """One long-running `claude -p` (stream-json in and out) for one call: Claude Code starts once, while the
    greeting plays, and every turn after that is one model request (about 1 s instead of 6-15 s)."""

    def __init__(self, system: str, model: str):
        import queue
        import subprocess
        import threading
        os.makedirs(_CLI_CWD, exist_ok=True)
        self.system, self.model, self.lock = system, model, threading.Lock()
        self.proc = subprocess.Popen(
            ["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
             "--include-partial-messages", "--model", model, "--system-prompt", system, *_CLI_LEAN],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1,
            env=_cli_env(), cwd=_CLI_CWD)
        self.lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.used = time.time()

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    closed = False

    def alive(self) -> bool:
        return not self.closed and self.proc.poll() is None

    def ask(self, text: str, timeout: float = float(os.environ.get("CLAUDE_CLI_TIMEOUT", "20")), on_reply=None) -> str:
        """on_reply(text): called as soon as the answer's "reply" field is complete, before the rest is written."""
        import queue
        sofar = ""
        with self.lock:
            self.used = time.time()
            if not self.alive():                       # closed while this turn waited for the lock
                raise SessionEnded("Claude CLI session ended")
            self.proc.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n")
            self.proc.stdin.flush()
            end = time.time() + timeout
            while True:
                try:
                    line = self.lines.get(timeout=max(0.05, end - time.time()))
                except queue.Empty:
                    self.close()
                    raise TimeoutError(f"Claude CLI gave no answer in {timeout:.0f} s")
                if line is None:
                    raise SessionEnded("Claude CLI session ended")
                try:
                    m = json.loads(line)
                except ValueError:
                    continue
                if on_reply and m.get("type") == "stream_event":
                    sofar += ((m.get("event") or {}).get("delta") or {}).get("text") or ""
                    if (r := re.search(r'"reply"\s*:\s*("(?:[^"\\]|\\.)*")\s*,', sofar)):
                        try:
                            on_reply(json.loads(r.group(1)))
                        except Exception:
                            pass
                        on_reply = None
                if m.get("type") == "result":
                    if m.get("is_error"):
                        raise RuntimeError(f"Claude CLI error: {str(m.get('result'))[:200]}")
                    return m.get("result") or ""

    def close(self):
        self.closed = True
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.kill()
        except Exception:
            pass


_sessions: dict = {}
_sessions_lock = __import__("threading").Lock()
SPARE_SESSION = os.environ.get("CLAUDE_CLI_SPARE", "0") == "1"   # voice calls: a second warm session per call
MAX_SESSIONS = int(os.environ.get("CLAUDE_CLI_SESSIONS", "4"))


def _session_for(call_id, system: str, model: str) -> "CliSession":
    with _sessions_lock:
        s = _sessions.get(call_id)
        if s and s.alive() and s.lock.locked() and SPARE_SESSION:
            # still busy with an answer the caller has already talked past: the call's second session takes this one
            call_id = f"{call_id}b"
        s = _sessions.get(call_id)
        if s and s.alive() and s.system == system and s.model == model:
            return s
        if s:
            s.close()
        while len(_sessions) >= MAX_SESSIONS:          # the least recently used call gives its session up
            old = min(_sessions, key=lambda k: _sessions[k].used)
            _sessions.pop(old).close()
        s = _sessions[call_id] = CliSession(system, model)
        return s


def end_session(call_id):
    with _sessions_lock:
        both = [_sessions.pop(k, None) for k in (call_id, f"{call_id}b")]
    for s in both:
        if s:
            s.close()


class ClaudeCodeEngine:
    """The user's own Claude Code CLI as the agent's brain (no API key; its own login).

    CLAUDE_CLI_MODE:
      session (default): one long-running CLI per call, started while the greeting plays (prewarm)
      lean:   a fresh `claude -p` per turn, but with our prompt only and no tools/settings/MCP
      legacy: the original `claude -p "<everything>"` with Claude Code's full start-up
    """
    name = "claude-code"

    def __init__(self, mode: str | None = None, model: str | None = None):
        self.mode = (mode or os.environ.get("CLAUDE_CLI_MODE", "session")).lower()
        self.model = model or CLI_MODEL

    def _instructions(self) -> str:
        schema = json.dumps(AGENT_TURN_TOOL["input_schema"])
        return f"Reply with one JSON object only (no markdown, no other text) matching this schema:\n{schema}"

    def prewarm(self, state: dict):
        """Start the call's CLI session and send it a first, throw-away request so the model's prompt is cached."""
        if self.mode != "session" or not state.get("id"):
            return
        fixed, _ = _system_prompt(state, split=True)
        s = _session_for(state["id"], f"{fixed}\n\n{self._instructions()}", self.model)
        try:
            s.ask("[Warm-up before the call starts. Reply {} only.]", timeout=30)
        except Exception:
            end_session(state["id"])
        if SPARE_SESSION:
            with _sessions_lock:
                b = _sessions[f"{state['id']}b"] = CliSession(s.system, self.model)
            try:
                b.ask("[Warm-up before the call starts. Reply {} only.]", timeout=30)
            except Exception:
                pass

    early_reply = True                # decide() takes on_reply

    def decide(self, state: dict, user_text: str, on_reply=None) -> dict:
        import subprocess
        messages = _build_messages(state, user_text)
        msg_str = json.dumps(messages, ensure_ascii=False)
        t0, out_text = time.perf_counter(), ""
        try:
            if self.mode == "session" and state.get("id"):
                fixed, turn_part = _system_prompt(state, split=True)
                system = f"{fixed}\n\n{self._instructions()}"
                tier_tokens = {"system": _estimate_tokens(fixed), "context": _estimate_tokens(turn_part),
                               "history": _estimate_tokens(msg_str), "output": 150}
                # The whole transcript goes with every turn: the call log is the truth, not the session's memory
                # (the orchestrator sometimes speaks for the agent: escalations, language switches)
                text = (f"{turn_part}\nTRANSCRIPT SO FAR (authoritative; ignore earlier messages in this session):\n"
                        f"{msg_str}\n\nReply to the caller's last message as JSON.")
                sess = _session_for(state["id"], system, self.model)
                try:
                    out_text = sess.ask(text, on_reply=on_reply)
                except (SessionEnded, BrokenPipeError):
                    log.warning("Claude CLI session was gone, starting a new one")
                    sess = _session_for(state["id"], system, self.model)
                    out_text = sess.ask(text, on_reply=on_reply)
                model = self.model
                try:
                    _json_out(out_text)
                except ValueError:                     # not JSON (seen 5 times in 92 test calls): ask once more
                    log.warning("Claude CLI answer was not JSON, asking again: %r", (out_text or "")[:300])
                    out_text = sess.ask("Your last answer was not a valid JSON object. Reply to the caller's last "
                                        "message again, as the JSON object only, nothing else.")
            else:
                system, tier_tokens = _system_prompt(state)
                if self.mode == "lean":
                    cmd = ["claude", "-p", f"MESSAGES: {msg_str}\n\nUSER: {user_text}", "--model", self.model,
                           "--system-prompt", f"{system}\n\n{self._instructions()}", *_CLI_LEAN,
                           "--max-turns", "1", "--output-format", "text"]
                    model = self.model
                else:
                    cmd = ["claude", "-p", f"{system}\n\nMESSAGES: {msg_str}\n\nUSER: {user_text}\n\n"
                                           f"{self._instructions()}"]
                    model = "claude-code"
                os.makedirs(_CLI_CWD, exist_ok=True)
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=20, env=_cli_env(),
                                   cwd=_CLI_CWD if self.mode == "lean" else "/tmp")
                if r.returncode != 0:
                    raise RuntimeError(f"claude CLI error: {r.stderr[:200]}")
                out_text = r.stdout
            out = _json_out(out_text)
        except ValueError as e:
            raise RuntimeError(f"ClaudeCodeEngine failed: {e}; answer was {(out_text or '')[:200]!r}")
        except Exception as e:
            raise RuntimeError(f"ClaudeCodeEngine failed: {e}")
        latency = (time.perf_counter() - t0) * 1000
        d = _parse(out, state, self.name, latency, 0, 0, model)
        d["trace"] = {"system": system, "messages": messages, "raw": out, "tier_tokens": tier_tokens}
        return d


def make_engine(p: str):
    """p: a provider ("groq": the agent's chain) or "<provider>:<model>" (that one model only)."""
    prov, _, model = p.partition(":")
    if prov == "claude":
        return ClaudeEngine(model=model) if model else ClaudeEngine()
    if prov == "claude-code":
        return ClaudeCodeEngine(model=model or None)
    if prov == "groq" and not model:
        return OpenAICompatEngine(prov, AGENT_GROQ_MODEL)
    return OpenAICompatEngine(prov, model or None)
