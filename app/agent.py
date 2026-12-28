"""Call orchestrator: owns call state, safety rules, ticketing and escalation.

The engine (an LLM or rules) only proposes what to say and do next. This
module decides what actually happens, so the escalation rules hold no matter
which engine is running.
"""
import json
import os
import re
import threading
import time
from datetime import datetime, timezone, timedelta

from . import callflow, cards, control, db, i18n, integrations, llm_engine, lookups, spoken, telemetry
from . import one_real
from .seed import csp_by_phone
import logging
log = logging.getLogger("eko.agent")
from .rules_engine import RulesEngine
from .taxonomy import (CATEGORIES, HUMAN_REQUEST, ANGER, FRAUD, STT_CONFIDENCE_MIN, INTENT_CONFIDENCE_MIN,
                       MAX_MISUNDERSTOOD, MAX_TURNS, label)

IST = timezone(timedelta(hours=5, minutes=30))
_rules = RulesEngine()
CALL_IDLE_TIMEOUT = float(os.environ.get("CALL_IDLE_TIMEOUT_MIN", "10")) * 60
_llm = {}
_local = threading.local()


def force_engine(mode: str | None):
    """Per-thread override (used by the simulator to stay on the free rules engine)."""
    _local.mode = mode


def engine_mode() -> str:
    """'rules', or the LLM provider in use: 'groq', 'gemini' or 'claude'."""
    if getattr(_local, "mode", None) == "rules":
        return "rules"
    if os.environ.get("AGENT_ENGINE", "auto").lower() == "rules":
        return "rules"
    from .llm_engine import provider
    return provider() or "rules"


def _engine(mode: str | None = None):
    """The brain for a call: the one stored on it (picked in the console), else the default."""
    if getattr(_local, "mode", None) == "rules":
        mode = "rules"
    mode = mode or engine_mode()
    if mode == "rules":
        return _rules
    if mode not in _llm:
        from .llm_engine import make_engine
        _llm[mode] = make_engine(mode)
    return _llm[mode]


# ---------------------------------------------------------------- helpers
def _call(call_id):
    c = db.q("SELECT * FROM calls WHERE id=?", (call_id,), one=True)
    if not c:
        raise KeyError(f"call {call_id} not found")
    c["slots"] = json.loads(c.get("slots_json") or "{}")
    c["open_items"] = json.loads(c.get("open_items_json") or "[]")
    return c


