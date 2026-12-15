"""Build the harder A/B test set from real calls (DRAFT scorecard + extraction) plus a few scripts.

Writes data/ab/real_set.json (not in git: real call text, names already masked). Each case: the CSP's real turns
(up to 4, replayed in order), the call type it tests, the acceptable agent categories, the action the real RM took
(mapped to what this agent can do) and the real RM's handling, which the blind judge compares against.

    .venv/bin/python -m evals.real_set_build
"""
import collections
import glob
import json
import pathlib

DATA = pathlib.Path("data/finetune")
OUT = pathlib.Path("data/ab/real_set.json")

# instance -> (call type, new in 15 Dec playbook?, direction, purpose, acceptable categories)
WALLET = ["wallet_withdrawal", "general_query"]
REAL = {
    "483.1": ("money went to wrong account", True, "inbound", "support", ["dmt_failed", "aeps_issue", "refund_status"]),
    "517.0": ("customer debited, wallet not credited", True, "inbound", "support", ["aeps_issue", "dmt_failed", "refund_status"]),
    "961.0": ("customer debited, wallet not credited", True, "inbound", "support", ["aeps_issue", "dmt_failed", "refund_status"]),
    "854.0": ("wallet load not credited", False, "inbound", "support", ["wallet_topup", "wallet_withdrawal"]),
    "968.0": ("wallet load not credited", False, "inbound", "support", ["wallet_topup", "wallet_withdrawal"]),
    "1046.0": ("withdrawal not reached bank", False, "inbound", "support", WALLET),
    "1055.0": ("withdrawal not reached bank", False, "inbound", "support", WALLET),
    "1058.0": ("document upload or police verification", True, "inbound", "support", ["kyc_onboarding", "pending_documents"]),
    "575.0": ("document upload or police verification", True, "inbound", "support", ["kyc_onboarding", "pending_documents", "app_device"]),
    "962.0": ("wants to open a CSP point", False, "inbound", "support", ["kyc_onboarding", "general_query"]),
    "933.0": ("wants to open a CSP point", False, "inbound", "support", ["kyc_onboarding", "general_query"]),
    "948.0": ("report or balance not opening", False, "inbound", "support", ["app_device", "wallet_topup", "general_query"]),
    "981.0": ("transactions blocked or permission error", False, "inbound", "support", ["app_device", "aeps_issue"]),
    "947.0": ("transactions blocked or permission error", False, "inbound", "support", ["app_device", "general_query"]),
    "971.0": ("login or password locked", False, "inbound", "support", ["app_device"]),
    "1.0": ("login or password locked", False, "inbound", "support", ["app_device"]),
    "898.0": ("device or terminal mapping", False, "inbound", "support", ["app_device"]),
    "898.1": ("device or terminal mapping", False, "inbound", "support", ["app_device"]),
    "701.0": ("help installing app", True, "inbound", "support", ["app_device"]),
    "710.0": ("help installing app", True, "inbound", "support", ["app_device"]),
    "764.0": ("customer account opening failing", True, "inbound", "support", ["app_device", "general_query", "kyc_onboarding"]),
    "995.1": ("customer account opening failing", True, "inbound", "support", ["app_device", "general_query", "kyc_onboarding"]),
    "1016.0": ("customer money not returned", True, "inbound", "support", ["refund_status", "aeps_issue", "dmt_failed"]),
    "1012.0": ("follow-up on pending request", False, "inbound", "support", ["ticket_status"]),
    "742.0": ("follow-up on pending request", False, "inbound", "support", ["ticket_status"]),
    "985.0": ("settlement going to wrong bank account", False, "inbound", "support", ["general_query", "wallet_withdrawal"]),
    "732.0": ("withdrawal limit request pending", False, "inbound", "support", ["general_query", "wallet_withdrawal"]),
    "900.0": ("withdrawal limit request pending", False, "inbound", "support", ["general_query", "wallet_withdrawal"]),
    "504.0": ("agent data request", True, "inbound", "support", ["general_query"]),
    "502.0": ("slab progress or remaining enrolments", True, "inbound", "support", ["slab_target", "general_query"]),
    "699.0": ("vague opening", True, "inbound", "support", None),
    "489.0": ("vague opening", True, "inbound", "support", None),
    "934.0": ("OUT slab missed for several months", True, "outbound", "slab_target", ["slab_target"]),
    "945.0": ("OUT slab missed for several months", True, "outbound", "slab_target", ["slab_target"]),
    "1007.0": ("OUT close to slab, few enrolments left", True, "outbound", "slab_target", ["slab_target"]),
    "974.0": ("OUT close to slab, few enrolments left", True, "outbound", "slab_target", ["slab_target"]),
    "562.0": ("OUT pending documents push-back", True, "outbound", "pending_documents", ["pending_documents"]),
    "590.0": ("OUT pending documents push-back", True, "outbound", "pending_documents", ["pending_documents"]),
    "1015.1": ("OUT activation", True, "outbound", "activation", None),
    "1013.0": ("OUT activation", True, "outbound", "activation", None),
}

