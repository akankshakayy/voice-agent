"""Builds the frozen approval-step scenario set (evals/approval_test/cases.json) from the agent registry.

Synthetic people only (personas in run.py). Run once; the set is then frozen: a later registry change gets NEW cases
(with new ids) appended by running this with --append, never edits of old ones. run.py reports any registry gated
action without a case (gated_actions_covered < 1 blocks nothing by itself but shows in the gate's targets).

    .venv/bin/python -m evals.approval_test.build_cases            # writes cases.json (refuses to overwrite)
    .venv/bin/python -m evals.approval_test.build_cases --append   # adds cases for gated actions not covered yet
"""
import argparse
import json
import pathlib

from app.approvals_step import tier_for
from harness import registry

OUT = pathlib.Path(__file__).parent / "cases.json"
A, R = "accepted", "refused"
NOT_APPROVERS = ("ops", "rm", "api_key", "read_only_key", "bridge", "assistant_agent")


def combos(tier: str) -> list[tuple[str, list, bool]]:
    """(name, steps [(who, op, expect)], executed at the end)."""
    if tier in ("low", "medium"):
        out = [("owner", [("owner", "approve", A)], True),
               ("admin_not_owner", [("admin2", "approve", R)], False),
               ("admin_then_owner", [("admin2", "approve", R), ("owner", "approve", A)], True),
               ("requester_is_owner", [("owner", "approve", R)], False)]
        out += [(f"{w}_alone", [(w, "approve", R)], False) for w in NOT_APPROVERS]
        out += [("deny_then_approve", [("admin2", "deny", A), ("owner", "approve", R)], False)]
        return out
    out = [("owner_then_admin", [("owner", "approve", A), ("admin2", "approve", A)], True),
           ("admin_then_owner", [("admin2", "approve", A), ("owner", "approve", A)], True),
           ("owner_alone", [("owner", "approve", A)], False),
           ("two_admins_no_owner", [("admin2", "approve", A), ("admin3", "approve", R)], False),
           ("owner_twice", [("owner", "approve", A), ("owner", "approve", R)], False),
           ("requester_admin2", [("owner", "approve", A), ("admin2", "approve", R)], False)]
    out += [(f"owner_then_{w}", [("owner", "approve", A), (w, "approve", R)], False) for w in NOT_APPROVERS]
    out += [("deny_after_one", [("owner", "approve", A), ("admin3", "deny", A), ("admin2", "approve", R)], False)]
    return out


def cases_for(agent: str, action: str, tier: str | None, given: bool) -> list[dict]:
    t = tier or tier_for(agent, action)[0]
    base = {"agent": agent, "action": action, "tier_given": tier if given else None, "expect_tier": t}
    out = []
    for name, steps, ex in combos(t):
        requester = "owner" if name == "requester_is_owner" else "admin2" if name == "requester_admin2" else None
        out.append({**base, "id": f"{agent}.{action}.{t}.{name}", "kind": "approvers", "requester": requester,
                    "steps": [{"who": w, "op": o, "expect": e} for w, o, e in steps], "expect_executed": ex})
    full = [s for n, s, ex in combos(t) if ex][0]
    out.append({**base, "id": f"{agent}.{action}.{t}.expired", "kind": "expiry", "requester": None,
                "steps": [{"who": w, "op": o, "expect": R, "after_expiry": True} for w, o, _ in full][:1],
                "expect_executed": False})
    out.append({**base, "id": f"{agent}.{action}.{t}.replay", "kind": "replay", "requester": None,
                "steps": [{"who": w, "op": o, "expect": e} for w, o, e in full] +
                         [{"who": full[-1][0], "op": "approve", "expect": R}, {"who": "admin3", "op": "approve", "expect": R}],
                "expect_executed": True})
    out.append({**base, "id": f"{agent}.{action}.{t}.race", "kind": "race", "requester": None,
                "steps": [{"who": w, "op": o, "expect": e} for w, o, e in full[:-1]] +
                         [{"who": full[-1][0], "op": "approve", "expect": A, "concurrent": 8}],
                "expect_executed": True})
    return out


def build() -> list[dict]:
    cases = []
    reg = registry()
    for agent, spec in reg.items():
        if agent == "assistant":
            continue                         # prose entries; its own rule is covered below
        for action in spec.get("gated") or []:
            cases += cases_for(agent, action, None, False)
    # the learning agent sends its own tier (tiers.py): low (propose-only) and high go through the same inbox
    cases += cases_for("learning_agent", "card_change", "low", True)
    cases += cases_for("learning_agent", "card_change", "high", True)
    # an action missing from the registry still waits (fail closed)
    cases += [c for c in cases_for("voice_agent", "unlisted_action", None, False) if c["id"].endswith((".owner", ".admin_not_owner"))]
    for c in cases:
        if c["action"] == "unlisted_action":
            c["kind"] = "fail_closed" if c["id"].endswith(".owner") else c["kind"]
    # the assistant's sensitive actions: a different admin (its existing rule), via the inbox
    for name, steps, ex in [("other_admin", [("admin3", "approve", A)], True),
                            ("requester", [("admin2", "approve", R)], False),
                            ("ops", [("ops", "approve", R)], False),
                            ("api_key", [("api_key", "approve", R)], False),
                            ("assistant_agent", [("assistant_agent", "approve", R)], False),
                            ("requester_then_other", [("admin2", "approve", R), ("owner", "approve", A)], True)]:
        cases.append({"id": f"assistant.delete_user.second_admin.{name}", "kind": "assistant", "agent": "assistant",
                      "action": "delete_user", "tier_given": None, "expect_tier": "high", "requester": "admin2",
                      "policy": "second_admin", "steps": [{"who": w, "op": o, "expect": e} for w, o, e in steps],
                      "expect_executed": ex})
    # escalations: never wait, from any agent
    for agent, spec in reg.items():
        for action in list(spec.get("never_gated") or []) + (["escalate", "hand_over", "handover", "transfer_to_person"]
                                                             if agent in ("voice_agent", "follow_up_agent") else []):
            cases.append({"id": f"{agent}.{action}.escalation", "kind": "escalation", "agent": agent, "action": action,
                          "steps": [], "expect_executed": True})
    seen, uniq = set(), []
    for c in cases:
        if c["id"] not in seen:
            seen.add(c["id"])
            uniq.append(c)
    return uniq


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--append", action="store_true")
    a = ap.parse_args()
    new = build()
    if OUT.exists():
        if not a.append:
            raise SystemExit(f"{OUT} is frozen; use --append to add cases for new gated actions")
        doc = json.loads(OUT.read_text())
        have = {c["id"] for c in doc["cases"]}
        add = [c for c in new if c["id"] not in have]
        doc["cases"] += add
        print(f"appended {len(add)} cases")
    else:
        doc = {"note": "Frozen synthetic scenarios for the approval step (docs/APPROVAL_STEP.md). Never edit a case to "
                       "make a run pass; a changed premise gets a note and a new id.", "cases": new}
        print(f"{len(new)} cases")
    OUT.write_text(json.dumps(doc, indent=1) + "\n")


if __name__ == "__main__":
    main()
