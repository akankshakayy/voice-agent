"""Taxonomy curator: prepares the ops review of the use-case tree and, after ops decides, turns the decisions into a
reviewable change set to the tree and the cards (docs/TAXONOMY_CURATOR.md, docs/AGENTIC_ARCHITECTURE.md section 8).

Runs on the laptop (bridge): its model work uses the Claude CLI (Opus, finetune/v2/common.cli_json), never on the
server. It never merges, deploys or calls anyone, and it never writes app/cards/* itself. What it may write:
- a review pack in data/curator/review/<stamp>/ (merge suggestions with evidence, the review page);
- ops's decisions as imported from the review page (data/curator/decisions.json; nothing is applied by importing);
- PROPOSALS in the learning agent's store (app/learning/store.py), tier decided by app/learning/tiers.py and never
  below medium. An approved proposal becomes a commit on proposal/<id> through the learning agent's flow
  (`python -m harness.learning apply-approved`); the release gate decides whether it ships.

    .venv/bin/python -m harness.curator prepare [--no-cli] [--write-page]     # after an extraction batch
    .venv/bin/python -m harness.curator decisions <reviews.json> [--generate none|new|touched] [--dry-run]
    .venv/bin/python -m harness.curator agreement                               # ops agreement, once ops decided
    .venv/bin/python -m harness.curator sync-tree                               # committed decisions -> data/finetune
    .venv/bin/python -m harness.curator status

Rules enforced here (tests/test_curator.py, evals/curator_test):
- a leaf is changed only by an ops decision: undecided leaves, ambiguous approvals and free-text change requests are
  never applied (they are listed for a person);
- every card the change set touches can be traced to at least one ops-decided leaf, else the change set is refused;
- a card it touches goes back to DRAFT; a node merged away is RETIRED; hand-reviewed cards (reviewed.json) are never
  rewritten: they are listed for re-review;
- a change set with a card that still has no content (a stub) is never proposed;
- the tier comes from tiers.classify and is raised to medium if lower.

Settings: SAHAYAK_DATA (default <repo>/data: the laptop's data folder, also when run from a git worktree),
TIMING_LOCK (default <data>/locks/timing.lock).
"""
import argparse
import collections
import contextlib
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import shutil
import sys
import time

from . import ROOT

DATA = pathlib.Path(os.environ.get("SAHAYAK_DATA") or ROOT / "data")
FT = DATA / "finetune"
OUT = DATA / "curator"
SKILL = ROOT / "harness" / "skills" / "taxonomy_curator.md"
DECISIONS_GIT = "finetune/tree_decisions.json"         # the tree change, reviewable in git (no ops notes)
GENERATED = "app/cards/generated.json"
REVIEWED_CARDS = "app/cards/reviewed.json"
KINDS = ("merge_existing", "merge_proposed", "new", "drop")
MIN_TIER = "medium"
MAX_CLI = 2
EXAMPLES_PER_LEAF = 3
# Card fields that follow from the tree (who is on the card), not from what the card says.
MEMBER_FIELDS = ("use_case", "use_case_label", "label", "calls", "instances", "low_data", "direction", "leaves",
                 "proposed_leaves")


def lock_path() -> pathlib.Path:
    return pathlib.Path(os.environ.get("TIMING_LOCK") or DATA / "locks" / "timing.lock")


def load_skill() -> dict:
    from .learning import load_skill as _load
    return _load(SKILL)


# ------------------------------------------------------------------ the tree

def load_tree(ft: pathlib.Path | None = None) -> dict:
    t = json.loads(((ft or FT) / "tree.json").read_text())
    t.setdefault("proposed", [])
    return t


def accepted_leaves(t: dict) -> dict:
    """{leaf id: {use_case, sub_case (= card node), label, path, description, instances}}."""
    out = {}
    for u in t["tree"]["use_cases"]:
        for s in u["sub_cases"]:
            for x in s["sub_sub_cases"]:
                out[x["id"]] = {"use_case": u["id"], "sub_case": s["id"], "label": x["label"],
                                "path": f"{u['label']} > {s['label']} > {x['label']}",
                                "description": x["description"], "instances": x["instances"]}
    return out


def proposed_leaves(t: dict) -> dict:
    return {p["id"]: {"use_case": p["use_case_id"], "sub_case": p["sub_case"]["id"], "sub_case_label":
                      p["sub_case"]["label"], "label": p["label"],
                      "path": f"{p['use_case_label']} > {p['sub_case']['label']} > {p['label']}",
                      "description": p.get("description", ""), "instances": p["instances"]}
            for p in t["proposed"]}


def instance_rows(ft: pathlib.Path | None = None) -> dict:
    """{instance id: {summary, outcome}} from the extraction (real call text: stays on the laptop)."""
    rows = {}
    for p in sorted(((ft or FT) / "extracted").glob("*.json"), key=lambda p: int(p.stem) if p.stem.isdigit() else 0):
        d = json.loads(p.read_text())
        for k, u in enumerate(d["extraction"]["use_cases"]):
            rows[f"{d['id']}.{k}"] = {"summary": u.get("summary", ""), "outcome": u.get("outcome", "")}
    return rows


