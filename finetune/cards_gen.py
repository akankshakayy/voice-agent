"""Card content from a tree node's real calls (Claude CLI, Opus), the changelog, and few-shot examples.

Cards are data in app/cards/: generated.json (DRAFT cards made here), reviewed.json (hand-reviewed cards, which win
for their nodes), slots.json (the shared detail keys; generation reuses keys and adds new ones). Few-shot examples
are real call text and stay out of git: data/cards/examples.json.
"""
import concurrent.futures as cf
import datetime as dt
import hashlib
import json
import pathlib
import random

from finetune.build_dataset import _mask

ROOT = pathlib.Path(__file__).resolve().parents[1]
CARDS_DIR = ROOT / "app" / "cards"
GENERATED = CARDS_DIR / "generated.json"
SLOTS = CARDS_DIR / "slots.json"
EXAMPLES = ROOT / "data" / "cards" / "examples.json"
CHANGELOG = ROOT / "docs" / "CARDS_CHANGELOG.md"
CALLS = ROOT / "data" / "finetune" / "dataset" / "calls"
EXTRACTED = ROOT / "data" / "finetune" / "extracted"
SPLIT = ROOT / "data" / "finetune" / "v2" / "split.json"
MODEL = "opus"
END_STEPS = ["create_ticket", "escalate", "resolved_by_agent", "end_call"]
MAX_INSTANCES = 14

SYSTEM = """You write a "use-case card" for Eko Sahayak, an AI voice agent that does an Eko Relationship Manager's (RM)
phone work with CSPs (shopkeepers offering Eko banking services: AePS, DMT, wallet, bank-scheme enrolments). You get
one use case from a tree built from real RM calls, with what happened in each real call. Write the card the agent
follows. Code reads it: it asks the card's details one at a time in order and takes the end step when the required
details are in.

Rules every card follows (do not repeat them in the card, but never contradict them):
- One question per turn; never re-ask a known detail; unclear answer -> ask to repeat once, then move on.
- The agent cannot do back-office work itself (reset, refund, mapping, limit, account change): it raises a ticket
  for the RM team, or hands over to the RM (escalate). It never improvises facts, never promises a time, never states
  amounts/counts/targets the app did not compute, never asks for or repeats a password, OTP, PIN or full account or
  Aadhaar number, never blames the bank or the CSP.
- Hand over at once on anger, a request for a person, fraud, mis-selling, harassment, threats to close or go to police.
- Every card must work when the CSP raises the topic on an inbound call, even if RMs usually raise it (outbound).
- Real RMs often promise times ("by 4 pm") and ask several things at once: do not copy that.

Answer with JSON only, in exactly this shape:
{"title": "short English title",
 "summary": "one sentence: what this use case is",
 "csp_says": ["2-4 typical CSP phrasings in Hinglish/Hindi as CSPs say them, paraphrased, no names or numbers"],
 "details": [{"key": "snake_case slot key (reuse an existing key when it means the same)", "label": "English label",
              "required": true, "ask_hi": "the one Hindi question in Devanagari, banking terms in English letters",
              "ask_en": "the same question in simple English"}],
 "end_step": "create_ticket | escalate | resolved_by_agent | end_call",
 "end_note": "what the agent says or does at the end, in one sentence (no times)",
 "agent_does": ["0-4 short points of guidance the agent may give, ONLY facts real RMs gave in these calls"],
 "handover": ["0-4 situations specific to this use case that go straight to the RM"],
 "never_say": ["2-4 things specific to this use case the agent must never say, e.g. a time or reason real RMs gave"],
 "outbound": {"applies": true, "opening_hi": "when the agent itself calls about this: one Devanagari opening that says
              it is Eko's AI assistant, that the call is recorded, why it calls, and asks ONE question; else null"},
 "data_note": "one sentence on how solid the evidence is (number of calls, contradictions)"}

Details: at most 4, in the order a good RM asks them; required = needed before the end step. Prefer details the real
RMs actually asked. end_step: create_ticket when the RM team must check or act; escalate when the RM personally must
decide or it is sensitive; resolved_by_agent only when the agent can fully answer from the app's own data (e.g. a
ticket's status) or from guidance listed in agent_does; end_call for outbound reminders after a dated commitment."""


