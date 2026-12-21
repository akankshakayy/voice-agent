"""The Sahayak assistant: answers from the help docs with citations, opens pages, and proposes actions that run
only after the person confirms (app/assistant/actions.py).

Brain: a chain of free, OpenAI-compatible models tried in order (decided 21 Dec; docs/ASSISTANT_BRAIN.md):
  1. Groq qwen/qwen3.8-27b. Groq's free limits are per model (100 requests/day, 8,000 tokens/min each), so the
     assistant never takes the voice agent's gpt-oss-120b quota (qwen is only the voice agent's fallback). The one
     model nothing else uses, gpt-oss-safeguard-20b, allows 2,000 tokens/min: less than one assistant request.
  2. Groq openai/gpt-oss-20b, 3. Gemini 3.5 Flash, then Flash-Lite (free tier), 4. Ollama on the server (gpt-oss:20b, CPU: slow, so the
     panel says "this may take a minute").
A model that is rate-limited, down or fails a tool call is skipped for a while and the next one answers; the answer
records which model gave it. ASSISTANT_CHAIN overrides the chain; ASSISTANT_BRAIN pins one brain (tests:
"groq:<model>", or "claude-code[:model]" for the laptop CLI). Groq uses ASSISTANT_GROQ_API_KEY when it is set, else
GROQ_API_KEY.
"""
import json
import os
import re
import subprocess
import time
import uuid

from .. import db
from . import actions as A
from . import helpdocs
from . import tools as T

import logging
log = logging.getLogger("eko.assistant")
MAX_STEPS = 5
HISTORY = 8               # earlier messages of this conversation the model sees
GROQ_DEFAULT = "qwen/qwen3.8-27b"
CHAIN_DEFAULT = f"groq:{GROQ_DEFAULT},groq:openai/gpt-oss-20b,gemini:gemini-3.5-flash,gemini:gemini-3.5-flash-lite,ollama:gpt-oss:20b"
OLLAMA_PORT = 11435          # the host's forwarder on this container network's gateway (never 0.0.0.0)
_DOWN: dict[str, float] = {}  # "prov:model" -> skip until (epoch s)
BUSY = ("Sorry, all of the assistant's free AI models are busy right now ({why}). Please try again in a "
        "few minutes. Everything on the page still works as usual.")


def chain() -> list[str]:
    b = os.environ.get("ASSISTANT_BRAIN", "").strip()
    if b:
        return [b]
    c = os.environ.get("ASSISTANT_CHAIN", "").strip()
    if c:
        return [x.strip() for x in c.split(",") if x.strip()]
    from .. import llm_engine
    return ["claude-code:haiku"] if llm_engine.cli_available() else CHAIN_DEFAULT.split(",")


def brain() -> str:
    """The first brain of the chain (a label for results and logs)."""
    return chain()[0]


def ollama_url() -> str:
    """ASSISTANT_OLLAMA_URL, else this container's default gateway (the host) on OLLAMA_PORT."""
    u = os.environ.get("ASSISTANT_OLLAMA_URL", "").strip()
    if u:
        return u.rstrip("/")
    try:
        for line in open("/proc/net/route").read().splitlines()[1:]:
            f = line.split()
            if f[1] == "00000000":
                gw = ".".join(str(int(f[2][i:i + 2], 16)) for i in (6, 4, 2, 0))
                return f"http://{gw}:{OLLAMA_PORT}"
    except OSError:
        pass
    return f"http://127.0.0.1:{OLLAMA_PORT}"


def status() -> dict:
    """For the harness: the chain, which brains are skipped and until when, and what answered today."""
    now = time.time()
    day0 = now - now % 86400
    rows = db.q("SELECT model, COUNT(*) AS n FROM assistant_messages WHERE who='assistant' AND ts>=? GROUP BY model",
                (day0,))
    return {"chain": chain(), "skipped_until": {k: round(v) for k, v in _DOWN.items() if v > now},
            "answers_today_by_brain": {r["model"]: r["n"] for r in rows},
            "groq_key": "ASSISTANT_GROQ_API_KEY" if os.environ.get("ASSISTANT_GROQ_API_KEY") else "GROQ_API_KEY",
            "ollama": ollama_url(), "ollama_reachable": _ollama_up(), "ollama_relay_up": relay_up()}


