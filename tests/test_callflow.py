"""The full call flow and every edge case (app/callflow.py), on the free rules engine or a scripted brain."""
import json

import pytest

from app import agent, callflow, db, i18n


@pytest.fixture
def call(monkeypatch):
    agent.force_engine("rules")
    monkeypatch.setattr(agent, "_end_brain", lambda cid: None)
    from app.seed import seed
    seed()
    sc = {}

    def start(direction="inbound", purpose="support", person=True, lang="hi"):
        r = agent.start_call(direction, "9000000101", purpose, lang=lang, flow="full")
        sc["id"] = r["call_id"]
        if person:
            agent.handle_turn(sc["id"], "हाँ जी बोल रहा हूँ" if lang == "hi" else "yes")
        return r

    def say(text):
        return agent.handle_turn(sc["id"], text)

    def row():
        return db.q("SELECT * FROM calls WHERE id=?", (sc["id"],), one=True)

    yield type("C", (), {"start": staticmethod(start), "say": staticmethod(say), "row": staticmethod(row)})
    agent.force_engine(None)


def brain(monkeypatch, *answers):
    """A brain that gives these answers in order."""
    todo = list(answers)

    class B:
        def decide(self, state, heard):
            a = todo.pop(0)
            return {"understood": True, "intent": "unknown", "intent_confidence": 0.9, "slots": {}, "action": "continue",
                    "sentiment": "neutral", "engine": "fake", "reply": "ठीक है जी।", "summary": "s", **a}
    monkeypatch.setattr(agent, "_engine", lambda m=None: B())


def test_greeting_discloses_ai_and_recording_and_checks_the_person(call):
    r = call.start(person=False)["reply"]
    assert "AI assistant" in r and "record" in r and "से हो रही है" in r
    assert "मदद कर सकती" in call.say("हाँ जी")["reply"]


def test_whole_call_readback_ticket_anything_else_goodbye(call, monkeypatch):
    call.start()
    brain(monkeypatch, {"use_case": "withdrawal_not_received",
                        "slots": {"wallet_debited": "हाँ", "amount": "25000", "request_time": "कल सुबह 11 बजे"}},
          {"use_case": "withdrawal_not_received", "slots": {"wallet_debited": "हाँ", "amount": "15000", "request_time": "कल सुबह 11 बजे"}})
    r = call.say("मेरा 25000 का withdrawal कल सुबह 11 बजे से नहीं आया, wallet से कट गया")
    assert "25000 रुपये" in r["reply"] and "11 बजे" in r["reply"] and r["reply"].endswith("क्या यह सही है?") and not r.get("ticket")
    r = call.say("नहीं 15000 था")
    assert "15000 रुपये" in r["reply"]
    r = call.say("हाँ सही है")
    assert r["ticket"] and "call back" in r["reply"] and "और कुछ मदद" in r["reply"] and not r["ended"]
    r = call.say("नहीं बस धन्यवाद")
    assert r["ended"] and "call back" in r["reply"] and "शुभ हो" in r["reply"] and call.row()["outcome"] == "ticket_raised"


def test_second_topic_after_anything_else(call, monkeypatch):
    call.start()
    d = {"use_case": "withdrawal_limit", "slots": {"amount": "50000", "request_time": "कल", "request_channel": "group"}}
    brain(monkeypatch, d, {"use_case": "login_locked", "reply": "समझ गई जी। login password है या transaction password?"})
    call.say("मेरी limit नहीं लगी 50000 की")
    call.say("हाँ सही है")
    r = call.say("हाँ, मेरा login password भी lock हो गया है")
    assert not r["ended"] and call.row()["card_id"] == "login_locked"


