"""Call notes, written once when a call ends: summary, what was discussed, what was decided, open items and next
steps (owner and timing when said). One LLM call on the call's own brain; with Rules (or if the LLM fails) the
notes are put together from what the agent recorded during the call, so a call always has notes.

Sharing: as WhatsApp-ready text, as a Word document, or as an email to the CSP's RM (a link to the call page only:
emails never carry CSP data, see app/mailer.py).
"""
import io
import json
import logging
import os
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone

from . import db, mailer
from .taxonomy import CATEGORIES, SLOT_LABELS, label

log = logging.getLogger("eko.notes")


def audio_dir() -> str:
    """Where whole-call recordings live (console uploads and phone calls), next to the database."""
    d = os.path.join(os.path.dirname(os.path.abspath(db.DB_PATH)), "call_recordings")
    os.makedirs(d, exist_ok=True)
    return d
IST = timezone(timedelta(hours=5, minutes=30))

NOTES_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "2-3 sentences: who called whom, about what, and the result"},
        "discussed": {"type": "array", "items": {"type": "string"}, "description": "What was discussed, 2-5 points"},
        "decided": {"type": "array", "items": {"type": "string"}, "description": "What was decided or agreed"},
        "open_items": {"type": "array", "items": {"type": "object", "properties": {
            "item": {"type": "string"}, "owner": {"type": "string"}, "due": {"type": "string"}},
            "required": ["item", "owner"]}},
        "next_steps": {"type": "array", "items": {"type": "object", "properties": {
            "step": {"type": "string"}, "owner": {"type": "string"}, "when": {"type": "string"}},
            "required": ["step", "owner"]}},
    },
    "required": ["summary", "discussed", "decided", "open_items", "next_steps"],
}

SYSTEM = """You write call notes for an Eko Relationship Manager (RM) after a phone call between Eko Sahayak (an AI
assistant calling or answering on the RM's behalf) and a CSP (a shopkeeper offering Eko services).
Write in plain English, short and factual, only from the transcript and the call record given. Never invent amounts,
dates, IDs or promises. `owner` is CSP, RM or Eko. Put timing in `due`/`when` only if it was said; else leave it
empty. Open items are things still pending after the call; next steps are who does what next."""


def _call_record(call_id: int) -> tuple[dict, list[dict]]:
    from .agent import public_call
    c = public_call(call_id)
    turns = db.q("SELECT role, text FROM turns WHERE call_id=? ORDER BY id", (call_id,))
    return c, turns


def _input(c: dict, turns: list[dict]) -> str:
    lines = "\n".join(f"{'Agent' if t['role'] == 'agent' else 'CSP'}: {t['text']}" for t in turns)
    rec = {"direction": c["direction"], "purpose": c["purpose"], "issue": label(c.get("intent")),
           "details": c.get("slots"), "outcome": c.get("outcome"), "ticket": c.get("ticket_no"),
           "escalation_reason": c.get("escalation_reason"), "open_items_noted_live": c.get("open_items")}
    return f"CALL RECORD: {json.dumps(rec, ensure_ascii=False)}\n\nTRANSCRIPT:\n{lines}"


def _from_record(c: dict) -> dict:
    """Notes without an LLM: from what the agent recorded during the call."""
    who = c.get("csp_name") or "an unidentified caller"
    issue = label(c.get("intent")) if c.get("intent") not in (None, "unknown") else "no clear issue"
    way = "Sahayak called" if c["direction"] == "outbound" else "called Sahayak"
    summary = (f"{who} {way} ({issue})." if c["direction"] != "outbound" else f"Sahayak called {who} ({issue}).")
    out = {"summary": summary + f" Outcome: {(c.get('outcome') or 'ended').replace('_', ' ')}.",
           "discussed": [f"{SLOT_LABELS.get(k, k)}: {v}" for k, v in (c.get("slots") or {}).items()],
           "decided": [], "open_items": list(c.get("open_items") or []), "next_steps": []}
    if c.get("ticket_no"):
        out["decided"].append(f"Ticket {c['ticket_no']} raised for the RM team")
        out["next_steps"].append({"step": f"Check ticket {c['ticket_no']} and update the CSP", "owner": "RM",
                                  "when": f"within {CATEGORIES.get(c.get('intent'), {}).get('sla_hours', 24)} h"})
    if c.get("escalation_reason"):
        out["decided"].append(f"Handed to the RM: {c['escalation_reason']}")
    return out


