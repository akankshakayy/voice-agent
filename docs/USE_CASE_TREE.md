# Use-case tree from real RM calls

**Updated:** 14 Dec 2026 13:49 (built by `finetune/place_into_tree.py`; counts are real, from `data/finetune/tree.json`)

A *call* is one recording; an *instance* is one use case inside a call (a call can hold several).

| | Count |
|---|---|
| Calls extracted | 337 |
| … with at least one business use case | 183 |
| … no business content (wrong number, broken audio, chit-chat) | 154 |
| Use-case instances in the reviewed tree | 159 (136 calls) |
| Instances in proposed new branches | 63 (58 calls) |
| Instances not yet placed | 0 |
| Main use cases / sub-cases / sub-sub-cases (reviewed) | 9 / 28 / 41 |
| Proposed new sub-sub-cases | 47 |
| Transcripts used | Sarvam 109, Whisper (older) 228 |
| Extraction queue: done / left / failed | 337 / 154 / 0 |
| Skipped before extraction: under 5 s of speech | 450 |


## 1. Social scheme slab targets (`slab_target`): 37 calls, 41 instances (+8 proposed)

Monthly slab targets for social security scheme enrolments (PMSBY, PMJJBY, APY) and account opening, and the CSP's performance against them

| Sub-case / sub-sub-case | id | Calls | Instances |
|---|---|---|---|
| **Missed slab with service-stop warning** | `slab_target_service_stop_warning` | 13 | 13 |
| &nbsp;&nbsp;Bank regional offices escalating: Warning comes with the point that the bank's regional or head offices (RBO/LHO) are tracking CSPs that keep missing the slab | `slab_target_service_stop_warning_bank_office_pressure` | 5 | 5 |
| &nbsp;&nbsp;General warning: RM asks the CSP to reach the slab this month or face deactivation by a set date | `slab_target_service_stop_warning_general` | 8 | 8 |
| **Remaining enrolments to reach slab** | `slab_target_pending_enrolments` | 15 | 16 |
| &nbsp;&nbsp;Remaining counts shared: RM shares the pending counts per scheme and asks the CSP to complete them | `slab_target_pending_enrolments_general` | 11 | 11 |
| &nbsp;&nbsp;Substitute when one column is hard: RM lets the CSP skip or swap a slab column, e.g. skip account opening when accounts are not opening | `slab_target_pending_enrolments_substitute_product` | 3 | 3 |
| &nbsp;&nbsp;Daily target and status-check advice: RM advises a daily enrolment target or checking slab status before month end so the slab is not missed narrowly | `slab_target_pending_enrolments_tracking_advice` | 2 | 2 |
| **CSP struggles to find customers** | `slab_target_low_customer_pool` | 6 | 7 |
| &nbsp;&nbsp;Few eligible customers: CSP explains why few new customers can be enrolled | `slab_target_low_customer_pool_general` | 6 | 6 |
| &nbsp;&nbsp;Customer camp suggestion: RM suggests holding a camp, e.g. near a bank branch, to bring in new customers | `slab_target_low_customer_pool_camp` | 1 | 1 |
| **CSP inactive due to personal emergency** | `slab_target_csp_inactive` | 2 | 2 |
| &nbsp;&nbsp;general: CSP explains the absence and promises to make up next time | `slab_target_csp_inactive_general` | 2 | 2 |
| **Bank or internal review of RM's slab progress** | `slab_target_rm_review` | 3 | 3 |
| &nbsp;&nbsp;general: RM is asked for progress and commits to completing the target | `slab_target_rm_review_general` | 3 | 3 |

## 2. Onboarding and compliance documents (`onboarding_compliance`): 33 calls, 35 instances (+1 proposed)

New CSP enquiries, ID creation, agreements and police verification documents