def test_several_questions_at_once_are_both_taken(call, monkeypatch):
    call.start()
    brain(monkeypatch, {"use_case": "withdrawal_limit", "other_use_cases": ["login_locked"],
                        "slots": {"amount": "50000", "request_time": "कल", "request_channel": "group"}})
    call.say("limit भी नहीं लगी और login भी lock है")
    r = call.say("हाँ सही है")
    assert "के बारे में भी पूछा था" in r["reply"]
    call.say("हाँ")
    assert call.row()["card_id"] == "login_locked"


def test_secrets_are_refused_and_never_stored(call):
    call.start()
    for line, secret in (("मेरा OTP है 482913", "482913"), ("password abc मेरा PIN 4821 है", "4821"),
                         ("आधार नंबर 4567 8912 3456 है", "8912"), ("5521 मेरा otp है", "5521"),
                         ("मेरा account number 30214567891 लिख लो", "30214567891")):
        r = call.say(line)
        assert "मत बताइए" in r["reply"], line
        assert secret not in json.dumps(db.q("SELECT * FROM turns"), ensure_ascii=False), line
        assert secret not in json.dumps(call.row(), ensure_ascii=False)
    assert "मत बताइए" in call.say("OTP बता दूँ क्या")["reply"]
    assert "न दे सकती" in call.say("मुझे OTP बता दीजिए")["reply"]


def test_otp_not_arriving_is_a_normal_problem(call):
    call.start()
    assert "मत बताइए" not in call.say("settlement का OTP नहीं आ रहा है")["reply"]


def test_are_you_a_robot_is_answered_honestly(call):
    call.start()
    for q in ("क्या आप robot हैं?", "are you a robot?", "आप इंसान हो या machine?", "आप AI हो क्या"):
        r = call.say(q)
        assert "इंसान नहीं" in r["reply"] or "not a person" in r["reply"], q
        assert not r["ended"]


def test_busy_caller_gets_a_callback(call):
    call.start("outbound", person=False)
    assert "किस समय" in call.say("अभी मैं busy हूँ, बाद में call करना")["reply"]
    r = call.say("शाम 5 बजे के बाद")
    assert r["ended"] and "शाम 5 बजे के बाद" in r["reply"]
    c = call.row()
    assert c["outcome"] == "callback" and "शाम 5 बजे" in c["open_items_json"]


def test_wrong_number_hears_nothing_about_the_csp(call):
    call.start("outbound", "slab_target", person=False)
    r = call.say("नहीं, wrong number है")
    assert r["ended"] and "slab" not in r["reply"].lower() and call.row()["outcome"] == "wrong_person"


def test_wrong_person_inbound_is_asked_for_the_csp_id(call):
    call.start(person=False)
    assert "CSP ID" in call.say("नहीं, मैं कोई और हूँ")["reply"]
    assert call.row()["csp_id"] is None


def test_asking_for_the_rm_takes_a_note_and_logs_it(call):
    call.start()
    assert "क्या बताऊँ" in call.say("मुझे RM से बात करनी है")["reply"]
    r = call.say("मेरे नए printer के बारे में बात करनी है")
    assert r["ticket"]["escalated"] and "call back" in r["reply"] and "printer" in r["ticket"]["details_json"]
    assert call.say("नहीं")["ended"]


def test_anger_is_calmed_first_then_handed_over(call):
    call.start()
    r = call.say("क्या बकवास है, कोई सुनता नहीं")
    assert "माफ़ कीजिए" in r["reply"] and "RM" in r["reply"] and not r["ended"]
    r = call.say("चोर कंपनी है तुम्हारी")
    assert r["ticket"]["escalated"] and "call back" in r["reply"]


def test_angry_caller_who_tells_the_problem_is_helped(call, monkeypatch):
    call.start()
    call.say("बेकार service है")
    brain(monkeypatch, {"use_case": "topup_not_credited", "reply": "समझ गई जी। कितने रुपये का top-up था?"})
    assert "कितने" in call.say("मेरा top up नहीं आया दो दिन से")["reply"]


