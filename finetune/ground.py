"""Grounded extraction: every claim about a call cites its transcript lines, and a separate pass removes what the
lines do not support (fix for the 17 Dec extraction check: 78% of use cases had an invented claim).

The use cases already found in a call keep their index and tree place (the reviewed tree, ops decisions and the
frozen split stay valid). For each one:

  pass A (Opus, Claude CLI): rewrite summary, details, RM actions and outcome as claims, each citing line numbers.
         Garbled or unclear speech gives the value "unclear", never a guess. Missed use cases may be appended.
  code:  drop claims that cite no line or a line that does not exist.
  pass B (separate Opus call): each claim against the text of its cited lines (with one line around): supported,
         partly (rewritten to what the lines say) or unsupported (removed).
  annotate (finetune/build_dataset): turns, advice (next step, details to collect) from the grounded use cases.
  pass C (round 2, 18 Dec): the facts inside the advice against the transcript (6 of the 14 claims the check still
         found invented were in next_action_note / details_to_collect, which passes A and B never saw).

Output, same shape as data/finetune/extracted/ plus the claims with their lines and verdicts:
  data/finetune/grounded/extracted/<id>.json   (annotation: data/finetune/grounded/calls/<id>.json)

    .venv/bin/python -m finetune.ground run --ids 412,418        # or --sample (the 20 calls of the check) or --all
    .venv/bin/python -m finetune.ground swap                     # grounded -> live paths; v1 kept in data/finetune/v1_ungrounded
"""
import argparse
import concurrent.futures as cf
import json
import pathlib
import shutil
import time

from .extract_calls import RAW, is_limit, transcript_text
from .v2.common import cli_json

FT = pathlib.Path("data/finetune")
V1_EXT = FT / "extracted"
G = pathlib.Path(__import__("os").environ.get("GROUND_DIR") or FT / "grounded")
G_EXT = G / "extracted"
G_CALLS = G / "calls"
G_RAW = G / "passes"           # both passes' raw answers, for audit
MODEL = "opus"

SYSTEM_A = """You re-describe use cases already found in a recorded phone call between an Eko Relationship Manager
(RM) and a CSP (a shopkeeper offering Eko banking services). The transcript is Hindi/Hinglish speech-to-text with
numbered lines; it has mistakes and the speaker labels (RM/CSP/OTHER/voice X) are sometimes wrong.

Strict grounding rules:
- Every claim cites the line numbers that show it. A claim is one plain fact: who said or asked what.
- Say only what the lines literally say. No intentions, reasons, feelings or results that nobody said. No "agreed",
  "will", "promised", "resolved", "escalated", "ticket", "callback", "email" unless a line says it.
- Record values AS HEARD: "छे एस बी वाए" is "SBY: six"; "88 अजर" is "about 88 thousand (heard '88 अजर')"; a time
  "बारा बच्चे-12 मिनट" is "12:12". Use "unclear" only when the words for that value cannot be made out at all.
  Never guess a value, product or reason that the words do not show. Do not add a status the words do not give:
  "छे एस बी वाए" is "SBY: six", not "six SBY done" or "six still to do"; no "current", "completed", "pending",
  "enrolments", "whole team" unless said.
- List a detail only when someone gave a value for it (or tried to and it is unintelligible). Never list a detail
  just because nobody said it ("amount: unclear" when no amount was mentioned is wrong).
- If the summary would be empty, still write what the lines do show, however little.
- Who said it: the labels are sometimes swapped. Use the words themselves: Hindi verb gender (a female RM says
  "करा दूँगी"), "मुझे/मैं" vs "आप", who asks for whom. If you still cannot tell, say "one speaker" instead of RM or CSP.
  Keep "who must do what" exact: "मुझे मेल करनी पड़ेगी" means the speaker will send it.
- Outcome: what the lines show at the end of this use case. If nothing clear, "no clear outcome on the call".
- rm_actions: only what the RM actually said or did, each citing its lines. If the RM did nothing for it, [].
- Keep each existing use case (same index). If a use case is not really in the call, set "keep": false.
- If the call clearly has a business use case the list misses, add it under new_use_cases with short general English
  labels (no amounts, dates or names).
- Never write a person's name; masked values stay masked.

Answer with JSON only, in this shape:
{"use_cases":[{"index":0,"keep":true,"raised_by":"CSP|RM|unclear",
  "summary_claims":[{"text":"...","lines":[1,2]}],
  "details":[{"name":"generic name","value":"as said, or unclear","lines":[3]}],
  "rm_actions":[{"text":"...","lines":[4]}],
  "outcome":{"text":"...","lines":[9]}}],
 "new_use_cases":[{"use_case":"...","sub_case":"...","sub_sub_case":null,"raised_by":"CSP|RM|unclear",
  "summary_claims":[...],"details":[...],"rm_actions":[...],"outcome":{...},"lines":[...]}],
 "call_purpose":{"text":"...","lines":[...]}}"""

