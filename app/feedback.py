"""Feedback on any agent's output, in one table (docs/ASSISTANT_FEEDBACK_LEARNING.md section 2): thumbs up/down and
"what was wrong" from the buttons, or said in plain words to the Sahayak assistant. Each row is linked to the item,
the agent that wrote it and that agent's version, so the learning agent (Phase 5) can turn it into proposals."""
import json
import re
import time

from . import db

ITEM_TYPES = {"agent_reply": "voice_agent", "call_notes": "voice_agent", "ticket": "voice_agent",
              "recording_summary": "recording_analyst", "recording_report": "recording_analyst",
              "use_case_label": "recording_analyst", "assistant_answer": "assistant"}
REASONS = {"wrong_use_case": "Wrong use case", "wrong_fact": "Says something that didn't happen",
           "missing_detail": "Missed a detail", "wrong_ending": "Wrong next step / ending",
           "language_tone": "Language or tone", "too_long": "Too long", "not_grounded": "No source / guessed",
           "did_not_do_it": "Didn't do what I asked", "other": "Other"}


class FeedbackError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def _version(agent: str) -> str:
    try:
        from harness.versions import version
        return version(agent)
    except Exception:  # noqa: BLE001
        return "unknown"


def resolve(item_type: str, item_id, user: dict) -> dict:
    """Which call/recording/ticket the item is, who wrote it, and whether this person may see it (RMs: own only)."""
    if item_type not in ITEM_TYPES:
        raise FeedbackError(400, f"unknown item type {item_type}")
    s = str(item_id).strip()
    nums = [int(x) for x in re.findall(r"\d+", s)]
    if not nums:
        raise FeedbackError(400, "which item? give its number")
    out = {"agent_id": ITEM_TYPES[item_type], "model": None, "call_id": None, "recording_id": None, "ticket_id": None}
    rm = user.get("rm_id") if user.get("role") == "rm" else None
    if item_type in ("agent_reply", "call_notes"):
        c = db.q("SELECT id, rm_id FROM calls WHERE id=?", (nums[0],), one=True)
        if not c or (user.get("role") == "rm" and c["rm_id"] != rm):
            raise FeedbackError(404, "call not found")
        out["call_id"] = c["id"]
        if item_type == "agent_reply":
            turn = nums[1] if len(nums) > 1 else None
            out["ref"] = f"call:{c['id']}:turn:{turn}" if turn is not None else f"call:{c['id']}:reply"
            tr = db.q("SELECT engine, prompt_version FROM traces WHERE call_id=? ORDER BY id LIMIT 1 OFFSET ?",
                      (c["id"], max(0, (turn or 1) - 1)), one=True) if turn else None
            if tr:
                out["model"], out["agent_version"] = tr.get("engine"), tr.get("prompt_version")
        else:
            out["ref"] = f"call:{c['id']}:notes"
    elif item_type == "ticket":
        t = db.q("SELECT id, rm_id, call_id FROM tickets WHERE id=?", (nums[0],), one=True)
        if not t or (user.get("role") == "rm" and t["rm_id"] != rm):
            raise FeedbackError(404, "ticket not found")
        out.update(ticket_id=t["id"], call_id=t["call_id"], ref=f"ticket:{t['id']}")
    elif item_type == "assistant_answer":
        m = db.q("SELECT id, user_id, model, version FROM assistant_messages WHERE id=? AND who='assistant'",
                 (nums[0],), one=True)
        if not m or m["user_id"] != user.get("id"):
            raise FeedbackError(404, "answer not found")
        out.update(model=m["model"], agent_version=m["version"], ref=f"assistant:{m['id']}")
    else:
        r = db.q("SELECT id, rm_id, model FROM recordings WHERE id=?", (nums[0],), one=True)
        if not r or (user.get("role") == "rm" and r["rm_id"] != rm):
            raise FeedbackError(404, "recording not found")
        part = {"recording_summary": "summary", "recording_report": "report", "use_case_label": "use_case"}[item_type]
        out.update(recording_id=r["id"], model=r["model"], ref=f"recording:{r['id']}:{part}")
    out.setdefault("agent_version", _version(out["agent_id"]))
    return out


