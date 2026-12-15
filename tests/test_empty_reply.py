"""An empty reply from the brain must never be spoken (dead air): the turn falls back to the rules engine."""
import os
import tempfile

os.environ["AGENT_ENGINE"] = "rules"


def test_empty_brain_reply_falls_back_to_rules(monkeypatch):
    from app import agent, db
    from app.seed import seed
    db.reset_connection(os.path.join(tempfile.mkdtemp(), "t.db"))
    seed()

    class Empty:
        name = "fake"
        def decide(self, state, text):
            return {"reply": "  ", "understood": True, "intent": "pending_documents", "intent_confidence": 0.9,
                    "slots": {}, "action": "continue", "engine": "fake"}
    monkeypatch.setattr(agent, "_engine", lambda name=None: Empty())
    r = agent.start_call("inbound", lang="hi")
    res = agent.handle_turn(r["call_id"], "मेरा पैसा अटक गया है")
    assert res["reply"].strip()
    assert res["turn"]["fallback"] and "empty reply" in res["turn"]["error"]
