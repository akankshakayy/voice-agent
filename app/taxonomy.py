"""Issue taxonomy for CSP calls: categories, required details, priority and SLA.

Edit this file to add/rename categories. Both the Claude engine and the
rule-based fallback read from here, so they always stay in sync.
"""

CATEGORIES = {
    "dmt_failed": {
        "spoken": "money transfer",
        "label": "Money transfer (DMT) failed / pending",
        "slots": ["txn_id", "amount", "txn_date"],
        "priority": "high",
        "sla_hours": 24,
        "keywords": ["dmt", "money transfer", "transfer", "paisa nahi pahuncha", "paise nahi pahunche",
                     "beneficiary", "imps", "neft", "pending", "fail", "failed", "atak", "atka",
                     "ट्रांसफर", "पैसा नहीं पहुंचा", "पैसे नहीं पहुंचे", "पेंडिंग", "फेल"],
    },
    "aeps_issue": {
        "spoken": "AePS",
        "label": "AePS withdrawal / biometric issue",
        "slots": ["txn_id", "amount", "txn_date", "bank_name"],
        "priority": "high",
        "sla_hours": 24,
        "keywords": ["aeps", "aadhaar", "aadhar", "fingerprint", "finger", "thumb", "anguutha",
                     "angootha", "withdrawal", "nikasi", "cash nikala", "cash nahi nikla", "cash nahi mila", "paise nahi nikle",
                     "customer ka paisa kat", "customer ke khate se", "aeps fail", "aeps se", "paisa rakh liya",
                     "machine se cash", "आधार", "अंगूठा", "फिंगरप्रिंट", "निकासी",
                     "कैश नहीं निकला", "पैसा कट गया"],
    },
    "wallet_topup": {
        "spoken": "wallet load",
        "label": "Wallet load / top-up not credited",
        "slots": ["amount", "utr_or_ref", "txn_date", "payment_mode"],
        "priority": "high",
        "sla_hours": 12,
        "keywords": ["wallet", "balance", "top up", "topup", "load", "e-value", "evalue", "utr",
                     "वॉलेट", "बैलेंस", "लोड"],
    },
    "wallet_withdrawal": {
        # Use case A (the most common CSP-raised call in the real-call tree): wallet withdrawal / settlement to
        # the CSP's own bank account has not arrived. Different from wallet_topup (money INTO the wallet).
        "spoken": "wallet withdrawal",
        "label": "Wallet withdrawal not reached bank",
        "slots": ["amount", "request_time", "wallet_debited"],
        "priority": "high",
        "sla_hours": 12,
        "keywords": ["wallet withdrawal", "wallet se withdrawal", "wallet se nikala", "wallet se paisa",
                     "withdrawal request", "withdraw request", "settlement", "settle", "bank mein nahi aaya",
                     "bank me nahi aaya", "bank mein nahi aya", "bank me nahi aya", "account mein nahi aaya",
                     "account me nahi aaya", "khate mein nahi aaya", "khate me nahi aaya", "bank mein credit nahi",
                     "nikala tha wallet", "paisa nikala tha", "account mein dikh nahi", "account mein dikh hi nahi",
                     "account me dikh nahi",
                     "बैंक में नहीं आया", "खाते में नहीं आया", "सेटलमेंट", "विड्रॉल", "वॉलेट से"],
    },
    "commission": {
        "spoken": "commission",
        "label": "Commission not received / mismatch",
        "slots": ["month", "product"],
        "priority": "medium",
        "sla_hours": 72,
        "keywords": ["commission", "kamission", "incentive", "payout", "earning", "kamai",
                     "कमीशन", "इंसेंटिव", "कमाई"],
    },
    "kyc_onboarding": {
        "spoken": "KYC",
        "label": "KYC / onboarding / account activation",
        "slots": ["issue_detail"],
        "priority": "medium",
        "sla_hours": 48,
        "keywords": ["kyc", "onboarding", "activate", "activation", "document", "pan card", "verification",
                     "account band", "id band", "केवाईसी", "एक्टिवेट", "डॉक्यूमेंट", "आईडी बंद"],
    },
    "app_device": {
        "spoken": "app ya device",
        "label": "App / login / device problem",
        "slots": ["device_or_screen", "error_message"],
        "priority": "medium",
        "sla_hours": 24,
        "keywords": ["app", "login", "password", "otp", "device", "scanner", "morpho", "mantra",
                     "rd service", "error", "crash", "khul nahi", "nahi khul", "ऐप", "लॉगिन", "पासवर्ड",
                     "स्कैनर", "एरर", "खुल नहीं"],
    },
    "bbps_recharge": {
        "spoken": "bill payment",
        "label": "Bill payment / recharge failed",
        "slots": ["txn_id", "amount", "biller"],
        "priority": "medium",
        "sla_hours": 24,
        "keywords": ["bill", "bijli", "electricity", "recharge", "dth", "bbps", "fastag", "gas",
                     "बिल", "बिजली", "रिचार्ज"],
    },
    "refund_status": {
        "spoken": "refund",
        "label": "Refund status enquiry",
        "slots": ["txn_id"],
        "priority": "medium",
        "sla_hours": 24,
        "keywords": ["refund", "wapas", "vapas", "return", "रिफंड", "वापस"],
    },
    "fraud_report": {
        "spoken": "fraud",
        "label": "Suspected fraud / unauthorised activity",
        "slots": ["issue_detail"],
        "priority": "critical",
        "sla_hours": 2,
        "always_escalate": True,
        "keywords": ["fraud", "dhokha", "scam", "unauthorised", "unauthorized", "hack", "chori",
                     "फ्रॉड", "धोखा", "चोरी"],
    },
    "ticket_status": {
        "spoken": "complaint status",
        "label": "Status of an existing complaint",
        "slots": [],
        "priority": "low",
        "sla_hours": 0,
        "self_serve": True,   # agent answers from the ticket DB, no new ticket needed
        "keywords": ["ticket", "complaint ka", "shikayat", "kya hua", "status", "follow up", "followup",
                     "request bheji thi", "request di thi", "pending request", "abhi tak nahi hua", "kab tak hoga",
                     "kuch hua", "uska kya", "request ka status", "status kya", "koi update nahi", "update nahi aaya",
                     "शिकायत", "टिकट", "क्या हुआ", "अभी तक नहीं हुआ"],
    },
    "general_query": {
        "spoken": "general",
        "label": "General query / other",
        "slots": ["issue_detail"],
        "priority": "low",
        "sla_hours": 72,
        "keywords": [],
    },
}

