"""The demo scope (app/cards/demo.json): what is asked when, what is read back, and that nothing outside it is answered."""
import pytest

from app import agent, callflow, cards, control, outbound


@pytest.fixture
def scope(monkeypatch):
    monkeypatch.setenv("DEMO_SCOPE", "1")
    return cards.load()


def ask(card, slots):
    p = control.plan(card, slots, {})
    return p["ask"]["key"] if "ask" in p else p["end"]


def test_off_means_the_normal_agent(monkeypatch):
    monkeypatch.delenv("DEMO_SCOPE", raising=False)
    assert cards.scope() == {} and "slab_simple" not in cards.load() and "withdrawal_not_received" in cards.menu()


def test_only_the_five_are_on_the_menu(scope):
    m = cards.menu()
    assert all(x in m for x in ("documents_reminder", "slab_reminder", "login_locked", "device_mapping"))
    assert "withdrawal_not_received" not in m and "off_tree at once" in m


def test_documents_ask_only_what_is_needed(scope):
    c = scope["documents_reminder"]
    assert ask(c, {}) == "document" and ask(c, {"document": "agreement"}) == "uploaded"
    assert ask(c, {"document": "agreement", "uploaded": "yes"}) == "end_call"
    no = {"document": "agreement", "uploaded": "no"}
    assert ask(c, no) == "blocker" and ask(c, {**no, "blocker": "stamp paper नहीं मिला"}) == "commit_by"
    assert ask(c, {**no, "blocker": "link नहीं खुल रहा", "commit_by": "कल"}) == "create_ticket"


def test_slab_and_password_branches(scope):
    s, p = scope["slab_reminder"], scope["login_locked"]
    assert ask(s, {"commitment": "yes"}) == "commit_by" and ask(s, {"commitment": "no"}) == "reason"
    assert ask(scope["slab_simple"], {"commitment": "मेरे सारे target पूरे हैं"}) == "end_call"
    assert ask(p, {"password_type": "login password", "id_type": "main ID"}) == "create_ticket"
    assert ask(p, {"password_type": "login password", "id_type": "sub-ID"}) == "sub_id"


def test_details_said_in_passing(scope):
    h = lambda c, t, s=None: agent._hear_details(scope[c], s or {}, t)  # noqa: E731
    assert h("login_locked", "मेरा login password lock हो गया है")["password_type"] == "login password"
    assert h("documents_reminder", "link ही नहीं खुल रहा है", {"document": "agreement"})["uploaded"] == "no"
    assert "sub_id" not in h("login_locked", "sub ID का password", {"sub_id": "मेरे लड़के की sub ID"})
    assert h("device_mapping", "x", {"serial_no": "सात सात चार दो एक नौ पाँच"})["serial_no"] == "7742195"


@pytest.mark.parametrize("card,slots,want", [
    ("documents_reminder", {"document": "agreement", "uploaded": "no", "commit_by": "30 तारीख तक कर दूँगा"}, "आप agreement 30 तारीख तक upload कर देंगे"),
    ("slab_reminder", {"commitment": "yes", "commit_by": "31 तारीख तक"}, "आप बाकी enrolment 31 तारीख तक पूरे कर लेंगे"),
    ("slab_reminder", {"commitment": "no", "can_do": "2 PMSBY और 1 APY कर दूँगी"}, "इस महीने आप 2 PMSBY और 1 APY enrolment कर पाएँगे"),
    ("login_locked", {"password_type": "login password", "id_type": "main"}, "आपकी main ID का login password reset करवाना है"),
    ("login_locked", {"password_type": "login password"}, "आपकी ID का login password reset करवाना है"),
    ("device_mapping", {"device_type": "पासबुक प्रिंटर", "has_device": "no"}, "आपको passbook printer अभी तक मिला नहीं है, और मिलने के बाद उसे आपकी ID पर map करना है"),
    ("device_mapping", {"device_type": "fingerprint", "serial_no": "7742195", "map_user_id": "मेरी ID"}, "fingerprint device, serial number 7 7 4 2 1 9 5, आपकी ID पर map करना है"),
])
def test_read_back(scope, card, slots, want):
    assert callflow.readback(scope[card], slots, "hi") == want


def test_every_line_is_free_of_promises_and_figures(scope):
    for c in cards.scope().values():
        for line in [x["hi"] for d in c["details"] for x in d.get("then") or []] + [x["hi"] for x in c.get("end_say") or []]:
            assert not control._TIME_PROMISE.search(line) and not control._DIGITS.search(line), line


def test_its_me_is_not_a_problem():
    for t in ("जी, मैं ही बोल रही हूँ", "हाँ बोल रहा हूँ जी"):
        assert callflow._ITS_ME.sub("", callflow._LEAD_YES.sub("", t)) == ""
    assert "lock" in callflow._ITS_ME.sub("", "मैं शबाना बोल रही हूँ, मेरा password lock है")


def test_a_date_just_gone_is_asked_again(scope, monkeypatch):
    assert agent._just_gone("21 तारीख तक", 28) and agent._just_gone("इक्कीस तारीख", 28)
    assert not any(agent._just_gone(x, 28) for x in ("31 तारीख तक", "28 तारीख", "5 तारीख तक", "परसों तक", "अगले महीने 15 तारीख"))
    monkeypatch.setattr(agent, "_just_gone", lambda v, today=None: "21" in v)
    s = agent._hear_details(scope["slab_simple"], {"commitment": "yes", "commit_by": "21 तारीख"}, "21 तारीख तक")
    assert ask(scope["slab_simple"], s) == "commit_by"