SYSTEM_B = """You check claims about a recorded phone call (Hindi/Hinglish speech-to-text, speaker labels sometimes
wrong) against ONLY the transcript lines each claim cites (one line around them is shown for context). For each
claim answer:
- "supported": the lines say it.
- "partly": part of it is in the lines; give "fixed": the claim cut down to what the lines say (same language as the
  claim, plain English).
- "unsupported": the lines do not say it (an action, promise, agreement, time, amount, reason or result nobody said;
  a value read from garbled words; the wrong person doing it).
A detail value that the lines do not clearly contain is "unsupported" unless the value is "unclear".
Speaker: a claim that names the RM or the CSP as the speaker is "partly" (fixed to "one speaker ...") when the label
looks wrong, e.g. the line repeats or finishes the other speaker's previous half-sentence, or the words (verb gender,
"मुझे/आप") point to the other side.
A claim that adds a status, count meaning or plan to the words ("current", "completed", "to be done", "will check")
is "partly", cut to what was said.
Be strict: a reasonable guess is not supported. Answer with JSON only:
{"verdicts":[{"id":"<the claim's id exactly as given in brackets>","verdict":"supported|partly|unsupported","fixed":"",
"why":"a few words"}]}  - one verdict per claim, in the given order."""


def _lines(rec: dict) -> dict[int, str]:
    return {i: l.split(" ", 1)[1] if " " in l else "" for i, l in
            ((int(l.split(" ", 1)[0]), l) for l in transcript_text(rec).split("\n") if l.strip())}


def _valid(lines, n_max) -> list[int]:
    out = []
    for x in lines or []:
        try:
            x = int(x)
        except (TypeError, ValueError):
            continue
        if 1 <= x <= n_max:
            out.append(x)
    return sorted(set(out))


def _claims(uc: dict, n_max: int, tag: str) -> list[dict]:
    """Flatten one use case's claims; the code drops those with no valid line."""
    out = []
    for k, c in enumerate(uc.get("summary_claims") or []):
        out.append({"id": f"{tag}s{k}", "kind": "summary", "text": c.get("text", ""), "lines": _valid(c.get("lines"), n_max)})
    for k, d in enumerate(uc.get("details") or []):
        out.append({"id": f"{tag}d{k}", "kind": "detail", "name": d.get("name", ""), "value": str(d.get("value", "")),
                    "text": f"{d.get('name', '')}: {d.get('value', '')}", "lines": _valid(d.get("lines"), n_max)})
    for k, a in enumerate(uc.get("rm_actions") or []):
        out.append({"id": f"{tag}a{k}", "kind": "rm_action", "text": a.get("text", ""), "lines": _valid(a.get("lines"), n_max)})
    o = uc.get("outcome") or {}
    if o.get("text"):
        out.append({"id": f"{tag}o", "kind": "outcome", "text": o["text"], "lines": _valid(o.get("lines"), n_max)})
    return out


def _context(lines: list[int], text: dict[int, str]) -> str:
    show = sorted({y for x in lines for y in (x - 1, x, x + 1) if y in text})
    return "\n".join(f"{y}{'*' if y in lines else ' '} {text[y]}" for y in show)