# Outbound-only "issues": the reason the agent called. Never offered to inbound callers; no ticket when the call ends
# without a problem (the commitment is an open item in the call notes instead).
CATEGORIES.update({
    "slab_target": {
        "spoken": "slab target",
        "label": "Slab target reminder (outbound)",
        "slots": ["commitment", "commit_by"],
        "priority": "medium",
        "sla_hours": 72,
        "outbound_only": True,
        "keywords": [],
    },
    "pending_documents": {
        "spoken": "pending document",
        "label": "Pending document reminder (outbound)",
        "slots": ["document", "commit_by"],
        "priority": "medium",
        "sla_hours": 72,
        "outbound_only": True,
        "keywords": [],
    },
})

SLOT_LABELS = {
    "txn_id": "Transaction ID", "amount": "Amount (₹)", "txn_date": "Date", "bank_name": "Bank",
    "utr_or_ref": "UTR / Ref", "payment_mode": "Payment mode", "month": "Month", "product": "Product",
    "issue_detail": "Details", "device_or_screen": "Device / screen", "error_message": "Error message",
    "biller": "Biller", "request_time": "Request time", "wallet_debited": "Wallet debited?",
    "commitment": "Commitment", "commit_by": "By when", "document": "Document",
}

# Detail keys the use-case cards use (app/cards/slots.json, grows as cards are generated): data, not code
try:
    import json as _json
    import pathlib as _pl
    for _k, _v in _json.loads((_pl.Path(__file__).parent / "cards" / "slots.json").read_text(encoding="utf-8")).items():
        SLOT_LABELS.setdefault(_k, _v)
    for _c in _json.loads((_pl.Path(__file__).parent / "cards" / "reviewed.json").read_text(encoding="utf-8")).values():
        for _d in (_c.get("details") or []) if isinstance(_c, dict) else []:
            SLOT_LABELS.setdefault(_d["key"], _d["label"])
