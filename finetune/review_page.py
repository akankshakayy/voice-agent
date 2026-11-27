"""Render data/finetune/tree.json as the review page (HTML) for the use-case tree.

    .venv/bin/python -m finetune.review_page <out.html>
"""
import json
import pathlib
import re
import sys

from .build_tree import instances

RECORDINGS_URL = "https://indev.eko.in/rm-voice-agent/recordings#"


def page_data() -> dict:
    tree = json.loads(pathlib.Path("data/finetune/tree.json").read_text())["tree"]
    rows = {r["iid"]: r for r in instances()}
    use_cases = []
    for u in tree["use_cases"]:
        subs = []
        for s in u["sub_cases"]:
            leaves = []
            for ss in s["sub_sub_cases"]:
                examples = [{"call": int(i.split(".")[0]), "summary": rows[i]["summary"], "outcome": rows[i]["outcome"]}
                            for i in ss["instances"] if i in rows]
                leaves.append({"id": ss["id"], "label": ss["label"], "description": ss["description"],
                               "count": len(ss["instances"]), "examples": examples})
            subs.append({"id": s["id"], "label": s["label"], "description": s["description"],
                         "count": sum(x["count"] for x in leaves), "leaves": leaves})
        calls = {e["call"] for s in subs for x in s["leaves"] for e in x["examples"]}
        use_cases.append({"id": u["id"], "label": u["label"], "description": u["description"],
                          "count": sum(s["count"] for s in subs), "calls": len(calls), "subs": subs})
    use_cases.sort(key=lambda u: -u["count"])
    flags = [f.strip() for f in re.split(r"\s*\d+\)\s+", tree["notes"]) if f.strip()]
    n_calls = len({r.split(".")[0] for r in rows})
    return {"use_cases": use_cases, "flags": flags, "calls": n_calls, "instances": len(rows),
            "recordings_url": RECORDINGS_URL}


def main():
    out = pathlib.Path(sys.argv[1])
    data = json.dumps(page_data(), ensure_ascii=False).replace("<", "\\u003c")
    template = pathlib.Path(__file__).with_name("review_page.html").read_text()
    out.write_text(template.replace("__DATA__", data))
    print("wrote", out)


if __name__ == "__main__":
    main()
