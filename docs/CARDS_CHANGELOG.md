# Use-case card changes

Written by `python -m finetune.build_cards generate` each time cards are (re)generated.

## 17 Dec 2026 12:07

- `account_enrolment_process_account_opening_failing`: new card (DRAFT)
- `account_enrolment_process_enrolment_without_customer_consent`: new card (DRAFT)
- `account_enrolment_process_scheme_enrolment_failing`: new card (DRAFT)
- `account_enrolment_process_slip_reprint`: new card (DRAFT)
- `account_opening_status_check`: new card (DRAFT)
- `bank_portal_details_form`: new card (DRAFT)
- `biometric_scanner_issue`: new card (DRAFT)
- `blocked_for_missed_slab`: new card (DRAFT)
- `commission_and_report_queries`: new card (DRAFT)
- `credit_facility_credit_limit_enquiry`: new card (DRAFT)
- `csp_certificate_and_company_documents`: new card (DRAFT)
- `csp_disputes_slab`: new card (DRAFT)
- `csp_profile_update`: new card (DRAFT)
- `customer_txn_failure_responsibility_dispute`: new card (DRAFT)
- `device_order_and_installation`: new card (DRAFT)
- `device_terminal_tablet_setup`: new card (DRAFT)
- `device_terminal_terminal_subscription_expired`: new card (DRAFT)
- `loan_application_help`: new card (DRAFT)
- `low_activity_follow_up`: new card (DRAFT)
- `marketing_material_banner_customisation`: new card (DRAFT)
- `onboarding_compliance_id_creation`: new card (DRAFT)
- `onboarding_compliance_id_transfer_to_another_person`: new card (DRAFT)
- `onboarding_compliance_new_csp_enquiry`: new card (DRAFT)
- `rm_support_availability_complaint`: new card (DRAFT)
- `rm_support_csp_complaint_about_rm_treatment`: new card (DRAFT)
- `rm_support_follow_group_for_updates`: new card (DRAFT)
- `rm_support_guidance`: new card (DRAFT)
- `rm_support_loan_lead`: new card (DRAFT)
- `rm_support_meeting_announcement`: new card (DRAFT)
- `service_access_deactivation_reactivation`: new card (DRAFT)
- `service_access_login_block_warning_for_missed_biometric_login`: new card (DRAFT)
- `slab_target_csp_inactive`: new card (DRAFT)
- `slab_target_rm_review`: new card (DRAFT)
- `territory_conflict_another_agent_placed_near_the_csp`: new card (DRAFT)
- `unable_to_log_in`: new card (DRAFT)
- `wallet_debit_dispute`: new card (DRAFT)
- `wallet_settlement_balance_report_unavailable`: new card (DRAFT)
- `wallet_settlement_settlement_otp_not_received`: new card (DRAFT)
- `wallet_settlement_unexplained_wallet_deduction`: new card (DRAFT)

## 2026-12-17: one question per card question

The code speaks a card's own question when the brain's reply fails twice, so each must be exactly one question. Reworded, same meaning:

- `device_terminal_tablet_setup` / `device_or_screen` (DRAFT): "क्या आपने कोई tab देखा है? अगर हाँ, तो उसका brand, model या processor बता दीजिए।" → "आपके पास जो tab है, उसका brand और model क्या है?"
- `service_access_deactivation_reactivation` / `retailer_id` (DRAFT): "क्या यह आपके अपने ID के लिए है या किसी retailer के लिए? retailer के लिए है तो उसका Eko ID बताइए।" → "यह किस ID के लिए है, आपकी अपनी या किसी retailer की?"
- `onboarding_compliance_new_csp_enquiry` / `location` (DRAFT): "आप CSP point किस location पर खोलना चाहते हैं? गाँव या शहर, district और state बताइए।" → "आप CSP point किस गाँव या शहर और district में खोलना चाहते हैं?"
- `unable_to_log_in` / `ticket_id` (DRAFT): "क्या इस लॉगिन problem के लिए पहले से कोई ticket raise किया है? हो तो उसका number बताइए।" → "क्या इस login problem के लिए पहले से कोई ticket number है?"
- `account_opening_status_check` / `utr_or_ref` (DRAFT): "क्या इस account की कोई reference ID या application ID मिली है? मिली हो तो बता दीजिए।" → "क्या इस account की कोई reference ID या application ID आपके पास है?"
- `pending_followup` / `ticket_ref` (reviewed): "किस request के बारे में पूछ रहे हैं? ticket number हो तो बताइए।" → "किस request या ticket number के बारे में पूछ रहे हैं?"