def ground(cid: int, force: bool = False) -> str:
    out = G_EXT / f"{cid}.json"
    if out.exists() and not force:
        return "cached"
    v1 = json.loads((V1_EXT / f"{cid}.json").read_text())
    ext = v1["extraction"]
    if not ext.get("is_real_conversation"):
        G_EXT.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({**v1, "grounded": {"skipped": "not a real conversation"}}, ensure_ascii=False, indent=1))
        return "ok"
    rec = json.loads((RAW / f"{cid}.json").read_text())
    text = _lines(rec)
    n_max = max(text) if text else 0
    known = [{"index": k, "use_case": u["use_case"], "sub_case": u["sub_case"], "sub_sub_case": u.get("sub_sub_case"),
              "lines": u.get("lines")} for k, u in enumerate(ext["use_cases"])]
    t0 = time.time()
    a, model_a = cli_json(SYSTEM_A, f"Use cases already found (keep their index):\n{json.dumps(known, ensure_ascii=False)}"
                          f"\n\nTranscript ({rec.get('duration_sec') or 0:.0f} s):\n{transcript_text(rec)}", model=MODEL)
    by_idx = {int(u.get("index", -1)): u for u in a.get("use_cases") or []}
    ucs, claims = [], []
    for k, old in enumerate(ext["use_cases"]):
        u = by_idx.get(k) or {"keep": True}
        cl = _claims(u, n_max, f"u{k}")
        claims += cl
        ucs.append({"old": old, "new": u, "claims": cl, "index": k})
    for j, u in enumerate(a.get("new_use_cases") or []):
        k = len(ext["use_cases"]) + j
        cl = _claims(u, n_max, f"u{k}")
        claims += cl
        ucs.append({"old": None, "new": u, "claims": cl, "index": k})
    no_line = [c for c in claims if not c["lines"]]
    to_check = [c for c in claims if c["lines"]]
    verdicts, model_b = {}, ""
    if to_check:
        payload = "\n\n".join(f"[{c['id']}] {c['kind']}: {c['text']}\nLines:\n{_context(c['lines'], text)}" for c in to_check)
        b, model_b = cli_json(SYSTEM_B, payload, model=MODEL)
        got = b.get("verdicts") or []
        verdicts = {str(v.get("id", "")).strip("[] "): v for v in got}
        if not any(c["id"] in verdicts for c in to_check) and len(got) == len(to_check):
            verdicts = {c["id"]: v for c, v in zip(to_check, got)}       # ids renamed by the model: by order
        miss = [c for c in to_check if c["id"] not in verdicts]
        if miss:                                                         # one retry for the claims left out
            b2, _ = cli_json(SYSTEM_B, "\n\n".join(f"[{c['id']}] {c['kind']}: {c['text']}\nLines:\n"
                                                     f"{_context(c['lines'], text)}" for c in miss), model=MODEL)
            got2 = b2.get("verdicts") or []
            v2 = {str(v.get("id", "")).strip("[] "): v for v in got2}
            if not any(c["id"] in v2 for c in miss) and len(got2) == len(miss):
                v2 = {c["id"]: v for c, v in zip(miss, got2)}
            verdicts.update(v2)
    for c in no_line:
        c["verdict"], c["why"] = "unsupported", "cites no transcript line"
    for c in to_check:
        v = verdicts.get(c["id"]) or {"verdict": "unsupported", "why": "not checked (missing in grounding answer)"}
        c["verdict"], c["why"] = v.get("verdict", "unsupported"), v.get("why", "")
        if c["verdict"] == "partly" and (v.get("fixed") or "").strip():
            c["text_before"], c["text"] = c["text"], v["fixed"].strip()
            if c["kind"] == "detail":
                c["value"] = c["text"].split(":", 1)[-1].strip()
        elif c["verdict"] == "partly":
            c["verdict"] = "unsupported"
    new_ext = dict(ext)
    new_ext["use_cases"] = []
    for u in ucs:
        keep = [c for c in u["claims"] if c["verdict"] in ("supported", "partly")]
        base = u["old"] or {"use_case": u["new"].get("use_case", ""), "sub_case": u["new"].get("sub_case", ""),
                            "sub_sub_case": u["new"].get("sub_sub_case"), "lines": _valid(u["new"].get("lines"), n_max)}
        summ = " ".join(c["text"].rstrip(".") + "." for c in keep if c["kind"] == "summary")
        outc = next((c["text"] for c in keep if c["kind"] == "outcome"), "no clear outcome on the call")
        new_ext["use_cases"].append({
            "use_case": base["use_case"], "sub_case": base["sub_case"], "sub_sub_case": base.get("sub_sub_case"),
            "raised_by": u["new"].get("raised_by") or (u["old"] or {}).get("raised_by") or "unclear",
            "summary": summ or "unclear from the transcript.",
            "details": [{"name": c["name"], "value": c["value"], "lines": c["lines"]} for c in keep if c["kind"] == "detail"],
            "rm_actions": [c["text"] for c in keep if c["kind"] == "rm_action"],
            "outcome": outc, "lines": base.get("lines") or [],
            "keep": u["new"].get("keep", True) is not False, "added_by_grounding": u["old"] is None,
            "claims": u["claims"]})
    cp = a.get("call_purpose") or {}
    if cp.get("text") and _valid(cp.get("lines"), n_max):
        new_ext["call_purpose"] = cp["text"]
    stats = {"claims": len(claims), "no_line": len(no_line),
             **{k: sum(c["verdict"] == k for c in claims) for k in ("supported", "partly", "unsupported")}}
    G_EXT.mkdir(parents=True, exist_ok=True)
    G_RAW.mkdir(parents=True, exist_ok=True)
    (G_RAW / f"{cid}.json").write_text(json.dumps({"a": a, "b": verdicts}, ensure_ascii=False, indent=1))
    out.write_text(json.dumps({"id": cid, "model": v1.get("model"), "extraction": new_ext,
                               "grounded": {"models": [model_a, model_b], "stats": stats,
                                            "seconds": round(time.time() - t0, 1)}}, ensure_ascii=False, indent=1))
    return "ok"


