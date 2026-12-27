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

from . import cards, control, db, i18n, integrations, llm_engine, lookups, spoken, telemetry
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


def _check_testable(csp: dict | None):
    if csp and csp.get("source") == "kb" and not real_calls_on():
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


def start_call(direction="inbound", phone=None, purpose="support", ts=None, lang="hi", csp_id=None, brain=None):
    """lang: 'hi' or 'en', or 'ask' to let the caller choose at the start of the call.
    csp_id picks the caller directly (the console's CSP list); otherwise the caller is found by phone number.
    brain: 'groq', 'claude-code' or 'rules' (stored on the call as its engine); default: the server's."""
    ts = ts or db.now()
    brain = pick_brain(brain)
    if csp_id:
        csp = db.q("SELECT * FROM csps WHERE id=?", (csp_id,), one=True)
        if not csp:
            raise ValueError("No such CSP")
        phone = phone or csp["phone"]
    else:
        csp = csp_by_phone(phone) if phone else None
    _check_testable(csp)
    rm = db.q("SELECT * FROM rms WHERE id=?", (csp["rm_id"],), one=True) if csp else None
    lang = lang if lang in ("hi", "en", "ask") else "hi"
    simulated = 1 if csp and csp.get("source") == "synthetic" else 0   # test CSPs: no webhook events
    call_id = db.x("""INSERT INTO calls(direction,purpose,csp_id,rm_id,caller_phone,status,started_at,engine,slots_json,lang,
                      touched_at,simulated) VALUES(?,?,?,?,?,'ongoing',?,?,'{}',?,?,?)""",
                   (direction, purpose, csp["id"] if csp else None, rm["id"] if rm else None, phone, ts, brain,
                    lang, time.time(), simulated))
    if direction == "outbound" and CATEGORIES.get(purpose, {}).get("outbound_only"):
        db.update("calls", call_id, intent=purpose, intent_confidence=0.9)   # the reason we called
    if direction == "outbound" and llm_engine.cards_on() and cards.for_purpose(purpose):
        db.update("calls", call_id, card_id=cards.for_purpose(purpose))    # the card for why we called
    call = _call(call_id)
    reply = i18n.t("choose_lang", "hi") if lang == "ask" else _greeting(call, csp, rm, lang)
    _log_turn(call_id, "agent", reply, ts, engine="system")
    _speak_soon(reply, lang, first_only=False)   # the whole greeting is ready before the console asks for it
    _prewarm(call_id, brain)
    return {"call_id": call_id, "reply": reply, "ended": False, "call": public_call(call_id)}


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


def _control_turn(call, d, state, eng, heard, text, lang):
    """The card decides the next question and the end step; the brain's reply is checked and, if it breaks the card,
    regenerated once with the exact question, then replaced by the card's own question."""
    ctl = json.loads(call.get("control_json") or "{}")
    card = cards.get(call.get("card_id"))
    uc = d.get("use_case") or "unknown"
    ref = _ticket_ref(heard)
    if ref and (not card or not control.answered(card, d.get("slots") or {})):
        # "ticket number 782341 ka kya hua": a request already with Eko, never collected again as a new problem
        uc = next((c for c, x in cards.load().items() if any(y["key"] == "ticket_ref" and y.get("required")
                                                              for y in cards.details(x))), uc)
        d.setdefault("slots", {})
        d["slots"] = {**(d["slots"] or {}), "ticket_ref": ref}
    if uc in cards.load() and (not card or uc != card["id"]):
        card = cards.get(uc)
        ctl = {"history": list(ctl.get("history") or []) + ([call["card_id"]] if call.get("card_id") else [])}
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
    if card and "ask" in step and not control.questions(d.get("reply", "")):
        # the brain's question was dropped (or it asked none): the card's own question, no second brain call
        d["reply"] = control.fallback(step, lang, d.get("reply") or i18n.t("ack_ok", lang))
        d["control"]["question_added"] = True
    probs = control.problems(d.get("reply", ""), step, card, slots, allowed) if card or "ask" in step else []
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