| Sub-case / sub-sub-case | id | Calls | Instances |
|---|---|---|---|
| **New CSP centre enquiry** | `onboarding_compliance_new_csp_enquiry` | 5 | 5 |
| &nbsp;&nbsp;general: Caller referred for location allocation and process details | `onboarding_compliance_new_csp_enquiry_general` | 5 | 5 |
| **Pending ID creation** | `onboarding_compliance_id_creation` | 1 | 1 |
| &nbsp;&nbsp;general: Request forwarded; CSP to wait for a call back | `onboarding_compliance_id_creation_general` | 1 | 1 |
| **Agreement and police verification documents** | `onboarding_compliance_documents` | 27 | 29 |
| &nbsp;&nbsp;CSP documents: CSP agreement renewal or police verification upload pending or rejected | `onboarding_compliance_documents_csp` | 26 | 28 |
| &nbsp;&nbsp;Staff onboarding documents: Eko employee gets document reminders while verification is still pending | `onboarding_compliance_documents_staff` | 1 | 1 |

## 3. Wallet, settlement and limits (`wallet_settlement`): 27 calls, 27 instances (+9 proposed)

CSP e-wallet balance, top-ups, withdrawals to bank account and withdrawal limits

| Sub-case / sub-sub-case | id | Calls | Instances |
|---|---|---|---|
| **Wallet withdrawal not received in bank** | `wallet_settlement_withdrawal_pending` | 14 | 14 |
| &nbsp;&nbsp;Urgent cash need: CSP needs the money quickly, e.g. waiting at the branch or bank access limited | `wallet_settlement_withdrawal_pending_urgent_cash` | 3 | 3 |
| &nbsp;&nbsp;Delayed by portal outage: Processing is stuck because the internal finance portal is down | `wallet_settlement_withdrawal_pending_portal_down` | 1 | 1 |
| &nbsp;&nbsp;general: CSP asks for the status of a pending withdrawal or held amount | `wallet_settlement_withdrawal_pending_general` | 10 | 10 |
| **Wallet top-up not credited** | `wallet_settlement_topup_pending` | 6 | 6 |
| &nbsp;&nbsp;general: Top-up delayed, often during a known issue announced in the group | `wallet_settlement_topup_pending_general` | 6 | 6 |
| **Balance or report cannot be checked** | `wallet_settlement_balance_report_unavailable` | 3 | 3 |
| &nbsp;&nbsp;general: Balance or report check blocked, usually by a portal outage | `wallet_settlement_balance_report_unavailable_general` | 3 | 3 |
| **Settlement to wrong bank account** | `wallet_settlement_wrong_bank_account` | 1 | 1 |
| &nbsp;&nbsp;general: CSP asks to change the settlement account | `wallet_settlement_wrong_bank_account_general` | 1 | 1 |
| **Withdrawal limit change** | `wallet_settlement_limit_change` | 3 | 3 |
| &nbsp;&nbsp;general: Follow-up on a limit request that was missed or delayed | `wallet_settlement_limit_change_general` | 3 | 3 |

## 4. General RM support and coordination (`rm_support`): 17 calls, 19 instances (+9 proposed)

Follow-ups on pending requests, app and process guidance, meetings, loan leads and support complaints

| Sub-case / sub-sub-case | id | Calls | Instances |
|---|---|---|---|
| **Follow-up on a pending request** | `rm_support_pending_request_followup` | 13 | 13 |
| &nbsp;&nbsp;general: Pending matter for the CSP or another agent, unread message, missing agent data or missing link | `rm_support_pending_request_followup_general` | 13 | 13 |
| **App and process guidance** | `rm_support_guidance` | 3 | 3 |
| &nbsp;&nbsp;general: Looking up a transaction in the app, or whether to collect a photo | `rm_support_guidance_general` | 3 | 3 |
| **Meeting announcement** | `rm_support_meeting_announcement` | 1 | 1 |
| &nbsp;&nbsp;general: Meeting time shared; CSP asked to watch the group | `rm_support_meeting_announcement_general` | 1 | 1 |
| **Loan lead status** | `rm_support_loan_lead` | 1 | 1 |
| &nbsp;&nbsp;general: Lead awaits approval before it shows in the system | `rm_support_loan_lead_general` | 1 | 1 |
| **Support availability complaint** | `rm_support_availability_complaint` | 1 | 1 |
| &nbsp;&nbsp;general: Complaint about weekend support hours | `rm_support_availability_complaint_general` | 1 | 1 |

## 5. ID, login and service access (`service_access`): 12 calls, 13 instances (+11 proposed)

CSP IDs, logins and services that are blocked, deactivated or reactivated

