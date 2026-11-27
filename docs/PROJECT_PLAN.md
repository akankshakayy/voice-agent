# Eko Sahayak – Project Plan

**Status as of 20 November 2026**
Live at indev.eko.in/rm-voice-agent (release r0167)

---

## 1. Summary

**What Sahayak is.** Eko's Relationship Managers (RMs) spend most of their day on the phone with CSPs, the
shopkeepers who offer Eko's services (money transfer, AePS cash withdrawal, bill payments, recharges, and the
government insurance and pension schemes). Many of these calls are about the same few problems. Sahayak is an AI
voice agent that can take these calls in Hindi or English: it understands the problem, collects the details, answers
what it can, raises a ticket, or hands the call to the RM. Alongside it, Sahayak collects real RM–CSP call recordings
from the RMs' work phones, turns them into text and labels them. These recordings are what we use to measure and
improve the agent, and two other Eko teams also receive them.

**Where we are.**
- The voice agent works end to end in the browser with test CSPs. On our test set it picks the right issue type 100%
  of the time and gets the details right 94% of the time.
- The recordings pipeline is live. The phone app uploads every call automatically, and the server transcribes it,
  labels it and writes a summary. About 740 recordings have been collected so far.
- The site runs on Eko's own server, with Google sign-in for company emails and an admin panel.
- The hand-off of staff call recordings to the AutoGMap team is live and confirmed working.
- 9 phases are finished, 1 is in progress (transcription quality), and 4 are still to come (fine-tuning, a one-RM
  pilot, real phone calls through Knowlarity, and production hardening).

**The most important things right now.**
1. **Transcription quality.** We tested Sarvam against our current engine (Whisper) on the same 20 real calls. Sarvam
   captured 74% more words, found both speakers in every call (Whisper did in 9 of 20), and was 4 times faster.
   Final scoring against hand-corrected transcripts is under way.
2. **Recordings are being cut short on the phone.** Two out of three recordings hold only 1–2 seconds of a call that
   lasted minutes. No transcription engine can fix this; it has to be fixed on the phone.
3. **Only one RM's phone is uploading.** The other two RMs need to be set up.

