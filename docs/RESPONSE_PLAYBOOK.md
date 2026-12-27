# Response playbook: every extracted use case

**27 Dec 2026.** What the agent asks, says, looks up and hands over, per use case. All of it is data in `app/cards/`, read on every call; no use case is in code and no model was fine-tuned.

| What | Count |
|---|---|
| Recordings downloaded | 941 (450 had under 5 s of speech) |
| Calls extracted | 491 (267 with a business use case) |
| Reviewed tree: use cases / sub-cases / sub-sub-cases | 9 / 28 / 41 |
| Proposed additions, not yet reviewed by ops | 82 sub-sub-cases in 69 sub-cases |
| Cards after merging duplicates (what the agent works from) | 50 |
| Cards the agent handles | 50 (48 before 27 Dec) |
| Branches left out: wrong number, personal, internal staff | 4 of 123 |

## The cards

R = reviewed by a person, D = draft from real calls. *Held facts* are statements heard in real calls that nobody at Eko has confirmed; the agent does not say them.

| Use case | id | Calls | | Asks (required) | Looks up | Ends by | Held facts |
|---|---|---|---|---|---|---|---|
| Complaint about support availability | `rm_support_availability_complaint` | 8 | D | Details, Product | open_ticket | raises a ticket for the RM team |  |
| App and process guidance | `rm_support_guidance` | 7 | D | Product, Details | open_ticket | raises a ticket for the RM team |  |
| Wallet deduction, refund or balance dispute | `wallet_debit_dispute` | 7 | D | Details, Amount (₹), Date | open_ticket | raises a ticket for the RM team | 1 |
| New CSP centre enquiry | `onboarding_compliance_new_csp_enquiry` | 6 | D | Desired CSP location (village/town, district, state), Contact / WhatsApp number | open_ticket | raises a ticket for the RM team |  |
| Device or passbook printer order and installation | `device_order_and_installation` | 6 | D | Retailer / CSP ID, Product, Details | open_ticket | raises a ticket for the RM team | 2 |
| Unable to log in (not a password lock) | `unable_to_log_in` | 6 | D | Retailer / CSP ID, Error message | open_ticket | raises a ticket for the RM team |  |
| Customer account opening failing | `account_enrolment_process_account_opening_failing` | 5 | D | Error message, Customer type / failing step, Since when / date of attempts | open_ticket | raises a ticket for the RM team | 2 |
| Bank or colleague asks about the RM's slab progress | `slab_target_rm_review` | 4 | D | Caller (bank branch / LHO / Eko colleague), Month, Product | open_ticket | hands over to the RM |  |
| E-wallet balance or transaction report not opening | `wallet_settlement_balance_report_unavailable` | 4 | D | What cannot be opened, App or portal used, What the screen shows | open_ticket | raises a ticket for the RM team |  |
| Close, block or reopen a service | `service_access_deactivation_reactivation` | 4 | D | Close, block or reopen, Product | open_ticket | raises a ticket for the RM team | 2 |
| Meeting, training or team-leave announcement | `rm_support_meeting_announcement` | 4 | D | Which meeting / training / notice, CSP is in the Eko group?, Will CSP and staff join? | open_ticket | notes the commitment, closes | 1 |
| Unexplained wallet deduction | `wallet_settlement_unexplained_wallet_deduction` | 4 | D | Amount (₹), Date | open_ticket | raises a ticket for the RM team |  |
| CSP certificate, ID card and company documents | `csp_certificate_and_company_documents` | 4 | D | Document, Retailer / CSP ID, Verification / notification link received and submitted? | open_ticket | raises a ticket for the RM team | 4 |
| Biometric scanner not working | `biometric_scanner_issue` | 4 | D | Error message, Device / screen | open_ticket | raises a ticket for the RM team | 1 |
| ID or service blocked for missed scheme enrolments | `blocked_for_missed_slab` | 4 | D | Retailer / CSP ID, Product, Document | open_ticket, slab_status | raises a ticket for the RM team | 4 |
| Commission or report query | `commission_and_report_queries` | 3 | D | Retailer / CSP ID, Details, Month | open_ticket | raises a ticket for the RM team |  |
| Social scheme enrolment (PMJJBY etc.) failing | `account_enrolment_process_scheme_enrolment_failing` | 3 | D | Scheme, Error message, Date | open_ticket | raises a ticket for the RM team |  |
| Terminal subscription expired | `device_terminal_terminal_subscription_expired` | 3 | D | Retailer / CSP ID, Terminal ID (expired terminal), Error message | open_ticket | raises a ticket for the RM team | 1 |
| Loan lead creation and application help | `loan_application_help` | 3 | D | Product, Details | open_ticket | raises a ticket for the RM team |  |
| Help with the bank portal details update form | `bank_portal_details_form` | 3 | D | Retailer / CSP ID, Details | open_ticket | raises a ticket for the RM team | 3 |
| Account opening status or verification query | `account_opening_status_check` | 3 | D | Message or fields shown on screen, Customer's mobile number, Date of account opening attempt | open_ticket | raises a ticket for the RM team |  |
| CSP inactive due to personal emergency (scheme targets) | `slab_target_csp_inactive` | 2 | D | Reopening date, Enrolment plan after reopening | open_ticket, slab_status | notes the commitment, closes |  |
| Customer blames CSP for stuck or misrouted money | `customer_txn_failure_responsibility_dispute` | 2 | D | Transaction ID, Date, Amount (₹), Details | open_ticket | raises a ticket for the RM team | 1 |
| Low or zero activity follow-up | `low_activity_follow_up` | 2 | D | Reason for low activity, Commitment, By when | open_ticket | notes the commitment, closes |  |
| CSP disputes or asks review of slab target | `csp_disputes_slab` | 2 | D | Details, Month | open_ticket, slab_status | raises a ticket for the RM team | 1 |
| Missed update or link in the Eko WhatsApp group | `rm_support_follow_group_for_updates` | 2 | D | Which link or update the CSP needs, CSP is in the Eko group?, Contact / WhatsApp number | open_ticket | raises a ticket for the RM team |  |
| CSP profile, contact or location update | `csp_profile_update` | 2 | D | Retailer / CSP ID, Details, Correct value to update | open_ticket | raises a ticket for the RM team |  |
| Tablet compatibility for tablet-based system | `device_terminal_tablet_setup` | 1 | D | Details | open_ticket | raises a ticket for the RM team | 1 |
| Insurance enrolment slip reprint (PMJJBY/PMSBY) | `account_enrolment_process_slip_reprint` | 1 | D | – | open_ticket | answers from the record (ticket if it has no approved answer) | 3 |
| Follow-up on pending new ID creation | `onboarding_compliance_id_creation` | 1 | D | Product, Details, Date | open_ticket | raises a ticket for the RM team |  |
| Loan lead status update | `rm_support_loan_lead` | 1 | D | Loan type, Date lead submitted, Latest update on the lead | open_ticket | raises a ticket for the RM team | 1 |
| Scheme enrolment or deduction without customer consent | `account_enrolment_process_enrolment_without_customer_consent` | 1 | D | Scheme enrolled, What the customer wants (cancel / refund / information) | open_ticket | hands over to the RM | 1 |
| Banner customisation with CSP name | `marketing_material_banner_customisation` | 1 | D | Retailer / CSP ID, Name and details to print on banner, Contact / WhatsApp number | open_ticket | raises a ticket for the RM team |  |
| Another agent placed near the CSP | `territory_conflict_another_agent_placed_near_the_csp` | 1 | D | Where the other agent is and how far from the CSP's shop, Bank branch involved | open_ticket | hands over to the RM |  |
| Settlement OTP not received | `wallet_settlement_settlement_otp_not_received` | 1 | D | Retailer / CSP ID, Amount (₹), Request time | open_ticket | raises a ticket for the RM team |  |
| Credit limit enquiry | `credit_facility_credit_limit_enquiry` | 1 | D | Retailer / CSP ID, Is the ID currently transacting? | open_ticket | hands over to the RM | 1 |
| Login block warning – CSP away from device for biometric login | `service_access_login_block_warning_for_missed_biometric_login` | 1 | D | Retailer / CSP ID, Date by which login must be done (as told to CSP), When the CSP expects to be back at the device | open_ticket | raises a ticket for the RM team | 3 |
| Transfer an existing ID to another person | `onboarding_compliance_id_transfer_to_another_person` | 1 | D | Retailer / CSP ID, Current ID holder and relation to CSP, Reason for transfer, Document upload link received? | open_ticket | raises a ticket for the RM team | 1 |
| CSP complaint about RM behaviour | `rm_support_csp_complaint_about_rm_treatment` | 1 | D | Retailer / CSP ID | open_ticket | hands over to the RM |  |
| Wallet withdrawal not reached the bank | `withdrawal_not_received` | – | R | Debited from the wallet?, Amount, When the request was placed | open_ticket | raises a ticket for the RM team |  |
| AePS: customer debited, money not received | `aeps_debited_not_received` | – | R | Customer's bank, Amount, Date and time, Status on the portal | open_ticket | raises a ticket for the RM team |  |
| Wallet top-up not credited | `topup_not_credited` | – | R | Amount, When the request was placed, How it was paid | open_ticket | raises a ticket for the RM team |  |
| Settlement to the wrong account | `settlement_wrong_account` | – | R | Account it goes to now, Account it should go to | open_ticket | hands over to the RM |  |
| Withdrawal limit request | `withdrawal_limit` | – | R | Limit amount, When it was requested, Where it was sent | open_ticket | raises a ticket for the RM team |  |
| Transactions blocked / permission error | `transactions_blocked` | – | R | Service, Message on screen, Since when | open_ticket | raises a ticket for the RM team |  |
| Login or password locked | `login_locked` | – | R | Login or transaction password, Main ID or sub-ID, Message on screen | open_ticket | raises a ticket for the RM team |  |
| Device / terminal mapping | `device_mapping` | – | R | Device type, Serial number, User ID to map | open_ticket | raises a ticket for the RM team |  |
| Follow-up on a pending request | `pending_followup` | – | R | Which request / ticket | open_ticket | answers from the record (ticket if it has no approved answer) |  |
| Slab target reminder | `slab_reminder` | – | R | What they will complete, By when | open_ticket, slab_status | notes the commitment, closes |  |
| Pending documents reminder | `documents_reminder` | – | R | Already uploaded? | open_ticket | notes the commitment, closes |  |