def test_no_device_means_no_serial_number_and_never_the_callers_own_id(scope):
    c = scope["device_mapping"]
    for t in ("मतलब मेरे पास device अभी है ही नहीं, हमको provide ही नहीं किया गया है।", "अरे मेरे पास device ही नहीं है। provide ही नहीं किया है।", "printer अभी तक मिला नहीं"):
        s = agent._hear_details(c, {"device_type": "passbook printer"}, t)
        assert s["has_device"] == "no" and ask(c, s) == "create_ticket", t
    for t in ("मेरा device अभी तक map नहीं हुआ है", "device का serial number मेरे पास नहीं है", "नया device map करवाना है"):
        assert "has_device" not in agent._hear_details(c, {}, t), t
    assert ask(c, {"device_type": "iris"}) == "serial_no"
    assert ask(c, {"device_type": "iris", "serial_no": "7742195"}) == "create_ticket"          # own ID: never asked
    assert ask(c, {"device_type": "iris", "serial_no": "7742195", "other_id": "yes"}) == "map_user_id"
    assert ask(scope["login_locked"], {"password_type": "login password"}) == "create_ticket"


def test_yes_it_is_going_on_is_a_yes():
    for t in ("हो रही है।", "बात हो रही है जी", "मेरी बात हो रही है"):
        assert callflow._TALKING.fullmatch(t), t
    assert not callflow._TALKING.fullmatch("दिक्कत हो रही है")


def test_target_already_done_is_heard(scope):
    for cid in ("slab_simple", "slab_reminder"):
        s = agent._hear_details(scope[cid], {}, "मेरे सारे target पूरे हैं, आप एक बार देख लीजिए")
        assert s["commitment"] and ask(scope[cid], s) == "end_call"
        assert "commitment" not in agent._hear_details(scope[cid], {}, "target पूरे कैसे होंगे")


def test_sub_id_said_as_a_correction_wins(scope):
    s = agent._hear_details(scope["login_locked"], {"password_type": "login", "id_type": "main ID"}, "नहीं, सब ID का है।")
    assert s["id_type"] == "sub-ID" and ask(scope["login_locked"], s) == "sub_id"


def test_ji_only_after_a_name(scope, monkeypatch):
    assert callflow.polite("ठीक है जी। Rahul जी आपको call करेंगे। क्या मैं मदद कर सकती हूँ, जी?") == "ठीक है। Rahul जी आपको call करेंगे। क्या मैं मदद कर सकती हूँ?"
    assert callflow.polite("जी, बताइए।") == "बताइए।" and callflow.polite("जी।") == "अच्छा।"
    assert callflow.fresh("ठीक है। अब बताइए।", "ठीक है। पहले वाला।") == "अच्छा। अब बताइए।"
    monkeypatch.delenv("DEMO_SCOPE")
    assert callflow.polite("ठीक है जी।") == "ठीक है जी।"


def test_a_money_worry_beside_the_answer(scope):
    assert agent._split_side("वो तो हो जाएगा 31 तारीख तक। लेकिन पिछले महीने का जो पैसा मेरा नहीं आया, वह कब आएगा?") == ("पैसे", "वो तो हो जाएगा 31 तारीख तक")
    assert agent._split_side("मेरा commission कब आएगा?")[0] == "commission"
    for t in ("customer के पास पैसे नहीं हैं", "link नहीं खुल रहा", "हाँ 31 तारीख तक"):
        assert agent._split_side(t) == ("", t)
    s = agent._hear_details(scope["slab_reminder"], {}, "हाँ, 31 तारीख तक हो जाएगा")
    assert s["commit_by"] == "31 तारीख तक" and s["commitment"] == "yes"


def test_what_did_you_say():
    for t in ("क्या बोल रहे हैं?", "क्या जी?", "फिर से बोलिए", "क्या?"):
        assert callflow._WHAT.fullmatch(t), t
    for t in ("क्या मेरा काम हो जाएगा?", "क्या बोल रहे हैं link नहीं खुलता"):
        assert not callflow._WHAT.fullmatch(t), t


def test_who_is_calling_and_how_many():
    for t in ("कौन बोल रहा है?", "आप कहाँ से बोल रहे हो", "कौन?"):
        assert callflow._WHO.search(t), t
    assert not callflow._WHO.search("कौन सा slab")
    for t in ("कितने चाहिए मुझे?", "मेरे कितने बाकी हैं", "कितना करना है"):
        assert callflow._HOW_MANY.search(t), t
    assert not callflow._HOW_MANY.search("मैं चार कर दूँगा")
    assert agent._split_side("slab 2 का कितना पैसा मिलेगा?")[0] == "पैसे"


def test_mine_are_done(scope):
    s = agent._hear_details(scope["slab_reminder"], {}, "मेरे तो पूरे हो गए हैं, आप check कर लीजिए")
    assert ask(scope["slab_reminder"], s) == "end_call"
    assert "commitment" not in agent._hear_details(scope["slab_reminder"], {}, "पूरे नहीं हो पाएँगे")
