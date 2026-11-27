"""Step 2 of the fine-tuning data: merge the free-text use cases from step 1 into one tree
(use case > sub-case > sub-sub-case), built only from what the calls contain.

Reads data/finetune/extracted/*.json, writes data/finetune/tree.json (the tree plus which call instance sits where)
and data/finetune/tree_review.md (counts and example calls per branch, for a person to review and rename).

    .venv/bin/python -m finetune.build_tree
"""
import collections
import json
import pathlib
import subprocess
import tempfile

from pydantic import BaseModel, Field, ValidationError

from .extract_calls import _cli_env

EXTRACTED = pathlib.Path("data/finetune/extracted")
TREE = pathlib.Path("data/finetune/tree.json")
REVIEW = pathlib.Path("data/finetune/tree_review.md")

SYSTEM = """You organise the topics of real phone calls between Eko Relationship Managers (RMs) and CSPs
(shopkeepers offering Eko's banking services) into a three-level tree: use case > sub-case > sub-sub-case.

You get a list of use-case instances. Each was described freely from one call, so the same thing is often worded
differently ("Slab target achievement", "Monthly slab reminder", "Performance target"). Build the tree from these
instances only: do not add branches that no instance needs, and do not import categories from outside.
- Merge instances that mean the same thing into one branch; keep genuinely different situations apart.
- Use cases are broad business areas; aim for a small number that cover everything. Sub-cases are distinct
  situations within a use case. Sub-sub-cases are only for a finer split that several instances, or a clearly
  different handling, justify; otherwise use a single sub-sub-case "general".
- Give every node a short English label and a one-line description a new RM would understand, and a stable
  snake_case id (sub-case ids start with their use case id, sub-sub-case ids with their sub-case id).
- Put every instance in exactly one sub-sub-case. Instances with no Eko business content go to use case
  "not_business".
- No person names, amounts or dates in labels."""


class Node(BaseModel):
    id: str
    label: str
    description: str


class SubSub(Node):
    instances: list[str] = Field(description="Instance ids, e.g. '905.0', placed in this branch")


class Sub(Node):
    sub_sub_cases: list[SubSub]


class UseCaseNode(Node):
    sub_cases: list[Sub]


class Tree(BaseModel):
    use_cases: list[UseCaseNode]
    notes: str = Field(description="Merges or splits a reviewer should double-check")


def instances() -> list[dict]:
    rows = []
    for p in sorted(EXTRACTED.glob("*.json"), key=lambda p: int(p.stem)):
        d = json.loads(p.read_text())
        for k, u in enumerate(d["extraction"]["use_cases"]):
            rows.append({"iid": f"{d['id']}.{k}", "use_case": u["use_case"], "sub_case": u["sub_case"],
                         "sub_sub_case": u["sub_sub_case"], "raised_by": u["raised_by"], "summary": u["summary"],
                         "outcome": u["outcome"]})
    return rows


def ask_claude(rows: list[dict]) -> Tree:
    prompt = "Use-case instances (one JSON per line):\n" + "\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
    cmd = ["claude", "-p", "--model", "opus", "--effort", "high", "--output-format", "json",
           "--no-session-persistence", "--tools", "", "--system-prompt", SYSTEM,
           "--json-schema", json.dumps(Tree.model_json_schema())]
    with tempfile.TemporaryDirectory() as cwd:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=1800, env=_cli_env(), cwd=cwd)
    if r.returncode != 0:
        raise SystemExit(f"claude CLI failed: {r.stderr.strip()[:500]}")
    res = json.loads(r.stdout)
    if res.get("is_error") or not res.get("structured_output"):
        raise SystemExit(f"no tree: {res.get('subtype')} {str(res.get('result'))[:500]}")
    try:
        return Tree.model_validate(res["structured_output"])
    except ValidationError as e:
        raise SystemExit(f"invalid tree: {e}")


def review_md(tree: Tree, rows: list[dict]) -> str:
    by_iid = {r["iid"]: r for r in rows}
    calls = lambda iids: sorted({i.split(".")[0] for i in iids}, key=int)
    out = [f"# Use-case tree from {len({r['iid'].split('.')[0] for r in rows})} real calls "
           f"({len(rows)} use-case instances)\n", f"Reviewer notes from the model: {tree.notes}\n"]
    for uc in sorted(tree.use_cases, key=lambda u: -sum(len(ss.instances) for s in u.sub_cases for ss in s.sub_sub_cases)):
        uc_i = [i for s in uc.sub_cases for ss in s.sub_sub_cases for i in ss.instances]
        out.append(f"\n## {uc.label} — {len(uc_i)} instances, {len(calls(uc_i))} calls  `{uc.id}`\n{uc.description}\n")
        for s in uc.sub_cases:
            s_i = [i for ss in s.sub_sub_cases for i in ss.instances]
            out.append(f"\n### {s.label} — {len(s_i)}  `{s.id}`\n{s.description}\n")
            for ss in s.sub_sub_cases:
                out.append(f"- **{ss.label}** — {len(ss.instances)} `{ss.id}`: {ss.description}")
                for i in ss.instances[:3]:
                    r = by_iid.get(i)
                    if r:
                        out.append(f"  - #{i.split('.')[0]}: {r['summary']}")
    return "\n".join(out) + "\n"


def main():
    rows = instances()
    tree = ask_claude(rows)
    placed = collections.Counter(i for u in tree.use_cases for s in u.sub_cases for ss in s.sub_sub_cases
                                 for i in ss.instances)
    missing = [r["iid"] for r in rows if r["iid"] not in placed]
    doubled = [i for i, n in placed.items() if n > 1]
    unknown = [i for i in placed if i not in {r["iid"] for r in rows}]
    TREE.write_text(json.dumps({"tree": tree.model_dump(), "missing": missing, "doubled": doubled,
                                "unknown": unknown}, ensure_ascii=False, indent=1))
    REVIEW.write_text(review_md(tree, rows))
    n_ss = sum(len(s.sub_sub_cases) for u in tree.use_cases for s in u.sub_cases)
    print(f"{len(rows)} instances -> {len(tree.use_cases)} use cases, "
          f"{sum(len(u.sub_cases) for u in tree.use_cases)} sub-cases, {n_ss} sub-sub-cases")
    print("missing", missing, "doubled", doubled, "unknown", unknown)


if __name__ == "__main__":
    main()
