# Recordings

URL: /recordings
Who can open it: admin, ops, rm

## What it is for

Real phone calls recorded on the RMs', DCs' and employees' phones (uploaded by the recorder app) and calls added by
hand. Each recording is transcribed, the speakers are told apart, and the AI writes a summary, the issue type and the
details. Here you listen, read, check and correct them. Corrections are kept next to the AI's version and are used to
measure and improve the AI. The page refreshes by itself (every 8 s while something is being processed, else 30 s).

## Sections

### Summary numbers
Tiles for the tab you are on: **Recordings** (with total call time), **Processed**, **Waiting**, **Failed**,
**Too short** (under 5 s of audio, not processed), **CSP calls** (of the processed ones), **To check**
(transcripts nobody checked yet).

### Add recordings
Shown to admin and ops only (`POST /api/recordings/upload`, admin and ops). For calls you have as files, for
example shared on WhatsApp. They are processed like phone uploads; each file's own date is used as the call time.
- **Recordings**: one or more audio files (m4a, mp3, aac, amr, 3gp, ogg, opus, wav, flac, mp4, webm…).
- **RM who made the calls**: an RM, or "No RM (not an RM call)".
- **Direction**: "Not sure", "RM called CSP", "CSP called RM".
- **CSP's phone (optional)**: only if all the files are with one CSP.
- **Upload**: shows ✓ "added", ✓ "was already here" (duplicate) or ✗ with the reason, per file.

### Recorded calls
- Tabs: **RM Calls**, **DC Calls**, **Employee Calls**, each with its count. Switching tab clears the filters.
- Filters (see "Filters and links").
- **▸ View all recordings (N)** opens the table; it starts closed so the metrics are seen first. It opens by itself
  when you search or pick a status.
- Table: **#** (recording number), **Call time** (and Incoming/Outgoing), **RM** / **DC** / **Employee**, **CSP**,
  **Length**, **Issue** (with the start of the one-line summary), **Status** (Waiting, Processed, Failed, Too short,
  Retrying, "✓ Checked"), **From** ("Phone app" or "Added by hand"). Click a row to open it.

### Recording drawer
Opens on the right; the address gets `#<recording number>`.
- Header: CSP (or number), recording number, time, RM/employee, length. **Next call to check →** jumps to the next
  unchecked call (least sure first). **Close** asks before closing if you have unsaved corrections.
- An audio player. Clicking a time in the transcript plays from there; the playing line is highlighted.
- Badges: status, issue type, outcome (Solved on the call, Follow-up promised, Escalated, No issue, Outcome
  unclear), CSP mood (happy, calm, frustrated, angry), "Not a CSP work call".
- Notes for Waiting ("Being transcribed and summarised…" or "Last try failed… Trying again soon."), Too short
  ("Nothing was deleted") and Failed (the error).
- Downloads: **⬇ Word document (summary + transcript)**, **⬇ Transcript (.txt)**, **⬇ Summary (.md)**.
- **Detailed summary** (or **Summary**) with **✎ Correct summary**. If someone corrected it: "Corrected by … ·
  Show the AI's version". If the transcript was corrected after the summary was written, a note offers
  "Update the summaries, issue and details from the corrected transcript".
- **How the RM handled it**.
- **Issue and details** (CSP work calls only) with **✓ Issue is right** and **✎ Correct issue**.
- Facts: Issue type, each detail, Issue type confidence, Language, Other number, Added, Processed, Time taken,
  Transcribed by, Call stats (words, voices, whether RM and CSP were found, LLM tokens, cost in ₹).
- **Transcript** with **✓ Transcript is correct** and **✎ Correct transcript**. Personal numbers (Aadhaar, phone,
  OTP…) are hidden. The orange line is where the CSP explains the problem. Speakers are shown as Speaker 1, 2…,
  with RM/CSP on RM–CSP calls.
- The page shows **Process again** and **Write summary again** to admin and ops; an RM can ask the Sahayak assistant to
  do either for their OWN recordings (the server allows it for the recording's own RM). Admin only: **Delete recording**.

### Call metrics
For the processed calls in the tab, RM/employee and dates chosen: **Calls measured**, **Cost per call**, **Words per
call**, **Both voices found**, **RM and CSP both found**; bars for "Voices separated from the sound" and "Who the
AI found on the call"; "What the calls talk about"; **Words that matter** cards (Most used words, Most repeated
phrases, Said 3+ times in one call, RM's top words, CSP's top words): click a card to see its list, **Hide** to
close. Admin and ops also see how many old recordings are still being redone with Sarvam. Costs are estimates.