def test_unknown_question_is_never_answered(call, monkeypatch):
    call.start()
    off = {"use_case": "off_tree", "reply": "समझ गई जी। GST की दर 18 प्रतिशत है।"}
    brain(monkeypatch, off, off)
    r = call.say("GST return की आखिरी तारीख क्या है")
    assert "18" not in r["reply"]
    r = call.say("GST return भरना है मुझे")
    assert "नोट कर लिया" in r["reply"] and "18" not in r["reply"] and r["ticket"]


def test_language_follows_the_caller(call, monkeypatch):
    call.start()
    brain(monkeypatch, {"reply": "I see. Tell me the amount?"}, {}, {})
    call.say("My money was not received from the wallet yesterday")
    assert call.row()["lang"] == "en"
    call.say("मेरा पैसा अभी तक नहीं आया है")
    assert call.row()["lang"] == "hi"
    call.say("मेरा wallet top-up fail हो गया")              # Hinglish stays Hindi
    assert call.row()["lang"] == "hi"


def test_dropped_call_is_logged_for_a_callback(call, monkeypatch):
    call.start()
    brain(monkeypatch, {"use_case": "topup_not_credited", "slots": {"amount": "5000"}, "reply": "समझ गई जी। कब किया था?"})
    call.say("5000 का top up नहीं आया")
    agent.hangup(call.row()["id"])
    c = call.row()
    assert c["outcome"] == "dropped" and "Call the CSP back" in c["open_items_json"] and c["ticket_id"]


def test_voicemail_ends_the_call_and_marks_a_callback(call):
    call.start("outbound", person=False)
    r = call.say("The person you are calling is not reachable, please leave a message after the tone")
    assert r["ended"] and r["reply"] == "" and call.row()["outcome"] == "no_response"


def test_hearing_nothing_ends_politely(call):
    call.start()
    r = agent.give_up(call.row()["id"], "silence")
    assert r["ended"] and "नमस्ते" in r["reply"] and "Call the CSP back" in call.row()["open_items_json"]


def test_a_bare_number_is_an_answer(call, monkeypatch):
    call.start()
    brain(monkeypatch, {"reply": "ठीक है जी। कब?"})
    assert "साफ़ नहीं" not in call.say("25000")["reply"]


def test_a_prepared_answer_is_used_once_and_only_for_the_same_words(call, monkeypatch):
    call.start()
    n = []

    class B:
        def decide(self, state, heard):
            n.append(heard)
            return {"understood": True, "intent": "unknown", "intent_confidence": .9, "slots": {}, "action": "continue",
                    "sentiment": "neutral", "engine": "fake", "reply": "अच्छा जी। और बताइए?"}
    monkeypatch.setattr(agent, "_engine", lambda m=None: B())
    cid = call.row()["id"]
    before = call.row()
    agent.prepare_turn(cid, "मेरा पैसा फँस गया")
    assert {k: v for k, v in call.row().items()} == before      # preparing changes nothing
    call.say("मेरा पैसा फँस गया")
    assert len(n) == 1
    agent.prepare_turn(cid, "कल से")
    call.say("कल से फँसा है जी")
    assert n[-1] == "कल से फँसा है जी"


W = {"use_case": "withdrawal_not_received", "slots": {"wallet_debited": "हाँ", "amount": "25000", "request_time": "कल सुबह 11 बजे"}}


def test_follow_up_questions_never_open_a_second_ticket(call, monkeypatch):
    call.start()
    brain(monkeypatch, W, {"use_case": "withdrawal_not_received", "slots": {}, "reply": "समझ गई जी। कितने रुपये थे?"}, W)
    call.say("25000 का withdrawal कल सुबह 11 बजे से नहीं आया, wallet से कट गया")
    first = call.say("हाँ सही है")["ticket"]["ticket_no"]
    for line in ("पैसा वापस कैसे आएगा, customer को क्या बोलूँ?", "मेरा 25000 का withdrawal कल से अटका है, कब आएगा?"):
        r = call.say(line)
        assert not r.get("ticket") and ("ticket number" in r["reply"] or "जल्दी call" in r["reply"]) and r["reply"].endswith("?")
    rows = db.q("SELECT ticket_no, summary FROM tickets WHERE call_id=?", (call.row()["id"],))
    assert [x["ticket_no"] for x in rows] == [first] and "customer को क्या बोलूँ" in rows[0]["summary"]
    assert call.say("नहीं जी, अब कुछ नहीं चाहिए, बस यही एक बात थी, आपका बहुत धन्यवाद")["ended"]


