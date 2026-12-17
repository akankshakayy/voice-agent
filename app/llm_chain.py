"""The open-model LLM chain for recordings: Gemma 4 (Gemini API) -> gpt-oss-20b on Groq (docs/LLM_REVIEW_SWITCH.md).

On Gemini models one request does the whole job for an RM call: the review (speakers, outcome, details, short summary)
and the detailed summary together, because free quota (requests per day) is the bottleneck. Groq, last in the chain,
keeps the old way: a review request, then the summary in parts (its free tier takes only a few thousand tokens a
minute).

Limits: each model's requests and tokens per minute are paced from RECORDINGS_LLM_LIMITS (or learned from the 429s
Google sends). A model whose daily quota is used up is skipped until its reset. When every model is out, RateLimited
carries the time until the first reset: the queue pauses and nothing counts as a failed try.

Nothing here is used until GEMINI_FLASH_MODEL (and GEMMA_MODEL) are set: the model IDs come from Google AI Studio,
not from code.
"""
import json
import logging
import os
import re
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from . import llm_engine

log = logging.getLogger("eko.llm_chain")
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
SARVAM_URL = "https://api.sarvam.ai/v1/chat/completions"     # OpenAI-style; "sarvam:sarvam-105b" in the chain
PACIFIC = ZoneInfo("America/Los_Angeles")      # Gemini's free daily quota resets at midnight Pacific time
MAX_TRANSCRIPT_CHARS = 120_000                  # Gemini takes the whole call; far below its context


class RateLimited(Exception):
    def __init__(self, message: str, wait: float = 60, quota: bool = False):
        super().__init__(message)
        self.wait, self.quota = wait, quota          # quota=True: every model's daily allowance is used up


def chain() -> list[str]:
    """['gemini:<flash id>', 'gemini:<gemma id>', 'groq'] from the settings. Gemini only with its key and IDs."""
    if os.environ.get("RECORDINGS_LLM_CHAIN"):
        return [m.strip() for m in os.environ["RECORDINGS_LLM_CHAIN"].split(",") if m.strip()]
    out = []
    if os.environ.get("GEMINI_API_KEY"):
        out += [f"gemini:{m}" for m in (os.environ.get("GEMINI_FLASH_MODEL"), os.environ.get("GEMMA_MODEL")) if m]
    if os.environ.get("GROQ_API_KEY"):
        out.append("groq")
    return out


def enabled() -> bool:
    """True when the chain starts with a Gemini model; otherwise recordings keep the old Groq-only path."""
    c = chain()
    return bool(c) and c[0].split(":", 1)[0] in ("gemini", "sarvam", "openai")


# ---------------------------------------------------------------- pacing and quotas
def _limits() -> dict:
    """{"<model>": {"rpm": 10, "tpm": 250000, "rpd": 250}} from RECORDINGS_LLM_LIMITS (JSON); learned values win."""
    try:
        conf = json.loads(os.environ.get("RECORDINGS_LLM_LIMITS") or "{}")
    except ValueError:
        conf = {}
    return {m: {**conf.get(m, {}), **_learned.get(m, {})} for m in set(conf) | set(_learned)}


_lock = threading.Lock()
_calls: dict[str, deque] = {}          # model -> deque of (time, tokens) in the last minute
_day: dict[str, tuple[str, int]] = {}  # model -> (quota day, requests that day)
_out_until: dict[str, float] = {}      # model -> when its daily quota resets (set by a daily 429)
_learned: dict[str, dict] = {}         # limits read from Google's 429 details


