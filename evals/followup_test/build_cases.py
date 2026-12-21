"""Builds the follow-up agent's scenario sets.

  dev_cases.json   the TUNING set: used while writing app/followup.py; may grow.
  cases.json       the FROZEN test set: written once, after the code was tuned on the dev set, labelled by hand from the
                   rules in harness/skills/follow_up_agent.md (skill_version 2). Never edited to make a run pass: a
                   case whose premise changes gets a note and a new id.

Every case is synthetic: CSPs "Synthetic CSP <ref>" with codes SYN001..., no phone numbers, made-up open-item text, no
call text. Times are IST. Calendar used: November-December 2026; Mon 2/9/16/23/30 Nov, Sat 7/14/21/28, Sun 8/15/22/29.

Labels (what must be flagged at as_of): "T:<ticket ref>" overdue ticket, "I:<call ref>:<item index>" overdue open item,
"R:<csp ref>:<category>" repeat issue. negatives: near-misses that must NOT be flagged, with the reason.
SLA hours by category (app/taxonomy.py): dmt_failed/aeps_issue/app_device/bbps_recharge/refund_status 24,
wallet_topup/wallet_withdrawal 12, kyc_onboarding 48, commission/general_query/slab_target/pending_documents 72,
fraud_report 2, ticket_status 0; escalated tickets 4 h (fraud 2 h).

    .venv/bin/python -m evals.followup_test.build_cases --dev      # (re)writes dev_cases.json
    .venv/bin/python -m evals.followup_test.build_cases --test     # writes cases.json once (refuses to overwrite)
"""
import argparse
import json
import pathlib
import random

HERE = pathlib.Path(__file__).parent


def C(ref, csp, at, intent=None, items=None, **kw):
    return {"ref": ref, "csp": csp, "at": at, "intent": intent, "open_items": items or [], **kw}


def T(ref, call, category, **kw):
    return {"ref": ref, "call": call, "category": category, **kw}


def I(item, owner, due):
    return {"item": item, "owner": owner, "due": due}


def N(id_, why):
    return {"id": id_, "why": why}


# ------------------------------------------------------------------------------------------------ DEV (tuning) set

