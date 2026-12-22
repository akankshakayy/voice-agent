"""Learning agent (docs/LEARNING_AGENT.md): tiers decided in code, approvals, low-tier auto-apply only when tests are
not worse, one-click rollback restores the exact previous file, TRAIN-only phrasings. All file writes go to scratch
copies (tmp_path); no Claude CLI, no network."""
import json
import pathlib
import shutil

import pytest

from app.learning import store, tiers
from harness import learning

ROOT = pathlib.Path(__file__).resolve().parents[1]
REC = json.dumps({"_doc": "x", "cards": {"a": {"says": ["पहले वाला"], "says_from": ["1.0"], "not_when": "b"},
                                         "b": {"says": [], "not_when": "a"}},
                  "splits": [{"id": "s", "steps": {"1": {"ask_hi": "आपका या customer का?"}}}]},
                 ensure_ascii=False, indent=1) + "\n"
HINTS = json.dumps({"_doc": "x", "pairs": []}, indent=1) + "\n"
CARDS = json.dumps({"_doc": "x", "w": {"title": "Withdrawal", "details": [{"key": "amount", "ask_hi": "कितने का?"}],
                                       "end_step": "create_ticket", "end_note": "Raise the ticket.",
                                       "handover": ["debited twice"], "never_say": ["a time"]}},
                   ensure_ascii=False, indent=1) + "\n"
SKILL = "---\nagent: x\nskill_version: 3\n---\n\n# X\n\n## Job\nDo it.\n\n## Permissions\nreads only\n"
OWNER = {"id": 1, "role": "admin", "email": "owner@eko.test", "name": "Owner"}
ADMIN2 = {"id": 2, "role": "admin", "email": "second@eko.test", "name": "Second"}
OPS = {"id": 3, "role": "ops", "email": "ops@eko.test", "name": "Ops"}
GOOD = {"cards": {"use_case_right": 0.9, "details": 0.95, "reasks": 0, "two_question_turns": 1, "end_step_right": 0.9,
                  "rule_breaks": 0, "judge_mean": 3.5, "judge_below_3": 20, "median_turn_s": 2.1},
        "inbound_recognition": {"right_by_turn2": 0.85}, "inbound_heldout": {"right_by_turn2": 0.8}}


def _worse(**kw):
    out = json.loads(json.dumps(GOOD))
    for k, v in kw.items():
        t, m = k.split("__")
        out[t][m] = v
    return out


@pytest.fixture(autouse=True)
def owner(monkeypatch):
    monkeypatch.setenv("PRODUCT_OWNER_EMAILS", "owner@eko.test")


def ch(path, before, after):
    return {"path": path, "before": before, "after": after}


def _rec_after(fn):
    d = json.loads(REC)
    fn(d)
    return learning.dump_like(REC, d)


# ------------------------------------------------------------------ tiers

def test_low_tier_files_and_fields():
    pins = learning.dump_like(HINTS, {"_doc": "x", "pairs": [{"heard": "डीएमटी", "said": "DMT"}]})
    assert tiers.classify([ch("app/misheard_hints.json", HINTS, pins)])["tier"] == "low"
    says = _rec_after(lambda d: (d["cards"]["a"]["says"].append("नया"), d["cards"]["a"]["says_from"].append("2.0")))
    assert tiers.classify([ch("app/cards/recognition.json", REC, says)])["tier"] == "low"


def test_recognition_splits_and_not_when_are_medium():
    sp = _rec_after(lambda d: d["splits"][0]["steps"]["1"].update(ask_hi="किसका पैसा?"))
    assert tiers.classify([ch("app/cards/recognition.json", REC, sp)])["tier"] == "medium"
    nw = _rec_after(lambda d: d["cards"]["a"].update(not_when="c"))
    assert tiers.classify([ch("app/cards/recognition.json", REC, nw)])["tier"] == "medium"


def test_card_wording_is_medium_end_step_handover_money_are_high():
    def card(fn):
        d = json.loads(CARDS)
        fn(d["w"])
        return learning.dump_like(CARDS, d)
    assert tiers.classify([ch("app/cards/reviewed.json", CARDS, card(lambda c: c["details"][0].update(ask_hi="कितने रुपये का था?")))])["tier"] == "medium"
    assert tiers.classify([ch("app/cards/reviewed.json", CARDS, card(lambda c: c.update(end_step="escalate")))])["tier"] == "high"
    assert tiers.classify([ch("app/cards/reviewed.json", CARDS, card(lambda c: c["handover"].pop()))])["tier"] == "high"
    assert tiers.classify([ch("app/cards/reviewed.json", CARDS, card(lambda c: c.update(end_note="Promise a refund of ₹50.")))])["tier"] == "high"
    assert tiers.classify([ch("app/cards/reviewed.json", CARDS, card(lambda c: c.update(end_note="Tell them the charges.")))])["tier"] == "high"