def _instance_text(iid: str) -> dict | None:
    call, idx = iid.split(".")
    p = CALLS / f"{call}.json"
    if not p.exists():
        return None
    u = next((u for u in json.loads(p.read_text())["use_cases"] if str(u["index"]) == idx), None)
    if not u:
        return None
    summ = ""
    e = EXTRACTED / f"{call}.json"
    if e.exists():
        ucs = json.loads(e.read_text())["extraction"]["use_cases"]
        if int(idx) < len(ucs):
            summ = ucs[int(idx)]["summary"]
    return {"instance": iid, "opened_by": u.get("opening_by"), "summary": _mask(summ),
            "details_rm_collected": u["details_to_collect"], "rm_next_action": u["next_action"],
            "rm_next_action_note": _mask(u.get("next_action_note", "")), "resolution_time_said": u.get("resolution_time"),
            "turns": [{"csp": _mask(t["csp"])[:300], "rm": _mask(t["rm"])[:300], "good": t["good"]} for t in u["turns"][:10]]}


def _inputs(n: dict) -> dict:
    rng = random.Random(n["id"])
    iids = sorted(n["instances"])
    if len(iids) > MAX_INSTANCES:
        iids = sorted(rng.sample(iids, MAX_INSTANCES))
    from .build_cards import _ops
    notes = {k: v.get("note") for k, v in _ops().items() if v.get("note") and k in n["leaves"] + n["proposed_leaves"]}
    return {"node": {k: n[k] for k in ("id", "label", "description", "use_case_label", "calls", "n_instances",
                                       "direction", "leaves", "proposed_leaves")},
            "review_notes": notes, "instances": [x for i in iids if (x := _instance_text(i))]}


def _hash(n: dict) -> str:
    from .build_cards import _ops
    key = {"instances": sorted(n["instances"]), "leaves": n["leaves"], "proposed": n["proposed_leaves"],
           "ops": {k: v for k, v in _ops().items() if k in n["leaves"] + n["proposed_leaves"]}}
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:16]


def _load(p, default):
    return json.loads(p.read_text()) if p.exists() else default


def _validate(card: dict, slots: dict) -> list[str]:
    errs = []
    if card.get("end_step") not in END_STEPS:
        errs.append(f"end_step {card.get('end_step')!r}")
    if not 0 < len(card.get("details") or []) <= 4 and card.get("end_step") != "resolved_by_agent":
        errs.append("details count")
    for d in card.get("details") or []:
        if not d.get("key") or not d.get("ask_hi") or d["ask_hi"].count("?") > 1:
            errs.append(f"detail {d.get('key')}")
        else:
            from app import control
            if control.count_questions(d["ask_hi"], card) != 1:
                errs.append(f"detail {d['key']}: ask_hi must be exactly one question")
    return errs


def generate_one(n: dict, slots: dict) -> dict:
    from finetune.v2.common import cli_json
    prompt = (f"Existing slot keys (reuse when the meaning matches):\n{json.dumps(slots, ensure_ascii=False)}\n\n"
              f"Use case and its real calls:\n{json.dumps(_inputs(n), ensure_ascii=False)}")
    for attempt in range(2):
        card, model = cli_json(SYSTEM, prompt, model=MODEL)
        errs = _validate(card, slots)
        if not errs:
            return {**card, "_model": model}
        prompt += f"\n\nYour previous answer had problems: {errs}. Answer again, fixing them."
    raise ValueError(f"{n['id']}: invalid card after retry: {errs}")


def _diff(old: dict | None, new: dict) -> str:
    if not old:
        return "new card (DRAFT)"
    ch = []
    if old.get("calls") != new.get("calls"):
        ch.append(f"calls {old.get('calls')} -> {new.get('calls')}")
    ok, nk = [d["key"] for d in old.get("details", [])], [d["key"] for d in new.get("details", [])]
    if ok != nk:
        ch.append(f"details {ok} -> {nk}")
    if old.get("end_step") != new.get("end_step"):
        ch.append(f"end step {old.get('end_step')} -> {new.get('end_step')}")
    return "; ".join(ch) or "re-generated, same details and end step"


