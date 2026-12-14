"""Write app/use_case_tree.json for the live recordings review: the reviewed use-case tree plus its proposed branches
(flagged), with ids, labels and descriptions only. No call ids or call text leave data/.

    .venv/bin/python -m finetune.export_app_tree
"""
import json
import pathlib

from .build_tree import TREE

APP_TREE = pathlib.Path("app/use_case_tree.json")


def build(t: dict) -> list[dict]:
    ucs = [{"id": u["id"], "label": u["label"], "description": u["description"],
            "sub_cases": [{"id": s["id"], "label": s["label"], "description": s["description"],
                           "sub_sub_cases": [{"id": ss["id"], "label": ss["label"], "description": ss["description"]}
                                             for ss in s["sub_sub_cases"]]}
                          for s in u["sub_cases"]]}
           for u in t["tree"]["use_cases"]]
    by_id = {u["id"]: u for u in ucs}
    for p in t.get("proposed") or []:
        uc = by_id.get(p["use_case_id"])
        if uc is None:
            uc = by_id[p["use_case_id"]] = {"id": p["use_case_id"], "label": p.get("use_case_label") or p["use_case_id"],
                                            "description": "", "proposed": True, "sub_cases": []}
            ucs.append(uc)
        sub = next((s for s in uc["sub_cases"] if s["id"] == p["sub_case"]["id"]), None)
        if sub is None:
            sub = {"id": p["sub_case"]["id"], "label": p["sub_case"]["label"], "description": p.get("description", ""),
                   "proposed": True, "sub_sub_cases": []}
            uc["sub_cases"].append(sub)
        if not any(ss["id"] == p["id"] for ss in sub["sub_sub_cases"]):
            sub["sub_sub_cases"].append({"id": p["id"], "label": p["label"], "description": p.get("description", ""),
                                         "proposed": True})
    return ucs


def main():
    ucs = build(json.loads(TREE.read_text()))
    APP_TREE.write_text(json.dumps({"use_cases": ucs}, ensure_ascii=False, indent=1) + "\n")
    n = lambda f: sum(1 for u in ucs for s in u["sub_cases"] for x in [s, *s["sub_sub_cases"]] if f(x))
    print(f"wrote {APP_TREE}: {len(ucs)} use cases, {n(lambda x: True)} sub/sub-sub nodes "
          f"({n(lambda x: x.get('proposed'))} proposed)")


if __name__ == "__main__":
    main()