def _log_turn(call_id, role, text, ts, **kw):
    return db.x("""INSERT INTO turns(call_id,role,text,ts,stt_confidence,latency_ms,input_tokens,output_tokens,engine,
            intent,intent_confidence,error,model) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
         (call_id, role, text, ts, kw.get("stt_confidence"), kw.get("latency_ms"), kw.get("input_tokens"),
          kw.get("output_tokens"), kw.get("engine"), kw.get("intent"), kw.get("intent_confidence"), kw.get("error"),
          kw.get("model")))


def _has(text, words):
    t = text.lower()
    return any(w in t for w in words)


def _state(call):
    csp = db.q("SELECT * FROM csps WHERE id=?", (call["csp_id"],), one=True) if call["csp_id"] else None
    rm = db.q("SELECT * FROM rms WHERE id=?", (call["rm_id"],), one=True) if call["rm_id"] else None
    hist = db.q("SELECT role,text FROM turns WHERE call_id=? ORDER BY id", (call["id"],))
    tickets = db.q("SELECT ticket_no,category,status,summary FROM tickets WHERE csp_id=? ORDER BY id DESC LIMIT 5",
                   (call["csp_id"],)) if call["csp_id"] else []
    return {**call, "csp": csp, "rm_name": rm["name"] if rm else None, "history": hist, "csp_tickets": tickets}


def _greeting(call, csp, rm, lang):
    if not csp:
        return i18n.t("greet_unknown", lang)
    name = csp["name"].split()[0]
    rm_name = rm["name"].split()[0] if rm else i18n.t("your_rm", lang)
    if call["direction"] != "outbound":
        return i18n.t("greet_inbound", lang, name=name, rm=rm_name)
    from .outbound import opening
    # Outbound: the app says why it is calling, with any figures (slab status) computed here, not by the LLM
    return f"{i18n.t('greet_outbound', lang, name=name, rm=rm_name)} " \
           f"{opening(call.get('purpose') or 'support', csp, lang) or i18n.t('outbound_support_q', lang)}"


def _people(call):
    csp = db.q("SELECT * FROM csps WHERE id=?", (call["csp_id"],), one=True) if call["csp_id"] else None
    rm = db.q("SELECT * FROM rms WHERE id=?", (call["rm_id"],), one=True) if call["rm_id"] else None
    return csp, rm


def _say(call_id, ts, text, reply, stt_confidence=None):
    """Log a CSP turn + a fixed agent reply and keep the call going."""
    _log_turn(call_id, "csp", text, ts, stt_confidence=stt_confidence, engine="system")
    _log_turn(call_id, "agent", reply, ts, engine="system")
    return {"call_id": call_id, "reply": reply, "ended": False, "call": public_call(call_id)}


# ---------------------------------------------------------------- real CSPs stay out of testing
class RealCspBlocked(Exception):
    """A call would involve a real CSP (from Eko's sheets) while real calls are switched off."""


def real_calls_on() -> bool:
    # Off until Sahayak is deployed on a phone line: until then every call is a test with made-up CSPs
    return os.environ.get("REAL_CSP_CALLS", "0") == "1"


def _check_testable(csp: dict | None, direction: str = "", purpose: str = ""):
    if csp and csp.get("source") == "kb" and not real_calls_on() and not one_real.may_call(csp, direction, purpose):
        raise RealCspBlocked("Real CSPs can't be called while Sahayak is being tested. Pick a test CSP instead.")


# ---------------------------------------------------------------- public API
def _speak_soon(text, lang, first_only=True):
    from . import tts
    try:
        tts.prefetch(text, "en-IN" if lang == "en" else "hi-IN", first_only=first_only)
    except Exception:
        pass


def _prewarm(call_id, brain):
    """The Claude CLI brain starts its session while the greeting plays, so the caller never waits for it."""
    eng = _engine(brain)
    if not hasattr(eng, "prewarm"):
        return

    def run():
        try:
            eng.prewarm(_state(_call(call_id)))
        except Exception:
            pass
    threading.Thread(target=run, daemon=True, name=f"prewarm-{call_id}").start()


def _end_brain(call_id):
    """The call is over: close its CLI session and write the call notes in the background."""
    from .llm_engine import end_session
    from . import call_notes
    end_session(call_id)
    call_notes.generate_later(call_id)


def pick_brain(brain: str | None) -> str:
    """The console's brain choice, if this server can run it; else the default."""
    from .llm_engine import brain_ok
    if brain:
        ok, why = brain_ok(brain)
        if not ok:
            raise ValueError(f"The {brain} brain can't run here: {why}")
    return brain or engine_mode()


def start_call(direction="inbound", phone=None, purpose="support", ts=None, lang="hi", csp_id=None, brain=None, flow=None):
    """lang: 'hi' or 'en', or 'ask' to let the caller choose at the start of the call.
    csp_id picks the caller directly (the console's CSP list); otherwise the caller is found by phone number.
    brain: 'groq', 'claude-code' or 'rules' (stored on the call as its engine); default: the server's.
    flow: 'full' = the whole call shape of app/callflow.py (right person, read-back, anything else, goodbye)."""
    ts = ts or db.now()
    brain = pick_brain(brain)
    if csp_id:
        csp = db.q("SELECT * FROM csps WHERE id=?", (csp_id,), one=True)
        if not csp:
            raise ValueError("No such CSP")
        phone = phone or csp["phone"]
    else:
        csp = csp_by_phone(phone) if phone else None
    _check_testable(csp, direction, purpose)
    rm = db.q("SELECT * FROM rms WHERE id=?", (csp["rm_id"],), one=True) if csp else None
    lang = lang if lang in ("hi", "en", "ask") else "hi"
    lang = "hi" if lang == "ask" and cards.scope() else lang      # "Hello" was taken for English on a real call
    simulated = 1 if csp and csp.get("source") == "synthetic" else 0   # test CSPs: no webhook events
    call_id = db.x("""INSERT INTO calls(direction,purpose,csp_id,rm_id,caller_phone,status,started_at,engine,slots_json,lang,
                      touched_at,simulated) VALUES(?,?,?,?,?,'ongoing',?,?,'{}',?,?,?)""",
                   (direction, purpose, csp["id"] if csp else None, rm["id"] if rm else None, phone, ts, brain,
                    lang, time.time(), simulated))
    if direction == "outbound" and CATEGORIES.get(purpose, {}).get("outbound_only"):
        db.update("calls", call_id, intent=purpose, intent_confidence=0.9)   # the reason we called
    if direction == "outbound" and llm_engine.cards_on() and cards.for_purpose(purpose):
        db.update("calls", call_id, card_id=cards.for_purpose(purpose))    # the card for why we called
        if known := _known_before(purpose, csp, lang):
            db.update("calls", call_id, slots_json=known)
    if flow == "full":
        db.update("calls", call_id, flow_json={"phase": "person" if csp else "request"})
    call = _call(call_id)
    reply = i18n.t("choose_lang", "hi") if lang == "ask" else \
        callflow.greeting(call, csp, lang) if flow == "full" else _greeting(call, csp, rm, lang)
    _log_turn(call_id, "agent", reply, ts, engine="system")
    _speak_soon(reply, lang, first_only=False)   # the whole greeting is ready before the console asks for it
    _prewarm(call_id, brain)
    return {"call_id": call_id, "reply": reply, "ended": False, "call": public_call(call_id)}


def _known_before(purpose, csp, lang) -> dict:
    """What we already know when we call: which document is pending."""
    if purpose == "pending_documents" and csp and cards.scope():
        from .outbound import pending_document
        if doc := pending_document(csp["id"], lang):
            return {"document": doc}
    return {}


def _count_words(text: str) -> str:
    """"दो PMSBY और एक APY" -> "2 PMSBY और 1 APY" (an answer to "how many", where दो is never "give")."""
    return re.sub(r"[^\s,।.]+", lambda m: str(spoken.WORDS[m[0]]) if spoken.WORDS.get(m[0], 100) < 100 else m[0], text)


def _just_gone(value: str, today: int | None = None) -> bool:
    """"21 तारीख" said on the 28th: misheard (31), not a promise. The 1st to 12th are next month's."""
    if today is None:
        from .outbound import IST
        today = datetime.now(IST).day
    m = re.search(r"(?<!\d)(\d{1,2})\s*(तारीख|तारिख|tarikh|date|तक|को|th|st|nd|rd)", _count_words(spoken.normalize(value)), re.I)
    return bool(m) and 12 < int(m[1]) < today and not re.search(r"अगले|next|जनवरी|january", value, re.I)


# Something else the caller is worried about, said beside the answer. "customer के पास पैसे नहीं हैं" is a reason, not this.
_SIDE = [(re.compile(r"commission|कमीशन|कमिशन|incentive|इंसेंटिव", re.I), "commission"),
         (re.compile(r"पैसा|पैसे|payment|पेमेंट|रकम|amount", re.I), "पैसे")]
_SIDE_BAD = re.compile(r"नहीं (आया|आई|आये|आए|आ रहा|आ रहे|मिला|मिली|मिले|मिल रहा|हुआ)|कट (गया|के|कर|गए|गये|रहा)|काट|कब|वापस|फँस|फंस|अटक|कम (आया|मिला)|कहाँ|कितन|मिलेगा|मिलेगी", re.I)
_DATE = re.compile(r"(\d{1,2}\s*(तारीख|तारिख|date)|परसों|(?<![\w\u0900-\u0963])(आज|कल)(?![\w\u0900-\u0963])|(इस |इसी )?महीने (के|की) (आखिरी? ?(दिन|तारीख)?|अंत|end)|(सोम|मंगल|बुध|गुरु|शुक्र|शनि|रवि)वार)(\s*(सुबह|दोपहर|शाम|रात))?(\s*तक)?", re.I)


def _split_side(text: str) -> tuple[str, str]:
    """("पैसे", what is left of the line) when the caller raises a money worry, else ("", the line)."""
    parts = [x for x in re.split(r"[।?!]|(?<![\w\u0900-\u0963])(?:लेकिन|मगर|पर|but|lekin)(?![\w\u0900-\u0963])", text) if x and x.strip(" ,.")]
    about = next((name for x in parts if _SIDE_BAD.search(x) for r, name in _SIDE if r.search(x)), "")
    return (about, "। ".join(x.strip(" ,.") for x in parts if not any(r.search(x) for r, _ in _SIDE))) if about else ("", text)


def _hear_details(card, slots, text) -> dict:
    """DEMO_SCOPE: details the caller already said in passing ("login password lock" = login password), figures as digits,
    and what one answer says about another (a link that does not open = not uploaded)."""
    slots, heard = dict(slots), spoken.normalize(text)
    missing = lambda k: not str(slots.get(k) or "").strip()  # noqa: E731
    rest = spoken.normalize(_split_side(text)[1])
    for d in cards.details(card):
        k = d["key"]
        if k.endswith("_by") and missing(k) and (m := _DATE.search(rest)) and m[0].endswith("तक") and not cards._NOT.search(rest):
            slots[k] = m[0]                              # said along with something else: never asked again
        if d.get("digits") and not missing(k):
            slots[k] = _count_words(str(slots[k])) if d["digits"] == "count" else spoken.normalize(str(slots[k]))
        if d.get("valid") and not missing(k) and slots[k] != control.UNCLEAR and not re.search(d["valid"], str(slots[k]), re.I):
            slots.pop(k)                                 # "मेरे लड़के की sub ID" is not the sub-ID's number
        if k.endswith("_by") and not missing(k) and _just_gone(str(slots[k])):
            slots.pop(k)
            slots["_date_gone"] = "1"
        if d.get("hear") and missing(k) and (d["hear"] != "no" or cards._NOT.search(heard)):
            for pattern, v in d.get("quick") or []:
                if re.search(pattern, heard, re.I):
                    slots[k] = text.strip(" ।.") if v == "=" else v
                    break
        for pattern, v in d.get("always") or []:         # said in so many words: wins over what was understood before
            if re.search(pattern, heard, re.I):
                slots[k] = v
        if d.get("means") and not missing(k):
            for other, v in d["means"].items():
                if missing(other):
                    slots[other] = v
    return slots


def _outside_scope(call, d, ctl, card, uc, text, lang):
    """DEMO_SCOPE: only the scoped cards are handled. Returns (use case, a finished turn or None)."""
    only = cards.scope()
    d["other_use_cases"] = [u for u in d.get("other_use_cases") or [] if u in only and u != (card or {}).get("same_as")]
    if card and uc in (card.get("same_as"), card["id"]):
        return card["id"], None
    if uc in only:
        return uc, None
    if uc == "unknown":
        if card:
            return card["id"], None
        ctl["vague"] = ctl.get("vague", 0) + 1           # one question to find out what it is about, then it is noted
        if ctl["vague"] < 2:
            db.update("calls", call["id"], control_json=ctl)
            d.update(action="continue", reply=i18n.t("off_tree_ask", lang))
            return uc, d
    if card and card["id"] in only and d.get("action") != "escalate" and len(text.split()) >= 3:
        # a question beside the point: noted for the RM, then back to where we were
        d.update(action="continue", slots=dict(call.get("slots") or {}), side=_split_side(text)[0] or "?")
        return card["id"], None
    ctl["off_tree_asked"] = True
    return "off_tree", None


def _examples_text(card) -> str:
    """2-3 real good RM exchanges for this use case (data/cards/examples.json, from train calls only; absent on a
    server without the training data, then the card alone guides)."""
    if not card:
        return ""
    ex = cards.examples(card)
    if not ex:
        return ""
    rows = []
    for e in ex[:3]:
        rows.append("\n".join(f"  CSP: {t['csp'][:200]}\n  RM: {t['rm'][:200]}" for t in e["turns"][:3]))
    return ("HOW GOOD REAL RMS HANDLED THIS (style only; follow the card's details and rules, never copy times or "
            "promises):\n" + "\n  ---\n".join(rows))


def _allowed_numbers(call, state, heard) -> set:
    texts = [t["text"] for t in state.get("history") or []] + [heard] + list((call.get("slots") or {}).values())
    return control.allowed_numbers(*texts)


def tts_sentences(text):
    return [x for x in re.split(r"(?<=[।?!])\s+|(?<=[a-z]\.)\s+", text or "") if x.strip()]


def _echo(sentence, heard):
    """The sentence only says the caller's own words back ("समझ गई जी। login password lock हो गया है।")."""
    w = [x for x in re.findall(r"[\w\u0900-\u0963\u0966-\u097F]+", sentence.lower())]
    said = set(re.findall(r"[\w\u0900-\u0963\u0966-\u097F]+", heard.lower()))
    return len(w) >= 3 and sum(x in said for x in w) >= 0.7 * len(w)


_ASKS = re.compile(r"\?|क्या|कब|कैसे|क्यों|कितन|कौन|कहाँ|कहां|बता|समझा|kya|kab|kaise|kyu|kitn|kaun|kahan|bata|what|when|how|why|which|where|tell|can you", re.I)
_WHEN = re.compile(r"कब तक|कब (होगा|होगी|हो जाएगा|हो जायेगा|मिलेगा)|कितना (time|टाइम|समय|वक्त)|कितने दिन|kab tak|how long", re.I)
_REPEAT = re.compile(r"बार[\s-]*बार.{0,12}(पूछ|बोल रहे|बोल रही)|कितनी बार (बता|बोल)|(बता|बोल) (चुका|चुकी|तो दिया|दिया ना)|पहले (ही|भी) (बता|बोल)|again and again", re.I)
_SORRY = re.compile(r"परेशानी|माफ़|माफ|खेद|sorry|trouble", re.I)


def _topic_words(card_id) -> set:
    return {w for w in re.findall(r"[a-z]{4,}", ((cards.get(card_id) or {}).get("title") or "").lower())} - {"with", "from", "that", "this", "reached"}


def _named_other(card, raised, text):
    """Of two problems the caller raised, the one these words name ("login वाला password") when it is not the current one."""
    said = set(re.findall(r"[a-z]{4,}", text.lower()))
    if len(text.split()) > 12 or said & _topic_words(card["id"]):
        return None
    return next((u for u in raised if u != card["id"] and cards.get(u) and said & _topic_words(u)), None)


def _control_turn(call, d, state, eng, heard, text, lang):
    """The card decides the next question and the end step; the brain's reply is checked and, if it breaks the card,
    regenerated once with the exact question, then replaced by the card's own question."""
    ctl = json.loads(call.get("control_json") or "{}")
    card = cards.get(call.get("card_id"))
    uc = d.get("use_case") or "unknown"
    if cards.scope():
        uc, done = _outside_scope(call, d, ctl, card, uc, text, lang)
        if done:
            return done
    ref = _ticket_ref(heard) if not cards.scope() else None
    if ref and (not card or not control.answered(card, d.get("slots") or {})):
        # "ticket number 782341 ka kya hua": a request already with Eko, never collected again as a new problem
        uc = next((c for c, x in cards.load().items() if any(y["key"] == "ticket_ref" and y.get("required")
                                                              for y in cards.details(x))), uc)
        d.setdefault("slots", {})
        d["slots"] = {**(d["slots"] or {}), "ticket_ref": ref}
    if callflow.on(call) and card and uc == card["id"] and not callflow.get(call).get("done") and \
            (other := _named_other(card, ctl.get("seen_other") or {}, text)):
        uc, d["reply"], d["action"] = other, i18n.t("ack_ok", lang), "continue"      # the caller chooses which goes first
        d["slots"] = {k: v for k, v in (d.get("slots") or {}).items() if k not in (call.get("slots") or {})}
    if uc in cards.load() and (not card or uc != card["id"]):
        card = cards.get(uc)
        old, both = call.get("card_id"), dict(ctl.get("seen_other") or {})
        ctl = {"history": list(ctl.get("history") or []) + ([old] if old else [])}
        if callflow.on(call) and old and uc in both:     # the caller raised both and chose this one: the first is offered later
            ctl["seen_other"] = {**{k: n for k, n in both.items() if k != uc}, old: 1}
        elif cards.scope() and old in cards.scope() and call.get("direction") == "outbound":
            ctl["seen_other"] = {old: 1}                 # why we called: taken up again once this is noted
    # Another use case is queued only once the brain has named it on two turns (one mention was often a false topic
    # switch: loops and duplicate tickets in round 1)
    seen = dict(ctl.get("seen_other") or {})
    for u in d.get("other_use_cases") or []:
        if u in cards.load() and (not card or u != card["id"]):
            seen[u] = seen.get(u, 0) + 1
    ctl["seen_other"] = seen
    queued = [u for u, n in seen.items() if n >= 2 and (not card or u != card["id"])]
    if queued:
        ctl["queued"] = list(dict.fromkeys((ctl.get("queued") or []) + queued))
    slots = dict(d.get("slots") or {})
    # "not known" for a detail never asked is the brain filling a gap, not the CSP's answer: still to ask
    asked = (ctl.get("asked") or {})
    for k, v in list(slots.items()):
        if control.placeholder(v) and not asked.get(k) and not str((call.get("slots") or {}).get(k) or "").strip():
            slots.pop(k)
    if not card and uc == "off_tree" and d.get("action") != "escalate":
        if not ctl.get("off_tree_asked"):            # one clarifying question before giving up on the cards
            ctl["off_tree_asked"] = True
            d["action"] = "continue"
            if len(control.questions(d.get("reply", ""))) != 1 or control.problems(d["reply"], {}, None, slots, _allowed_numbers(call, state, heard)):
                d["reply"] = i18n.t("off_tree_ask", lang)
            db.update("calls", call["id"], control_json=ctl)
            d["slots"] = slots
            return d
        # A topic in no card: noted in the CSP's words, a general ticket for the RM, queued for extraction
        slots.setdefault("issue_detail", text[:300])
        _queue_off_tree(call, text)
        d.update(action="create_ticket", reply=i18n.t("off_tree", lang), slots=slots,
                 summary=d.get("summary") or f"Not a known use case: {text[:150]}")
        db.update("calls", call["id"], card_id="off_tree", control_json=ctl)
        return d
    if card and call.get("csp_id"):
        # The caller is identified: who they are comes from the CSP's record, never asked
        csp = state.get("csp") or {}
        k, v = "retailer_id", csp.get("csp_code")
        if v and any(x["key"] == k for x in cards.details(card)) and not str(slots.get(k) or "").strip():
            slots[k] = v
        ctl["identified"] = True                     # a WhatsApp number is confirmed, not asked from scratch
    slots = control.remap(slots, card)
    for k, v in list(slots.items()):                 # "to be shared" / "on file" is a gap, not the caller's answer
        if card and control.placeholder(v) and not asked.get(k) and any(x["key"] == k for x in cards.details(card)) \
                and not control._PLACEHOLDER.match(str(v)):
            slots.pop(k)
    if card and card["id"] in cards.scope():
        slots = _hear_details(card, slots, text)
    ctl = control.note_asked(ctl, slots, card, None)
    step = control.plan(card, slots, ctl)
    found = {k: v for k, v in lookups.run(call, card).items() if k not in (ctl.get("spoken") or [])}
    first = lookups.LOOKUPS[card["speak_first"]][0] if card and card.get("speak_first") else None
    opening = found.pop(first, "") if first and call.get("direction") != "outbound" else ""
    ctl["lookup_text"] = lookups.instructions(found)
    ctl["direction"] = call.get("direction")
    if d.get("action") == "escalate" and (d.get("sentiment") == "angry" or _has(text, HUMAN_REQUEST + ANGER + FRAUD)
                                          or (card or {}).get("end_step") == "escalate"):
        step = {"end": "escalate"}                   # a hand-over with evidence (anger, a person asked, fraud) wins
    elif "end" in step:
        d["action"] = step["end"]
        if step.get("why"):
            d["escalation_reason"] = step["why"]
    elif d.get("action") != "continue":
        d["action"] = "continue"                     # the brain wanted to end, but the card still needs a detail
    allowed = _allowed_numbers(call, state, heard)
    d.setdefault("control", {})
    if card:                                         # fix in code first: no second brain call for what code can fix
        fixed, dropped = control.repair(d.get("reply", ""), step, card, slots, allowed, set(ctl.get("skipped") or []))
        if dropped:
            d["control"]["dropped"] = [f"{kind}: {sent[:80]}" for kind, sent in dropped]
            d["reply"] = fixed or (i18n.t("noted_close", lang) if "end" in step else "")
    if card and "ask" in step and callflow.on(call) and not asked.get(step["ask"]["key"]) and control.questions(d.get("reply", "")):
        # phone call, first time this is asked: the card's own wording. Its audio is ready, so the caller waits ~1 s less
        qs = control.questions(d["reply"])
        kept = " ".join(x for x in tts_sentences(d["reply"])
                        if not any(q in x or x in q for q in qs) and not _echo(x, heard)).strip()
        if kept and "{{" not in kept and not _ASKS.search(heard) and not d["control"].get("problems"):
            # nothing was asked, so this only says the caller's words back: a new sentence takes 1 to 5 s to voice
            kept = i18n.t("ack_sorry" if _SORRY.search(kept) else "ack_ok", lang)
        d["reply"] = control.fallback(step, lang, kept or i18n.t("ack_ok", lang))
        d["control"]["card_wording"] = True
    lead = next((x for y in cards.details(card) if y.get("then") and slots.get(y["key"]) and not (call.get("slots") or {}).get(y["key"])
                 and (x := cards.line_for(y["then"], slots))), "") if card and lang != "en" else ""
    if card and card["id"] in cards.scope():
        side = d.get("side") or _split_side(text)[0]
        if side and (ctl.get("last_asked") not in ("reason", "blocker") or d.get("side")):    # what worries the caller comes first
            seen_before = side in (ctl.get("sides") or [])
            if not seen_before:
                _add_open_item(call["id"], f"CSP also asked: {text[:200]}")
                ctl["sides"] = list(ctl.get("sides") or []) + [side]
            d["open_items"] = _call(call["id"])["open_items"]
            key = "outside" if side == "?" else "side_again" if seen_before else "side_topic"
            lead = f"{i18n.t(key, lang, topic=side, rm=_rm_first(call))} {lead}".strip()
        elif _WHEN.search(heard) and card.get("end_step") == "create_ticket":
            lead = f"{i18n.t('when_done', lang)} {lead}".strip()      # their question is answered, never passed over
        elif _REPEAT.search(heard):
            lead = i18n.t("sorry_repeat", lang)
    if lead:                                             # the playbook's own words for this answer
        d["lead"] = lead
        if "ask" in step:
            d["reply"] = control.fallback(step, lang, lead)
    elif card and "ask" in step and card["id"] in cards.scope() and not _ASKS.search(heard):
        again = (asked.get(step["ask"]["key"]) or 0) >= 1
        d["reply"] = control.fallback(step, lang, i18n.t("date_gone" if slots.pop("_date_gone", None) else "say_again" if again else "ack_sorry" if _SORRY.search(d.get("reply", "")) else "ack_ok", lang))
    if card and "ask" in step and not control.questions(d.get("reply", "")):
        # the brain's question was dropped (or it asked none): the card's own question, no second brain call
        d["reply"] = control.fallback(step, lang, d.get("reply") or i18n.t("ack_ok", lang))
        d["control"]["question_added"] = True
    probs = control.problems(d.get("reply", ""), step, card, slots, allowed) if (card or "ask" in step) and not (lead and "ask" in step) else []   # the app's own words need no check
    d["control"]["problems"] = probs
    if probs and card:
        retry = {**state, "control_text": control.instructions(card, slots, ctl, step, lang) +
                 "\nYOUR PREVIOUS REPLY WAS REJECTED: " + "; ".join(probs) + ". Write the reply again."}
        try:
            d2 = eng.decide(retry, heard)
            p2 = control.problems(d2.get("reply", ""), step, card, slots, allowed)
            d["control"]["regenerated"] = True
            if not p2:
                d["reply"] = d2["reply"]
                slots = {**slots, **{k: v for k, v in (d2.get("slots") or {}).items() if v}}
            else:
                d["control"]["fallback"] = p2
                d["reply"] = control.fallback(step, lang, i18n.t("ack_ok", lang) if "ask" in step
                                              else i18n.t("noted_close", lang))
        except Exception as e:                       # brain down on the retry: the card's own words
            d["control"]["fallback"] = [f"retry failed: {type(e).__name__}"]
            d["reply"] = control.fallback(step, lang, i18n.t("ack_ok", lang) if "ask" in step
                                          else i18n.t("noted_close", lang))
    said = [t for t in found if t in lookups.TOKEN.findall(d.get("reply", ""))]
    if opening:                                      # the figures come right after the acknowledgement
        head, _, rest = d.get("reply", "").partition("।" if lang != "en" else ".")
        d["reply"] = f"{head}{'।' if lang != 'en' else '.'} {opening} {rest.strip()}".strip()
        said.append(first)
    ctl["spoken"] = list(ctl.get("spoken") or []) + said
    d["reply"] = lookups.fill(d.get("reply", ""), found)   # the app's own figures and statuses go in last
    ctl.pop("lookup_text", None)
    if "ask" in step and d["action"] == "continue":
        ctl = control.note_asked(ctl, slots, card, step["ask"]["key"])
    d["slots"] = slots
    if card and "end" in step and ctl.get("queued"):
        # Another topic the caller raised: noted for the RM on this ticket (switching cards mid-call made loops and
        # duplicate tickets in rounds 1-2)
        others = [(cards.get(u) or {}).get("title") or u for u in ctl["queued"]]
        d["summary"] = f"{d.get('summary') or ''} Also raised: {'; '.join(others)}.".strip()
    db.update("calls", call["id"], card_id=card["id"] if card else call.get("card_id"), control_json=ctl)
    return d


_TICKET_REF = re.compile(r"(?:ticket|complaint|request|टिकट|शिकायत|कंप्लेंट|रिक्वेस्ट)[^\d।?!]{0,30}?((?:EKO|TKT)?[-\s]?\d[\d\s-]{2,12}\d)", re.I)
# an amount or a transaction ID close by is not a ticket number ("25000 की request", "transaction ID 4829")
_NOT_REF = re.compile(r"(रुपये|रुपए|rupay|rupee|₹|amount|transaction|utr|limit|withdrawal|top.?up)[^।?!]{0,25}$", re.I)


def _ticket_ref(text: str) -> str | None:
    """The number of an existing ticket or complaint the caller quotes, else None."""
    m = _TICKET_REF.search(text or "")
    if not m or not re.search(r"number|नंबर|no\.?|EKO|TKT", m.group(0), re.I) or _NOT_REF.search(text[:m.start(1)][m.start(0):]):
        return None
    if re.match(r"\s*(रुपये|रुपए|rupay|rupee|हज़ार|हजार|का withdrawal)", text[m.end():], re.I):
        return None
    return re.sub(r"\s", "", m.group(1)).strip("-")


def _queue_off_tree(call, text):
    """A topic in no card goes into data/off_tree_queue.jsonl for the next extraction run (it becomes a use case)."""
    path = os.path.join(os.path.dirname(db.DB_PATH), "off_tree_queue.jsonl")
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"call_id": call["id"], "csp_id": call.get("csp_id"), "text": text[:500],
                                "ts": time.time()}, ensure_ascii=False) + "\n")
    except OSError:
        log.warning("Could not queue an off-tree topic for extraction")


