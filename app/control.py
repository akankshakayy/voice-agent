"""Conversation control in code: the use-case card decides what to ask next and when the call ends; the LLM only
phrases the reply. docs/CONVERSATION_CONTROL.md.

Per turn (app/agent.py):
1. The brain reads the CSP's words, returns the use case (card id from the full tree), the details it heard, and a
   reply. It is told the card's details in order, which are already known, and which one to ask next.
2. plan(): the card's next required detail still missing after this message, or the end step when none is.
3. problems(): the reply must ask exactly that one detail (one question, nothing already known), and break no rule
   (promised time, figure the app did not give, password/OTP). One regeneration with the exact question, then the
   code's own fallback: a short acknowledgement + the card's question.
4. An unclear answer: the same detail is asked once more, then marked "unclear" and the call moves on.
"""
import re

from . import cards

UNCLEAR = "unclear"
MAX_ASKS = 2            # a detail is asked at most twice (the second time = "please repeat"), then skipped

# A sentence that asks something: ends with "?" or uses an asking verb
_ASK_VERBS = re.compile(r"(बताइए|बताइये|बता दीजिए|बता दीजिये|बताएँ|बताएं|बतायें|बता सकते|बता पाएंगे|tell me|let me know|"
                        r"could you (?:please )?(?:tell|share|say)|can you (?:please )?(?:tell|share|say))", re.I)
_SPLIT = re.compile(r"(?<=[?।.!])\s+")

# Promised times and dates (the agent never promises when something will happen)
_TIME_PROMISE = re.compile(
    r"(\d+\s*(?:से\s*\d+\s*)?(?:घंटे|घंटों|घण्टे|ghante|hours?|hrs?|मिनट|minutes?|mins?|दिन|days?|working days?)\s*"
    r"(?:में|के अंदर|के भीतर|within|tak|तक)?)|(?:within\s+\d+)|(?:\d+\s*बजे\s*तक)|(?:शाम\s*तक|आज\s*शाम|कल\s*तक|"
    r"आज\s*ही\s*(?:हो|आ)\s*जाएगा|by\s+(?:today|tomorrow|evening|\d)|जल्द|जल्दी|शीघ्र|\bsoon\b|shortly|right away)", re.I)
_SECRET_ASK = re.compile(r"(password|पासवर्ड|otp|ओटीपी|\bpin\b|पिन|aadhaar\s*number|आधार\s*नंबर)[^।?.]*"
                         r"(बताइए|बताइये|बता दीजिए|बोलिए|share|क्या है|tell|दीजिए|दे दीजिए)", re.I)
_DIGITS = re.compile(r"\d[\d,]*(?:\.\d+)?")

# Words that show which detail a question is about (generic, by slot key family; anything else uses the card's own
# question and label words)
_KEY_WORDS = {
    "amount": r"कितने\s*(?:रुपये|रुपए|का)|कितनी\s*(?:रकम|राशि|limit)|amount|राशि|रकम|कितना पैसा|how much|₹",
    "time": r"कितने\s*बजे|किस\s*(?:दिन|तारीख|समय)|कब\b|तारीख|समय|बजे|when|what time|which day|date|time",
    "bank": r"bank|बैंक",
    "id": r"\bid\b|आईडी|utr|rrn|qid|reference|transaction\s*id|ticket\s*(?:number|नंबर)|user\s*code",
    "debited": r"कट\s*गया|कटा|debit",
    "status": r"failed|pending|status|स्थिति",
    "mode": r"upi|neft|imps|rtgs|cash|कैसे\s*(?:भेजा|भरा|पैसा)",
    "message": r"message|error|मैसेज|एरर",
    "device": r"device|डिवाइस|serial|सीरियल|terminal",
}