def _claude_cli(user: str) -> dict:
    from .llm_engine import CLI_MODEL, _CLI_CWD, _CLI_LEAN, _cli_env
    os.makedirs(_CLI_CWD, exist_ok=True)
    cmd = ["claude", "-p", "--model", os.environ.get("NOTES_CLI_MODEL", CLI_MODEL), "--system-prompt", SYSTEM,
           *_CLI_LEAN, "--output-format", "json", "--json-schema", json.dumps(NOTES_SCHEMA)]
    r = subprocess.run(cmd, input=user, capture_output=True, text=True, timeout=90, env=_cli_env(), cwd=_CLI_CWD)
    if r.returncode != 0:
        raise RuntimeError(f"claude CLI error: {r.stderr[:200]}")
    res = json.loads(r.stdout)
    return res.get("structured_output") or json.loads(res.get("result") or "{}")


def _groq(user: str) -> tuple[dict, str]:
    from openai import OpenAI
    from .llm_engine import AGENT_GROQ_MODEL, REASONING
    client = OpenAI(api_key=os.environ["GROQ_API_KEY"], base_url="https://api.groq.com/openai/v1", timeout=60,
                    max_retries=0)
    last = None
    for model in [m.strip() for m in AGENT_GROQ_MODEL.split(",") if m.strip()]:
        try:
            kw = {"reasoning_effort": REASONING[model]} if model in REASONING else {}
            resp = client.chat.completions.create(
                model=model, max_tokens=1500, temperature=0.2,
                messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
                tools=[{"type": "function", "function": {"name": "call_notes", "description": "The call notes",
                                                         "parameters": NOTES_SCHEMA}}],
                tool_choice={"type": "function", "function": {"name": "call_notes"}}, **kw)
            return json.loads(resp.choices[0].message.tool_calls[0].function.arguments), model
        except Exception as e:   # rate limit or a tool slip: the next model
            last = e
    raise RuntimeError(f"Groq notes failed: {last}")


def generate(call_id: int) -> dict:
    """Write and save the call's notes (blocking). Used in a background thread at call end."""
    c, turns = _call_record(call_id)
    brain = c.get("engine") or "rules"
    prov = brain.split(":", 1)[0]
    t0 = time.perf_counter()
    notes, model, error = None, "rules-v1", None
    if len(turns) > 1 and prov in ("claude-code", "groq") and os.environ.get("CALL_NOTES_LLM", "1") != "0":
        try:
            if prov == "claude-code":
                from .llm_engine import CLI_MODEL
                notes, model = _claude_cli(_input(c, turns)), os.environ.get("NOTES_CLI_MODEL", CLI_MODEL)
            else:
                notes, model = _groq(_input(c, turns))
        except Exception as e:
            error = f"{type(e).__name__}: {str(e)[:200]}"
            log.warning("Call notes for call %d fell back to the call record: %s", call_id, error)
    if not notes:
        notes = _from_record(c)
    notes = {k: notes.get(k) or ([] if k != "summary" else "") for k in NOTES_SCHEMA["properties"]}
    notes.update(model=model, brain=brain, error=error, generated_at=time.time(),
                 ms=round((time.perf_counter() - t0) * 1000))
    db.update("calls", call_id, notes_json=notes)
    return notes


def generate_later(call_id: int):
    def run():
        try:
            generate(call_id)
        except Exception:
            log.exception("Call notes failed for call %d", call_id)
    threading.Thread(target=run, daemon=True, name=f"notes-{call_id}").start()


# ---------------------------------------------------------------- sharing
def _when(ts) -> str:
    return datetime.fromtimestamp(ts or time.time(), IST).strftime("%d %b %Y, %I:%M %p")


def as_text(call_id: int) -> str:
    """WhatsApp-ready: *bold* headings, simple bullets, no tables."""
    c, _ = _call_record(call_id)
    n = c.get("notes") or {}
    head = (f"*Call notes: {c.get('csp_name') or 'Unknown caller'}*"
            + (f" ({c['csp_code']})" if c.get("csp_code") else "")
            + f"\n{_when(c.get('started_at'))} · {'Outbound' if c['direction'] == 'outbound' else 'Inbound'}"
            + f" · {(c.get('purpose') or '').replace('_', ' ')}")
    parts = [head, f"\n*Summary*\n{n.get('summary', '')}"]

    def block(title, rows):
        if rows:
            parts.append(f"\n*{title}*\n" + "\n".join(f"• {r}" for r in rows))
    block("Discussed", n.get("discussed"))
    block("Decided", n.get("decided"))
    by = lambda d: (", " + d if d.lower().startswith(("within", "by ")) else ", by " + d) if d else ""
    block("Open items", [f"{o['item']} ({o.get('owner', '')}{by(o.get('due') or '')})"
                         for o in n.get("open_items") or []])
    block("Next steps", [f"{s['step']} ({s.get('owner', '')}{', ' + s['when'] if s.get('when') else ''})"
                         for s in n.get("next_steps") or []])
    if c.get("ticket_no"):
        parts.append(f"\nTicket: {c['ticket_no']}")
    if c.get("has_recording"):
        parts.append("Recording: saved with the call in Sahayak")
    return "\n".join(parts)