**Decisions needed from management.** These are covered in section 9:
- a budget for Sarvam (about ₹1,000 per RM per month)
- a paid AI plan before more RMs join (the free plan's daily limits will hold us back)
- a Knowlarity account for real phone calls
- the approach to telling CSPs their calls are recorded

---

## 2. How Sahayak works

### 2.1 The voice agent

1. A CSP starts a call (today in the browser; later on a real phone number through Knowlarity).
2. The agent asks which language they prefer, Hindi or English. The CSP can switch at any time.
3. The CSP's speech is turned into text, and the agent works out what the problem is.
4. The agent asks for whatever is still missing, for example the amount, the transaction ID or the date.
5. Depending on the problem, the agent then:
   - answers the CSP directly,
   - raises a ticket with the right priority and promised resolution time,
   - tells the CSP the status of an earlier complaint, or
   - hands the call to the RM. It does this when the CSP asks for the RM, is angry, mentions fraud, the call drags on,
     or the agent can't understand.
6. Every decision the agent makes is recorded, so a person can review it and correct it.

### 2.2 The recordings pipeline

1. The RM makes calls on their Eko-issued SIM, as usual.
2. The Sahayak Uploader app on the phone uploads each call recording about 3 minutes after the call ends. A safety
   run at 8 pm catches anything missed.
3. The server then processes the recording straight away:
   1. It turns the speech into text.
   2. It hides personal numbers (Aadhaar, PAN, card, account, phone, OTP).
   3. It separates the two voices, so each line is marked as said by the RM or by the CSP.
   4. The AI reviews the call: the issue type, the details, the CSP's mood, how the call ended, how the RM handled it,
      and a summary.
4. The team can listen to each call, read its transcript, correct any mistakes and mark it "checked". These
   corrections are how we measure accuracy and teach the system.
5. Some recordings are also sent on to other Eko teams (section 5, Phase 10).

---

## 3. Ground rules

These rules apply to every phase and are enforced in the system itself wherever possible.

1. **No real CSP is ever called for testing**, whether by phone, SMS or any automatic outbound call, until the agent is
   signed off. The system refuses to start a call with a real CSP unless that is deliberately switched on. All testing
   uses made-up test CSPs.
2. **The RMs' calling sheet is reference data only.** The original file is never edited; Sahayak works from an
   imported copy.
3. **Privacy:**
   - No real data ever goes into the code repository; the repository blocks spreadsheets and databases automatically.
   - Personal numbers are hidden in every transcript.
   - The AI sees only a CSP's code and first name. Money and slab figures are read out by the system itself and never
     sent to the AI.
4. **Sign-in** is limited to company email addresses, and each address must be proven, either through Google sign-in
   or through an email confirmation link.
5. **Measure before and after.** Every change to the agent is checked against the scorecard (our fixed test set), and
   a change is kept only if the results do not get worse.

---

## 4. Phases at a glance

| # | Phase | When | Status |
|---|---|---|---|
| 1 | Working voice agent prototype | to 16 Oct | Done |
| 2 | Agent accuracy and the scorecard | 16 Oct – ongoing | Mostly done; three fixes in progress |
| 3 | Real Eko data (RMs, CSPs, slabs) | 23 Oct | Done |
| 4 | Recordings pilot (phone app + processing) | 21 – 23 Oct | Done |
| 5 | Accounts and security | 23 Oct – 18 Nov | Done |
| 6 | Learning loop and dashboards | 26 – 30 Oct | Done |
| 7 | Eko Context & Harness standard | 27 – 29 Oct | Parts 1–4 done; part 5 in progress |
| 8 | Going live on Eko's server | 26 Oct – 19 Nov | Done (hardening later) |
| 9 | Three uploader modes (RM / DC / Employee) and admin panel | 6 – 19 Nov | Done |
| 10 | Hand-offs to other Eko teams (AutoGMap, Prachi) | 11 – 19 Nov | AutoGMap live; Prachi blocked |
| 11 | Transcription quality | 20 Nov – | **In progress** |
| 12 | Fine-tuning: teaching the agent from real calls | next | To do (some groundwork done) |
| 13 | One-RM pilot | after 11 and 12 | To do |
| 14 | Real phone calls through Knowlarity | after 13 | To do |
| 15 | Production hardening and scale | alongside 13 and 14 | To do |

---

## 5. Phases in detail

### Phase 1 — Working voice agent prototype · Done (by 16 Oct)

**Goal:** a voice agent that can hold a complete support call with a CSP, end to end.

**What was built:**

- **Call flow.** The agent starts a call, handles each turn of the conversation and ends the call. A call left idle
  for 10 minutes closes itself.
- **Issue types.** 11 types of CSP problem:
  - money transfer (DMT) failed or pending
  - AePS withdrawal or fingerprint problem
  - wallet top-up not credited
  - commission not received or wrong
  - KYC, onboarding or account activation
  - app, login or device problem
  - bill payment or recharge failed
  - refund status
  - suspected fraud
  - status of an existing complaint
  - general questions

  Each one comes with:
  - the details the agent must collect,
  - a priority, and
  - a promised resolution time.
- **The AI "brain".** An AI model decides each reply. If one model is unavailable it tries the next one in a chain. If
  every AI model fails, a simple rule-based backup takes over, so a call never dead-ends.
- **Hindi and English.** The agent asks the CSP's preferred language, recognises which language is being spoken, and
  lets the CSP switch mid-call.
- **Voice.** Speech is turned into text with Whisper. The agent's replies are spoken in a natural Hindi voice.
- **Escalation to the RM.** The agent hands over when:
  - the CSP asks for the RM,
  - the CSP is angry,
  - fraud is mentioned,
  - the call goes on too long,
  - the agent can't understand, or
  - the CSP hangs up in the middle of an issue.
- **Tickets.** The agent raises tickets, and answers "what happened to my complaint?" from the ticket records.
- **Unknown caller numbers.** If the caller's number isn't recognised, the agent asks for their CSP ID and links the
  call to the right CSP and RM.
- **Screens:**
  - a call console to try calls,
  - an RM dashboard (each RM's CSPs, calls and tickets), and
  - an operations dashboard with the agent's performance.
- **Testing tools:**
  - a simulator that makes test calls to fill the dashboards,
  - a scorecard that measures how well the agent hears, understands and responds, and
  - an automated test suite.

**Result:** a complete working prototype in the browser.

---

### Phase 2 — Agent accuracy and the scorecard · Mostly done, three fixes in progress

**Goal:** make the agent reliable on how CSPs really speak, and be able to prove it with numbers.

**Done:**
- **Scorecard.** A fixed set of 24 test calls. Each one is scored on whether the agent:
  - heard the words correctly,
  - picked the right issue type,
  - got the details right,
  - chose the right next action, and
  - replied fast enough.
- **Test phone audio.** Made-up phone-quality recordings with spoken amounts and IDs, so the agent is tested on the
  hard cases.
- **Spoken numbers.** The agent turns spoken Hindi numbers into digits, and recognises bank and payment-method names
  even when they are mispronounced or misheard. On the test phone audio this lifted "details right" from 70% to 83%.
- **A better AI brain.** Switching the brain from the free Groq models to Claude lifted the results to:
  - issue type right: **100%**
  - next action right: **100%**
  - details right: **94.4%** (83.3% before)

**In progress:**
- **Spoken IDs.** Catching spoken transaction IDs and UTR numbers reliably. This needs the real formats of Eko's IDs.
- **Anger when the angry word is misheard.** Escalating angry callers even when the speech-to-text mishears the
  angry word.
- **Reply speed.** Each reply now takes about 10–15 seconds, because the brain runs through a development tool. Using
  the Claude API directly should bring this down to 1–2 seconds, which is needed before real phone calls.

**Still to do:**
- **Real calls in the scorecard.** Add real CSP calls from the recordings to the scorecard, and measure again.
- **More issues solved directly**, without a ticket:
  - how far a CSP is from their next slab,
  - transaction status,
  - refund timelines, and
  - commission.
  Figures are always read out by the system, never by the AI.
- **Guided troubleshooting** that follows Eko's own SOP documents.
- **Follow-up calls** after a ticket is closed, made only when there is a real reason to call.

**Done when:** the scorecard, including real calls, meets the agreed targets and replies take under 2 seconds.

---

### Phase 3 — Real Eko data · Done (23 Oct)

**Goal:** replace the made-up RMs and CSPs with Eko's real ones, so the agent knows who is calling and their situation.

**What was done:**
- **Calling sheet imported.** The RMs' calling sheet was brought in: 3 RMs (Vandana, Shiwani, Amuda), 535 CSPs, and
  each CSP's monthly targets and achievements. The original sheet is kept unchanged.
- **Slab rule decoded.** A CSP's monthly slab is the highest slab at which at least 3 of the 4 schemes (PMJDY, PMJJBY,
  PMSBY, APY) reach that slab's target. Sahayak now calculates this itself, and the result matches the sheet 100% for
  July to October.
- **Test CSPs.** 20 made-up test CSPs per RM, including unusual cases. They are shaped like the real data, so the call
  console can be tried safely without touching any real CSP.

**Still to do:**
- **Monthly refresh.** A routine to load each new month's slab and achievement sheet, since slabs are reset every
  month.
- **Master data.** Take RMs and CSPs from Eko's master data instead of spreadsheets.
- **Sheet access.** The calling sheet on Google Sheets can currently be downloaded by anyone with the link. Its owner
  needs to restrict it.

---

### Phase 4 — Recordings pilot · Done (21 – 23 Oct)

**Goal:** collect a steady flow of real RM–CSP calls to measure and improve the agent.

**What was built:**
- **The Sahayak Uploader app (Android).**
  - It runs on the RM's work phone and only uploads; it never makes calls or sends messages.
  - It picks out calls made on the Eko SIM and uploads each recording about 3 minutes after the call ends, with a
    safety run at 8 pm.
  - Each RM picks their name once in the app, and every recording is filed under that name.
- **Processing on the server.** As soon as a recording arrives, the server:
  - turns the speech into text,
  - hides personal numbers, and
  - asks the AI to mark who said each line and to describe the call: issue type, details, the CSP's mood, how the
    call ended, how the RM handled it, and a short summary.
- **Recordings page.** For each call you can:
  - listen to it and read its transcript,
  - fix wrong words and wrong speakers,
  - add or remove lines,
  - mark it "checked", and
  - download a Word document with the summary and transcript.
- **Detailed summaries.** Long calls are summarised part by part, so nothing is lost.

**Result:** about 740 recordings collected so far, almost all from Vandana's phone.

---

### Phase 5 — Accounts and security · Done (23 Oct – 18 Nov)

**What was built:**
- **Roles.**
  - Admin manages everything.
  - Ops sees all calls and recordings.
  - An RM sees only their own CSPs, calls and recordings.
- **Sign-in.**
  - Sign in with Google, for company emails only.
  - Password accounts need an email confirmation.
  - There is no approval step: a proven company email is enough.
  - An RM is recognised automatically from their email.
- **Protection.**
  - Accounts are locked after repeated failed sign-ins.
  - Passwords can be reset, and an email address can be linked to an account.
  - Sessions are kept securely on the server.
- **Privacy guards.**
  - The code repository refuses spreadsheets, databases and secret files.
  - The AI sees only a CSP's code and first name.
- **Clean-up before going live (18 Nov).**
  - The admin data screens now require an admin to be signed in.
  - A password that had been left in a deployment script was removed.
  - The development shortcut that skipped sign-in was switched off on the server.

---

### Phase 6 — Learning loop and dashboards · Done (26 – 30 Oct)

**Goal:** every mistake a person corrects should make the system better and be measured.

**What was built:**
- **Decision records.** Each decision the agent makes is stored exactly as it happened: what it was shown and what it
  answered. Even last week's answer can be explained later.
- **Correction records.** Every change a person makes to the agent's output is stored, along with how much they had
  to change. This gives an "accepted as-is" rate and a "how much was corrected" measure.
- **"Why" panel.** Each ticket shows why the agent decided what it did.
- **Misheard words.** Words that people often correct in transcripts are learned automatically and given to the AI as
  a hint.
- **Review queue.** Calls the system was least sure about come first in the queue of calls to check.
- **Performance Trends dashboard.** Compares this period with the last one for the agent's key measures, with
  drill-down into each measure.
- **Learning statistics on the recordings page.** How often the transcript is right, how often the AI's issue type
  and details are right, and which words are most often misheard.

---

### Phase 7 — Eko Context & Harness standard · Parts 1–4 done, part 5 in progress (27 – 29 Oct)

**Goal:** meet Eko's company-wide standard for building AI agents, so that the agent's thinking is visible,
controllable and safe.

| Part | What it means | Status |
|---|---|---|
| 1. Context in tiers | The agent's instructions are split into fixed rules, call context and conversation history, with the size of each measured | Done |
| 2. Harness page | An Admin/Ops screen that shows each decision side by side with its evaluation, the agent's reasoning, and how much of its working memory was used | Done |
| 3. Approval gates | Every action the agent can take has a risk level; risky actions (raising a ticket, escalating) can be made to wait for a person's approval, with a full record | Done |
| 4. Context chips | A person can see each piece of information the agent was given and remove one, with a reason, recorded | Done |
| 5. Drift and repair | Spot when the agent's behaviour changes, replay it against the scorecard, and save an approved fix as a new version | Groundwork and automatic detection done; replay and full screen to do |

There is also an AI-assisted debugging chat on the harness page.

---

### Phase 8 — Going live on Eko's server · Done (26 Oct – 19 Nov)

**Goal:** run Sahayak on Eko's own server instead of a laptop.

**What was done:**
- Sahayak runs on Eko's deployment platform at indev.eko.in/rm-voice-agent.
- **Health checks.** The platform checks the site's health and only switches to a new release once it is healthy.
- **Saved data.** Sahayak's data is kept on a storage area that survives each new release.
- **Secrets.** Passwords and keys are stored on the platform, never in the code.
- **Rolling back.** Every release can be undone in one step, back to the previous version.
- **Logs.** Logs are rotated automatically, so they never fill the disk.
- **Moving data.** Data can be moved from one Sahayak to another, for example from a laptop to the server.

**Problems along the way, and what we learned:**
- **12 November, recordings lost after a release.**
  - What happened: after several releases in one day, 358 real recordings disappeared. The database had been mixed
    up between old and new versions and was then deleted.
  - Recovery: the recordings were restored from a temporary copy on the server and from a copy on the development
    laptop. 367 recordings were recovered.
  - What we learned: always keep backups that run automatically, and never delete data without a checked backup.
- **13 – 18 November, data storage.** It took several attempts to make the server keep its data across releases. The
  cause turned out to be that the platform ignores one of the settings files we had been changing. This was fixed on
  18 November, and data now survives every release.
- **19 November, broken builds.** New releases of two outside software packages broke a fresh build twice. Both were
  fixed; the lasting fix is to lock package versions (Phase 15).

**Still to do (Phase 15):**
- automatic daily backups, confirmed to be running
- locked package versions
- a stronger database (Postgres)
- the server cut off from other projects on the same machine

---

### Phase 9 — Three uploader modes and the admin panel · Done (6 – 19 Nov)

**Goal:** one uploader app for three kinds of users, each with its own rules.

| Mode | Who | What is uploaded | Transcribed? | Where it goes |
|---|---|---|---|---|
| RM | Relationship managers | Every call on the Eko SIM | Yes | Recordings page; Prachi's CRM (see Phase 10) |
| DC | District Coordinators | Only calls with numbers on an approved list, after the DC agrees in the app | Yes | Prachi's CRM |
| Employee | Internal staff | Every call | No (audio only) | Mansi's AutoGMap |

**What was built:**
- **The app.**
  - The person chooses their mode and name when setting up the app.
  - In DC mode, the app shows the approved numbers and asks for a one-time consent. The server issues a consent token,
    and DC uploads without consent are refused.
- **Server checks.** Each upload is checked against its mode's rules. For DCs, the other person's number must be on
  the approved list; numbers are matched on their last 10 digits, so +91 or a leading 0 doesn't matter.
- **Storage.** Recordings are filed by person and by day, and an identical file sent twice is stored only once.
- **Admin panel.**
  - Pages to add, edit and remove DCs, Employees and approved numbers.
  - Loading people and numbers in bulk from Excel.
  - Creating an upload key for each phone, and cancelling keys.
- **Backup and restore.** A full or partial export of the data, which can be imported again.
- **App design.** The app was redesigned with Eko branding and an Eko icon.
- **19 November fix.** The app previously worked only for RMs; it now works for DC and Employee phones too.

**Still to do:**
- Test the DC flow on a real phone with the latest app.
- Make the Android app build reproducible on any machine.
- Run the app's automatic tests (a test framework still needs to be set up).

---

### Phase 10 — Hand-offs to other Eko teams · AutoGMap live, Prachi blocked (11 – 19 Nov)

**AutoGMap (Mansi's team) · Live**
- **Numbers sync.** Every 15 minutes Sahayak fetches the current list of applicant numbers from AutoGMap; 70 numbers
  at present.
- **Sending recordings.** When an Employee's call is with an applicant, the audio is sent to AutoGMap automatically.
  Sending is paced at no more than 2 per second, retried if it fails, and every attempt is recorded.
- **Confirmed working.** The first test recording (#819) reached AutoGMap on 19 November, and Mansi confirmed she
  received it.
- **Still to do:** a full test with Mansi's 5 test phones.

**Prachi's CRM (SBI relationship CRM) · Blocked**
- **Built.** Sahayak can send each processed RM or DC call to Prachi's system with its details and a link to the
  audio, either one at a time or in batches of up to 50.
- **DC list sync.** A daily job can read the DC names and phone numbers from Prachi's Google Sheet.
- **What blocks it.**
  - The secret key needed to send to Prachi's system has not been set on the server, and earlier test sends were
    refused.
  - A gap found on 20 November: RM recordings are always skipped, because the sender expects a DC on every recording.
    We need to agree with Prachi's team what an RM recording should contain.
- **Still to do:** get the secret key, fix the RM case, and run an end-to-end test.

**Eko CRM / ticketing · To do**
- Sahayak can already offer keys and notifications so other systems can connect to it.
- Sending the agent's tickets into Eko's existing ticketing tool is not built yet.

---

### Phase 11 — Transcription quality · In progress (from 20 Nov)

**Goal:** accurate text, and a correct "who said what" (RM or CSP), for every recorded call. Everything later depends
on this: the AI's review, the summaries, the scorecard and fine-tuning are only as good as the transcript.

**The problem.** Today's engine is Whisper, with a small speaker-separation model running on the server. It struggles
with Hindi and Hinglish phone audio:
- it leaves out large parts of conversations,
- it writes English words in Hindi script ("एकाउंट" for "account"), and
- it often fails to tell the two voices apart.

**The test (20 November).** Sarvam (an Indian speech AI built for Indian languages and Hinglish) and Whisper were run
on the same 20 real calls. Both used the same AI step to name the RM and the CSP.

| Same 20 calls | Sarvam | Whisper |
|---|---|---|
| Words captured | 5,313 | 3,047 |
| Calls where both voices were found | 20 of 20 | 9 of 20 |
| Calls with the RM and the CSP both labelled | 17 of 20 | 7 of 20 |
| Time per call (median) | 9 seconds | 41 seconds |

An example from one 48-second call:

| Engine | What it wrote |
|---|---|
| Whisper | "लोगों, आहां, बोलें।", which is the whole transcript |
| Sarvam | The full conversation: the RM reminding the CSP that 2 SBY and 1 APY enrolments are still needed for the slab, and the CSP replying how many are done |

The reviewer's first impression: Sarvam's text is accurate, and it gets the speaker wrong in only a few places.

**Done:**
- the current Whisper pipeline, with hiding of personal numbers and protection against invented lines
- the Sarvam connection, built and ready
- a test tool that runs any engine on the same calls and scores it
- a side-by-side comparison page, with the audio, for reviewers
- recording numbers on the recordings page, so calls are easy to find (20 Nov)

**In progress:**
- **Answer key.** Hand-correcting the 20 test calls, to serve as the answer key. Typing Hindi in English letters is
  fine; the scoring handles it.

**To do:**
- **Score the engines.** Score both engines against the answer key, on wrong words and on lines given to the wrong
  speaker, and pick the winner.
- **Switch the live site.** Switch to the winner, set to expect 2 speakers per call. If Sarvam wins, this needs the
  budget decision in section 9.
- **RM voice samples.** Save a short sample of each RM's voice, so the system knows for certain which lines the RM
  spoke instead of guessing from the words.
- **Re-transcribe old recordings** with the new engine: about 19 hours of audio, about ₹855 once.
- **Fix cut-short recordings.** Two out of three recordings hold only 1–2 seconds of the call. Check the phone model,
  the dialer app and Android's recording settings on the RM's phone. This is the most important item in this phase.
- **Clear the backlog.** Clear the 294 recordings stuck waiting to be processed, and add an alert when recordings
  start piling up.
- **Leave the free AI plan.** Move the review and summaries off the free plan before more RMs join; its daily limits
  allow about 100–140 calls a day.
- **Weekly accuracy report:** the percentage of words right and of speakers right on checked calls.
- **A third engine (optional).** Add ElevenLabs as a third engine to the test.

**Done when:** an engine is chosen with measured accuracy, it is live, old calls are re-transcribed, recordings
contain the full call, and the weekly report is running.

---

### Phase 12 — Fine-tuning: teaching the agent from real calls · To do (groundwork exists)

**Goal:** make the agent handle real CSP calls the way good RMs do, using the real recordings.

**What "fine-tuning" means here.** Most of the improvement is expected to come from three things:
- giving the agent real examples,
- better word lists, and
- clearer instructions.

Retraining an AI model is the last step, and we take it only if the scorecard shows that it beats these simpler
methods.

**Already in place:**
- **Every correction is kept.** For each correction, the system keeps both what it heard and what was really said.
- **Misheard words.** A list of commonly misheard words is learned from corrections and given to the AI.
- **Draft test cases.** Real CSP complaints can be turned into draft scorecard cases, for a person to check.

**To do:**
1. **Learning set.** Collect checked calls, each with the correct issue type and details and a description of how the
   RM solved it.
2. **Real ID formats.** Get the real formats of Eko's IDs (transaction ID, UTR, CSP code), so spoken IDs are caught
   correctly.
3. **Eko's own words.** Add them to the transcription so they are spelt right: AePS, DMT, BBPS, SBY, APY, JBY, slab
   and so on.
4. **Better instructions.** Improve the agent's instructions with real examples of how RMs explain and solve each
   type of problem.
5. **Real calls in the scorecard.** Add checked real calls to the scorecard as test cases.
6. **Decide on model training.** Compare "instructions plus examples" against a retrained model on the scorecard.
7. **Only if training wins:** prepare the data with personal details removed, train the model, and test it.
8. **Keep only improvements.** After every change, run the scorecard, and keep the change only if the scores go up.

**Done when:** the scorecard on real calls meets the targets agreed for the pilot.

---

### Phase 13 — One-RM pilot · To do

**Goal:** prove the agent with one RM before any real phone number is used.

**To do:**
- **Choose the RM.** Choose one RM and agree the success targets with them, for example the share of calls handled
  without the RM and the accuracy of tickets.
- **Run the pilot.** The RM uses the agent in the browser for their real issues, and reviews every call and every
  ticket.
- **Prepare the system.**
  - Set up the other two RMs' phones for uploading, so we have more data.
  - Remove all leftover test calls from the dashboards before the pilot starts.
- **Review.** Review the results every week, fix what the RM flags, and measure again.

**Done when:** the RM and management agree the agent is good enough for real phone calls.

---

### Phase 14 — Real phone calls through Knowlarity · To do

**Goal:** CSPs call a real phone number and Sahayak answers.

**To do:**
1. **Account.** Set up a Knowlarity account, a test phone number and access keys.
2. **Audio connection.** Agree with Knowlarity how the call's audio reaches Sahayak, either as a live audio stream or
   through a standard phone-system link (SIP).
3. **Answering.** When someone calls the Knowlarity number, Sahayak picks up.
4. **Live conversation.** Turn the caller's voice into text as they speak, and play the agent's spoken reply back into
   the call.
5. **Speed.** Make replies fast enough for a phone call, aiming for under 2 seconds.
6. **Phone-line problems.** Handle a caller who stays silent, background noise, dropped calls, and a caller who talks
   over the agent.
7. **Caller recognition.** Recognise the CSP from the calling number, and ask for the CSP ID if the number is unknown.
8. **Transfer.** Transfer the call to the RM's phone whenever the agent should hand over.
9. **Recordings.** Save every call's recording and transcript on the recordings page.
10. **Safe testing.** Test only with Eko test numbers and team phones. A fixed list of allowed numbers will be enforced
    by the system, and real calling will be switched off by default.
11. **Pilot.** Run a pilot with one RM's CSPs calling the number, with the RM reviewing every call.
12. **Cost and quality.** Track the cost of each call (Knowlarity minutes, transcription and AI) and its quality.

---

### Phase 15 — Production hardening and scale · To do

- **Backups.** Automatic daily backups, confirmed to be running, with a tested restore.
- **Locked versions.** Lock every software package to a fixed version, so a new outside release can't break a build.
- **Stronger database.** Move from the current simple database to Postgres, for more users and more data.
- **Data in India.** Keep all data in India, and have a privacy review covering the hiding of personal details, the
  recording consent and how long data is kept.
- **Storage for old recordings.** Move old recordings to cheaper storage after a set period.
- **Network isolation.** Cut the server off from other projects on the shared machine; this is for the server admin.
- **Recording consent.** Only Google's dialer announces that a call is recorded. On other phones the RM must tell the
  CSP. This approach needs to be agreed and written down.
- **Monitoring and alerts.** Watch failed uploads, failed hand-offs, recordings piling up, and the AI and
  transcription limits.

---

## 6. Problems and risks

| Problem | Why it matters | What we will do |
|---|---|---|
| **2 in 3 recordings are cut short on the phone** (294 of 442 hold under 80% of the call, usually 1–2 seconds; about 6.5 hours of conversation lost) | Most "bad transcripts" are really missing audio; no engine can fix that | Investigate the RM's phone, dialer app and Android recording settings (Phase 11) |
| 294 recordings stuck waiting to be processed | Those calls never get reviewed | Find the cause and clear them; add an alert |
| Free AI plan limits (about 100–140 calls a day) | Adding RMs will create a growing backlog | Move to a paid plan (section 9) |
| Only one RM's phone uploads | All data comes from one person's calls | Set up the other two RMs' phones |
| Prachi hand-off not working | Prachi's CRM receives nothing | Secret key from Prachi's team; agree the RM content |
| Recording consent | Most dialers don't tell the CSP the call is recorded | RM announces it; agree and write down the approach |
| Calling sheet downloadable by anyone with the link | Real CSP data is exposed | Sheet owner restricts access |
| Software packages not locked to versions | A new outside release can break a build | Lock versions (Phase 15) |
| Free sign-up credits will run out | Sarvam stops if the credit runs out | Budget decision before switching the live site |

---

## 7. Costs

**Transcription with Sarvam** costs about ₹45 per hour of audio, including telling the speakers apart. That is about
₹1.15 for an average call of 1.5 minutes. The table assumes one RM's real call volume (about 39 calls and 62 minutes
a day) over 22 working days.

| Scale | Audio per month | Sarvam per month |
|---|---|---|
| 1 RM | about 23 hours | about ₹1,030 |
| 3 RMs | about 68 hours | about ₹3,080 |
| 10 RMs | about 228 hours | about ₹10,260 |
| 50 RMs | about 1,140 hours | about ₹51,300 |

| One-time cost | Amount |
|---|---|
| Re-transcribing all recordings so far (about 19 hours) | up to ₹855 |
| The 20-call test | about ₹22 |

**AI processing per recorded call:** about 4,300 tokens (units of AI text), made up of about 2,400 for the call review
and about 2,000 for the summary. This is free today on the Groq free plan, within its daily limits.

**Free allowances:**
- Sarvam's sign-up credit (₹1,000 by most sources) covers about 21 working days for one RM.
- Groq's free transcription allows 8 hours of audio a day. That is enough for about 7 RMs, but the AI review's limit
  is reached first.

**Knowlarity:** to be quoted.

DC calls cost the same per hour as RM calls. Staff (Employee) calls are not transcribed and cost nothing.

---

## 8. Waiting on others

| From | What we need |
|---|---|
| Our reviewer | Corrected transcripts for the 20 test calls |
| Prachi's team | The secret key for sending recordings; what an RM recording should contain |
| Mansi's team | A full test using their 5 test phones |
| Eko product / tech | Real ID formats (transaction ID, UTR, CSP code); SOP documents; access to the ticketing tool |
| Calling sheet owner | Restrict access to the sheet |
| Knowlarity | Account, test number, and how call audio is delivered |
| Server admin | Isolate the server from other projects |

---

## 9. Decisions needed from management

1. **Sarvam budget.** About ₹1,000 per RM per month, plus up to ₹855 once to re-transcribe the recordings so far.
   This is needed if Sarvam wins the test, which current results strongly suggest it will.
2. **A paid AI plan.** The Claude API or a paid Groq plan, before more RMs join. It removes the daily limit, and it
   brings replies down to 1–2 seconds, which real phone calls need.
3. **Knowlarity.** Approval to set up an account and a test number for Phase 14.
4. **Recording consent.** The approach for telling CSPs their calls are recorded.
5. **Pilot RM and targets.** Who runs the one-RM pilot, and what results count as success.

---

## 10. Glossary

| Term | Meaning |
|---|---|
| RM | Relationship Manager: Eko staff who look after a group of CSPs |
| CSP | Customer Service Point: a shopkeeper offering Eko services |
| DC | District Coordinator |
| AePS | Aadhaar-enabled cash withdrawal at the CSP's shop |
| DMT | Domestic money transfer |
| BBPS | Bill payments |
| PMJDY, PMJJBY, PMSBY, APY | Government bank-account, insurance and pension schemes that CSPs enrol customers into (SBY, JBY and APY in speech) |
| Slab | A CSP's monthly achievement level, based on scheme enrolments |
| UTR | The reference number of a bank transfer |
| Transcription | Turning speech into text |
| Speaker separation | Working out which person said each line |
| Scorecard | Our fixed test set that measures the agent's accuracy and speed |
| Word error rate | The share of words a transcript got wrong, compared with a person's correct version |
| Token | The unit AI services count text in; costs and limits are set in tokens |
| Escalation | The agent handing the call to the RM |