def _brain_input(call, text, lang) -> tuple[dict, str]:
    """What the brain gets for this line: the call so far, its card's instructions, and the words with figures as digits."""
    state, heard = _state(call), spoken.normalize(text)
    if llm_engine.cards_on():
        card0, control0 = cards.get(call.get("card_id")), json.loads(call.get("control_json") or "{}")
        control0.setdefault("identified", bool(call.get("csp_id")))
        control0["direction"] = call.get("direction")
        step0 = control.plan(card0, call["slots"] or {}, control0)
        control0["lookup_text"] = lookups.instructions(
            {k: v for k, v in lookups.run(call, card0).items() if k not in (control0.get("spoken") or [])})
        state["control_text"] = control.instructions(card0, call["slots"] or {}, control0, step0, lang)
        if callflow.get(call).get("correcting"):
            state["control_text"] += ("\nCORRECTION: you read the details back and the caller says something is wrong. "
                                      "Put the corrected values into slots (replace the old ones).")
        if (done := callflow.get(call).get("topics")) and not card0:
            state["control_text"] += "\nALREADY SETTLED ON THIS CALL: " + "; ".join(
                f"{c} (ticket {_speak(t['no'])})" if t["no"] else c for c, t in done.items()) + \
                ". If the caller is still talking or asking about one of these, use_case = that one, not a new problem."
        state["examples_text"] = _examples_text(card0)
    return state, heard


