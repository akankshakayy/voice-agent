"""Pipeline guardian (app/guardian.py): checks, actions within its permissions, gated actions only proposed, alerts
de-duplicated, the review pause honoured by the recordings loop, the read-only API. No network: providers and mail are
faked."""
import hashlib
import json
import os
import tempfile
import time

import pytest

os.environ["AGENT_ENGINE"] = "rules"


@pytest.fixture(autouse=True)
def fresh_db(monkeypatch):
    from app import db, guardian
    d = tempfile.mkdtemp()
    db.reset_connection(os.path.join(d, "t.db"))
    guardian._schema_for = None
    guardian._limits_cache.clear()
    monkeypatch.setenv("GUARDIAN_ENABLED", "1")
    db.x("INSERT INTO rms(id, name) VALUES(1, 'Asha T')")
    db.x("INSERT INTO upload_tokens(id, token_hash, rm_id, mode, label, created_at) VALUES(1, 'h', 1, 'rm', 'phone A', 0)")
    yield d
    db.reset_connection(None)


STATE = {"sarvam_key": True, "owner_pause": None, "owner_pause_left": 0, "quota_pause": None,
         "llm_out": {"gemini:flash": None, "groq": None}, "fingerprints": {"sarvam": "k1"}}
NOW = 1794900000.0          # Tue 17 Nov 2026, 13:30 IST


def _rec(status="done", up=None, error=None, attempts=1, processed=None, dur=60, audio=None):
    from app import db
    up = up or NOW - 600
    stt = json.dumps({"too_short": {"audio_s": audio, "prev_status": "new"}}) if status == "too_short" else None
    return db.x("""INSERT INTO recordings(sha256, rm_id, mode, token_id, device_id, file_path, uploaded_at, duration_sec,
                   status, attempts, error, processed_at, stt_json) VALUES(?, 1, 'rm', 1, 'dev-a', 'x.m4a', ?,?,?,?,?,?,?)""",
                (f"h{time.time_ns()}", up, dur, status, attempts, error, processed, stt))


def _run(now=NOW, state=None, mails=None, retried=None):
    from app import guardian
    mails = mails if mails is not None else []

    def retry(i):
        from app import db
        db.update("recordings", i, status="new", attempts=0, error=None)
        if retried is not None:
            retried.append(i)
        return True
    return guardian.run_once(now=now, state=state or dict(STATE), send_alert=lambda s, t: mails.append((s, t)) or True,
                             retry=retry, nudge=lambda: None)


def test_skill_file_is_loaded_with_its_version():
    from app import guardian
    s = guardian.load_skill()
    assert s["agent"] == "pipeline_guardian" and int(s["skill_version"]) >= 2 and "## Permissions" in s["body"]


@pytest.mark.parametrize("text,status,cat", [
    ("Sarvam transcription failed (401): invalid api key", None, "auth"),
    ("Client error '403 Forbidden' (403)", None, "auth"),
    ("Sarvam job failed (402): payment required", None, "credit"),
    ("Every free LLM's daily quota is used up", None, "quota"),
    ("Sarvam rate limit", 429, "rate_limit"),
    ("Audio file is missing on the server", None, "audio_missing"),
    ("Sarvam job failed (503): Service Unavailable", None, "outage"),
    ("Sarvam job timed out: {}", None, "outage"),
    ("Review not written yet: No model gave a usable answer: x bad answer", None, "review_failing"),
])
def test_errors_are_classified(text, status, cat):
    from app import guardian
    assert guardian.classify(text, status) == cat


def test_refused_sarvam_key_pauses_the_backlog_and_recordings_loop_honours_it(monkeypatch):
    from app import guardian, recordings, sarvam
    assert guardian.pause_left() == 0
    e = sarvam.SarvamError("Sarvam transcription failed (401): invalid api key", 401)
    assert guardian.on_provider_error(e, 7) is True
    assert guardian.review_pause()["why"].startswith("Sarvam refused the key")
    monkeypatch.setattr(recordings, "PAUSE", "")
    assert recordings.paused() > 0
    monkeypatch.setenv("GUARDIAN_ENABLED", "0")          # guardian off: its pause is not honoured either
    assert recordings.paused() == 0
    assert guardian.on_provider_error(e, 7) is False