def _calls(iids) -> list[int]:
    return sorted({int(i.split(".")[0]) for i in iids if i.split(".")[0].isdigit()})


# ------------------------------------------------------------------ 1. prepare the ops review

SYSTEM = """You are the taxonomy curator of Eko Sahayak. You prepare an operations team's review of a tree of real
phone-call topics between Eko RMs (relationship managers) and CSPs (shopkeepers offering Eko banking services: AePS,
DMT, wallet, bank-scheme enrolments). The tree is use case > sub-case > sub-sub-case (leaf). ACCEPTED leaves came
from the first reviewed calls; PROPOSED leaves were added while placing newer calls. Each leaf becomes part of a
use-case card that a phone agent follows, so the question for every PROPOSED leaf is: would the agent handle these
calls the same way as an existing leaf, the same way as some other proposed leaves, or differently?

For EVERY proposed leaf choose exactly one decision:
- merge_existing: the same situation as an ACCEPTED leaf, or close enough that the agent would ask the same details
  and take the same end step. Give that accepted leaf's id in "into". Prefer the accepted leaf of the same use case.
- merge_proposed: belongs with one or more other PROPOSED leaves (none of them fits an accepted leaf) and together
  they are one new situation. Give every member the same short snake_case "group" key and a "group_label". A group
  has at least 2 members.
- new: a genuinely distinct situation that needs different handling (different details, different end step, a
  different team). Keep it.
- drop: no real business content (personal chat, wrong number, staff-only instructions with no CSP issue) or too
  vague to be a topic; if its calls belong somewhere, give that accepted leaf in "into".
Prefer fewer branches: merge whenever the handling would be the same; a leaf with 1-2 calls that is a variant of an
existing topic is merged, not kept. Keep a leaf only when the handling clearly differs. Judge from the paths,
descriptions and example summaries; never invent leaves or ids.

Work in this order for each proposed leaf:
1. First look at the ACCEPTED leaves, starting with the same use case. A question about the status, progress or
   details of a topic an accepted leaf already covers (asking where it stands, asking for the figures, a reminder
   about it) is the same handling: merge_existing. Internal or staff-side variants of an accepted topic (an RM or
   the bank planning or reviewing the same thing) also merge into that accepted leaf.
2. Only if no accepted leaf fits, look for other PROPOSED leaves with the same handling, in any use case (a group
   may join leaves from different use cases when the agent would treat the calls the same).
3. drop is for leaves with nothing an agent could act on AND no accepted leaf that would take them. A vague or
   "contact me elsewhere" leaf whose calls sit with an accepted follow-up topic is drop with that leaf in "into".
4. new is for a situation with a clearly different outcome (a different team, an escalation the others do not
   need, a complaint about a person, a technical failure the workaround of a similar leaf does not fix).

Answer with ONLY this JSON:
{"suggestions": [{"id": "<proposed leaf id>", "decision": "merge_existing|merge_proposed|new|drop",
  "into": "<accepted leaf id or empty>", "group": "<key or empty>", "group_label": "<label or empty>",
  "why": "<= 20 words: the handling that is the same or different"}],
 "summary": "<= 60 words on the overall picture"}
One suggestion per proposed leaf id, in any order."""


def review_prompt(t: dict, rows: dict, only: set | None = None) -> str:
    def ex(iids):
        return [rows[i]["summary"] for i in iids if i in rows][:EXAMPLES_PER_LEAF]
    acc = [{"id": k, "path": v["path"], "description": v["description"], "calls": len(_calls(v["instances"])),
            "examples": ex(v["instances"])} for k, v in accepted_leaves(t).items()]
    prop = [{"id": k, "path": v["path"], "description": v["description"], "calls": len(_calls(v["instances"])),
             "examples": ex(v["instances"])} for k, v in proposed_leaves(t).items()
            if (only is None or k in only) and not v["use_case"].startswith("not_business")]
    return (f"ACCEPTED leaves ({len(acc)}):\n" + "\n".join(json.dumps(a, ensure_ascii=False) for a in acc) +
            f"\n\nPROPOSED leaves ({len(prop)}):\n" + "\n".join(json.dumps(p, ensure_ascii=False) for p in prop))


def cli_drafter(model: str = "opus", timeout: int = 1800):
    """Ask the Claude CLI (laptop only) for a JSON answer, after the timing lock is free."""
    def draft(system: str, prompt: str) -> tuple[dict, str]:
        from .learning import wait_for_timing_lock
        if not wait_for_timing_lock(lock=lock_path()):
            raise RuntimeError("timing lock held too long")
        os.environ["HARNESS_AGENT"] = "taxonomy_curator"
        from finetune.v2.common import cli_json
        return cli_json(system, prompt, model=model, timeout=timeout)
    return draft