_ECHO_WORDS = set("wallet वॉलेट वालेट से का की के को है हैं था थी थे गया गई गए हो चुका चुकी रहा रही तो भी जी जी हाँ हां sir madam सर मैडम "
                  "पैसा पैसे paisa se ka ki ke hai tha gaya gayi ho ji haan han yes it was has been the from my".split())
_DID = set("अभी अब तक किया कर दिया दी पाया पाई हो जाएगा जायेगा जाएंगे जाएँगे लूँगा लूंगा लूँगी लूंगी दूँगा दूंगा दूँगी दूंगी लेंगे देंगे जरूर ज़रूर ठीक मैं हम पूरा पूरे ma'am मैम "
           "बिल्कुल इस महीने बाकी".split())
_SAID = set("वो वह ये यह complete कंप्लीट कम्पलीट पूरा जायेंगे लेंगे लूंगा होगा करेंगे करूँगा करूंगा करूँगी करूंगी upload अपलोड".split())
_AMOUNT_WORDS = set("रुपये रुपए रूपये रुपया rupaye rupees rs ₹ का की के था थी थे है जी हाँ हां ji haan ka tha hai it was withdrawal top-up".split())
_TIME_WORDS = set("तक आज कल परसों सुबह दोपहर शाम रात बजे को के करीब लगभग तारीख ही में था जी हाँ हां सोमवार मंगलवार बुधवार गुरुवार शुक्रवार शनिवार रविवार "
                  "जनवरी फरवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर aaj kal parso subah dopahar shaam raat baje ko ke karib "
                  "today yesterday morning afternoon evening night at in the am pm o'clock around about".split())


def turntaking_yes_no(q):
    from . import turntaking
    return turntaking.yes_no_question(q)


def _plain_answer(call, text, heard, lang) -> dict | None:
    """A plain answer to the card's own question ("हाँ", "पच्चीस हज़ार", "कल सुबह 11 बजे") needs no brain: the card
    says what comes next, and that line's audio is ready. Anything with one more word than expected goes to the brain."""
    f, card = callflow.get(call), cards.get(call.get("card_id"))
    if not callflow.on(call) or not card or not call.get("csp_id") or f.get("correcting") or (f.get("phase") or "request") != "request":
        return None
    asked = json.loads(call.get("control_json") or "{}")
    last = db.q("SELECT text FROM turns WHERE call_id=? AND role='agent' ORDER BY id DESC LIMIT 1", (call["id"],), one=True)
    ask = f"ask_{'en' if lang == 'en' else 'hi'}"
    det = next((x for x in cards.details(card) if x.get(ask) and last and last["text"].strip().endswith(x[ask].strip())), None)
    if not det or (call["slots"] or {}).get(det["key"]) or not (asked.get("asked") or {}).get(det["key"]):
        return None
    heard = re.sub(r"(?<=\d),(?=\d)", "", heard)              # ₹25,000
    if cards.scope() and det["key"] not in ("reason", "blocker") and (about := _split_side(text))[0]:
        rest = about[1]
        d = _plain_answer(call, rest, spoken.normalize(rest), lang) if rest else None
        if rest and not d and len(rest.split()) > 2:
            return None                                  # there is an answer in it the brain has to read
        return d or {"understood": True, "intent": call.get("intent"), "intent_confidence": call.get("intent_confidence") or 0.9,
                     "use_case": card["id"], "other_use_cases": [], "slots": dict(call["slots"] or {}), "action": "continue",
                     "reply": i18n.t("ack_ok", lang), "sentiment": call.get("sentiment") or "neutral", "language": lang,
                     "summary": call.get("summary"), "engine": "card", "model": None, "latency_ms": 0}
    when = _DATE.search(heard) if cards.scope() else None
    if when and turntaking_yes_no(det[ask]) and any(x["key"].endswith("_by") for x in cards.details(card)):
        heard = heard.replace(when[0], " ")              # "हाँ, 31 तारीख तक हो जाएगा": yes; the date is kept by _hear_details
    q, words = det[ask], re.findall(r"[^\s,।.?!]+", heard.lower())
    nums = [w for w in words if re.fullmatch(r"₹?\d+", w)]
    if not words or len(words) > 8:
        return None
    value, key = None, det["key"].lower()
    if det.get("digits") == "count":
        heard = _count_words(heard)
    if not _ASKS.search(heard):
        value = next(((heard if det.get("digits") else text).strip(" ।.") if v == "=" else v for pattern, v in det.get("quick") or [] if re.search(pattern, heard, re.I)), None)
    from . import turntaking
    if value is not None:
        pass
    elif turntaking.yes_no_question(q):
        if callflow.yes(heard) and re.match(r"\s*(हाँ|हां|जी|हाजी|हांजी|haan|han|ji|yes|सही)", heard, re.I) and not nums and \
                all(w in _ECHO_WORDS or callflow.YES.fullmatch(w) or w in set(re.findall(r"[^\s,।.?!]+", q.lower())) - {"नहीं", "या"} for w in words):
            value = "yes"
        elif cards.scope() and callflow.no(heard) and len(words) <= 6 and all(
                w in _ECHO_WORDS or callflow.NO.fullmatch(w) or callflow.YES.fullmatch(w) or w in _DID or w in set(re.findall(r"[^\s,।.?!]+", q.lower())) for w in words):
            value = "no"
        elif cards.scope() and re.search(r"हो (जाएगा|जायेगा|जाएंगे|जाएँगे)|कर (लूँगा|लूंगा|लूँगी|लूंगी|दूँगा|दूंगा|दूँगी|दूंगी|लेंगे|देंगे|दिया)|जरूर|ज़रूर|ठीक है", heard) and not callflow.no(heard) and \
                all(w in _ECHO_WORDS or w in _DID or callflow.YES.fullmatch(w) or w in set(re.findall(r"[^\s,।.?!]+", q.lower())) for w in words):
            value = "yes"
    elif re.search(r"amount|रुपये|रुपए|rupee", f"{key} {q}", re.I) and re.search(r"कितन|amount|how much", q, re.I):
        if len(nums) == 1 and all(w in _AMOUNT_WORDS or w in nums for w in words) and len(nums[0].strip("₹")) >= 2:
            value = nums[0].strip("₹")
    elif re.search(r"time|date|when|day|_by$", key) and re.search(r"कब|किस दिन|किस तारीख|कितने बजे|when|which day|what time", q, re.I):
        if when and all(w in _TIME_WORDS or w in _DID or w in _ECHO_WORDS or w in _SAID or re.fullmatch(r"\d{1,2}", w) or w in when[0].split() for w in words):
            value = when[0]
        rest = [w for w in words if w not in _TIME_WORDS and not re.fullmatch(r"\d{1,2}(:\d\d)?", w)]
        if value is None and not rest and any(w not in ("जी", "हाँ", "हां", "था", "को", "के", "ही", "में") for w in words):
            value = text.strip(" ।.")
    if value is None:
        return None
    return {"understood": True, "intent": call.get("intent"), "intent_confidence": call.get("intent_confidence") or 0.9,
            "use_case": card["id"], "other_use_cases": [], "slots": {**(call["slots"] or {}), det["key"]: value}, "action": "continue",
            "reply": i18n.t("ack_ok", lang), "sentiment": call.get("sentiment") or "neutral", "language": lang,
            "summary": call.get("summary"), "engine": "card", "model": None, "latency_ms": 0}


# ---- answers prepared while the caller is still pausing (app/voice.py); nothing on the call changes until handle_turn
_prepared: dict = {}
_prep_no: dict = {}                  # the latest preparation per call: an older, slower one must not replace it


def prepare_turn(call_id, text, on_reply=None):
    """Run the brain on what the caller has said so far. handle_turn() with the same words uses the answer."""
    no = _prep_no[call_id] = _prep_no.get(call_id, 0) + 1
    call = _call(call_id)
    text = (text or "").strip()
    if call["status"] != "ongoing" or not text or call.get("lang") == "ask" or i18n.switch_request(text):
        return
    lang = call.get("lang") or "hi"
    if callflow.on(call):
        lang = callflow.language(call, text, lang)
        step = callflow.before({**call, "turn_count": call["turn_count"] + 1}, text, lang, dry=True)
        if step and step.get("do") not in (None, "new_topic"):
            return
        text = step["text"] if step else callflow.clean(call_id, text)[0]
        if step and step.get("do") == "new_topic":
            call = {**call, "card_id": step.get("card"), "control_json": None, "slots": {}, "intent": None}
        if _has(text, HUMAN_REQUEST) or not call["csp_id"] and _csp_code(text):
            return
    call["lang"] = lang
    if _plain_answer(call, text, spoken.normalize(text), lang):
        return
    state, heard = _brain_input(call, text, lang)
    eng = _engine(call.get("engine"))
    try:
        d = eng.decide(state, heard, on_reply=on_reply) if getattr(eng, "early_reply", False) else eng.decide(state, heard)
    except Exception as e:
        d = e
    if _prep_no.get(call_id) == no:
        _prepared[call_id] = (call["turn_count"] + 1, heard, d)


