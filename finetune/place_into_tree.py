"""Step 2b of the fine-tuning data: place newly extracted use-case instances into the EXISTING tree.

build_tree.py rebuilds the tree from scratch; this keeps every reviewed branch and id stable. Each new instance goes
into an existing sub-sub-case, or into a new branch under "proposed" (for a person to accept, rename or merge).
Calls with no Eko business content are counted under not_business and never proposed as new branches.

    .venv/bin/python -m finetune.place_into_tree
"""
import json
import pathlib
import subprocess
import tempfile

from pydantic import BaseModel, Field, ValidationError

from .build_tree import TREE, instances
from .extract_calls import _cli_env, cli_error

BATCH = 40

SYSTEM = """You place use-case instances from real Eko RM phone calls into an existing, reviewed tree
(use case > sub-case > sub-sub-case). Eko RMs support CSPs (shopkeepers offering Eko's banking services).

For each instance, choose the ONE existing sub-sub-case id that fits (the tree lists ids, labels and descriptions,
including branches proposed earlier). Prefer an existing branch whenever the situation is the same even if worded
differently. Only when no branch fits, propose a new one: reuse the existing use case id if the broad area fits
(else give a new snake_case use case id and label), and give a short label and one-line description for the new
sub-case and sub-sub-case ("general" if no finer split). Instances with no Eko business content go to
not_business_wrong_number or another not_business branch. No person names, amounts or dates in labels."""


class Placement(BaseModel):
    iid: str
    sub_sub_case_id: str | None = Field(description="Existing sub-sub-case id, or null when proposing a new branch")
    new_use_case_id: str | None = None
    new_use_case_label: str | None = None
    new_sub_case_label: str | None = None
    new_sub_sub_case_label: str | None = None
    new_description: str | None = None


class Placements(BaseModel):
    placements: list[Placement]


def _slug(s: str) -> str:
    return "_".join("".join(c if c.isalnum() else " " for c in s.lower()).split())[:60] or "general"


def load() -> dict:
    t = json.loads(TREE.read_text())
    t.setdefault("proposed", [])          # [{use_case_id, use_case_label, sub_case:{id,label}, id, label, description, instances}]
    t.setdefault("skipped", [])           # instance ids Claude left out last time
    return t


def placed_ids(t: dict) -> set[str]:
    done = {i for u in t["tree"]["use_cases"] for s in u["sub_cases"] for ss in s["sub_sub_cases"] for i in ss["instances"]}
    return done | {i for p in t["proposed"] for i in p["instances"]}


def outline(t: dict) -> str:
    out = []
    for u in t["tree"]["use_cases"]:
        out.append(f"{u['id']}: {u['label']}")
        for s in u["sub_cases"]:
            for ss in s["sub_sub_cases"]:
                out.append(f"  {ss['id']}: {s['label']} / {ss['label']} - {ss['description']}")
    for p in t["proposed"]:
        out.append(f"  {p['id']}: (proposed, under {p['use_case_id']}) {p['sub_case']['label']} / {p['label']} - "
                   f"{p['description']}")
    return "\n".join(out)


def ask(t: dict, rows: list[dict]) -> Placements:
    prompt = ("Existing tree (sub-sub-case id: sub-case / sub-sub-case - description):\n" + outline(t) +
              "\n\nNew instances (one JSON per line):\n" + "\n".join(json.dumps(r, ensure_ascii=False) for r in rows))
    cmd = ["claude", "-p", "--model", "opus", "--effort", "medium", "--output-format", "json",
           "--no-session-persistence", "--tools", "", "--system-prompt", SYSTEM,
           "--json-schema", json.dumps(Placements.model_json_schema())]
    with tempfile.TemporaryDirectory() as cwd:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=1200, env=_cli_env(), cwd=cwd)
    if r.returncode != 0:
        raise RuntimeError(f"claude CLI failed: {cli_error(r)}")
    res = json.loads(r.stdout)
    if res.get("is_error") or not res.get("structured_output"):
        raise RuntimeError(f"no placements: {res.get('subtype')} {str(res.get('result'))[:300]}")
    return Placements.model_validate(res["structured_output"])


def apply(t: dict, ps: Placements, asked: set[str]) -> dict:
    ss_by_id = {ss["id"]: ss for u in t["tree"]["use_cases"] for s in u["sub_cases"] for ss in s["sub_sub_cases"]}
    prop_by_id = {p["id"]: p for p in t["proposed"]}
    uc_labels = {u["id"]: u["label"] for u in t["tree"]["use_cases"]}
    n = {"existing": 0, "proposed": 0}
    for p in ps.placements:
        if p.iid not in asked:
            continue
        asked.discard(p.iid)
        if p.sub_sub_case_id in ss_by_id:
            ss_by_id[p.sub_sub_case_id]["instances"].append(p.iid)
            n["existing"] += 1
        elif p.sub_sub_case_id in prop_by_id:
            prop_by_id[p.sub_sub_case_id]["instances"].append(p.iid)
            n["proposed"] += 1
        elif p.new_sub_case_label:
            uc = _slug(p.new_use_case_id or p.new_use_case_label or "other")
            sub_id = f"{uc}_{_slug(p.new_sub_case_label)}"
            pid = f"{sub_id}_{_slug(p.new_sub_sub_case_label or 'general')}"
            if pid not in prop_by_id:
                prop_by_id[pid] = {"use_case_id": uc, "use_case_label": uc_labels.get(uc) or p.new_use_case_label or uc,
                                   "sub_case": {"id": sub_id, "label": p.new_sub_case_label}, "id": pid,
                                   "label": p.new_sub_sub_case_label or "general",
                                   "description": p.new_description or "", "instances": []}
                t["proposed"].append(prop_by_id[pid])
            prop_by_id[pid]["instances"].append(p.iid)
            n["proposed"] += 1
    t["skipped"] = sorted((set(t["skipped"]) - placed_ids(t)) | asked)
    n["skipped"] = len(asked)
    return n


def main(batch: int = BATCH) -> dict:
    t = load()
    done = placed_ids(t)              # skipped ones are retried
    rows = [r for r in instances() if r["iid"] not in done]
    total = {"existing": 0, "proposed": 0, "skipped": 0}
    for k in range(0, len(rows), batch):
        chunk = rows[k:k + batch]
        try:
            ps = ask(t, chunk)
        except (RuntimeError, ValidationError, json.JSONDecodeError, subprocess.TimeoutExpired) as e:
            print("placement failed, will retry next run:", str(e)[:200])
            break
        for key, v in apply(t, ps, {r["iid"] for r in chunk}).items():
            total[key] += v
        TREE.write_text(json.dumps(t, ensure_ascii=False, indent=1))
    print("placed", total)
    return total


if __name__ == "__main__":
    main()