def normalise(raw: list[dict], t: dict, only: set | None = None) -> tuple[list[dict], list[str]]:
    """One valid suggestion per proposed leaf (code checks what the model said): unknown ids dropped, a merge into a
    leaf that is not accepted -> its problem is listed and it becomes 'new', a group of one -> 'new'."""
    acc, prop = accepted_leaves(t), proposed_leaves(t)
    want = {k for k, v in prop.items() if (only is None or k in only) and not v["use_case"].startswith("not_business")}
    problems, out, seen = [], {}, set()
    for k, v in prop.items():      # no business content by definition: dropped in code, never asked
        if (only is None or k in only) and v["use_case"].startswith("not_business"):
            out[k] = {"id": k, "decision": "drop", "into": "", "group": "", "group_label": "",
                      "why": "not_business branch: no Eko business content (code)"}
            seen.add(k)
    for s in raw:
        k = str(s.get("id") or "")
        if k not in want or k in seen:
            problems.append(f"{k or '?'}: {'not a proposed leaf to decide' if k not in want else 'given twice'}")
            continue
        seen.add(k)
        d = s.get("decision") if s.get("decision") in KINDS else "new"
        into, group, label = str(s.get("into") or ""), str(s.get("group") or ""), str(s.get("group_label") or "")
        if d == "merge_existing" and into not in acc:
            problems.append(f"{k}: merge into {into!r}, not an accepted leaf -> new")
            d, into = "new", ""
        if d == "drop" and into and into not in acc:
            problems.append(f"{k}: drop into {into!r}, not an accepted leaf -> drop without a target")
            into = ""
        if d == "merge_proposed" and not group:
            d = "new"
        out[k] = {"id": k, "decision": d, "into": into if d in ("merge_existing", "drop") else "",
                  "group": re.sub(r"[^a-z0-9_]", "_", group.lower())[:60] if d == "merge_proposed" else "",
                  "group_label": label if d == "merge_proposed" else "", "why": str(s.get("why") or "")[:200]}
    sizes = collections.Counter(s["group"] for s in out.values() if s["decision"] == "merge_proposed")
    for s in out.values():
        if s["decision"] == "merge_proposed" and sizes[s["group"]] < 2:
            problems.append(f"{s['id']}: group {s['group']!r} has one member -> new")
            s.update(decision="new", group="", group_label="")
    for k in sorted(want - seen):
        if k in out:
            continue
        problems.append(f"{k}: no suggestion from the model (decide it directly)")
    return [out[k] for k in sorted(out)], problems


def with_evidence(sugg: list[dict], t: dict) -> list[dict]:
    """Evidence a reviewer can check, from code: calls and instances of the leaf, example call ids, the target's
    calls, the group's members (ids only: the call text stays on the laptop and the recordings page)."""
    acc, prop = accepted_leaves(t), proposed_leaves(t)
    members = collections.defaultdict(list)
    for s in sugg:
        if s["decision"] == "merge_proposed":
            members[s["group"]].append(s["id"])
    out = []
    for s in sugg:
        p = prop[s["id"]]
        ev = {"calls": len(_calls(p["instances"])), "instances": len(p["instances"]),
              "example_calls": _calls(p["instances"])[:5], "path": p["path"]}
        if s.get("into") in acc:
            ev.update(target_path=acc[s["into"]]["path"], target_card=acc[s["into"]]["sub_case"],
                      target_calls=len(_calls(acc[s["into"]]["instances"])))
        if s["decision"] == "merge_proposed":
            ev["group_members"] = sorted(members[s["group"]])
        out.append({**s, "evidence": ev})
    return out


def suggest(t: dict, rows: dict, drafter, skill: dict, only: set | None = None) -> dict:
    """One model call for all undecided proposed leaves (merge groups need to see them together)."""
    system = (f"{SYSTEM}\n\nYour standing instructions (skill v{skill['version']}):\n{skill['text'][:5000]}")
    t0 = time.time()
    ans, model = drafter(system, review_prompt(t, rows, only))
    sugg, problems = normalise(ans.get("suggestions") or [], t, only)
    return {"suggestions": with_evidence(sugg, t), "summary": str(ans.get("summary") or "")[:600],
            "problems": problems, "model": model, "seconds": round(time.time() - t0, 1),
            "skill_version": skill["version"]}


def undecided(t: dict, decisions: dict) -> set:
    return {k for k, v in proposed_leaves(t).items() if k not in decisions and not v["use_case"].startswith("not_business")}


