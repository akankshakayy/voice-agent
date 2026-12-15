"""Suggest how to fold the proposed tree branches into a reviewable list, for the ops review of the use-case tree.

Reads data/finetune/tree.json (the 41 accepted sub-sub-cases and the proposed ones) with up to 3 example summaries
each, and asks Claude (Opus, through the user's CLI) to sort every proposed branch into one of:
  merge_existing  it is the same situation as an existing branch: merge into that branch
  merge_proposed  it belongs with other proposed branches: together they become one new branch (given a name)
  new             it is a real, distinct situation: keep as a new branch
  drop            no business content or too vague to be a branch (its calls go to the nearest general branch)
Writes data/finetune/proposed_merges.json. Suggestions only: a person decides on the review page.

    .venv/bin/python -m finetune.suggest_merges
"""
import json
import pathlib
import subprocess
import tempfile

from .build_tree import instances
from .extract_calls import _cli_env

DATA = pathlib.Path("data/finetune")
OUT = DATA / "proposed_merges.json"

SYSTEM = """You help an operations team review a tree of real phone-call topics between Eko RMs (relationship
managers) and CSPs (shopkeepers offering Eko banking services). The tree has use case > sub-case > sub-sub-case
(leaf). Some leaves are ACCEPTED (made from the first 66 calls) and many are PROPOSED (added while placing 425 more
calls). Your job: for every PROPOSED leaf, suggest what the reviewers should do so the tree stays small and useful.

Decisions:
- merge_existing: same situation as an ACCEPTED leaf (or close enough that a phone agent would handle it the same
  way). Give that leaf's id in "into".
- merge_proposed: belongs with one or more other PROPOSED leaves; together they should become ONE new leaf. Give
  the group a short snake_case key in "group" (same key for every member) and a label in "group_label".
- new: a genuinely distinct situation worth its own leaf (handled differently by the agent). Keep it.
- drop: no real business content, or too vague to be a topic; say where its calls should go in "into" if anywhere.
Prefer fewer branches: merge when the agent's handling would be the same. Keep a separate leaf only when the RM's
handling clearly differs. Judge from the descriptions and the example summaries.

Answer with ONLY this JSON, no other text:
{"suggestions": [{"id": "<proposed leaf id>", "decision": "merge_existing|merge_proposed|new|drop",
  "into": "<accepted leaf id or empty>", "group": "<key or empty>", "group_label": "<label or empty>",
  "why": "<= 20 words"}],
 "summary": "<= 60 words on the overall picture>"}
Give exactly one suggestion per proposed leaf id."""


def main():
    t = json.loads((DATA / "tree.json").read_text())
    rows = {r["iid"]: r for r in instances()}

    def ex(iids):
        return [rows[i]["summary"] for i in iids if i in rows][:3]
    accepted, proposed = [], []
    for u in t["tree"]["use_cases"]:
        for s in u["sub_cases"]:
            for x in s["sub_sub_cases"]:
                accepted.append({"id": x["id"], "path": f"{u['label']} > {s['label']} > {x['label']}",
                                 "description": x["description"], "calls": len(x["instances"]),
                                 "examples": ex(x["instances"])})
    for p in t["proposed"]:
        proposed.append({"id": p["id"], "path": f"{p['use_case_label']} > {p['sub_case']['label']} > {p['label']}",
                         "description": p["description"], "calls": len(p["instances"]), "examples": ex(p["instances"])})
    prompt = (f"ACCEPTED leaves ({len(accepted)}):\n" + "\n".join(json.dumps(a, ensure_ascii=False) for a in accepted)
              + f"\n\nPROPOSED leaves ({len(proposed)}):\n"
              + "\n".join(json.dumps(p, ensure_ascii=False) for p in proposed))
    cmd = ["claude", "-p", "--model", "opus", "--effort", "high", "--output-format", "json",
           "--no-session-persistence", "--tools", "", "--system-prompt", SYSTEM]
    with tempfile.TemporaryDirectory() as cwd:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=1800, env=_cli_env(), cwd=cwd)
    res = json.loads(r.stdout) if r.stdout.strip().startswith("{") else {}
    text = str(res.get("result") or "")
    if r.returncode != 0 or res.get("is_error") or "{" not in text:
        raise SystemExit(f"claude CLI failed: {text[:300] or r.stderr[:300]}")
    out = json.loads(text[text.index("{"):text.rindex("}") + 1])
    ids = {p["id"] for p in proposed}
    got = {s["id"] for s in out["suggestions"]}
    acc_ids = {a["id"] for a in accepted}
    bad = [s["id"] for s in out["suggestions"] if s["decision"] == "merge_existing" and s.get("into") not in acc_ids]
    if ids - got or bad:
        print(f"warning: missing {sorted(ids - got)}; merge into unknown leaf: {bad}")
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1))
    from collections import Counter
    print(Counter(s["decision"] for s in out["suggestions"]), "groups:",
          len({s["group"] for s in out["suggestions"] if s["decision"] == "merge_proposed"}))
    print(out.get("summary"))


if __name__ == "__main__":
    main()
