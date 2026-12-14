# Use-case tree from real RM calls

**Updated:** 14 Dec 2026 13:23 (built by `finetune/place_into_tree.py`; counts are real, from `data/finetune/tree.json`)

A *call* is one recording; an *instance* is one use case inside a call (a call can hold several).

| | Count |
|---|---|
| Calls extracted | 67 |
| … with at least one business use case | 66 |
| … no business content (wrong number, broken audio, chit-chat) | 1 |
| Use-case instances in the reviewed tree | 86 (66 calls) |
| Instances in proposed new branches | 0 (0 calls) |
| Instances not yet placed | 0 |
| Main use cases / sub-cases / sub-sub-cases (reviewed) | 9 / 28 / 41 |
| Proposed new sub-sub-cases | 0 |
| Transcripts used | Sarvam 67 |


## 1. Social scheme slab targets (`slab_target`): 25 calls, 29 instances

Monthly slab targets for social security scheme enrolments (PMSBY, PMJJBY, APY) and account opening, and the CSP's performance against them

| Sub-case / sub-sub-case | id | Calls | Instances |
|---|---|---|---|
| **Missed slab with service-stop warning** | `slab_target_service_stop_warning` | 8 | 8 |
| &nbsp;&nbsp;Bank regional offices escalating: Warning comes with the point that the bank's regional or head offices (RBO/LHO) are tracking CSPs that keep missing the slab | `slab_target_service_stop_warning_bank_office_pressure` | 4 | 4 |
| &nbsp;&nbsp;General warning: RM asks the CSP to reach the slab this month or face deactivation by a set date | `slab_target_service_stop_warning_general` | 4 | 4 |
| **Remaining enrolments to reach slab** | `slab_target_pending_enrolments` | 10 | 11 |
| &nbsp;&nbsp;Remaining counts shared: RM shares the pending counts per scheme and asks the CSP to complete them | `slab_target_pending_enrolments_general` | 6 | 6 |
| &nbsp;&nbsp;Substitute when one column is hard: RM lets the CSP skip or swap a slab column, e.g. skip account opening when accounts are not opening | `slab_target_pending_enrolments_substitute_product` | 3 | 3 |
| &nbsp;&nbsp;Daily target and status-check advice: RM advises a daily enrolment target or checking slab status before month end so the slab is not missed narrowly | `slab_target_pending_enrolments_tracking_advice` | 2 | 2 |
| **CSP struggles to find customers** | `slab_target_low_customer_pool` | 4 | 5 |
| &nbsp;&nbsp;Few eligible customers: CSP explains why few new customers can be enrolled | `slab_target_low_customer_pool_general` | 4 | 4 |
| &nbsp;&nbsp;Customer camp suggestion: RM suggests holding a camp, e.g. near a bank branch, to bring in new customers | `slab_target_low_customer_pool_camp` | 1 | 1 |
| **CSP inactive due to personal emergency** | `slab_target_csp_inactive` | 2 | 2 |
| &nbsp;&nbsp;general: CSP explains the absence and promises to make up next time | `slab_target_csp_inactive_general` | 2 | 2 |
| **Bank or internal review of RM's slab progress** | `slab_target_rm_review` | 3 | 3 |
| &nbsp;&nbsp;general: RM is asked for progress and commits to completing the target | `slab_target_rm_review_general` | 3 | 3 |

## 2. Wallet, settlement and limits (`wallet_settlement`): 14 calls, 14 instances

CSP e-wallet balance, top-ups, withdrawals to bank account and withdrawal limits

| Sub-case / sub-sub-case | id | Calls | Instances |
|---|---|---|---|
| **Wallet withdrawal not received in bank** | `wallet_settlement_withdrawal_pending` | 8 | 8 |
| &nbsp;&nbsp;Urgent cash need: CSP needs the money quickly, e.g. waiting at the branch or bank access limited | `wallet_settlement_withdrawal_pending_urgent_cash` | 3 | 3 |
| &nbsp;&nbsp;Delayed by portal outage: Processing is stuck because the internal finance portal is down | `wallet_settlement_withdrawal_pending_portal_down` | 1 | 1 |
| &nbsp;&nbsp;general: CSP asks for the status of a pending withdrawal or held amount | `wallet_settlement_withdrawal_pending_general` | 4 | 4 |
| **Wallet top-up not credited** | `wallet_settlement_topup_pending` | 2 | 2 |
| &nbsp;&nbsp;general: Top-up delayed, often during a known issue announced in the group | `wallet_settlement_topup_pending_general` | 2 | 2 |
| **Balance or report cannot be checked** | `wallet_settlement_balance_report_unavailable` | 2 | 2 |
| &nbsp;&nbsp;general: Balance or report check blocked, usually by a portal outage | `wallet_settlement_balance_report_unavailable_general` | 2 | 2 |
| **Settlement to wrong bank account** | `wallet_settlement_wrong_bank_account` | 1 | 1 |
| &nbsp;&nbsp;general: CSP asks to change the settlement account | `wallet_settlement_wrong_bank_account_general` | 1 | 1 |
| **Withdrawal limit change** | `wallet_settlement_limit_change` | 1 | 1 |
| &nbsp;&nbsp;general: Follow-up on a limit request that was missed or delayed | `wallet_settlement_limit_change_general` | 1 | 1 |

