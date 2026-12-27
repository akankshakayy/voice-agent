"""Builds app/cards/playbook.json: what the agent SAYS, LOOKS UP and HANDS OVER per use-case card.

    .venv/bin/python -m finetune.build_response_playbook     # rewrites the file, keeps `approved_facts`

What to ask, when to hand over and what never to say stay on the card. This layer adds:
- say:      process lines the agent may use on any card (what to send, what is noted, who checks). No Eko/bank fact.
- look_up:  names from app/lookups.py. The app fills the answer in; the model only sees a token.
- held_facts: statements of Eko/bank policy found in the real calls that nobody at Eko has confirmed. NOT spoken.
  A person moves one into approved_facts (same card) and the agent starts using it: no code change.
"""
import json
import pathlib

OUT = pathlib.Path(__file__).resolve().parents[1] / "app" / "cards" / "playbook.json"
# Which of a DRAFT card's agent_does lines are process lines (index); the rest are facts and stay held back
PROCESS = {
    "slab_target_rm_review": [0], "slab_target_csp_inactive": [0, 1], "wallet_settlement_balance_report_unavailable": [0, 1],
    "customer_txn_failure_responsibility_dispute": [0, 2], "device_terminal_tablet_setup": [1, 2],
    "account_enrolment_process_account_opening_failing": [2], "service_access_deactivation_reactivation": [0],
    "onboarding_compliance_new_csp_enquiry": [0, 1], "onboarding_compliance_id_creation": [0],
    "rm_support_guidance": [0, 1], "rm_support_meeting_announcement": [0, 1], "commission_and_report_queries": [0, 1],
    "low_activity_follow_up": [0, 1, 2], "account_enrolment_process_scheme_enrolment_failing": [0, 1],
    "device_terminal_terminal_subscription_expired": [1], "unable_to_log_in": [0, 1, 2],
    "wallet_settlement_unexplained_wallet_deduction": [0, 1], "marketing_material_banner_customisation": [0, 1],
    "wallet_debit_dispute": [0, 1], "loan_application_help": [0], "biometric_scanner_issue": [0, 1],
    "onboarding_compliance_id_transfer_to_another_person": [0], "rm_support_follow_group_for_updates": [0, 1, 2],
    "csp_profile_update": [0, 1], "bank_portal_details_form": [3],
}
SLAB = ["slab_reminder", "csp_disputes_slab", "blocked_for_missed_slab", "slab_target_csp_inactive"]
HANDLES = {   # were passed straight to the RM; the user asked on 27 Dec 2026 for every use case to be handled
    "slab_target_rm_review": "Take the message: who is calling, which month and which schemes; the RM answers. Give no figures.",
    "rm_support_meeting_announcement": "Take the question or the commitment to attend. Give no date, time or link the app does not hold.",
}


def build() -> dict:
    from app import cards
    gen, rev = cards._load_file("generated.json"), cards._load_file("reviewed.json")
    old = json.loads(OUT.read_text()).get("cards", {}) if OUT.exists() else {}
    covered = {n for c in rev.values() for n in c.get("nodes") or []}
    out = {}
    for cid, c in {**{k: v for k, v in gen.items() if k not in covered and v.get("status") != "RETIRED"}, **rev}.items():
        does = c.get("agent_does") or []
        ok = PROCESS.get(cid, []) if cid not in rev else range(len(does))
        approved = (old.get(cid) or {}).get("approved_facts") or []
        row = {"say": [does[i] for i in ok if i < len(does)] if cid not in rev else [],
               "look_up": ["open_ticket"] + (["slab_status"] if cid in SLAB else []),
               "approved_facts": approved,
               "held_facts": [d for i, d in enumerate(does) if cid not in rev and i not in ok and d not in approved]}
        if cid in ("slab_reminder", "csp_disputes_slab"):
            row["speak_first"] = "slab_status"      # the figures open the topic, then the first question
        if cid in HANDLES:
            row.update(agent_handles=True, how=HANDLES[cid])
        out[cid] = row
    return {"_doc": "Per use case: what to say, what to look up, facts awaiting approval. finetune/build_response_playbook.py",
            "cards": out}


if __name__ == "__main__":
    d = build()
    OUT.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    c = d["cards"].values()
    print(len(d["cards"]), "cards;", sum(len(x["say"]) for x in c), "process lines;",
          sum(len(x["held_facts"]) for x in c), "facts held on", sum(bool(x["held_facts"]) for x in c), "cards")
