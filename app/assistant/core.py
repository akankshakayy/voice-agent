"""The Sahayak assistant: answers from the help docs with citations, opens pages, and proposes actions that run
only after the person confirms (app/assistant/actions.py).

Brain (same switch idea as the console): ASSISTANT_BRAIN = "groq:<model>" (server; tool use) or "claude-code[:model]"
(laptop CLI; JSON steps). Default: the Claude CLI where it is installed, else Groq openai/gpt-oss-120b. A Groq quota
error gives a clear "busy" answer; there is no silent fallback to a weaker model.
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

MAX_STEPS = 4
GROQ_DEFAULT = "openai/gpt-oss-120b"
BUSY = ("The Sahayak assistant is busy right now ({why}). Try again in about {mins} min. "
        "Everything on the page still works as usual.")


def brain() -> str:
    b = os.environ.get("ASSISTANT_BRAIN", "").strip()
    if b:
        return b
    from .. import llm_engine
    return "claude-code:haiku" if llm_engine.cli_available() else f"groq:{GROQ_DEFAULT}"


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
   such fact with the passage's cite in square brackets, e.g. [docs/help/recordings.md#sections]. If the passages do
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
def _groq_step(model: str, messages: list, role: str) -> dict:
    from openai import OpenAI, RateLimitError, APIStatusError
    # Its own Groq account only (decided 20 Dec): Groq limits are per account (100 requests/day per model on the free
    # plan), so sharing the voice agent's key would take live calls' replies
    key = os.environ.get("ASSISTANT_GROQ_API_KEY")
    if not key:
        raise Busy("its own Groq key (ASSISTANT_GROQ_API_KEY) is not set on this server yet", 60)
    client = OpenAI(api_key=key, base_url="https://api.groq.com/openai/v1", timeout=30, max_retries=0)
    try:
        r = client.chat.completions.create(model=model, messages=messages, tools=T.openai_tools(role),
                                           tool_choice="auto", temperature=0.2, max_tokens=800)
    except RateLimitError as e:
        wait = float((e.response.headers.get("retry-after") if e.response is not None else None) or 60)
        daily = any(w in str(e) for w in ("per day", "TPD", "RPD"))
        raise Busy("Groq's free daily limit is used up" if daily else "Groq's free per-minute limit",
                   60 if daily else max(1, round(wait / 60)))
    except APIStatusError as e:
        if e.status_code >= 500:
            raise Busy("Groq is not answering", 2)
        raise
    m = r.choices[0].message
    calls = [{"id": c.id, "name": c.function.name, "args": json.loads(c.function.arguments or "{}")}
             for c in (m.tool_calls or [])]
    return {"say": m.content or "", "calls": calls, "raw": m}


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
        conversation: str | None = None) -> dict:
    t0 = time.time()
    conversation = conversation or uuid.uuid4().hex[:12]
    role = user.get("role") or "pending"
    b = brain()
    prov, _, model = b.partition(":")
    ver = version()
    db.x("INSERT INTO assistant_messages(ts,conversation,user_id,role,page,who,text,version) VALUES(?,?,?,?,?,?,?,?)",
         (time.time(), conversation, user.get("id"), role, page, "user", message[:4000], ver))
    history = db.q("SELECT who, text FROM assistant_messages WHERE conversation=? AND user_id=? ORDER BY id DESC "
                   "LIMIT 9", (conversation, user.get("id")))[::-1][:-1]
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
        if prov == "groq":
            msgs = [{"role": "system", "content": system}] + \
                   [{"role": "user" if h["who"] == "user" else "assistant", "content": h["text"]} for h in history] + \
                   [{"role": "user", "content": first}]
        else:
            sys_cli = system + "\n\n" + CLI_FORMAT + _cli_tools(role)
            convo = [{"who": h["who"], "text": h["text"]} for h in history] + [{"who": "user", "text": first}]
        for step in range(MAX_STEPS):
            out = _groq_step(model or GROQ_DEFAULT, msgs, role) if prov == "groq" else \
                _cli_step(model or "haiku", sys_cli, convo)
            if not out["calls"]:
                result["reply"] = out["say"].strip()
                break
            if prov == "groq":
                msgs.append({"role": "assistant", "content": out["say"] or None, "tool_calls": [
                    {"id": c["id"], "type": "function",
                     "function": {"name": c["name"], "arguments": json.dumps(c["args"])}} for c in out["calls"]]})
            else:
                convo.append({"who": "assistant", "text": json.dumps({"say": out["say"], "tool": {
                    "name": out["calls"][0]["name"], "args": out["calls"][0]["args"]}}, ensure_ascii=False)})
            stop = False
            for c in out["calls"][:1] if prov != "groq" else out["calls"]:
                res = _tool(c["name"], c["args"], user, token, page, conversation, b, ver, result)
                used_tools.append({"tool": c["name"], "args": A.redact(c["args"]), "result": res.get("status")})
                if c["name"] == "search_help" and isinstance(res.get("data"), list):
                    seen_cites |= {p["cite"] for p in res["data"]}
                if prov == "groq":
                    msgs.append({"role": "tool", "tool_call_id": c["id"], "content": _clip(res)})
                else:
                    convo.append({"who": "tool", "text": f"{c['name']} -> {_clip(res)}"})
                stop = stop or res.get("status") in ("proposed", "refused")
            if out["say"]:
                result["reply"] = out["say"].strip()
        else:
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