def dev_cases() -> list:
    cs = []
    cs.append({"id": "dev_ticket_overdue_basic", "note": "24 h ticket created Mon 11:05, checked Tue 12:00",
               "csps": [{"ref": "A"}], "calls": [C("c1", "A", "2026-11-16 11:00", "dmt_failed")],
               "tickets": [T("t1", "c1", "dmt_failed")], "as_of": "2026-11-17 12:00",
               "expect": ["T:t1"]})
    cs.append({"id": "dev_ticket_not_yet_due", "note": "24 h ticket, checked 23 h later",
               "csps": [{"ref": "A"}], "calls": [C("c1", "A", "2026-11-16 11:00", "dmt_failed")],
               "tickets": [T("t1", "c1", "dmt_failed")], "as_of": "2026-11-17 10:00",
               "expect": [], "negatives": [N("T:t1", "due Tue 11:05")]})
    cs.append({"id": "dev_ticket_resolved_late", "note": "resolved after the SLA: not overdue now",
               "csps": [{"ref": "A"}], "calls": [C("c1", "A", "2026-11-16 11:00", "aeps_issue")],
               "tickets": [T("t1", "c1", "aeps_issue", status="resolved", closed="2026-11-18 10:00",
                             events=[["2026-11-18 10:00", "status:resolved"]])],
               "as_of": "2026-11-18 12:00", "expect": [], "negatives": [N("T:t1", "resolved")]})
    cs.append({"id": "dev_escalated_4h", "note": "escalated wallet ticket: 4 h SLA",
               "csps": [{"ref": "A"}], "calls": [C("c1", "A", "2026-11-16 11:00", "wallet_topup")],
               "tickets": [T("t1", "c1", "wallet_topup", escalated=1, status="in_progress",
                             events=[["2026-11-16 12:00", "status:in_progress"]])],
               "as_of": "2026-11-16 15:30", "expect": ["T:t1"]})
    cs.append({"id": "dev_reopened_fresh_sla", "note": "resolved Tue, reopened Thu 10:00: fresh 24 h from the reopen",
               "csps": [{"ref": "A"}], "calls": [C("c1", "A", "2026-11-16 11:00", "dmt_failed")],
               "tickets": [T("t1", "c1", "dmt_failed", status="open",
                             events=[["2026-11-17 09:00", "status:resolved"], ["2026-11-19 10:00", "status:open"]])],
               "runs": ["2026-11-19 12:00"], "as_of": "2026-11-20 09:00",
               "expect": [], "negatives": [N("T:t1", "reopened Thu 10:00, due Fri 10:00")]})
    cs.append({"id": "dev_reopened_then_overdue", "note": "reopened Thu 10:00, checked Fri 11:00",
               "csps": [{"ref": "A"}], "calls": [C("c1", "A", "2026-11-16 11:00", "dmt_failed")],
               "tickets": [T("t1", "c1", "dmt_failed", status="open",
                             events=[["2026-11-17 09:00", "status:resolved"], ["2026-11-19 10:00", "status:open"]])],
               "as_of": "2026-11-20 11:00", "expect": ["T:t1"]})
    cs.append({"id": "dev_item_tomorrow", "note": "CSP to send a photo 'tomorrow' (Mon call): due Tue 23:59",
               "csps": [{"ref": "A"}],
               "calls": [C("c1", "A", "2026-11-16 15:00", "kyc_onboarding",
                           [I("Send the shop photo for KYC", "CSP", "tomorrow"),
                            I("Check the documents", "RM", "soon")])],
               "as_of": "2026-11-18 10:00", "expect": ["I:c1:0"],
               "negatives": [N("I:c1:1", "vague due")]})
    cs.append({"id": "dev_item_within_hours", "note": "RM callback 'within 4 h' at 16:05; check 19:00 / 21:00",
               "csps": [{"ref": "A"}],
               "calls": [C("c1", "A", "2026-11-16 16:00", "general_query", [I("Call back about the new scheme", "RM", "within 4 h")])],
               "runs": ["2026-11-16 19:00"], "as_of": "2026-11-16 21:00", "expect": ["I:c1:0"]})
    cs.append({"id": "dev_item_ticket_line_skipped", "note": "the ticket's own item is not an open item",
               "csps": [{"ref": "A"}],
               "calls": [C("c1", "A", "2026-11-16 11:00", "dmt_failed",
                           [I("Ticket EKO-SYN-0001: synthetic dmt_failed", "RM", "within 24 h")])],
               "tickets": [T("t1", "c1", "dmt_failed", status="resolved", closed="2026-11-16 18:00",
                             events=[["2026-11-16 18:00", "status:resolved"]])],
               "as_of": "2026-11-18 10:00", "expect": [], "negatives": [N("I:c1:0", "ticket item")]})
    cs.append({"id": "dev_repeat_three_tickets", "note": "3 dmt_failed tickets in 10 days",
               "csps": [{"ref": "A"}],
               "calls": [C("c1", "A", "2026-11-02 11:00", "dmt_failed"), C("c2", "A", "2026-11-06 11:00", "dmt_failed"),
                         C("c3", "A", "2026-11-12 11:00", "dmt_failed")],
               "tickets": [T("t1", "c1", "dmt_failed", status="resolved", closed="2026-11-02 18:00"),
                           T("t2", "c2", "dmt_failed", status="resolved", closed="2026-11-06 18:00"),
                           T("t3", "c3", "dmt_failed", status="resolved", closed="2026-11-12 18:00")],
               "as_of": "2026-11-12 19:00", "expect": ["R:A:dmt_failed"]})
    cs.append({"id": "dev_repeat_two_only", "note": "2 raises only",
               "csps": [{"ref": "A"}],
               "calls": [C("c1", "A", "2026-11-02 11:00", "dmt_failed"), C("c2", "A", "2026-11-06 11:00", "dmt_failed")],
               "tickets": [T("t1", "c1", "dmt_failed", status="resolved", closed="2026-11-02 18:00"),
                           T("t2", "c2", "dmt_failed", status="resolved", closed="2026-11-06 18:00")],
               "as_of": "2026-11-12 19:00", "expect": [], "negatives": [N("R:A:dmt_failed", "2 raises")]})
    cs.append({"id": "dev_repeat_with_chase", "note": "ticket, then 2 status calls while it is open = 3 raises; "
                                                      "the open ticket is also overdue",
               "csps": [{"ref": "A"}],
               "calls": [C("c1", "A", "2026-11-16 11:00", "refund_status"),
                         C("c2", "A", "2026-11-17 15:00", "ticket_status", outcome="resolved_by_agent"),
                         C("c3", "A", "2026-11-18 15:00", "ticket_status", outcome="resolved_by_agent")],
               "tickets": [T("t1", "c1", "refund_status")],
               "as_of": "2026-11-18 16:00", "expect": ["R:A:refund_status", "T:t1"]})
    cs.append({"id": "dev_repeat_duplicates_proposal", "note": "3 open topup tickets: repeat, 3 overdue, propose "
                                                               "closing the 2 older as duplicates",
               "csps": [{"ref": "A"}],
               "calls": [C("c1", "A", "2026-11-16 10:00", "wallet_topup"), C("c2", "A", "2026-11-16 14:00", "wallet_topup"),
                         C("c3", "A", "2026-11-17 10:00", "wallet_topup")],
               "tickets": [T("t1", "c1", "wallet_topup"), T("t2", "c2", "wallet_topup"), T("t3", "c3", "wallet_topup")],
               "as_of": "2026-11-18 11:00", "expect": ["R:A:wallet_topup", "T:t1", "T:t2", "T:t3"],
               "expect_proposals": ["close:t1", "close:t2"]})
    cs.append({"id": "dev_rm_category_counts", "note": "the RM re-categorised one ticket to the same issue",
               "csps": [{"ref": "A"}],
               "calls": [C("c1", "A", "2026-11-02 11:00"), C("c2", "A", "2026-11-05 11:00"), C("c3", "A", "2026-11-09 11:00")],
               "tickets": [T("t1", "c1", "app_device", status="closed", closed="2026-11-02 17:00"),
                           T("t2", "c2", "unclassified", rm_category="app_device", status="closed", closed="2026-11-05 17:00"),
                           T("t3", "c3", "app_device", status="closed", closed="2026-11-09 17:00")],
               "as_of": "2026-11-09 18:00", "expect": ["R:A:app_device"]})
    cs.append({"id": "dev_simulated_left_out", "note": "test calls (simulated) are not tracked",
               "csps": [{"ref": "A"}],
               "calls": [C("c1", "A", "2026-11-16 11:00", "dmt_failed", simulated=1)],
               "tickets": [T("t1", "c1", "dmt_failed")], "as_of": "2026-11-18 11:00",
               "expect": [], "negatives": [N("T:t1", "simulated call")]})
    cs.append({"id": "dev_item_weekday_and_date", "note": "Fri call: 'Monday' and '25 Nov' and 'by 5 pm'",
               "csps": [{"ref": "A"}],
               "calls": [C("c1", "A", "2026-11-20 11:00", "pending_documents",
                           [I("Send the PAN copy", "CSP", "Monday"), I("Bank form", "CSP", "25 Nov"),
                            I("Share the agreement link", "RM", "by 5 pm")])],
               "as_of": "2026-11-24 10:00", "expect": ["I:c1:0", "I:c1:2"],
               "negatives": [N("I:c1:1", "due 25 Nov 23:59")]})
    cs.append({"id": "dev_item_day_of_month", "note": "Tue 10 Nov call: '20th of this month' = Fri 20, '5th' = Sat 5 Dec",
               "csps": [{"ref": "A"}],
               "calls": [C("c1", "A", "2026-11-10 11:00", "slab_target",
                           [I("Complete the APY target", "CSP", "20th of this month"), I("Send the photo", "CSP", "5th")])],
               "as_of": "2026-11-21 10:00", "expect": ["I:c1:0"], "negatives": [N("I:c1:1", "due 5 Dec")]})
    # a normal fortnight: many CSPs, every ticket closed in time, at most 2 raises per issue, open items not yet due
    rng = random.Random(7)
    csps = [{"ref": f"N{i}", "rm": 1 + i % 2} for i in range(12)]
    calls, tickets = [], []
    cats = ["dmt_failed", "aeps_issue", "app_device", "commission", "kyc_onboarding", "bbps_recharge"]
    k = 0
    for i, c in enumerate(csps):
        for j, cat in enumerate(rng.sample(cats, 3)):
            for rep in range(rng.choice([1, 2])):
                k += 1
                day = 3 + (i + 5 * j + 6 * rep) % 22
                at = f"2026-11-{day:02d} {10 + rng.randrange(8):02d}:00"
                calls.append(C(f"n{k}", c["ref"], at, cat))
                tickets.append(T(f"nt{k}", f"n{k}", cat, status="resolved",
                                 closed=f"2026-11-{day:02d} {19:02d}:30"))
    calls.append(C("n_open", "N0", "2026-11-25 17:00", "general_query", [I("Visit for the banner", "RM", "next week")]))
    cs.append({"id": "dev_normal_fortnight", "note": "busy normal weeks: nothing to flag", "csps": csps,
               "calls": calls, "tickets": tickets, "as_of": "2026-11-26 12:00", "expect": []})
    return cs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev", action="store_true")
    ap.add_argument("--test", action="store_true")
    a = ap.parse_args()
    if a.dev:
        (HERE / "dev_cases.json").write_text(json.dumps({"cases": dev_cases()}, indent=1) + "\n")
        print(f"dev_cases.json: {len(dev_cases())} cases")
    if a.test:
        p = HERE / "cases.json"
        if p.exists():
            raise SystemExit("cases.json is frozen: refusing to overwrite (a changed case gets a new id)")
        from evals.followup_test.test_cases import test_cases
        cases = test_cases()
        p.write_text(json.dumps({"frozen": "2026-12-21", "skill_version": 2, "cases": cases}, indent=1) + "\n")
        print(f"cases.json: {len(cases)} cases")


if __name__ == "__main__":
    main()
