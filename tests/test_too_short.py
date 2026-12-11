"""RM recordings with under 5 s of real audio are set aside (status too_short), out of every queue, and can be put
back (app/recordings.py mark_too_short / sweep_too_short)."""
import json
import os
import shutil
import subprocess
import tempfile
import time

import pytest

os.environ["AGENT_ENGINE"] = "rules"
pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


@pytest.fixture(autouse=True)
def fresh_db(monkeypatch):
    from app import db, recordings
    from app.seed import seed
    d = tempfile.mkdtemp()
    db.reset_connection(os.path.join(d, "t.db"))
    monkeypatch.setenv("RECORDINGS_DIR", os.path.join(d, "rec"))
    monkeypatch.setattr(recordings, "MIN_AUDIO_S", 5.0)
    seed()
    yield os.path.join(d, "rec")


def _rec(store, secs, status="done", mode="rm", checked=None, stt=None):
    from app import db
    rel = f"rm1/{time.time_ns()}.m4a"
    os.makedirs(os.path.join(store, "rm1"), exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=d={secs}", "-c:a", "aac",
                    os.path.join(store, rel)], check=True)
    return db.x("""INSERT INTO recordings(sha256, rm_id, mode, file_path, size_bytes, status, uploaded_at, started_at,
                   duration_sec, checked_at, stt_json, transcript_json, attempts) VALUES(?,1,?,?,1,?,?,?,60,?,?,'[]',0)""",
                (f"h{time.time_ns()}", mode, rel, status, time.time(), time.time(), checked,
                 json.dumps(stt) if stt else None))


def _status(i):
    from app import db
    return db.q("SELECT status FROM recordings WHERE id=?", (i,), one=True)["status"]


def test_sweep_sets_short_rm_recordings_aside_and_keeps_their_old_status(fresh_db):
    from app import db, recordings
    whisper = {"model": "whisper", "segments": []}
    short_done = _rec(fresh_db, 2, "done", stt=whisper)
    short_new = _rec(fresh_db, 1, "new")
    long_new = _rec(fresh_db, 8, "new")
    checked = _rec(fresh_db, 2, "done", checked=time.time())          # a person's work is left alone
    res = recordings.sweep_too_short()
    assert res == {"set_aside": 2, "put_back": 0}
    assert [_status(i) for i in (short_done, short_new, long_new, checked)] == ["too_short", "too_short", "new", "done"]
    cache = json.loads(db.q("SELECT stt_json FROM recordings WHERE id=?", (short_done,), one=True)["stt_json"])
    assert cache["model"] == "whisper" and cache["too_short"]["prev_status"] == "done" and 1.5 < cache["too_short"]["audio_s"] < 2.5
    # out of every queue: waiting, Sarvam redo
    assert recordings._count_new() == 1
    assert short_done not in [c["id"] for c in recordings.backfill_candidates()]
    # the page shows them with their audio length
    row = next(r for r in recordings.list_recordings() if r["id"] == short_new)
    assert row["status"] == "too_short" and 0.5 < row["short_audio_s"] < 1.5

    # turned off: everything goes back exactly as it was
    recordings.MIN_AUDIO_S = 0
    assert recordings.sweep_too_short() == {"set_aside": 0, "put_back": 2}
    assert [_status(i) for i in (short_done, short_new)] == ["done", "new"]
    assert json.loads(db.q("SELECT stt_json FROM recordings WHERE id=?", (short_done,), one=True)["stt_json"]) == whisper


def test_new_short_upload_is_set_aside_before_any_transcription(fresh_db, monkeypatch):
    from app import db, recordings
    monkeypatch.setattr(recordings, "_transcribe", lambda *a: pytest.fail("short audio must not be transcribed"))
    i = _rec(fresh_db, 1, "new")
    recordings.process_one(db.q("SELECT * FROM recordings WHERE id=?", (i,), one=True))
    assert _status(i) == "too_short"
    called = []
    monkeypatch.setattr(recordings.report, "make_summary", lambda rid: called.append(rid))
    monkeypatch.setattr(recordings.llm_engine, "provider", lambda: "groq")
    recordings._write_summary(i)
    assert called == []


def test_dc_and_employee_recordings_are_out_of_scope(fresh_db):
    from app import recordings
    dc = _rec(fresh_db, 1, "done", mode="dc")
    recordings.sweep_too_short()
    assert _status(dc) == "done"