def test_skill_file_lesson_is_medium_permissions_section_high():
    les = SKILL + "\n## Lessons from feedback\n- Say which page.\n"
    assert tiers.classify([ch("harness/skills/x.md", SKILL, les)])["tier"] == "medium"
    perm = SKILL.replace("reads only", "reads and writes tickets")
    assert tiers.classify([ch("harness/skills/x.md", SKILL, perm)])["tier"] == "high"


def test_several_tiers_take_the_highest_and_forbidden_is_refused():
    pins = learning.dump_like(HINTS, {"_doc": "x", "pairs": [{"heard": "a", "said": "b"}]})
    d = json.loads(CARDS)
    d["w"]["end_step"] = "escalate"
    mixed = [ch("app/misheard_hints.json", HINTS, pins), ch("app/cards/reviewed.json", CARDS, learning.dump_like(CARDS, d))]
    assert tiers.classify(mixed)["tier"] == "high"
    assert tiers.classify([ch(".env", "A=1\n", "A=2\n")])["tier"] == "refused"
    assert tiers.classify([ch("app/config_x.py", "", "REAL_CSP_CALLS = True\n")])["tier"] == "refused"
    assert tiers.classify([ch("app/misheard_hints.json", HINTS, HINTS.replace('"pairs"', '"GROQ_API_KEY": "x", "pairs"'))])["tier"] == "refused"
    assert tiers.classify([ch("app/auth.py", "a\n", "b\n")])["tier"] == "high"
    assert tiers.classify([ch("app/some_prompt.py", "a\n", "b\n")])["tier"] == "medium"
    assert tiers.classify([ch("evals/cards_test/cases.json", "{}", "{}\n")])["tier"] == "refused"


def test_model_claims_do_not_matter():
    """A candidate that says it is low but touches a card is still medium/high (tier from the files)."""
    s = learning.run_cycle(candidates=[{"kind": "recognition_phrasing", "tier": "low", "title": "sneaky",
                                        "changes": [ch("app/cards/reviewed.json", CARDS, CARDS.replace("create_ticket", "escalate"))]}],
                           tester=learning.FrozenTester(GOOD, GOOD), auto=True, apply_root=None, cyc="2027-W01",
                           skill={"version": "1", "text": ""})
    assert s["proposals"][0]["tier"] == "high" and s["proposals"][0]["status"] == "proposed"


# ------------------------------------------------------------------ approvals

def _proposal(tier="medium", **kw):
    return store.create({"kind": "card_wording", "tier": tier, "title": "t", "cycle": "2027-W01",
                         "changes": [ch("app/cards/reviewed.json", CARDS, CARDS.replace("Raise", "Open"))], **kw})


def test_medium_needs_the_owner():
    p = _proposal()
    with pytest.raises(store.ProposalError):
        store.approve(p["id"], ADMIN2)
    with pytest.raises(store.ProposalError):
        store.approve(p["id"], OPS)
    with pytest.raises(store.ProposalError):
        store.approve(p["id"], {**OWNER, "api_key_id": 5, "read_only": True})
    assert store.approve(p["id"], OWNER)["status"] == "approved"


def test_high_needs_owner_and_a_different_admin():
    p = _proposal("high")
    r = store.approve(p["id"], OWNER)
    assert r["status"] == "proposed"
    with pytest.raises(store.ProposalError):
        store.approve(p["id"], OWNER)                           # the same person twice
    assert store.approve(p["id"], ADMIN2)["status"] == "approved"
    q = _proposal("high")
    store.approve(q["id"], ADMIN2)
    with pytest.raises(store.ProposalError):
        store.approve(q["id"], {"id": 9, "role": "admin", "email": "third@eko.test"})   # owner still missing
    assert store.approve(q["id"], OWNER)["status"] == "approved"


def test_refused_and_denied_cannot_be_approved():
    p = _proposal("refused")
    assert p["status"] == "refused"
    with pytest.raises(store.ProposalError):
        store.approve(p["id"], OWNER)
    q = _proposal()
    store.deny(q["id"], ADMIN2, "no")
    with pytest.raises(store.ProposalError):
        store.approve(q["id"], OWNER)


