# Performance Trends

URL: /metrics-trends
Who can open it: admin, ops

## What it is for

Compares the voice agent's numbers for a period with the period before (or with a baseline), so you can see what is
getting better or worse: call handling, speech recognition, intent understanding, latency and cost, and how much RMs
corrected. It only reads data.

## Sections

### Controls
- **Period**: 24 hours, 7 days (default), 30 days.
- **Compare To**: "Previous period" (default) or "Baseline".
- **RM**: "All RMs" or one RM.
- **↻ Refresh**: loads the numbers again. Changing any control also reloads. The time of the last update is shown.

### Summary banner
"✓ All metrics stable", or "✓ N metrics improving" and/or "⚠ N metrics degrading" with their names.

### 📞 Call Handling Performance
Cards: **Total Calls** (in/out), **Avg Duration** (and median), **Self-Resolved** (no ticket needed), **Ticket
Rate**, **Escalation Rate**, **Not Understood**. Cards with a comparison show an arrow, the change and the % change.

### 🎤 Speech Recognition Quality
**STT Confidence** (and % below threshold), **Audio Samples** (turns analysed).

### 📝 Transcription Accuracy
**Transcription Accuracy**: the share of turns with high-confidence speech-to-text (based on the confidence
threshold, not on people's corrections), and the number of low-confidence turns.

### 🧠 Intent Understanding
**Intent Accuracy** (against the categories RMs confirmed), **Intent Confidence**.

### ⚡ Latency & Efficiency
**Latency P50**, **Latency P95** (ms), **Cost per Call** (₹, and the total).

### ✏️ RM Feedback & Corrections
**Acceptance Rate** (tickets RMs saved without changes), **Correction Delta** (average text changed), **Slot
Completeness** (required details filled).

### 📊 Key Changes & Drivers
Short notes when escalations, "not understood", tickets or call duration went up or down, for example
"⚠️ Escalations increasing". "No significant changes detected" when there are none. Click a note for
"Contributing Factors" and "What to Monitor".

### Metric details
Click any card ("Click for details →") for its current value, the change from the previous period (Improved or
Degraded, absolute and % change), "What This Means", contributing factors and related metrics. **✕** closes it.

## How to ...

### Check whether the agent got better this week
1. Set **Period** to 7 days and **Compare To** to "Previous period".
2. Read the summary banner, then the arrows on each card.
3. Click a card that moved to see what it means.

### Look at one RM's CSPs only
1. Choose the RM in **RM**. The cards reload for that RM's calls.

## Filters and links
- Period, Compare To and RM are set on the page; the page reads no URL parameters.

## Good to know
- Only comparisons the server sends are shown; several cards (for example Self-Resolved, Audio Samples, the latency
  and cost cards) have no arrow.
- The factors listed under "Key Changes & Drivers" are fixed suggestions for each kind of change, not measured causes.
- Intent and acceptance numbers depend on RMs confirming or correcting tickets on the RM dashboard.
- For per-call detail, use Agent & model performance (/ops).