_OLLAMA_UP = {"t": 0.0, "v": False}


def _ollama_up() -> bool:
    """Is the host's Ollama reachable directly (checked at most once a minute)?"""
    import urllib.request
    if time.time() - _OLLAMA_UP["t"] < 60:
        return _OLLAMA_UP["v"]
    try:
        urllib.request.urlopen(ollama_url() + "/api/version", timeout=2).read()
        v = True
    except Exception:  # noqa: BLE001
        v = False
    _OLLAMA_UP.update(t=time.time(), v=v)
    return v


def version() -> str:
    try:
        from harness.versions import version as v
        return v("assistant")
    except Exception:  # noqa: BLE001 - the version is a label, never a reason to fail
        return "dev"


SYSTEM = """You are the Sahayak assistant inside the Eko Sahayak web app (an AI voice agent for Eko RMs who serve CSPs,
plus recordings, dashboards and admin pages). You help the signed-in person: explain how the app works, open pages,
and do setup tasks through the app's own tools, with THEIR role's permissions only.

The person: {name}, role {role}. They are on page {page}{item}.

Rules:
1. Explain how the app works only from the help passages given to you (HELP) or found with search_help. Cite every
   such fact with the passage's cite in square brackets, e.g. [docs/help/recordings.md#sections], once per paragraph
   or list (not on every line). If the passages do
   not answer it, call search_help again with English keywords (the docs are in English: "forgot password", "escalate
   reasons") before you say "I don't know; the help docs don't cover that" and suggest who could know (an admin or the
   team). Never guess. Facts about one call, recording, ticket or the numbers come only from your read tools' results
   (say which: "call 812's traces show ..."); if a tool gives nothing, say so.
2. To open a page call navigate. Only pages your role can open.
3. To change anything call the tool for it. Calling it only PROPOSES the change: the person sees a card and must click
   Confirm. Never say a change is done until a tool result says executed. One change per answer. Ask for missing
   required values instead of inventing them (ids, phone numbers, names).
4. Sensitive changes (deletes, role changes) also need a second admin's approval; say so.
5. {refuse}
6. Answer in the language of the person's LAST message: English question -> English answer; Hindi or Hinglish ->
   the same. Never another language. Plain words, no secrets ever.
7. Short, but complete: when a help passage gives steps, conditions or what the person will see (file types,
   required columns, what is kept or not done, the result line), include all of them.
Your tools: {tool_names}."""

CLI_FORMAT = """Answer with ONE JSON object only, no other text:
{"say": "what you tell the person (may be empty when you call a tool)", "tool": null or {"name": "...", "args": {}}}
Call at most one tool per answer; you get its result and answer again. Tools (name: kind, description, args schema):
"""


def _cli_tools(role: str) -> str:
    return "\n".join(f"- {k}: {v['kind']}, {v['description']} args={json.dumps(v['params']['properties'])}"
                     for k, v in T.for_role(role).items())


class Busy(Exception):
    def __init__(self, why: str, mins: int):
        super().__init__(why)
        self.why, self.mins = why, mins