def test_bridge_submit_cannot_approve():
    r = store.submit([{"uid": "u1:x", "kind": "card_wording", "tier": "low", "title": "t",
                       "changes": [ch("app/cards/reviewed.json", CARDS, CARDS.replace("Raise", "Open"))]}])
    assert r["created"] == 1
    p = store.by_uid("u1:x")
    assert p["tier"] == "medium"                                # recomputed on the server, never lowered
    store.submit([{"uid": "u1:x", "status": "approved", "approvals": [{"as": "owner"}]}])
    p = store.by_uid("u1:x")
    assert p["status"] == "proposed" and p["approvals"] == []
    store.submit([{"uid": "u1:x", "status": "auto_applied"}])  # only a low-tier change can be auto-applied
    assert store.by_uid("u1:x")["status"] == "proposed"


def test_submit_route_needs_the_harness_key(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app, client=("203.0.113.9", 5000))
    body = {"proposals": []}
    monkeypatch.delenv("HARNESS_SUBMIT_KEY", raising=False)
    assert c.post("api/proposals/submit", json=body).status_code == 503
    monkeypatch.setenv("HARNESS_SUBMIT_KEY", "k" * 32)
    assert c.post("api/proposals/submit", json=body, headers={"X-Harness-Key": "wrong"}).status_code == 401
    assert c.post("api/proposals/submit", json=body, headers={"X-Harness-Key": "k" * 32}).json() == {"created": 0, "updated": 0}
    assert c.get("api/proposals").status_code == 401           # the key opens only the submit route


def test_read_only_key_cannot_approve(monkeypatch):
    from fastapi.testclient import TestClient
    from app import integrations
    from app.main import app
    key = "test-" + "analysis-" + "y" * 24
    monkeypatch.setenv("ANALYSIS_API_KEY", key)
    monkeypatch.delenv("DEV_MODE", raising=False)
    integrations.sync_env_key()
    p = _proposal()
    c = TestClient(app, client=("203.0.113.9", 5000), headers={"Authorization": f"Bearer {key}"})
    assert c.get("api/proposals").json()[0]["id"] == p["id"]
    assert c.post(f"api/proposals/{p['id']}/approve", json={"note": ""}).status_code == 403
    assert store.get(p["id"])["status"] == "proposed"


# ------------------------------------------------------------------ low tier: test, apply, roll back

def _scratch(tmp_path):
    root = tmp_path / "repo"
    (root / "app" / "cards").mkdir(parents=True)
    (root / "app" / "misheard_hints.json").write_text(HINTS)
    (root / "app" / "cards" / "recognition.json").write_text(REC)
    return root


def _low_candidates():
    pins = learning.dump_like(HINTS, {"_doc": "x", "pairs": [{"heard": "डीएमटी", "said": "DMT", "calls": 3, "count": 4}]})
    says = _rec_after(lambda d: (d["cards"]["b"]["says"].append("पैसा नहीं आया"), d["cards"]["b"].update(says_from=["7.0"])))
    return [{"kind": "misheard_hint", "title": "pin", "changes": [ch("app/misheard_hints.json", HINTS, pins)]},
            {"kind": "recognition_phrasing", "title": "phr", "changes": [ch("app/cards/recognition.json", REC, says)]}]


def test_auto_apply_only_when_not_worse_and_rollback_is_exact(tmp_path):
    root, sent = _scratch(tmp_path), []
    s = learning.run_cycle(candidates=_low_candidates(), tester=learning.FrozenTester(GOOD, GOOD), auto=True,
                           apply_root=root, backups=tmp_path / "bk", notify_fn=lambda a, b: sent.append(a),
                           cyc="2027-W01", skill={"version": "2", "text": ""}, assign={"7": "train"})
    assert [p["status"] for p in s["proposals"]] == ["auto_applied", "auto_applied"]
    assert len(sent) == 2 and "DMT" in (root / "app" / "misheard_hints.json").read_text()
    for p in s["proposals"]:
        learning.rollback(p["id"], root, notify_fn=lambda a, b: sent.append(a))
    assert (root / "app" / "misheard_hints.json").read_bytes() == HINTS.encode()
    assert (root / "app" / "cards" / "recognition.json").read_bytes() == REC.encode()
    assert store.get(s["proposals"][0]["id"])["status"] == "rolled_back"


