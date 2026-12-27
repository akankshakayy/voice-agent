import base64
import json
import os
import tempfile

import numpy as np
import pytest

os.environ["AGENT_ENGINE"] = "rules"
os.environ["COOKIE_PATH"] = "/"

from app import twilio_line as tw  # noqa: E402

ME, KEY = "9000000101", "k" * 24


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    from app import db
    from app.seed import seed
    db.reset_connection(os.path.join(tempfile.mkdtemp(), "t.db"))
    seed()
    db.x("UPDATE csps SET source='synthetic' WHERE id=(SELECT MIN(id) FROM csps)")
    for k, v in {"TWILIO_ACCOUNT_SID": "ACtest", "TWILIO_AUTH_TOKEN": "t", "TWILIO_NUMBER": "+15005550006", "TWILIO_STREAM_KEY": KEY,
                 "TELEPHONY_PUBLIC_WSS": "wss://x.test", "TELEPHONY_ALLOWED_CALLERS": ME, "TWILIO_OUTBOUND": "1"}.items():
        monkeypatch.setenv(k, v)


def test_code():
    from app import db
    return db.q("SELECT csp_code FROM csps WHERE source='synthetic' LIMIT 1", one=True)["csp_code"]


test_code.__test__ = False


class Answer:
    status_code = 201

    def json(self):
        return {"sid": "CA1", "status": "queued"}


def test_sound_survives_the_phone_format():
    t = np.arange(16000) / 16000
    x = (8000 * np.sin(2 * np.pi * 440 * t)).astype("<i2")
    down, up = tw.Down(), tw.Up()
    out = b"".join(up(tw.ulaw_to_pcm(tw.pcm_to_ulaw(down(x[i:i + 512].tobytes())))) for i in range(0, 15872, 512))
    y = np.frombuffer(out, "<i2").astype(float)
    assert len(y) == 15872
    best = max(np.corrcoef(x[1000:9000], y[1000 + d:9000 + d])[0, 1] for d in range(60))
    assert best > 0.995 and 0.9 < y[2000:].std() / x[2000:].std() < 1.1
    v = np.array([0, 5, -5, 1000, -1000, 32767, -32768])
    assert np.all(np.abs(tw.ulaw_to_pcm(tw.pcm_to_ulaw(v)) - v) <= np.maximum(8, np.abs(v) * 0.05))


@pytest.mark.parametrize("change,why", [({"TWILIO_OUTBOUND": "0"}, "TWILIO_OUTBOUND"), ({"TELEPHONY_ALLOWED_CALLERS": "9111111111"}, "ALLOWED"),
                                        ({"TWILIO_STREAM_KEY": "short"}, "16 characters")])
def test_not_called_when_it_must_not_be(monkeypatch, change, why):
    for k, v in change.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(tw.Refused, match=why):
        tw.place(ME, test_code(), post=lambda *a, **k: pytest.fail("contacted Twilio"))


def test_real_csp_is_never_used():
    from app import db
    code = test_code()
    db.x("UPDATE csps SET source='kb' WHERE csp_code=?", (code,))
    with pytest.raises(tw.Refused, match="test CSPs"):
        tw.place(ME, code, post=lambda *a, **k: pytest.fail("contacted Twilio"))


def test_a_placed_call_opens_one_stream():
    sent = {}
    tw.place(ME, test_code(), post=lambda url, **k: sent.update(k) or Answer())
    assert sent["data"]["To"] == "+91" + ME and "<Connect><Stream" in sent["data"]["Twiml"]
    f = tw.ticket_for(test_code(), ME, "support", "rules")
    assert not tw.ticket_ok({**f, "to": "9111111111"}) and not tw.ticket_ok({**f, "exp": "1"}) and not tw.ticket_ok({})
    assert tw.ticket_ok(f) and not tw.ticket_ok(f)


def test_the_agent_speaks_and_the_call_is_logged(monkeypatch):
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    from app import db, main, voice

    async def tone(text, lang, keep=False):
        return (8000 * np.sin(np.arange(8000) / 6)).astype("<i2").tobytes()
    monkeypatch.setattr(voice.VoiceCall.__init__, "__defaults__", ("hi", lambda x: False, None, tone))
    c = TestClient(main.app)
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/telephony/twilio/wrong") as ws:
            ws.receive_text()
    f = tw.ticket_for(test_code(), ME, "support", "rules")
    loud = 0
    with c.websocket_connect(f"/telephony/twilio/{KEY}") as ws:
        ws.send_text(json.dumps({"event": "connected"}))
        ws.send_text(json.dumps({"event": "start", "streamSid": "MZ1", "start": {"customParameters": f}}))
        silence = json.dumps({"event": "media", "media": {"payload": base64.b64encode(b"\xff" * 160).decode()}})
        for _ in range(60):
            ws.send_text(silence)
        for _ in range(30):
            m = json.loads(ws.receive_text())
            assert m["streamSid"] == "MZ1"
            loud = max(loud, int(np.abs(tw.ulaw_to_pcm(base64.b64decode(m["media"]["payload"]))).max()))
        ws.send_text(json.dumps({"event": "stop"}))
    assert loud > 6000
    row = db.q("SELECT direction, status, flow_json FROM calls ORDER BY id DESC LIMIT 1", one=True)
    assert row["direction"] == "outbound" and row["status"] != "ongoing" and row["flow_json"]
