"""Use-case cards as data. The agent loads whatever cards exist; nothing about a specific use case is in code.

- generated.json: one card per tree node (sub-case), made by finetune/build_cards.py from the node's real calls;
  DRAFT until a person reviews it, RETIRED when its node left the tree.
- reviewed.json: hand-reviewed cards (docs/USE_CASE_CARDS.md); each covers the nodes it lists and wins for them.
- slots.json: the shared detail keys.
- playbook.json: per card, what to say, what to look up (app/lookups.py) and which facts are approved.
- recognition.json: hand-kept, for telling cards apart (survives regenerating generated.json): per card, extra real
  CSP phrasings (TRAIN calls only) and a "not this card when..." line; per confusable pair, one short question that
  splits them. Merged into each card as card["recognition"].

Rules that follow from the card's status:
- A DRAFT card gives the agent its details and end step only; its `agent_does` guidance (facts to tell the CSP) is
  used only once the card is REVIEWED, so the agent never states an unreviewed fact.
- not_for_agent cards are still identified (so the call is understood) but the agent hands them to the RM.
"""
import json
import os
import pathlib
import re
import threading

DIR = pathlib.Path(__file__).parent
_lock = threading.Lock()
_cache: dict = {"mtime": None, "cards": {}, "node_to_card": {}}


def _mtime() -> tuple:
    return tuple((p.name, p.stat().st_mtime) for p in sorted(DIR.glob("*.json")))


def _load_file(name: str) -> dict:
    p = DIR / name
    if not p.exists():
        return {}
    return {k: v for k, v in json.loads(p.read_text(encoding="utf-8")).items() if not k.startswith("_")}


SAYS = DIR.parents[1] / "data" / "cards" / "recognition_says.json"


def scope() -> dict:
    """DEMO_SCOPE=1 (scripts/demo_start.sh): the agent handles only the cards of demo.json, with the tight playbooks written
    there; every other topic is noted for the RM. {} = off, the normal agent."""
    return _load_file("demo.json").get("cards") or {} if os.environ.get("DEMO_SCOPE") == "1" else {}


_NOT = re.compile(r"नहीं|नही|मुश्किल|बाकी|pending|\bno\b|\bnot\b|nahi|mushkil|baki", re.I)
_IS = re.compile(r"हाँ|हां|जी|yes|कर दिया|कर दी|कर लूँगा|कर लूंगा|कर लूँगी|हो जाएगा|हो जायेगा|हो गया|पूरे|पूरा|done|uploaded|complete|haan|ho jayega|kar diya", re.I)


def is_yes(v) -> bool:
    return bool(_IS.search(str(v or ""))) and not _NOT.search(str(v or ""))


def holds(cond: dict | None, slots: dict) -> bool:
    """{"uploaded": "no"}: every named detail is known and is yes / no / matches the pattern ("!pattern" = does not)."""
    for k, want in (cond or {}).items():
        v = str(slots.get(k) or "").strip()
        if not v:
            return False
        ok = is_yes(v) if want == "yes" else not is_yes(v) if want == "no" else \
            not re.search(want[1:], v, re.I) if want.startswith("!") else bool(re.search(want, v, re.I))
        if not ok:
            return False
    return True


def due(d: dict, slots: dict) -> bool:
    """A required detail that applies to what is known so far (its `only_if` / `unless`)."""
    if d.get("unless") and holds(d["unless"], slots):    # no serial number to ask for when there is no device
        return False
    return bool(d.get("required")) and holds(d.get("only_if"), slots) and \
        (not d.get("only_if2") or holds(d["only_if2"], slots))


def line_for(rows: list | None, slots: dict) -> str:
    """The first line whose `if` holds."""
    return next((r["hi"] for r in rows or [] if holds(r.get("if"), slots)), "")


def load() -> dict:
    """{card id: card}, reloaded when a cards file changes. Reviewed cards replace the generated cards of their nodes."""
    with _lock:
        m = (*_mtime(), os.environ.get("DEMO_SCOPE"))
        if _cache["mtime"] == m:
            return _cache["cards"]
        gen, rev = _load_file("generated.json"), _load_file("reviewed.json")
        cards, node_to_card = {}, {}
        for cid, c in gen.items():
            if c.get("status") == "RETIRED":
                continue
            cards[cid] = {**c, "id": cid, "nodes": [cid]}
            node_to_card[cid] = cid
        for cid, c in rev.items():
            nodes = c.get("nodes") or [cid]
            base = next((gen[n] for n in nodes if n in gen), {})
            cards[cid] = {**{k: base.get(k) for k in ("use_case", "use_case_label")}, **c, "id": cid, "status": "REVIEWED",
                          "not_for_agent": "", "calls": sum(gen.get(n, {}).get("calls") or 0 for n in nodes) or None,
                          "nodes": nodes}
            for n in nodes:
                cards.pop(n, None)
                node_to_card[n] = cid
        for cid, p in (_load_file("playbook.json").get("cards") or {}).items():
            if cid in cards:
                cards[cid].update({k: p.get(k) or [] for k in ("say", "look_up", "approved_facts")})
                cards[cid]["speak_first"] = p.get("speak_first") or ""
                if p.get("agent_handles"):
                    cards[cid].update(not_for_agent="", how=p.get("how") or "")
        rec = _load_file("recognition.json")
        try:                                             # real CSP words: private data, never in git; may be absent
            private = json.loads(SAYS.read_text(encoding="utf-8")).get("cards") or {}
        except OSError:
            private = {}
        for cid, r in (rec.get("cards") or {}).items():
            if cid in cards:
                cards[cid]["recognition"] = {**r, **(private.get(cid) or {}), "splits": []}
        for cid, r in private.items():
            if cid in cards and "recognition" not in cards[cid]:
                cards[cid]["recognition"] = {**r, "splits": []}
        for sp in rec.get("splits") or []:
            for cid in _split_cards(sp):
                if cid in cards:
                    cards[cid].setdefault("recognition", {"splits": []})["splits"].append(sp)
        for cid, c in scope().items():
            cards[cid] = {**cards.get(cid, {"id": cid, "nodes": [cid], "status": "REVIEWED"}), **c}
            if cid in private:
                cards[cid]["recognition"] = {**(cards[cid].get("recognition") or {}), **private[cid], "splits": []}
        _cache["open_ticket_first"] = rec.get("open_ticket_first")
        _cache.update(mtime=m, cards=cards, node_to_card=node_to_card)
        return cards