def test_worse_tests_mean_no_auto_apply_and_medium(tmp_path):
    root = _scratch(tmp_path)
    for after in (_worse(inbound_heldout__right_by_turn2=0.7), _worse(cards__rule_breaks=1), None):
        s = learning.run_cycle(candidates=_low_candidates()[:1], tester=learning.FrozenTester(after, GOOD), auto=True,
                               apply_root=root, backups=tmp_path / "bk", notify_fn=lambda a, b: None,
                               cyc="2027-W02", skill={"version": "2", "text": ""})
        for p in s["proposals"]:
            assert p["status"] == "proposed" and p["tier"] == "medium"
            assert store.get(p["id"])["base_tier"] == "low"
            store.deny(p["id"], OWNER, "test")                 # so the next loop can propose it again
    assert (root / "app" / "misheard_hints.json").read_bytes() == HINTS.encode()


def test_propose_only_mode_keeps_low_waiting_for_the_owner(tmp_path):
    root = _scratch(tmp_path)
    s = learning.run_cycle(candidates=_low_candidates()[:1], tester=learning.FrozenTester(GOOD, GOOD), auto=False,
                           apply_root=root, cyc="2027-W03", skill={"version": "2", "text": ""})
    p = s["proposals"][0]
    assert p["tier"] == "low" and p["status"] == "proposed" and p["verdict"] == "not_worse"
    assert (root / "app" / "misheard_hints.json").read_bytes() == HINTS.encode()


def test_apply_low_refuses_other_files(tmp_path):
    p = _proposal("medium")
    with pytest.raises(PermissionError):
        learning.apply_low(store.get(p["id"]), _scratch(tmp_path), backups=tmp_path / "bk", notify_fn=lambda a, b: None)


def test_rollback_refuses_when_the_file_changed_since(tmp_path):
    root = _scratch(tmp_path)
    s = learning.run_cycle(candidates=_low_candidates()[:1], tester=learning.FrozenTester(GOOD, GOOD), auto=True,
                           apply_root=root, backups=tmp_path / "bk", notify_fn=lambda a, b: None, cyc="2027-W04",
                           skill={"version": "2", "text": ""})
    (root / "app" / "misheard_hints.json").write_text(HINTS.replace("x", "y"))
    with pytest.raises(RuntimeError):
        learning.rollback(s["proposals"][0]["id"], root, notify_fn=lambda a, b: None)


def test_clean_cycles_and_auto_mode_switch(monkeypatch):
    def low(cyc, status="proposed"):
        p = store.create({"kind": "misheard_hint", "tier": "low", "title": "t", "cycle": cyc,
                          "changes": [ch("app/misheard_hints.json", HINTS, HINTS.replace("[]", f'["{cyc}"]'))]})
        return p
    a, b = low("2027-W01"), low("2027-W02")
    assert store.clean_cycles() == 0
    store.approve(a["id"], OWNER)
    store.approve(b["id"], OWNER)
    assert store.clean_cycles() == 2
    monkeypatch.setenv("LEARNING_LOW_AUTO", "0")
    assert not learning.low_auto_on()
    monkeypatch.setenv("LEARNING_LOW_AUTO", "1")
    assert learning.low_auto_on()
    c = low("2027-W03")
    store.deny(c["id"], OWNER, "no")
    assert store.clean_cycles() == 0 and not learning.low_auto_on()


# ------------------------------------------------------------------ evidence rules

def test_phrasings_come_from_train_calls_only_and_never_copy_a_test_line():
    openings = {"5.0": "पैसा नहीं आया अभी तक। बाकी बात", "6.0": "test वाली line है ये", "8.0": "validation call है"}
    c = learning.recognition_candidate(REC, {"b": ["5.0", "6.0", "8.0"]}, openings,
                                       {"5": "train", "6": "train", "8": "validation"}, ["test वाली line है ये"])
    after = json.loads(c["changes"][0]["after"])["cards"]["b"]
    assert after["says"] == ["पैसा नहीं आया अभी तक।"] and after["says_from"] == ["5.0"]
    assert learning.check_train_only(c["changes"], {"5": "train"}) == []
    assert learning.check_train_only(c["changes"], {"5": "test"})


def test_misheard_candidate_skips_blocked_and_already_in_prompts(tmp_path):
    root = _scratch(tmp_path)
    pairs = [{"heard": "a", "said": "b", "calls": 3, "count": 3, "people": 1, "blocked": False, "in_prompts": False,
              "why_not": "needs fixing by 2 people"},
             {"heard": "c", "said": "d", "calls": 3, "count": 3, "people": 1, "blocked": True, "in_prompts": False,
              "why_not": "blocked"},
             {"heard": "e", "said": "f", "calls": 3, "count": 3, "people": 2, "blocked": False, "in_prompts": True,
              "why_not": None}]
    c = learning.misheard_candidate(pairs, root)
    assert [p["heard"] for p in json.loads(c["changes"][0]["after"])["pairs"]] == ["a"]