# ----------------------------------------------------------------- tools that run here (read-only or local)
def _read(tool: str, args: dict, user: dict, token: str) -> dict | list | str:
    if tool == "search_help":
        return helpdocs.search(args.get("query", ""), k=5)
    if tool == "get_backlog":
        rows = db.q("SELECT COALESCE(status,'?') AS status, COUNT(*) AS n FROM recordings GROUP BY status")
        out = {"recordings_by_status": {r["status"]: r["n"] for r in rows},
               "transcribed_waiting_for_review": db.q(
                   "SELECT COUNT(*) AS n FROM recordings WHERE status='done' AND (summary IS NULL OR summary='')",
                   one=True)["n"]}
        try:
            from .. import recordings
            out["sarvam_redo_left"] = recordings.backfill_status().get("left")
        except Exception:  # noqa: BLE001
            pass
        return out
    if tool == "get_assistant_status":
        st = status()
        st.pop("ollama", None)
        st["memory"] = (f"I see the last {HISTORY} messages of this conversation. 'New chat' (or closing the browser "
                        "tab) starts a fresh one. Every message is also kept in the assistant log for quality review "
                        "by admins; it is not used for learning unless an admin gives feedback on it.")
        return st
    if tool == "list_agents":
        import pathlib
        reg = json.loads((pathlib.Path(__file__).resolve().parents[2] / "harness" / "agents.json").read_text())
        return [{"agent": k, "goal": v.get("goal"), "status": v.get("status"), "runs": v.get("trigger"),
                 "may": v.get("permissions"), "needs_approval": v.get("gated")} for k, v in reg["agents"].items()]
    if tool == "get_test_results":
        return _test_results(args.get("agent"))
    if tool == "give_feedback":
        from .. import feedback
        return feedback.from_assistant(user, args)
    t = T.TOOLS[tool]
    path, rest = A.route_path(tool, args)
    status, body = A.call_route("GET", path, rest, token)
    if status >= 400:
        return {"error": status, "detail": body if isinstance(body, str) else body.get("detail")}
    return A.redact(body)


def _test_results(agent: str | None) -> dict:
    """The harness's latest numbers: accepted baseline, last release-gate verdict, latest stored test runs."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    out = {}
    try:
        reg = json.loads((root / "harness" / "agents.json").read_text())["agents"]
        out["targets"] = {a: {k: v.get("targets") for k, v in (reg[a].get("tests") or {}).items()}
                          for a in reg if not agent or a == agent}
    except Exception:  # noqa: BLE001
        pass
    try:
        base = json.loads((root / "harness" / "baseline.json").read_text())
        out["accepted_baseline"] = base if not agent else {k: v for k, v in base.items() if agent in k or k == agent}
    except Exception:  # noqa: BLE001
        pass
    try:
        lines = (root / "harness" / "releases.jsonl").read_text().strip().splitlines()
        out["last_release_gate"] = json.loads(lines[-1]) if lines else None
    except Exception:  # noqa: BLE001
        pass
    try:
        out["latest_test_runs"] = db.q("SELECT * FROM test_runs ORDER BY id DESC LIMIT 5")
    except Exception:  # noqa: BLE001
        pass
    return json.loads(json.dumps(out, default=str)[:6000]) if len(json.dumps(out, default=str)) <= 6000 else \
        {"note": "trimmed", "data": json.dumps(out, default=str)[:6000]}


def _clip(x) -> str:
    s = json.dumps(x, ensure_ascii=False, default=str)
    return s if len(s) <= 3500 else s[:3500] + "...(trimmed)"


# ----------------------------------------------------------------- one step of the model
def _client(prov: str):
    from openai import OpenAI
    if prov == "groq":
        key = os.environ.get("ASSISTANT_GROQ_API_KEY") or os.environ.get("GROQ_API_KEY")
        return (OpenAI(api_key=key, base_url="https://api.groq.com/openai/v1", timeout=30, max_retries=0)
                if key else None)
    if prov == "gemini":
        key = os.environ.get("GEMINI_API_KEY")
        return (OpenAI(api_key=key, base_url="https://generativelanguage.googleapis.com/v1beta/openai/", timeout=45,
                       max_retries=0) if key else None)
    if prov == "ollama":   # CPU: loading the model can take minutes; the panel polls (app/main.py)
        return OpenAI(api_key="ollama", base_url=ollama_url() + "/v1", timeout=600, max_retries=0)
    return None


GEMINI_SKIP_SIG = {"google": {"thought_signature": "skip_thought_signature_validator"}}
# The Ollama relay (docs/ASSISTANT_BRAIN.md): when the container can't reach the host's Ollama directly, a small
# service on the host long-polls /api/assistant/relay/next over HTTPS, runs the job on the loopback-only Ollama and
# posts the answer back. No port is opened. Jobs live in memory (one worker process).
RELAY: dict = {}          # id -> {"body", "done": Event, "result", "taken": ts|None, "t"}
RELAY_SEEN = {"t": 0.0}   # last time the relay asked for work (it is "up" when seen in the last 2 min)


def relay_up() -> bool:
    return time.time() - RELAY_SEEN["t"] < 120


def relay_next(wait: float = 25.0) -> dict | None:
    """For the relay: the oldest job nobody has taken (long-polls up to `wait` s)."""
    RELAY_SEEN["t"] = time.time()
    end = time.time() + wait
    while True:
        for jid, j in sorted(RELAY.items(), key=lambda kv: kv[1]["t"]):
            if not j["taken"] and not j["done"].is_set():
                j["taken"] = time.time()
                return {"id": jid, "body": j["body"]}
        if time.time() >= end:
            return None
        time.sleep(0.3)
        RELAY_SEEN["t"] = time.time()


def relay_done(jid: str, result: dict) -> bool:
    j = RELAY.get(jid)
    if not j:
        return False
    j["result"] = result
    j["done"].set()
    return True


def _relay_call(body: dict, timeout: float = 900) -> dict:
    import threading
    import uuid as _u
    jid = _u.uuid4().hex[:16]
    j = RELAY[jid] = {"body": body, "done": threading.Event(), "result": None, "taken": None, "t": time.time()}
    try:
        if not j["done"].wait(timeout):
            raise Busy("ollama (via the relay) took too long", 5)
        r = j["result"] or {}
        if r.get("error"):
            raise Busy(f"ollama (via the relay): {str(r['error'])[:120]}", 5)
        return r
    finally:
        RELAY.pop(jid, None)
_WARMED = {"t": 0.0}


def _warm_ollama():
    """Load the server's backup model ahead of need (a cold load takes minutes), at most every 30 min."""
    if time.time() - _WARMED["t"] < 1800 or "ollama:" not in ",".join(chain()) or not _ollama_up():
        return
    _WARMED["t"] = time.time()
    import threading
    import urllib.request
    model = next(b.split(":", 1)[1] for b in chain() if b.startswith("ollama:"))

    def go():
        try:
            urllib.request.urlopen(urllib.request.Request(
                ollama_url() + "/api/generate", json.dumps({"model": model, "keep_alive": "2h"}).encode(),
                {"Content-Type": "application/json"}), timeout=900).read()
        except Exception:  # noqa: BLE001 - warming is best effort
            pass
    threading.Thread(target=go, daemon=True, name="ollama-warm").start()


