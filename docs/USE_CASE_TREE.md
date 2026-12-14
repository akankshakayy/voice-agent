# Use Case Tree

**Date Built:** 2026-12-12

## Summary Statistics

| Metric | Count |
|--------|-------|
| Total Calls/Instances | 87 |
| Main Use Cases (Level 1) | 9 |
| Sub-Cases (Level 2) | 28 |
| Sub-Sub-Cases (Level 3) | 41 |

---

## 1. Social Scheme Slab Targets (`slab_target`)

**Description:** Monthly slab targets for social security scheme enrolments (PMSBY, PMJJBY, APY) and account opening, and the CSP's performance against them

| ID | Label | Description | Calls |
|----|-------|-------------|-------|
| `slab_target_service_stop_warning` | Missed slab with service-stop warning | CSP has missed the slab for one or more months and is warned that services will be stopped if it is missed again | 8 |
| `slab_target_service_stop_warning_bank_office_pressure` | Bank regional offices escalating | Warning comes with the point that the bank's regional or head offices (RBO/LHO) are tracking CSPs that keep missing the slab | 4 |
| `slab_target_service_stop_warning_general` | General warning | RM asks the CSP to reach the slab this month or face deactivation by a set date | 4 |
| `slab_target_pending_enrolments` | Remaining enrolments to reach slab | RM tells the CSP how many scheme enrolments are still needed this month to reach the slab | 11 |
| `slab_target_pending_enrolments_general` | Remaining counts shared | RM shares the pending counts per scheme and asks the CSP to complete them | 6 |
| `slab_target_pending_enrolments_substitute_product` | Substitute when one column is hard | RM lets the CSP skip or swap a slab column, e.g. skip account opening when accounts are not opening | 3 |
| `slab_target_pending_enrolments_tracking_advice` | Daily target and status-check advice | RM advises a daily enrolment target or checking slab status before month end so the slab is not missed narrowly | 2 |
| `slab_target_low_customer_pool` | CSP struggles to find customers | CSP says enrolments are low because customers are already enrolled, rural, or already covered by the bank; RM pushes for more or suggests ways to find customers | 5 |
| `slab_target_low_customer_pool_general` | Few eligible customers | CSP explains why few new customers can be enrolled | 4 |
| `slab_target_low_customer_pool_camp` | Customer camp suggestion | RM suggests holding a camp, e.g. near a bank branch, to bring in new customers | 1 |
| `slab_target_csp_inactive` | CSP inactive due to personal emergency | Zero or low enrolments because the CSP's shop was closed for a family emergency | 2 |
| `slab_target_csp_inactive_general` | general | CSP explains the absence and promises to make up next time | 2 |
| `slab_target_rm_review` | Bank or internal review of RM's slab progress | A bank official or colleague asks the RM whether their CSPs will reach this month's slab or target | 3 |
| `slab_target_rm_review_general` | general | RM is asked for progress and commits to completing the target | 3 |

**Subtotal: 29 calls**

---

## 2. Wallet, Settlement and Limits (`wallet_settlement`)

**Description:** CSP e-wallet balance, top-ups, withdrawals to bank account and withdrawal limits

| ID | Label | Description | Calls |
|----|-------|-------------|-------|
| `wallet_settlement_withdrawal_pending` | Wallet withdrawal not received in bank | CSP requested a withdrawal or settlement from the wallet and the money has not been debited or has not reached their bank account | 11 |
| `wallet_settlement_withdrawal_pending_urgent_cash` | Urgent cash need | CSP needs the money quickly, e.g. waiting at the branch or bank access limited | 3 |
| `wallet_settlement_withdrawal_pending_portal_down` | Delayed by portal outage | Processing is stuck because the internal finance portal is down | 1 |
| `wallet_settlement_withdrawal_pending_general` | general | CSP asks for the status of a pending withdrawal or held amount | 4 |
| `wallet_settlement_topup_pending` | Wallet top-up not credited | A wallet load or top-up request has not been credited to the CSP's e-wallet | 2 |
| `wallet_settlement_topup_pending_general` | general | Top-up delayed, often during a known issue announced in the group | 2 |
| `wallet_settlement_balance_report_unavailable` | Balance or report cannot be checked | E-wallet balance or transaction report cannot be opened, by the CSP or the RM | 2 |
| `wallet_settlement_balance_report_unavailable_general` | general | Balance or report check blocked, usually by a portal outage | 2 |
| `wallet_settlement_wrong_bank_account` | Settlement to wrong bank account | Settlements go to a different linked account than the CSP wants and the account details need updating | 1 |
| `wallet_settlement_wrong_bank_account_general` | general | CSP asks to change the settlement account | 1 |
| `wallet_settlement_limit_change` | Withdrawal limit change | CSP requests a change to their withdrawal limit or follows up on one | 1 |
| `wallet_settlement_limit_change_general` | general | Follow-up on a limit request that was missed or delayed | 1 |

