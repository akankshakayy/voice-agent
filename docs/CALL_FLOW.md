# Live call: turn-taking, call flow, edge cases

Built 27 Dec 2026 on branch `demo-call`. Use cases: [RESPONSE_PLAYBOOK.md](RESPONSE_PLAYBOOK.md). Test results:
[DEMO_TEST_REPORT.md](DEMO_TEST_REPORT.md). Call-day steps: [DEMO_TOMORROW.md](DEMO_TOMORROW.md).

One engine (`app/voice.py`) serves every line: the console's microphone, the WhatsApp cable (`app/voice_lines.py`) and
Twilio (`app/twilio_line.py`). Knowlarity's code (`app/telephony.py`) is unchanged and does not use it yet.

## Turn-taking

| Situation | What the agent does |
|---|---|
| The sentence is finished | Answers after 0.65 s of quiet |
| Unfinished ("मतलब…", "वो क्या है…", "मेरा…") | Waits up to 1.9 s |
| Digits being read out | Waits 1.3 s between groups |
| "हाँ / हम्म / जी" while it speaks | Goes on speaking |
| The caller really talks over it | Gets quieter at 0.2 s, silent at 0.45 s, then listens |
| "एक मिनट, देखकर बताता हूँ" | Waits 30 s |
| 5 s of silence | "क्या आप मुझे सुन पा रहे हैं?", twice, then a polite goodbye and a callback for the RM |
| The answer takes long | A short "जी।" at once; after 3.5 s "एक सेकंड जी, मैं देख रही हूँ।" |

Rules for words are in `app/turntaking.py`; speech is detected by Silero (0.6 MB, on the laptop).
If a service is slow, a second one is tried alongside: Sarvam then Groq for hearing (after 0.8 s); Edge, Edge again (1.8 s),
Sarvam (3.5 s), then the laptop's own robotic voice (5 s) for speaking.

## Call flow (`app/callflow.py`)

Greeting (Eko's AI assistant, the call may be recorded) → is this the right person → the request → numbers, amounts and
dates read back → ticket, note or RM → "क्या मैं आपकी और कुछ मदद कर सकती हूँ जी?" → what happens next → goodbye.

- One problem gets one ticket per call. More questions about it are added to that ticket; the third time the agent closes
  politely and the RM sees "Call back soon".
- With two problems at once, the caller chooses which goes first and the other is offered afterwards.

## Edge cases

Answered by fixed rules before the AI model sees the words: OTP, PIN, password, Aadhaar and account numbers (refused, digits
removed before anything is stored), "are you a robot?", busy, wrong person, anger, asking for the RM, voicemail.
A question outside the use cases gets one clarifying question, then "the team will check", a ticket and a line in
`data/off_tree_queue.jsonl`. A dropped call becomes a callback for the RM.
