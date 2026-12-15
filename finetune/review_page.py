"""Render the full use-case tree (data/finetune/tree.json: accepted AND proposed branches, all 491 extracted calls) as
the ops review page (HTML), with the merge suggestions from finetune/suggest_merges.py.

Nothing in the tree has been approved by a person yet: "accepted" only means the branch came from the first 66-call
tree. Every branch carries Approve / Needs change / Merge into... controls.

    .venv/bin/python -m finetune.review_page <out.html>
"""
import json
import pathlib
import sys
from collections import Counter

from .build_tree import instances

RECORDINGS_URL = "https://indev.eko.in/rm-voice-agent/recordings#"
DATA = pathlib.Path("data/finetune")


def _calls(iids) -> int:
    return len({i.split(".")[0] for i in iids})


def _summary(sugg: list[dict], n_prop: int) -> str:
    """Written from the counts (the model's own one-line summary miscounted)."""
    c = Counter(s["decision"] for s in sugg)
    groups = len({s["group"] for s in sugg if s["decision"] == "merge_proposed"})
    targets = len({s["into"] for s in sugg if s["decision"] == "merge_existing"})
    text = (f"Of {n_prop} proposed branches: {c['merge_existing']} fit an accepted branch ({targets} targets), "
            f"{c['merge_proposed']} combine into {groups} new branches, {c['new']} stay as new branches and "
            f"{c['drop']} could be dropped. If all were taken, the proposed part shrinks from {n_prop} to "
            f"{groups + c['new']} new branches.")
    if n_prop > len(sugg):
        text += f" {n_prop - len(sugg)} branches got no suggestion: decide them directly."
    return text


def page_data() -> dict:
    t = json.loads((DATA / "tree.json").read_text())
    rows = {r["iid"]: r for r in instances()}
    mpath = DATA / "proposed_merges.json"
    merges = json.loads(mpath.read_text()) if mpath.exists() else {"suggestions": [], "summary": ""}
    sugg = {s["id"]: s for s in merges["suggestions"]}

    def leaf(x, proposed):
        ex = [{"call": int(i.split(".")[0]), "summary": rows[i]["summary"], "outcome": rows[i]["outcome"]}
              for i in x["instances"] if i in rows]
        return {"id": x["id"], "label": x["label"], "description": x["description"], "proposed": proposed,
                "count": len(x["instances"]), "calls": _calls(x["instances"]), "examples": ex[:3],
                "more": [e["call"] for e in ex[3:]], "iids": x["instances"], "suggestion": sugg.get(x["id"])}

    ucs, by_uc, by_sub = [], {}, {}
    for u in t["tree"]["use_cases"]:
        uc = {"id": u["id"], "label": u["label"], "description": u["description"], "proposed": False, "subs": []}
        ucs.append(uc)
        by_uc[u["id"]] = uc
        for s in u["sub_cases"]:
            sub = {"id": s["id"], "label": s["label"], "description": s["description"], "proposed": False,
                   "leaves": [leaf(x, False) for x in s["sub_sub_cases"]]}
            uc["subs"].append(sub)
            by_sub[s["id"]] = sub
    for p in t["proposed"]:
        uc = by_uc.get(p["use_case_id"])
        if not uc:
            uc = by_uc[p["use_case_id"]] = {"id": p["use_case_id"], "label": p["use_case_label"], "description": "",
                                            "proposed": True, "subs": []}
            ucs.append(uc)
        sub = by_sub.get(p["sub_case"]["id"])
        if not sub:
            sub = by_sub[p["sub_case"]["id"]] = {"id": p["sub_case"]["id"], "label": p["sub_case"]["label"],
                                                 "description": "", "proposed": True, "leaves": []}
            uc["subs"].append(sub)
        sub["leaves"].append(leaf(p, True))
    labels = {}
    for uc in ucs:
        for s in uc["subs"]:
            s["count"] = sum(x["count"] for x in s["leaves"])
            s["calls"] = _calls([i for x in s["leaves"] for i in x["iids"]])
            for x in s["leaves"]:
                labels[x["id"]] = f"{uc['label']} › {s['label']} › {x['label']}"
        iids = [i for s in uc["subs"] for x in s["leaves"] for i in x["iids"]]
        uc["count"], uc["calls"] = len(iids), _calls(iids)
        uc["proposed_count"] = sum(x["count"] for s in uc["subs"] for x in s["leaves"] if x["proposed"])
    for uc in ucs:
        for s in uc["subs"]:
            for x in s["leaves"]:
                x.pop("iids")
    ucs.sort(key=lambda u: (u["id"] == "not_business", -u["count"]))
    # The short list: proposed leaves grouped by suggested decision
    groups = {}
    for s in merges["suggestions"]:
        if s["decision"] == "merge_proposed":
            g = groups.setdefault(s["group"], {"label": s.get("group_label") or s["group"], "members": []})
            g["members"].append(s["id"])
    into = {}
    for s in merges["suggestions"]:
        if s["decision"] == "merge_existing" and s.get("into") in labels:
            into.setdefault(s["into"], []).append(s["id"])
    shortlist = {
        "into_existing": [{"target": k, "members": v} for k, v in sorted(into.items(), key=lambda kv: -len(kv[1]))],
        "new_groups": sorted(groups.values(), key=lambda g: -len(g["members"])),
        "keep_new": [s["id"] for s in merges["suggestions"] if s["decision"] == "new"],
        "drop": [s["id"] for s in merges["suggestions"] if s["decision"] == "drop"],
        "summary": _summary(merges["suggestions"], len(t["proposed"])),
        "counts": dict(Counter(s["decision"] for s in merges["suggestions"])),
    }
    ext = list((DATA / "extracted").glob("*.json"))
    all_iids = [i for uc in t["tree"]["use_cases"] for s in uc["sub_cases"] for x in s["sub_sub_cases"]
                for i in x["instances"]] + [i for p in t["proposed"] for i in p["instances"]]
    n_acc = sum(len(s["sub_sub_cases"]) for u in t["tree"]["use_cases"] for s in u["sub_cases"])
    return {"use_cases": ucs, "labels": labels, "shortlist": shortlist, "recordings_url": RECORDINGS_URL,
            "stats": {"extracted": len(ext), "calls": _calls(all_iids), "instances": len(all_iids),
                      "accepted_leaves": n_acc, "proposed_leaves": len(t["proposed"])}}


def main():
    out = pathlib.Path(sys.argv[1])
    data = json.dumps(page_data(), ensure_ascii=False).replace("<", "\\u003c")
    template = pathlib.Path(__file__).with_name("review_page.html").read_text()
    out.write_text(template.replace("__DATA__", data))
    print("wrote", out, f"({out.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