**Subtotal: 15 calls**

---

## 3. Failed Customer Transactions (`customer_txn_failure`)

**Description:** Customer cash withdrawals (AePS) that failed or got stuck, and refunds to the customer

| ID | Label | Description | Calls |
|----|-------|-------------|-------|
| `customer_txn_failure_debited_not_credited` | Customer debited, money not received | Customer's bank account was debited but the transaction failed, or an expected credit has not arrived | 4 |
| `customer_txn_failure_debited_not_credited_csp_wallet` | Not credited to CSP wallet | Withdrawal left the customer's account but the CSP's wallet was not credited | 2 |
| `customer_txn_failure_debited_not_credited_refund_pending` | Refund to customer delayed | Stuck withdrawal not refunded to the customer's account after the expected time | 2 |
| `customer_txn_failure_debited_not_credited_check_statement` | Check bank statement first | Customer says a credit is late; RM advises checking the bank statement and complaining at the branch if missing | 1 |
| `customer_txn_failure_responsibility_dispute` | Customer blames the CSP | Customer holds the CSP responsible for stuck money and the RM explains it is a bank-side issue | 1 |
| `customer_txn_failure_responsibility_dispute_general` | general | RM clarifies who is responsible for the failed transaction | 1 |

**Subtotal: 6 calls**

---

## 4. ID, Login and Service Access (`service_access`)

**Description:** CSP IDs, logins and services that are blocked, deactivated or reactivated

| ID | Label | Description | Calls |
|----|-------|-------------|-------|
| `service_access_transactions_blocked` | Transactions blocked on CSP ID | CSP cannot do transactions or apply for a service on their ID and wants it fixed | 6 |
| `service_access_transactions_blocked_error_message` | Permission or type error shown | App shows an error such as 'you do not have permission' or 'type not allowed' | 3 |
| `service_access_transactions_blocked_redirect_distributor` | Redirected to distributor | RM says the CSP's distributor (DC) must handle the block | 2 |
| `service_access_transactions_blocked_general` | general | CSP asks for transactions to be switched back on | 1 |
| `service_access_login_locked` | Login password locked | CSP's login is locked and needs unlocking | 1 |
| `service_access_login_locked_general` | general | CSP asks the RM to unlock the login | 1 |
| `service_access_deactivation_reactivation` | Service deactivation and reactivation | Closing, stopping, enabling or reopening a CSP's services | 4 |
| `service_access_deactivation_reactivation_escalation` | Retailer escalates to senior management | Retailer complains to seniors about deactivation or about service still being blocked after reopening | 2 |
| `service_access_deactivation_reactivation_general` | general | Checking whether a CSP wants a service closed, or enabling access for someone | 2 |

**Subtotal: 11 calls**

---

## 5. Devices and Terminals (`device_terminal`)

**Description:** Biometric devices, micro ATM terminals and tablets used by CSPs

| ID | Label | Description | Calls |
|----|-------|-------------|-------|
| `device_terminal_mapping` | Device or terminal mapping | Mapping biometric devices or micro ATM terminals to a CSP or agent ID | 5 |
| `device_terminal_mapping_new_request` | New mapping request | CSP has sent device details or serial numbers and asks for mapping | 2 |
| `device_terminal_mapping_pending_followup` | Follow-up on pending mapping | An earlier mapping or micro ATM request is still not done or the actual issue is unclear | 3 |
| `device_terminal_tablet_setup` | Tablet compatibility | Which tablet or processor is supported for the tablet-based system | 1 |
| `device_terminal_tablet_setup_general` | general | CSP asks what to buy before enabling the tablet system | 1 |

**Subtotal: 6 calls**

---

## 6. Account Opening and Enrolment Process (`account_enrolment_process`)

**Description:** Problems with opening customer accounts and with scheme enrolment steps on the portal

| ID | Label | Description | Calls |
|----|-------|-------------|-------|
| `account_enrolment_process_account_opening_failing` | Account opening failing | CSP cannot open customer accounts because of system errors or customer bank constraints | 3 |
| `account_enrolment_process_account_opening_failing_general` | general | Account opening blocked; usually no fix and CSP told to work around it | 3 |
| `account_enrolment_process_slip_reprint` | Enrolment slip reprint | CSP needs to reprint an insurance enrolment slip on the new portal | 1 |
| `account_enrolment_process_slip_reprint_general` | general | No reprint option on the new portal; slip obtained from the bank | 1 |