def _next_reset(model: str, now: float) -> float:
    if model.startswith("gemini:"):
        t = datetime.fromtimestamp(now, PACIFIC)
        return (t.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp() + 60
    t = datetime.fromtimestamp(now, ZoneInfo("UTC"))
    return (t.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp() + 60


def _quota_day(model: str, now: float) -> str:
    tz = PACIFIC if model.startswith("gemini:") else ZoneInfo("UTC")
    return datetime.fromtimestamp(now, tz).strftime("%Y-%m-%d")


def wait_for(model: str, tokens: int, now: float | None = None) -> float:
    """Seconds until this model may take a request of about `tokens` tokens (0 = now). inf = out for the day."""
    now = now or time.time()
    lim = _limits().get(model.split(":", 1)[-1], {}) or _limits().get(model, {})
    with _lock:
        if _out_until.get(model, 0) > now:
            return float("inf")
        day, n = _day.get(model, ("", 0))
        if lim.get("rpd") and day == _quota_day(model, now) and n >= lim["rpd"]:
            _out_until[model] = _next_reset(model, now)
            return float("inf")
        q = _calls.setdefault(model, deque())
        while q and q[0][0] <= now - 60:
            q.popleft()
        waits = [0.0]
        if lim.get("rpm") and len(q) >= lim["rpm"]:
            waits.append(q[len(q) - lim["rpm"]][0] + 60 - now)
        if lim.get("tpm") and q and sum(t for _, t in q) + tokens > lim["tpm"]:
            used, need = sum(t for _, t in q), tokens
            for ts, t in q:                              # wait until enough of the minute's tokens have aged out
                used -= t
                if used + need <= lim["tpm"]:
                    waits.append(ts + 60 - now)
                    break
        return max(waits)


def _count(model: str, tokens: int, now: float | None = None):
    now = now or time.time()
    with _lock:
        _calls.setdefault(model, deque()).append((now, tokens))
        day, n = _day.get(model, ("", 0))
        today = _quota_day(model, now)
        _day[model] = (today, (n if day == today else 0) + 1)


def mark_out_for_day(model: str, now: float | None = None):
    now = now or time.time()
    with _lock:
        _out_until[model] = _next_reset(model, now)
    log.warning("%s: free daily quota used up; skipped until %s", model,
                datetime.fromtimestamp(_out_until[model]).strftime("%Y-%m-%d %H:%M"))


def status() -> dict:
    now = time.time()
    return {m: {"requests_today": _day.get(m, ("", 0))[1] if _day.get(m, ("",))[0] == _quota_day(m, now) else 0,
                "out_until": _out_until.get(m) if _out_until.get(m, 0) > now else None} for m in chain()}


# ---------------------------------------------------------------- Gemini API (native, not the OpenAI layer)
class _ModelLimit(Exception):
    def __init__(self, wait: float, daily: bool):
        self.wait, self.daily = wait, daily


_TOOLS_UNSUPPORTED: set[str] = set()   # models that refused function calling: asked for plain JSON instead


def _gemini_schema(s):
    """JSON schema -> the subset Gemini's function declarations accept."""
    if isinstance(s, dict):
        return {k: _gemini_schema(v) for k, v in s.items() if k in
                ("type", "properties", "items", "enum", "description", "required", "minimum", "maximum")}
    if isinstance(s, list):
        return [_gemini_schema(x) for x in s]
    return s


def _parse_429(model: str, body: dict) -> _ModelLimit:
    """Google says which quota ran out (per minute or per day) and its size: learn it, and wait as told."""
    wait, daily = 60.0, False
    for d in (body.get("error") or {}).get("details") or []:
        if d.get("@type", "").endswith("RetryInfo"):
            m = re.match(r"([\d.]+)s", d.get("retryDelay", ""))
            wait = float(m.group(1)) + 1 if m else wait
        for v in d.get("violations") or []:
            qid, val = v.get("quotaId", ""), v.get("quotaValue")
            key = "rpd" if "PerDay" in qid else "tpm" if "Token" in qid else "rpm" if "PerMinute" in qid else None
            if key and val:
                _learned.setdefault(model.split(":", 1)[-1], {})[key] = int(val)
            daily = daily or "PerDay" in qid
    return _ModelLimit(wait, daily)


def gemini_call(model_id: str, system: str, user: str, tool: dict, max_tokens: int = 16000,
                client: httpx.Client | None = None) -> tuple[dict, dict]:
    """One request to a Gemini-API model, forced to answer with `tool`'s arguments. Returns (arguments, usage).
    Models without function calling (Gemma) get the schema in the prompt and answer in JSON."""
    key = os.environ["GEMINI_API_KEY"]
    use_tools = model_id not in _TOOLS_UNSUPPORTED and not model_id.startswith("gemma")
    for _ in range(2):
        body = {"contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {"temperature": 0, "maxOutputTokens": max_tokens}}
        if use_tools:
            body["systemInstruction"] = {"parts": [{"text": system}]}
            body["tools"] = [{"functionDeclarations": [{"name": tool["name"], "description": tool["description"],
                                                        "parameters": _gemini_schema(tool["parameters"])}]}]
            body["toolConfig"] = {"functionCallingConfig": {"mode": "ANY", "allowedFunctionNames": [tool["name"]]}}
        else:
            body["contents"][0]["parts"][0]["text"] = (
                f"{system}\n\nAnswer with one JSON object only (no other text), matching this JSON schema for "
                f"\"{tool['name']}\":\n{json.dumps(tool['parameters'], ensure_ascii=False)}\n\n{user}")
        c = client or httpx.Client(timeout=float(os.environ.get("GEMINI_TIMEOUT", "120")))
        try:
            resp = c.post(GEMINI_URL.format(model=model_id), json=body, headers={"x-goog-api-key": key})
        finally:
            if client is None:
                c.close()
        data = resp.json() if resp.content else {}
        if resp.status_code == 429:
            raise _parse_429(model_id, data)
        if resp.status_code == 400 and use_tools and re.search(r"(?i)function call|tool|developer instruction|"
                                                                r"system instruction", json.dumps(data)):
            _TOOLS_UNSUPPORTED.add(model_id)            # e.g. Gemma: no function calling / system instruction
            use_tools = False
            continue
        if resp.status_code >= 400:
            raise RuntimeError(f"Gemini {model_id} ({resp.status_code}): {json.dumps(data)[:300]}")
        meta = data.get("usageMetadata") or {}
        usage = {"in": meta.get("promptTokenCount"), "out": (meta.get("candidatesTokenCount") or 0)
                 + (meta.get("thoughtsTokenCount") or 0)}
        parts = ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
        for p in parts:
            if p.get("functionCall"):
                return dict(p["functionCall"].get("args") or {}), usage
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            return json.loads(m.group(0)), usage
        raise ValueError(f"{model_id} returned no {tool['name']} "
                         f"(finish: {(data.get('candidates') or [{}])[0].get('finishReason')})")
    raise ValueError(f"{model_id} returned no {tool['name']}")


def openai_style_call(url: str, headers: dict, model_id: str, system: str, user: str, tool: dict,
                      max_tokens: int = 16000, client: httpx.Client | None = None, label: str = "") -> tuple[dict, dict]:
    """One request to an OpenAI-compatible chat endpoint (Sarvam, or a self-hosted Ollama / vLLM), forced to answer
    with `tool`'s arguments. An endpoint that refuses tools gets the schema in the prompt and answers in JSON."""
    key = f"{label}:{model_id}"
    use_tools = key not in _TOOLS_UNSUPPORTED
    for _ in range(2):
        body = {"model": model_id, "temperature": 0, "max_tokens": max_tokens,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if use_tools:
            body["tools"] = [{"type": "function", "function": {"name": tool["name"], "description": tool["description"],
                                                               "parameters": tool["parameters"]}}]
            body["tool_choice"] = {"type": "function", "function": {"name": tool["name"]}}
        else:
            body["messages"][1]["content"] = (f"Answer with one JSON object only (no other text), matching this JSON "
                                              f"schema for \"{tool['name']}\":\n"
                                              f"{json.dumps(tool['parameters'], ensure_ascii=False)}\n\n{user}")
            body["response_format"] = {"type": "json_object"}
        c = client or httpx.Client(timeout=600)
        try:
            resp = c.post(url, json=body, headers=headers)
        finally:
            if client is None:
                c.close()
        data = resp.json() if resp.content else {}
        if resp.status_code == 429:
            raise _ModelLimit(60, False)
        if resp.status_code in (400, 422, 501) and use_tools:
            _TOOLS_UNSUPPORTED.add(key)                 # no tool calling on this endpoint/model: plain JSON instead
            use_tools = False
            continue
        if resp.status_code >= 400:
            raise RuntimeError(f"{label} {model_id} ({resp.status_code}): {json.dumps(data)[:300]}")
        u = data.get("usage") or {}
        usage = {"in": u.get("prompt_tokens"), "out": u.get("completion_tokens")}
        msg = ((data.get("choices") or [{}])[0].get("message") or {})
        for tc in msg.get("tool_calls") or []:
            return json.loads(tc["function"]["arguments"]), usage
        m = re.search(r"\{.*\}", msg.get("content") or "", re.S)
        if m:
            return json.loads(m.group(0)), usage
        raise ValueError(f"{model_id} returned no {tool['name']}")
    raise ValueError(f"{model_id} returned no {tool['name']}")


def sarvam_call(model_id: str, system: str, user: str, tool: dict, max_tokens: int = 16000,
                client: httpx.Client | None = None) -> tuple[dict, dict]:
    """Sarvam chat models (SARVAM_API_KEY): "sarvam:<model>" in the chain."""
    return openai_style_call(SARVAM_URL, {"api-subscription-key": os.environ["SARVAM_API_KEY"]}, model_id, system, user,
                             tool, max_tokens, client, "sarvam")


def selfhost_call(model_id: str, system: str, user: str, tool: dict, max_tokens: int = 16000,
                  client: httpx.Client | None = None) -> tuple[dict, dict]:
    """A self-hosted open model behind an OpenAI-compatible API: "openai:<model>" in the chain, served at
    LLM_SELFHOST_URL (Ollama: http://<host>:11434/v1, vLLM: http://<host>:8000/v1); LLM_SELFHOST_KEY if it needs one.
    Moving Gemma from the Gemini API to our own server is one setting: RECORDINGS_LLM_CHAIN=openai:gemma4:31b,groq."""
    base = os.environ.get("LLM_SELFHOST_URL", "").rstrip("/")
    if not base:
        raise RuntimeError("LLM_SELFHOST_URL is not set")
    headers = {"Authorization": f"Bearer {os.environ['LLM_SELFHOST_KEY']}"} if os.environ.get("LLM_SELFHOST_KEY") else {}
    return openai_style_call(f"{base}/chat/completions", headers, model_id, system, user, tool, max_tokens, client,
                             "openai")


_CALLS = {"gemini": gemini_call, "sarvam": sarvam_call, "openai": selfhost_call}


def _estimate(text: str, max_out: int) -> int:
    return int(len(text) / 3) + max_out // 2


RETRIES = int(os.environ.get("LLM_RETRIES", "3"))           # extra tries per model on a transient error
RETRY_WAITS = [20, 60, 120]                                  # seconds before each extra try


BUSY_PAUSE = int(os.environ.get("LLM_BUSY_PAUSE", "600"))    # an overloaded model ("high demand") is left alone this long
_busy_until: dict[str, float] = {}


def _overloaded(e: Exception) -> bool:
    """The provider says the model is overloaded (503 / UNAVAILABLE / high demand): retrying it soon only wastes minutes."""
    text = str(e)
    return bool(re.search(r"\(503\)|UNAVAILABLE|high demand|overloaded", text, re.I))


class NoReview(RuntimeError):
    """Every model in the chain failed or gave an unusable answer: the caller retries later, never stores it empty."""


def _transient(e: Exception) -> bool:
    text = str(e)
    return (isinstance(e, (httpx.TimeoutException, httpx.TransportError, ValueError))
            or bool(re.search(r"\((5\d\d)\)", text)))


def structured(system: str, user: str, tool: dict, groq_fallback=None, max_tokens: int = 16000,
               sleep=None, validate=None) -> tuple[dict, str, dict]:
    """Ask the chain for `tool`'s arguments. Each model is tried in order: a transient error (5xx such as "high
    demand", a timeout, a broken or invalid answer) is retried RETRIES times, then the next model is asked. A model
    whose minute is full is passed over if a later one is free, a model out for the day is skipped.
    validate(arguments) -> problem text or None: an answer that fails it counts as a bad answer.
    groq_fallback(): the old Groq path, returning (arguments, model). Returns (arguments, '<provider>:<id>' or the
    Groq model, usage with "tries": every attempt and its error). Raises NoReview when every model failed."""
    sleep = sleep or time.sleep
    tokens = _estimate(system + user, max_tokens)
    tries: list[dict] = []
    for _round in range(3):
        waits = []
        for m in chain():
            if m == "groq":
                if groq_fallback is None:
                    continue
                try:
                    args, model = groq_fallback()
                except RateLimited:
                    raise
                except Exception as e:                   # noqa: BLE001 - recorded, then NoReview below
                    tries.append({"model": "groq", "error": f"{type(e).__name__}: {str(e)[:200]}"})
                    continue
                problem = validate(args) if validate else None
                if problem:
                    tries.append({"model": model, "error": f"bad answer: {problem}"})
                    continue
                tries.append({"model": model, "error": None})
                return args, model, {"tries": tries}
            if _busy_until.get(m, 0) > time.time():     # overloaded a moment ago: straight to the next model
                continue
            w = wait_for(m, tokens)
            if w > 0:
                waits.append(w)
                continue
            provider, mid = m.split(":", 1)
            for i in range(RETRIES + 1):
                try:
                    _count(m, tokens)
                    args, usage = _CALLS[provider](mid, system, user, tool, max_tokens)
                    problem = validate(args) if validate else None
                    if problem:
                        raise ValueError(f"bad answer: {problem}")
                except _ModelLimit as e:
                    tries.append({"model": m, "error": f"429 {'daily' if e.daily else 'minute'}"})
                    if e.daily:
                        mark_out_for_day(m)
                        waits.append(float("inf"))
                    else:
                        waits.append(e.wait)
                    break
                except Exception as e:                   # noqa: BLE001 - transient ones are retried, others skip
                    tries.append({"model": m, "error": f"{type(e).__name__}: {str(e)[:200]}"})
                    log.warning("%s failed (try %d): %s", m, i + 1, str(e)[:200])
                    if _overloaded(e):
                        _busy_until[m] = time.time() + BUSY_PAUSE
                        log.warning("%s is overloaded: next model now, %s left alone for %d s", m, m, BUSY_PAUSE)
                        break
                    if _transient(e) and i < RETRIES:
                        sleep(RETRY_WAITS[min(i, len(RETRY_WAITS) - 1)])
                        continue
                    break
                tries.append({"model": m, "error": None})
                llm_engine.record_usage(mid, usage.get("in"), usage.get("out"))
                return args, m, {**usage, "tries": tries}
        finite = [w for w in waits if w != float("inf")]
        if finite and min(finite) <= 90:
            sleep(min(finite))                           # a minute frees up soon: wait for it
            continue
        break
    resets = [_out_until[m] - time.time() for m in chain() if _out_until.get(m, 0) > time.time()]
    if waits and all(w == float("inf") for w in waits) and resets and not any(t["error"] and "429" not in t["error"]
                                                                              for t in tries):
        raise RateLimited("Every free LLM's daily quota is used up", max(60, min(resets)), quota=True)
    if waits and not tries:
        raise RateLimited("Free LLM limits reached", min([w for w in waits if w != float("inf")] or [120]))
    raise NoReview("No model gave a usable answer: " + "; ".join(f"{t['model']} {t['error']}" for t in tries[-4:]))