def test_pressing_a_third_time_ends_politely(call, monkeypatch):
    call.start()
    brain(monkeypatch, W, W, W, W)
    call.say("25000 का withdrawal कल सुबह 11 बजे से नहीं आया, wallet से कट गया")
    call.say("हाँ सही है")
    r = [call.say("पैसा कब आएगा, customer को क्या बोलूँ?") for _ in range(3)]
    assert len({x["reply"] for x in r}) == 3 and [x["ended"] for x in r] == [False, False, True]
    assert "Call back soon" in call.row()["open_items_json"] and call.row()["outcome"] == "ticket_raised"


def test_yes_with_details_takes_the_other_topic(call):
    c = {"direction": "inbound", "id": 0, "csp_id": None, "turn_count": 9, "flow_json": json.dumps({"phase": "other_topic", "other": "login_locked"})}
    s = callflow.before(c, "हाँ जी, ठीक है। लेकिन पहले मेरा login खुलवा दीजिए, password lock है", "hi", dry=True)
    assert s["do"] == "new_topic" and s["card"] == "login_locked" and "login" in s["text"]


@pytest.mark.parametrize("text,done", [("नहीं जी, अब कुछ नहीं चाहिए। बस यही दो बातें थीं, धन्यवाद जी", True), ("बस धन्यवाद", True), ("नहीं", True),
                                       ("नहीं जी, और कुछ नहीं चाहिए, लेकिन पहले वाला ticket number फिर से बोलिए", False),
                                       ("मेरा printer भी नहीं चल रहा है कल शाम से", False)])
def test_when_the_caller_has_nothing_more(text, done):
    assert callflow.finished(text) is done


def test_a_dead_brain_session_is_replaced(monkeypatch):
    from app import llm_engine as e

    class S:
        def __init__(self, dead):
            self.dead = dead

        def ask(self, text, on_reply=None, timeout=0):
            if self.dead:
                raise e.SessionEnded("gone")
            return '{"reply": "ठीक है जी।", "understood": true, "action": "continue"}'
    pool = [S(True), S(False)]
    monkeypatch.setattr(e, "_session_for", lambda *a: pool.pop(0))
    monkeypatch.setattr(e, "_system_prompt", lambda s, split=False: ("a", "b"))
    assert e.ClaudeCodeEngine(mode="session").decide({"id": 1, "slots": {}}, "हाँ")["reply"].startswith("ठीक है जी")


def test_an_upset_caller_gets_one_ticket_not_many(call, monkeypatch):
    call.start()
    angry = {**W, "sentiment": "angry", "action": "escalate"}
    brain(monkeypatch, W, *[angry] * 6)
    call.say("25000 का withdrawal कल सुबह 11 बजे से नहीं आया, wallet से कट गया")
    call.say("हाँ सही है")
    r = [call.say(x) for x in ("मेरा पैसा खा गए, जवाब दीजिए", "हर बार बस number दे रही हो, पैसा कहाँ है", "मुझे अभी जवाब चाहिए")]
    t = db.q("SELECT escalated, priority FROM tickets WHERE call_id=?", (call.row()["id"],))
    assert len(t) == 1 and t[0]["escalated"] and t[0]["priority"] == "high"
    assert len({x["reply"] for x in r}) == 3 and r[-1]["ended"] and call.row()["outcome"] == "escalated"


