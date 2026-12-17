"""Use-case cards generated from the use-case tree (one card per sub-case), so the agent covers every use case the
extraction finds and the set grows with it. See docs/USE_CASE_CARDS.md.

Nodes:
- every accepted sub-case of data/finetune/tree.json (its sub-sub-cases are variations inside the card);
- proposed leaves, placed by the ops-review merge suggestions (data/finetune/proposed_merges.json) until ops decide:
  merge_existing -> the accepted leaf's sub-case card; merge_proposed -> a card per group; new -> a card per proposed
  sub-case; drop -> left out (or folded into `into` when one is given); no suggestion yet -> its own proposed sub-case.
Card id = node id: stable across re-runs. Calls and instances are counted from the node's instances ("call.index").

  python -m finetune.build_cards list        # the card list: use case, calls, instances, status, low-data flag
  python -m finetune.build_cards generate    # (re)generate card content where its inputs changed; logs changes
  python -m finetune.build_cards examples    # 2-3 good real RM exchanges per card, from TRAIN calls only

Ops decisions (data/finetune/ops_decisions.json, pulled from the review page's database: {leaf id: {decision, into,
group, group_label, note}}) override the merge suggestions; `generate` re-generates every card whose inputs changed
(instances, merges, review notes) and logs it in docs/CARDS_CHANGELOG.md. A card that is new is DRAFT.
"""
import collections
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
FT = ROOT / "data" / "finetune"
LOW_DATA_CALLS = 5
CALLS = FT / "dataset" / "calls"
DOC = ROOT / "docs" / "CARD_LIST.md"

NOT_FOR_AGENT = {   # approved 17 Dec 2026: not a CSP conversation the agent has (kept for identifying the use case)
    "slab_target_rm_review": "The bank or Eko reviewing the RM's own slab progress, not a CSP call",
    "rm_support_meeting_announcement": "RM announcing a meeting to CSPs; a future outbound job, not handled yet",
}

# The hand-reviewed cards in docs/USE_CASE_CARDS.md replace the generated card for these nodes (with the user's
# approved changes, 17 Dec 2026). A reviewed card can cover several nodes (the slab reminder covers three).
REVIEWED = {
    "wallet_settlement_withdrawal_pending": "1. Wallet withdrawal not reached the bank",
    "customer_txn_failure_debited_not_credited": "2. AePS: customer debited, money not received",
    "wallet_settlement_topup_pending": "3. Wallet top-up not credited",
    "wallet_settlement_wrong_bank_account": "4. Settlement to the wrong account",
    "wallet_settlement_limit_change": "5. Withdrawal limit request",
    "service_access_transactions_blocked": "6. Transactions blocked / permission error",
    "service_access_login_locked": "7. Login or password locked",
    "device_terminal_mapping": "8. Device / terminal mapping",
    "rm_support_pending_request_followup": "9. Follow-up on a pending request",
    "slab_target_pending_enrolments": "10. Slab target reminder",
    "slab_target_service_stop_warning": "10. Slab target reminder",
    "slab_target_low_customer_pool": "10. Slab target reminder",
    "onboarding_compliance_documents": "11. Pending documents reminder",
}


def nodes() -> dict:
    t = json.loads((FT / "tree.json").read_text())
    sugg = {s["id"]: s for s in json.loads((FT / "proposed_merges.json").read_text())["suggestions"]}
    sugg.update({k: v for k, v in _ops().items() if v.get("decision")})   # a person's decision beats the suggestion
    out = {}
    leaf_to_card = {}

    def node(cid, **kw):
        return out.setdefault(cid, {"id": cid, "instances": [], "leaves": [], "proposed_leaves": [], **kw})

    for u in t["tree"]["use_cases"]:
        if u["id"].startswith("not_business"):
            continue
        for s in u["sub_cases"]:
            n = node(s["id"], use_case=u["id"], use_case_label=u["label"], label=s["label"],
                     description=s.get("description", ""), source="accepted")
            for ss in s["sub_sub_cases"]:
                n["instances"] += ss["instances"]
                n["leaves"].append(ss["id"])
                leaf_to_card[ss["id"]] = s["id"]
    for p in t.get("proposed", []):
        if p["use_case_id"].startswith("not_business"):
            continue
        s = sugg.get(p["id"], {"decision": "new"})
        d, into = s["decision"], s.get("into") or ""
        if d in ("merge_existing", "drop") and into:
            cid = leaf_to_card.get(into)
            if not cid:
                continue
            n = out[cid]
        elif d == "drop":
            continue
        elif d == "merge_proposed":
            n = node(s["group"], use_case=p["use_case_id"], use_case_label=p["use_case_label"],
                     label=s["group_label"], description="", source="proposed group")
        else:
            sc = p["sub_case"]
            n = out.get(sc["id"]) or node(sc["id"], use_case=p["use_case_id"], use_case_label=p["use_case_label"],
                                          label=sc["label"], description=p.get("description", ""), source="proposed")
        n["instances"] += p["instances"]
        n["proposed_leaves"].append(p["id"])
    for n in out.values():
        n["calls"] = len({i.split(".")[0] for i in n["instances"]})
        n["n_instances"] = len(n["instances"])
        n["low_data"] = n["calls"] < LOW_DATA_CALLS
        n["reviewed"] = REVIEWED.get(n["id"], "")
        n["status"] = "REVIEWED" if n["reviewed"] else "DRAFT"
        n["direction"] = _direction(n["instances"])
        n["not_for_agent"] = NOT_FOR_AGENT.get(n["id"], "")
    return out


