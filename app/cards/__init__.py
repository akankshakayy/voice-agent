"""Use-case cards as data. The agent loads whatever cards exist; nothing about a specific use case is in code.

- generated.json: one card per tree node (sub-case), made by finetune/build_cards.py from the node's real calls;
  DRAFT until a person reviews it, RETIRED when its node left the tree.
- reviewed.json: hand-reviewed cards (docs/USE_CASE_CARDS.md); each covers the nodes it lists and wins for them.
- slots.json: the shared detail keys.
- recognition.json: hand-kept, for telling cards apart (survives regenerating generated.json): per card, extra real
  CSP phrasings (TRAIN calls only) and a "not this card when..." line; per confusable pair, one short question that
  splits them. Merged into each card as card["recognition"].

Rules that follow from the card's status:
- A DRAFT card gives the agent its details and end step only; its `agent_does` guidance (facts to tell the CSP) is
  used only once the card is REVIEWED, so the agent never states an unreviewed fact.
- not_for_agent cards are still identified (so the call is understood) but the agent hands them to the RM.
"""
import json
import pathlib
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


def load() -> dict:
    """{card id: card}, reloaded when a cards file changes. Reviewed cards replace the generated cards of their nodes."""
    with _lock:
        m = _mtime()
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
        rec = _load_file("recognition.json")
        for cid, r in (rec.get("cards") or {}).items():
            if cid in cards:
                cards[cid]["recognition"] = {**r, "splits": []}
        for sp in rec.get("splits") or []:
            for cid in sp.get("cards") or []:
                if cid in cards:
                    cards[cid].setdefault("recognition", {"splits": []})["splits"].append(sp)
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
        if d.get("required") and d["key"] not in skipped and not str(slots.get(d["key"]) or "").strip():
            return d
    return None


def guidance(card: dict) -> list[str]:
    """Facts the agent may tell the CSP: only from REVIEWED cards."""
    return list(card.get("agent_does") or []) if card.get("status") == "REVIEWED" else []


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


def menu() -> str:
    """Compact list for identifying the use case: id | title | typical CSP words | when it is NOT this card, then the
    split questions for cards that sound alike at first. Cards marked not_for_agent (RM-only, e.g. the bank reviewing
    the RM's own slab) are never a CSP's call, so they are left out."""
    rows, splits = [], {}
    for cid, c in sorted(load().items(), key=lambda x: (x[1].get("use_case") or "", x[0])):
        if c.get("not_for_agent"):
            continue
        r = c.get("recognition") or {}
        says = " / ".join(((c.get("csp_says") or [])[:2] + (r.get("says") or [])[:3]))
        rows.append(f"- {cid}: {c.get('title') or c.get('label')}" + (f" | e.g. \"{says}\"" if says else "")
                    + (f" | NOT this card when {r['not_when']}" if r.get("not_when") else ""))
        for sp in r.get("splits") or []:
            splits[tuple(sp["cards"])] = sp
    if splits:
        rows += ["", "CARDS THAT SOUND ALIKE AT FIRST: if the caller's words fit more than one of them and nothing they said decides it, "
                 "ask this ONE question (use_case 'unknown' until answered), then pick by the answer:"]
        for names, sp in splits.items():
            ans = "; ".join(f"{k} if {v}" for k, v in (sp.get("answers") or {}).items())
            rows.append(f"- {' vs '.join(names)}" + (f" ({sp['when']})" if sp.get("when") else "")
                        + f": \"{sp['ask_hi']}\" -> {ans}")
    return "\n".join(rows)
