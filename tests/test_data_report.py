"""Read-only data inventory and the real-audio-length check for RM recordings (app/data_report.py)."""
import os
import shutil
import subprocess
import tempfile
import time

import pytest

os.environ["AGENT_ENGINE"] = "rules"


@pytest.fixture(autouse=True)
def fresh_db(monkeypatch):
    from app import db
    from app.seed import seed
    d = tempfile.mkdtemp()
    db.reset_connection(os.path.join(d, "t.db"))
    monkeypatch.setenv("RECORDINGS_DIR", os.path.join(d, "recordings"))
    seed()
    yield d


def _audio(path, secs):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=d={secs}", "-c:a", "aac", path], check=True)


def _rec(rel, duration, mode="rm", checked=None, prachi=None):
    from app import db
    return db.x("""INSERT INTO recordings(sha256, rm_id, mode, file_path, size_bytes, status, uploaded_at, started_at,
                   duration_sec, checked_at, prachi_api_sent_at) VALUES(?,1,?,?,1,'done',?,?,?,?,?)""",
                (f"h{time.time_ns()}", mode, rel, time.time(), time.time(), duration, checked, prachi))


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_short_rm_audio_uses_real_length_not_duration_sec(fresh_db):
    from app import data_report, db
    store = os.path.join(fresh_db, "recordings")
    _audio(os.path.join(store, "rm1/a.m4a"), 2)
    _audio(os.path.join(store, "rm1/b.m4a"), 8)
    _audio(os.path.join(store, "dc1/c.m4a"), 1)
    short = _rec("rm1/a.m4a", 95, checked=time.time(), prachi=time.time())   # phone says 95 s, file holds 2 s
    _rec("rm1/b.m4a", 8)
    _rec("dc1/c.m4a", 1, mode="dc")                                          # out of scope
    _rec("rm1/gone.m4a", 30)
    before = db.q("SELECT * FROM recordings ORDER BY id")
    rows, counts = data_report.rm_audio_lengths()
    assert db.q("SELECT * FROM recordings ORDER BY id") == before            # read-only
    assert counts["rm_recordings"] == 3 and counts["under_5s"] == 1 and counts["not_measured"] == 1
    assert counts["under_5s_but_duration_sec_5s_or_more"] == 1
    x = next(r for r in rows if r["id"] == short)
    assert 1.5 < x["audio_s"] < 2.5 and x["duration_sec"] == 95
    assert x["sent_to_prachi"] == "yes" and x["person_corrected_or_checked"] == "yes"
    inv = data_report.inventory()
    assert {m["mode"] for m in inv["by_mode"]} == {"rm", "dc"}
    assert inv["audio_on_disk"]["rm"]["files"] == 2