def _ops() -> dict:
    p = FT / "ops_decisions.json"
    return json.loads(p.read_text()) if p.exists() else {}


def _direction(instances: list[str]) -> str:
    """Who opened the use case in the real calls: CSP -> inbound, RM -> outbound (majority; 'mixed' when close)."""
    by = collections.Counter()
    for iid in instances:
        call, idx = iid.split(".")
        p = CALLS / f"{call}.json"
        if not p.exists():
            continue
        for u in json.loads(p.read_text())["use_cases"]:
            if str(u["index"]) == idx:
                by[u.get("opening_by", "other")] += 1
    csp, rm = by["CSP"], by["RM"]
    if not csp + rm:
        return "unknown"
    return "inbound" if csp >= 2 * rm else "outbound" if rm >= 2 * csp else "mixed"


def list_doc(ns: dict) -> str:
    rows = ["# Use-case cards: generated list (for review)", "",
            "Generated by `python -m finetune.build_cards list` from the use-case tree "
            "(`data/finetune/tree.json`) and the ops-review merge suggestions. One card per sub-case; card id = "
            "node id (stable). **REVIEWED** = replaced by a hand-reviewed card in [USE_CASE_CARDS.md](USE_CASE_CARDS.md); "
            f"**DRAFT** = generated, awaiting review. **Low data** = under {LOW_DATA_CALLS} real calls (still used). "
            "Direction = who opened the use case in the real calls (CSP = inbound, RM = outbound).", ""]
    tot = lambda k: sum(n[k] for n in ns.values())
    rows += [f"**{len(ns)} cards** · {sum(n['status'] == 'REVIEWED' for n in ns.values())} nodes on reviewed cards · "
             f"{sum(n['low_data'] for n in ns.values())} low data · {tot('n_instances')} instances", ""]
    by_uc = collections.defaultdict(list)
    for n in ns.values():
        by_uc[n["use_case_label"]].append(n)
    for uc, lst in sorted(by_uc.items(), key=lambda x: -sum(n["calls"] for n in x[1])):
        rows += [f"## {uc} ({sum(n['calls'] for n in lst)} calls, {sum(n['n_instances'] for n in lst)} instances)", "",
                 "| Card (sub-case) | id | Calls | Instances | Direction | From | Status | Low data |",
                 "|---|---|---|---|---|---|---|---|"]
        for n in sorted(lst, key=lambda n: -n["calls"]):
            rows.append(f"| {n['label']} | `{n['id']}` | {n['calls']} | {n['n_instances']} | {n['direction']} | "
                        f"{n['source']} | {('REVIEWED: ' + n['reviewed']) if n['reviewed'] else 'DRAFT'}"
                        f"{' · not for agent' if n['not_for_agent'] else ''} | "
                        f"{'yes' if n['low_data'] else ''} |")
        rows.append("")
    return "\n".join(rows)


from .cards_gen import examples_main, generate_main  # noqa: E402


def main():
    if sys.argv[1:2] == ["generate"]:
        return generate_main(nodes(), force="--force" in sys.argv, only=[a for a in sys.argv[2:] if not a.startswith("-")])
    if sys.argv[1:2] == ["examples"]:
        return examples_main(nodes())
    ns = nodes()
    if sys.argv[1:2] == ["list"]:
        by_uc = collections.defaultdict(list)
        for n in ns.values():
            by_uc[n["use_case_label"]].append(n)
        for uc, lst in sorted(by_uc.items(), key=lambda x: -sum(n["calls"] for n in x[1])):
            print(f"\n## {uc}")
            for n in sorted(lst, key=lambda n: -n["calls"]):
                print(f"  {n['id']:60} {n['label'][:45]:45} {n['calls']:3} calls {n['n_instances']:3} inst  "
                      f"{n['source']:15} {n['direction']:8} {n['status']:8} {'LOW DATA' if n['low_data'] else ''}")
        DOC.write_text(list_doc(ns) + "\n")
        print(f"\ncards {len(ns)} | low data {sum(n['low_data'] for n in ns.values())} | "
              f"instances {sum(n['n_instances'] for n in ns.values())}")


if __name__ == "__main__":
    main()