def _family(key: str) -> str | None:
    k = key.lower()
    for fam, needles in (("amount", ("amount", "limit")), ("time", ("time", "date", "since", "when", "_by")),
                         ("bank", ("bank", "account")), ("id", ("txn_id", "utr", "ref", "rrn", "ticket", "sub_id",
                                                              "user_id", "csp_code")),
                         ("debited", ("debited",)), ("status", ("status",)), ("mode", ("mode", "channel")),
                         ("message", ("error", "message")), ("device", ("device", "serial"))):
        if any(n in k for n in needles):
            return fam
    return None


def questions(reply: str) -> list[str]:
    """The sentences in a reply that ask the CSP something."""
    return [s for s in _SPLIT.split((reply or "").strip()) if s.strip().endswith(("?", "？")) or _ASK_VERBS.search(s)]


_JOIN = re.compile(r"(?:,|\bऔर\b|\band\b|\bतथा\b|\bसाथ ही\b)", re.I)


def count_questions(reply: str, card: dict | None = None) -> int:
    """Questions in a reply: sentences that ask, plus a sentence that joins asks about two of the card's details
    ("login या transaction password, और कोई message दिख रहा है?" = 2)."""
    n = 0
    dets = cards.details(card) if card else []
    for q in questions(reply):
        n += 1
        if dets and _JOIN.search(q):
            sets = [frozenset(d["key"] for d in dets if asks_about(part, d)) for part in _JOIN.split(q)
                    if len(part.split()) >= 2]
            sets = [x for x in sets if x]
            n += len(sets) >= 2 and len(set(sets)) >= 2 and not any(a & b for a in sets for b in sets if a is not b)
    return n


def reasks(question: str, card: dict | None, known: set) -> str | None:
    """The known detail this question asks for again, when it can only be asking for known ones."""
    hits = [d for d in (cards.details(card) if card else []) if asks_about(question, d)]
    if hits and all(d["key"] in known for d in hits):
        return hits[0]["key"]
    return None


def asks_about(question: str, detail: dict) -> bool:
    """Does this question ask for this detail? Its kind's words ("कितने रुपये" for an amount), or at least two
    distinctive words shared with the card's own question for it."""
    q = question.lower()
    fam = _family(detail["key"])
    if fam and re.search(_KEY_WORDS[fam], q, re.I):
        return True
    own = f"{detail.get('ask_hi', '')} {detail.get('ask_en', '')} {detail.get('label', '')}".lower()
    words = {w for w in re.findall(r"[\w\u0900-\u0963\u0966-\u097F]{3,}", own)} - _STOP
    hits = sum(w in q for w in words)
    return hits >= 2 or (len(words) == 1 and hits == 1)


_STOP = {"आपके", "आपका", "आपकी", "आप", "क्या", "कितने", "बताइए", "बता", "दीजिए", "please", "what", "which", "your",
         "this", "that", "have", "किस", "पास", "करना", "किया", "होगा", "था", "there", "tell", "you", "with", "the",
         "and", "are", "है", "हैं", "रहा", "रही", "रहे", "के", "का", "की", "को", "में", "से", "पर", "और", "या", "कोई",
         "कौन", "सा", "हो", "तो", "भी", "ही", "जी", "for", "from", "did", "does", "any", "can", "nahi", "नहीं"}


_PLACEHOLDER = re.compile(r"^\s*(?:not\s+(?:known|given|provided|mentioned|asked|applicable)|unknown|n/?a|none|nil|-+|"
                          r"पता\s*नहीं|नहीं\s*पता|pata\s*nahi|\?+)\s*$", re.I)
# A value that only describes a gap ("registered number on file", "shop name to be added (name pending)")
_GAP = re.compile(r"\b(?:pending\)|name pending|to be (?:added|shared|given|confirmed|provided|asked)|not (?:yet )?(?:said|"
                  r"shared|given|stated|provided|mentioned)|on file|tbd|to confirm)\b", re.I)


def placeholder(v) -> bool:
    """A slot value that says nothing ("not known", "unknown", "N/A", "to be shared", "on file")."""
    v = str(v or "")
    return bool(_PLACEHOLDER.match(v)) or v.lower().endswith(" not known") or bool(_GAP.search(v))


