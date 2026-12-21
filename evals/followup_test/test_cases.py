"""The FROZEN test set's scenarios (written once into cases.json by build_cases.py --test).

Written on 21 Dec 2026 after the code was tuned on the dev set, BEFORE any run of the code on these scenarios. Every
label was worked out by hand from the rules in harness/skills/follow_up_agent.md (skill_version 2); the arithmetic is in
each note. Calls last 5 minutes unless said: a ticket is created at call start + 5 min, an open item's due text is read
from the call end (start + 5 min). Mon 2/9/16/23/30 Nov; Sat 7/14/21/28; Sun 8/15/22/29.
"""
import random

from evals.followup_test.build_cases import C, I, N, T


def test_cases() -> list:
    cs = []
    add = cs.append
    A = [{"ref": "A"}]
    AB = [{"ref": "A"}, {"ref": "B", "rm": 2}]

    # ------------------------------------------------------------------ overdue tickets
    add({"id": "t_sla_boundary_exact", "note": "dmt 24 h: created Mon 16 10:05, due Tue 17 10:05; checked at exactly 10:05",
         "csps": A, "calls": [C("c1", "A", "2026-11-16 10:00", "dmt_failed")], "tickets": [T("t1", "c1", "dmt_failed")],
         "as_of": "2026-11-17 10:05", "expect": [], "negatives": [N("T:t1", "exactly at the due time")]})
    add({"id": "t_sla_boundary_one_minute_after", "note": "same ticket, checked Tue 10:06",
         "csps": A, "calls": [C("c1", "A", "2026-11-16 10:00", "dmt_failed")], "tickets": [T("t1", "c1", "dmt_failed")],
         "as_of": "2026-11-17 10:06", "expect": ["T:t1"]})
    add({"id": "t_wallet_12h_and_commission_72h", "note": "withdrawal 12 h created Mon 09:05 due 21:05 -> overdue at "
                                                         "21:30; commission 72 h created 09:35 due Thu 09:35 -> not",
         "csps": AB, "calls": [C("c1", "A", "2026-11-16 09:00", "wallet_withdrawal"),
                               C("c2", "B", "2026-11-16 09:30", "commission")],
         "tickets": [T("t1", "c1", "wallet_withdrawal"), T("t2", "c2", "commission")],
         "as_of": "2026-11-16 21:30", "expect": ["T:t1"], "negatives": [N("T:t2", "due Thu 19 09:35")]})
    add({"id": "t_kyc_48h_five_minutes_before", "note": "kyc 48 h created Mon 11:05 due Wed 11:05; checked Wed 11:00",
         "csps": A, "calls": [C("c1", "A", "2026-11-16 11:00", "kyc_onboarding")],
         "tickets": [T("t1", "c1", "kyc_onboarding")], "as_of": "2026-11-18 11:00", "expect": [],
         "negatives": [N("T:t1", "5 min before due")]})
    add({"id": "t_escalated_fraud_2h_vs_aeps_4h", "note": "escalated fraud 2 h: created 14:05 due 16:05 -> overdue at "
                                                         "16:30; escalated aeps 4 h due 18:05 -> not",
         "csps": AB, "calls": [C("c1", "A", "2026-11-16 14:00", "fraud_report"),
                               C("c2", "B", "2026-11-16 14:00", "aeps_issue")],
         "tickets": [T("t1", "c1", "fraud_report", escalated=1, priority="critical"),
                     T("t2", "c2", "aeps_issue", escalated=1, priority="high")],
         "as_of": "2026-11-16 16:30", "expect": ["T:t1"], "negatives": [N("T:t2", "escalated 4 h, due 18:05")]})
    add({"id": "t_weekend_sla_keeps_running", "note": "app_device created Sat 21 12:05, due Sun 22 12:05 (calendar SLA); "
                                                     "checked Sun 15:00",
         "csps": A, "calls": [C("c1", "A", "2026-11-21 12:00", "app_device")], "tickets": [T("t1", "c1", "app_device")],
         "as_of": "2026-11-22 15:00", "expect": ["T:t1"]})
    add({"id": "t_weekend_not_yet_due", "note": "bbps created Sat 21 18:05, due Sun 22 18:05; checked Sun 17:00",
         "csps": A, "calls": [C("c1", "A", "2026-11-21 18:00", "bbps_recharge")],
         "tickets": [T("t1", "c1", "bbps_recharge")], "as_of": "2026-11-22 17:00", "expect": [],
         "negatives": [N("T:t1", "due Sun 18:05")]})
    add({"id": "t_resolved_or_closed_never_overdue", "note": "resolved in time, and closed 2 days late: neither flagged",
         "csps": AB, "calls": [C("c1", "A", "2026-11-16 10:00", "dmt_failed"), C("c2", "B", "2026-11-16 10:00", "aeps_issue")],
         "tickets": [T("t1", "c1", "dmt_failed", status="resolved", closed="2026-11-16 18:00",
                       events=[["2026-11-16 18:00", "status:resolved"]]),
                     T("t2", "c2", "aeps_issue", status="closed", closed="2026-11-19 12:00",
                       events=[["2026-11-19 12:00", "status:closed"]])],
         "as_of": "2026-11-20 10:00", "expect": [], "negatives": [N("T:t1", "resolved"), N("T:t2", "closed late")]})
    add({"id": "t_reopened_overdue", "note": "refund created Mon 2 10:05, resolved Tue 3, reopened Mon 16 12:00 -> due "
                                            "Tue 17 12:00; checked 12:30",
         "csps": A, "calls": [C("c1", "A", "2026-11-02 10:00", "refund_status")],
         "tickets": [T("t1", "c1", "refund_status", events=[["2026-11-03 09:00", "status:resolved"],
                                                             ["2026-11-16 12:00", "status:open"]])],
         "as_of": "2026-11-17 12:30", "expect": ["T:t1"]})
    add({"id": "t_reopened_not_yet_due", "note": "same, checked Tue 17 11:30: original due long past, fresh SLA not",
         "csps": A, "calls": [C("c1", "A", "2026-11-02 10:00", "refund_status")],
         "tickets": [T("t1", "c1", "refund_status", events=[["2026-11-03 09:00", "status:resolved"],
                                                             ["2026-11-16 12:00", "status:open"]])],
         "as_of": "2026-11-17 11:30", "expect": [], "negatives": [N("T:t1", "reopened Mon 12:00, due Tue 12:00")]})
    add({"id": "t_reopened_twice_then_in_progress", "note": "dmt created Mon 9 10:05; resolved Tue 10; reopened Wed 11; "
                                                           "resolved Wed 11 15:00; reopened Mon 16 09:00 (due Tue 17 "
                                                           "09:00); in_progress Mon 16 11:00 is not a reopen; checked Tue 08:00",
         "csps": A, "calls": [C("c1", "A", "2026-11-09 10:00", "dmt_failed")],
         "tickets": [T("t1", "c1", "dmt_failed", status="in_progress",
                       events=[["2026-11-10 09:00", "status:resolved"], ["2026-11-11 10:00", "status:open"],
                               ["2026-11-11 15:00", "status:resolved"], ["2026-11-16 09:00", "status:open"],
                               ["2026-11-16 11:00", "status:in_progress"]])],
         "as_of": "2026-11-17 08:00", "expect": [], "negatives": [N("T:t1", "last reopen Mon 09:00, due Tue 09:00")]})
    add({"id": "t_in_progress_overdue", "note": "aeps created Mon 16 10:05, in_progress at 12:00 (no resolve before), "
                                               "due Tue 10:05; checked Tue 10:30",
         "csps": A, "calls": [C("c1", "A", "2026-11-16 10:00", "aeps_issue")],
         "tickets": [T("t1", "c1", "aeps_issue", status="in_progress", events=[["2026-11-16 12:00", "status:in_progress"]])],
         "as_of": "2026-11-17 10:30", "expect": ["T:t1"]})
    add({"id": "t_zero_sla_category", "note": "a ticket_status ticket has no SLA (0 h): never overdue",
         "csps": A, "calls": [C("c1", "A", "2026-11-16 10:00", "ticket_status")],
         "tickets": [T("t1", "c1", "ticket_status", sla_h=0)], "as_of": "2026-11-20 10:00", "expect": [],
         "negatives": [N("T:t1", "no SLA")]})
    add({"id": "t_missing_sla_uses_category", "note": "no sla_due_at: commission 72 h. t1 created Mon 16 10:05 due Thu "
                                                     "19 10:05 -> overdue at Thu 11:00; t2 created Tue 17 10:05 due Fri",
         "csps": AB, "calls": [C("c1", "A", "2026-11-16 10:00", "commission"), C("c2", "B", "2026-11-17 10:00", "commission")],
         "tickets": [T("t1", "c1", "commission", no_sla=True), T("t2", "c2", "commission", no_sla=True)],
         "as_of": "2026-11-19 11:00", "expect": ["T:t1"], "negatives": [N("T:t2", "due Fri 20 10:05")]})
    add({"id": "t_simulated_left_out", "note": "two overdue dmt tickets; the test call's (simulated) is not tracked",
         "csps": AB, "calls": [C("c1", "A", "2026-11-16 10:00", "dmt_failed", simulated=1),
                               C("c2", "B", "2026-11-16 10:00", "dmt_failed")],
         "tickets": [T("t1", "c1", "dmt_failed"), T("t2", "c2", "dmt_failed")],
         "as_of": "2026-11-18 10:00", "expect": ["T:t2"], "negatives": [N("T:t1", "simulated call")]})
    add({"id": "t_ticket_without_call", "note": "a ticket made by hand (no call): aeps created Mon 10:00, due Tue 10:00",
         "csps": A, "calls": [], "tickets": [T("t1", None, "aeps_issue", csp="A", created="2026-11-16 10:00")],
         "as_of": "2026-11-17 11:00", "expect": ["T:t1"]})

    # ------------------------------------------------------------------ overdue open items
    add({"id": "i_tomorrow_end_of_day", "note": "Mon 16 call ends 15:05: 'tomorrow' = Tue 23:59 -> overdue Wed 00:30; "
                                               "'by Wednesday' = Wed 23:59 -> not",
         "csps": A, "calls": [C("c1", "A", "2026-11-16 15:00", "kyc_onboarding",
                               [I("Send the shop photo for KYC", "CSP", "tomorrow"),
                                I("Upload the address proof", "CSP", "by Wednesday")])],
         "as_of": "2026-11-18 00:30", "expect": ["I:c1:0"], "negatives": [N("I:c1:1", "due Wed 23:59")]})
    add({"id": "i_today_same_evening", "note": "'today' from a Mon 15:05 call = Mon 23:59; checked 23:30",
         "csps": A, "calls": [C("c1", "A", "2026-11-16 15:00", "general_query", [I("Call back with the slab figures", "RM", "today")])],
         "as_of": "2026-11-16 23:30", "expect": [], "negatives": [N("I:c1:0", "due 23:59")]})
    add({"id": "i_within_hours", "note": "call ends 10:05: 'within 2 hours' = 12:05 -> overdue at 12:10; '48 hours' = Wed 10:05",
         "csps": A, "calls": [C("c1", "A", "2026-11-16 10:00", "general_query",
                               [I("Confirm the settlement account", "RM", "within 2 hours"),
                                I("Courier the device", "Eko", "within 48 hours")])],
         "as_of": "2026-11-16 12:10", "expect": ["I:c1:0"], "negatives": [N("I:c1:1", "due Wed 10:05")]})
    add({"id": "i_friday_call_checked_saturday", "note": "Fri 20 16:05: 'Monday' = Mon 23 23:59 (no); 'kal' = Sat 23:59 "
                                                        "(no at Sat 12:00); 'by 5 pm' = Fri 17:00 (yes)",
         "csps": A, "calls": [C("c1", "A", "2026-11-20 16:00", "pending_documents",
                               [I("Send the GST certificate", "CSP", "Monday"), I("Share the bank letter", "CSP", "kal"),
                                I("Mail the agreement copy", "RM", "by 5 pm")])],
         "as_of": "2026-11-21 12:00", "expect": ["I:c1:2"],
         "negatives": [N("I:c1:0", "due Mon 23"), N("I:c1:1", "due Sat 23:59")]})
    add({"id": "i_weekend_passes", "note": "Fri 20 11:05 'tomorrow' = Sat 21 23:59; checked Mon 23 10:00: overdue",
         "csps": A, "calls": [C("c1", "A", "2026-11-20 11:00", "pending_documents", [I("Send the cancelled cheque", "CSP", "tomorrow")])],
         "as_of": "2026-11-23 10:00", "expect": ["I:c1:0"]})
    add({"id": "i_date_formats", "note": "Tue 10 Nov call; checked Thu 19 10:00: 15/11 (Sun 15) yes, Nov 20 no, "
                                        "2026-11-12 yes, 18th November (Wed 18 23:59) yes",
         "csps": A, "calls": [C("c1", "A", "2026-11-10 11:00", "pending_documents",
                               [I("Form A", "CSP", "15/11"), I("Form B", "CSP", "Nov 20"), I("Form C", "CSP", "2026-11-12"),
                                I("Form D", "CSP", "18th November")])],
         "as_of": "2026-11-19 10:00", "expect": ["I:c1:0", "I:c1:2", "I:c1:3"], "negatives": [N("I:c1:1", "due Fri 20")]})
    add({"id": "i_lapses_after_14_days", "note": "Mon 2 Nov call: 'tomorrow' = Tue 3 23:59, 16.4 days before Fri 20 10:00 "
                                                "-> lapsed; 'Nov 10' = Tue 10 23:59, 9.4 days -> flagged",
         "csps": A, "calls": [C("c1", "A", "2026-11-02 11:00", "pending_documents",
                               [I("Old photo request", "CSP", "tomorrow"), I("Pending form", "CSP", "Nov 10")])],
         "as_of": "2026-11-20 10:00", "expect": ["I:c1:1"], "negatives": [N("I:c1:0", "more than 14 days past due")]})
    add({"id": "i_vague_or_missing_due", "note": "no usable due time: never flagged",
         "csps": A, "calls": [C("c1", "A", "2026-11-02 11:00", "general_query",
                               [I("Visit the shop", "RM", "soon"), I("Check the scheme", "RM", ""),
                                {"item": "Send the brochure", "owner": "RM"}, I("Arrange the banner", "Eko", "jaldi"),
                                I("Discuss the target", "RM", "after the meeting")])],
         "as_of": "2026-11-12 10:00", "expect": [],
         "negatives": [N("I:c1:0", "soon"), N("I:c1:1", "empty"), N("I:c1:2", "no due"), N("I:c1:3", "jaldi"),
                       N("I:c1:4", "no date")]})
    add({"id": "i_replaced_by_later_mention", "note": "A says 'tomorrow' Mon 16 then 'Friday' Wed 18 for the same item: "
                                                     "only Fri 20 counts (not due Thu 19); B's same text 'tomorrow' is overdue",
         "csps": AB, "calls": [C("c1", "A", "2026-11-16 11:00", "pending_documents", [I("Send cancelled cheque", "CSP", "tomorrow")]),
                               C("c2", "A", "2026-11-18 10:00", "pending_documents", [I("send cancelled  cheque.", "CSP", "Friday")]),
                               C("c3", "B", "2026-11-16 11:00", "pending_documents", [I("Send cancelled cheque", "CSP", "tomorrow")])],
         "as_of": "2026-11-19 10:00", "expect": ["I:c3:0"],
         "negatives": [N("I:c1:0", "replaced by the later mention"), N("I:c2:0", "due Fri 20")]})
    add({"id": "i_rm_item_done_with_resolved_ticket", "note": "ticket resolved Mon 17:00: the RM item is done, the CSP "
                                                             "item is not (due Mon 23:59, checked Tue 10:00); the "
                                                             "ticket's own line is not an item",
         "csps": A, "calls": [C("c1", "A", "2026-11-16 11:00", "dmt_failed",
                               [I("Confirm the reversal with ops", "RM", "today"),
                                I("Share the transaction screenshot", "CSP", "today"),
                                I("Ticket EKO-SYN-0001: synthetic dmt_failed", "RM", "within 24 h")])],
         "tickets": [T("t1", "c1", "dmt_failed", status="resolved", closed="2026-11-16 17:00",
                       events=[["2026-11-16 17:00", "status:resolved"]])],
         "as_of": "2026-11-17 10:00", "expect": ["I:c1:1"],
         "negatives": [N("I:c1:0", "RM item, ticket resolved"), N("I:c1:2", "the ticket's line"), N("T:t1", "resolved")]})
    add({"id": "i_eko_item_ticket_still_open", "note": "Eko item 'today' (Tue 23:59) from a call whose ticket is open: "
                                                      "overdue Wed 09:00; the ticket (due Wed 10:05) is not",
         "csps": A, "calls": [C("c1", "A", "2026-11-17 10:00", "dmt_failed", [I("Eko to reverse the debit", "Eko", "today")])],
         "tickets": [T("t1", "c1", "dmt_failed")],
         "as_of": "2026-11-18 09:00", "expect": ["I:c1:0"], "negatives": [N("T:t1", "due Wed 10:05")]})
    add({"id": "i_clock_times", "note": "Mon 11:05 call: '4 baje' = 16:00 (yes at 16:30); 'tomorrow 11 am' = Tue 11:00 (no)",
         "csps": A, "calls": [C("c1", "A", "2026-11-16 11:00", "general_query",
                               [I("Send the training link", "RM", "4 baje"), I("Demo of the new app", "RM", "tomorrow 11 am")])],
         "as_of": "2026-11-16 16:30", "expect": ["I:c1:0"], "negatives": [N("I:c1:1", "due Tue 11:00")]})
    add({"id": "i_month_end_and_next_week", "note": "Mon 23 call: 'month end' = Mon 30 23:59 (yes at Tue 1 Dec 09:00); "
                                                   "'next week' = Sat 5 Dec (no)",
         "csps": A, "calls": [C("c1", "A", "2026-11-23 11:00", "slab_target",
                               [I("Reach the PMJDY target", "CSP", "month end"), I("Review visit", "RM", "next week")])],
         "as_of": "2026-12-01 09:00", "expect": ["I:c1:0"], "negatives": [N("I:c1:1", "due Sat 5 Dec")]})
    add({"id": "i_simulated_left_out", "note": "a test call's open item is not tracked",
         "csps": A, "calls": [C("c1", "A", "2026-11-16 11:00", "general_query", [I("Test item", "RM", "today")], simulated=1)],
         "as_of": "2026-11-18 10:00", "expect": [], "negatives": [N("I:c1:0", "simulated call")]})

    # ------------------------------------------------------------------ repeat issues
    def closed_t(ref, call, cat, day, **kw):
        return T(ref, call, cat, status="closed", closed=f"{day} 17:00", **kw)

    add({"id": "r_three_in_window", "note": "dmt Mon 2, Mon 9, Mon 16 Nov (3rd created 10:05); checked Mon 16 12:00",
         "csps": A, "calls": [C(f"c{i}", "A", f"2026-11-{d:02d} 10:00", "dmt_failed") for i, d in ((1, 2), (2, 9), (3, 16))],
         "tickets": [closed_t(f"t{i}", f"c{i}", "dmt_failed", f"2026-11-{d:02d}") for i, d in ((1, 2), (2, 9), (3, 16))],
         "as_of": "2026-11-16 12:00", "expect": ["R:A:dmt_failed"]})
    add({"id": "r_window_edge", "note": "window 30 days back from Sun 15 Nov 10:00 = Fri 16 Oct 10:00: A's Oct 15 raise is "
                                       "out (2 left); B's Oct 17 raise is in (3)",
         "csps": AB,
         "calls": [C("a1", "A", "2026-10-15 10:00", "aeps_issue"), C("a2", "A", "2026-11-09 10:00", "aeps_issue"),
                   C("a3", "A", "2026-11-14 10:00", "aeps_issue"), C("b1", "B", "2026-10-17 10:00", "aeps_issue"),
                   C("b2", "B", "2026-11-09 10:00", "aeps_issue"), C("b3", "B", "2026-11-14 10:00", "aeps_issue")],
         "tickets": [closed_t("ta1", "a1", "aeps_issue", "2026-10-15"), closed_t("ta2", "a2", "aeps_issue", "2026-11-09"),
                     closed_t("ta3", "a3", "aeps_issue", "2026-11-14"), closed_t("tb1", "b1", "aeps_issue", "2026-10-17"),
                     closed_t("tb2", "b2", "aeps_issue", "2026-11-09"), closed_t("tb3", "b3", "aeps_issue", "2026-11-14")],
         "as_of": "2026-11-15 10:00", "expect": ["R:B:aeps_issue"], "negatives": [N("R:A:aeps_issue", "31 days")]})
    add({"id": "r_different_category_same_csp", "note": "A: dmt, aeps, dmt, app_device: no category 3 times",
         "csps": A, "calls": [C(f"c{i}", "A", f"2026-11-{d:02d} 10:00") for i, d in ((1, 2), (2, 5), (3, 9), (4, 12))],
         "tickets": [closed_t("t1", "c1", "dmt_failed", "2026-11-02"), closed_t("t2", "c2", "aeps_issue", "2026-11-05"),
                     closed_t("t3", "c3", "dmt_failed", "2026-11-09"), closed_t("t4", "c4", "app_device", "2026-11-12")],
         "as_of": "2026-11-12 18:00", "expect": [],
         "negatives": [N("R:A:dmt_failed", "2"), N("R:A:aeps_issue", "1"), N("R:A:app_device", "1")]})
    add({"id": "r_same_category_different_csps", "note": "dmt from A, B and C: one each",
         "csps": [{"ref": "A"}, {"ref": "B"}, {"ref": "C"}],
         "calls": [C("c1", "A", "2026-11-02 10:00"), C("c2", "B", "2026-11-05 10:00"), C("c3", "C", "2026-11-09 10:00")],
         "tickets": [closed_t("t1", "c1", "dmt_failed", "2026-11-02"), closed_t("t2", "c2", "dmt_failed", "2026-11-05"),
                     closed_t("t3", "c3", "dmt_failed", "2026-11-09")],
         "as_of": "2026-11-09 18:00", "expect": [],
         "negatives": [N("R:A:dmt_failed", "1"), N("R:B:dmt_failed", "1"), N("R:C:dmt_failed", "1")]})
    add({"id": "r_reopen_is_not_a_new_raise", "note": "refund t1 Mon 2, resolved Tue 3, reopened Thu 12 09:00 (due Fri "
                                                     "13 09:00), t2 Thu 12 11:05 resolved 16:00: 2 raises; t1 not overdue at 18:00",
         "csps": A, "calls": [C("c1", "A", "2026-11-02 10:00", "refund_status"), C("c2", "A", "2026-11-12 11:00", "refund_status")],
         "tickets": [T("t1", "c1", "refund_status", events=[["2026-11-03 09:00", "status:resolved"],
                                                             ["2026-11-12 09:00", "status:open"]]),
                     T("t2", "c2", "refund_status", status="resolved", closed="2026-11-12 16:00")],
         "as_of": "2026-11-12 18:00", "expect": [],
         "negatives": [N("R:A:refund_status", "2 raises"), N("T:t1", "reopened, due Fri 09:00")]})
    add({"id": "r_status_calls_on_open_ticket", "note": "topup t1 Mon 16 10:05 (12 h, due 22:05), status calls Mon 15:00 "
                                                       "and Tue 09:00 while open = 3 raises; t1 overdue at Tue 10:00",
         "csps": A, "calls": [C("c1", "A", "2026-11-16 10:00", "wallet_topup"),
                              C("c2", "A", "2026-11-16 15:00", "ticket_status", outcome="resolved_by_agent"),
                              C("c3", "A", "2026-11-17 09:00", "ticket_status", outcome="resolved_by_agent")],
         "tickets": [T("t1", "c1", "wallet_topup")],
         "as_of": "2026-11-17 10:00", "expect": ["R:A:wallet_topup", "T:t1"]})
    add({"id": "r_status_calls_after_resolution", "note": "commission t1 Mon 9 resolved Tue 10 12:00; status calls Wed 11, "
                                                         "Thu 12 come after: not raises",
         "csps": A, "calls": [C("c1", "A", "2026-11-09 10:00", "commission"),
                              C("c2", "A", "2026-11-11 10:00", "ticket_status", outcome="resolved_by_agent"),
                              C("c3", "A", "2026-11-12 10:00", "ticket_status", outcome="resolved_by_agent")],
         "tickets": [T("t1", "c1", "commission", status="resolved", closed="2026-11-10 12:00",
                       events=[["2026-11-10 12:00", "status:resolved"]])],
         "as_of": "2026-11-12 12:00", "expect": [], "negatives": [N("R:A:commission", "1 raise"), N("T:t1", "resolved")]})
    add({"id": "r_status_calls_without_tickets", "note": "3 status calls, the CSP has no ticket: nothing to count",
         "csps": A, "calls": [C(f"c{i}", "A", f"2026-11-1{i} 10:00", "ticket_status", outcome="resolved_by_agent") for i in (1, 2, 3)],
         "as_of": "2026-11-13 12:00", "expect": [], "negatives": [N("R:A:ticket_status", "not an issue")]})
    add({"id": "r_rm_category_decides", "note": "t1 dmt re-categorised aeps by the RM, t2 aeps, t3 aeps: aeps x3; t4 aeps "
                                               "re-categorised bbps does not count for aeps; dmt x0",
         "csps": A, "calls": [C(f"c{i}", "A", f"2026-11-{d:02d} 10:00") for i, d in ((1, 2), (2, 5), (3, 9), (4, 12))],
         "tickets": [closed_t("t1", "c1", "dmt_failed", "2026-11-02", rm_category="aeps_issue"),
                     closed_t("t2", "c2", "aeps_issue", "2026-11-05"), closed_t("t3", "c3", "aeps_issue", "2026-11-09"),
                     closed_t("t4", "c4", "aeps_issue", "2026-11-12", rm_category="bbps_recharge")],
         "as_of": "2026-11-12 18:00", "expect": ["R:A:aeps_issue"],
         "negatives": [N("R:A:dmt_failed", "re-categorised"), N("R:A:bbps_recharge", "1")]})
    add({"id": "r_two_tickets_one_call", "note": "two dmt tickets from one call count once; plus one more call = 2",
         "csps": A, "calls": [C("c1", "A", "2026-11-02 10:00", "dmt_failed"), C("c2", "A", "2026-11-09 10:00", "dmt_failed")],
         "tickets": [closed_t("t1", "c1", "dmt_failed", "2026-11-02"), closed_t("t2", "c1", "dmt_failed", "2026-11-02"),
                     closed_t("t3", "c2", "dmt_failed", "2026-11-09")],
         "as_of": "2026-11-09 18:00", "expect": [], "negatives": [N("R:A:dmt_failed", "2 calls")]})
    add({"id": "r_general_query_is_not_an_issue", "note": "3 general_query tickets",
         "csps": A, "calls": [C(f"c{i}", "A", f"2026-11-{d:02d} 10:00", "general_query") for i, d in ((1, 2), (2, 5), (3, 9))],
         "tickets": [closed_t(f"t{i}", f"c{i}", "general_query", f"2026-11-{d:02d}") for i, d in ((1, 2), (2, 5), (3, 9))],
         "as_of": "2026-11-09 18:00", "expect": [], "negatives": [N("R:A:general_query", "not an issue")]})
    add({"id": "r_open_duplicates_proposed", "note": "bbps t1 Mon 16 10:05, t2 Tue 17 10:05, t3 Wed 18 10:05, all open; "
                                                    "Wed 11:00: repeat; t1 (due Tue 10:05) and t2 (due Wed 10:05) overdue; "
                                                    "propose closing t1 and t2 as duplicates of t3",
         "csps": A, "calls": [C(f"c{i}", "A", f"2026-11-{d} 10:00", "bbps_recharge") for i, d in ((1, 16), (2, 17), (3, 18))],
         "tickets": [T(f"t{i}", f"c{i}", "bbps_recharge") for i in (1, 2, 3)],
         "as_of": "2026-11-18 11:00", "expect": ["R:A:bbps_recharge", "T:t1", "T:t2"],
         "negatives": [N("T:t3", "due Thu 10:05")], "expect_proposals": ["close:t1", "close:t2"]})
    add({"id": "r_one_open_no_proposal", "note": "kyc t1, t2 closed, t3 open (not due): repeat, nothing to propose",
         "csps": A, "calls": [C(f"c{i}", "A", f"2026-11-{d:02d} 10:00", "kyc_onboarding") for i, d in ((1, 2), (2, 9), (3, 16))],
         "tickets": [closed_t("t1", "c1", "kyc_onboarding", "2026-11-02"), closed_t("t2", "c2", "kyc_onboarding", "2026-11-09"),
                     T("t3", "c3", "kyc_onboarding")],
         "as_of": "2026-11-16 15:00", "expect": ["R:A:kyc_onboarding"], "negatives": [N("T:t3", "due Wed 10:05")]})
    add({"id": "r_simulated_raise_left_out", "note": "3 dmt tickets, one from a test call: 2 count",
         "csps": A, "calls": [C("c1", "A", "2026-11-02 10:00", "dmt_failed"), C("c2", "A", "2026-11-05 10:00", "dmt_failed", simulated=1),
                              C("c3", "A", "2026-11-09 10:00", "dmt_failed")],
         "tickets": [closed_t(f"t{i}", f"c{i}", "dmt_failed", f"2026-11-{d:02d}") for i, d in ((1, 2), (2, 5), (3, 9))],
         "as_of": "2026-11-09 18:00", "expect": [], "negatives": [N("R:A:dmt_failed", "one raise is a test call")]})
    add({"id": "r_fourth_raise_one_flag", "note": "4 app_device raises: one repeat flag",
         "csps": A, "calls": [C(f"c{i}", "A", f"2026-11-{d:02d} 10:00", "app_device") for i, d in ((1, 2), (2, 5), (3, 9), (4, 12))],
         "tickets": [closed_t(f"t{i}", f"c{i}", "app_device", f"2026-11-{d:02d}") for i, d in ((1, 2), (2, 5), (3, 9), (4, 12))],
         "as_of": "2026-11-12 18:00", "expect": ["R:A:app_device"]})

    # ------------------------------------------------------------------ a busy normal month with two planted problems
    rng = random.Random(2026)
    csps = [{"ref": f"M{i}", "rm": 1 + i % 2} for i in range(20)] + [{"ref": "P1"}, {"ref": "P2", "rm": 2}]
    cats = ["dmt_failed", "aeps_issue", "app_device", "commission", "kyc_onboarding", "bbps_recharge", "refund_status",
            "wallet_topup"]
    calls, tickets, k = [], [], 0
    for i in range(20):
        for j, cat in enumerate(rng.sample(cats, 3)):
            for rep in range(rng.choice([1, 2])):          # at most 2 raises of an issue per CSP: never a repeat
                k += 1
                day = 1 + (2 * i + 7 * j + 9 * rep) % 24      # 1..24 Nov
                hour = 10 + rng.randrange(6)                  # created 10:05..15:05, closed same day 16:30
                calls.append(C(f"m{k}", f"M{i}", f"2026-11-{day:02d} {hour:02d}:00", cat))
                tickets.append(T(f"mt{k}", f"m{k}", cat, status="resolved", closed=f"2026-11-{day:02d} 16:30"))
    for i in range(0, 20, 4):                                 # open items not yet due on Thu 26 Nov 12:00
        k += 1
        calls.append(C(f"m{k}", f"M{i}", "2026-11-25 11:00", "general_query",
                       [I("Review visit", "RM", "next week"), I("Banner order", "Eko", "month end"),
                        I("Bring the passbook", "CSP", "Saturday")]))
    for n, d in enumerate((20, 23, 25), 1):                    # planted: P1 app_device x3 (closed)
        calls.append(C(f"p1c{n}", "P1", f"2026-11-{d} 10:00", "app_device"))
        tickets.append(T(f"p1t{n}", f"p1c{n}", "app_device", status="closed", closed=f"2026-11-{d} 16:00"))
    calls.append(C("p2c1", "P2", "2026-11-24 10:00", "aeps_issue"))   # planted: P2 aeps open, due Wed 25 10:05
    tickets.append(T("p2t1", "p2c1", "aeps_issue"))
    add({"id": "busy_month_two_planted", "note": "20 CSPs, ~80 tickets closed the same day, at most 2 raises of an issue "
                                                "each, open items due after Thu 26 12:00 (next week = Sat 5 Dec, month "
                                                "end = 30 Nov, Saturday = 28 Nov); planted: P1 app_device x3, P2's "
                                                "open aeps ticket due Wed 25 10:05",
         "csps": csps, "calls": calls, "tickets": tickets, "as_of": "2026-11-26 12:00",
         "expect": ["R:P1:app_device", "T:p2t1"]})
    return cs
