"""What the app itself says when the agent calls a CSP: the opening for each outbound purpose.

The LLM never states figures. For a slab target reminder the app computes the CSP's slab and the enrolments still
needed (the 3-of-4 rule in kb_import.slab_for / next_slab_gap) and speaks them; the agent then only asks for a
commitment and handles push-back.
"""
import calendar
import os
import re
from datetime import datetime, timedelta, timezone

from . import cards, db
from .kb_import import SCHEMES, next_slab_gap, slab_for

IST = timezone(timedelta(hours=5, minutes=30))
SCHEME_NAME = {"pmjdy": "PMJDY", "pmjjby": "PMJJBY", "pmsby": "PMSBY", "apy": "APY"}
DOCS = [("agreement", {"hi": "agreement", "en": "agreement"}),
        ("iibf", {"hi": "IIBF certificate", "en": "IIBF certificate"}),
        ("police", {"hi": "police verification", "en": "police verification"})]


def _slabs() -> list[dict]:
    from .synthetic import DEFAULT_SLABS
    return db.q("SELECT * FROM slabs ORDER BY rank") or DEFAULT_SLABS


def slab_status(csp_id: int, now: datetime | None = None) -> dict | None:
    """This month's counts, the slab reached, the next slab and the fewest extra enrolments that reach it."""
    now = now or datetime.now(IST)
    row = db.q("SELECT * FROM csp_monthly WHERE csp_id=? ORDER BY month DESC LIMIT 1", (csp_id,), one=True)
    if not row:
        return None
    counts = {k: int(row.get(k) or 0) for k in SCHEMES}
    slabs = _slabs()
    gap = next_slab_gap(counts, slabs)
    last_day = calendar.monthrange(now.year, now.month)[1]
    return {"month": row["month"], "counts": counts, "slab": slab_for(counts, slabs),
            "next_slab": gap["slab"] if gap else None, "needed": gap["needed"] if gap else {},
            "days_left": last_day - now.day}


def _list(parts: list[str], lang: str) -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + (" और " if lang != "en" else " and ") + parts[-1]


def slab_sentence(st: dict, lang: str = "hi") -> str:
    """The exact figures, spoken by the app (never by the LLM). Short: where they stand and what is still needed."""
    need = _list([f"{n} {SCHEME_NAME[k]}" for k, n in st["needed"].items()], lang)
    have = st["slab"] if st["slab"] != "No Slab" else None
    if lang == "en":
        s = f"You are at {have} this month. " if have else "No slab is reached yet this month. "
        if st["next_slab"]:
            s += f"For {st['next_slab']} you need {need} more, with {st['days_left']} days left."
        else:
            s += "That is the top slab. Well done."
        return s
    s = f"इस महीने आपका {have} बना है। " if have else "इस महीने अभी कोई slab नहीं बना है। "
    if st["next_slab"]:
        s += f"{st['next_slab']} के लिए {need} और चाहिए, {st['days_left']} दिन बचे हैं।"
    else:
        s += "यह सबसे ऊपर वाला slab है, बहुत बढ़िया।"
    return s


def pending_document(csp_id: int, lang: str = "hi") -> str | None:
    """The document still pending, from the CSP's open onboarding tickets. DEMO_DOCUMENT names it for a test CSP."""
    if (doc := os.environ.get("DEMO_DOCUMENT")) and db.q("SELECT 1 FROM csps WHERE id=? AND source='synthetic'", (csp_id,)):
        return doc
    for t in db.q("SELECT summary, details_json FROM tickets WHERE csp_id=? AND status IN ('open','in_progress') "
                  "ORDER BY id DESC", (csp_id,)):
        text = f"{t['summary']} {t['details_json']}".lower()
        for key, name in DOCS:
            if key in text:
                return name["en" if lang == "en" else "hi"]
    return None


def opening(purpose: str, csp: dict | None, lang: str) -> str:
    """The line after the greeting for an outbound call, or '' to let the greeting's own question stand."""
    if not csp:
        return ""
    en = lang == "en"
    if purpose == "slab_target":
        from . import one_real
        if not en and (told := one_real.slab_line(csp)):
            return f"मैं इस महीने के slab के बारे में call कर रही हूँ। {told} क्या आप इस महीने बाकी enrolment पूरे कर पाएँगे?"
        st = slab_status(csp["id"])
        if not st:
            return ("I am calling about this month's slab. " if en else "मैं इस महीने के slab के बारे में call कर रही हूँ। ")
        # One question only: a two-part "how many and by when" confused CSPs in the 15 Dec blind review
        ask = (" Can you complete these this month?" if en
               else " क्या आप इस महीने बाकी enrolment पूरे कर पाएँगे?") if st["next_slab"] else ""
        return ("मैं इस महीने के slab के बारे में call कर रही हूँ। " if cards.scope() and not en else "") + slab_sentence(st, lang) + ask
    if purpose == "slab_simple":
        now = datetime.now(IST)
        left = calendar.monthrange(now.year, now.month)[1] - now.day
        if en:
            return f"I am calling about this month's slab, {left} days are left. Will you complete the slab this month?"
        return f"मैं इस महीने के slab के बारे में call कर रही हूँ, {left} दिन बचे हैं। क्या आप इस महीने slab पूरा कर लेंगे?"
    if purpose == "pending_documents":
        doc = pending_document(csp["id"], lang)
        if doc and not en and cards.scope():
            return f"मैं आपके {doc} के बारे में call कर रही हूँ, यह अभी pending दिख रहा है। क्या आपने इसे upload कर दिया है?"
        if en:
            return (f"I am calling about your {doc}, which is still pending. When will you be able to send it?" if doc
                    else "I am calling about a pending onboarding document. Which document is still pending with you?")
        return (f"मैं आपके {doc} के बारे में call कर रही हूँ, जो अभी pending है। आप इसे कब तक भेज पाएँगे?" if doc
                else "मैं आपके pending document के बारे में call कर रही हूँ। आपका कौन सा document अभी pending है?")
    if purpose == "follow_up":
        t = db.q("SELECT ticket_no, summary FROM tickets WHERE csp_id=? AND status IN ('open','in_progress') "
                 "ORDER BY id DESC LIMIT 1", (csp["id"],), one=True)
        if t:
            no = " ".join(t["ticket_no"].split("-")[-1])
            return (f"I am following up on your request, ticket number {no}. Is it resolved for you now?" if en
                    else f"मैं आपकी request, ticket number {no}, के बारे में follow-up कर रही हूँ। क्या अब आपका काम हो गया है?")
    return ""


def figures_in(text: str) -> bool:
    return bool(re.search(r"\d", text or ""))
