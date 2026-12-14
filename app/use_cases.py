"""The use-case tree from real RM calls (app/use_case_tree.json, written by finetune/export_app_tree.py).

The recordings review places each matter of a call in this tree at any depth, or proposes a new branch when nothing
fits. The voice agent's own categories (taxonomy.py) are separate and unchanged.
"""
import json
import os
from functools import lru_cache

TREE_FILE = os.path.join(os.path.dirname(__file__), "use_case_tree.json")
MAX_PER_CALL = 8


@lru_cache(maxsize=1)
def tree() -> list[dict]:
    with open(TREE_FILE, encoding="utf-8") as f:
        return json.load(f)["use_cases"]


@lru_cache(maxsize=1)
def nodes() -> dict[str, list[dict]]:
    """Every node, by id and by its short code ("2", "2.1", "2.1.3"), -> its path from the top."""
    out = {}
    for i, u in enumerate(tree(), 1):
        out[u["id"]] = out[f"{i}"] = [u]
        for j, s in enumerate(u["sub_cases"], 1):
            out[s["id"]] = out[f"{i}.{j}"] = [u, s]
            for k, ss in enumerate(s["sub_sub_cases"], 1):
                out[ss["id"]] = out[f"{i}.{j}.{k}"] = [u, s, ss]
    return out


def outline() -> str:
    """The tree for a prompt, by short code: descriptions only where they help placing (reviewed upper levels)."""
    tag = lambda n: " (proposed)" if n.get("proposed") else ""
    lines = []
    for i, u in enumerate(tree(), 1):
        lines.append(f"{i} {u['label']}{tag(u)}" + (f" - {u['description']}" if u.get("description") else ""))
        for j, s in enumerate(u["sub_cases"], 1):
            desc = f" - {s['description']}" if s.get("description") and not s.get("proposed") else ""
            lines.append(f"  {i}.{j} {s['label']}{tag(s)}{desc}")
            lines.extend(f"    {i}.{j}.{k} {ss['label']}{tag(ss)}" for k, ss in enumerate(s["sub_sub_cases"], 1))
    return "\n".join(lines)


def top_level() -> list[dict]:
    return [{"id": u["id"], "label": u["label"]} for u in tree()]


def _labels(path: list[dict]) -> list[str]:
    return [n["label"] for n in path if n["label"].lower() != "general"]


def clean(items) -> list[dict]:
    """A model's use cases, safe to store: each one a known node, or a proposed branch with a short label."""
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        summary = str(it.get("summary") or "").strip()[:300]
        path = nodes().get(str(it.get("node") or "").strip())
        if path:
            out.append({"node": path[-1]["id"], "top": path[0]["id"], "path": _labels(path),
                        "proposed": any(n.get("proposed") for n in path), "new": False, "summary": summary})
            continue
        label = str(it.get("proposed_label") or "").strip()[:80]
        if not label:
            continue
        parent = nodes().get(str(it.get("proposed_under") or "").strip()) or []
        out.append({"node": None, "top": parent[0]["id"] if parent else None, "path": _labels(parent) + [label],
                    "proposed": True, "new": True, "summary": summary})
    return out[:MAX_PER_CALL]
