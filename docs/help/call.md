# Call console

URL: /call
Who can open it: admin, ops

## What it is for

A test bench for the voice agent. You play the CSP: pick a caller, start a call, and speak or type what the CSP says.
The agent answers (aloud if you want), and the right-hand panel shows what it understood. When the call ends the
app writes call notes you can copy, download or email. Nothing here phones a real person; it all runs in the browser.

## Sections

### Call setup
The left panel. Settings are locked while a call is running.
- **Direction**: "Inbound (CSP calls agent)" or "Outbound (agent calls CSP)".
- **RM**: "All RMs" or one RM. Changing it clears the picked caller and reloads the caller list for that RM.
- **Caller / CSP: search by code or name**: type a CSP code or name; the list below filters as you type.
  The list has three parts:
  - **Test CSPs · can call**: made-up CSPs (codes start with TST). These are the ones you can call.
  - **Unknown number**: the agent does not know the caller and asks for the CSP code.
  - **Real CSPs · view only**: CSPs from Eko's real sheets. Their buttons are greyed out ("Real CSP: view only
    while calls to real CSPs are off").
  After you pick, the line under the list reads "Calling: <name · code>".
- **Purpose**: "Support" for inbound. For outbound also "Ticket follow-up", "Activation check-in",
  "Slab target reminder" and "Pending document reminder".
- **Brain**: the AI that runs the agent for this call (for example Groq, Claude CLI, Rules). Brains that cannot run
  on this server are listed greyed out with the reason. Your choice is remembered in this browser.
- **Caller's language**: "Caller chooses (agent asks: Hindi or English?)", "Hindi" or "English".
- **Silence before the agent answers**: 0.6 s (fastest), 0.8 s (default), 1.0 s, 1.2 s (old setting). How long you
  must be quiet before your speech is sent.
- **Agent speaks replies aloud** (on by default).
- **Record the call (both sides)** (on by default): records your mic and the agent's voice into one file, uploaded
  when the call ends.
- **Hands-free (listens again after the agent speaks)** (on by default).
- **Start call**: starts the call (enabled once a caller is picked). Calls `POST /api/calls`, admin and ops.
- **Hang up**: ends the call as if the CSP hung up.
- Under the buttons: which brains can run here, which cannot and why, and which mic is used ("Groq Whisper (any
  browser)" or "browser speech recognition (Chrome / Edge)").

### Conversation
The middle panel.
- The status line: "No active call", or "Live call #<id>" with the direction, the brain, "● REC" when recording, and
  a timer. After the call: "Call ended", the outcome and the duration.
- The transcript: your lines and the agent's lines. Each agent line names the brain and model that wrote it. If the
  brain failed it shows "<brain> failed → Rules" and the reason. Each turn also shows a timing line
  (silence, STT, brain, voice = total "from caller stopping to agent speaking"); totals over 3 s are highlighted.
  The status line keeps the median and worst turn time.
- **Mic button** (tap to speak, tap again to stop). It listens until you are quiet for the chosen silence time.
- **Type what the CSP says and press Enter** box and **Send**.
- Sample phrase buttons: **DMT failed**, **AePS issue**, **Wallet top-up**, **Ticket status**, **Ask for RM**,
  **Switch to English**. Each sends a ready-made CSP sentence.

### What the agent understood
The right panel, updated after every turn:
- **Caller** (name, code, shop and RM, or "Unidentified").
- **Intent** (the issue type) with a confidence bar.
- **Details collected** (amounts, IDs and other details the agent has captured).
- **Open items** (what is pending, who owns it, when).
- **Signals**: turns, times not understood, sentiment, language.
- **Outcome**: "In progress" during the call; after it, one of Ticket raised, Escalated to RM, Not understood,
  Solved by agent, Dropped, No issue. If a ticket was raised, its number and status.

### Call notes
Appears in the right panel when the call ends ("Writing the notes…" until ready):
- A summary, then **Discussed**, **Decided**, **Open items**, **Next steps**.
- **Recording**: a player for the two-sided recording, if the call was recorded.
- **Copy for WhatsApp**: copies the notes as text.
- **Download Word**: the notes as a Word file.
- **Email the RM**: emails the notes to the RM (admin and ops). A short message says whether it was sent.
- A line saying which brain wrote the notes and how long it took, or "LLM failed, built from the call record".

## How to ...

### Run a test call
1. In **Call setup**, choose **Direction** and, if you like, an **RM**.
2. Search in **Caller / CSP** and click a test CSP (or **Unknown number**).
3. Choose **Purpose**, **Brain** and **Caller's language**.
4. Click **Start call**. Allow the microphone if the browser asks.
5. Speak after the agent finishes, or type in the box and press Enter, or click a sample phrase button.
6. Watch **What the agent understood** on the right.
7. Click **Hang up** when done (the agent may also end the call itself).

### Get the call notes to the RM
1. End the call and wait for **Call notes** to appear.
2. Click **Copy for WhatsApp** and paste, or **Download Word**, or **Email the RM**.

### Compare two brains
1. Run a call with one **Brain**, note the timing line and the answers.
2. Start a new call with the other **Brain** and the same sentences (the sample phrase buttons help).

## Filters and links
- The page reads no URL parameters.

## Good to know
- Real CSPs are never called while REAL_CSP_CALLS is off: they are view only in the picker and the server refuses to
  start a call with one ("Real CSPs can't be called while Sahayak is being tested. Pick a test CSP instead.").
  REAL_CSP_CALLS is a server setting; it cannot be changed from the app.
- Closing or reloading the tab during a call hangs it up.
- If the server's AI voice fails, the browser's own voice is used. Without server speech-to-text the mic needs
  Chrome or Edge; you can always type.
- An RM cannot open this page; RMs see the results (tickets, escalations) on the RM dashboard.
