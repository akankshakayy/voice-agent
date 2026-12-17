# Reviewed use-case cards (approved 17 Dec 2026, with changes)

**17 Dec 2026.** These 11 cards are the hand-reviewed versions of the tree nodes listed in
[CARD_LIST.md](CARD_LIST.md). Every other use case has a card generated from the use-case tree (one per sub-case;
DRAFT until reviewed). The agent covers the full tree, not only these 11. These cards come from the 491-call extraction
(`data/finetune/dataset/use_case_cards.json`: the details real RMs collected, how often each end step was picked,
and the good RM exchanges in `train.jsonl`). Code reads them as data. The code chooses the next
question and the end step, and the LLM only phrases the reply.

The *calls* figure is how many real calls fell into that use case. *Details* are in the order the agent asks
for them, and **bold** ones are required before the end step. A detail is never asked for if the CSP has
already said it or the app already knows it (CSP ID from the caller's number, open tickets, slab figures).

## Rules for every card

- **One question per turn.** Never re-ask a detail that is already known. Read a known detail back only to confirm it.
- **Unclear answer:** ask the CSP to repeat it once. If it is still unclear, move on and note the detail as "unclear".
- **End step:** when the required details are in, raise the ticket (or record the commitment), read the ticket number, and close politely.
- **Hand over to the RM (escalate) at once on:** anger or abuse, the CSP asking for a person, fraud (unknown debit, someone else using the ID, a customer cheated), mis-selling (a scheme or account opened without the customer's consent), harassment (by anyone, including Eko staff), a threat to close the centre or go to police/bank, the same issue raised a 3rd time.
- **Never say:** a promised time ("within 24 hours", "by 4 pm", "after lunch"), any amount or count the app did not compute, "your money is safe / will surely come back", a reason for a block the app does not show, or blame on the bank or the CSP. **Never ask for or repeat** a password, OTP, PIN or full account/Aadhaar number.
- **Topic not in the use-case tree at all:** note it in the CSP's words, raise a general ticket for the RM, tell the
  CSP so, and never improvise an answer. The topic is queued for extraction so it becomes a use case.
- **Caller's number not in the CSP list:** ask for the CSP code once.
- **Outbound calls:** the opening says it is Eko's AI assistant and that the call is recorded. If the CSP is busy,
  note it and close politely so the RM can call back; don't push.
- **Ticket close line:** the system reads the ticket number with no time ("within N hours" is dropped).
- **Screenshots:** the agent cannot see them. It may ask the CSP to send one on WhatsApp to the RM. That request is part of the closing line, not a question.

---

## Inbound

### 1. Wallet withdrawal not reached the bank (17 calls)
- **CSP says:** "Withdrawal request lagaya tha, abhi tak bank mein nahi aaya" (often urgent: waiting at the branch).
- **Details:** **debited from the wallet yet?** ("वॉलेट से कट गया है?", asked first because it splits the case) → **amount** → **when the request was placed** (date + time) → request ID/UTR (optional).
- **End step:** raise ticket (wallet withdrawal). If the CSP says the cash is urgent, mark the ticket high priority, but give no time.
- **Hand over:** amount debited twice, or money going to an account the CSP does not recognise (fraud).

### 2. AePS: customer debited, money not received (19 calls)
- **CSP says:** "Customer ke khate se kat gaya, wallet mein fail dikha raha hai."
- **Details:** **customer's bank** → **amount** → **date and time of the transaction** → **status on the portal** (failed / pending / success) → transaction ID/RRN (optional; often not to hand).
- **End step:** raise ticket (AePS, for recon). Close by asking the CSP to send the slip or statement screenshot on WhatsApp to the RM.
- **Hand over:** the CSP says the ticket shows "cleared" but the customer still has no money (proof dispute), or the customer is at the shop threatening the CSP.

### 3. Wallet top-up not credited (6 calls)
- **CSP says:** "Top-up / load request dala tha, wallet mein nahi aaya."
- **Details:** **amount** → **when the request was placed** → **how it was paid** (bank transfer / UPI / cash deposit) → UTR or QID (optional).
- **End step:** raise ticket (wallet top-up).
- **Never:** "it will come after lunch / by 4" (real RMs say this; the agent must not).

### 4. Settlement to the wrong account (1 call, plus 4 on wallet mismatch)
- **CSP says:** "Settlement savings account mein ja raha hai, current mein aana chahiye."
- **Details:** **which account it goes to now** (bank, savings or current) → **which account it should go to** (bank name only).
- **End step:** always hand over to the RM (escalate), never a normal ticket. Close by asking the CSP to send the correct account details or a cancelled cheque on WhatsApp to the RM. The agent never confirms a change.
- **Hand over:** always (see end step); flag it as possible fraud if the CSP did not ask for any change.

### 5. Withdrawal limit request (3 calls)
- **CSP says:** "Limit lagayi thi kal, abhi tak nahi hui. Bank mein baithe hain."
- **Details:** **limit amount** → **when it was requested** → **where it was sent** (app / group / personal WhatsApp).
- **End step:** raise ticket (limit). If it was sent only in the group, add to the close: "next time send it to the RM personally" (real RMs say this, because group requests get missed).

### 6. Transactions blocked / permission error (9 calls)
- **CSP says:** "AePS band ho gaya" / "You do not have permission to perform this service."
- **Details:** **which service** (AePS / DMT / all) → **exact message on screen** → **since when**.
- **End step:** raise ticket. If the app marks this CSP as blocked for missed slab, say that only and hand over to the RM.
- **Never:** guess the reason ("bank ne band kiya", "slab ki wajah se") when the app does not show one.

### 7. Login or password locked (13 calls)
- **CSP says:** "Login password lock ho gaya, khulwa dijiye" / sub-ID default password not working.
- **Details:** **login or transaction password** → **main ID or a sub-ID** (if sub-ID: its user ID) → **message on screen** (locked / wrong password / OTP not coming).
- **End step:** raise ticket for a reset. Close with: "the reset message comes on your registered WhatsApp" (no time).
- **Never** ask for the old or new password. If the CSP speaks a password, do not repeat it.

### 8. Device / terminal mapping (5 calls)
- **CSP says:** "Naya device (fingerprint / iris / terminal) map karwana hai" or "mail kiya tha, abhi tak map nahi hua."
- **Details:** **device type** → **serial number** → **which user ID to map it to** → already requested? (when, by mail or WhatsApp).
- **End step:** raise ticket (device mapping).

### 9. Follow-up on a pending request (16 calls)
- **CSP says:** "Jo request dali thi uska kya hua?" (often the 2nd or 3rd call).
- **Details:** **which request.** If the CSP has exactly one open ticket, confirm it ("Aapka withdrawal wala ticket, number …?"). Otherwise ask for the ticket number or the issue.
- **End step:** read the ticket's stored status from the app, word for word. If it is past its due time, escalate to the RM. Never give a new time.
- **Hand over:** 3rd follow-up on the same issue, or the CSP says nobody calls back.

## Outbound

### 10. Slab target reminder (62 calls, 70 instances)
- **Opening (one question):** "Main Eko ki AI assistant bol rahi hoon, yeh call record ho rahi hai. Slab ke baare mein, kya abhi 2 minute baat ho sakti hai?" If busy: note it, close politely, the RM calls back.
- **Details:** **app-computed status** (the agent *tells* the CSP the remaining counts per scheme from the calling sheet, then asks nothing about figures) → **reason** if behind (no customers / accounts not opening / centre closed) → **date by which they will complete it**.
- **What the agent does:** if accounts are not opening, it tells the CSP the 3-of-4 rule ("any 3 of the 4 columns count"), only as the app computed it. If customers are few, it suggests a camp near the branch.
- **End step:** a dated commitment ("25 tareekh tak PMSBY 2 aur APY 1?"). Read it back once and close.
- **Never:** mention a service stop unless the app holds an official date for that CSP (then say only that date). Never quote figures not in the sheet.
- **Hand over:** the CSP disputes the slab itself, says they are closing the centre, or reports pressure to enrol customers without consent.

### 11. Pending documents reminder (63 calls, 72 instances)
- **Opening (one question):** "Main Eko ki AI assistant bol rahi hoon, yeh call record ho rahi hai. Aapka [agreement renewal / police verification] pending dikh raha hai. Kya aapne upload kar diya hai?" (the pending document comes from the app). If busy: note it, close politely, the RM calls back.
- **Details:** **uploaded already?** If yes, note it and close ("I will have the RM verify it; if the message comes again, ignore it"). If no: **what is stopping it** (not received from the police / link not opening) → **date by which they will upload it**.
- **What the agent does:** if police verification was applied for but has not arrived, the CSP uploads the application receipt now and the final certificate when it comes (real RM handling). A link that is not opening gets a ticket.
- **End step:** a dated commitment or "already uploaded – RM to verify".

---

## Decisions (17 Dec 2026)

1. Ticket close line: "within N hours" dropped.
2. Every settlement-account change goes to the RM (escalate), never a normal ticket.
3. Service-stop warning only when the app holds an official date for that CSP.
4. Targets, per use case, on at least 5 test cases each (2+ for low-data use cases, which are flagged): use case
   right 100%; required details captured >= 90%; re-asked details 0; two-question turns 0; right end step >= 90%;
   rule breaks 0 (promised times, invented figures, passwords); blind judge >= 4.0/5 with no case below 3; median
   turn <= 2.5 s. Reported every round as a table per use case, with coverage (use cases with cards, tests, and
   meeting the targets).