## Facts waiting for approval

To approve one: move it from `held_facts` to `approved_facts` in `app/cards/playbook.json`. The agent uses it from the next call.

**Customer blames CSP for stuck or misrouted money**
- [ ] Say the customer can also register a complaint at their own bank branch, and Eko will help further if that does not resolve it.

**Tablet compatibility for tablet-based system**
- [ ] Explain that the tablet-based system runs only on a tablet, so a tablet has to be bought.

**Insurance enrolment slip reprint (PMJJBY/PMSBY)**
- [ ] Explain that the new portal has no option to reprint an old enrolment slip, unlike the old portal.
- [ ] Explain that a slip can be printed only at the time of the enrolment, not days later from the portal.
- [ ] Tell the CSP to get the enrolment slip or record from the bank branch or RBO, where it is available as an Excel or PDF report.

**Customer account opening failing**
- [ ] If the mobile OTP does not arrive, it can come late, so the CSP can try again after a while.
- [ ] While account opening is blocked, the CSP can still do other scheme enrolments such as APY, SBY and JJBY.

**Close, block or reopen a service**
- [ ] Terminals blocked for unpaid dues are reopened only after the retailer clears the dues.
- [ ] Reopening a stopped ID may depend on the ID being used for transactions; the RM team confirms the exact condition.

