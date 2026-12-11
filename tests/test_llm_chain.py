"""Free LLM chain for recordings: Gemini Flash -> Gemma -> Groq, pacing, daily quota pause (app/llm_chain.py)."""
import json
import os
import tempfile
import time

import httpx
import pytest

os.environ["AGENT_ENGINE"] = "rules"
SEGS = [{"start": 0, "end": 3, "text": "नमस्ते सर, वंदना बोल रही हूँ", "voice": "A"},
        {"start": 3, "end": 6, "text": "हाँ जी, मेरा पैसा अटक गया", "voice": "B"}]
REVIEW = {"speakers": ["rm", "csp"], "voice_roles": {"A": "rm", "B": "csp"}, "is_csp_call": True, "language": "hi",
          "issue_segment": 1, "intent": "unknown", "intent_confidence": 0.5, "sentiment": "neutral",
          "resolution": "follow_up_promised", "rm_handling": "Took the details.", "summary": "Money stuck.",
          "slots": {}}


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    from app import db, llm_chain
    from app.seed import seed
    db.reset_connection(os.path.join(tempfile.mkdtemp(), "t.db"))
    seed()
    for k in ("RECORDINGS_LLM_CHAIN", "RECORDINGS_LLM_LIMITS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setenv("GEMINI_FLASH_MODEL", "flash-x")
    monkeypatch.setenv("GEMMA_MODEL", "gemma-x")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    for d in (llm_chain._calls, llm_chain._day, llm_chain._out_until, llm_chain._learned):
        d.clear()
    llm_chain._TOOLS_UNSUPPORTED.clear()


def fake_google(monkeypatch, handler):
    seen = []
    def h(req):
        body = json.loads(req.content)
        seen.append((req.url.path.split("/")[-1].split(":")[0], body))
        return handler(seen[-1][0], body)
    real = httpx.Client
    monkeypatch.setattr("app.llm_chain.httpx.Client", lambda **kw: real(transport=httpx.MockTransport(h)))
    return seen


def call_ok(args):
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"functionCall": {"name": "x", "args": args}}]}}],
                                     "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 50}})


def daily_429(model):
    return httpx.Response(429, json={"error": {"code": 429, "details": [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
            {"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier", "quotaValue": "250"}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "30s"}]}})


def test_not_used_until_model_ids_are_set(monkeypatch):
    from app import llm_chain
    monkeypatch.delenv("GEMINI_FLASH_MODEL")
    monkeypatch.delenv("GEMMA_MODEL")
    monkeypatch.setenv("GROQ_API_KEY", "g")
    assert llm_chain.chain() == ["groq"] and not llm_chain.enabled()


def test_one_gemini_request_gives_review_and_detailed_summary(monkeypatch):
    from app import recordings
    seen = fake_google(monkeypatch, lambda m, b: call_ok({**REVIEW, "detailed_summary": "## In short\nMoney stuck."}))
    review, model, summary = recordings.review_and_summary(SEGS)
    assert len(seen) == 1 and seen[0][0] == "flash-x"
    assert seen[0][1]["toolConfig"]["functionCallingConfig"]["mode"] == "ANY"
    assert model == "gemini:flash-x" and summary.startswith("## In short")
    assert review["speakers"] == ["rm", "csp"] and review["resolution"] == "follow_up_promised"
    assert "detailed_summary" not in review


def test_flash_out_for_the_day_falls_to_gemma_in_json_mode(monkeypatch):
    from app import llm_chain, recordings
    def handler(model, body):
        if model == "flash-x":
            return daily_429(model)
        if "tools" in body:
            return httpx.Response(400, json={"error": {"message": "Function calling is not enabled for this model"}})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"text": "```json\n" + json.dumps({**REVIEW, "detailed_summary": "## In short\nX"}) + "\n```"}]}}]})
    seen = fake_google(monkeypatch, handler)
    review, model, summary = recordings.review_and_summary(SEGS)
    assert model == "gemini:gemma-x" and summary == "## In short\nX"
    assert [m for m, _ in seen] == ["flash-x", "gemma-x", "gemma-x"]
    assert llm_chain._learned["flash-x"]["rpd"] == 250
    # flash is skipped for the rest of the day without another request
    seen.clear()
    recordings.review_and_summary(SEGS)
    assert [m for m, _ in seen] == ["gemma-x"]


def test_all_out_for_the_day_pauses_the_queue_without_a_failed_try(monkeypatch):
    from app import db, recordings
    fake_google(monkeypatch, lambda m, b: daily_429(m))
    monkeypatch.setattr(recordings.sarvam, "available", lambda: True)
    monkeypatch.setattr(recordings, "_transcribe", lambda r, p: {"lines": SEGS})
    monkeypatch.setattr(recordings, "_lines", lambda c: SEGS)
    monkeypatch.setattr(recordings, "_voiceprint", lambda *a: None)
    monkeypatch.setattr(recordings, "MIN_AUDIO_S", 0)
    rid = db.x("""INSERT INTO recordings(sha256, rm_id, mode, file_path, status, uploaded_at, attempts)
                  VALUES('s', 1, 'rm', 'x.m4a', 'new', ?, 0)""", (time.time(),))
    monkeypatch.setattr(recordings.os.path, "exists", lambda p: True)
    res = recordings.process_pending(sleep=lambda s: pytest.fail("must not wait in the run"))
    row = db.q("SELECT status, attempts, error FROM recordings WHERE id=?", (rid,), one=True)
    assert row == {"status": "new", "attempts": 0, "error": None}
    assert "daily quota" in res["stopped"] and recordings.paused() > 60
    recordings._paused["until"] = 0


def test_per_minute_limit_is_respected(monkeypatch):
    from app import llm_chain
    monkeypatch.setenv("RECORDINGS_LLM_LIMITS", json.dumps({"flash-x": {"rpm": 2}}))
    now = time.time()
    llm_chain._count("gemini:flash-x", 10, now)
    assert llm_chain.wait_for("gemini:flash-x", 10, now) == 0
    llm_chain._count("gemini:flash-x", 10, now + 1)
    assert llm_chain.wait_for("gemini:flash-x", 10, now + 2) == pytest.approx(58)
    assert llm_chain.wait_for("gemini:flash-x", 10, now + 61) == 0


def test_groq_at_the_end_keeps_the_old_path(monkeypatch):
    from app import recordings
    monkeypatch.setenv("GROQ_API_KEY", "g")
    fake_google(monkeypatch, lambda m, b: daily_429(m))
    monkeypatch.setattr(recordings, "review_call", lambda segs, rv=None: (dict(REVIEW), "openai/gpt-oss-120b"))
    review, model, summary = recordings.review_and_summary(SEGS)
    assert model == "openai/gpt-oss-120b" and summary is None