def _openai_step(prov: str, model: str, messages: list, role: str, no_tools: bool = False) -> dict:
    from openai import APIConnectionError, APIStatusError, APITimeoutError, RateLimitError
    if prov == "ollama" and not _ollama_up():
        if not relay_up():
            raise Busy("ollama is not reachable (no direct route, relay not running)", 2)
        body = {"model": model, "messages": _plain(messages), "temperature": 0.2, "max_tokens": 800,
                **({} if no_tools else {"tools": T.openai_tools(role), "tool_choice": "auto"})}
        m = (_relay_call(body).get("choices") or [{}])[0].get("message") or {}
        calls = [{"id": c.get("id") or f"c{k}", "name": c["function"]["name"],
                  "args": json.loads(c["function"].get("arguments") or "{}") if isinstance(
                      c["function"].get("arguments"), str) else (c["function"].get("arguments") or {}),
                  "extra": None} for k, c in enumerate(m.get("tool_calls") or [])]
        return {"say": m.get("content") or "", "calls": calls}
    client = _client(prov)
    if client is None:
        raise Busy(f"{prov} has no key on this server", 60)
    extra = {"reasoning_effort": "none"} if model.startswith("qwen/") else {}
    if prov != "gemini":   # Gemini's thought signatures (needed by Gemini on the next step) are not for others
        messages = [{k: v for k, v in m.items() if k != "tool_calls"} | (
            {"tool_calls": [{k: v for k, v in c.items() if k != "extra_content"} for c in m["tool_calls"]]}
            if m.get("tool_calls") else {}) for m in messages]
    else:                  # a tool call another model made has no signature: Gemini 3 refuses it without the skip one
        messages = [{k: v for k, v in m.items() if k != "tool_calls"} | (
            {"tool_calls": [c if c.get("extra_content") else {**c, "extra_content": GEMINI_SKIP_SIG}
                            for c in m["tool_calls"]]} if m.get("tool_calls") else {}) for m in messages]
    max_wait = float(os.environ.get("ASSISTANT_RATE_WAIT", "0"))   # 0: any free limit -> the next model at once (21 Dec)
    for attempt in range(3):
        try:
            kw = {} if no_tools else {"tools": T.openai_tools(role), "tool_choice": "auto"}
            r = client.chat.completions.create(model=model, messages=messages, temperature=0.2, max_tokens=800,
                                               **kw, **extra)
            break
        except RateLimitError as e:
            wait = float((e.response.headers.get("retry-after") if e.response is not None else None) or 60)
            daily = any(w in str(e) for w in ("per day", "TPD", "RPD", "quota"))
            if not daily and wait <= max_wait and attempt < 2:
                time.sleep(wait + 0.5)
                continue
            raise Busy(f"{prov}'s free daily limit is used up" if daily else f"{prov}'s free per-minute limit",
                   max(5, min(240, round(wait / 60))) if daily else max(1, round(wait / 60)))
        except (APIConnectionError, APITimeoutError):
            raise Busy(f"{prov} is not answering", 5)
        except APIStatusError as e:
            if e.status_code >= 500 or e.status_code in (401, 403, 404):
                raise Busy(f"{prov} is not answering ({e.status_code})", 10)
            if e.status_code == 413:                                     # larger than the model's free per-minute size
                raise Busy(f"{prov}'s free per-minute size is too small for this question", 0)
            if e.status_code == 400 and "function" in str(e).lower():   # the model wrote a broken tool call
                raise Busy(f"{prov} wrote a broken tool call", 0)
            raise
    m = r.choices[0].message
    calls = [{"id": c.id, "name": c.function.name, "args": json.loads(c.function.arguments or "{}"),
              "extra": (c.model_extra or {}).get("extra_content")} for c in (m.tool_calls or [])]
    return {"say": m.content or "", "calls": calls}