# The brain sometimes files a detail under its own name instead of the card's key ("service" for product,
# "since_when" for txn_date, "blocker" for reason): round 3 re-asked such details 9 times. Only a card key that is
# still missing is filled, from the first synonym that has a value.
SYNONYMS = {
    "product": ("service", "scheme", "id_type", "product_name"),
    "txn_date": ("since_when", "date", "request_date", "request_time", "when"),
    "request_time": ("since_when", "txn_date", "date", "request_date", "when"),
    "reason": ("blocker", "problem", "cause"),
    "txn_status": ("status",),
    "device_or_screen": ("device_type", "screen", "platform", "channel"),
    "ticket_id": ("ticket_ref", "ticket_no", "ticket_number"),
    "utr_or_ref": ("txn_id", "rrn", "reference"),
    "txn_id": ("utr_or_ref", "rrn", "reference"),
    "terminal_id": ("device_serial", "serial_no"),
    "device_serial": ("serial_no", "terminal_id"),
    "error_message": ("message", "error"),
    "commit_by": ("return_date", "by_when", "deadline"),
}


def remap(slots: dict, card: dict | None) -> dict:
    """Card keys filled from the brain's own names for them (see SYNONYMS); other keys are kept as they are."""
    if not card:
        return slots
    out = dict(slots)
    for d in cards.details(card):
        k = d["key"]
        if str(out.get(k) or "").strip():
            continue
        for alt in SYNONYMS.get(k, ()):
            v = str(out.get(alt) or "").strip()
            if v and not placeholder(v):
                out[k] = v
                break
    return out


# Details the app can confirm instead of asking from scratch when it knows who is calling
CONFIRM_ON_FILE = {
    "whatsapp_number": ("क्या आपका WhatsApp इसी नंबर पर है जिससे आप call कर रहे हैं?",
                        "Is your WhatsApp on the number you are calling from?"),
}


def plan(card: dict | None, slots: dict, control: dict) -> dict:
    """What the call does next: {"ask": detail} or {"end": end_step} or {"identify": True} (no card yet)."""
    if not card:
        return {"identify": True}
    if card.get("not_for_agent"):
        return {"end": "escalate", "why": f"Not handled by the agent: {card['not_for_agent']}"}
    nxt = cards.next_detail(card, slots, set(control.get("skipped") or []))
    if nxt and nxt["key"] in CONFIRM_ON_FILE and control.get("identified"):
        hi, en = CONFIRM_ON_FILE[nxt["key"]]
        nxt = {**nxt, "ask_hi": hi, "ask_en": en}
    if nxt:
        return {"ask": nxt}
    end = card.get("end_step") or "create_ticket"
    end = next((x["end"] for x in card.get("end_if") or [] if cards.holds(x["if"], slots)), end)
    if end == "resolved_by_agent" and card.get("status") != "REVIEWED" and not cards.guidance(card):
        # A DRAFT card has no reviewed facts to resolve with: the RM team answers (round 3: calls ended on an
        # acknowledgement with nothing resolved)
        return {"end": "create_ticket", "why_ticket": "no reviewed answer on this card"}
    return {"end": end}


def note_asked(control: dict, slots: dict, card: dict | None, asked_key: str | None) -> dict:
    """Before this turn's reply: a detail asked twice and still not given is skipped as unclear."""
    control = {**control, "asked": dict(control.get("asked") or {}), "skipped": list(control.get("skipped") or [])}
    if card and control.get("last_asked") and not str(slots.get(control["last_asked"]) or "").strip():
        k = control["last_asked"]
        if control["asked"].get(k, 0) >= MAX_ASKS and k not in control["skipped"]:
            control["skipped"].append(k)
            slots[k] = UNCLEAR
    if asked_key:
        control["asked"][asked_key] = control["asked"].get(asked_key, 0) + 1
    control["last_asked"] = asked_key
    return control