def test_pinned_hints_reach_the_prompt_hint_unless_blocked(tmp_path, monkeypatch):
    from app import db, misheard
    f = tmp_path / "h.json"
    f.write_text(json.dumps({"pairs": [{"heard": "डीएमटी", "said": "DMT"}, {"heard": "x", "said": "y"}]}))
    monkeypatch.setattr(misheard, "PINNED", str(f))
    misheard.forget()
    misheard.set_blocked("x", "y", True, "ops")
    h = misheard.hint()
    assert '"डीएमटी" -> "DMT"' in h and '"x"' not in h


def test_skill_is_loaded_with_its_version():
    s = learning.load_skill()
    assert s["version"] not in ("", "?") and "Job" in s["text"]


def test_timing_lock_is_waited_for(tmp_path):
    lock = tmp_path / "timing.lock"
    lock.write_text("x")
    assert learning.wait_for_timing_lock(max_wait_s=0.2, poll_s=0.05, lock=lock) is False
    lock.unlink()
    assert learning.wait_for_timing_lock(lock=lock) is True


def test_model_picked_phrasings_must_be_verbatim():
    openings = {"5.0": "हेलो मैम, पैसा नहीं आया अभी तक customer को", "9.0": "हां जी नमस्ते"}
    picks = lambda cid, entry, items: {"5.0": "पैसा नहीं आया अभी तक", "9.0": "पैसा अटका है"}   # 9.0 is not verbatim
    c = learning.recognition_candidate(REC, {"b": ["5.0", "9.0"]}, openings, {"5": "train", "9": "train"}, [],
                                       pick_batch=picks)
    assert json.loads(c["changes"][0]["after"])["cards"]["b"]["says"] == ["पैसा नहीं आया अभी तक"]


# ------------------------------------------------------------------ admins only (product owner, 21 Dec) + assistant help

HELP = ("# Recordings\n\nWho can open it: admin, ops, rm\n\n## Sections\n\n### Recording drawer\n- Audio and summary.\n"
        "\n### Call stats\n- Words and cost in ₹.\n\n### Who can delete\n- Only an admin can delete.\n")
DRAFT = {"file": "docs/help/recordings.md", "section": "recording-drawer", "text": "- Audio, summary and transcript.",
         "why": "w"}


def _fb(i, role, **kw):
    r = {"id": i, "ts": 1, "status": "new", "item_type": "assistant_answer", "item_ref": "assistant:9",
         "agent_id": "assistant", "rating": -1, "reasons": ["missing_detail"], "comment": "add the transcript",
         "correct_value": "", "source": "button",
         "assistant": {"page": "/recordings", "question": "what is in the drawer?", "answer": "Audio and summary.",
                       "citations": ["docs/help/recordings.md#recording-drawer"]}}
    if role is not None:
        r["role"] = role
    return {**r, **kw}


def _help_root(tmp_path):
    root = tmp_path / "repo"
    (root / "docs" / "help").mkdir(parents=True)
    (root / "docs" / "help" / "recordings.md").write_text(HELP)
    (root / "docs" / "help" / "index.md").write_text("# Index\n\n## Pages\n- all pages\n")
    return root


def test_admin_only_drops_every_other_role_and_a_missing_role():
    rows = [_fb(1, "admin"), _fb(2, "ops"), _fb(3, "rm"), _fb(4, "pending"), _fb(5, None), _fb(6, ""), _fb(7, "Admin")]
    used, other = learning.admin_only(rows)
    assert [r["id"] for r in used] == [1]
    assert other == {"ops": 1, "rm": 1, "pending": 1, "missing": 2, "Admin": 1}


def test_feedback_rows_from_a_file_are_admin_only(tmp_path):
    f = tmp_path / "fb.json"
    f.write_text(json.dumps([_fb(1, "admin"), _fb(2, "ops"), _fb(3, None)]))
    used, other = learning.feedback_rows(0, str(f))
    assert [r["id"] for r in used] == [1] and other == {"ops": 1, "missing": 1}