def _plain(messages: list) -> list:
    """Messages without Gemini's extra fields (for Ollama via the relay)."""
    return [{k: v for k, v in m.items() if k != "tool_calls"} | (
        {"tool_calls": [{k: v for k, v in c.items() if k != "extra_content"} for c in m["tool_calls"]]}
        if m.get("tool_calls") else {}) for m in messages]


def _chain_step(brains: list[str], at: int, messages: list, role: str, on_slow=None,
                no_tools: bool = False) -> tuple[dict, int]:
    """One model step from brains[at:], skipping brains marked down; returns (out, index that answered)."""
    last = None
    for i in range(at, len(brains)):
        b = brains[i]
        if _DOWN.get(b, 0) > time.time() and i < len(brains) - 1:
            continue
        prov, _, model = b.partition(":")
        if prov == "ollama" and on_slow:
            on_slow()
        try:
            return _openai_step(prov, model, messages, role, no_tools), i
        except Busy as e:
            last = e
            log.warning("assistant brain %s skipped: %s (for %s min)", b, e.why, e.mins)
            if e.mins:
                _DOWN[b] = time.time() + e.mins * 60
            if prov != "ollama" and e.mins >= 60:
                _warm_ollama()
    # every brain failed: the server's own model is always there (slow, never rate-limited): one more try
    ol = next((j for j in range(at, len(brains)) if brains[j].startswith("ollama:")), None)
    if ol is not None and last is not None and not last.why.startswith("ollama"):
        if on_slow:
            on_slow()
        try:
            return _openai_step("ollama", brains[ol].split(":", 1)[1], messages, role, no_tools), ol
        except Busy as e:
            log.warning("assistant brain %s failed on the last try: %s", brains[ol], e.why)
            last = e
    raise last or Busy("no brain is configured", 5)


def log_health():
    """At start-up: which brains have keys and whether the server's Ollama answers (for eko-deploy logs)."""
    keys = {p: bool(_client(p)) for p in ("groq", "gemini")}
    log.warning("assistant brains: chain=%s keys=%s ollama=%s direct=%s relay=%s", ",".join(chain()), keys,
                ollama_url(), _ollama_up(), relay_up())