### What corrections teach
Built from the calls people checked or corrected: **Transcripts checked**, **Words heard right**, **Issue type
right**, **Details right**; speech-to-text accuracy by setup and by week; **Words speech-to-text keeps
mishearing** (Heard, Really said, Times, Calls, Given to the AI). A pair goes into the AI's prompts once enough
different people fixed it on enough calls. Admin and ops can **Block** a wrong pair or **Allow** it back
(`POST /api/recordings/misheard/block`). If nothing is checked yet: **Show the N calls to check**.

## How to ...

### Add recordings by hand
1. In **Add recordings** (admin or ops), choose the files under **Recordings**.
2. Pick **RM who made the calls** and **Direction**; add **CSP's phone (optional)** if all files are one CSP.
3. Click **Upload** and read the ✓/✗ line per file. New recordings appear as Waiting, then Processed.

### Correct a summary
1. Open the recording and click **✎ Correct summary**.
2. Edit **One-line summary (shown in the list of calls)** and, if shown, **Detailed summary**.
3. Click **Save corrections** (or **Cancel**). Your version is shown and downloaded from now on; the AI's is kept.

### Correct the transcript
1. Open the recording and click **✎ Correct transcript**.
2. Play a line with its time, fix the words, the speaker ("Who spoke": RM, CSP, Other, Not sure) or the voice.
   ✕ removes a line nobody said (↺ keeps it again).
3. Click **Save corrections**. Saving marks the whole transcript as checked.
4. To bring the summary, issue and details in line with the corrected text, use the note's
   "Update the summaries, issue and details…" link or **Process again** (staff). The audio is not transcribed again.

### Correct the issue type and details
1. Open a processed CSP call and click **✎ Correct issue**.
2. Pick the **Issue type** (or "No issue / unknown"); fill or clear each detail (leave empty if it wasn't said).
3. Click **Save corrections**. If the AI was right, click **✓ Issue is right** instead.

### Work through the calls to check
1. Set the status filter to **To check: least sure first** (or click **Show the N calls to check**).
2. Open the first call, check it, press ✓ or correct it, then **Next call to check →**.

### Re-summarise or reprocess a recording
1. Open it. Click **Write summary again** (rewrites the summary only) or **Process again** (works out issue,
   details and summaries again). Both are admin/ops buttons; a confirm box warns if hand corrections will be replaced
   (they stay on record).

### Delete a recording (admin)
1. Open it, click **Delete recording**, confirm. The recording and its transcript are deleted for good.

## Filters and links
- Status: All statuses, **To check: least sure first**, Processed, Waiting, Failed, Too short (under 5 s of audio).
- Issue type (RM Calls tab only): All issue types, each issue type, "No issue / unknown".
- **All RMs** (RM Calls tab) and **All employees** (Employee Calls tab): admin and ops only.
- From date / To date.
- Search: a recording number (`#123` or `123`), CSP name or code, other number, summary, file name, RM name.
- Link to one recording: `/recordings#<recording number>` opens it directly.
- Links: `recordings?rec=812` opens recording 812 (like `#812`); `?mode=rm|dc|employee` picks the tab; `?q=...` fills
  the search box. The Sahayak assistant uses these when you ask it to open something.

## Good to know
- An RM sees only their own recordings and can open, check and correct only those (transcript, summary, issue);
  for another RM's recording the server answers "Recording not found".
- The RM's tab, the RM filter and the employee filter, Add recordings, Process again, Write summary again and Block/
  Allow are for admin and ops. Delete is admin only.
- Corrections never overwrite the AI's version: both are kept, which is how accuracy is measured.
- "Too short" recordings (under 5 s of audio) are kept but not transcribed or summarised.
- Files over the size limit are refused per file.
- Only admins load the employee list; ops and RM accounts open the page normally (fixed 18 Dec 2026: before, they
  got "Error loading page").