## 3. ID, login and service access (`service_access`): 10 calls, 11 instances

CSP IDs, logins and services that are blocked, deactivated or reactivated

| Sub-case / sub-sub-case | id | Calls | Instances |
|---|---|---|---|
| **Transactions blocked on CSP ID** | `service_access_transactions_blocked` | 6 | 6 |
| &nbsp;&nbsp;Permission or type error shown: App shows an error such as 'you do not have permission' or 'type not allowed' | `service_access_transactions_blocked_error_message` | 3 | 3 |
| &nbsp;&nbsp;Redirected to distributor: RM says the CSP's distributor (DC) must handle the block | `service_access_transactions_blocked_redirect_distributor` | 2 | 2 |
| &nbsp;&nbsp;general: CSP asks for transactions to be switched back on | `service_access_transactions_blocked_general` | 1 | 1 |
| **Login password locked** | `service_access_login_locked` | 1 | 1 |
| &nbsp;&nbsp;general: CSP asks the RM to unlock the login | `service_access_login_locked_general` | 1 | 1 |
| **Service deactivation and reactivation** | `service_access_deactivation_reactivation` | 3 | 4 |
| &nbsp;&nbsp;Retailer escalates to senior management: Retailer complains to seniors about deactivation or about service still being blocked after reopening | `service_access_deactivation_reactivation_escalation` | 1 | 2 |
| &nbsp;&nbsp;general: Checking whether a CSP wants a service closed, or enabling access for someone | `service_access_deactivation_reactivation_general` | 2 | 2 |

## 4. General RM support and coordination (`rm_support`): 8 calls, 10 instances

Follow-ups on pending requests, app and process guidance, meetings, loan leads and support complaints

| Sub-case / sub-sub-case | id | Calls | Instances |
|---|---|---|---|
| **Follow-up on a pending request** | `rm_support_pending_request_followup` | 5 | 5 |
| &nbsp;&nbsp;general: Pending matter for the CSP or another agent, unread message, missing agent data or missing link | `rm_support_pending_request_followup_general` | 5 | 5 |
| **App and process guidance** | `rm_support_guidance` | 2 | 2 |
| &nbsp;&nbsp;general: Looking up a transaction in the app, or whether to collect a photo | `rm_support_guidance_general` | 2 | 2 |
| **Meeting announcement** | `rm_support_meeting_announcement` | 1 | 1 |
| &nbsp;&nbsp;general: Meeting time shared; CSP asked to watch the group | `rm_support_meeting_announcement_general` | 1 | 1 |
| **Loan lead status** | `rm_support_loan_lead` | 1 | 1 |
| &nbsp;&nbsp;general: Lead awaits approval before it shows in the system | `rm_support_loan_lead_general` | 1 | 1 |
| **Support availability complaint** | `rm_support_availability_complaint` | 1 | 1 |
| &nbsp;&nbsp;general: Complaint about weekend support hours | `rm_support_availability_complaint_general` | 1 | 1 |

## 5. Failed customer transactions (`customer_txn_failure`): 5 calls, 6 instances

Customer cash withdrawals (AePS) that failed or got stuck, and refunds to the customer

| Sub-case / sub-sub-case | id | Calls | Instances |
|---|---|---|---|
| **Customer debited, money not received** | `customer_txn_failure_debited_not_credited` | 5 | 5 |
| &nbsp;&nbsp;Not credited to CSP wallet: Withdrawal left the customer's account but the CSP's wallet was not credited | `customer_txn_failure_debited_not_credited_csp_wallet` | 2 | 2 |
| &nbsp;&nbsp;Refund to customer delayed: Stuck withdrawal not refunded to the customer's account after the expected time | `customer_txn_failure_debited_not_credited_refund_pending` | 2 | 2 |
| &nbsp;&nbsp;Check bank statement first: Customer says a credit is late; RM advises checking the bank statement and complaining at the branch if missing | `customer_txn_failure_debited_not_credited_check_statement` | 1 | 1 |
| **Customer blames the CSP** | `customer_txn_failure_responsibility_dispute` | 1 | 1 |
| &nbsp;&nbsp;general: RM clarifies who is responsible for the failed transaction | `customer_txn_failure_responsibility_dispute_general` | 1 | 1 |