def _cli_step(model: str, system: str, convo: list) -> dict:
    from ..llm_engine import _CLI_CWD, _CLI_LEAN, _cli_env, _json_out
    os.makedirs(_CLI_CWD, exist_ok=True)
    prompt = "\n\n".join(f"{m['who'].upper()}: {m['text']}" for m in convo)
    r = subprocess.run(["claude", "-p", prompt, "--model", model, "--system-prompt", system, *_CLI_LEAN,
                        "--max-turns", "1", "--output-format", "text"], capture_output=True, text=True,
                       timeout=90, env=_cli_env(), cwd=_CLI_CWD)
    if r.returncode != 0:
        raise Busy("the Claude CLI failed", 1)
    try:
        out = _json_out(r.stdout)
    except ValueError:
        return {"say": r.stdout.strip()[:1500], "calls": []}
    t = out.get("tool") or None
    return {"say": out.get("say") or "", "calls": [{"id": "c1", "name": t.get("name"), "args": t.get("args") or {}}]
            if isinstance(t, dict) and t.get("name") else []}


# ----------------------------------------------------------------- the conversation
def ask(user: dict, token: str, message: str, page: str = "/", item: dict | None = None,
        conversation: str | None = None, on_slow=None) -> dict:
    t0 = time.time()
    conversation = conversation or uuid.uuid4().hex[:12]
    role = user.get("role") or "pending"
    brains = chain()
    b = brains[0]
    prov, _, model = b.partition(":")
    api = prov != "claude-code"     # every chain brain speaks the OpenAI tool-call format
    at = 0
    ver = version()
    db.x("INSERT INTO assistant_messages(ts,conversation,user_id,role,page,who,text,version) VALUES(?,?,?,?,?,?,?,?)",
         (time.time(), conversation, user.get("id"), role, page, "user", message[:4000], ver))
    history = db.q("SELECT who, text FROM assistant_messages WHERE conversation=? AND user_id=? ORDER BY id DESC "
                   "LIMIT ?", (conversation, user.get("id"), HISTORY + 1))[::-1][:-1]
    passages = helpdocs.search(message, page_path=page, k=4, budget=5000)
    item_s = f" with {item.get('type')} {item.get('id')} open" if item and item.get("id") else ""
    system = SYSTEM.format(name=user.get("name") or "someone", role=role, page=page, item=item_s, refuse=T.REFUSE.replace("{role}", role),
                           tool_names=", ".join(T.for_role(role)))
    first = (f"HELP (passages for this question; cite them):\n{_clip(passages)}\n\n" if passages else
             "HELP: no passage matched this question.\n\n") + f"QUESTION: {message}"
    result = {"conversation": conversation, "reply": "", "citations": [], "navigate": None, "actions": [],
              "brain": b, "version": ver}
    used_tools, seen_cites = [], {p["cite"] for p in passages}
    try:
        if api:
            msgs = [{"role": "system", "content": system}] + \
                   [{"role": "user" if h["who"] == "user" else "assistant", "content": h["text"]} for h in history] + \
                   [{"role": "user", "content": first}]
        else:
            sys_cli = system + "\n\n" + CLI_FORMAT + _cli_tools(role)
            convo = [{"who": h["who"], "text": h["text"]} for h in history] + [{"who": "user", "text": first}]
        for step in range(MAX_STEPS):
            if api:
                out, at = _chain_step(brains, at, msgs, role, on_slow)
                b = result["brain"] = brains[at]
                result.setdefault("brains_used", [])
                if b not in result["brains_used"]:
                    result["brains_used"].append(b)
            else:
                out = _cli_step(model or "haiku", sys_cli, convo)
            if not out["calls"]:
                result["reply"] = out["say"].strip()
                break
            if api:
                msgs.append({"role": "assistant", "content": out["say"] or None, "tool_calls": [
                    {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["args"])},
                     **({"extra_content": c["extra"]} if c.get("extra") else {})} for c in out["calls"]]})
            else:
                convo.append({"who": "assistant", "text": json.dumps({"say": out["say"], "tool": {
                    "name": out["calls"][0]["name"], "args": out["calls"][0]["args"]}}, ensure_ascii=False)})
            stop = False
            for c in out["calls"] if api else out["calls"][:1]:
                res = _tool(c["name"], c["args"], user, token, page, conversation, b, ver, result)
                used_tools.append({"tool": c["name"], "args": A.redact(c["args"]), "result": res.get("status")})
                if c["name"] == "search_help" and isinstance(res.get("data"), list):
                    seen_cites |= {p["cite"] for p in res["data"]}
                if api:
                    msgs.append({"role": "tool", "tool_call_id": c["id"], "content": _clip(res)})
                else:
                    convo.append({"who": "tool", "text": f"{c['name']} -> {_clip(res)}"})
                stop = stop or res.get("status") in ("proposed", "refused")
            if out["say"]:
                result["reply"] = out["say"].strip()
        else:
            if api and not result["reply"]:   # out of steps: answer from what the tools found, no more tool calls
                msgs.append({"role": "user", "content": "Answer the question now from what you found above, "
                             "without more tools. If it is not enough, say what you found and what you could not."})
                out, at = _chain_step(brains, at, msgs, role, on_slow, no_tools=True)
                b = result["brain"] = brains[at]
                result["reply"] = (out["say"] or "").strip()
            result["reply"] = result["reply"] or "Sorry, I couldn't finish that. Try asking in a simpler way."
    except Busy as e:
        result.update(reply=BUSY.format(why=e.why, mins=e.mins), busy=True)
    except Exception as e:  # noqa: BLE001 - the panel always gets an answer
        result.update(reply=f"Sorry, something went wrong in the assistant ({type(e).__name__}).", error=str(e)[:200])
    cites = re.findall(r"\[(docs/help/[\w.\-]+(?:#[\w\-]+)?)\]", result["reply"])
    result["citations"] = [c for c in dict.fromkeys(cites) if c.split("#")[0] in {s.split("#")[0] for s in seen_cites}]
    result["ms"] = round((time.time() - t0) * 1000)
    mid = db.x("INSERT INTO assistant_messages(ts,conversation,user_id,role,page,who,text,citations_json,tools_json,"
               "model,version,ms) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (time.time(), conversation, user.get("id"), role, page, "assistant", result["reply"],
                json.dumps(result["citations"]), json.dumps(used_tools, ensure_ascii=False), b, ver, result["ms"]))
    result["message_id"] = mid
    result["tools"] = used_tools
    return result


