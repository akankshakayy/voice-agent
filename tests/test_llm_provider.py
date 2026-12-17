from app import llm_engine


def _env(monkeypatch, **env):
    for k in ("LLM_PROVIDER", "GROQ_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)


def test_auto_skips_claude_code_when_cli_missing(monkeypatch):
    _env(monkeypatch, GROQ_API_KEY="x")
    monkeypatch.setattr(llm_engine.shutil, "which", lambda name: None)
    assert llm_engine.provider() == "groq"


def test_auto_without_cli_or_keys_has_no_provider(monkeypatch):
    _env(monkeypatch)
    monkeypatch.setattr(llm_engine.shutil, "which", lambda name: None)
    assert llm_engine.provider() is None


def test_auto_prefers_claude_code_when_cli_installed(monkeypatch):
    _env(monkeypatch, GROQ_API_KEY="x")
    monkeypatch.setattr(llm_engine.shutil, "which", lambda name: "/usr/bin/claude")
    assert llm_engine.provider() == "claude-code"


def test_playbook_from_real_calls_is_in_the_instructions(monkeypatch):
    from app import llm_engine
    state = {"lang": "hi", "direction": "inbound", "purpose": "support"}
    monkeypatch.delenv("AGENT_PLAYBOOK", raising=False)
    monkeypatch.setenv("AGENT_CARDS", "off")          # the playbook prompt (cards replace it by default)
    inbound = llm_engine._system_prompt(state)[0]
    assert "HOW REAL RMs HANDLE CALLS FROM CSPs" in inbound and "HOW REAL RMs RUN CALLS TO CSPs" not in inbound
    outbound = llm_engine._system_prompt({**state, "direction": "outbound", "purpose": "slab_target"})[0]
    assert "HOW REAL RMs RUN CALLS TO CSPs" in outbound and "HOW REAL RMs HANDLE CALLS FROM CSPs" not in outbound
    monkeypatch.setenv("AGENT_PLAYBOOK", "off")
    assert "HOW REAL RMs" not in llm_engine._system_prompt(state)[0]


def test_cards_replace_the_playbook_by_default(monkeypatch):
    from app import llm_engine
    monkeypatch.delenv("AGENT_CARDS", raising=False)
    prompt = llm_engine._system_prompt({"lang": "hi", "direction": "inbound", "purpose": "support"})[0]
    assert "USE CASES (id: title" in prompt and "withdrawal_not_received" in prompt and "HOW REAL RMs" not in prompt
