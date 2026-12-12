"""The A/B table from evals.brain_speed output (markdown), for docs/BRAIN_AB_TEST.md.

    .venv/bin/python -m evals.ab_report data/ab/ab_test.json
"""
import json
import statistics
import sys

NAMES = {"session:haiku": "Claude CLI (Haiku, session)", "groq": "Groq (gpt-oss-120b → qwen3.8-27b)"}
CASES = {"A": "A · wallet withdrawal not reached bank", "B": "B · AePS debited, withdrawal failed",
         "C": "C · follow-up on a pending request", "D": "D · outbound slab target reminder"}


def main(path: str):
    d = json.load(open(path))
    s, rows = d["summary"], d["rows"]
    brains = list(s)
    if rows and "case" not in rows[0]:
        # Older runs stored the case name where the pass/fail flag went: recover it from the fixed interleaved order
        cases = list(CASES)
        for i, r in enumerate(rows):
            r["case"] = cases[(i // len(brains)) % len(cases)]
    for b in brains:                                    # per-case breakdown, always recomputed from the rows
        for c in CASES:
            cr = [r for r in rows if r["variant"] == b and r["case"] == c]
            ms = [t["wall_ms"] for r in cr for t in r["turns"]]
            s[b][f"case_{c}"] = cr and {"use_case": f"{sum(r['use_case'] for r in cr)}/{len(cr)}",
                                        "details": f"{sum(r['details'] for r in cr)}/{len(cr)}",
                                        "open_items": f"{sum(r.get('open_ok', False) for r in cr)}/{len(cr)}",
                                        "median_ms": round(statistics.median(ms)) if ms else None,
                                        "worst_ms": max(ms) if ms else None}
    sec = lambda ms: "–" if ms is None else f"{ms / 1000:.1f} s"  # noqa: E731
    out = ["| | " + " | ".join(NAMES.get(b, b) for b in brains) + " |", "|---|" + "---|" * len(brains)]
    for label, key, fmt in [("Calls / turns", None, None), ("Use case right", "use_case_right", str),
                            ("Details right", "details_right", str), ("Open items right", "open_items_right", str),
                            ("Notes: key facts present", "notes_facts_pct", lambda v: f"{v}%"),
                            ("Turn time, median", "median_ms", sec), ("Turn time, worst", "worst_ms", sec),
                            ("Turns that fell back to rules", "fallbacks", str),
                            ("Notes written in (median)", "notes_median_ms", sec),
                            ("Notes that fell back to the call record", "notes_fell_back", str)]:
        if key is None:
            cells = [f"{s[b]['calls']} / {s[b]['turns']}" for b in brains]
        else:
            cells = [fmt(s[b][key]) if s[b].get(key) is not None else "–" for b in brains]
        out.append(f"| {label} | " + " | ".join(cells) + " |")
    out += ["", "Per use case (use case · details · open items right; median / worst turn):", "",
            "| Use case | " + " | ".join(NAMES.get(b, b) for b in brains) + " |", "|---|" + "---|" * len(brains)]
    for c, label in CASES.items():
        cells = []
        for b in brains:
            x = s[b].get(f"case_{c}")
            cells.append("–" if not x else f"{x['use_case']} · {x['details']} · {x['open_items']}; "
                                            f"{sec(x['median_ms'])} / {sec(x['worst_ms'])}")
        out.append(f"| {label} | " + " | ".join(cells) + " |")
    misses = [r for r in rows if not (r["use_case"] and r["details"] and r.get("open_ok"))]
    out += ["", "Misses:", ""]
    for r in misses:
        out.append(f"- {NAMES.get(r['variant'], r['variant'])}, use case {r['case']}"
                   f" (call {r['call_id']}): use case {'✓' if r['use_case'] else '✗'}, details "
                   f"{'✓' if r['details'] else '✗'}, open items {'✓' if r.get('open_ok') else '✗'} · intent "
                   f"`{r['intent']}` · slots {json.dumps(r['slots'], ensure_ascii=False)[:160]} · open items "
                   f"{json.dumps(r.get('open_items'), ensure_ascii=False)[:200]}")
    if not misses:
        out.append("- none")
    errs = [t["error"] for r in rows for t in r["turns"] if t.get("error")]
    if errs:
        out += ["", "Fall-back errors:", ""] + [f"- {e[:200]}" for e in errs]
    print("\n".join(out))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data/ab/ab_test.json")
