"""Writes docs/USE_CASE_TREE.md from data/finetune/tree.json with real counts: calls and use-case instances
separately (one call can hold several use cases). Labels, descriptions and counts only: no transcript text.

    .venv/bin/python -m finetune.tree_doc
"""
import datetime
import json
import pathlib

from .build_tree import EXTRACTED, TREE

DOC = pathlib.Path("docs/USE_CASE_TREE.md")
RAW = pathlib.Path("data/finetune/raw")
STATE = pathlib.Path("data/finetune/run_state.json")


def _calls(iids) -> int:
    return len({i.split(".")[0] for i in iids})


def _stt(call_id: str) -> str:
    p = RAW / f"{call_id}.json"
    if not p.exists():
        return "unknown"
    return "Sarvam" if ((json.loads(p.read_text()).get("metrics") or {}).get("by_sarvam")) else "Whisper (older)"


def render() -> str:
    t = json.loads(TREE.read_text())
    proposed = t.get("proposed", [])
    ext = {p.stem: json.loads(p.read_text())["extraction"] for p in EXTRACTED.glob("*.json")}
    no_business = sorted((k for k, e in ext.items() if not e["is_real_conversation"] or not e["use_cases"]), key=int)
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    all_i = [i for u in t["tree"]["use_cases"] for s in u["sub_cases"] for ss in s["sub_sub_cases"] for i in ss["instances"]]
    prop_i = [i for p in proposed for i in p["instances"]]
    stt = {}
    for k in ext:
        stt[_stt(k)] = stt.get(_stt(k), 0) + 1
    now = datetime.datetime.now().strftime("%d %b %Y %H:%M")
    out = [
        "# Use-case tree from real RM calls\n",
        f"**Updated:** {now} (built by `finetune/place_into_tree.py`; counts are real, from `data/finetune/tree.json`)\n",
        "A *call* is one recording; an *instance* is one use case inside a call (a call can hold several).\n",
        "| | Count |", "|---|---|",
        f"| Calls extracted | {len(ext)} |",
        f"| … with at least one business use case | {len(ext) - len(no_business)} |",
        f"| … no business content (wrong number, broken audio, chit-chat) | {len(no_business)} |",
        f"| Use-case instances in the reviewed tree | {len(all_i)} ({_calls(all_i)} calls) |",
        f"| Instances in proposed new branches | {len(prop_i)} ({_calls(prop_i)} calls) |",
        f"| Instances not yet placed | {len(t.get('skipped', []))} |",
        f"| Main use cases / sub-cases / sub-sub-cases (reviewed) | {len(t['tree']['use_cases'])} / "
        f"{sum(len(u['sub_cases']) for u in t['tree']['use_cases'])} / "
        f"{sum(len(s['sub_sub_cases']) for u in t['tree']['use_cases'] for s in u['sub_cases'])} |",
        f"| Proposed new sub-sub-cases | {len(proposed)} |",
        "| Transcripts used | " + ", ".join(f"{k} {v}" for k, v in sorted(stt.items())) + " |",
    ]
    if state:
        out += [f"| Extraction queue: done / left / failed | {state.get('done', 0)} / {state.get('left', 0)} / "
                f"{state.get('failed', 0)} |",
                f"| Skipped before extraction: under 5 s of speech | {state.get('short', 0)} |"]
    out.append("")
    ucs = sorted(t["tree"]["use_cases"], key=lambda u: -sum(len(ss["instances"]) for s in u["sub_cases"] for ss in s["sub_sub_cases"]))
    for n, u in enumerate(ucs, 1):
        u_i = [i for s in u["sub_cases"] for ss in s["sub_sub_cases"] for i in ss["instances"]]
        u_p = [i for p in proposed if p["use_case_id"] == u["id"] for i in p["instances"]]
        out += [f"\n## {n}. {u['label']} (`{u['id']}`): {_calls(u_i)} calls, {len(u_i)} instances"
                + (f" (+{len(u_p)} proposed)" if u_p else ""), "", u["description"], "",
                "| Sub-case / sub-sub-case | id | Calls | Instances |", "|---|---|---|---|"]
        for s in u["sub_cases"]:
            s_i = [i for ss in s["sub_sub_cases"] for i in ss["instances"]]
            out.append(f"| **{s['label']}** | `{s['id']}` | {_calls(s_i)} | {len(s_i)} |")
            for ss in s["sub_sub_cases"]:
                out.append(f"| &nbsp;&nbsp;{ss['label']}: {ss['description']} | `{ss['id']}` | "
                           f"{_calls(ss['instances'])} | {len(ss['instances'])} |")
    if proposed:
        out += ["\n## Proposed new branches (need a person's review)\n",
                "New situations found in the latest calls that no reviewed branch covers. Accept, rename or merge.\n",
                "| Under use case | Sub-case / sub-sub-case | id | Calls | Instances |", "|---|---|---|---|---|"]
        for p in sorted(proposed, key=lambda p: (p["use_case_id"], -len(p["instances"]))):
            out.append(f"| {p['use_case_label']} | {p['sub_case']['label']} / {p['label']}: {p['description']} | "
                       f"`{p['id']}` | {_calls(p['instances'])} | {len(p['instances'])} |")
    if t["tree"].get("notes"):
        out += ["\n## Reviewer notes from the first tree (66 calls)\n", t["tree"]["notes"]]
    return "\n".join(out) + "\n"


def main():
    DOC.write_text(render())
    print("wrote", DOC)


if __name__ == "__main__":
    main()