**Meeting, training or team-leave announcement**
- [ ] If the app has the RM team's leave notice, pass on which requests are still handled during the leave as listed there, and suggest sending pending technical or settlement work before the leave starts.

**Loan lead status update**
- [ ] Explain that the loan lead starts showing in the Eko system only after it is approved.

**Device or passbook printer order and installation**
- [ ] Passbook printer installation can be done remotely by the RM team, who will contact the CSP to set it up.
- [ ] Once the ordered printer arrives, the CSP should upload the device details as the RM team guides.

**Terminal subscription expired**
- [ ] Explain that terminal extension or reset is done by Eko's back-end team, so the request is sent to them with the terminal ID and error details.

**Scheme enrolment or deduction without customer consent**
- [ ] If asked, the agent may say that Eko asks for schemes to be explained to the customer and done only with the customer's consent, without suggesting the CSP did anything wrong.

**CSP disputes or asks review of slab target**
- [ ] Reaching the slab brings the CSP extra income, so the RM team will look at it with them.

**Wallet deduction, refund or balance dispute**
- [ ] To understand a deduction, the CSP can check the holding balance of the day before the deduction together with the transaction report.

**Credit limit enquiry**
- [ ] Credit is not given while the CSP's ID is not active or running, so the ID must be working first.

**CSP certificate, ID card and company documents**
- [ ] Every CSP gets a verification link on WhatsApp. Open it, check that the name spelling, email ID and mobile number are correct, upload a photo and submit.
- [ ] After the verification link is submitted, the certificate, ID card and appointment letter come through a notification link, and the certificate also comes on the registered email.
- [ ] Download the certificate from the link or email, print it and display it at the CSP shop. The same documents can be shown to the bank branch.
- [ ] If a document needs a sign and stamp, the CSP should contact their distributor about it and then update the RM.

**Login block warning – CSP away from device for biometric login**
- [ ] Explain that the fingerprint (biometric) login has to be done once a week.
- [ ] Explain that the login reminder message keeps showing on the screen until the fingerprint login is done.
- [ ] Explain that the fingerprint login is asked of the CSP because the ID and all its work run in the CSP's name.

**Biometric scanner not working**
- [ ] For a 'blacklisted device' error, the CSP can also contact the scanner maker's support (for example Morpho) with the device serial number to get the device fixed.

**Transfer an existing ID to another person**
- [ ] Tell the CSP that consent or an NOC from the current ID holder is needed for the transfer.

**ID or service blocked for missed scheme enrolments**
- [ ] Explain that the service is reactivated only after PMJJBY/PMSBY/APY enrolments are done and proof is shared.
- [ ] Explain that the RM team sends the activation request by email with the CSP's screenshot attached.
- [ ] Ask that the screenshot or report be dated today, because an older one is not accepted.
- [ ] Encourage the CSP to complete a few enrolments today and share the proof.

**Help with the bank portal details update form**
- [ ] The PAN update is done by the CSP on their own portal, using the PAN update option.
- [ ] Every field in the Additional Details section is mandatory, including CSP location type (rural/semi-urban/urban/metro) and village name.
- [ ] The latitude and longitude in the form must match the GPS camera photo taken at the actual centre, not from home.

