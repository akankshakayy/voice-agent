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
    llm_chain._busy_until.clear()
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
    assert [m for m, _ in seen] == ["flash-x", "gemma-x"]       # Gemma: schema in the prompt, no tool call tried
    assert "tools" not in seen[1][1]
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


def _pending_row(monkeypatch):
    from app import db, recordings
    monkeypatch.setattr(recordings.sarvam, "available", lambda: True)
    monkeypatch.setattr(recordings, "_transcribe", lambda r, p: {"lines": SEGS})
    monkeypatch.setattr(recordings, "_lines", lambda c: SEGS)
    monkeypatch.setattr(recordings, "_voiceprint", lambda *a: None)
    monkeypatch.setattr(recordings, "MIN_AUDIO_S", 0)
    monkeypatch.setattr(recordings.os.path, "exists", lambda p: True)
    return db.x("""INSERT INTO recordings(sha256, rm_id, mode, file_path, status, uploaded_at, attempts)
                   VALUES('s', 1, 'rm', 'x.m4a', 'new', ?, 0)""", (time.time(),))


def test_high_demand_goes_straight_to_groq_and_the_busy_model_is_left_alone(monkeypatch):
    from app import llm_chain, recordings
    monkeypatch.setenv("RECORDINGS_LLM_CHAIN", "gemini:gemma-x,groq")
    monkeypatch.setenv("GROQ_API_KEY", "g")
    fake_google(monkeypatch, lambda m, b: httpx.Response(503, json={"error": {"message": "high demand"}}))
    monkeypatch.setattr(recordings, "review_call", lambda segs, rv=None: (dict(REVIEW), "openai/gpt-oss-20b"))
    waits = []
    monkeypatch.setattr(llm_chain.time, "sleep", waits.append)
    review, model, summary = recordings.review_and_summary(SEGS)
    assert model == "openai/gpt-oss-20b" and summary is None
    assert waits == []                                           # no minutes lost retrying an overloaded model
    tries = review["_tries"]
    assert [t["model"] for t in tries] == ["gemini:gemma-x", "openai/gpt-oss-20b"]
    assert tries[-1]["error"] is None and "(503)" in tries[0]["error"]
    review2, model2, _ = recordings.review_and_summary(SEGS)     # the next one does not even ask Gemma
    assert model2 == "openai/gpt-oss-20b" and [t["model"] for t in review2["_tries"]] == ["openai/gpt-oss-20b"]


def test_only_an_overloaded_model_skips_the_retries():
    from app import llm_chain
    assert llm_chain._overloaded(RuntimeError("Gemini x (503): high demand"))
    assert not llm_chain._overloaded(RuntimeError("Gemini x (500): internal"))


def test_empty_summary_is_not_accepted(monkeypatch):
    from app import llm_chain, recordings
    monkeypatch.setenv("RECORDINGS_LLM_CHAIN", "gemini:flash-x,gemini:gemma-x")
    monkeypatch.setattr(llm_chain, "RETRIES", 0)
    def handler(model, body):
        if model == "flash-x":
            return call_ok({**REVIEW, "summary": " ", "detailed_summary": "x"})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"text": json.dumps({**REVIEW, "detailed_summary": "## In short\nY"})}]}}]})
    fake_google(monkeypatch, handler)
    review, model, _ = recordings.review_and_summary(SEGS)
    assert model == "gemini:gemma-x" and review["summary"] == "Money stuck."
    assert "empty summary" in review["_tries"][0]["error"]


def test_no_usable_review_stays_new_and_is_tried_later_never_done_empty(monkeypatch):
    from app import db, llm_chain, recordings
    monkeypatch.setenv("RECORDINGS_LLM_CHAIN", "gemini:gemma-x")
    monkeypatch.setattr(llm_chain, "RETRIES", 1)
    fake_google(monkeypatch, lambda m, b: httpx.Response(503, json={"error": {"message": "high demand"}}))
    monkeypatch.setattr(llm_chain.time, "sleep", lambda s: None)
    rid = _pending_row(monkeypatch)
    t0 = time.time()
    res = recordings.process_pending(now=t0, sleep=lambda s: None)
    row = db.q("SELECT status, attempts, error, next_try_at, summary FROM recordings WHERE id=?", (rid,), one=True)
    assert row["status"] == "new" and row["attempts"] == 1 and row["summary"] is None
    assert row["error"].startswith("Review not written yet") and row["next_try_at"] == pytest.approx(t0 + 1800)
    assert res["failed"] == 0


def test_no_review_model_at_all_is_not_done(monkeypatch):
    from app import db, recordings
    monkeypatch.setenv("RECORDINGS_LLM_CHAIN", "")
    monkeypatch.setattr(recordings.llm_chain, "chain", lambda: [])
    monkeypatch.setattr(recordings.llm_engine, "provider", lambda: None)
    rid = _pending_row(monkeypatch)
    recordings.process_pending(sleep=lambda s: None)
    assert db.q("SELECT status FROM recordings WHERE id=?", (rid,), one=True)["status"] == "new"