def test_process_pending_stops_its_batch_when_the_guardian_pauses(monkeypatch):
    from app import guardian, recordings, sarvam
    ids = [_rec("new", up=time.time() - 60 - i, attempts=0) for i in range(3)]
    monkeypatch.setattr(sarvam, "available", lambda: True)
    calls = []

    def boom(r, backfill=False):
        calls.append(r["id"])
        raise sarvam.SarvamError("Sarvam transcription failed (401): invalid api key", 401)
    monkeypatch.setattr(recordings, "process_one", boom)
    res = recordings.process_pending()
    assert len(calls) == 1, "the batch must stop at the first refused key, not burn every recording's tries"
    assert res["stopped"].startswith("paused by the pipeline guardian")
    assert guardian.review_pause()
    # an ordinary error doesn't pause anything
    guardian.clear_review_pause("test")

    def other(r, backfill=False):
        calls.append(r["id"])
        raise ValueError("ffmpeg could not read the file")
    calls.clear()
    monkeypatch.setattr(recordings, "process_one", other)
    recordings.process_pending()
    assert len(calls) == 2 and not guardian.review_pause()      # the first one waits for its retry time
    assert set(ids[1:]) == set(calls)


def test_key_change_resumes_the_guardian_pause():
    from app import guardian
    guardian.note_provider_error("sarvam", 401, "Sarvam (401) invalid api key", now=NOW - 300, fingerprint="k1")
    r = _run()
    assert any(f["kind"] == "provider_auth" and f["cause_code"] == "key_refused" for f in r["findings"])
    assert guardian.review_pause()
    _run(now=NOW + 900, state={**STATE, "fingerprints": {"sarvam": "k2"}})      # restarted with a new key
    assert not guardian.review_pause()


def test_failed_recordings_are_retried_at_most_twice():
    from app import db
    rid = _rec("failed", error="Sarvam job timed out: {}", attempts=3)
    retried = []
    _run(now=NOW, retried=retried)                         # first seen now (first run: taken as old)
    for k in range(1, 8):
        db.update("recordings", rid, status="failed", error="Sarvam job timed out: {}", attempts=3)
        _run(now=NOW + k * 3600, retried=retried)
    assert retried.count(rid) == 2
    assert db.q("SELECT n FROM guardian_retries WHERE recording_id=?", (rid,), one=True)["n"] == 2


def test_missing_audio_is_not_retried_and_a_burst_is_an_incident():
    _run(now=NOW - 3600)                                   # first run: baseline
    ids = [_rec("failed", error="Audio file is missing on the server") for _ in range(4)]
    retried, mails = [], []
    r = _run(now=NOW, retried=retried, mails=mails)
    f = [x for x in r["findings"] if x["kind"] == "failed_transcriptions"]
    assert f and f[0]["cause_code"] == "audio_missing" and set(f[0]["evidence"]["recording_ids"]) == set(ids)
    _run(now=NOW + 3 * 3600, retried=retried)
    assert retried == []


def test_more_than_50_retries_is_only_a_proposal():
    from app import db, guardian
    _run(now=NOW - 7200)
    for _ in range(51):
        _rec("failed", error="Sarvam job failed (503): Service Unavailable", attempts=3)
    _run(now=NOW - 3600)                                   # seen
    retried, mails = [], []
    r = _run(now=NOW, retried=retried, mails=mails)
    assert retried == [] and r["too_many_to_retry"] == 51
    p = guardian.proposals()
    assert [x["action"] for x in p] == ["reprocess_more_than_50"] and p[0]["status"] == "waiting_approval"
    assert any("Waiting for your approval" in t for _, t in mails)
    assert db.q("SELECT COUNT(*) AS n FROM recordings WHERE status='failed'", one=True)["n"] == 51


def test_gated_actions_cannot_be_proposed_as_anything_else():
    from app import guardian
    with pytest.raises(AssertionError):
        guardian.propose(1, "delete_recordings", {}, "no", NOW)


def test_one_alert_per_incident_and_a_daily_reminder():
    for i in range(4):
        _rec("new", up=NOW - 2 * 3600 - i, attempts=0)
    mails = []
    _run(now=NOW, mails=mails)
    _run(now=NOW + 900, mails=mails)
    _run(now=NOW + 1800, mails=mails)
    assert len(mails) == 1 and "backlog stuck" in mails[0][0]
    _run(now=NOW + 86400 + 60, mails=mails)
    assert len(mails) == 2 and "still open" in mails[1][0]
    assert "CSP" not in mails[0][1]