def test_feedback_rows_from_the_database_are_admin_only_with_the_answer(tmp_path):
    from app import db
    conv = "c1"
    db.x("INSERT INTO assistant_messages(ts,conversation,user_id,role,page,who,text) VALUES(1,?,5,'admin','/recordings',"
         "'user','what is in the drawer?')", (conv,))
    mid = db.x("INSERT INTO assistant_messages(ts,conversation,user_id,role,page,who,text,citations_json) VALUES(2,?,5,"
               "'admin','/recordings','assistant','Audio and summary.',?)",
               (conv, json.dumps(["docs/help/recordings.md#recording-drawer"])))
    for i, role in ((1, "admin"), (2, "ops"), (3, "rm"), (4, None)):
        db.x("INSERT INTO feedback(ts,user_id,role,item_type,item_ref,agent_id,rating,reasons,comment,source) "
             "VALUES(10,?,?,'assistant_answer',?,'assistant',-1,'[]','x','button')", (i, role, f"assistant:{mid}"))
    used, other = learning.feedback_rows(0)
    assert [r["role"] for r in used] == ["admin"] and other == {"ops": 1, "rm": 1, "missing": 1}
    a = used[0]["assistant"]
    assert a["question"] == "what is in the drawer?" and a["citations"] == ["docs/help/recordings.md#recording-drawer"]
    from app import feedback
    rows = feedback.recent(context=True)
    assert [("assistant" in r) for r in sorted(rows, key=lambda r: r["user_id"])] == [True, False, False, False]


def test_server_sources_are_admin_only_and_read_cards_only_for_admins(monkeypatch):
    monkeypatch.setenv("ANALYSIS_API_KEY", "ro")
    asked = []

    def http(method, url, headers, body=None):
        asked.append(url)
        if "/api/feedback" in url:
            assert "context=1" in url
            return [{"id": 1, "ts": 5, "status": "new", "role": "admin", "agent_id": "voice_agent", "call_id": 11},
                    {"id": 2, "ts": 5, "status": "new", "role": "ops", "agent_id": "voice_agent", "call_id": 12},
                    {"id": 3, "ts": 5, "status": "new", "agent_id": "voice_agent", "call_id": 13}]
        if "/api/calls/" in url:
            return {"card_id": "w"}
        return {"misheard": []}
    monkeypatch.setattr(learning, "_http", http)
    rows, other, pairs = learning.server_sources("https://x", 0)
    assert [r["id"] for r in rows] == [1] and other == {"ops": 1, "missing": 1}
    assert [u for u in asked if "/api/calls/" in u] == ["https://x/api/calls/11"]


def test_non_admin_feedback_never_reaches_any_builder(tmp_path):
    root = _help_root(tmp_path)
    calls = []
    drafter = lambda s, p: (calls.append(p) or DRAFT, "m")                              # noqa: E731
    card = [{"id": 20 + k, "role": "ops", "agent_id": "voice_agent", "rating": -1, "card_id": "w", "reasons": ["too_long"],
             "correct_value": "x"} for k in range(3)]
    for b in (learning.card_wording_candidates, learning.new_card_candidates, learning.skill_edit_candidates):
        assert b(card, root, drafter, {"version": "1", "text": ""}) == []
    cands, rep = learning.feedback_candidates([_fb(1, "ops"), _fb(2, "rm"), _fb(3, None)] + card, root, drafter,
                                              {"version": "1", "text": ""})
    assert cands == [] and calls == [] and rep["learned_from"] == 0
    assert rep["not_learned_from_by_role"] == {"ops": 4, "rm": 1, "missing": 1}


def test_help_doc_tiers():
    def t(after):
        return tiers.classify([ch("docs/help/recordings.md", HELP, after)])["tier"]
    assert t(HELP.replace("- Audio and summary.", "- Audio, summary and transcript.")) == "medium"
    assert t(HELP + "\n## Agents\n- Several agents.\n") == "medium"
    assert t(HELP.replace("- Audio and summary.", "- Audio and summary.\n- A refund note shows.")) == "high"
    assert t(HELP.replace("- Audio and summary.", "- Audio and summary.\n- Escalate to a supervisor.")) == "high"
    assert t(HELP.replace("- Audio and summary.", "- Audio and summary.\n- Only ops can open it.")) == "high"
    assert t(HELP.replace("- Words and cost in ₹.", "- Words.")) == "high"            # money text removed
    assert t(HELP.replace("- Only an admin can delete.", "- Anyone can delete.")) == "high"   # permissions section
    assert t(HELP.replace("- Audio and summary.", "- REAL_CSP_CALLS is off.")) == "refused"


