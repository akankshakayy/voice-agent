"""Step 3.5 of fine-tuning: analyze patterns from extracted calls to build training data.

Reads data/finetune/extracted/*.json and generates:
- data/finetune/id_formats.json - Real patterns for IDs, amounts, schemes
- data/finetune/terminology.json - Eko-specific terms found in calls
- data/finetune/best_rm_actions.json - Examples of effective RM actions per use case
- data/finetune/learning_set.json - Formatted data ready for training

    .venv/bin/python -m finetune.analyze_patterns
"""
import collections
import json
import pathlib
import re

from .build_tree import instances

EXTRACTED = pathlib.Path("data/finetune/extracted")
OUT = pathlib.Path("data/finetune")


def extract_patterns():
    """Find real ID formats, terminology, and RM actions."""
    patterns = {
        "phone_numbers": [],
        "transaction_ids": [],
        "utrs": [],
        "account_numbers": [],
        "aadhar_references": [],
        "schemes": [],
        "amounts": [],
        "dates": [],
    }
    terminology = collections.Counter()
    rm_actions_by_use_case = collections.defaultdict(list)
    all_rows = []

    # Eko-specific terms to look for
    eko_terms = {
        "dmt", "aeps", "bbps", "recharge", "wallet", "e-value", "pmjdy", "pmjjby", "pmsby", "apy",
        "jby", "sby", "slab", "commission", "kyc", "csp", "rm", "enrolment", "enrollment",
        "slb", "utr", "referral", "camp", "bank", "account", "terminal", "device mapping",
        "pincode", "ifsc", "mobile", "aadhaar", "pan", "insurance", "pension"
    }

    for p in sorted(EXTRACTED.glob("*.json"), key=lambda p: int(p.stem)):
        d = json.loads(p.read_text())
        call_id = d["id"]
        ext = d["extraction"]

        # Extract terminology from call text
        for uc in ext.get("use_cases", []):
            summary = uc.get("summary", "")
            outcome = uc.get("outcome", "")
            for action in uc.get("rm_actions", []):
                words = (summary + " " + outcome + " " + action).lower().split()
                for term in eko_terms:
                    if term in words:
                        terminology[term] += 1

                rm_actions_by_use_case[uc["use_case"]].append({
                    "call": call_id,
                    "sub_case": uc["sub_case"],
                    "action": action,
                    "outcome": uc["outcome"]
                })

        # Extract details as patterns
        for uc in ext.get("use_cases", []):
            for detail in uc.get("details", []):
                val = detail.get("value", "").strip()
                name = detail.get("name", "").lower()

                if not val or val.startswith("["):  # Skip masked values
                    continue

                # Classify and record patterns
                if name in ("transaction id", "txn id", "ref", "reference"):
                    patterns["transaction_ids"].append(val)
                elif name in ("utr", "reference number"):
                    patterns["utrs"].append(val)
                elif name in ("account", "account number"):
                    patterns["account_numbers"].append(val)
                elif name in ("scheme", "product"):
                    patterns["schemes"].append(val)
                elif name in ("amount", "value"):
                    patterns["amounts"].append(val)
                elif name in ("date",):
                    patterns["dates"].append(val)

        # Collect all rows for learning set
        for k, uc in enumerate(ext.get("use_cases", [])):
            row = {
                "call_id": call_id,
                "instance_id": f"{call_id}.{k}",
                "use_case": uc["use_case"],
                "sub_case": uc["sub_case"],
                "sub_sub_case": uc.get("sub_sub_case"),
                "summary": uc["summary"],
                "details": uc.get("details", []),
                "rm_actions": uc.get("rm_actions", []),
                "outcome": uc["outcome"],
                "raised_by": uc.get("raised_by"),
                "lines": uc.get("lines", []),
                "products": ext.get("products_mentioned", []),
                "csp_mood": ext.get("csp_mood"),
            }
            all_rows.append(row)

    return patterns, terminology, rm_actions_by_use_case, all_rows


def summarize_patterns(patterns):
    """Summarize pattern frequencies."""
    summary = {}
    for key, vals in patterns.items():
        if vals:
            # Count frequencies
            counts = collections.Counter(vals)
            # Group by prefix/pattern
            summary[key] = {
                "count": len(vals),
                "unique": len(counts),
                "examples": [v for v, _ in counts.most_common(5)]
            }
    return summary


def summarize_rm_actions(rm_actions_by_use_case):
    """Summarize best RM actions by use case."""
    summary = {}
    for use_case, actions in sorted(rm_actions_by_use_case.items()):
        # Group by outcome
        by_outcome = collections.defaultdict(list)
        for a in actions:
            outcome = a["outcome"]
            by_outcome[outcome].append(a["action"])

        summary[use_case] = {
            "total_instances": len(actions),
            "by_outcome": {
                outcome: list(set(acts))[:3]  # Top 3 unique actions
                for outcome, acts in by_outcome.items()
            },
            "example_calls": list(set(a["call"] for a in actions))[:3]
        }
    return summary


def main():
    print("Analyzing patterns from extracted calls...")
    patterns, terminology, rm_actions_by_use_case, all_rows = extract_patterns()

    # Save summaries
    patterns_summary = summarize_patterns(patterns)
    (OUT / "id_formats.json").write_text(json.dumps(patterns_summary, ensure_ascii=False, indent=1))
    print(f"Wrote {len(patterns)} id_formats")

    term_summary = dict(terminology.most_common(50))
    (OUT / "terminology.json").write_text(json.dumps(term_summary, ensure_ascii=False, indent=1))
    print(f"Found {len(terminology)} unique terms, top 50 saved")

    rm_actions_summary = summarize_rm_actions(rm_actions_by_use_case)
    (OUT / "best_rm_actions.json").write_text(json.dumps(rm_actions_summary, ensure_ascii=False, indent=1))
    print(f"Summarized RM actions for {len(rm_actions_summary)} use cases")

    # Save full learning set
    (OUT / "learning_set.json").write_text(json.dumps(all_rows, ensure_ascii=False, indent=1))
    print(f"Saved {len(all_rows)} instances to learning_set.json")

    # Print summary
    print(f"\nTopics found:")
    for uc, count in sorted(
        {u["use_case"]: len([r for r in all_rows if r["use_case"] == u["use_case"]])
         for u in all_rows}.items(),
        key=lambda x: -x[1]
    ):
        print(f"  {uc}: {count} instances")


if __name__ == "__main__":
    main()