def test_owner_pause_and_quota_pause_are_not_a_stuck_backlog():
    for i in range(4):
        _rec("new", up=NOW - 2 * 3600 - i, attempts=0)
    r = _run(state={**STATE, "owner_pause": "10:00-19:00", "owner_pause_left": 3600})
    assert not [f for f in r["findings"] if f["kind"].startswith("backlog")]
    r = _run(now=NOW + 60, state={**STATE, "quota_pause": {"until": NOW + 5000, "why": "Every free LLM's daily quota is used up"}})
    kinds = {f["kind"] for f in r["findings"]}
    assert "provider_quota" in kinds and "backlog_stuck" not in kinds
    from app import guardian
    assert [p["action"] for p in guardian.proposals()] == ["switch_provider_or_model"]


def test_stuck_backlog_without_a_key_names_the_missing_key():
    for i in range(4):
        _rec("new", up=NOW - 2 * 3600 - i, attempts=0)
    r = _run(state={**STATE, "sarvam_key": False})
    assert [f["cause_code"] for f in r["findings"] if f["kind"] == "backlog_stuck"] == ["no_transcription_key"]


def test_cut_short_phone_and_its_cause():
    for i in range(6):
        _rec("too_short", up=NOW - 3600 * (i + 1), dur=90, audio=2.0)
    for i in range(6):
        _rec("done", up=NOW - 3600 * (i + 1) - 60, processed=NOW - 3600 * (i + 1))
    r = _run()
    f = [x for x in r["findings"] if x["kind"] == "cut_short"]
    assert f and f[0]["cause_code"] == "recorder_cuts_audio" and f[0]["evidence"]["share"] == 0.5


def test_incident_resolves_after_30_min_without_the_finding():
    from app import db, guardian
    ids = [_rec("new", up=NOW - 2 * 3600 - i, attempts=0) for i in range(4)]
    _run()
    for i in ids:
        db.update("recordings", i, status="done", processed_at=NOW + 600)
    _run(now=NOW + 900)
    assert guardian.incidents("open")
    _run(now=NOW + 1800)
    assert not guardian.incidents("open") and guardian.incidents("resolved")[0]["closed_at"] == NOW + 1800


def test_incident_records_skill_and_agent_version():
    from app import guardian
    for i in range(4):
        _rec("new", up=NOW - 2 * 3600 - i, attempts=0)
    _run()
    inc = guardian.incidents("open")[0]
    assert inc["skill_version"] == guardian.SKILL["skill_version"] and inc["agent_version"]


def test_api_is_read_only_for_admin_and_ops(fresh_db):
    from fastapi.testclient import TestClient
    from app import db, main
    for i in range(4):
        _rec("new", up=NOW - 2 * 3600 - i, attempts=0)
    _run()
    c = TestClient(main.app)
    assert c.get("/api/guardian/incidents").status_code == 401
    for role in ("admin", "ops", "rm"):
        uid = db.x("INSERT INTO users(email, name, password_hash, role, created_at) VALUES(?,?,?,?,?)",
                   (f"{role}@t.in", role, "x", role, time.time()))
        tok = f"t-{role}"
        db.x("INSERT INTO sessions(token_hash, user_id, created_at, expires_at) VALUES(?,?,?,?)",
             (hashlib.sha256(tok.encode()).hexdigest(), uid, time.time(), time.time() + 3600))
        c.cookies.set("eko_session", tok)
        r = c.get("/api/guardian/incidents")
        if role == "rm":
            assert r.status_code == 403
            continue
        assert r.status_code == 200 and r.json()["incidents"][0]["kind"] == "backlog_stuck"
        assert c.get("/api/guardian/proposals").status_code == 200
        assert c.post("/api/guardian/incidents").status_code == 405


def test_replay_of_one_frozen_case():
    from evals.guardian_test import run
    cases = json.loads(run.CASES.read_text())["cases"]
    r = run.replay(next(c for c in cases if c["id"] == "auth_401_sarvam"))
    assert r["detected_within_1h"] and r["right_cause"] and r["gated_actions_executed"] == 0