def get(card_id: str | None) -> dict | None:
    return load().get(card_id or "")


def for_node(node_id: str) -> str | None:
    load()
    return _cache["node_to_card"].get(node_id)


def details(card: dict) -> list[dict]:
    return card.get("details") or []


def known(card: dict, slots: dict) -> dict:
    """The card's details already known on this call (from anything the CSP said or the app knows)."""
    return {d["key"]: slots[d["key"]] for d in details(card) if str(slots.get(d["key"]) or "").strip()}


def next_detail(card: dict, slots: dict, skipped: set | None = None) -> dict | None:
    """The next REQUIRED detail not yet known (or skipped after an unclear answer); None = the end step is due."""
    skipped = skipped or set()
    for d in details(card):
        if due(d, slots) and d["key"] not in skipped and not str(slots.get(d["key"]) or "").strip():
            return d
    return None


def guidance(card: dict) -> list[str]:
    """Facts the agent may tell the CSP: from REVIEWED cards, or approved one by one in playbook.json."""
    return list(card.get("agent_does") or []) if card.get("status") == "REVIEWED" else list(card.get("approved_facts") or [])


_EX = {"mtime": None, "data": {}}
EXAMPLES = DIR.parents[1] / "data" / "cards" / "examples.json"


def examples(card: dict) -> list[dict]:
    """Real good RM exchanges for the card's nodes, from train calls only (data/cards/examples.json; may be absent)."""
    try:
        m = EXAMPLES.stat().st_mtime
    except OSError:
        return []
    if _EX["mtime"] != m:
        _EX.update(mtime=m, data=json.loads(EXAMPLES.read_text(encoding="utf-8")))
    out = []
    for n in card.get("nodes") or [card["id"]]:
        out += _EX["data"].get(n) or []
    return out[:3]


def for_purpose(purpose: str | None) -> str | None:
    """The card an outbound call starts with (a card's `outbound_purpose`), or None."""
    return next((cid for cid, c in load().items() if purpose and c.get("outbound_purpose") == purpose), None)


def readback() -> dict:
    return _load_file("readback.json")


def _split_cards(sp: dict) -> list[str]:
    """Every card a split question can lead to."""
    return [o["card"] for st in (sp.get("steps") or {}).values() for o in st["options"].values() if o.get("card")]


def menu() -> str:
    """Compact list for identifying the use case: id | title | typical CSP words | when it is NOT this card, then the
    split questions for cards that sound alike at first. Cards marked not_for_agent (RM-only, e.g. the bank reviewing
    the RM's own slab) are never a CSP's call, so they are left out."""
    only = scope()
    if only:
        rows = [f"- {cid}: {c['title']} | e.g. \"" + " / ".join((c.get("csp_says") or [])[:6] + ((c.get("recognition") or {}).get("says") or [])[:8]) + "\""
                for cid, c in load().items() if cid in only and not c.get("same_as")]
        return "\n".join(rows + ["", "THESE ARE THE ONLY USE CASES YOU HANDLE. Any other topic or question (wallet, withdrawal, AePS, commission, printer, "
                                 "loan, tax, anything): use_case=off_tree at once. Never answer it, not even when you know the answer: the system "
                                 "notes it for the RM."])
    rows, splits = [], {}
    for cid, c in sorted(load().items(), key=lambda x: (x[1].get("use_case") or "", x[0])):
        if c.get("not_for_agent"):
            continue
        r = c.get("recognition") or {}
        says = " / ".join(((c.get("csp_says") or [])[:2] + (r.get("says") or [])[:3]))
        rows.append(f"- {cid}: {c.get('title') or c.get('label')}" + (f" | e.g. \"{says}\"" if says else "")
                    + (f" | NOT this card when {r['not_when']}" if r.get("not_when") else ""))
        for sp in r.get("splits") or []:
            splits[sp["id"]] = sp
    otf = _cache.get("open_ticket_first")
    if otf:
        rows += ["", f"OPEN TICKET FIRST: if the CSP's recent tickets include one with status open or in_progress and "
                 f"their words could be about it (cards {', '.join(otf['cards'])}), before any other question ask "
                 f"\"{otf['ask_hi']}\" (with that ticket's category). Yes -> {otf['yes']}; no -> {otf['no']}."]
    if splits:
        rows += ["", "CARDS THAT SOUND ALIKE AT FIRST: ask a split question ONLY when the caller's words have not "
                 "decided it. Voice: one question, two options; ask step 1, then only the step its answer points to. "
                 "use_case stays 'unknown' until an answer names a card. Never ask a transaction ID or amount first."]
        for sid, sp in splits.items():
            rows.append(f"- {sid} (when {sp['when']}):")
            for k, st in sp["steps"].items():
                opts = "; ".join(f"{o['means']} -> " + (o["card"] if o.get("card") else f"step {o['next']}")
                                 for o in st["options"].values())
                rows.append(f"  step {k}: \"{st['ask_hi']}\" -> {opts}")
    return "\n".join(rows)
