"""The demo features: brain per call, outbound purposes (slab target), open items, call notes, the two-sided
recording, outbound phone calls behind their switch, the recordings pause window and the voice speed-ups."""
import base64
import io
import json
import os
import tempfile
import wave
from datetime import datetime

import numpy as np
import pytest

os.environ["AGENT_ENGINE"] = "rules"
os.environ["COOKIE_PATH"] = "/"

from app import agent, call_notes, db, telephony  # noqa: E402

CSP_PHONE = "9000000101"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    from app.seed import seed
    db.reset_connection(os.path.join(tempfile.mkdtemp(), "t.db"))
    seed()
    monkeypatch.setenv("KNOWLARITY_WS_KEY", "s3cret")
    monkeypatch.setenv("TELEPHONY_ALLOWED_CALLERS", CSP_PHONE)
    monkeypatch.setattr(telephony, "METRICS", os.path.join(tempfile.mkdtemp(), "turns.jsonl"))


def _csp():
    return db.q("SELECT * FROM csps WHERE phone=?", (CSP_PHONE,), one=True)


def _wav(seconds=0.5, rate=16000):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes((3000 * np.sin(np.arange(int(rate * seconds)) / 5)).astype("<i2").tobytes())
    return out.getvalue()


# ---------------------------------------------------------------- brain per call
def test_the_brain_is_stored_on_the_call_and_a_missing_one_is_refused():
    r = agent.start_call("inbound", csp_id=_csp()["id"], brain="rules")
    assert db.q("SELECT engine FROM calls WHERE id=?", (r["call_id"],), one=True)["engine"] == "rules"
    with pytest.raises(ValueError):
        agent.start_call("inbound", csp_id=_csp()["id"], brain="gemini")


def test_a_turn_that_falls_back_to_rules_says_so(monkeypatch):
    class Boom:
        name = "groq"

        def decide(self, state, text):
            raise RuntimeError("rate limited")
    r = agent.start_call("inbound", csp_id=_csp()["id"], brain="rules")
    monkeypatch.setattr(agent, "_engine", lambda *_: Boom())
    res = agent.handle_turn(r["call_id"], "Mera DMT transfer fail ho gaya, 5000 rupaye kat gaye")
    assert res["turn"]["fallback"] is True and res["turn"]["engine"] == "rules" and "rate limited" in res["turn"]["error"]


# ---------------------------------------------------------------- greeting, outbound purposes, open items
def test_greeting_says_ai_assistant_and_recorded():
    r = agent.start_call("inbound", csp_id=_csp()["id"], lang="en")
    assert "AI assistant" in r["reply"] and "recorded" in r["reply"]


def test_slab_reminder_speaks_the_computed_figures_not_the_llm():
    db.x("INSERT INTO csp_monthly(csp_id,month,pmjdy,pmjjby,pmsby,apy,slab) VALUES(?,?,5,8,14,2,'No Slab')",
         (_csp()["id"], datetime.now().strftime("%Y-%m")))
    r = agent.start_call("outbound", purpose="slab_target", csp_id=_csp()["id"], lang="en")
    # 3 of 4 schemes for Slab-1 (8/12/20/3): the three easiest gaps are APY 1, PMJDY 3, PMJJBY 4
    assert "No slab is reached yet this month. For Slab-1 you need 1 APY, 3 PMJDY and 4 PMJJBY more" in r["reply"]
    assert r["call"]["intent"] == "slab_target"


def test_slab_commitment_becomes_a_csp_open_item_with_its_date():
    r = agent.start_call("outbound", purpose="slab_target", csp_id=_csp()["id"])
    res = agent.handle_turn(r["call_id"], "Haan madam, 3 PMJDY aur 4 PMJJBY kar dunga, shukravar tak")
    items = res["call"]["open_items"]
    assert res["ended"] and items and items[0]["owner"] == "CSP" and items[0]["due"] == "shukravar"