| Sub-case / sub-sub-case | id | Calls | Instances |
|---|---|---|---|
| **Transactions blocked on CSP ID** | `service_access_transactions_blocked` | 7 | 7 |
| &nbsp;&nbsp;Permission or type error shown: App shows an error such as 'you do not have permission' or 'type not allowed' | `service_access_transactions_blocked_error_message` | 3 | 3 |
| &nbsp;&nbsp;Redirected to distributor: RM says the CSP's distributor (DC) must handle the block | `service_access_transactions_blocked_redirect_distributor` | 2 | 2 |
| &nbsp;&nbsp;general: CSP asks for transactions to be switched back on | `service_access_transactions_blocked_general` | 2 | 2 |
| **Login password locked** | `service_access_login_locked` | 2 | 2 |
| &nbsp;&nbsp;general: CSP asks the RM to unlock the login | `service_access_login_locked_general` | 2 | 2 |
| **Service deactivation and reactivation** | `service_access_deactivation_reactivation` | 3 | 4 |
| &nbsp;&nbsp;Retailer escalates to senior management: Retailer complains to seniors about deactivation or about service still being blocked after reopening | `service_access_deactivation_reactivation_escalation` | 1 | 2 |
| &nbsp;&nbsp;general: Checking whether a CSP wants a service closed, or enabling access for someone | `service_access_deactivation_reactivation_general` | 2 | 2 |

## 6. Failed customer transactions (`customer_txn_failure`): 10 calls, 11 instances (+5 proposed)

Customer cash withdrawals (AePS) that failed or got stuck, and refunds to the customer

| Sub-case / sub-sub-case | id | Calls | Instances |
|---|---|---|---|
| **Customer debited, money not received** | `customer_txn_failure_debited_not_credited` | 10 | 10 |
| &nbsp;&nbsp;Not credited to CSP wallet: Withdrawal left the customer's account but the CSP's wallet was not credited | `customer_txn_failure_debited_not_credited_csp_wallet` | 7 | 7 |
| &nbsp;&nbsp;Refund to customer delayed: Stuck withdrawal not refunded to the customer's account after the expected time | `customer_txn_failure_debited_not_credited_refund_pending` | 2 | 2 |
| &nbsp;&nbsp;Check bank statement first: Customer says a credit is late; RM advises checking the bank statement and complaining at the branch if missing | `customer_txn_failure_debited_not_credited_check_statement` | 1 | 1 |
| **Customer blames the CSP** | `customer_txn_failure_responsibility_dispute` | 1 | 1 |
| &nbsp;&nbsp;general: RM clarifies who is responsible for the failed transaction | `customer_txn_failure_responsibility_dispute_general` | 1 | 1 |

## 7. Devices and terminals (`device_terminal`): 4 calls, 6 instances (+9 proposed)

Biometric devices, micro ATM terminals and tablets used by CSPs

| Sub-case / sub-sub-case | id | Calls | Instances |
|---|---|---|---|
| **Device or terminal mapping** | `device_terminal_mapping` | 3 | 5 |
| &nbsp;&nbsp;New mapping request: CSP has sent device details or serial numbers and asks for mapping | `device_terminal_mapping_new_request` | 2 | 2 |
| &nbsp;&nbsp;Follow-up on pending mapping: An earlier mapping or micro ATM request is still not done or the actual issue is unclear | `device_terminal_mapping_pending_followup` | 2 | 3 |
| **Tablet compatibility** | `device_terminal_tablet_setup` | 1 | 1 |
| &nbsp;&nbsp;general: CSP asks what to buy before enabling the tablet system | `device_terminal_tablet_setup_general` | 1 | 1 |

## 8. Account opening and enrolment process (`account_enrolment_process`): 6 calls, 6 instances (+2 proposed)

Problems with opening customer accounts and with scheme enrolment steps on the portal

| Sub-case / sub-sub-case | id | Calls | Instances |
|---|---|---|---|
| **Account opening failing** | `account_enrolment_process_account_opening_failing` | 5 | 5 |
| &nbsp;&nbsp;general: Account opening blocked; usually no fix and CSP told to work around it | `account_enrolment_process_account_opening_failing_general` | 5 | 5 |
| **Enrolment slip reprint** | `account_enrolment_process_slip_reprint` | 1 | 1 |
| &nbsp;&nbsp;general: No reprint option on the new portal; slip obtained from the bank | `account_enrolment_process_slip_reprint_general` | 1 | 1 |