def _take_prepared(call_id, turn_count, heard):
    p = _prepared.pop(call_id, None)
    if not p or p[0] != turn_count or p[1] != heard:
        return None
    if isinstance(p[2], Exception):
        raise p[2]
    return p[2]


def _csp_code(text):
    """'मेरा CSP ID है TST 0 1 0 0 1', 'सी एस पी 10231', or just the digits."""
    t = spoken.normalize(text).lower()
    for a, b in (("सी एस पी", "csp"), ("सीएसपी", "csp"), ("टी एस टी", "tst"), ("टीएसटी", "tst"), (".", ""), ("-", " "), (",", "")):
        t = t.replace(a, b)
    m = re.search(r"(c\s*s\s*p|t\s*s\s*t)\D{0,12}?((?:\d\s*){5,8})", t)
    return m


# ---------------------------------------------------------------- the full call flow (app/callflow.py)
def _reset_topic(call):
    """A new request on the same call: its own card and details."""
    f = callflow.get(call)
    f.update(phase="request", readbacks=0)
    f.pop("correcting", None)
    f.pop("settle", None)
    db.update("calls", call["id"], card_id=None, control_json=None, slots_json={}, intent=None, flow_json=f)


def _flow_say(call, ts, text, reply, engine="system", **extra):
    if text is not None:
        _log_turn(call["id"], "csp", text, ts, engine="system")
    _log_turn(call["id"], "agent", reply, ts, engine=engine)
    return {"call_id": call["id"], "reply": reply, "ended": False, "call": public_call(call["id"]), **extra}


def _add_open_item(call_id, item, owner="RM", due=""):
    items = [o for o in _call(call_id)["open_items"] or [] if o.get("item") != item]
    db.update("calls", call_id, open_items_json=items + [{"item": item, "owner": owner, "due": due}])


def _flow_step(call, ts, text, step, lang, conf=None):
    """Carry out what callflow.before() decided."""
    do, f, cid = step["do"], callflow.get(call), call["id"]
    if do == "continue":
        if step.get("asked"):
            ctl = json.loads(call.get("control_json") or "{}")
            db.update("calls", cid, control_json=control.note_asked(ctl, call["slots"] or {}, cards.get(call.get("card_id")), step["asked"]))
        return _flow_say(call, ts, text, step["reply"], **({"opening": True} if step.get("opening") else {}))
    if do == "identify":
        f.update(phase="request")
        db.update("calls", cid, csp_id=None, rm_id=None, flow_json=f)
        return _flow_say(call, ts, text, step["reply"])
    if do == "callback":
        _log_turn(cid, "csp", text, ts, stt_confidence=conf, engine="system")
        when = step.get("when") or ""
        _add_open_item(cid, "Check this CSP's phone number: wrong person answered" if step["outcome"] == "wrong_person"
                       else f"Call the CSP back ({step['why']})", due=when)
        db.update("calls", cid, escalation_reason=step["why"])
        return _flow_end(call, ts, step["reply"], step["outcome"])
    if do == "rm":
        known = call.get("card_id") or (call["slots"] or {}) or f.get("tickets")
        note = step.get("note") or ""
        if not note and not known and not step.get("angry"):
            f["phase"] = "rm_note"                       # one question, so the RM knows why to call
            callflow.put(cid, f)
            return _flow_say(call, ts, text, i18n.t("rm_note", lang, rm=_rm_first(call)))
        _log_turn(cid, "csp", text, ts, stt_confidence=conf, engine="system")
        if note:
            slots = {**(call["slots"] or {})}
            slots.setdefault("issue_detail", note[:300])
            db.update("calls", cid, slots_json=slots)
        summary = (call.get("summary") or "") + (f" Message for the RM: {note[:200]}" if note else "")
        return _settle(_call(cid), ts, "escalate", "", {"escalation_reason": step["why"], "summary": summary.strip() or None, "said": text,
                                                       "sentiment": "angry" if step.get("angry") else call.get("sentiment")})
    _log_turn(cid, "csp", text, ts, stt_confidence=conf, engine="system")
    if do == "settle":
        p = f.pop("settle", None) or {"action": "create_ticket"}
        callflow.put(cid, f)
        if cards.scope() and _REPEAT.search(text):
            p["sorry"] = i18n.t("sorry_repeat", lang)
        return _settle(call, ts, p["action"], p.get("reply") or "", p)
    if do == "topic":
        _reset_topic(call)
        card = cards.get(step["card"])
        known = _known_before(call.get("purpose"), db.q("SELECT * FROM csps WHERE id=?", (call["csp_id"],), one=True), lang) \
            if card["id"] == cards.for_purpose(call.get("purpose")) else {}
        db.update("calls", cid, card_id=card["id"], control_json={"asked": {}, "history": []}, slots_json=known)
        first = control.plan(card, known, {"identified": True})
        q = control.fallback(first, lang, "") if "ask" in first else i18n.t("tell_me", lang)
        if "ask" in first:
            db.update("calls", cid, control_json=control.note_asked({}, dict(known), card, first["ask"]["key"]))
        return _flow_say(call, ts, None, f"{i18n.t('ack_ok', lang)} {q}")
    return _goodbye(call, ts)


def _rm_first(call):
    rm = db.q("SELECT name FROM rms WHERE id=?", (call["rm_id"],), one=True) if call["rm_id"] else None
    return rm["name"].split()[0] if rm else i18n.t("rm_team", call.get("lang"))


def _flow_finish(call, ts, action, reply, d):
    """The card's end step is due: read numbers and dates back first, then do it."""
    f, lang = callflow.get(call), call.get("lang")
    card = cards.get(call.get("card_id"))
    details = callflow.readback(card, call["slots"] or {}, lang)
    if details and details != f.get("read") and f.get("readbacks", 0) < 2 and d.get("sentiment") != "angry" and \
            action in ("create_ticket", "end_call", "escalate"):
        f.update(phase="confirm", readbacks=f.get("readbacks", 0) + 1, read=details,
                 settle={"action": action, "reply": reply if action == "end_call" else "", "summary": d.get("summary"),
                         "escalation_reason": d.get("escalation_reason")})
        f.pop("correcting", None)
        callflow.put(call["id"], f)
        return _flow_say(call, ts, None, f"{d.get('lead') or i18n.t('ack_ok', lang)} {i18n.t('readback_short' if cards.scope() else 'readback', lang, details=details)}", d.get("engine"))
    return _settle(call, ts, action, reply, d)


def _settled_key(call, action, angry):
    """The problem already settled on this call that this line belongs to, else None."""
    topics = callflow.get(call).get("topics") or {}
    key = call.get("card_id") or ("rm" if action == "escalate" else None)
    if key in topics:
        return key
    with_ticket = [k for k, t in topics.items() if t["no"]]
    return with_ticket[-1] if angry and not call.get("card_id") and with_ticket else None   # still upset about the last one


def _still_on(call, ts, said, key, angry=False):
    """The caller goes on about a problem already settled on this call: added to its ticket, never a second ticket."""
    cid, lang, f = call["id"], call.get("lang"), callflow.get(call)
    t = f["topics"][key]
    if t["no"]:
        row = db.q("SELECT id, summary FROM tickets WHERE ticket_no=?", (t["no"],), one=True)
        db.update("tickets", row["id"], summary=f"{row['summary']} Also said: {said[:200]}"[:1500])
        db.x("INSERT INTO ticket_events(ticket_id,ts,actor,action,note) VALUES(?,?,?,?,?)", (row["id"], ts, "agent", "note", said[:300]))
        f["pressed"] = f.get("pressed", 0) + 1           # the same answer never comes twice
        if f["pressed"] >= 2:
            _add_open_item(cid, f"Call back soon: the CSP asked {f['pressed']} times about ticket {t['no']}")
        if f["pressed"] >= 3:
            callflow.put(cid, f)
            return _flow_end(_call(cid), ts, i18n.t("still_close", lang, rm=_rm_first(call)), f.get("outcome") or "ticket_raised")
        if f["pressed"] == 2:
            f["phase"] = "more"
            callflow.put(cid, f)
            return _flow_say(call, ts, None, i18n.t("still_urgent", lang, rm=_rm_first(call)))
        if angry:                                        # the same ticket, now urgent
            db.update("tickets", row["id"], escalated=1, priority="high", escalation_reason="CSP sounded angry / frustrated")
            db.update("calls", cid, sentiment="angry", escalation_reason="CSP sounded angry / frustrated")
            f["outcome"] = "escalated"
        reply = i18n.t("angry_noted" if angry else "still_ticket", lang, no=_speak(t["no"]), rm=_rm_first(call))
    else:
        _add_open_item(cid, f"CSP also said: {said[:150]}")
        reply = i18n.t("still_noted", lang, rm=_rm_first(call))
    f["phase"] = "more"
    callflow.put(cid, f)
    return _flow_say(call, ts, None, f"{reply} {callflow.more_question(call, lang)}")