def prepare_main(a) -> dict:
    """After an extraction batch: suggestions with evidence for every proposed leaf ops has not decided, and which
    of them are new since the last pack (new branches from new calls)."""
    t = load_tree()
    dec = load_decisions()["decisions"]
    todo = undecided(t, dec)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
    d = OUT / "review" / stamp
    d.mkdir(parents=True, exist_ok=True)
    last = sorted(p for p in (OUT / "review").glob("*/suggestions.json") if p.parent != d)
    seen = {s["id"] for s in json.loads(last[-1].read_text())["suggestions"]} if last else set()
    res = {"stamp": stamp, "undecided": len(todo), "new_since_last_pack": sorted(todo - seen) if last else [],
           "decided_by_ops": len(dec)}
    if not a.no_cli and todo:
        out = suggest(t, instance_rows(), cli_drafter(a.model), load_skill(), todo)
        (d / "suggestions.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
        res.update(suggested=len(out["suggestions"]), problems=out["problems"],
                   counts=dict(collections.Counter(s["decision"] for s in out["suggestions"])),
                   seconds=out["seconds"])
        if a.write_page:
            res["page"] = str(render_page(d / "suggestions.json", d / "review.html"))
    (d / "pack.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
    return res


def render_page(suggestions: pathlib.Path, out: pathlib.Path) -> pathlib.Path:
    """The ops review page (finetune/review_page.py) with this pack's suggestions. Contains call summaries: it stays
    on the laptop until a person publishes it."""
    from finetune import build_tree, review_page
    tmp = OUT / "page_data"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    shutil.copy(FT / "tree.json", tmp / "tree.json")
    shutil.copy(suggestions, tmp / "proposed_merges.json")
    (tmp / "extracted").symlink_to(FT / "extracted")
    old = (review_page.DATA, build_tree.EXTRACTED)
    review_page.DATA, build_tree.EXTRACTED = tmp, FT / "extracted"
    try:
        data = json.dumps(review_page.page_data(), ensure_ascii=False).replace("<", "\\u003c")
    finally:
        review_page.DATA, build_tree.EXTRACTED = old
    template = (ROOT / "finetune" / "review_page.html").read_text()
    out.write_text(template.replace("__DATA__", data))
    return out


# ------------------------------------------------------------------ 2. ops's decisions

def load_decisions(path: pathlib.Path | None = None) -> dict:
    p = path or OUT / "decisions.json"
    return json.loads(p.read_text()) if p.exists() else {"decisions": {}, "needs_person": [], "imported": []}


def _reviews(raw) -> dict:
    """The review page's saved reviews ({id: {status, merge_into, rename, note, at}}), from an export of its
    database: a dict by id, a list of docs, or {"docs": [...]}."""
    if isinstance(raw, dict) and isinstance(raw.get("docs"), list):
        raw = raw["docs"]
    if isinstance(raw, list):
        out = {}
        for r in raw:
            d = r.get("data") if isinstance(r.get("data"), dict) else r
            k = r.get("id") or d.get("node")
            if k:
                out[str(k)] = d
        return out
    return {str(k): v for k, v in (raw or {}).items() if isinstance(v, dict)}


def decisions_from_reviews(reviews: dict, t: dict, suggestions: dict | None = None) -> dict:
    """Ops's saved reviews -> decisions build_cards understands ({leaf: {decision, into, group, group_label,
    rename, note, at}}). Only what a person clearly decided becomes a decision:
    - Merge into an accepted leaf -> merge_existing;
    - Merge into a proposed leaf -> merge_proposed with it, if that leaf is itself decided (kept or merged); the
      chain is followed to its end;
    - Approve on a proposed leaf -> keep it (new) when the suggestion was 'new' or there was none; when the
      suggestion was a merge or a drop, Approve is ambiguous (the branch or the suggestion?) -> asked, not applied;
    - Needs change with only a new name -> keep it under the new name; with a note -> for a person, not applied;
    - reviews of accepted leaves, sub-cases and use cases: Approve changes nothing; anything else is for a person.
    Returns {"decisions", "needs_person": [{id, why}], "approved_as_is": [ids]}."""
    acc, prop = accepted_leaves(t), proposed_leaves(t)
    sugg = suggestions or {}
    dec, person, as_is = {}, [], []

    def stamp(r):
        return {"at": r.get("at"), "note": (r.get("note") or "")[:500]}

    for k, r in sorted(reviews.items()):
        st = r.get("status")
        if not st:
            continue
        if k not in prop:
            if st == "approve":
                as_is.append(k)
            else:
                person.append({"id": k, "why": f"{st} on an accepted branch or a use case / sub-case: a person "
                                               f"changes the accepted tree"})
            continue
        if st == "merge":
            tgt = r.get("merge_into") or ""
            if tgt in acc:
                dec[k] = {"decision": "merge_existing", "into": tgt, "group": "", "group_label": "", **stamp(r)}
            elif tgt not in prop:
                person.append({"id": k, "why": f"merge into an unknown branch {tgt!r}"})
            continue          # proposed -> proposed: resolved below, once the targets are known
        if st == "approve":
            s = (sugg.get(k) or {}).get("decision")
            if s in (None, "new"):
                dec[k] = {"decision": "new", "into": "", "group": "", "group_label": "", **stamp(r)}
            else:
                person.append({"id": k, "why": f"Approve while the suggestion was {s}: approve the branch as it is, "
                                               f"or the suggestion? Ask ops; not applied"})
            continue
        if st == "change":
            if (r.get("note") or "").strip():
                person.append({"id": k, "why": "change request with a note (split, move, reword): a person applies it"})
            elif (r.get("rename") or "").strip():
                dec[k] = {"decision": "new", "into": "", "group": "", "group_label": "",
                          "rename": r["rename"].strip()[:120], **stamp(r)}
            else:
                person.append({"id": k, "why": "change request without a name or a note"})
            continue
        person.append({"id": k, "why": f"unknown review status {st!r}"})
    # proposed -> proposed merges: follow the chain to a leaf that is kept (or already merged elsewhere)
    links = {k: r["merge_into"] for k, r in reviews.items() if k in prop and r.get("status") == "merge"
             and r.get("merge_into") in prop}
    groups = collections.defaultdict(list)
    for k in links:
        seen, cur = [k], links[k]
        while cur in links and cur not in seen:
            seen.append(cur)
            cur = links[cur]
        if cur in seen:
            person.append({"id": k, "why": "merge chain goes round in a circle"})
        elif cur in dec and dec[cur]["decision"] == "merge_existing":
            dec[k] = {**dec[cur], **stamp(reviews[k]), "via": cur}
        elif cur in dec and dec[cur]["decision"] in ("new", "merge_proposed"):
            groups[cur].append(k)
        else:
            person.append({"id": k, "why": f"merged into {cur}, which ops has not decided yet: decide that branch "
                                           f"first; not applied"})
    for root, mem in groups.items():
        allm = sorted({root, *mem})
        old = {(sugg.get(m) or {}).get("group") for m in allm}
        key = old.pop() if len(old) == 1 and None not in old and "" not in old else prop[root]["sub_case"]
        label = dec[root].get("rename") or prop[root]["sub_case_label"]
        for m in allm:
            dec[m] = {**dec.get(m, {}), "decision": "merge_proposed", "into": "", "group": key, "group_label": label,
                      **stamp(reviews.get(m, {}))}
    return {"decisions": dec, "needs_person": person, "approved_as_is": as_is}


# ------------------------------------------------------------------ 3. the change set

@contextlib.contextmanager
def _build_cards_on(ft: pathlib.Path, decisions: dict):
    """finetune.build_cards.nodes() reading this tree and exactly these ops decisions (no file of the owner's
    checkout is read for the decisions)."""
    from finetune import build_cards as bc
    old = (bc.FT, bc.CALLS, bc._ops)
    bc.FT, bc.CALLS = ft, ft / "dataset" / "calls"
    bc._ops = lambda: json.loads(json.dumps(decisions))
    try:
        yield bc
    finally:
        bc.FT, bc.CALLS, bc._ops = old


def nodes_with(decisions: dict, ft: pathlib.Path | None = None) -> dict:
    with _build_cards_on(ft or FT, decisions) as bc:
        return bc.nodes()


def _member(n: dict) -> dict:
    return {"use_case": n["use_case"], "use_case_label": n["use_case_label"], "label": n["label"],
            "calls": n["calls"], "instances": n["n_instances"], "low_data": n["low_data"], "direction": n["direction"],
            "leaves": n["leaves"], "proposed_leaves": n["proposed_leaves"]}


def _git_decisions(root: pathlib.Path) -> dict:
    p = root / DECISIONS_GIT
    return json.loads(p.read_text())["decisions"] if p.exists() else {}


def build_change_set(new: dict, root: pathlib.Path = ROOT, ft: pathlib.Path | None = None,
                     generate=None, today: str | None = None) -> dict:
    """The tree and card changes that follow from ops's decisions `new` ({leaf: decision}), on top of the decisions
    already committed (finetune/tree_decisions.json at `root`). Nothing is written: returns
    {"changes": [{path, before, after}], "cards": {card: what}, "re_review", "retired", "new_cards", "stubs",
     "untraced", "decided"}. `generate(node) -> card content` fills new cards (Opus, cards_gen.generate_one)."""
    from finetune.build_cards import REVIEWED
    from .learning import dump_like
    today = today or dt.date.today().isoformat()
    applied = _git_decisions(root)
    key = lambda d: tuple(str((d or {}).get(x) or "") for x in ("decision", "into", "group", "group_label", "rename"))  # noqa: E731
    fresh = {k: v for k, v in new.items() if key(applied.get(k)) != key(v)}
    after_dec = {**applied, **fresh}
    before_n, after_n = nodes_with(applied, ft), nodes_with(after_dec, ft)
    renames = {k: v["rename"] for k, v in after_dec.items() if v.get("rename")}
    for n in after_n.values():          # a kept leaf renamed by ops names its card
        if n["source"] == "proposed" and len(n["proposed_leaves"]) == 1 and n["proposed_leaves"][0] in renames:
            n["label"] = renames[n["proposed_leaves"][0]]
    gen_before = read(root, GENERATED)
    cards = json.loads(gen_before or "{}")
    rev = json.loads(read(root, REVIEWED_CARDS) or "{}")
    rev_of = {n: cid for cid, c in rev.items() if isinstance(c, dict) for n in c.get("nodes") or [cid]}
    what, re_review, retired, new_cards, stubs, untraced = {}, [], [], [], [], []
    for cid in sorted(set(before_n) | set(after_n)):
        b, a = before_n.get(cid), after_n.get(cid)
        if b and a and _member(b) == _member(a):
            continue
        touched_leaves = set((b or {}).get("proposed_leaves", [])) ^ set((a or {}).get("proposed_leaves", [])) | \
            {x for x in (a or {}).get("proposed_leaves", []) if x in fresh and x in renames}
        if not touched_leaves & set(fresh):
            untraced.append(cid)
            continue
        if cid in REVIEWED or cid in rev_of:
            re_review.append({"card": rev_of.get(cid, REVIEWED.get(cid, cid)), "node": cid,
                              "leaves_changed": sorted(touched_leaves)})
            continue
        if a is None:
            if cid in cards and cards[cid].get("status") != "RETIRED":
                cards[cid] = {**cards[cid], "status": "RETIRED", "_review_needed": f"taxonomy curator {today}: node "
                              f"merged away or dropped by the ops review"}
                retired.append(cid)
                what[cid] = "RETIRED (merged away or dropped by ops)"
            continue
        if cid in cards:
            old = cards[cid]
            ch = [f"{k}: {old.get(k)} -> {v}" for k, v in _member(a).items()
                  if old.get(k) != v and k not in ("leaves", "proposed_leaves")]
            ch += [f"proposed_leaves {sorted(set(old.get('proposed_leaves') or []) ^ set(a['proposed_leaves']))}"] \
                if sorted(old.get("proposed_leaves") or []) != sorted(a["proposed_leaves"]) else []
            cards[cid] = {**old, **_member(a), "status": "DRAFT",
                          "_review_needed": f"taxonomy curator {today}: leaves changed by the ops review; content "
                                            f"may need regenerating (build_cards generate)"}
            what[cid] = "; ".join(ch)[:400] + " -> DRAFT"
        else:
            content = generate(a) if generate else None
            card = {"id": cid, "status": "DRAFT", **_member(a), "not_for_agent": a.get("not_for_agent", "")}
            if content:
                card.update({k: content.get(k) for k in ("title", "summary", "csp_says", "details", "end_step",
                                                          "end_note", "agent_does", "handover", "never_say",
                                                          "outbound", "data_note")})
                card.update(_model=content.get("_model"), _generated=today)
            else:
                card["_needs_content"] = True
                stubs.append(cid)
            cards[cid] = card
            new_cards.append(cid)
            what[cid] = "new card (DRAFT)" + ("" if content else ", NO CONTENT YET (stub)")
    changes = []
    if what:
        changes.append({"path": GENERATED, "before": gen_before, "after": dump_like(gen_before, cards)})
    if fresh:
        dbefore = read(root, DECISIONS_GIT)
        doc = {"_doc": "Ops decisions on the proposed branches of the use-case tree, applied by the taxonomy curator "
                       "after ops decided (docs/TAXONOMY_CURATOR.md). build_cards reads them through "
                       "data/finetune/ops_decisions.json (python -m harness.curator sync-tree). No notes, no call text.",
               "decisions": {k: {x: v.get(x, "") for x in ("decision", "into", "group", "group_label", "rename")
                                 if v.get(x) or x == "decision"} | {"decided_at": v.get("at") or ""}
                             for k, v in sorted(after_dec.items())}}
        changes.append({"path": DECISIONS_GIT, "before": dbefore, "after": json.dumps(doc, ensure_ascii=False, indent=1) + "\n"})
    return {"changes": changes, "cards": what, "re_review": re_review, "retired": retired, "new_cards": new_cards,
            "stubs": stubs, "untraced": untraced, "decided": sorted(fresh)}


def read(root: pathlib.Path, rel: str) -> str | None:
    p = root / rel
    return p.read_text(encoding="utf-8") if p.exists() else None


class CuratorRefused(Exception):
    pass


def propose(cs: dict, *, decisions: dict, skill: dict | None = None, source: str = "", proposer: str = "taxonomy_curator") -> dict:
    """Store the change set as ONE proposal in the learning agent's store. Refused (nothing stored) when a card has
    no content yet, when a touched card cannot be traced to an ops decision, or when a leaf in it has no ops
    decision. The tier is tiers.classify's, raised to medium if lower."""
    from app.learning import store, tiers
    from .versions import version
    if not cs["changes"]:
        raise CuratorRefused("nothing to change")
    if cs["stubs"]:
        raise CuratorRefused(f"cards without content: {cs['stubs']} (run with --generate new)")
    if cs["untraced"]:
        raise CuratorRefused(f"cards changed without an ops decision behind them: {cs['untraced']}")
    missing = [k for k in cs["decided"] if k not in decisions]
    if missing:
        raise CuratorRefused(f"leaves without an ops decision: {missing}")
    same = store.find_same(cs["changes"])
    if same:
        return same
    t = tiers.classify(cs["changes"])
    if t["tier"] == "refused":
        raise CuratorRefused("; ".join(t["reasons"]))
    tier, reasons = t["tier"], list(t["reasons"])
    if tiers.RANK[tier] < tiers.RANK[MIN_TIER]:
        tier, reasons = MIN_TIER, reasons + [f"{MIN_TIER}: a change to the tree or cards by an agent is at least medium"]
    skill = skill or load_skill()
    try:
        ver = version("taxonomy_curator")
    except Exception:  # noqa: BLE001
        ver = "?"
    n = len(cs["decided"])
    return store.create({
        "kind": "taxonomy_change", "tier": tier, "base_tier": tier, "tier_reasons": reasons,
        "title": f"Ops review: {n} branch decision{'s' * (n != 1)} -> {len(cs['cards'])} card(s) changed",
        "rationale": "Ops decided these proposed branches on the review page; the curator applied exactly those "
                     "decisions to the tree and the cards. Touched cards are DRAFT until reviewed.",
        "changes": cs["changes"], "diff": tiers.unified_diff(cs["changes"]),
        "evidence": {"ops_decisions": {k: {x: decisions[k].get(x) for x in ("decision", "into", "group", "rename")
                                           if decisions[k].get(x)} for k in cs["decided"]},
                     "cards": cs["cards"], "re_review": cs["re_review"], "retired": cs["retired"],
                     "new_cards": cs["new_cards"], "source": source},
        "cycle": dt.date.today().isoformat(), "proposer": proposer, "agent_version": ver,
        "skill_version": skill["version"], "status": "proposed"})


def decisions_main(a) -> dict:
    """When ops saves review decisions: import them, build the change set, store one proposal (unless --dry-run)."""
    from app.learning import tiers
    t = load_tree()
    raw = json.loads(pathlib.Path(a.reviews).read_text())
    sugg = _current_suggestions()
    got = decisions_from_reviews(_reviews(raw), t, sugg)
    state = load_decisions()
    state["decisions"].update(got["decisions"])
    state["needs_person"] = got["needs_person"]
    state["imported"].append({"at": time.time(), "file": str(a.reviews), "decisions": len(got["decisions"]),
                              "needs_person": len(got["needs_person"])})
    gen = None
    if a.generate != "none":
        gen = _generator()
    cs = build_change_set(state["decisions"], ROOT, FT, generate=gen)
    res = {"decisions": len(got["decisions"]), "needs_person": got["needs_person"], "cards": cs["cards"],
           "re_review": cs["re_review"], "stubs": cs["stubs"], "untraced": cs["untraced"],
           "tier": tiers.classify(cs["changes"])["tier"] if cs["changes"] else None}
    if not a.dry_run:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "decisions.json").write_text(json.dumps(state, ensure_ascii=False, indent=1))
        try:
            p = propose(cs, decisions=state["decisions"], source=str(a.reviews))
            res["proposal"] = {"id": p["id"], "tier": p["tier"], "status": p["status"]}
        except CuratorRefused as e:
            res["refused"] = str(e)
    return res


def _current_suggestions() -> dict:
    """The suggestions ops saw: the newest review pack, else data/finetune/proposed_merges.json."""
    packs = sorted((OUT / "review").glob("*/suggestions.json"))
    p = packs[-1] if packs else FT / "proposed_merges.json"
    return {s["id"]: s for s in json.loads(p.read_text())["suggestions"]} if p.exists() else {}


def _generator():
    """Card content for a new node: cards_gen.generate_one (Claude CLI, Opus) on the laptop's data."""
    from finetune import cards_gen
    from .learning import wait_for_timing_lock
    cards_gen.CALLS, cards_gen.EXTRACTED = FT / "dataset" / "calls", FT / "extracted"
    slots = json.loads(read(ROOT, "app/cards/slots.json") or "{}")

    def gen(node):
        if not wait_for_timing_lock(lock=lock_path()):
            raise RuntimeError("timing lock held too long")
        os.environ["HARNESS_AGENT"] = "taxonomy_curator"
        with _build_cards_on(FT, load_decisions()["decisions"]):
            return cards_gen.generate_one(node, slots)
    return gen


# ------------------------------------------------------------------ what the voice agent would see

AGENT_BLIND = {"calls", "instances", "low_data", "leaves", "proposed_leaves", "direction"}   # + "_" fields: never read by the agent


def agent_view(gen_text: str | None, rev_text: str | None) -> tuple[dict, str]:
    """The cards as the voice agent loads them (app.cards.load on a scratch copy) without the fields it never reads,
    and the identification menu."""
    import tempfile
    from app import cards as C
    with tempfile.TemporaryDirectory() as d:
        d = pathlib.Path(d)
        for name, text in (("generated.json", gen_text), ("reviewed.json", rev_text)):
            if text is not None:
                (d / name).write_text(text, encoding="utf-8")
        old = (C.DIR, dict(C._cache))
        C.DIR = d
        C._cache.update(mtime=None, cards={}, node_to_card={})
        try:
            cards = {k: {f: v for f, v in c.items() if f not in AGENT_BLIND and not f.startswith("_")}
                     for k, c in C.load().items()}
            menu = C.menu()
        finally:
            C.DIR = old[0]
            C._cache.clear()
            C._cache.update(old[1])
    return cards, menu


def agent_impact(cs: dict, root: pathlib.Path = ROOT, cases: list[dict] | None = None) -> dict:
    """Deterministic spot check of a change set: which cards change for the voice agent (not only in metadata), whether
    the identification menu changes, and which card-test cases are about a card that changes or disappears. A card
    whose agent view is unchanged cannot change a card-test result."""
    gen_b = read(root, GENERATED)
    gen_a = next((c["after"] for c in cs["changes"] if c["path"] == GENERATED), gen_b)
    rev = read(root, REVIEWED_CARDS)
    (vb, mb), (va, ma) = agent_view(gen_b, rev), agent_view(gen_a, rev)
    changed = sorted(k for k in set(vb) & set(va) if vb[k] != va[k])
    gone, added = sorted(set(vb) - set(va)), sorted(set(va) - set(vb))
    status_only = [k for k in changed if {f for f in set(vb[k]) | set(va[k]) if vb[k].get(f) != va[k].get(f)} <= {"status"}]
    hit = [c["id"] for c in cases or [] if c.get("card") in set(changed) | set(gone)]
    return {"cards_touched": len(cs["cards"]), "agent_view_changed": changed, "status_only": status_only,
            "gone_for_agent": gone, "new_for_agent": added, "menu_changed": mb != ma,
            "card_test_cases_on_changed_or_gone_cards": hit}


# ------------------------------------------------------------------ measures

def structure_match(got: dict, expected: dict, ids=None) -> dict:
    """Does a suggestion keep the structure of the expected one (the earlier Opus suggestion, or later ops's
    decision)? Same kind of decision AND the same parent: merge_existing -> the same card (sub-case of the target
    leaf); merge_proposed -> the same group (Jaccard of the members >= 0.5); new / drop -> the kind alone.
    got/expected: {leaf: {decision, into, into_card?, group_members?}}."""
    ids = sorted(ids if ids is not None else expected)
    rows, kind_ok, match = [], 0, 0
    for k in ids:
        e, g = expected[k], got.get(k)
        if not g:
            rows.append({"id": k, "kind": False, "match": False, "why": "no suggestion"})
            continue
        kok = g["decision"] == e["decision"]
        ok = kok
        if kok and e["decision"] == "merge_existing":
            ok = bool(e.get("into_card")) and g.get("into_card") == e.get("into_card")
        elif kok and e["decision"] == "merge_proposed":
            a, b = set(e.get("group_members") or [k]), set(g.get("group_members") or [k])
            ok = len(a & b) / max(len(a | b), 1) >= 0.5
        kind_ok += kok
        match += ok
        rows.append({"id": k, "kind": kok, "match": ok, "expected": e["decision"], "got": g["decision"]})
    n = len(ids) or 1
    return {"n": len(ids), "structure_match": round(match / n, 3), "kind_match": round(kind_ok / n, 3), "rows": rows}


def as_structure(sugg: list[dict], t: dict) -> dict:
    acc = accepted_leaves(t)
    members = collections.defaultdict(list)
    for s in sugg:
        if s["decision"] == "merge_proposed":
            members[s["group"]].append(s["id"])
    return {s["id"]: {"decision": s["decision"], "into": s.get("into") or "",
                      "into_card": acc.get(s.get("into") or "", {}).get("sub_case", ""),
                      **({"group_members": sorted(members[s["group"]])} if s["decision"] == "merge_proposed" else {})}
            for s in sugg}


def agreement_main() -> dict:
    """Agreement of the curator's suggestions with ops's decisions on the proposed branches (target >= 85%).
    Not measurable until ops has decided."""
    t = load_tree()
    dec = load_decisions()["decisions"]
    if not dec:
        return {"ops_agreement": "not measurable yet: ops has not reviewed the tree"}
    sugg = list(_current_suggestions().values())
    exp = as_structure([{"id": k, **v} for k, v in dec.items()], t)
    return {k: v for k, v in structure_match(as_structure(sugg, t), exp).items() if k != "rows"}


def sync_tree() -> dict:
    """Decisions whose proposal is committed -> data/finetune/ops_decisions.json (what build_cards reads), keeping
    ops's notes from the import. Undecided or not-yet-approved decisions are never written."""
    from app.learning import store
    done = {}
    for p in store.listing("committed"):
        if p["kind"] == "taxonomy_change":
            done.update(store.get(p["id"])["evidence"].get("ops_decisions") or {})
    if not done:
        return {"written": 0}
    full = load_decisions()["decisions"]
    out_p = FT / "ops_decisions.json"
    cur = json.loads(out_p.read_text()) if out_p.exists() else {}
    if out_p.exists():
        shutil.copy(out_p, out_p.with_suffix(f".before-{int(time.time())}.json"))
    for k, v in done.items():
        cur[k] = {"decision": v["decision"], "into": v.get("into", ""), "group": v.get("group", ""),
                  "group_label": full.get(k, {}).get("group_label", ""), "note": full.get(k, {}).get("note", "")}
    out_p.write_text(json.dumps(cur, ensure_ascii=False, indent=1))
    return {"written": len(done)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prepare", "decisions", "agreement", "sync-tree", "status"])
    ap.add_argument("reviews", nargs="?")
    ap.add_argument("--no-cli", action="store_true")
    ap.add_argument("--write-page", action="store_true")
    ap.add_argument("--model", default="opus")
    ap.add_argument("--generate", choices=["none", "new"], default="new")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.cmd == "prepare":
        r = prepare_main(a)
    elif a.cmd == "decisions":
        if not a.reviews:
            sys.exit("decisions needs the exported reviews file")
        r = decisions_main(a)
    elif a.cmd == "agreement":
        r = agreement_main()
    elif a.cmd == "sync-tree":
        r = sync_tree()
    else:
        t = load_tree()
        dec = load_decisions()
        r = {"skill_version": load_skill()["version"], "proposed_leaves": len(t["proposed"]),
             "decided_by_ops": len(dec["decisions"]), "needs_person": len(dec["needs_person"]),
             "timing_lock_held": lock_path().exists(), "data": str(DATA)}
    print(json.dumps(r, indent=1, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
