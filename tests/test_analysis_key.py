"""The ANALYSIS_API_KEY secret: read-only, admin reads, revocable, and a revoked key stays revoked."""
from fastapi.testclient import TestClient

from app import db, integrations

KEY = "test-" + "analysis-" + "x" * 24   # a dummy value, built so it never looks like a real key


def _client():
    from app.main import app
    return TestClient(app, client=("203.0.113.9", 5000))   # not localhost: no dev-mode admin shortcut


def test_secret_adds_a_read_only_admin_key(monkeypatch):
    monkeypatch.setenv("ANALYSIS_API_KEY", KEY)
    integrations.sync_env_key()
    s = integrations.service_for_key(KEY)
    assert s["role"] == "admin" and s["read_only"] is True
    # A normal service key is not read-only
    other = integrations.create_key("CRM")
    assert integrations.service_for_key(other["key"])["read_only"] is False


def test_read_only_key_cannot_write(monkeypatch):
    monkeypatch.setenv("ANALYSIS_API_KEY", KEY)
    monkeypatch.delenv("DEV_MODE", raising=False)
    integrations.sync_env_key()
    c = _client()
    h = {"Authorization": f"Bearer {KEY}"}
    assert c.get("api/config", headers=h).status_code == 200
    r = c.post("api/calls", headers=h, json={"direction": "inbound"})
    assert r.status_code == 403 and "read-only" in r.text


def test_revoked_key_stays_revoked_after_restart(monkeypatch):
    monkeypatch.setenv("ANALYSIS_API_KEY", KEY)
    integrations.sync_env_key()
    kid = integrations.service_for_key(KEY)["api_key_id"]
    assert integrations.revoke_key(kid)
    integrations.sync_env_key()                      # the next start-up, secret still set
    assert integrations.service_for_key(KEY) is None
    assert len(db.q("SELECT id FROM api_keys WHERE created_by=?", (integrations.ENV_KEY_SOURCE,))) == 1


def test_removing_the_secret_revokes_the_key(monkeypatch):
    monkeypatch.setenv("ANALYSIS_API_KEY", KEY)
    integrations.sync_env_key()
    monkeypatch.delenv("ANALYSIS_API_KEY")
    integrations.sync_env_key()
    assert integrations.service_for_key(KEY) is None
