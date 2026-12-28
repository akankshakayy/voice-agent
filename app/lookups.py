"""What the agent looks up during a call. A card names its lookups (app/cards/playbook.json, `look_up`).

The model never sees a figure or a status: it is told a token exists and may put the token in its reply; fill()
replaces the token with a sentence built here from the CSP's own record.
"""
import re

from . import cards, db

TOKEN = re.compile(r"\{\{\s*([A-Z_]+)\s*\}\}")


def _open_ticket(call, card):
    """The caller's open ticket for this same use case (a second one would be a duplicate)."""
    if not call.get("csp_id"):
        return None
    from . import agent
    ids = [card["id"], *(card.get("nodes") or [])]
    t = db.q(f"SELECT ticket_no FROM tickets WHERE csp_id=? AND status IN ('open','in_progress') AND category IN "
             f"({','.join('?' * len(ids))}) ORDER BY id DESC LIMIT 1", (call["csp_id"], *ids), one=True)
    return agent._ticket_status_reply(call, t["ticket_no"].split("-")[-1]) if t else None


def _slab_status(call, card):
    if not call.get("csp_id"):
        return None
    from .outbound import slab_sentence, slab_status
    from . import one_real
    if told := one_real.slab_line(db.q("SELECT * FROM csps WHERE id=?", (call["csp_id"],), one=True)):
        return told
    st = slab_status(call["csp_id"])
    return slab_sentence(st, call.get("lang")) if st else None


LOOKUPS = {"open_ticket": ("TICKET_STATUS", "the caller already has an open ticket on this topic: its number and status", _open_ticket),
           "slab_status": ("SLAB_STATUS", "this CSP's slab this month and what is still needed", _slab_status)}


def run(call: dict, card: dict | None) -> dict:
    """{token: sentence} for what was found."""
    out = {}
    for name in (card or {}).get("look_up") or []:
        token, _, fn = LOOKUPS[name]
        if s := fn(call, card):
            out[token] = s
    return out


def instructions(found: dict) -> str:
    if not found:
        return ""
    what = {t: d for t, d, _ in LOOKUPS.values()}
    return ("LOOKED UP FOR THIS CALLER (you cannot see the values): " +
            "; ".join(f"{{{{{t}}}}} = {what[t]}" for t in found) +
            ". When it answers the caller, write the token exactly like that as its own sentence, followed by a full "
            "stop; the app speaks the real sentence. Use each token once per call, never guess its content.")


def fill(reply: str, found: dict) -> str:
    """Tokens -> sentences; a token nothing was found for is dropped."""
    text = TOKEN.sub(lambda m: found.get(m.group(1), ""), reply or "")
    return re.sub(r"\s{2,}", " ", re.sub(r"(?<=[।.?!])\s*[।.](?=\s|$)", "", text)).strip()