def _tool(name: str, args: dict, user: dict, token: str, page: str, conversation: str, b: str, ver: str,
          result: dict) -> dict:
    role = user.get("role") or "pending"
    t = T.TOOLS.get(name)
    if not t or role not in t["roles"]:
        A.propose(user, name, args, page, conversation, b, ver)       # logged as refused
        return {"status": "refused", "why": f"{name} is not available to the {role} role. Tell the person plainly."}
    if t["kind"] == "navigate":
        if name == "start_voice_sample_upload":
            url = T.nav_url("admin", {"tab": "voice-samples"}, role)
        else:
            url = T.nav_url(args.get("page", ""), args.get("filters"), role)
        if not url:
            return {"status": "refused", "why": "that page is not open to this role"}
        result["navigate"] = url
        return {"status": "opened", "url": url}
    if t["kind"] in ("change", "sensitive"):
        try:
            c = A.propose(user, name, args, page, conversation, b, ver)
        except ValueError as e:
            return {"status": "error", "why": str(e)}
        if c.get("status") == "proposed":
            result["actions"].append(c)
            return {"status": "proposed", "summary": c["summary"],
                    "note": "Shown to the person as a card with Confirm/Cancel. NOT done yet. " +
                            ("After Confirm another admin must approve it. " if t["kind"] == "sensitive" else "")}
        return {"status": "refused", "why": c.get("summary")}
    try:
        return {"status": "ok", "data": _read(name, args, user, token)}
    except Exception as e:  # noqa: BLE001
        return {"status": "error", "why": f"{type(e).__name__}: {str(e)[:150]}"}
