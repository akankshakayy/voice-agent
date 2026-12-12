import base64
import json
import os
import tempfile

import numpy as np
import pytest

os.environ["AGENT_ENGINE"] = "rules"
os.environ["COOKIE_PATH"] = "/"

from app import telephony  # noqa: E402

TEST_CSP_PHONE = "9000000101"


def tone(seconds, amp=3000):
    t = np.arange(int(telephony.RATE * seconds)) / telephony.RATE
    return (amp * np.sin(2 * np.pi * 300 * t)).astype("<i2").tobytes()


def quiet(seconds):
    return b"\0\0" * int(telephony.RATE * seconds)


@pytest.fixture(autouse=True)
def fresh_db(monkeypatch):
    from app import db
    from app.seed import seed
    db.reset_connection(os.path.join(tempfile.mkdtemp(), "t.db"))
    seed()
    monkeypatch.setenv("KNOWLARITY_WS_KEY", "s3cret")
    monkeypatch.setenv("TELEPHONY_ALLOWED_CALLERS", TEST_CSP_PHONE)
    monkeypatch.setattr(telephony, "METRICS", os.path.join(tempfile.mkdtemp(), "turns.jsonl"))

    async def fake_speech(text, lang):
        return b"RIFF-" + text.encode(), 0.0
    monkeypatch.setattr(telephony, "speech", fake_speech)


def test_utterance_ends_after_silence_and_ignores_clicks():
    cut = telephony.Utterances()
    assert cut.feed(tone(0.06)) == []
    assert cut.feed(quiet(1.0)) == []                       # a click is not speech
    assert cut.feed(tone(0.8)) == []                        # still talking
    done = cut.feed(quiet(1.0))
    assert len(done) == 1 and len(done[0]) >= len(tone(0.8))


def test_only_listed_callers_and_the_right_key():
    assert telephony.caller_allowed("+91 90000 00101")
    assert not telephony.caller_allowed("9876543210")
    assert not telephony.caller_allowed(None)
    assert telephony.key_ok("s3cret") and not telephony.key_ok("guess")


def _ended_call(timeout=3.0):
    """The server hangs up after the client disconnects, on its own schedule: wait for it."""
    import time
    from app import db
    end = time.time() + timeout
    while True:
        call = db.q("SELECT * FROM calls ORDER BY id DESC", one=True)
        if (call and call["status"] != "ongoing" and (call.get("recording_path") or call["direction"] != "outbound")) \
                or time.time() > end:
            return call
        time.sleep(0.05)


def _start(ws, caller):
    ws.send_text(json.dumps({"uuid": "u1", "sample_rate": 16000, "from": caller, "to": "x",
                             "metadata": {"event": "websocket:connected", "call_type": "inbound"}}))


def _played(ws):
    msg = ws.receive_json()
    assert msg["type"] == "playAudio"
    return msg["data"]


def test_wrong_key_is_refused():
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    from app.main import app
    with pytest.raises(WebSocketDisconnect):
        with TestClient(app).websocket_connect("/telephony/knowlarity/guess") as ws:
            ws.receive_json()


def test_unlisted_caller_hears_a_message_and_is_hung_up():
    from fastapi.testclient import TestClient
    from app.main import app
    from app import db
    with TestClient(app).websocket_connect("/telephony/knowlarity/s3cret") as ws:
        _start(ws, "9876543210")
        assert base64.b64decode(_played(ws)["audioContent"]).startswith(b"RIFF-")
        assert _played(ws)["textContent"] == "asr_disconnect=true"
    assert db.q("SELECT COUNT(*) n FROM calls", one=True)["n"] == 0


def test_a_call_goes_through_the_agent_and_logs_latency(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from app import db
    said = iter(["मेरा DMT फेल हो गया, transaction ID TXN12345678, 5000 रुपये, आज"])
    monkeypatch.setattr(telephony, "transcribe", lambda pcm, lang: (next(said), "fake"))
    with TestClient(app).websocket_connect("/telephony/knowlarity/s3cret") as ws:
        _start(ws, TEST_CSP_PHONE)
        greeting = base64.b64decode(_played(ws)["audioContent"]).decode()
        assert greeting.startswith("RIFF-")
        ws.send_bytes(tone(0.8))
        ws.send_bytes(quiet(1.0))
        reply = base64.b64decode(_played(ws)["audioContent"]).decode()
        assert len(reply) > 5
    call = _ended_call()
    assert call["intent"] == "dmt_failed" and call["status"] != "ongoing"
    rows = [json.loads(line) for line in open(telephony.METRICS)]
    assert rows[0]["stt"] == "fake" and rows[0]["total_ms"] >= 0 and "error" not in rows[0]


def test_what_the_caller_says_while_the_agent_thinks_is_answered_next(monkeypatch):
    import time
    from fastapi.testclient import TestClient
    from app.main import app
    said = iter(["मेरा DMT फेल हो गया", "transaction ID TXN12345678 है"])

    def slow_stt(pcm, lang):
        time.sleep(0.5)
        return next(said), "fake"
    monkeypatch.setattr(telephony, "transcribe", slow_stt)
    with TestClient(app).websocket_connect("/telephony/knowlarity/s3cret") as ws:
        _start(ws, TEST_CSP_PHONE)
        _played(ws)
        ws.send_bytes(tone(0.8) + quiet(1.0))
        ws.send_bytes(tone(0.8) + quiet(1.0))      # arrives while the first turn is still being transcribed
        _played(ws)
        _played(ws)
    rows = [json.loads(line) for line in open(telephony.METRICS)]
    assert len(rows) == 2 and all("error" not in r for r in rows)