def test_a_different_problem_after_the_first_still_gets_its_own_ticket(call, monkeypatch):
    call.start()
    brain(monkeypatch, W, {"use_case": "biometric_scanner_issue", "slots": {"error_message": "device not found", "device": "Mantra", "issue_detail": "x"}})
    call.say("25000 का withdrawal कल सुबह 11 बजे से नहीं आया, wallet से कट गया")
    call.say("हाँ सही है")
    call.say("मेरा fingerprint scanner Mantra वाला नहीं चल रहा, device not found आता है")
    assert (callflow.get(agent._call(call.row()["id"])).get("topics") or {}).keys() >= {"withdrawal_not_received"}
    assert agent._call(call.row()["id"])["card_id"] == "biometric_scanner_issue"


def test_a_long_thank_you_ends_the_call():
    assert callflow.finished("नहीं जी, बस इतना ही। Ticket मिल गया है, team का call आने पर मैं customer को बता दूँगी। धन्यवाद जी।")
    assert callflow.finished("जी, आपने ठीक से note कर लिया है, अब मैं call का इंतज़ार करूँगी। धन्यवाद जी।")
    assert callflow.finished("ठीक है जी, धन्यवाद। बस इतना ही, और कुछ नहीं चाहिए।")
    assert not callflow.finished("धन्यवाद जी, लेकिन पैसा कब तक आएगा ये बताइए, customer रोज़ पूछता है")


@pytest.mark.parametrize("text", ["AePS machine की light blink कर रही है पर finger capture नहीं हो रहा है", "मेरी मशीन खराब है", "computer चल नहीं रहा है",
                                  "customer का number है 9876500000. Account number तो generate हो गया है",
                                  "जी, credit limit के बारे में बाद में बात करते हैं, अभी यही देख लीजिए"])
def test_everyday_words_reach_the_agent_not_a_fixed_answer(text):
    phase = "more" if "बाद में" in text else "request"
    c = {"direction": "inbound", "id": 0, "csp_id": None, "turn_count": 3, "flow_json": json.dumps({"phase": phase})}
    assert (callflow.before(c, text, "hi", dry=True) or {}).get("do") in (None, "new_topic")


@pytest.mark.parametrize("text", ["आप robot हो क्या?", "क्या आप मशीन हो?", "आप इंसान हैं या machine?", "are you a human?"])
def test_robot_question_in_many_words(text):
    c = {"direction": "inbound", "id": 0, "csp_id": None, "turn_count": 3, "flow_json": json.dumps({"phase": "request"})}
    assert "AI" in callflow.before(c, text, "hi", dry=True)["reply"]


@pytest.mark.parametrize("text,digits", [("मेरा OTP है 4,82,913 लिख लीजिए.", "82|913"), ("मेरा आधार नंबर है 4566. 6789123456.", "4566|6789"),
                                         ("OTP है चार आठ दो नौ एक तीन", "आठ|नौ"), ("PIN 4 8 2 9 है", "4 8|2 9"), ("मेरा Aadhaar 4567-8912-3456", "4567|8912|3456")])
def test_secrets_as_speech_to_text_writes_them_are_hidden(text, digits):
    import re
    out, found = callflow.mask(text)
    assert found and not re.search(digits, out)


@pytest.mark.parametrize("text", ["मेरा 25,000 का withdrawal कल 11 बजे से नहीं आया", "OTP नहीं आ रहा है, दो बार try किया", "एक दो तीन बार call किया मैंने"])
def test_ordinary_numbers_are_kept(text):
    assert callflow.mask(text) == (text, False)