def handle_turn(call_id, text, stt_confidence=None, ts=None):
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
            return _say(call_id, ts, text, _greeting(call, *_people(call), lang), stt_confidence)
    elif (sw := i18n.switch_request(text)) and sw != lang:
        lang = sw
        db.update("calls", call_id, lang=lang)
        call = _call(call_id)
        if short:
            return _say(call_id, ts, text, i18n.t("lang_switched", lang), stt_confidence)

    # 1. Identify an unknown caller by CSP code
    if not call["csp_id"]:
        m = re.search(r"(c\s*s\s*p|t\s*s\s*t)\s*([\d\s]{5,8})", text.lower())
        if m:
            code = re.sub(r"\s", "", m.group(1)).upper() + re.sub(r"\s", "", m.group(2))
            csp = db.q("SELECT * FROM csps WHERE csp_code=?", (code,), one=True)
            if csp and csp.get("source") == "kb" and not real_calls_on():
                csp = None                      # a test call never picks up a real CSP's record
            if csp:
                db.update("calls", call_id, csp_id=csp["id"], rm_id=csp["rm_id"])
                return _say(call_id, ts, text, i18n.t("identified", lang, name=csp["name"].split()[0]), stt_confidence)

    # 2. Speech not understood (ASR confidence / empty)
    garbled = (not re.search(r"[A-Za-zऀ-ॿ]{2,}", text)) or \
              (stt_confidence is not None and stt_confidence < STT_CONFIDENCE_MIN)
    if garbled:
        _log_turn(call_id, "csp", text or "(silence)", ts, stt_confidence=stt_confidence, intent="unknown",
                  intent_confidence=0, engine="guard")
        return _misunderstood(call, ts, "Low speech-recognition confidence / unclear audio")

    # 3. Hard escalation triggers - checked before the engine so they always win
    if _has(text, HUMAN_REQUEST) or _has(text, ANGER):
        asked = _has(text, HUMAN_REQUEST)
        reason = "CSP asked to speak to RM" if asked else "CSP sounded angry / frustrated"
        _log_turn(call_id, "csp", text, ts, stt_confidence=stt_confidence, engine="guard")
        reply = i18n.t("human_escalate" if asked else "angry_escalate", lang)
        return _finish(call, ts, "escalate", reply, {"escalation_reason": reason,
                                                     "sentiment": "angry" if "angry" in reason else "neutral"})

    # 4. Ask the engine. It reads the caller's words with numbers as digits and banks/modes by name
    #    ("साढ़े बारह हज़ार" -> 12500, "केनरा बैंक" -> Canara Bank); the call log keeps what was really said.
    state = _state(call)
    eng = _engine(call.get("engine"))
    error = None
    heard = spoken.normalize(text)
    use_cards = llm_engine.cards_on()
    if use_cards:
        card0, control0 = cards.get(call.get("card_id")), json.loads(call.get("control_json") or "{}")
        control0.setdefault("identified", bool(call.get("csp_id")))
        control0["direction"] = call.get("direction")
        step0 = control.plan(card0, call["slots"] or {}, control0)
        control0["lookup_text"] = lookups.instructions(
            {k: v for k, v in lookups.run(call, card0).items() if k not in (control0.get("spoken") or [])})
        state["control_text"] = control.instructions(card0, call["slots"] or {}, control0, step0, lang)
        state["examples_text"] = _examples_text(card0)
    try:
        d = eng.decide(state, heard)
        if d.get("action", "continue") == "continue" and not str(d.get("reply") or "").strip():
            # An empty reply would be dead air on the call (seen once in 92 test calls): treat it as a failed turn
            raise ValueError("the brain returned an empty reply")
    except Exception as e:  # LLM down / timeout / unusable answer -> rules fallback for this turn
        error = f"{type(e).__name__}: {str(e)[:150]}"
        d = _rules.decide(state, heard)
    turn_id = _log_turn(call_id, "csp", text, ts, stt_confidence=stt_confidence, latency_ms=d.get("latency_ms"),
                        input_tokens=d.get("input_tokens"), output_tokens=d.get("output_tokens"), engine=d["engine"],
                        intent=d.get("intent"), intent_confidence=d.get("intent_confidence"), error=error,
                        model=d.get("model"))
    telemetry.record_trace(call_id, turn_id, ts, d, heard, state, error)   # what the engine saw and said

    if use_cards and not error and d.get("understood", True) and d.get("engine") != "rules":
        d = _control_turn(call, d, state, eng, heard, text, lang)
    db.update("calls", call_id, intent=d.get("intent"), intent_confidence=d.get("intent_confidence"),
              language=d.get("language"), sentiment=d.get("sentiment"), slots_json=d.get("slots") or {},
              summary=d.get("summary") or call["summary"],
              open_items_json=d.get("open_items") if d.get("open_items") is not None else call["open_items"])
    call = _call(call_id)

    # What answered this turn, for the console: the call's brain, or "rules" when it fell back
    info = {"engine": d["engine"], "model": d.get("model"), "brain": call.get("engine"), "error": error,
            "brain_ms": d.get("latency_ms"), "fallback": bool(error), "control": d.get("control")}
    if not d.get("understood", True):
        res = _misunderstood(call, ts, "Agent could not understand the issue", reply=d.get("reply"))
        res["turn"] = info
        return res
    db.update("calls", call_id, misunderstood_streak=0)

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
    if action == "continue" and turn_count >= MAX_TURNS:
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
    res = _finish(call, ts, action, d.get("reply", ""), d)
    res["turn"] = info
    return res


def hangup(call_id, ts=None):
    """CSP hung up. If an issue was partly captured, hand it to the RM so it isn't lost."""
    ts = ts or db.now()
    call = _call(call_id)
    if call["status"] != "ongoing":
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
    if streak >= MAX_MISUNDERSTOOD:
        reply = i18n.t("not_understood_final", call.get("lang"))
        return _finish(_call(call["id"]), ts, "escalate", reply,
                       {"escalation_reason": f"Not understood: {reason}"}, outcome="not_understood")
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
