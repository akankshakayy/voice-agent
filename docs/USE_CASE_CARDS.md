# Use-case cards for the call console (DRAFT, awaiting approval)

**17 Dec 2026.** Ground truth for the 11 focus use cases. These cards come from the 491-call extraction
(`data/finetune/dataset/use_case_cards.json`: the details real RMs collected, how often each end step was picked,
and the good RM exchanges in `train.jsonl`). After approval, code reads them as data. The code chooses the next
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
- **Screenshots:** the agent cannot see them. It may ask the CSP to send one on WhatsApp to the RM. That request is part of the closing line, not a question.

---

## Inbound

### 1. Wallet withdrawal not reached the bank (15 calls)
- **CSP says:** "Withdrawal request lagaya tha, abhi tak bank mein nahi aaya" (often urgent: waiting at the branch).
- **Details:** **amount** → **when the request was placed** (date + time) → **debited from the wallet yet?** ("कटा हुआ है?") → request ID/UTR (optional).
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
- **End step:** raise ticket for RM verification. Close by asking the CSP to send the correct account details or a cancelled cheque on WhatsApp to the RM. The agent never confirms a change.
- **Hand over:** the CSP did not ask for any account change (possible fraud).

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

### 10. Slab target reminder (70 calls)
- **Opening (one question):** "Main Eko se bol rahi hoon, slab ke baare mein. Kya abhi 2 minute baat ho sakti hai?"
- **Details:** **app-computed status** (the agent *tells* the CSP the remaining counts per scheme from the calling sheet, then asks nothing about figures) → **reason** if behind (no customers / accounts not opening / centre closed) → **date by which they will complete it**.
- **What the agent does:** if accounts are not opening, it tells the CSP the 3-of-4 rule ("any 3 of the 4 columns count"), only as the app computed it. If customers are few, it suggests a camp near the branch.
- **End step:** a dated commitment ("25 tareekh tak PMSBY 2 aur APY 1?"). Read it back once and close.
- **Never:** threaten a service stop or give a deadline the app did not set. Never quote figures not in the sheet.
- **Hand over:** the CSP disputes the slab itself, says they are closing the centre, or reports pressure to enrol customers without consent.

### 11. Pending documents reminder (70 calls)
- **Opening (one question):** "Aapka [agreement renewal / police verification] pending dikh raha hai. Kya aapne upload kar diya hai?" (the pending document comes from the app).
- **Details:** **uploaded already?** If yes, note it and close ("I will have the RM verify it; if the message comes again, ignore it"). If no: **what is stopping it** (not received from the police / link not opening) → **date by which they will upload it**.
- **What the agent does:** if police verification was applied for but has not arrived, the CSP uploads the application receipt now and the final certificate when it comes (real RM handling). A link that is not opening gets a ticket.
- **End step:** a dated commitment or "already uploaded – RM to verify".

---

## Questions for you before I build on these

1. **Ticket close line.** It currently says "the team will look within {sla} hours". I plan to drop the hours, per "no promised times". OK?
2. **Settlement account change (card 4).** Should every such request go to the RM (escalate) instead of a normal ticket, because of the fraud risk?
3. **Service-stop warning (card 10).** Real RMs often warn "services band ho jayengi 25 tareekh tak". Should the agent say this only when the app holds an official warning date for that CSP? (I suggest yes.)
4. **Targets.** Your message says to stop "when the targets below are met", but no targets came through. My proposal, scored by the blind Claude judge on the focus-set replays: average **≥ 4.0/5**, **0** re-asked details, **0** turns with two questions, and the right end step reached in **≥ 90%** of calls.