def test_the_caller_chooses_which_problem_goes_first(call, monkeypatch):
    call.start()
    both = {"use_case": "withdrawal_not_received", "other_use_cases": ["login_locked"], "reply": "समझ गई जी। क्या पैसा वॉलेट से कट गया है?"}
    brain(monkeypatch, both, {"use_case": "withdrawal_not_received", "reply": "माफ़ कीजिए जी। क्या पैसा वॉलेट से कट गया है?"})
    call.say("मेरा login password lock हो गया है और withdrawal का पैसा भी नहीं आया")
    r = call.say("Login वाला password.")
    assert agent._call(call.row()["id"])["card_id"] == "login_locked" and "वॉलेट" not in r["reply"] and "?" in r["reply"]


def test_roman_time_words_are_read_out_in_hindi():
    from app import cards
    out = callflow.readback(cards.get("withdrawal_not_received"), {"amount": "10000", "request_time": "kal dopahar 2 baje"}, "hi")
    assert "कल दोपहर 2 बजे" in out


def test_bare_digits_after_a_refused_secret_are_hidden_too(call):
    call.start()
    assert "मत बताइए" in call.say("मेरा OTP है 4,82,913 लिख लीजिए")["reply"]
    assert "मत बताइए" in call.say("6, 7, 8, 9, 1, 2, 3, 4, 5, 6.")["reply"]
    said = " ".join(x["text"] for x in db.q("SELECT text FROM turns WHERE call_id=? AND role='csp'", (call.row()["id"],)))
    assert "913" not in said and "6, 7" not in said


def test_asking_for_an_otp_in_the_other_spelling(call):
    call.start()
    assert "OTP" in call.say("मुझे मेरा OTP बता दीजिये।")["reply"]


@pytest.mark.parametrize("text", ["हाँ", "हाँ।", "जी।", "हाजी.", "सही।", "सही है।", "ठीक है।", "Yes.", "हाँ जी।"])
def test_yes_as_speech_to_text_writes_it(text):
    from app import turntaking
    assert callflow.yes(text) and not callflow.no(text) and (turntaking.is_backchannel(text) or text)


def test_no_with_a_full_stop():
    assert callflow.no("नहीं।") and callflow.finished("नहीं।") and not callflow.yes("नहीं।")


def test_roman_hindi_turns_an_english_call_back_to_hindi():
    assert i18n.guess_strict("Haan ji, 25. ₹25000 ka tha.") == "hi" and i18n.guess_strict("Yes, the money was deducted from my wallet.") == "en"


def test_plain_answers_need_no_brain(call, monkeypatch):
    call.start()
    asked = brain(monkeypatch, {"use_case": "withdrawal_not_received", "reply": "समझ गई जी, आपका पैसा bank में नहीं पहुँचा। क्या पैसा वॉलेट से कट गया है?"})
    r = call.say("मेरा wallet से withdrawal का पैसा bank में नहीं आया")
    assert r["reply"].endswith("क्या पैसा वॉलेट से कट गया है?") and "पहुँचा" not in r["reply"]      # no waiting for a new sentence
    for said, key, value in (("हाँ, wallet से कट गया।", "wallet_debited", "yes"), ("₹25,000.", "amount", "25000"), ("कल सुबह 11 बजे।", "request_time", "कल सुबह 11 बजे")):
        r = call.say(said)
        c = agent._call(call.row()["id"])
        assert c["slots"][key] == value and r["turn"]["engine"] == "card", (said, r)
    assert "क्या यह सही है" in r["reply"]


@pytest.mark.parametrize("said", ["हाँ लेकिन customer का पैसा है", "नहीं, अभी नहीं कटा", "हाँ, और login भी नहीं हो रहा", "पता नहीं", "किसका पैसा?"])
def test_anything_more_than_a_plain_answer_goes_to_the_brain(call, monkeypatch, said):
    call.start()
    brain(monkeypatch, {"use_case": "withdrawal_not_received", "reply": "समझ गई जी। क्या पैसा वॉलेट से कट गया है?"})
    call.say("मेरा wallet से withdrawal का पैसा bank में नहीं आया")
    c = agent._call(call.row()["id"])
    assert agent._plain_answer(c, said, agent.spoken.normalize(said), "hi") is None