def allowed_numbers(*texts) -> set[str]:
    """Figures someone gave, also as spoken in thousands / lakhs ("86,000" -> 86 हज़ार)."""
    out = set()
    for t in texts:
        for m in _DIGITS.findall(str(t or "")):
            n = m.replace(",", "")
            out.add(n)
            if n.isdigit():
                v = int(n)
                for unit in (1000, 100000):
                    if v >= unit and v % (unit // 10) == 0:
                        out.add(f"{v / unit:g}")
    return out


def answered(card: dict | None, slots: dict) -> int:
    """How many of the card's details the caller has given."""
    return len(cards.known(card, slots)) if card else 0


def _missing(card: dict | None, slots: dict, skipped=()) -> list[dict]:
    """The card's REQUIRED details still unknown (round 3: questions about optional ones read as off-script to the
    judge and made calls longer)."""
    return [d for d in (cards.details(card) if card else []) if d["key"] not in skipped and cards.due(d, slots)
            and not str(slots.get(d["key"]) or "").strip()]


def repair(reply: str, step: dict, card: dict | None, slots: dict, allowed: set[str], skipped=()) -> tuple[str, list]:
    """Fix a reply in code, without asking the brain again: drop sentences that break a rule (promised time,
    password/OTP ask, figures nobody gave); at the end step drop questions; when asking, keep the first question
    about a detail the card still needs (any order) and drop the other questions. Returns (reply, what was dropped);
    the reply may come back without a question when none was acceptable."""
    keep, dropped = [], []
    missing = _missing(card, slots, skipped)
    known = {k for k, v in slots.items() if str(v or "").strip()}
    asked = False
    for sent in _SPLIT.split((reply or "").strip()):
        if not sent.strip():
            continue
        is_q = sent.strip().endswith(("?", "？")) or bool(_ASK_VERBS.search(sent))
        bad = [n for n in allowed_numbers(sent) if n not in allowed and len(n.replace(".", "")) >= 2]
        if _TIME_PROMISE.search(sent) or _SECRET_ASK.search(sent) or bad:
            dropped.append(("rule", sent))
            continue
        if is_q:
            ok = ("ask" in step and not asked and count_questions(sent, card) == 1 and not reasks(sent, card, known)
                  and (any(asks_about(sent, d) for d in missing) or not card))
            if not ok:
                dropped.append(("question", sent))
                continue
            asked = True
        keep.append(sent.strip())
    return " ".join(keep), dropped


def problems(reply: str, step: dict, card: dict | None, slots: dict, allowed: set[str]) -> list[str]:
    """Why a reply can't be spoken as it is (empty list = fine)."""
    out = []
    qs = questions(reply)
    if "end" in step:
        if qs:
            out.append(f"the end step is due ({step['end']}): close politely, ask nothing")
    elif "ask" in step:
        nq = count_questions(reply, card)
        if nq != 1:
            out.append(f"ask exactly one question (found {nq})")
        if qs and card:
            known = {k for k, v in slots.items() if str(v or "").strip()} - {step["ask"]["key"]}
            again = reasks(qs[0], card, known)
            if again:
                out.append(f"it asks again for '{again}', which is already known")
            missing = _missing(card, slots) or [step["ask"]]
            if not any(asks_about(q, d) for q in qs for d in missing):
                out.append(f"the question must be about '{step['ask']['label']}' (or another missing detail)")
    elif len(qs) > 1:
        out.append(f"ask exactly one question (found {len(qs)})")
    if _TIME_PROMISE.search(reply or ""):
        out.append("it promises a time; never promise when something will happen")
    if _SECRET_ASK.search(reply or ""):
        out.append("it asks for a password/OTP/PIN/Aadhaar number")
    invented = [n for n in allowed_numbers(reply) if n not in allowed and len(n.replace(".", "")) >= 2]
    if invented:
        out.append(f"it states figures nobody gave ({', '.join(invented[:3])})")
    return out


def fallback(step: dict, lang: str, ack: str) -> str:
    """The code's own reply when the brain's reply fails twice: an acknowledgement + the card's question."""
    if "ask" in step:
        q = step["ask"].get("ask_en" if lang == "en" else "ask_hi") or step["ask"].get("ask_hi") or step["ask"]["label"]
        return f"{ack} {q}".strip()
    return ack


def instructions(card: dict | None, slots: dict, control: dict, step: dict, lang: str) -> str:
    """What the brain is told about the use case this turn (goes into CALL STATE)."""
    if not card:
        return ("USE CASE: not identified yet. Pick the closest one from the USE CASES list as soon as the caller's "
                "words point to one (use_case = its id; you can change it later; off_tree if the topic is in no card "
                "at all). Only when there is no topic yet, ask one short question to understand the issue.")
    lines = [f"USE CASE: {card['id']} - {card.get('title')}" + (" (DRAFT card)" if card.get("status") != "REVIEWED" else "")]
    det = []
    for d in cards.details(card):
        v = str(slots.get(d["key"]) or "").strip()
        if d.get("only_if") and not v and not cards.due(d, slots):
            continue                                     # not needed for what is known so far
        det.append(f"  - {d['key']} ({d['label']}){' [required]' if d.get('required') else ''}: "
                   + (f"KNOWN = {v}" if v else "missing"))
    lines.append("DETAILS (in asking order; never ask a KNOWN one again):\n" + "\n".join(det))
    lines.append("SLOTS: record each detail under the key shown above (e.g. "
                 + ", ".join(d["key"] for d in cards.details(card)) + "), with the value the caller said. Never "
                 "store a description of a gap (\"to be shared\", \"pending\") as a value: leave it out.")
    if "ask" in step:
        d = step["ask"]
        again = (control.get("asked") or {}).get(d["key"], 0) >= 1
        lines.append(f"NEXT: if the caller's last message does not give it, ask ONLY this, in your own words"
                     f"{' (it was unclear: politely ask them to repeat it)' if again else ''}: "
                     f"\"{d.get('ask_en' if lang == 'en' else 'ask_hi') or d['label']}\". One question, nothing else. "
                     f"If their last message gives it, record it in slots and ask the next missing one instead.")
    else:
        note = card.get("end_note") or ""
        if step.get("why_ticket"):
            note = "The RM team will send the answer or steps; say so."
        lines.append(f"ALL REQUIRED DETAILS ARE IN. End step: {step['end']}. {note} "
                     f"Set action={step['end']}; reply = one or two short sentences, no question: briefly confirm what "
                     f"you noted in the caller's own terms; if the caller asked something you cannot answer (a time, "
                     f"a process, availability), say the RM team will answer that. Do not mention a ticket or its "
                     f"number and do not say when anything will happen: the system reads that out.")
    if card.get("outbound_purpose") and control.get("direction") != "inbound":
        lines.append("WE CALLED THEM: if the CSP is busy or asks to talk later, note it, thank them and set "
                     "action=end_call with an open item for the RM to call back; do not push.")
    if card.get("how"):
        lines.append(f"HOW: {card['how']}")
    if card.get("say"):
        lines.append("YOU MAY SAY, when it helps (one per reply at most, never as a question): " + " | ".join(card["say"]))
    if control.get("lookup_text"):
        lines.append(control["lookup_text"])
    g = cards.guidance(card)
    if g:
        lines.append("YOU MAY TELL THE CSP (reviewed facts only): " + " | ".join(g))
    if card.get("never_say"):
        lines.append("NEVER SAY: " + " | ".join(card["never_say"]))
    if card.get("handover"):
        lines.append("HAND OVER AT ONCE (action=escalate) IF: " + " | ".join(card["handover"]))
    return "\n".join(lines)