def give(user: dict, item_type: str, item_id, rating=None, reasons=None, comment=None, correct_value=None,
         source: str = "button") -> dict:
    if user.get("role") not in ("admin", "ops", "rm"):
        raise FeedbackError(403, "You don't have access to this")
    if rating not in (None, 1, -1):
        raise FeedbackError(400, "rating is 1, -1 or empty")
    reasons = [r for r in (reasons or []) if r in REASONS]
    if rating is None and not reasons and not (comment or "").strip() and not (correct_value or "").strip():
        raise FeedbackError(400, "nothing to save")
    it = resolve(item_type, item_id, user)
    now = time.time()
    row = dict(ts=now, user_id=user.get("id"), user_name=user.get("name") or user.get("email"), role=user.get("role"),
               item_type=item_type, item_ref=it["ref"], call_id=it["call_id"], recording_id=it["recording_id"],
               ticket_id=it["ticket_id"], agent_id=it["agent_id"], agent_version=it.get("agent_version"),
               model=it.get("model"), rating=rating, reasons=json.dumps(reasons), comment=(comment or "")[:2000],
               correct_value=(correct_value or "")[:500], source=source)
    old = db.q("SELECT id FROM feedback WHERE user_id=? AND item_ref=?", (row["user_id"], row["item_ref"]), one=True)
    if old:
        db.update("feedback", old["id"], **{k: v for k, v in row.items() if k != "ts"}, updated_at=now, status="new")
        fid = old["id"]
    else:
        cols = ",".join(row)
        fid = db.x(f"INSERT INTO feedback({cols}) VALUES({','.join('?' * len(row))})", tuple(row.values()))
    return get(fid)


def get(fid: int) -> dict:
    r = db.q("SELECT * FROM feedback WHERE id=?", (fid,), one=True)
    if r:
        r["reasons"] = json.loads(r["reasons"] or "[]")
    return r


def mine(user: dict, refs: list[str]) -> dict:
    """This person's feedback on these items (so the buttons show what they already said)."""
    if not refs:
        return {}
    rows = db.q(f"SELECT * FROM feedback WHERE user_id=? AND item_ref IN ({','.join('?' * len(refs))})",
                (user.get("id"), *refs))
    return {r["item_ref"]: {"rating": r["rating"], "reasons": json.loads(r["reasons"] or "[]"),
                            "comment": r["comment"]} for r in rows}


def from_assistant(user: dict, args: dict) -> dict:
    """Feedback said in plain words to the assistant: saved as said, then shown back."""
    try:
        r = give(user, args.get("item_type"), args.get("item_id"), args.get("rating"), args.get("reasons"),
                 args.get("comment"), args.get("correct_value"), source="assistant_chat")
        return {"saved": True, "feedback_id": r["id"], "item": r["item_ref"], "rating": r["rating"],
                "reasons": r["reasons"], "comment": r["comment"]}
    except FeedbackError as e:
        return {"saved": False, "why": str(e)}


def summary(days: float = 30) -> dict:
    since = time.time() - days * 86400
    rows = db.q("SELECT agent_id, agent_version, item_type, rating, reasons FROM feedback WHERE ts>=?", (since,))
    by = {}
    for r in rows:
        k = (r["agent_id"], r["agent_version"] or "?")
        b = by.setdefault(k, {"agent": k[0], "version": k[1], "up": 0, "down": 0, "comments": 0, "reasons": {},
                              "items": {}})
        b["up" if r["rating"] == 1 else "down" if r["rating"] == -1 else "comments"] += 1
        b["items"][r["item_type"]] = b["items"].get(r["item_type"], 0) + 1
        for x in json.loads(r["reasons"] or "[]"):
            b["reasons"][x] = b["reasons"].get(x, 0) + 1
    return {"days": days, "total": len(rows), "by_agent_version": sorted(by.values(), key=lambda b: -(b["down"])),
            "reason_labels": REASONS}


def attach_assistant(rows: list[dict]) -> list[dict]:
    """For ADMINS' feedback on an assistant answer only (the learning agent learns from admins only, 21 Dec): the
    question, the answer, its citations and the page, under row['assistant']. Other rows are left as they are."""
    for r in rows:
        if r.get("role") != "admin" or r.get("item_type") != "assistant_answer":
            continue
        m = re.fullmatch(r"assistant:(\d+)", str(r.get("item_ref") or ""))
        a = db.q("SELECT id, conversation, user_id, page, text, citations_json FROM assistant_messages WHERE id=? "
                 "AND who='assistant'", (int(m.group(1)),), one=True) if m else None
        if not a:
            continue
        q = db.q("SELECT text FROM assistant_messages WHERE conversation=? AND user_id IS ? AND who='user' AND id<? "
                 "ORDER BY id DESC LIMIT 1", (a["conversation"], a["user_id"], a["id"]), one=True)
        try:
            cites = json.loads(a["citations_json"] or "[]")
        except ValueError:
            cites = []
        r["assistant"] = {"message_id": a["id"], "page": a["page"], "question": (q or {}).get("text") or "",
                          "answer": a["text"] or "", "citations": cites}
    return rows


def recent(limit: int = 100, rating: int | None = None, agent: str | None = None, context: bool = False) -> list[dict]:
    sql, args = "SELECT * FROM feedback WHERE 1=1", []
    if rating in (1, -1):
        sql += " AND rating=?"
        args.append(rating)
    if agent:
        sql += " AND agent_id=?"
        args.append(agent)
    rows = db.q(sql + " ORDER BY COALESCE(updated_at, ts) DESC LIMIT ?", (*args, limit))
    for r in rows:
        r["reasons"] = json.loads(r["reasons"] or "[]")
    return attach_assistant(rows) if context else rows