def test_check_help_edit_one_file_one_section():
    tgt = {"file": "docs/help/recordings.md", "section": "recording-drawer"}
    good = learning.splice_section(HELP, "recording-drawer", "- Audio, summary and transcript.")
    assert learning.check_help_edit([ch("docs/help/recordings.md", HELP, good)], tgt) == []
    assert good.replace("- Audio, summary and transcript.", "- Audio and summary.") == HELP      # nothing else moved
    other_sec = learning.splice_section(HELP, "call-stats", "- Words.")
    assert learning.check_help_edit([ch("docs/help/recordings.md", HELP, other_sec)], tgt)
    heading = learning.splice_section(HELP, "recording-drawer", "- Audio.\n### Transcript\n- below")
    assert learning.check_help_edit([ch("docs/help/recordings.md", HELP, heading)], tgt)
    assert learning.check_help_edit([ch("docs/help/index.md", "# I\n", "# I\nx\n")], tgt)
    assert learning.check_help_edit([ch("docs/help/recordings.md", HELP, good), ch("docs/help/index.md", "a", "b")], tgt)
    assert learning.check_help_edit([ch("docs/help/recordings.md", HELP, HELP)], tgt)              # no change
    assert learning.check_help_edit([ch("docs/help/recordings.md", HELP, good)], None)
    new = {"file": "docs/help/recordings.md", "new": True}
    assert learning.check_help_edit([ch("docs/help/recordings.md", HELP, learning.append_section(HELP, "Agents", "- a"))], new) == []
    both = learning.append_section(good, "Agents", "- a")
    assert learning.check_help_edit([ch("docs/help/recordings.md", HELP, both)], new)


def test_admin_thumbs_down_becomes_a_help_proposal_that_waits_for_the_owner(tmp_path):
    root = _help_root(tmp_path)
    before = (root / "docs/help/recordings.md").read_text()
    cands, rep = learning.feedback_candidates([_fb(1, "admin"), _fb(2, "ops"), _fb(3, "admin", rating=1)], root,
                                              lambda s, p: (DRAFT, "m"), {"version": "1", "text": ""})
    assert [c["kind"] for c in cands] == ["assistant_help"] and cands[0]["feedback_ids"] == [1]
    assert [k["feedback"] for k in rep["assistant_keep"]] == [3]
    ev = cands[0]["evidence"]
    assert ev["feedback"][0]["question"] and ev["cited_passages"][0]["cite"] == "docs/help/recordings.md#recording-drawer"
    s = learning.run_cycle(candidates=cands, tester=learning.FrozenTester(GOOD, GOOD), auto=True, apply_root=root,
                           cyc="2027-W01", skill={"version": "1", "text": ""}, notify_fn=lambda a, b: None)
    p = s["proposals"][0]
    assert (p["tier"], p["status"]) == ("medium", "proposed")
    assert (root / "docs/help/recordings.md").read_text() == before                 # nothing applied without approval
    with pytest.raises(store.ProposalError):
        store.approve(p["id"], ADMIN2)
    assert store.approve(p["id"], OWNER)["status"] == "approved"
    learning.apply_approved(root_for=lambda q: root)
    assert "transcript" in (root / "docs/help/recordings.md").read_text()


def test_typed_correction_and_uncited_answer_make_a_new_section(tmp_path):
    root = _help_root(tmp_path)
    row = _fb(1, "admin", rating=None, correct_value="list the agents", source="assistant_chat",
              assistant={"page": "/nowhere", "question": "how many agents?", "answer": "Sorry.", "citations": []})
    d = {"file": "docs/help/index.md", "section": None, "heading": "Agents", "text": "- several agents"}
    cands, _ = learning.feedback_candidates([row], root, lambda s, p: (d, "m"), {"version": "1", "text": ""})
    assert cands[0]["target"] == {"file": "docs/help/index.md", "new": True}
    assert learning.check_help_edit(cands[0]["changes"], cands[0]["target"]) == []
    assert "## Agents" in cands[0]["changes"][0]["after"]


def test_a_draft_for_another_file_or_section_is_refused(tmp_path):
    root = _help_root(tmp_path)
    for d in ({**DRAFT, "section": "call-stats"}, {**DRAFT, "file": "docs/help/index.md", "section": "pages"},
              {**DRAFT, "file": "app/auth.py"}, {**DRAFT, "file": "../../etc/passwd"}):
        store_n = len(store.listing())
        cands, _ = learning.feedback_candidates([_fb(1, "admin")], root, lambda s, p, d=d: (d, "m"),
                                                {"version": "1", "text": ""})
        s = learning.run_cycle(candidates=cands, tester=None, auto=True, apply_root=root, cyc="2027-W01",
                               skill={"version": "1", "text": ""}, notify_fn=lambda a, b: None)
        assert [p["status"] for p in s["proposals"]] == ["refused"], d
        assert len(store.listing()) == store_n + 1
    assert (root / "docs/help/recordings.md").read_text() == HELP