SYSTEM_C = """You check the list of details a good RM should collect for each use case of a recorded Eko RM-CSP phone
call (Hindi/Hinglish speech-to-text, speaker labels sometimes wrong). Every item must be tied to THIS call: cite the
transcript lines that make it needed (the money issue, the transaction, the account, the app screen that was
mentioned). Keep plain items a good RM asks for this kind of issue (amount, transaction ID, date) when the lines show
the issue. An item that presumes something nobody said (a ticket, a time, an earlier request, a failure, a login
problem) gets no lines. Return every item, with lines [] when no line supports it.
Answer with JSON only: {"use_cases":[{"index":0,"items":[{"item":"...","lines":[3,4]}]}]}"""

SYSTEM_D = """You verify citations. Each item is a detail an RM should collect on a recorded Eko RM-CSP call, with the
transcript lines given as its reason (Hindi/Hinglish speech-to-text, speaker labels sometimes wrong). Does the cited
text show this item is needed in this call, without presuming anything the lines do not say? Answer with JSON only:
{"verdicts":[{"id":"...","verdict":"supported | unsupported","why":"a few words"}]}"""


def check_advice(cid: int) -> str:
    """Round 3: the free-text next-step note is dropped (only finetune/cards_gen.py read it, as background for the
    card writer); each details_to_collect item must cite the lines that make it needed (pass C) and a separate
    pass checks the citation (pass D). Items without a supported citation are dropped."""
    p = G_CALLS / f"{cid}.json"
    d = json.loads(p.read_text())
    if d.get("advice_checked") or not d.get("use_cases"):
        return "ok"
    rec = json.loads((RAW / f"{cid}.json").read_text())
    text = _lines(rec)
    n_max = max(text) if text else 0
    ucs = [{"index": u["index"], "use_case": u.get("labels") or u.get("use_case"), "next_action": u.get("next_action"),
            "details_to_collect": u.get("details_to_collect")} for u in d["use_cases"]]
    c, _ = cli_json(SYSTEM_C, f"Details to collect per use case:\n{json.dumps(ucs, ensure_ascii=False)}\n\nTranscript:\n"
                              f"{transcript_text(rec)}", model=MODEL)
    cited = {}
    for x in c.get("use_cases") or []:
        for j, it in enumerate(x.get("items") or []):
            if str(it.get("item") or "").strip():
                cited[f"c{x.get('index')}.{j}"] = {"index": x.get("index"), "item": str(it["item"]).strip(),
                                                   "lines": _valid(it.get("lines"), n_max)}
    with_lines = {k: v for k, v in cited.items() if v["lines"]}
    verdicts = {}
    if with_lines:
        b, _ = cli_json(SYSTEM_D, "\n\n".join(f"[{k}] {v['item']}\nLines:\n{_context(v['lines'], text)}"
                                                for k, v in with_lines.items()), model=MODEL)
        verdicts = {str(v.get("id", "")).strip("[] "): v for v in b.get("verdicts") or []}
    for u in d["use_cases"]:
        mine = {k: v for k, v in cited.items() if v["index"] == u["index"]}
        keep = [v for k, v in mine.items() if v["lines"] and (verdicts.get(k) or {}).get("verdict") == "supported"]
        u["details_to_collect_before"] = u.get("details_to_collect")
        u["details_to_collect"] = [v["item"] for v in keep]
        u["details_to_collect_lines"] = {v["item"]: v["lines"] for v in keep}
        u["advice_removed"] = [v["item"] for v in mine.values() if v not in keep]
        if "next_action_note" in u:
            u["next_action_note_dropped"] = u.pop("next_action_note")
    d["advice_checked"] = "r3"
    p.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    return "ok"