## 6. Devices and terminals (`device_terminal`): 4 calls, 6 instances

Biometric devices, micro ATM terminals and tablets used by CSPs

| Sub-case / sub-sub-case | id | Calls | Instances |
|---|---|---|---|
| **Device or terminal mapping** | `device_terminal_mapping` | 3 | 5 |
| &nbsp;&nbsp;New mapping request: CSP has sent device details or serial numbers and asks for mapping | `device_terminal_mapping_new_request` | 2 | 2 |
| &nbsp;&nbsp;Follow-up on pending mapping: An earlier mapping or micro ATM request is still not done or the actual issue is unclear | `device_terminal_mapping_pending_followup` | 2 | 3 |
| **Tablet compatibility** | `device_terminal_tablet_setup` | 1 | 1 |
| &nbsp;&nbsp;general: CSP asks what to buy before enabling the tablet system | `device_terminal_tablet_setup_general` | 1 | 1 |

## 7. Onboarding and compliance documents (`onboarding_compliance`): 5 calls, 5 instances

New CSP enquiries, ID creation, agreements and police verification documents

| Sub-case / sub-sub-case | id | Calls | Instances |
|---|---|---|---|
| **New CSP centre enquiry** | `onboarding_compliance_new_csp_enquiry` | 1 | 1 |
| &nbsp;&nbsp;general: Caller referred for location allocation and process details | `onboarding_compliance_new_csp_enquiry_general` | 1 | 1 |
| **Pending ID creation** | `onboarding_compliance_id_creation` | 1 | 1 |
| &nbsp;&nbsp;general: Request forwarded; CSP to wait for a call back | `onboarding_compliance_id_creation_general` | 1 | 1 |
| **Agreement and police verification documents** | `onboarding_compliance_documents` | 3 | 3 |
| &nbsp;&nbsp;CSP documents: CSP agreement renewal or police verification upload pending or rejected | `onboarding_compliance_documents_csp` | 2 | 2 |
| &nbsp;&nbsp;Staff onboarding documents: Eko employee gets document reminders while verification is still pending | `onboarding_compliance_documents_staff` | 1 | 1 |

## 8. Account opening and enrolment process (`account_enrolment_process`): 4 calls, 4 instances

Problems with opening customer accounts and with scheme enrolment steps on the portal

| Sub-case / sub-sub-case | id | Calls | Instances |
|---|---|---|---|
| **Account opening failing** | `account_enrolment_process_account_opening_failing` | 3 | 3 |
| &nbsp;&nbsp;general: Account opening blocked; usually no fix and CSP told to work around it | `account_enrolment_process_account_opening_failing_general` | 3 | 3 |
| **Enrolment slip reprint** | `account_enrolment_process_slip_reprint` | 1 | 1 |
| &nbsp;&nbsp;general: No reprint option on the new portal; slip obtained from the bank | `account_enrolment_process_slip_reprint_general` | 1 | 1 |

## 9. Not business (`not_business`): 1 calls, 1 instances

Calls with no Eko business content

| Sub-case / sub-sub-case | id | Calls | Instances |
|---|---|---|---|
| **Wrong number** | `not_business_wrong_number` | 1 | 1 |
| &nbsp;&nbsp;general: Call could not reach the CSP | `not_business_wrong_number_general` | 1 | 1 |

## Reviewer notes from the first tree (66 calls)

1) 994.0 (wrong number) is under not_business. It started as a check on a CSP point, so a reviewer may prefer to move it into rm_support. 2) 942.0 ('money not deducted yet') is placed with pending wallet withdrawals. It could also be a top-up. 3) 959.0 (held amount deducted but not credited) is unclear and sits in the general group for pending withdrawals. 4) 907.0 and 965.0 are calls where a bank official or counterpart asks the RM about slab progress. They are grouped with 1008.0 (a colleague confirming the RM's own target) under 'Bank or internal review of RM's slab progress'. 5) 964.0 and 937.0 both mention that customers are hard to find. They are split: 964.0 is under remaining enrolments and 937.0 under struggles to find customers. 6) 1013.0 (enabling access for a third party) is vague and placed under service deactivation/reactivation. 7) 1026.1 (unclear whether login or terminal mapping) is under follow-ups on pending device mapping. 8) 947.0 ('type not allowed' error for an ATM service) is grouped with the permission-error blocks. 9) 1008.1 is an Eko employee's own documents, not a CSP's. It is kept under onboarding documents as its own sub-sub-case for staff. 10) 911.1 (camp suggestion) is folded into the slab use case rather than a separate customer acquisition use case.