def test_slab_pushback_keeps_the_call_going():
    r = agent.start_call("outbound", purpose="slab_target", csp_id=_csp()["id"])
    res = agent.handle_turn(r["call_id"], "Madam itne eligible customer hi nahi milte")
    assert not res["ended"] and "PMSBY" in res["reply"]


def test_a_raised_ticket_is_an_rm_open_item_and_a_dropped_reminder_raises_no_ticket():
    r = agent.start_call("inbound", csp_id=_csp()["id"])
    for t in ["Maine wallet se withdrawal kiya tha, paisa bank mein nahi aaya", "haan wallet se kat gaya",
              "25000 rupaye, subah 11 baje daala tha", "haan sahi hai"]:
        res = agent.handle_turn(r["call_id"], t)
    assert res["ticket"]["category"] == "wallet_withdrawal"
    assert any(o["owner"] == "RM" and res["ticket"]["ticket_no"] in o["item"] for o in res["call"]["open_items"])
    r2 = agent.start_call("outbound", purpose="slab_target", csp_id=_csp()["id"])
    agent.hangup(r2["call_id"])
    assert db.q("SELECT ticket_id FROM calls WHERE id=?", (r2["call_id"],), one=True)["ticket_id"] is None


# ---------------------------------------------------------------- call notes and sharing
def test_call_notes_from_the_call_record_and_sharing():
    r = agent.start_call("inbound", csp_id=_csp()["id"])
    agent.handle_turn(r["call_id"], "Mera DMT transfer fail ho gaya, 5000 rupaye kat gaye")
    agent.hangup(r["call_id"])
    n = call_notes.generate(r["call_id"])
    assert n["summary"] and n["brain"] == "rules"
    text = call_notes.as_text(r["call_id"])
    assert text.startswith("*Call notes:") and "*Summary*" in text
    assert call_notes.as_docx(r["call_id"])[:2] == b"PK"
    assert call_notes.email_rm(r["call_id"])["sent"] is False     # no SMTP in tests