def _settle(call, ts, action, reply, d):
    """Do the end step, tell the caller what happens next, and ask if there is anything else. The call stays open."""
    cid, lang, f = call["id"], call.get("lang"), callflow.get(call)
    rm, ticket = _rm_first(call), None
    topics = dict(f.get("topics") or {})
    angry = d.get("sentiment") == "angry"
    key = _settled_key(call, action, angry) if action in ("create_ticket", "escalate") else None
    if key and topics[key]["no"]:
        return _still_on(call, ts, d.get("said") or d.get("summary") or "", key, angry)
    if action in ("create_ticket", "escalate"):
        ticket = _create_ticket(call, ts, escalated=action == "escalate", reason=d.get("escalation_reason"), summary=d.get("summary"))
        integrations.ticket_created(ticket["id"])
        _add_open_item(cid, f"Ticket {ticket['ticket_no']}: {(ticket['summary'] or '')[:120]}")
        key = ("angry_noted" if d.get("sentiment") == "angry" else "rm_noted") if action == "escalate" else \
            "unknown_logged" if call.get("card_id") == "off_tree" else "raised"
        reply = i18n.t(key, lang, no=_speak(ticket["ticket_no"]), rm=rm)
        outcome = "escalated" if action == "escalate" else "ticket_raised"
    elif action == "resolved_by_agent":
        card = cards.get(call.get("card_id"))
        if not reply or card and any(x["key"] == "ticket_ref" for x in cards.details(card)):
            reply = _ticket_status_reply(call, (call.get("slots") or {}).get("ticket_ref"))
        reply = re.sub(r"\s*(धन्यवाद!|Thank you!)$", "", reply)
        outcome = "resolved_by_agent"
    else:
        if not call.get("card_id") and not f.get("tickets"):
            return _goodbye(call, ts)                    # nothing was asked: just close
        outcome = "info_only"
        if call.get("card_id") and call["slots"]:
            f["noted"] = True
    mine = cards.scope().get(call.get("card_id"))
    if mine:                                             # the playbook's own closing words; what was agreed goes to the RM
        if action == "end_call":
            reply = i18n.t("thanks_short", lang)
            _add_open_item(cid, f"{mine['short']}: " + "; ".join(f"{k} = {v}" for k, v in (call["slots"] or {}).items() if not k.startswith("_"))[:300])
        if lang != "en" and action in ("end_call", "create_ticket"):
            reply = f"{reply} {cards.line_for(mine.get('end_say'), call['slots'] or {})}".strip()
    order = ["escalated", "ticket_raised", "resolved_by_agent", "info_only"]
    f["outcome"] = min([x for x in (f.get("outcome"), outcome) if x], key=order.index)
    f["done"] = list(f.get("done") or []) + [call.get("card_id")]
    key = call.get("card_id") or ("rm" if action == "escalate" else None)
    if key and key != "off_tree" and action != "resolved_by_agent":
        f["topics"] = {**topics, key: {"no": ticket["ticket_no"] if ticket else ""}}
    if ticket:
        f["tickets"] = list(f.get("tickets") or []) + [ticket["ticket_no"]]
        db.update("calls", cid, ticket_id=ticket["id"])
    seen = json.loads(call.get("control_json") or "{}").get("seen_other") or {}
    other = next((u for u in seen if u not in f["done"] and cards.get(u)), None)
    if other:
        f.update(phase="other_topic", other=other)
        ours = cards.scope() and call.get("direction") == "outbound" and cards.for_purpose(call.get("purpose")) == other
        ask = i18n.t("other_topic_out" if ours else "other_topic", lang, topic=cards.get(other).get("short") or cards.get(other).get("title") or other)
    else:
        f["phase"] = "more"
        ask = callflow.more_question(call, lang)
    db.update("calls", cid, flow_json=f, escalation_reason=d.get("escalation_reason") or call.get("escalation_reason"),
              sentiment=d.get("sentiment") or call.get("sentiment"))
    return _flow_say(call, ts, None, f"{d.get('sorry') or ''} {reply} {ask}".strip(), ticket=ticket, outcome=outcome)


def _goodbye(call, ts):
    f, lang = callflow.get(call), call.get("lang")
    key = "close_ticket" if f.get("tickets") else ("close_short" if cards.scope() else "close_noted") if f.get("noted") else "close_plain"
    return _flow_end(call, ts, i18n.t(key, lang, rm=_rm_first(call)), f.get("outcome") or "info_only")


def _flow_end(call, ts, reply, outcome):
    cid = call["id"]
    if reply:
        _log_turn(cid, "agent", reply, ts, engine="system")
    f = callflow.get(call)
    f["phase"] = "closed"
    db.update("calls", cid, status="ended", outcome=outcome, ended_at=ts, duration_sec=round(ts - call["started_at"], 1), flow_json=f)
    _end_brain(cid)
    _prepared.pop(cid, None)
    _prep_no.pop(cid, None)
    integrations.call_ended(cid)
    return {"call_id": cid, "reply": reply, "ended": True, "outcome": outcome, "ticket": None, "call": public_call(cid)}


def give_up(call_id, why, ts=None):
    """Nobody answers (why='silence') or the line can't be understood (why='unclear'): say so, note a callback, end."""
    ts = ts or db.now()
    call = _call(call_id)
    if call["status"] != "ongoing":
        return {"call_id": call_id, "reply": "", "ended": True, "call": public_call(call_id)}
    f = callflow.get(call)
    if f.get("phase") in ("more", "other_topic"):        # all was settled, the caller just went quiet
        return _goodbye(call, ts)
    _keep_partial(call, ts, "No answer from the caller" if why == "silence" else "Audio was not clear")
    reply = i18n.t("silence_bye" if why == "silence" else "unclear_bye", call.get("lang"), rm=_rm_first(call))
    return _flow_end(_call(call_id), ts, reply, "no_response" if why == "silence" else "not_understood")


def _keep_partial(call, ts, reason):
    """The call stops before its end step: what is known goes to the RM as a ticket, and the CSP is called back."""
    cid = call["id"]
    _add_open_item(cid, f"Call the CSP back ({reason})")
    db.update("calls", cid, escalation_reason=reason)
    if call.get("card_id") and callflow.get(call).get("phase") not in ("more", "other_topic"):
        t = _create_ticket(call, ts, escalated=True, reason=reason, summary=call.get("summary"))
        db.update("calls", cid, ticket_id=t["id"])
        integrations.ticket_created(t["id"])


def note_interrupted(call_id, heard):
    """The caller cut the agent off: the transcript keeps only the words that were really spoken."""
    t = db.q("SELECT id FROM turns WHERE call_id=? AND role='agent' ORDER BY id DESC LIMIT 1", (call_id,), one=True)
    if t:
        db.x("UPDATE turns SET text=? WHERE id=?", (f"{heard} … (caller interrupted)".strip(), t["id"]))


def handle_turn(call_id, text, stt_confidence=None, ts=None):
    if not cards.scope():
        return _handle_turn(call_id, text, stt_confidence, ts)
    last = "SELECT id, text FROM turns WHERE call_id=? AND role='agent' ORDER BY id DESC LIMIT 1"
    before = db.q(last, (call_id,), one=True)
    res = _handle_turn(call_id, text, stt_confidence, ts)
    if res.get("reply"):
        reply = callflow.fresh(callflow.polite(res["reply"]), (before or {}).get("text") or "")
        if reply != res["reply"]:
            res["reply"] = reply
            if (now := db.q(last, (call_id,), one=True)) and now["id"] != (before or {}).get("id"):
                db.x("UPDATE turns SET text=? WHERE id=?", (reply, now["id"]))
                res["call"] = public_call(call_id)
        f = callflow.get(_call(call_id))
        f["last_full"] = f["last_full"] if reply.startswith(i18n.t("repeat", "hi")) and f.get("last_full") else reply
        callflow.put(call_id, f)
    return res