except (OSError, ValueError):
    pass

# Phrases meaning "connect me to a human / my RM"
FRAUD = ["fraud", "dhokha", "धोखा", "scam", "hack", "हैक", "chori", "चोरी", "फ्रॉड", "police", "पुलिस", "धमकी"]
HUMAN_REQUEST = ["rm से बात", "rm से ही बात", "rm से मिल", "rm से सीधे", "से बात करा", "से बात करवा", "किसी इंसान", "senior से",
                 "सीनियर से", "manager से", "किसी आदमी से", "rm se hi baat", "se baat kara", "senior se", "rm se baat", "rm sir", "rm madam", "insaan", "human", "manager se", "agent se baat",
                 "kisi aadmi", "real person", "आरएम", "मैनेजर से", "इंसान",
                 "talk to my rm", "speak to my rm", "talk to rm", "speak to rm", "connect me to", "talk to a person"]

ANGER = ["bakwas", "pagal", "gussa", "bekaar", "worst", "complaint karunga", "बकवास", "गुस्सा", "बेकार",
         "useless", "nonsense", "rubbish", "very angry", "fed up"]

# Thresholds
STT_CONFIDENCE_MIN = 0.45      # below this, a turn counts as "not understood"
INTENT_CONFIDENCE_MIN = 0.55   # below this, the agent asks a clarifying question
MAX_MISUNDERSTOOD = 2          # consecutive not-understood turns before escalation
MAX_TURNS = 12                 # safety cap on conversation length


def label(cat: str) -> str:
    return CATEGORIES.get(cat, {}).get("label", cat or "Unknown")


# Why the agent is calling a CSP (outbound calls). The console's Purpose list; the outbound playbook is per purpose.
OUTBOUND_PURPOSES = {
    "slab_target": {"label": "Slab target reminder",
                    "goal": "The system has just told the CSP their slab status and the enrolments still needed per "
                            "scheme. Get a commitment: how many of which scheme, by which date. Handle push-back as "
                            "the playbook says (few eligible customers, accounts not opening -> offer the substitute "
                            "scheme, shop was closed). Record the commitment as an open item owned by the CSP with "
                            "its date. Never state figures yourself."},
    "slab_simple": {"label": "Simple slab reminder (no counts)",
                    "goal": "Ask whether the CSP will complete the slab this month and by which date. No counts, no warning; "
                            "give the figures only if they ask."},
    "pending_documents": {"label": "Pending document reminder",
                          "goal": "Remind the CSP which document is still pending (agreement, IIBF certificate or "
                                  "police verification, from CALL CONTEXT), ask what is holding it up and by when it "
                                  "will be sent and how. Record that as an open item owned by the CSP with its date."},
    "follow_up": {"label": "Ticket follow-up",
                  "goal": "Follow up on the CSP's pending request (their tickets in CALL CONTEXT): say which request, "
                          "ask whether it is resolved for them now. If yes, action=resolved_by_agent. If not, note "
                          "what is still pending as an open item for the RM and raise or escalate as needed."},
    "activation": {"label": "Activation check-in",
                   "goal": "Check the CSP's services are active and working; note any problem as an issue."},
    "support": {"label": "Support",
                "goal": "Ask whether the CSP is facing any problem with an Eko service; if so, handle it like an "
                        "inbound issue."},
}