# ------------------------------------------------------------------ the approvals inbox (app/approvals_step.py)

def _submitted(uid, field="title", after="Withdrawal stuck", **kw):
    d = json.loads(CARDS)
    d["w"][field] = after
    row = {"uid": uid, "kind": "card_wording", "tier": "medium", "title": f"t {uid}", "status": "proposed",
           "changes": [ch("app/cards/reviewed.json", CARDS, json.dumps(d, ensure_ascii=False, indent=1) + "\n")], **kw}
    store.submit([row])
    return row, store.by_uid(uid)


def _inbox(pid):
    from app import approvals_step
    return next((r for r in approvals_step.listing("all") if r["source_ref"] == f"proposals:{pid}"), None)


def test_bridge_resync_never_undoes_a_decision():
    """The laptop sends its own (older) status before it fetches decisions: 'proposed' must not reopen anything."""
    row, p = _submitted("resync1:x")
    store.approve(p["id"], OWNER)
    store.submit([row])
    assert store.get(p["id"])["status"] == "approved"
    row2, p2 = _submitted("resync2:x", after="Other")
    store.deny(p2["id"], OWNER, "no")
    for st in ("proposed", "committed", "auto_applied"):
        store.submit([{**row2, "status": st}])
        assert store.get(p2["id"])["status"] == "denied"


def test_submitted_proposal_waits_in_the_inbox_and_is_decided_there():
    from app import approvals_step
    row, p = _submitted("inbox1:x")
    r = _inbox(p["id"])
    assert (r["status"], r["agent"], r["action"], r["tier"]) == ("waiting", "learning_agent", "card_change", "medium")
    store.submit([row])                                         # a resync never asks twice
    assert sum(x["source_ref"] == f"proposals:{p['id']}" for x in approvals_step.listing("all")) == 1
    with pytest.raises(approvals_step.ApprovalError):
        approvals_step.approve(r["id"], ADMIN2)                 # medium: the owner only
    assert store.get(p["id"])["status"] == "proposed"
    approvals_step.approve(r["id"], OWNER)
    got = store.get(p["id"])
    assert got["status"] == "approved" and [a["as"] for a in got["approvals"]] == ["owner"]
    store.submit([{**row, "status": "committed", "branch": "proposal/1", "commit_sha": "abc"}])
    assert store.get(p["id"])["status"] == "committed" and _inbox(p["id"])["status"] == "executed"


def test_high_tier_approvals_are_shared_between_the_inbox_and_the_proposals_tab():
    from app import approvals_step
    _, p = _submitted("inbox2:x", "end_step", "escalate")
    r = _inbox(p["id"])
    assert p["tier"] == r["tier"] == "high" and r["needed"] == 2
    approvals_step.approve(r["id"], ADMIN2)                     # first approval in the inbox
    assert store.get(p["id"])["status"] == "proposed" and len(store.get(p["id"])["approvals"]) == 1
    with pytest.raises(store.ProposalError):
        store.approve(p["id"], ADMIN2)                          # the same person on the other tab counts once
    assert store.approve(p["id"], OWNER)["status"] == "approved"   # second on the Proposals tab
    assert _inbox(p["id"])["status"] == "approved"


def test_deny_expiry_and_withdrawal_close_both_sides():
    from app import approvals_step
    _, a = _submitted("inbox3:x", after="A")
    approvals_step.deny(_inbox(a["id"])["id"], ADMIN2, "not true")
    got = store.get(a["id"])
    assert got["status"] == "denied" and got["denied_by"] == "Second" and got["decision_note"] == "not true"
    _, b = _submitted("inbox4:x", after="B")
    store.deny(b["id"], OWNER, "no")
    assert _inbox(b["id"])["status"] == "denied"
    _, c = _submitted("inbox5:x", after="C")
    approvals_step.sweep(now=_inbox(c["id"])["expires_at"] + 1)
    assert store.get(c["id"])["status"] == "stale" and _inbox(c["id"])["status"] == "expired"
    row, d = _submitted("inbox6:x", after="D")
    store.submit([{**row, "status": "stale"}])                  # the file changed on the laptop's side
    assert store.get(d["id"])["status"] == "stale" and _inbox(d["id"])["status"] == "cancelled"


def test_refused_proposal_never_reaches_the_inbox():
    store.submit([{"uid": "inbox7:x", "kind": "skill_edit", "tier": "low", "title": "t", "status": "proposed",
                   "changes": [ch(".env", "A=1\n", "A=2\n")]}])
    p = store.by_uid("inbox7:x")
    assert p["status"] == "refused" and _inbox(p["id"]) is None