def _handle_turn(call_id, text, stt_confidence=None, ts=None):
    ts = ts or db.now()
    call = _call(call_id)
    if call["status"] != "ongoing":
        return {"call_id": call_id, "reply": "", "ended": True, "call": public_call(call_id)}
    text = (text or "").strip()
    turn_count = call["turn_count"] + 1
    db.update("calls", call_id, turn_count=turn_count, touched_at=time.time())

    # 0. Language: the caller picks Hindi / English, and can switch mid-call
    lang = call.get("lang") or "hi"
    short = len(text.split()) <= 6
    if lang == "ask":
        picked = i18n.choice(text)
        lang = picked or i18n.guess(text)
        db.update("calls", call_id, lang=lang)
        call = _call(call_id)
        if picked and short:
            csp, rm = _people(call)
            return _say(call_id, ts, text, callflow.greeting(call, csp, lang) if callflow.on(call) else
                        _greeting(call, csp, rm, lang), stt_confidence)
    elif (sw := i18n.switch_request(text)) and sw != lang:
        lang = sw
        db.update("calls", call_id, lang=lang)
        call = _call(call_id)
        if short:
            return _say(call_id, ts, text, i18n.t("lang_switched", lang), stt_confidence)

    full, said = callflow.on(call), text
    if full:
        # The call's own shape and the situations with one right answer (app/callflow.py); secrets never get further
        if (heard_lang := callflow.language(call, text, lang)) != lang:
            lang = heard_lang
            db.update("calls", call_id, lang=lang)
            call = _call(call_id)
        step = callflow.before(call, text, lang)
        said = text = callflow.clean(call_id, text)[0]
        if step and step.get("do") == "new_topic":
            _reset_topic(call)
            if step.get("card"):
                db.update("calls", call_id, card_id=step["card"])
            call, text = _call(call_id), step["text"]
        elif step and "do" in step:
            return _flow_step(call, ts, said, step, lang, stt_confidence)
        elif step:
            call, text = _call(call_id), step["text"]

    # 1. Identify an unknown caller by CSP code
    if not call["csp_id"]:
        m = _csp_code(text) if full else re.search(r"(c\s*s\s*p|t\s*s\s*t)\s*([\d\s]{5,8})", text.lower())
        if m:
            code = re.sub(r"\s", "", m.group(1)).upper() + re.sub(r"\s", "", m.group(2))
            csp = db.q("SELECT * FROM csps WHERE csp_code=?", (code,), one=True)
            if csp and csp.get("source") == "kb" and not real_calls_on():
                csp = None                      # a test call never picks up a real CSP's record
            if csp:
                db.update("calls", call_id, csp_id=csp["id"], rm_id=csp["rm_id"])
                if full:
                    return _say(call_id, ts, said, i18n.t("how_help", lang, name=csp["name"].split()[0]), stt_confidence)
                return _say(call_id, ts, text, i18n.t("identified", lang, name=csp["name"].split()[0]), stt_confidence)

    # 2. Speech not understood (ASR confidence / empty)
    garbled = (not re.search(r"[A-Za-zऀ-ॿ]{2,}" + (r"|\d" if full else ""), text)) or \
              (stt_confidence is not None and stt_confidence < STT_CONFIDENCE_MIN)
    if garbled:
        _log_turn(call_id, "csp", text or "(silence)", ts, stt_confidence=stt_confidence, intent="unknown",
                  intent_confidence=0, engine="guard")
        return _misunderstood(call, ts, "Low speech-recognition confidence / unclear audio")

    # 3. Hard escalation triggers - checked before the engine so they always win
    if full and _has(text, HUMAN_REQUEST):
        return _flow_step(call, ts, said, {"do": "rm", "why": "CSP asked to speak to RM", "note": "", "reply": ""}, lang,
                          stt_confidence)
    if not full and (_has(text, HUMAN_REQUEST) or _has(text, ANGER)):
        asked = _has(text, HUMAN_REQUEST)
        reason = "CSP asked to speak to RM" if asked else "CSP sounded angry / frustrated"
        _log_turn(call_id, "csp", text, ts, stt_confidence=stt_confidence, engine="guard")
        reply = i18n.t("human_escalate" if asked else "angry_escalate", lang)
        return _finish(call, ts, "escalate", reply, {"escalation_reason": reason,
                                                     "sentiment": "angry" if "angry" in reason else "neutral"})

    # 4. Ask the engine. It reads the caller's words with numbers as digits and banks/modes by name
    #    ("साढ़े बारह हज़ार" -> 12500, "केनरा बैंक" -> Canara Bank); the call log keeps what was really said.
    eng = _engine(call.get("engine"))
    error = None
    use_cards = llm_engine.cards_on()
    state, heard = _brain_input(call, text, lang)
    try:
        d = (_plain_answer(call, text, heard, lang) if use_cards else None) or \
            _take_prepared(call_id, turn_count, heard) or eng.decide(state, heard)
        if d.get("action", "continue") == "continue" and not str(d.get("reply") or "").strip():
            # An empty reply would be dead air on the call (seen once in 92 test calls): treat it as a failed turn
            raise ValueError("the brain returned an empty reply")
    except Exception as e:  # LLM down / timeout / unusable answer -> rules fallback for this turn
        error = f"{type(e).__name__}: {str(e)[:150]}"
        d = _rules.decide(state, heard)
    turn_id = _log_turn(call_id, "csp", said, ts, stt_confidence=stt_confidence, latency_ms=d.get("latency_ms"),
                        input_tokens=d.get("input_tokens"), output_tokens=d.get("output_tokens"), engine=d["engine"],
                        intent=d.get("intent"), intent_confidence=d.get("intent_confidence"), error=error,
                        model=d.get("model"))
    telemetry.record_trace(call_id, turn_id, ts, d, heard, state, error)   # what the engine saw and said

    if use_cards and not error and not d.get("understood", True) and call.get("card_id") in cards.scope():
        known = _hear_details(cards.get(call["card_id"]), call["slots"] or {}, text)
        if known != (call["slots"] or {}):               # the brain gave up, but the playbook knows these words
            d.update(understood=True, use_case=call["card_id"], slots=known, action="continue", reply=i18n.t("ack_ok", lang))
    if use_cards and not error and d.get("understood", True) and d.get("engine") != "rules":
        d = _control_turn(call, d, state, eng, heard, text, lang)
    db.update("calls", call_id, intent=d.get("intent"), intent_confidence=d.get("intent_confidence"),
              language=d.get("language"), sentiment=d.get("sentiment"), slots_json=d.get("slots") or {},
              summary=d.get("summary") or call["summary"],
              open_items_json=d.get("open_items") if d.get("open_items") is not None else call["open_items"])
    fresh, call = not call.get("card_id"), _call(call_id)

    # What answered this turn, for the console: the call's brain, or "rules" when it fell back
    info = {"engine": d["engine"], "model": d.get("model"), "brain": call.get("engine"), "error": error,
            "brain_ms": d.get("latency_ms"), "fallback": bool(error), "control": d.get("control")}
    if not d.get("understood", True):
        res = _misunderstood(call, ts, "Agent could not understand the issue", reply=d.get("reply"))
        res["turn"] = info
        return res
    db.update("calls", call_id, misunderstood_streak=0)
    if full and fresh and call.get("card_id") in (callflow.get(call).get("topics") or {}):
        res = _still_on(call, ts, text, call["card_id"], d.get("sentiment") == "angry")                  # more about a problem that already has its ticket
        res["turn"] = info
        return res

    action = d.get("action", "continue")
    mandatory = CATEGORIES.get(d.get("intent"), {}).get("always_escalate") and \
        (d.get("intent_confidence") or 0) >= INTENT_CONFIDENCE_MIN
    if mandatory and action != "escalate":
        # Fraud goes straight to the RM, whatever the engine wanted to do next (ask more, raise a ticket)
        slots = {**(call["slots"] or {})}
        slots.setdefault("issue_detail", text[:200])
        db.update("calls", call_id, slots_json=slots)
        call = _call(call_id)
        action, d["escalation_reason"] = "escalate", "Suspected fraud - mandatory RM escalation"
        d["reply"] = i18n.t("fraud", lang)
    if d.get("sentiment") == "angry" and action != "escalate":
        # The keyword check above misses anger when a word is misheard ("बकवा" for "बकवास");
        # the engine still hears the tone, so an angry caller always reaches a person
        action, d["escalation_reason"] = "escalate", "CSP sounded angry (detected by agent)"
        d["reply"] = i18n.t("angry_escalate", lang)
    if action == "continue" and turn_count >= (MAX_TURNS * 2 if full else MAX_TURNS):
        action, d["escalation_reason"] = "escalate", "Call exceeded max turns without resolution"
        d["reply"] = i18n.t("max_turns", lang)

    nxt = (d.get("control") or {}).get("next_use_case")
    if action == "create_ticket" and nxt and cards.get(nxt):
        # One use case done, the caller raised another: its ticket now, then the next card on the same call
        ticket = _create_ticket(call, ts, escalated=False, summary=d.get("summary"))
        integrations.ticket_created(ticket["id"])
        ctl = json.loads(_call(call_id).get("control_json") or "{}")
        ctl = {"history": list(ctl.get("history") or []) + [call.get("card_id")],
               "queued": [u for u in ctl.get("queued") or [] if u != nxt]}
        db.update("calls", call_id, card_id=nxt, control_json=ctl,
                  slots_json={k: v for k, v in (call["slots"] or {}).items() if k.startswith("_")})
        card = cards.get(nxt)
        first = control.plan(card, {}, {})
        q = control.fallback(first, call.get("lang"), "") if "ask" in first else ""
        reply = f"{d.get('reply', '')} {i18n.t('ticket_noted', call.get('lang'), no=_speak(ticket['ticket_no']))} " \
                f"{i18n.t('next_topic', call.get('lang'), topic=card.get('title') or nxt)} {q}".strip()
        _speak_soon(reply, call.get("lang"))
        _log_turn(call_id, "agent", reply, ts, engine=d["engine"])
        return {"call_id": call_id, "reply": reply, "ended": False, "call": public_call(call_id), "turn": info,
                "ticket": ticket}
    if action == "continue":
        _speak_soon(d["reply"], call.get("lang"))
        _log_turn(call_id, "agent", d["reply"], ts, engine=d["engine"])
        return {"call_id": call_id, "reply": d["reply"], "ended": False, "call": public_call(call_id), "turn": info}
    if full:
        if action == "escalate" and d.get("sentiment") != "angry" and not (call.get("card_id") or call["slots"]):
            f = callflow.get(call)                       # the brain wants the RM, but nothing is known yet: ask what about
            f["phase"] = "rm_note"
            callflow.put(call_id, f)
            res = _flow_say(call, ts, None, i18n.t("rm_note", lang, rm=_rm_first(call)))
        else:
            res = _flow_finish(call, ts, action, d.get("reply", ""), d)
    else:
        res = _finish(call, ts, action, d.get("reply", ""), d)
    res["turn"] = info
    return res


def hangup(call_id, ts=None):
    """CSP hung up. If an issue was partly captured, hand it to the RM so it isn't lost."""
    ts = ts or db.now()
    call = _call(call_id)
    if call["status"] != "ongoing":
        return public_call(call_id)
    if callflow.on(call):
        f = callflow.get(call)
        if f.get("phase") in ("more", "other_topic"):    # everything was settled: a normal end
            outcome = f.get("outcome") or "info_only"
        else:
            _keep_partial(call, ts, "Call dropped before it was finished")
            outcome = "dropped"
        _flow_end(_call(call_id), ts, "", outcome)
        return public_call(call_id)
    cfg = CATEGORIES.get(call["intent"], {})
    if call["intent"] and call["intent"] not in ("unknown",) and not cfg.get("self_serve") and \
            not cfg.get("outbound_only"):
        _finish(call, ts, "escalate", "", {"escalation_reason": "Call dropped before ticket was confirmed"},
                outcome="dropped")
    else:
        db.update("calls", call_id, status="ended", outcome="dropped", ended_at=ts,
                  duration_sec=round(ts - call["started_at"], 1))
        _end_brain(call_id)
        integrations.call_ended(call_id)
    return public_call(call_id)


def close_stale_calls(idle: float = CALL_IDLE_TIMEOUT, now: float | None = None) -> list[int]:
    """Hang up calls with no activity for `idle` seconds (tab closed, network lost, client crashed).
    Same as a hang-up: a partly captured issue still reaches the RM as an escalated ticket."""
    now = now or time.time()
    stale = db.q("""SELECT c.id, COALESCE(c.touched_at, MAX(t.ts), c.started_at) touched,
                           COALESCE(MAX(t.ts), c.started_at) last_ts
                    FROM calls c LEFT JOIN turns t ON t.call_id=c.id
                    WHERE c.status='ongoing' GROUP BY c.id HAVING touched < ?""", (now - idle,))
    for c in stale:
        hangup(c["id"], ts=c["last_ts"])   # end the call at its last activity, not now
    return [c["id"] for c in stale]


# ---------------------------------------------------------------- internals
def _misunderstood(call, ts, reason, reply=None):
    streak = call["misunderstood_streak"] + 1
    db.update("calls", call["id"], misunderstood_streak=streak, misunderstood_total=call["misunderstood_total"] + 1)
    if callflow.on(call) and streak >= 3:
        return give_up(call["id"], "unclear", ts)
    if streak >= MAX_MISUNDERSTOOD and not callflow.on(call):
        reply = i18n.t("not_understood_final", call.get("lang"))
        return _finish(_call(call["id"]), ts, "escalate", reply,
                       {"escalation_reason": f"Not understood: {reason}"}, outcome="not_understood")
    if cards.scope() and callflow.on(call) and (q := callflow.last_question(call["id"])):
        reply = f"{i18n.t('not_clear', call.get('lang'))} {q}"      # never a guess about noise ("गलत नंबर...")
    reply = reply or i18n.t("not_understood_retry", call.get("lang"))
    _log_turn(call["id"], "agent", reply, ts, engine="guard")
    return {"call_id": call["id"], "reply": reply, "ended": False, "call": public_call(call["id"])}


# The reply already tells the caller the RM takes it over (then only the reference is added)
_HANDOVER_SAID = (r"(RM|team|टीम|{rm}).{0,40}(पहुँचा|पहुंचा|बात कर|संपर्क|call कर|escalate)|"
                  r"(पहुँचा|पहुंचा|escalate).{0,40}(RM|team|टीम)|get back to you|pass(ed|ing) this to")


