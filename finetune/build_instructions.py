"""Step 4 of fine-tuning: build instruction examples from real RM actions.

Takes the learning set and best RM actions, and generates:
- data/finetune/instruction_examples.md - Concrete examples for the agent
- data/finetune/use_case_guides.json - Guides for handling each use case

    .venv/bin/python -m finetune.build_instructions
"""
import json
import pathlib
import collections

LEARNING_SET = pathlib.Path("data/finetune/learning_set.json")
BEST_ACTIONS = pathlib.Path("data/finetune/best_rm_actions.json")
OUT = pathlib.Path("data/finetune")


def build_examples():
    """Build instruction examples organized by use case."""
    learning_set = json.loads(LEARNING_SET.read_text())
    best_actions = json.loads(BEST_ACTIONS.read_text())

    # Group by top use cases
    by_use_case = collections.defaultdict(list)
    for row in learning_set:
        by_use_case[row["use_case"]].append(row)

    md_lines = ["# Instruction Examples from Real Calls\n"]
    md_lines.append("These examples show how RMs handle real CSP calls on each topic.\n")

    use_case_guides = {}

    # Generate examples for top 15 use cases by frequency
    top_use_cases = sorted(by_use_case.items(), key=lambda x: -len(x[1]))[:15]

    for use_case, instances in top_use_cases:
        md_lines.append(f"\n## {use_case}\n")
        md_lines.append(f"**{len(instances)} real call instances**\n")

        # Get summary from best actions
        actions_info = best_actions.get(use_case, {})
        if actions_info:
            md_lines.append(f"\n**Common RM actions:**\n")
            for outcome, actions in actions_info.get("by_outcome", {}).items():
                md_lines.append(f"- **When {outcome}:**\n")
                for action in actions[:2]:
                    md_lines.append(f"  - {action}\n")

        # Include a few real examples
        md_lines.append(f"\n**Real examples:**\n")
        for i, instance in enumerate(instances[:3], 1):
            md_lines.append(f"\n### Example {i} (Call #{instance['call_id']})\n")
            md_lines.append(f"**Situation:** {instance['summary']}\n")

            if instance.get("details"):
                md_lines.append(f"**Details collected:** ")
                details_str = ", ".join(
                    f"{d['name']}={d['value']}"
                    for d in instance["details"][:3]
                )
                md_lines.append(details_str + "\n")

            if instance.get("rm_actions"):
                md_lines.append(f"**RM actions:**\n")
                for action in instance["rm_actions"][:3]:
                    md_lines.append(f"- {action}\n")

            md_lines.append(f"**Outcome:** {instance['outcome']}\n")

        # Build use case guide
        use_case_guides[use_case] = {
            "instances": len(instances),
            "summary": instances[0]["summary"][:100] + "..." if instances else "",
            "common_outcomes": list(
                set(r["outcome"] for r in instances)
            ),
            "common_details": collections.Counter(
                d["name"] for r in instances for d in r.get("details", [])
            ).most_common(5),
            "example_calls": [r["call_id"] for r in instances[:3]],
            "best_actions": actions_info.get("by_outcome", {})
        }

    # Save markdown
    md_content = "".join(md_lines)
    (OUT / "instruction_examples.md").write_text(md_content)
    print(f"Wrote instruction examples for {len(top_use_cases)} use cases")

    # Save use case guides
    (OUT / "use_case_guides.json").write_text(json.dumps(use_case_guides, ensure_ascii=False, indent=1))
    print(f"Wrote use case guides")

    return md_content


def build_terminology_guide():
    """Create a guide for Eko terminology."""
    terminology = json.loads(pathlib.Path("data/finetune/terminology.json").read_text())

    guide = {
        "products": {
            "DMT": "Domestic money transfer",
            "AePS": "Aadhaar-enabled cash withdrawal at the CSP's shop",
            "BBPS": "Bill payments",
            "Recharge": "Mobile/electricity recharge",
            "Wallet": "E-value or wallet balance",
        },
        "schemes": {
            "PMJDY": "Pradhan Mantri Jan Dhan Yojana (bank account scheme)",
            "PMJJBY": "Pradhan Mantri Jeevan Jyoti Bima Yojana (insurance)",
            "PMSBY": "Pradhan Mantri Suraksha Bima Yojana (insurance)",
            "APY": "Atal Pension Yojana (pension)",
            "SBY": "Short for PMSBY",
            "JBY": "Short for PMJJBY",
        },
        "eko_terms": {
            "CSP": "Customer Service Point - a shopkeeper offering Eko services",
            "RM": "Relationship Manager - Eko staff managing CSPs",
            "Slab": "CSP's monthly achievement level, based on scheme enrolments",
            "Commission": "Payment to CSP based on slab achievement",
            "KYC": "Know Your Customer - identity verification",
            "Enrolment": "Customer enrollment in a scheme",
            "Terminal": "POS or payment terminal at CSP's shop",
            "Account": "Bank account",
            "Camp": "Outreach camp to sign up new customers",
        },
        "key_metrics": {
            "CSP mentions": terminology.get("csp", 0),
            "RM mentions": terminology.get("rm", 0),
            "Slab mentions": terminology.get("slab", 0),
            "Top schemes": ["PMSBY", "APY", "SBY"],
        }
    }

    pathlib.Path("data/finetune/terminology_guide.json").write_text(
        json.dumps(guide, ensure_ascii=False, indent=1)
    )
    print("Wrote terminology guide")


def main():
    print("Building instruction examples...")
    build_examples()
    build_terminology_guide()
    print("\nPhase 12 groundwork is now ready:")
    print("- instruction_examples.md - Real examples for each use case")
    print("- use_case_guides.json - Structured guides with best practices")
    print("- terminology_guide.json - Eko vocabulary reference")
    print("- learning_set.json - Full dataset for model training")


if __name__ == "__main__":
    main()
