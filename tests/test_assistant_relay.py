"""The assistant's Ollama relay: token-only access, a job goes out once and its answer comes back."""
import os
import threading

os.environ["ASSISTANT_RELAY_TOKEN"] = "test-relay-token"

from fastapi.testclient import TestClient  # noqa: E402

from app.assistant import core  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)
H = {"Authorization": "Bearer test-relay-token"}


def test_relay_needs_its_token():
    assert client.get("api/assistant/relay/next").status_code == 401
    assert client.get("api/assistant/relay/next", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post("api/assistant/relay/x", json={}, headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_relay_job_round_trip():
    core.RELAY_SEEN["t"] = 0
    out = {}

    def ask():
        out["r"] = core._relay_call({"model": "m", "messages": []}, timeout=20)
    t = threading.Thread(target=ask)
    t.start()
    job = None
    for _ in range(50):
        r = client.get("api/assistant/relay/next", headers=H)
        if r.status_code == 200:
            job = r.json()
            break
    assert job and job["body"]["model"] == "m"
    assert core.relay_up()
    again = core.relay_next(wait=0)          # taken once only
    assert again is None
    ans = {"choices": [{"message": {"content": "hello"}}]}
    assert client.post(f"api/assistant/relay/{job['id']}", json=ans, headers=H).json() == {"ok": True}
    t.join(5)
    assert out["r"] == ans
    assert client.post(f"api/assistant/relay/{job['id']}", json=ans, headers=H).status_code == 404