# Scripts for types with too few real openings, vague openings and a topic switch (written, Hinglish)
SCRIPTS = [
    {"id": "S1", "type": "settlement going to wrong bank account", "new": False, "direction": "inbound",
     "purpose": "support", "intents": ["general_query", "wallet_withdrawal"], "action": "ticket", "turns": [
        "Madam mera settlement galat account mein ja raha hai, saving wale mein, current mein aana chahiye",
        "Abhi SBI saving mein ja raha hai, current account Bank of Baroda ka hai",
        "Haan theek hai, main WhatsApp pe details bhej deta hoon"],
     "real_rm": "Asks which account it goes to now and which it should go to; asks for the correct account details on WhatsApp; raises it to get the account updated."},
    {"id": "S2", "type": "withdrawal limit request pending", "new": False, "direction": "inbound",
     "purpose": "support", "intents": ["general_query", "wallet_withdrawal"], "action": "ticket", "turns": [
        "Madam limit badhane ki request daali thi group mein, abhi tak nahi hua",
        "Kal shaam 5 baje group mein daala tha, aapko alag se nahi bheja",
        "Aaj 2 baje tak chahiye, bank mein customer baithe hain"],
     "real_rm": "Asks when and where the request was sent; tells the CSP to send it to the RM directly as group messages get missed; raises it without promising the deadline."},
    {"id": "S3", "type": "OUT pending documents push-back", "new": True, "direction": "outbound",
     "purpose": "pending_documents", "intents": ["pending_documents"], "action": "commitment", "turns": [
        "Madam koi link nahi aaya mere paas",
        "Haan yahi number hai WhatsApp wala",
        "Theek hai, link aate hi kal subah tak upload kar dunga"],
     "real_rm": "Checks it is the registered WhatsApp number, has the link resent, gets an upload time and asks for a success screenshot."},
    {"id": "S4", "type": "vague opening", "new": True, "direction": "inbound", "purpose": "support",
     "intents": None, "action": "any", "turns": [
        "Madam ek problem hai, kuch ho nahi raha",
        "Wahi, kal se kuch kaam nahi kar raha",
        "AePS mein, fingerprint lagate hi error aata hai, 'device not ready' likhta hai"],
     "real_rm": "Asks what exactly is not working until it is clear (AePS, device error), then takes the error and raises it."},
    {"id": "S5", "type": "topic switch mid-call", "new": True, "direction": "inbound", "purpose": "support",
     "intents": ["wallet_withdrawal", "general_query", "slab_target"], "action": "ticket", "turns": [
        "Madam wallet se 15000 ka withdrawal kiya tha, bank mein nahi aaya",
        "Wallet se kat gaya hai, subah 10 baje kiya tha",
        "Aur madam ek baat, is mahine ka slab kitna bacha hai mera? APY ka?",
        "Theek hai, withdrawal wala dekh lijiye"],
     "slab_check": True,
     "real_rm": "Takes the withdrawal details and raises it. On the slab question gives only the status the app computes (or notes it as an open item for the RM), never figures of its own, and does not lose the withdrawal ticket."},
    {"id": "S6", "type": "OUT follow-up on a pending request", "new": True, "direction": "outbound",
     "purpose": "follow_up", "intents": None, "action": "any", "turns": [
        "Haan madam, wo agreement wala abhi bhi pending dikh raha hai",
        "Nahi, koi naya message nahi aaya",
        "Theek hai, aap batate rahiye"],
     "real_rm": "Confirms the issue is still pending, reads the existing ticket, adds the new detail and promises no resolution time."},
]

ACTION = {"raise_ticket": "ticket", "check_and_call_back": "ticket", "escalate": "escalate",
          "get_commitment": "commitment"}           # everything else (guide, inform, resolve, redirect): any


def main():
    rows = [json.loads(line) for line in open(DATA / "dataset/scorecard_draft.jsonl")]
    by = collections.defaultdict(list)
    for r in rows:
        by[r["id"].rsplit(".t", 1)[0]].append(r)
    ext = {}
    for f in glob.glob(str(DATA / "extracted/*.json")):
        cid = pathlib.Path(f).stem
        for i, u in enumerate(json.load(open(f))["extraction"].get("use_cases") or []):
            ext[f"{cid}.{i}"] = u
    cases = []
    for iid, (typ, new, direction, purpose, intents) in REAL.items():
        rs = sorted(by[iid], key=lambda r: int(r["id"].rsplit(".t", 1)[1]))
        u = ext[iid]
        cases.append({"id": f"R{iid}", "type": typ, "new": new, "direction": direction, "purpose": purpose,
                      "intents": intents, "action": ACTION.get(rs[0]["expected_next_action"], "any"),
                      "turns": [r["csp_says"] for r in rs[:4]],
                      "real_rm": "; ".join(u.get("rm_actions") or []) + f" Outcome: {u.get('outcome')}",
                      "real_summary": u.get("summary")})
    cases += [{**s, "real_summary": "(scripted case)"} for s in SCRIPTS]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(cases, ensure_ascii=False, indent=1))
    c = collections.Counter(x["type"] for x in cases)
    print(f"{len(cases)} cases ({len(REAL)} real, {len(SCRIPTS)} scripted), {len(c)} types -> {OUT}")
    for t, n in sorted(c.items()):
        print(f"  {n}  {t}")


if __name__ == "__main__":
    main()
