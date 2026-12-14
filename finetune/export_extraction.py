"""Write data/finetune/extraction_import.json: per extracted RM recording, the Opus extraction's call summary and
its use cases as placed in the tree (data/finetune/tree.json). An admin uploads it on the recordings page, which
then shows it instead of the quick review. It holds no transcript text, but stays under data/ (not in git).

    .venv/bin/python -m finetune.export_extraction
"""
import json
import pathlib

from .build_tree import EXTRACTED, TREE

OUT = pathlib.Path("data/finetune/extraction_import.json")


def placements(t: dict) -> dict[str, str]:
    """Instance id ("908.0": recording 908, its first use case) -> tree node id."""
    out = {}
    for u in t["tree"]["use_cases"]:
        for s in u["sub_cases"]:
            for ss in s["sub_sub_cases"]:
                out.update({i: ss["id"] for i in ss.get("instances") or []})
    for p in t.get("proposed") or []:
        out.update({i: p["id"] for i in p.get("instances") or []})
    return out


def main():
    where = placements(json.loads(TREE.read_text()))
    items = {}
    for p in sorted(EXTRACTED.glob("*.json"), key=lambda p: int(p.stem)):
        d = json.loads(p.read_text())
        ext = d["extraction"]
        ucs = [{"node": where[f"{p.stem}.{k}"], "summary": u["summary"]}
               for k, u in enumerate(ext["use_cases"]) if f"{p.stem}.{k}" in where]
        items[p.stem] = {"summary": ext["call_purpose"], "use_cases": ucs,
                         "is_real_conversation": ext["is_real_conversation"], "quality_note": ext.get("quality_note"),
                         "model": d.get("model") or "opus"}
    OUT.write_text(json.dumps(items, ensure_ascii=False, indent=1))
    placed = sum(len(v["use_cases"]) for v in items.values())
    print(f"wrote {OUT}: {len(items)} recordings, {placed} use cases placed in the tree")


if __name__ == "__main__":
    main()
