"""One real CSP the owner has cleared for one kind of call, on one day. Every other real CSP stays blocked.

ONE_REAL_CSP=<file> names a private JSON file (never in git):
  {"csp_code", "name", "rm", "only_on": "YYYY-MM-DD", "purpose": "slab_target",
   "slab": {"last_month": "No Slab", "next": "Slab-2", "done": ["apy", "pmjdy"], "needed": {"pmjjby": 6}}}
The slab figures are the ones the owner gave; the app says exactly these and works nothing out itself.

    ONE_REAL_CSP=data/one_real_csp.json python -m app.one_real        puts the CSP in this laptop's list (no phone number)
"""
import calendar
import json
import os
from datetime import datetime, timedelta, timezone

from . import db

IST = timezone(timedelta(hours=5, minutes=30))


def cleared() -> dict | None:
    """The cleared CSP, today only."""
    path = os.environ.get("ONE_REAL_CSP")
    if not path or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    return d if d.get("only_on") == datetime.now(IST).strftime("%Y-%m-%d") else None


def is_cleared(csp: dict | None) -> bool:
    d = cleared()
    return bool(d and csp and csp.get("source") == "kb" and csp.get("csp_code") == d["csp_code"])


def may_call(csp: dict | None, direction: str, purpose: str) -> bool:
    return is_cleared(csp) and direction == "outbound" and purpose == cleared()["purpose"]


def slab_line(csp: dict | None) -> str:
    """The figures the owner gave, in Hindi; '' for everyone else."""
    if not is_cleared(csp):
        return ""
    from .outbound import SCHEME_NAME, _list
    s, now = cleared()["slab"], datetime.now(IST)
    left = calendar.monthrange(now.year, now.month)[1] - now.day
    out = "पिछले महीने आपका slab नहीं बन पाया था, लेकिन इस महीने आप " + f"{s['next']} के बहुत करीब हैं। " if s.get("last_month") == "No Slab" else ""
    if s.get("done"):
        out += f"{_list([SCHEME_NAME[k] for k in s['done']], 'hi')} आपके पूरे हो चुके हैं। "
    need = _list([f"{n} {SCHEME_NAME[k]}" for k, n in s["needed"].items()], "hi")
    return out + f"{s['next']} के लिए सिर्फ़ {need} और चाहिए, {left} दिन बचे हैं।"


def add():
    d = cleared()
    if not d:
        raise SystemExit("Nobody is cleared for today (ONE_REAL_CSP).")
    rm = db.q("SELECT id FROM rms WHERE source='kb' AND name=?", (d["rm"],), one=True)
    rm_id = rm["id"] if rm else db.x("INSERT INTO rms(name,source) VALUES(?,'kb')", (d["rm"],))
    if not db.q("SELECT 1 FROM csps WHERE csp_code=?", (d["csp_code"],), one=True):
        db.x("INSERT INTO csps(csp_code,name,rm_id,active,source) VALUES(?,?,?,1,'kb')", (d["csp_code"], d["name"], rm_id))
    print("In the list. RM id", rm_id)


if __name__ == "__main__":
    add()
