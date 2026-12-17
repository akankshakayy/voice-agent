"""Conversation control in code (app/control.py) over the use-case cards (app/cards)."""
from app import cards, control as C

CARD = cards.get("withdrawal_not_received")


def test_cards_load_from_data_and_reviewed_wins():
    allc = cards.load()
    assert len(allc) >= 40 and allc["withdrawal_not_received"]["status"] == "REVIEWED"
    assert cards.for_node("slab_target_service_stop_warning") == "slab_reminder"
    assert "wallet_settlement_withdrawal_pending" not in allc          # replaced by its reviewed card
    assert cards.for_purpose("slab_target") == "slab_reminder"


def test_next_question_is_the_cards_next_missing_detail_in_order():
    assert C.plan(CARD, {}, {})["ask"]["key"] == "wallet_debited"     # card 1: "wallet se kat gaya?" first
    assert C.plan(CARD, {"wallet_debited": "yes", "amount": "500"}, {})["ask"]["key"] == "request_time"
    assert C.plan(CARD, {"wallet_debited": "yes", "amount": "500", "request_time": "5 pm"}, {}) == {"end": "create_ticket"}


def test_settlement_account_change_always_goes_to_the_rm():
    c = cards.get("settlement_wrong_account")
    assert C.plan(c, {"current_account": "SBI savings", "correct_account": "SBI current"}, {}) == {"end": "escalate"}


def test_unclear_answer_is_asked_once_more_then_skipped():
    slots, ctl = {"wallet_debited": "yes"}, {}
    ctl = C.note_asked(ctl, slots, CARD, "amount")          # asked once
    ctl = C.note_asked(ctl, slots, CARD, "amount")          # unclear: asked again
    ctl = C.note_asked(ctl, slots, CARD, None)              # still nothing -> skipped, noted as unclear
    assert slots["amount"] == C.UNCLEAR and "amount" in ctl["skipped"]
    assert C.plan(CARD, slots, ctl)["ask"]["key"] == "request_time"


def test_reply_checks():
    slots = {"wallet_debited": "हाँ", "amount": "25000"}
    step = C.plan(CARD, slots, {})
    ok = C.allowed_numbers("25000")
    assert C.problems("समझ गई जी। request किस दिन और कितने बजे डाला था?", step, CARD, slots, ok) == []
    assert "one question" in C.problems("ठीक है जी। कब डाला था? और UTR क्या है?", step, CARD, slots, ok)[0]
    assert any("already known" in p for p in C.problems("ठीक है जी। कितने रुपये का withdrawal था?", step, CARD, slots, ok))
    assert any("promises a time" in p for p in C.problems("24 घंटे में आ जाएगा। कब डाला था?", step, CARD, slots, ok))
    assert any("password" in p for p in C.problems("अपना password बताइए।", step, CARD, slots, ok))
    assert any("figures" in p for p in C.problems("5000 का refund होगा। कब डाला था?", step, CARD, slots, ok))
    assert C.problems("ठीक है जी, सब नोट कर लिया।", {"end": "create_ticket"}, CARD, slots, ok) == []
    assert C.problems("RM team जल्द देखेगी।", {"end": "create_ticket"}, CARD, slots, ok)


def test_fallback_is_the_cards_own_question():
    step = C.plan(CARD, {}, {})
    assert C.fallback(step, "hi", "ठीक है जी।") == "ठीक है जी। क्या पैसा वॉलेट से कट गया है?"


def test_draft_card_guidance_is_never_used_until_reviewed():
    draft = next(c for c in cards.load().values() if c["status"] == "DRAFT" and c.get("agent_does"))
    assert cards.guidance(draft) == [] and cards.guidance(cards.get("aeps_debited_not_received"))


def test_one_sentence_asking_two_details_counts_as_two_questions():
    c = cards.get("login_locked")
    two = "ठीक है जी। क्या यह login password है या transaction password, और screen पर कोई message दिख रहा है?"
    assert C.count_questions(two, c) == 2
    assert C.count_questions("ठीक है जी। Login के वक़्त screen पर क्या message आ रहा है?", c) == 1


def test_repair_fixes_in_code_without_asking_the_brain_again():
    slots = {"wallet_debited": "हाँ", "amount": "86000"}
    step = C.plan(CARD, slots, {})
    ok = C.allowed_numbers("86,000")
    r, dropped = C.repair("ठीक है जी, 86 हज़ार नोट किया। 24 घंटे में आ जाएगा। request कब डाला था? UTR है?", step, CARD, slots, ok)
    assert r == "ठीक है जी, 86 हज़ार नोट किया। request कब डाला था?" and len(dropped) == 2
    end = {"end": "create_ticket"}
    r, _ = C.repair("धन्यवाद जी, सब नोट कर लिया। और कुछ?", end, CARD, {**slots, "request_time": "5"}, ok)
    assert r == "धन्यवाद जी, सब नोट कर लिया।"
    r, _ = C.repair("कितने रुपये का था?", step, CARD, slots, ok)    # only a re-ask: nothing acceptable left
    assert r == ""