def as_word(call_id: int) -> tuple[bytes, str, str]:
    """(content, file extension, media type): a real .docx where python-docx is installed (the laptop), else a
    Word-readable .doc (HTML), so the server needs no extra package."""
    try:
        return as_docx(call_id), "docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    except ImportError:
        return as_word_html(call_id).encode("utf-8"), "doc", "application/msword"


def as_word_html(call_id: int) -> str:
    from html import escape as e
    c, _ = _call_record(call_id)
    n = c.get("notes") or {}

    def ul(rows):
        return "<ul>" + "".join(f"<li>{e(str(r))}</li>" for r in rows) + "</ul>" if rows else "<p>None</p>"

    def table(rows, cols):
        if not rows:
            return "<p>None</p>"
        return ("<table border='1' cellpadding='4' style='border-collapse:collapse'><tr><th>What</th><th>Owner</th>"
                "<th>When</th></tr>" + "".join("<tr>" + "".join(f"<td>{e(str(r.get(k) or ''))}</td>" for k in cols)
                                               + "</tr>" for r in rows) + "</table>")
    return (f"<html><head><meta charset='utf-8'><title>Call notes</title></head><body style='font-family:Calibri'>"
            f"<h1>Call notes: {e(c.get('csp_name') or 'Unknown caller')} {e(c.get('csp_code') or '')}</h1>"
            f"<p>{e(_when(c.get('started_at')))} · {e(c['direction'])} · {e((c.get('purpose') or '').replace('_', ' '))}"
            f" · RM {e(c.get('rm_name') or '-')} · call #{c['id']}</p><h2>Summary</h2><p>{e(n.get('summary', ''))}</p>"
            f"<h2>Discussed</h2>{ul(n.get('discussed'))}<h2>Decided</h2>{ul(n.get('decided'))}"
            f"<h2>Open items</h2>{table(n.get('open_items'), ('item', 'owner', 'due'))}"
            f"<h2>Next steps</h2>{table(n.get('next_steps'), ('step', 'owner', 'when'))}"
            + (f"<p>Ticket: {e(c['ticket_no'])}</p>" if c.get("ticket_no") else "") + "</body></html>")


def as_docx(call_id: int) -> bytes:
    from docx import Document
    c, _ = _call_record(call_id)
    n = c.get("notes") or {}
    d = Document()
    d.add_heading(f"Call notes: {c.get('csp_name') or 'Unknown caller'}"
                  + (f" ({c['csp_code']})" if c.get("csp_code") else ""), level=1)
    d.add_paragraph(f"{_when(c.get('started_at'))} · {'Outbound' if c['direction'] == 'outbound' else 'Inbound'} · "
                    f"{(c.get('purpose') or '').replace('_', ' ')} · RM {c.get('rm_name') or '-'} · call #{c['id']}")
    d.add_heading("Summary", level=2)
    d.add_paragraph(n.get("summary", ""))
    for title, rows in (("Discussed", n.get("discussed")), ("Decided", n.get("decided"))):
        if rows:
            d.add_heading(title, level=2)
            for r in rows:
                d.add_paragraph(r, style="List Bullet")
    for title, rows, cols in (("Open items", n.get("open_items"), ("item", "owner", "due")),
                              ("Next steps", n.get("next_steps"), ("step", "owner", "when"))):
        if rows:
            d.add_heading(title, level=2)
            t = d.add_table(rows=1, cols=3)
            t.style = "Light Grid Accent 1"
            for i, h in enumerate(("What", "Owner", "When")):
                t.rows[0].cells[i].text = h
            for r in rows:
                cells = t.add_row().cells
                for i, k in enumerate(cols):
                    cells[i].text = str(r.get(k) or "")
    if c.get("ticket_no"):
        d.add_paragraph(f"Ticket: {c['ticket_no']}")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def email_rm(call_id: int) -> dict:
    """Tell the CSP's RM the notes are ready: a link to the call page (no CSP data in the email itself)."""
    c, _ = _call_record(call_id)
    rm = db.q("SELECT name, email FROM rms WHERE id=?", (c.get("rm_id"),), one=True) if c.get("rm_id") else None
    if not rm or not rm.get("email"):
        return {"sent": False, "reason": "This CSP's RM has no email address in Sahayak"}
    if not mailer.configured():
        return {"sent": False, "reason": "Email is not set up on this server (SMTP_HOST, SMTP_FROM, APP_BASE_URL)"}
    text = (f"Hello {rm['name'].split()[0]},\n\nSahayak has written the notes for call #{c['id']} "
            f"({_when(c.get('started_at'))}). Open them, with the recording, here:\n"
            f"{mailer.base_url()}/ops?call={c['id']}\n\nEko Sahayak")
    ok = mailer.send(rm["email"], f"Call notes ready: call #{c['id']}", text)
    return {"sent": ok, "to": rm["email"]}