def test_console_recording_upload_and_playback(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    monkeypatch.setenv("DEV_MODE", "1")
    c = TestClient(app, client=("127.0.0.1", 5000))
    cid = agent.start_call("inbound", csp_id=_csp()["id"])["call_id"]
    assert c.post(f"api/calls/{cid}/recording", files={"audio": ("call.webm", b"x" * 500, "audio/webm")}).json()["ok"]
    got = c.get(f"api/calls/{cid}/recording")
    assert got.status_code == 200 and got.content == b"x" * 500
    assert c.get(f"api/calls/{cid}").json()["has_recording"] is True


# ---------------------------------------------------------------- phone: outbound and recording
def test_outbound_phone_calls_are_off_and_only_dial_allowed_numbers(monkeypatch):
    with pytest.raises(telephony.OutboundRefused, match="switched off"):
        telephony.place_outbound(_csp()["id"], CSP_PHONE)
    monkeypatch.setenv("TELEPHONY_OUTBOUND", "1")
    with pytest.raises(telephony.OutboundRefused, match="not in TELEPHONY_ALLOWED_CALLERS"):
        telephony.place_outbound(_csp()["id"], "9876543210")
    with pytest.raises(telephony.OutboundRefused, match="isn't set up yet"):
        telephony.place_outbound(_csp()["id"], CSP_PHONE)
    db.x("UPDATE csps SET source='kb' WHERE id=?", (_csp()["id"],))
    with pytest.raises(telephony.OutboundRefused, match="Real CSPs"):
        telephony.place_outbound(_csp()["id"], CSP_PHONE)


def test_outbound_call_places_with_the_stream_url(monkeypatch):
    monkeypatch.setenv("TELEPHONY_OUTBOUND", "1")
    monkeypatch.setenv("KNOWLARITY_OUTBOUND_URL", "https://kn.example/call")
    monkeypatch.setenv("TELEPHONY_PUBLIC_WSS", "wss://tunnel.example")
    sent = {}

    class R:
        status_code, text = 200, "{}"

    def post(url, json, **kw):
        sent.update(url=url, body=json)
        return R()
    res = telephony.place_outbound(_csp()["id"], CSP_PHONE, "slab_target", post=post)
    assert res["placed"] and sent["body"]["customer_number"] == CSP_PHONE
    assert sent["body"]["stream_url"].startswith("wss://tunnel.example/telephony/knowlarity/s3cret?o=")


def test_outbound_stream_the_agent_speaks_first_and_the_call_is_recorded(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app

    async def speech(text, lang):
        return _wav(0.3), 0.3
    monkeypatch.setattr(telephony, "speech", speech)
    token = telephony.place_outbound(_csp()["id"], CSP_PHONE, "slab_target", dry_run=True)["token"]
    with TestClient(app).websocket_connect(f"/telephony/knowlarity/s3cret?o={token}") as ws:
        ws.send_text(json.dumps({"uuid": "o1", "sample_rate": 16000, "from": "kn", "to": CSP_PHONE,
                                 "metadata": {"call_type": "outbound"}}))
        first = ws.receive_json()["data"]
        assert base64.b64decode(first["audioContent"])[:4] == b"RIFF"
        ws.send_bytes(b"\0\0" * 1600)
        ws.send_text(json.dumps({"event": "stop"}))      # Knowlarity says the caller hung up
        from tests.test_telephony import _ended_call
        call = _ended_call()
    assert call["direction"] == "outbound" and call["purpose"] == "slab_target" and call["recording_path"]


def test_an_outbound_stream_without_our_request_is_refused():
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app).websocket_connect("/telephony/knowlarity/s3cret?o=forged") as ws:
        ws.send_text(json.dumps({"uuid": "x", "from": "kn", "to": CSP_PHONE, "metadata": {"call_type": "outbound"}}))
        assert ws.receive_json()["data"]["textContent"] == "asr_disconnect=true"
    assert db.q("SELECT COUNT(*) n FROM calls", one=True)["n"] == 0


def test_recorder_puts_the_agent_on_the_callers_timeline():
    rec = telephony.CallRecorder()
    rec.heard(b"\x10\x00" * 16000)                 # one second of the caller
    rec.played(_wav(0.5), 0.5)
    mixed = np.frombuffer(rec.mix(), dtype="<i2")
    assert len(mixed) >= 16000 and np.abs(mixed).max() > 100


# ---------------------------------------------------------------- recordings pause, voice speed-ups
def test_recordings_pause_window():
    from app.recordings import _window_left
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Asia/Kolkata")
    assert _window_left("10:00-19:00", datetime(2026, 12, 12, 12, 0, tzinfo=tz)) == 7 * 3600
    assert _window_left("10:00-19:00", datetime(2026, 12, 12, 20, 0, tzinfo=tz)) == 0
    assert _window_left("22:00-06:00", datetime(2026, 12, 12, 23, 0, tzinfo=tz)) == 7 * 3600


def test_replies_start_with_a_ready_made_acknowledgement():
    from app.llm_engine import _ack_first
    from app.tts import sentences
    assert _ack_first("समझ गई जी, wallet से कटा?") == "समझ गई जी। wallet से कटा?"
    assert sentences("समझ गई जी। क्या amount debit हुआ?") == ["समझ गई जी।", "क्या amount debit हुआ?"]


def test_tunnel_mode_lets_cloudflare_reach_only_the_phone_stream(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    monkeypatch.setenv("TELEPHONY_ONLY", "1")
    monkeypatch.setenv("DEV_MODE", "1")
    c = TestClient(app, client=("127.0.0.1", 5000))
    assert c.get("api/config", headers={"cf-ray": "abc"}).status_code == 404       # via the tunnel
    assert c.get("healthz", headers={"cf-ray": "abc"}).status_code == 200
    assert c.get("api/config").status_code == 200                                 # local, dev mode