def _finish(call, ts, action, reply, d, outcome=None):
    ticket = None
    rm = db.q("SELECT name FROM rms WHERE id=?", (call["rm_id"],), one=True) if call["rm_id"] else None
    lang = call.get("lang")
    rm_first = rm["name"].split()[0] if rm else i18n.t("rm_team", lang)

    if action == "create_ticket":
        ticket = _create_ticket(call, ts, escalated=False, summary=d.get("summary"))
        done = i18n.t("ticket_raised", lang, no=_speak(ticket["ticket_no"]), rm=rm_first)
        reply = f"{reply} {done}".strip()
        outcome = outcome or "ticket_raised"
    elif action == "escalate":
        ticket = _create_ticket(call, ts, escalated=True, reason=d.get("escalation_reason"), summary=d.get("summary"))
        # Every hand-over says who calls back (card round 5: 'जी, बिल्कुल। Reference number 0 0 9 0।' and nothing
        # else; an empty reply said not even the reference)
        no = _speak(ticket["ticket_no"])
        if reply and re.search(_HANDOVER_SAID.replace("{rm}", re.escape(rm_first)), reply, re.I):
            reply = f"{reply} {i18n.t('reference', lang, no=no)}"
        else:
            reply = f"{reply} {i18n.t('escalated', lang, no=no, rm=rm_first)}".strip()
        outcome = outcome or "escalated"
    elif action == "resolved_by_agent":
        card = cards.get(call.get("card_id")) if call.get("card_id") else None
        if card and any(x["key"] == "ticket_ref" for x in cards.details(card)):
            # a follow-up: the stored status, read by the system (the brain never states a status)
            first = control.questions(reply) and "" or (reply.split("।")[0] + "।" if "।" in reply else "")
            reply = f"{first} {_ticket_status_reply(call, (call.get('slots') or {}).get('ticket_ref'))}".strip()
        elif not reply:
            reply = _ticket_status_reply(call)
        outcome = "resolved_by_agent"
    else:
        reply = reply or i18n.t("bye", lang)
        outcome = outcome or "info_only"

    if reply:
        _log_turn(call["id"], "agent", reply, ts, engine=d.get("engine", "system"))
    db.update("calls", call["id"], status="ended", outcome=outcome, ended_at=ts,
              duration_sec=round(ts - call["started_at"], 1), ticket_id=ticket["id"] if ticket else None,
              escalation_reason=d.get("escalation_reason"), sentiment=d.get("sentiment") or call.get("sentiment"))
    if ticket:
        # The ticket is always an open item, owned by the RM team, with its SLA
        sla = 4 if ticket["escalated"] else CATEGORIES.get(ticket["category"], {}).get("sla_hours", 24)
        # The ticket stands for the RM team's work on this issue: it replaces the agent's own RM-owned items
        items = [o for o in (_call(call["id"])["open_items"] or [])
                 if ticket["ticket_no"] not in o.get("item", "") and (o.get("owner") or "").upper() != "RM"]
        items.append({"item": f"Ticket {ticket['ticket_no']}: {ticket['summary'][:120]}", "owner": "RM",
                      "due": f"within {sla} h"})
        db.update("calls", call["id"], open_items_json=items)
        integrations.ticket_created(ticket["id"])
    _end_brain(call["id"])
    integrations.call_ended(call["id"])
    return {"call_id": call["id"], "reply": reply, "ended": True, "outcome": outcome, "ticket": ticket,
            "call": public_call(call["id"])}


def _speak(ticket_no):
    """Last part of the ticket number, digit by digit so the voice reads it clearly."""
    return " ".join(ticket_no.split("-")[-1])


def _ticket_status_reply(call, ref=None):
    """The stored status of the ticket the caller asks about (by the number they gave, else their latest); a number
    that matches none of their tickets is noted for the RM, never answered with a new ticket."""
    lang = call.get("lang")
    digits = re.sub(r"\D", "", str(ref or ""))
    rows = db.q("SELECT * FROM tickets WHERE csp_id=? ORDER BY id DESC", (call["csp_id"],)) if call["csp_id"] else []
    if digits and len(digits) >= 3:
        t = next((r for r in rows if digits in re.sub(r"\D", "", r["ticket_no"] or "")), None)
        if not t:
            items = list(_call(call["id"]).get("open_items") or [])
            items.append({"item": f"CSP asked about request/ticket {ref}: not found in records, follow up", "owner": "RM",
                          "due": ""})
            db.update("calls", call["id"], open_items_json=items)
            return i18n.t("ticket_not_found", lang)
    else:
        t = rows[0] if rows else None
    if not t:
        return i18n.t("no_tickets", lang)
    st = i18n.t(f"st_{t['status']}", lang) if f"st_{t['status']}" in i18n.PHRASES else t["status"]
    cat = i18n.spoken(t["category"], label(t["category"]), lang)
    return i18n.t("ticket_status", lang, no=_speak(t["ticket_no"]), cat=cat, st=st)


def _create_ticket(call, ts, escalated, reason=None, summary=None):
    card = cards.get(call.get("card_id")) if call.get("card_id") else None
    cat = card["id"] if card else (call["intent"] if call["intent"] in CATEGORIES else
                                   ("off_tree" if call.get("card_id") == "off_tree" else "unclassified"))
    cfg = CATEGORIES.get(cat, {}) if not card else {"slots": [x["key"] for x in cards.details(card) if x.get("required")],
                                                     "priority": "medium", "sla_hours": 24}
    req = cfg.get("slots", [])
    slots = {k: v for k, v in (call["slots"] or {}).items() if not k.startswith("_")}
    completeness = round(sum(1 for s in req if slots.get(s)) / len(req), 2) if req else 1.0
    priority = cfg.get("priority", "medium")
    if escalated and priority in ("low", "medium"):
        priority = "high"
    sla_h = 4 if escalated and cat != "fraud_report" else cfg.get("sla_hours", 24)
    if not summary and cat == "unclassified":
        summary = f"Issue not identified - please call the CSP back. ({reason or 'escalated'})"
    if not summary:
        details = ", ".join(f"{k}={v}" for k, v in slots.items())
        summary = f"{label(cat)}" + (f" ({details})" if details else "")
    details = json.dumps(slots, ensure_ascii=False)
    tid = db.x("""INSERT INTO tickets(call_id,csp_id,rm_id,category,priority,status,escalated,escalation_reason,
                  summary,details_json,slot_completeness,created_at,updated_at,sla_due_at,agent_summary,agent_details_json)
                  VALUES(?,?,?,?,?,'open',?,?,?,?,?,?,?,?,?,?)""",
               (call["id"], call["csp_id"], call["rm_id"], cat, priority, 1 if escalated else 0, reason, summary,
                details, completeness, ts, ts, ts + sla_h * 3600, summary, details))
    no = f"EKO-{datetime.fromtimestamp(ts, IST):%y%m%d}-{tid:04d}"
    db.update("tickets", tid, ticket_no=no)
    db.x("INSERT INTO ticket_events(ticket_id,ts,actor,action,note) VALUES(?,?,?,?,?)",
         (tid, ts, "agent", "escalated" if escalated else "created", reason))
    return db.q("SELECT * FROM tickets WHERE id=?", (tid,), one=True)


def update_ticket(ticket_id, actor="rm", status=None, rm_category=None, note=None, ts=None, summary=None,
                  details=None):
    """An RM's save. Every save marks the ticket reviewed; edits to the agent's summary, details or
    category are kept as corrections (the agent's own version stays in agent_summary/agent_details_json)."""
    ts = ts or db.now()
    t = db.q("SELECT * FROM tickets WHERE id=?", (ticket_id,), one=True)
    if not t:
        raise KeyError(ticket_id)
    fields = {"updated_at": ts, "reviewed_at": ts, "reviewed_by": actor}
    changes = []
    if summary is not None and summary.strip() and summary.strip() != (t["summary"] or ""):
        summary = summary.strip()[:2000]
        changes.append("summary")
        fields["summary"] = summary
        telemetry.record_correction("ticket", ticket_id, "summary", t["summary"], summary, actor, t["call_id"], ts)
        db.x("INSERT INTO ticket_events(ticket_id,ts,actor,action,note) VALUES(?,?,?,?,?)",
             (ticket_id, ts, actor, "summary_edited", None))
    if details is not None:
        old = json.loads(t["details_json"] or "{}")
        new = {k: str(v).strip()[:300] for k, v in details.items() if str(k) and str(v or "").strip()}
        edited = sorted(k for k in set(old) | set(new) if str(old.get(k, "")) != new.get(k, ""))
        if edited:
            changes.append("details")
            fields["details_json"] = new
            for k in edited:
                telemetry.record_correction("ticket", ticket_id, f"detail:{k}", old.get(k), new.get(k), actor,
                                            t["call_id"], ts)
            db.x("INSERT INTO ticket_events(ticket_id,ts,actor,action,note) VALUES(?,?,?,?,?)",
                 (ticket_id, ts, actor, "details_edited", ", ".join(edited)))
    if status and status != t["status"]:
        changes.append("status")
        fields["status"] = status
        if status in ("resolved", "closed") and not t["closed_at"]:
            fields["closed_at"] = ts
        if status in ("open", "in_progress"):
            fields["closed_at"] = None
        db.x("INSERT INTO ticket_events(ticket_id,ts,actor,action,note) VALUES(?,?,?,?,?)",
             (ticket_id, ts, actor, f"status:{status}", None))
    if rm_category and rm_category != t["rm_category"]:
        changes.append("rm_category")
        fields["rm_category"] = rm_category
        if rm_category != t["category"] or (t["rm_category"] and t["rm_category"] != t["category"]):
            telemetry.record_correction("ticket", ticket_id, "category", t["rm_category"] or t["category"],
                                        rm_category, actor, t["call_id"], ts)
        db.x("INSERT INTO ticket_events(ticket_id,ts,actor,action,note) VALUES(?,?,?,?,?)",
             (ticket_id, ts, actor, "category_confirmed", f"{t['category']} -> {rm_category}"))
    if note:
        changes.append("note")
        db.x("INSERT INTO ticket_events(ticket_id,ts,actor,action,note) VALUES(?,?,?,?,?)",
             (ticket_id, ts, actor, "note", note))
    db.update("tickets", ticket_id, **fields)
    integrations.ticket_updated(ticket_id, changes, actor)
    return db.q("SELECT * FROM tickets WHERE id=?", (ticket_id,), one=True)


def public_call(call_id):
    c = db.q("""SELECT c.*, s.name csp_name, s.csp_code, s.shop_name, r.name rm_name, t.ticket_no, t.status ticket_status
                FROM calls c LEFT JOIN csps s ON s.id=c.csp_id LEFT JOIN rms r ON r.id=c.rm_id
                LEFT JOIN tickets t ON t.id=c.ticket_id WHERE c.id=?""", (call_id,), one=True)
    c["slots"] = {k: v for k, v in json.loads(c.pop("slots_json") or "{}").items() if not k.startswith("_")}
    c["open_items"] = json.loads(c.pop("open_items_json", None) or "[]")
    c["notes"] = json.loads(c.pop("notes_json", None) or "null")
    c["has_recording"] = bool(c.pop("recording_path", None))
    return c