**Subtotal: 4 calls**

---

## 7. Onboarding and Compliance Documents (`onboarding_compliance`)

**Description:** New CSP enquiries, ID creation, agreements and police verification documents

| ID | Label | Description | Calls |
|----|-------|-------------|-------|
| `onboarding_compliance_new_csp_enquiry` | New CSP centre enquiry | Someone wants to open a CSP centre and asks about location availability and process | 1 |
| `onboarding_compliance_new_csp_enquiry_general` | general | Caller referred for location allocation and process details | 1 |
| `onboarding_compliance_id_creation` | Pending ID creation | Follow-up on a requested new ID | 1 |
| `onboarding_compliance_id_creation_general` | general | Request forwarded; CSP to wait for a call back | 1 |
| `onboarding_compliance_documents` | Agreement and police verification documents | Uploading agreements, certificates and police verification, and handling pending-document reminders | 3 |
| `onboarding_compliance_documents_csp` | CSP documents | CSP agreement renewal or police verification upload pending or rejected | 2 |
| `onboarding_compliance_documents_staff` | Staff onboarding documents | Eko employee gets document reminders while verification is still pending | 1 |

**Subtotal: 5 calls**

---

## 8. General RM Support and Coordination (`rm_support`)

**Description:** Follow-ups on pending requests, app and process guidance, meetings, loan leads and support complaints

| ID | Label | Description | Calls |
|----|-------|-------------|-------|
| `rm_support_pending_request_followup` | Follow-up on a pending request | CSP asks the RM to action a pending request, message, report or issue | 5 |
| `rm_support_pending_request_followup_general` | general | Pending matter for the CSP or another agent, unread message, missing agent data or missing link | 5 |
| `rm_support_guidance` | App and process guidance | RM guides the CSP through app screens or process steps | 2 |
| `rm_support_guidance_general` | general | Looking up a transaction in the app, or whether to collect a photo | 2 |
| `rm_support_meeting_announcement` | Meeting announcement | RM informs the CSP about a meeting or training shared through the group | 1 |
| `rm_support_meeting_announcement_general` | general | Meeting time shared; CSP asked to watch the group | 1 |
| `rm_support_loan_lead` | Loan lead status | RM asks for an update on a loan lead submitted by the CSP | 1 |
| `rm_support_loan_lead_general` | general | Lead awaits approval before it shows in the system | 1 |
| `rm_support_availability_complaint` | Support availability complaint | CSP complains that the team is unavailable on weekends | 1 |
| `rm_support_availability_complaint_general` | general | Complaint about weekend support hours | 1 |

**Subtotal: 10 calls**

---

## 9. Not Business (`not_business`)

**Description:** Calls with no Eko business content

| ID | Label | Description | Calls |
|----|-------|-------------|-------|
| `not_business_wrong_number` | Wrong number | Person who answered says the number is wrong | 1 |
| `not_business_wrong_number_general` | general | Call could not reach the CSP | 1 |

**Subtotal: 1 call**

---

## Notes

1. `994.0` (wrong number) is under not_business. It started as a check on a CSP point, so a reviewer may prefer to move it into rm_support.
2. `942.0` ('money not deducted yet') is placed with pending wallet withdrawals. It could also be a top-up.
3. `959.0` (held amount deducted but not credited) is unclear and sits in the general group for pending withdrawals.
4. `907.0` and `965.0` are calls where a bank official or counterpart asks the RM about slab progress. They are grouped with `1008.0` (a colleague confirming the RM's own target) under 'Bank or internal review of RM's slab progress'.
5. `964.0` and `937.0` both mention that customers are hard to find. They are split: `964.0` is under remaining enrolments and `937.0` under struggles to find customers.
6. `1013.0` (enabling access for a third party) is vague and placed under service deactivation/reactivation.
7. `1026.1` (unclear whether login or terminal mapping) is under follow-ups on pending device mapping.
8. `947.0` ('type not allowed' error for an ATM service) is grouped with the permission-error blocks.
9. `1008.1` is an Eko employee's own documents, not a CSP's. It is kept under onboarding documents as its own sub-sub-case for staff.
10. `911.1` (camp suggestion) is folded into the slab use case rather than a separate customer acquisition use case.