def test_self_hosted_endpoint_is_one_setting(monkeypatch):
    from app import llm_chain, recordings
    monkeypatch.setenv("RECORDINGS_LLM_CHAIN", "openai:gemma4:31b")
    monkeypatch.setenv("LLM_SELFHOST_URL", "http://gpu-box:11434/v1/")
    seen = []
    def h(req):
        body = json.loads(req.content)
        seen.append((str(req.url), body))
        args = json.dumps({**REVIEW, "detailed_summary": "## In short\nZ"})
        return httpx.Response(200, json={"choices": [{"message": {"tool_calls": [{"function": {"arguments": args}}]}}],
                                         "usage": {"prompt_tokens": 10, "completion_tokens": 5}})
    real = httpx.Client
    monkeypatch.setattr("app.llm_chain.httpx.Client", lambda **kw: real(transport=httpx.MockTransport(h)))
    assert llm_chain.enabled()
    review, model, summary = recordings.review_and_summary(SEGS)
    assert seen[0][0] == "http://gpu-box:11434/v1/chat/completions" and seen[0][1]["model"] == "gemma4:31b"
    assert model == "openai:gemma4:31b" and summary == "## In short\nZ"


# ---------------------------------------------------------------- summaries put off by rate limits (hotfix 17 Dec)
def _done_row(**kw):
    from app import db
    cols = {"sha256": "d", "rm_id": 1, "mode": "rm", "file_path": "x.m4a", "status": "done", "uploaded_at": time.time(),
            "attempts": 0, "transcript_json": json.dumps(SEGS), **kw}
    return db.x(f"INSERT INTO recordings({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})", tuple(cols.values()))


def test_rate_limited_summary_is_retried_later_not_saved_as_error(monkeypatch):
    from app import db, recordings, report
    rid = _done_row()
    def limited(rec):
        raise report.RateLimited("Groq rate limit", 30)
    monkeypatch.setattr(report, "summarize", limited)
    monkeypatch.setattr(report.llm_chain, "enabled", lambda: False)
    monkeypatch.setattr(recordings.llm_engine, "provider", lambda: "groq")
    t0 = time.time()
    recordings._write_summary(rid)
    row = db.q("SELECT report_error, report_md, timing_json FROM recordings WHERE id=?", (rid,), one=True)
    retry = json.loads(row["timing_json"])["summary_retry"]
    assert row["report_error"] is None and row["report_md"] is None
    assert retry["tries"] == 1 and retry["next"] == pytest.approx(t0 + 1800, abs=5)
    assert recordings.summary_retry_due(now=t0) == [] and recordings.summary_retry_due(now=t0 + 1801) == [rid]
    # the next try writes it, and the retry mark goes
    monkeypatch.setattr(report, "summarize", lambda rec: ("## In short\nok", "openai/gpt-oss-20b"))
    monkeypatch.setattr(recordings, "summary_retry_due", lambda now=None, limit=3: [rid] if limit == 3 else [])
    assert recordings.retry_summaries() == 1
    row = db.q("SELECT report_md, report_model, timing_json FROM recordings WHERE id=?", (rid,), one=True)
    assert row["report_md"].startswith("## In short") and "summary_retry" not in json.loads(row["timing_json"])


def test_summary_gives_up_as_an_error_after_max_tries():
    from app import db, report
    rid = _done_row()
    for _ in range(report.SUMMARY_MAX_TRIES):
        assert report.schedule_summary_retry(rid, "RateLimited: x")
    assert report.schedule_summary_retry(rid, "RateLimited: x") == {}
    assert db.q("SELECT report_error FROM recordings WHERE id=?", (rid,), one=True)["report_error"].startswith("Not written")


def test_startup_requeues_rate_limited_reviews_and_summaries():
    from app import db, recordings
    r1 = _done_row(sha256="a", status="failed", error="RateLimited: Free LLM limits reached")
    r2 = _done_row(sha256="b", report_error="RateLimited: Groq rate limit")
    r3 = _done_row(sha256="c", status="failed", error="Transcription failed: bad audio")       # not a rate limit
    r4 = _done_row(sha256="e", report_error="ValueError: No model returned a summary")          # not a rate limit
    assert recordings.requeue_rate_limited() == {"reviews": 1, "summaries": 1}
    st = {r["id"]: r for r in db.q("SELECT id, status, error, report_error FROM recordings")}
    assert st[r1]["status"] == "new" and st[r1]["error"] is None
    assert st[r2]["report_error"] is None and recordings.summary_retry_due() == [r2]
    assert st[r3]["status"] == "failed" and st[r4]["report_error"].startswith("ValueError")
    assert recordings.requeue_rate_limited() == {"reviews": 0, "summaries": 0}             # safe to run again


def test_retry_pass_drops_the_mark_when_nothing_can_write_it(monkeypatch):
    from app import db, recordings
    rid = _done_row(report_error="RateLimited: Groq rate limit")
    recordings.requeue_rate_limited()
    monkeypatch.setattr(recordings.llm_engine, "provider", lambda: None)
    monkeypatch.setattr(recordings.llm_chain, "enabled", lambda: False)
    assert recordings.retry_summaries() == 1
    assert recordings.summary_retry_due() == []          # no endless loop