def generate_main(ns: dict, force=False, only=None):
    from .build_cards import REVIEWED
    CARDS_DIR.mkdir(parents=True, exist_ok=True)
    cards = _load(GENERATED, {})
    slots = _load(SLOTS, {})
    if not slots:
        from app.taxonomy import SLOT_LABELS
        slots = dict(SLOT_LABELS)
    todo = [n for cid, n in ns.items() if (not only or cid in only) and cid not in REVIEWED
            and (force or cards.get(cid, {}).get("_input_hash") != _hash(n))]
    print(f"{len(todo)} cards to generate")
    log = []
    with cf.ThreadPoolExecutor(4) as ex:
        futs = {ex.submit(generate_one, n, slots): n for n in todo}
        for f in cf.as_completed(futs):
            n = futs[f]
            try:
                c = f.result()
            except Exception as e:
                print("FAILED", n["id"], str(e)[:200])
                continue
            new = {"id": n["id"], "status": cards.get(n["id"], {}).get("status", "DRAFT"), "use_case": n["use_case"],
                   "use_case_label": n["use_case_label"], "label": n["label"], "calls": n["calls"],
                   "instances": n["n_instances"], "low_data": n["low_data"], "not_for_agent": n["not_for_agent"],
                   "direction": n["direction"], "leaves": n["leaves"], "proposed_leaves": n["proposed_leaves"],
                   **{k: c.get(k) for k in ("title", "summary", "csp_says", "details", "end_step", "end_note",
                                             "agent_does", "handover", "never_say", "outbound", "data_note")},
                   "_model": c["_model"], "_generated": dt.date.today().isoformat(), "_input_hash": _hash(n)}
            log.append((n["id"], _diff(cards.get(n["id"]), new)))
            for d in new["details"] or []:
                slots.setdefault(d["key"], d["label"])
            cards[n["id"]] = new
            GENERATED.write_text(json.dumps(cards, ensure_ascii=False, indent=1) + "\n")
            SLOTS.write_text(json.dumps(slots, ensure_ascii=False, indent=1) + "\n")
            print("ok", n["id"], new["end_step"], [d["key"] for d in new["details"] or []])
    for cid in [c for c in cards if c not in ns]:      # node gone from the tree (merged away): keep, mark retired
        if cards[cid].get("status") != "RETIRED":
            cards[cid]["status"] = "RETIRED"
            log.append((cid, "node no longer in the tree (merged or dropped): RETIRED"))
    GENERATED.write_text(json.dumps(cards, ensure_ascii=False, indent=1) + "\n")
    if log:
        head = "" if CHANGELOG.exists() else ("# Use-case card changes\n\nWritten by `python -m finetune.build_cards "
                                              "generate` each time cards are (re)generated.\n")
        with CHANGELOG.open("a") as f:
            f.write(head + f"\n## {dt.datetime.now():%d %b %Y %H:%M}\n\n" +
                    "\n".join(f"- `{cid}`: {what}" for cid, what in sorted(log)) + "\n")


def examples_main(ns: dict):
    """2-3 good real RM exchanges per card, from TRAIN-split calls only (never validation/test): consecutive turns
    whose RM replies were judged good (the longest run per call, 1-4 turns), no RM line promising a time."""
    import re
    assign = json.loads(SPLIT.read_text())["assign"]
    timey = re.compile(r"(\d+\s*(बजे|baje|minute|मिनट|घंटे|ghante|hour))|बजे तक|शाम तक|कल तक", re.I)
    out = {}
    for cid, n in ns.items():
        cands = []
        for iid in sorted(n["instances"]):
            if assign.get(iid.split(".")[0]) != "train":
                continue
            u = _instance_text(iid)
            if not u:
                continue
            runs, run = [], []
            for t in u["turns"]:
                if t["good"] and t["csp"].strip() and t["rm"].strip() and not timey.search(t["rm"]):
                    run.append({"csp": t["csp"], "rm": t["rm"]})
                    if len(run) == 4:
                        runs.append(run)
                        run = []
                elif run:
                    runs.append(run)
                    run = []
            runs.append(run)
            best = max(runs, key=len)
            if best:   # the longest run of good replies in this call (one good exchange is enough when it is all)
                cands.append({"instance": iid, "turns": best})
        cands.sort(key=lambda c: -len(c["turns"]))
        out[cid] = cands[:3]
    EXAMPLES.parent.mkdir(parents=True, exist_ok=True)
    EXAMPLES.write_text(json.dumps(out, ensure_ascii=False, indent=1))
    have = sum(1 for v in out.values() if v)
    print(f"examples for {have}/{len(out)} cards -> {EXAMPLES}")
    for cid, v in sorted(out.items(), key=lambda x: len(x[1])):
        if len(v) < 2:
            print(f"  {cid}: {len(v)}")