def annotate(cid: int) -> str:
    from . import build_dataset
    r = build_dataset.annotate(cid, ext_dir=G_EXT, calls_dir=G_CALLS)
    return r if r.startswith("error") else f"{r}/{check_advice(cid)}"


def _safe(cid):
    try:
        r = ground(cid)
        if r.startswith("error"):
            return r
        return f"{r}/{annotate(cid)}"
    except Exception as e:  # noqa: BLE001 - one call's failure never stops the run
        return f"error {type(e).__name__} {str(e)[:200]}"


def _ids(args) -> list[int]:
    if args.ids:
        return [int(x) for x in args.ids.split(",")]
    if args.sample:
        from evals.extraction_check import sample
        return sample()
    return sorted(int(p.stem) for p in V1_EXT.glob("*.json"))


def run(args):
    ids = _ids(args)
    while True:
        todo = [i for i in ids if not ((G_EXT / f"{i}.json").exists() and (G_CALLS / f"{i}.json").exists())]
        if not todo:
            break
        t0 = time.time()
        with cf.ThreadPoolExecutor(args.workers) as ex:
            res = dict(zip(todo[:args.batch], ex.map(_safe, todo[:args.batch])))
        errs = {i: r for i, r in res.items() if "error" in r}
        for i, r in errs.items():
            print(i, r, flush=True)
        print(time.strftime("%H:%M:%S"), f"{len(res) - len(errs)}/{len(res)} grounded in {time.time() - t0:.0f} s; "
              f"total {sum((G_CALLS / f'{i}.json').exists() for i in ids)}/{len(ids)}", flush=True)
        if any(is_limit(r) for r in errs.values()):
            print(time.strftime("%H:%M:%S"), "CLI usage limit: waiting 30 min", flush=True)
            time.sleep(1800)
        elif errs and len(errs) == len(res):
            print("every call in the batch failed: stopping", flush=True)
            break
    print(summary(ids), flush=True)


def summary(ids) -> dict:
    tot = {"calls": 0, "claims": 0, "supported": 0, "partly": 0, "unsupported": 0, "no_line": 0, "added_use_cases": 0,
           "dropped_use_cases": 0}
    for i in ids:
        p = G_EXT / f"{i}.json"
        if not p.exists():
            continue
        d = json.loads(p.read_text())
        st = d.get("grounded", {}).get("stats")
        if not st:
            continue
        tot["calls"] += 1
        for k in ("claims", "supported", "partly", "unsupported", "no_line"):
            tot[k] += st.get(k, 0)
        for u in d["extraction"]["use_cases"]:
            tot["added_use_cases"] += bool(u.get("added_by_grounding"))
            tot["dropped_use_cases"] += not u.get("keep", True)
    return tot


def swap():
    """Grounded data into the live paths (extracted/, dataset/calls/); the ungrounded v1 is kept, never deleted."""
    keep = FT / "v1_ungrounded"
    if keep.exists():
        raise SystemExit(f"{keep} exists already: swap was done before")
    missing = [p.stem for p in V1_EXT.glob("*.json") if not (G_EXT / p.name).exists() or not (G_CALLS / p.name).exists()]
    if missing:
        raise SystemExit(f"{len(missing)} calls not grounded yet, e.g. {missing[:5]}")
    keep.mkdir(parents=True)
    shutil.move(str(V1_EXT), keep / "extracted")
    shutil.move(str(FT / "dataset" / "calls"), keep / "calls")
    shutil.copytree(G_EXT, V1_EXT)
    shutil.copytree(G_CALLS, FT / "dataset" / "calls")
    print("swapped; v1 in", keep)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "swap", "summary"])
    ap.add_argument("--ids")
    ap.add_argument("--sample", action="store_true")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--batch", type=int, default=30)
    args = ap.parse_args()
    if args.cmd == "run":
        run(args)
    elif args.cmd == "swap":
        swap()
    else:
        print(summary(_ids(args)))


if __name__ == "__main__":
    main()
