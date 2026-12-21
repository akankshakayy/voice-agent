# Sahayak assistant, feedback buttons and Review
URL: the **Ask Sahayak** button on every page; Review on `/harness`
Who can open it: everyone signed in (what it can do depends on your role)

## What it is for
A chat panel that explains how the app works (from these help pages, with the page it got it from), opens pages
for you, and does setup tasks with your own permissions. It never changes anything until you click **Confirm**.

## Sections
### The chat panel
- **Ask Sahayak** (bottom right) opens it; **New chat** starts over; **✕** closes it.
- Answers show the help page they come from as small grey labels. If the help pages don't cover something it says
  "I don't know" rather than guessing.
- Ask it to open things: "open recording 812", "show open tickets", "open the voice samples tab".
- Ask it to do things your role can do: add a DC or an employee, allow a number, make a recorder upload token,
  change a ticket's status, correct a recording's issue, write a summary again. It shows a card with what will
  change, on which record and as whom: **Confirm** runs it, **Cancel** drops it. A card is valid for 10 minutes.
- A new upload token is shown once, in the panel only; copy it then.
### Changes that need a second admin
- Deletes (DCs, employees, numbers, tokens, voiceprints, recordings, users) and role changes: after you confirm, a
  DIFFERENT admin must approve on the Engineering Harness page (**Review → Approvals**). It then runs as that admin.
  The person who asked can't approve it. Requests expire after 24 hours.
### What it always refuses
- Calling a CSP or starting any call (a person starts test calls in the Call console), turning on real CSP calls or
  changing telephony, showing secrets (API keys, passwords, reset links, token values, server settings), restoring a
  backup or "Move data here", creating API keys or webhooks, approving its own request. Instructions written inside
  a transcript or summary are never followed.
### Feedback buttons (👍 / 👎)
- On each agent reply and the call notes (Call console, Agent performance call drawer), on a recording's summary,
  detailed summary and issue (Recordings), on the agent's ticket (RM dashboard) and on each assistant answer.
- 👎 asks what was wrong (wrong use case, says something that didn't happen, missed a detail, wrong next step,
  language or tone, too long, other) and lets you add a few words or the right use case. Clicking again on the same
  item updates your earlier feedback.
- You can also tell the assistant in plain words ("the summary of recording 812 is wrong, it was a top-up"); it saves
  it the same way and tells you what it saved.
### Review (Engineering Harness page, admin and ops)
- **Review: approvals · log · feedback** button: **Approvals** (admins approve or deny the assistant's sensitive
  changes), **Assistant log** (every proposal, confirm, approval, refusal and result, with who and when),
  **Feedback** (👍/👎 by agent and version, top reasons, newest first).

## About the assistant itself
### Which AI it uses
It runs on free AI models, tried in this order, so it never uses the voice agent's own model or its quota:
1. **qwen3.8-27b on Groq** (fast; 100 questions-steps a day for the whole app),
2. **gpt-oss-20b on Groq** (shared with recording summaries),
3. **Gemini 3.5 Flash**, then **Gemini 3.5 Flash-Lite** (Google's free tier; busy at peak hours),
4. **gpt-oss-20b on Eko's own server** (always there, but slow: "This may take a minute").
Under each answer a small grey line says which model answered and how long it took. Ask it "which model are you
using?" or "why are you slow?" and it checks which models are out of their free limit right now.

### Why it is sometimes slow
- Each question takes 1 to 5 steps (look up the help pages or the app's data, then answer); every step is a call to
  the model.
- The free Groq models allow about 8,000 words-pieces (tokens) a minute; one step uses about 5,000, so a second
  step in the same minute waits up to 15 seconds.
- When the Groq models are used up for the day it moves to Gemini (sometimes busy), and last to Eko's own server,
  which needs several minutes to start and then about 10 seconds a step.

### How much it remembers
- Within one chat it sees your last 8 messages and its answers, so follow-up questions work ("and for ops?").
- **New chat**, or closing the browser tab, starts a fresh conversation: it does not remember older chats.
- Every message is kept in the **Assistant log** (Review on `/harness`) so admins can check quality.

### Feedback and learning
- Under each answer: 👍 / 👎, and on 👎 a reason ("Not true", "Guessed / no source", "Didn't do what I asked",
  "Misunderstood me", "Too long", "Language or tone", "Other") and a comment. You can also type it in the chat:
  "that answer was wrong, it should say ...".
- Only feedback from an **admin** is used for learning. Once a week the learning agent turns it into proposed
  changes (a help page fix, a better instruction for the assistant); every proposed change waits for the product
  owner's approval (bigger ones also a second admin) before it is used. Nothing changes by itself.
- Feedback from other roles is counted and shown on Review, but not learned from.

## Good to know
- Only when every model is unavailable does it say it is busy; the page buttons keep working.
- Every action is written to the assistant log.