## 9. Not business (`not_business`): 1 calls, 1 instances (+1 proposed)

Calls with no Eko business content

| Sub-case / sub-sub-case | id | Calls | Instances |
|---|---|---|---|
| **Wrong number** | `not_business_wrong_number` | 1 | 1 |
| &nbsp;&nbsp;general: Call could not reach the CSP | `not_business_wrong_number_general` | 1 | 1 |

## Proposed new branches (need a person's review)

New situations found in the latest calls that no reviewed branch covers. Accept, rename or merge.

| Under use case | Sub-case / sub-sub-case | id | Calls | Instances |
|---|---|---|---|---|
| Account opening and enrolment process | Scheme enrolment failing / general: New social scheme enrolments such as PMJJBY are not going through | `account_enrolment_process_scheme_enrolment_failing_general` | 1 | 1 |
| Account opening and enrolment process | Enrolment without customer consent / general: Customer complains of a scheme enrolment or deduction done without consent; RM asks CSP to explain schemes and get consent | `account_enrolment_process_enrolment_without_customer_consent_general` | 1 | 1 |
| Agent activity monitoring | Inactive agents flagged / general: RM points out agents under the CSP who have stopped working or have zero transactions | `agent_activity_inactive_agents_flagged_general` | 1 | 1 |
| Credit facility | Credit limit enquiry / Not eligible due to inactive ID: CSP asks how much credit they can get; RM says no credit is possible because the ID is not active | `credit_facility_credit_limit_enquiry_not_eligible_due_to_inactive_id` | 1 | 1 |
| Failed customer transactions | Failed transaction amount not returned to wallet / general: CSP says money from a failed transaction was not refunded to their wallet; RM asks for the transaction report to check | `customer_txn_failure_failed_transaction_amount_not_returned_to_wallet_general` | 2 | 2 |
| Failed customer transactions | Wrongful debit needing reversal / Handler unavailable: CSP says money was wrongly deducted, e.g. after a retry, and wants it reversed, but the colleague who handles it is on leave | `customer_txn_failure_wrongful_debit_needing_reversal_handler_unavailable` | 1 | 1 |
| Failed customer transactions | Customer debited, money not received / Ticket shows cleared, proof needed: Ticket is marked cleared but the money has not arrived; CSP wants proof to show the customer | `customer_txn_failure_customer_debited_money_not_received_ticket_shows_cleared_proof_needed` | 1 | 1 |
| Failed customer transactions | Transactions failing on portal / CSP insists backend issue: Transactions keep failing with customers waiting; CSP insists the problem is on the backend and wants it fixed | `customer_txn_failure_transactions_failing_on_portal_csp_insists_backend_issue` | 1 | 1 |
| Devices and terminals | Terminal subscription expired / general: A terminal's subscription has expired and the RM asks for it to be renewed | `device_terminal_terminal_subscription_expired_general` | 3 | 3 |
| Devices and terminals | Passbook printer support / New printer request: RM raises a passbook printer request by email and waits for a reply | `device_terminal_passbook_printer_support_new_printer_request` | 2 | 2 |
| Devices and terminals | Software on CSP computer / general: CSP cannot install or use the Eko application on their laptop or computer; RM gathers details for the tech team | `device_terminal_software_on_csp_computer_general` | 2 | 2 |
| Devices and terminals | Passbook printer support / Remote installation: RM installs the passbook printer remotely using remote-access details from the CSP | `device_terminal_passbook_printer_support_remote_installation` | 1 | 1 |
| Devices and terminals | Device installation help / general: A device sent to the CSP, such as a sensor or printer, is not working and needs installing; CSP pointed to the seller or tech team | `device_terminal_device_installation_help_general` | 1 | 1 |
| Internal staff coordination | Office attendance instruction / general: Eko staff discuss whether an official office-attendance instruction was received and whether they need to come in | `internal_staff_coordination_office_attendance_instruction_general` | 1 | 1 |
| Marketing material | Banner customisation / Adding CSP name: Banner must be edited to add the CSP name; counterpart asks for the banner file and written instructions | `marketing_material_banner_customisation_adding_csp_name` | 1 | 1 |
| Not business | Personal conversation / general: Call is about a personal, non-Eko matter such as a job interview | `not_business_personal_conversation_general` | 1 | 1 |
| Onboarding and compliance documents | Company documents for bank branch / general: Bank branch asks the CSP for company-issued documents, such as a certificate, ID card or appointment letter, and the RM arranges to send them | `onboarding_compliance_company_documents_for_bank_branch_general` | 1 | 1 |
| Reports and commission | Report figures mismatch / general: CSP says figures shared by the RM do not match their report and asks the RM to check | `reports_commission_report_figures_mismatch_general` | 1 | 1 |
| Reports and commission | Commission not received / general: CSP says commission has not been credited and no update has been given | `reports_commission_commission_not_received_general` | 1 | 1 |
| General RM support and coordination | Support availability complaint / Usual contact unreachable: CSP complains the usual support team does not answer calls or has been replaced, so work is not getting done | `rm_support_support_availability_complaint_usual_contact_unreachable` | 2 | 2 |
| General RM support and coordination | Processing timings not communicated / general: CSP complains they were not told about processing hold windows, such as the lunch hour, and would have planned around them | `rm_support_processing_timings_not_communicated_general` | 1 | 1 |
| General RM support and coordination | Unclear issue reported / general: CSP reports something not working but the issue is unclear; RM asks for details to be sent | `rm_support_unclear_issue_reported_general` | 1 | 1 |
| General RM support and coordination | Redirected to distributor for documents / general: CSP is asked for a sign and stamp on a document and the RM tells them to sort it out with their distributor (DC) | `rm_support_redirected_to_distributor_for_documents_general` | 1 | 1 |
| General RM support and coordination | Support channel complaint / Cumbersome WhatsApp support process: CSP is frustrated by having several support numbers and having to message 'hi' on WhatsApp before getting help | `rm_support_support_channel_complaint_cumbersome_whatsapp_support_process` | 1 | 1 |
| General RM support and coordination | Transaction status confirmation / general: RM confirms that a transferred amount reached the recipient and offers a screenshot as proof | `rm_support_transaction_status_confirmation_general` | 1 | 1 |
| General RM support and coordination | Connect on WhatsApp for details / general: Counterpart shares a number and asks the RM to message on WhatsApp so details can be sent | `rm_support_connect_on_whatsapp_for_details_general` | 1 | 1 |
| General RM support and coordination | Loan lead status / Lead creation failing: CSP cannot create loan leads in the system and asks the RM to resolve it | `rm_support_loan_lead_status_lead_creation_failing` | 1 | 1 |
| ID, login and service access | Unable to log in / Awaiting tech team on raised ticket: CSP still cannot log in after a ticket was raised; RM checks whether the tech team has called back | `service_access_unable_to_log_in_awaiting_tech_team_on_raised_ticket` | 2 | 2 |
| ID, login and service access | Login credentials creation and sharing / general: RM creates or sends the login ID and password for a CSP ID and confirms they were received | `service_access_login_credentials_creation_and_sharing_general` | 2 | 2 |
| ID, login and service access | Unable to log in / Server issue suspected: CSP cannot open the ID, portal or site and blames a server problem; issue logged or follow-up promised | `service_access_unable_to_log_in_server_issue_suspected` | 2 | 2 |
| ID, login and service access | Transaction password reset / general: CSP asks the RM to reset their transaction password | `service_access_transaction_password_reset_general` | 1 | 1 |
| ID, login and service access | Unable to log in / Biometric prompt at login: CSP cannot log in because the system asks for a biometric step and asks the RM what to do | `service_access_unable_to_log_in_biometric_prompt_at_login` | 1 | 1 |
| ID, login and service access | Blocking retailers for unpaid dues / general: Counterpart shares a list of retailers whose terminals should be blocked until they clear dues | `service_access_blocking_retailers_for_unpaid_dues_general` | 1 | 1 |
| ID, login and service access | Unable to log in / After account details changed: CSP cannot log in or get tagged after account details were changed; RM checks the error and asks the CSP to retry | `service_access_unable_to_log_in_after_account_details_changed` | 1 | 1 |
| ID, login and service access | Login block warning for missed biometric login / CSP away from device: CSP warned the login will be shut off for missing the periodic fingerprint login but cannot reach the device | `service_access_login_block_warning_for_missed_biometric_login_csp_away_from_device` | 1 | 1 |
| Social scheme slab targets | Plain slab reminder / general: RM asks the CSP to reach the slab this month without a warning or counts, and the CSP agrees | `slab_target_plain_slab_reminder_general` | 4 | 4 |
| Social scheme slab targets | CSP objects to slab target / general: CSP pushes back on the RM's slab push, e.g. saying the same was asked before and only hurt them; no agreement | `slab_target_csp_objects_to_slab_target_general` | 1 | 1 |
| Social scheme slab targets | CSP asks RM to review slab / general: CSP asks the RM to look into their slab because it has stayed unchanged for months | `slab_target_csp_asks_rm_to_review_slab_general` | 1 | 1 |
| Social scheme slab targets | Internal target planning among staff / Per-CSP target allocation sheet: Staff split overall scheme targets into daily per-CSP targets in a sheet and plan to collect daily updates | `slab_target_internal_target_planning_among_staff_per_csp_target_allocation_sheet` | 1 | 1 |
| Social scheme slab targets | Internal target planning among staff / Written warning to underperforming CSPs: Staff discuss that CSPs missing targets can be replaced under bank guidelines and agree to communicate this in writing | `slab_target_internal_target_planning_among_staff_written_warning_to_underperforming_csps` | 1 | 1 |
| Territory conflict with nearby agents | Another agent placed near the CSP / Branch not removing the other agent: CSP complains that a new agent was set up close by and the bank branch will not remove them, hurting the CSP's business | `territory_conflict_another_agent_placed_near_the_csp_branch_not_removing_the_other_agent` | 1 | 1 |
| Training | Bank training session attendance / general: RM tells the CSP about a bank training session and asks that everyone joins | `training_bank_training_session_attendance_general` | 1 | 1 |
| Wallet, settlement and limits | Wallet balance mismatch / general: CSP says the previous day's closing balance does not match the current balance and asks for it to be checked | `wallet_settlement_wallet_balance_mismatch_general` | 3 | 3 |
| Wallet, settlement and limits | Unexplained wallet deduction / general: CSP notices a small unexplained deduction from the wallet and asks for a wallet entry report to check it | `wallet_settlement_unexplained_wallet_deduction_general` | 3 | 3 |
| Wallet, settlement and limits | Deduction status check / general: CSP asks whether an expected amount has been deducted and wants updates sent to them personally | `wallet_settlement_deduction_status_check_general` | 1 | 1 |
| Wallet, settlement and limits | Settlement OTP not received / general: CSP cannot raise a settlement request because the OTP does not arrive | `wallet_settlement_settlement_otp_not_received_general` | 1 | 1 |
| Wallet, settlement and limits | Unspecified settlement matter / general: RM briefly raises a settlement matter but the call does not make clear what it is | `wallet_settlement_unspecified_settlement_matter_general` | 1 | 1 |

## Reviewer notes from the first tree (66 calls)

1) 994.0 (wrong number) is under not_business. It started as a check on a CSP point, so a reviewer may prefer to move it into rm_support. 2) 942.0 ('money not deducted yet') is placed with pending wallet withdrawals. It could also be a top-up. 3) 959.0 (held amount deducted but not credited) is unclear and sits in the general group for pending withdrawals. 4) 907.0 and 965.0 are calls where a bank official or counterpart asks the RM about slab progress. They are grouped with 1008.0 (a colleague confirming the RM's own target) under 'Bank or internal review of RM's slab progress'. 5) 964.0 and 937.0 both mention that customers are hard to find. They are split: 964.0 is under remaining enrolments and 937.0 under struggles to find customers. 6) 1013.0 (enabling access for a third party) is vague and placed under service deactivation/reactivation. 7) 1026.1 (unclear whether login or terminal mapping) is under follow-ups on pending device mapping. 8) 947.0 ('type not allowed' error for an ATM service) is grouped with the permission-error blocks. 9) 1008.1 is an Eko employee's own documents, not a CSP's. It is kept under onboarding documents as its own sub-sub-case for staff. 10) 911.1 (camp suggestion) is folded into the slab use case rather than a separate customer acquisition use case.
