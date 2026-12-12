# Demo run book: one live AI agent call

What the demo shows: the agent (1) records the full conversation, (2) understands and replies in real time,
(3) notes open items during the call, (4) writes and shares call notes with the recording when the call ends.
Test CSPs only (TST codes). `REAL_CSP_CALLS` stays off. Measurements: [BRAIN_AB_TEST.md](BRAIN_AB_TEST.md).

## Where and which brain

**The call console on the laptop, brain = Claude CLI.** 20/20 calls right on use cases A-D, median turn 2.0 s,
worst 4.1 s, no fall-backs. The live site (indev.eko.in/rm-voice-agent) only has Groq and Rules (no Claude CLI on the
server) and Groq's free daily tokens run out (see the A/B): it is a last resort, not a backup to rely on.

Before the demo (30 minutes ahead):

1. Network: a stable connection (phone hotspot if the office Wi-Fi drops packets). Check: `ping -c 10 8.8.8.8` shows
   0% loss. On 12 Dec the laptop lost 20-60% of packets for hours, which made every stage slow.
2. Start the app: `DEV_MODE=1 .venv/bin/uvicorn app.main:app --port 8000`, open http://localhost:8000/call in Chrome.
   Wait one minute after start-up: the fixed phrases are synthesised in the background.
3. Check the Claude CLI works: `claude -p "say ok" --model haiku` answers.
4. One rehearsal call per use case (below). Then hang up and check the notes, the recording and Copy for WhatsApp.
5. Headset with a mic (the laptop speaker's sound otherwise reaches the mic). Allow the microphone in Chrome.
6. Console settings: Brain = Claude CLI · haiku; Caller's language = Hindi; Silence = 0.8 s; Record the call = on;
   Agent speaks replies aloud = on; Hands-free = on.

## The calls

| Use case | Direction · purpose | Test CSP | What the "CSP" says (Hinglish) |
|---|---|---|---|
| **A (main)** wallet withdrawal not reached bank | Inbound · Support | **TST01001** (RM Rahul) | 1. "Madam, maine wallet se withdrawal request daali thi, paisa abhi tak bank mein nahi aaya" 2. "Haan ji, wallet se kat gaya hai" 3. "Subah 11 baje daali thi, 25000 rupaye ki" 4. "Haan sahi hai, ticket bana dijiye" |
| B AePS: customer debited, withdrawal failed | Inbound · Support | TST01002 | 1. "Customer ka AePS se paisa kat gaya lekin cash nahi nikla" 2. "Transaction ID 482913577 hai, 3000 rupaye, aaj subah ka, SBI ka khata hai" 3. "Haan ji, raise kar dijiye" |
| C follow-up on a pending request (backup) | Inbound · Support | TST01003 (has a pending agreement ticket) | 1. "Maine pichle hafte ek request bheji thi, uska kya hua?" 2. "Agreement wala, WhatsApp pe bheja tha" |
| D slab target reminder | Outbound · Slab target reminder | **TST01012** (no slab; needs 1 APY, 3 PMJDY, 4 PMJJBY for Slab-1) | 1. "Haan madam, is hafte 3 PMJDY aur 4 PMJJBY kar dunga, shukravar tak" 2. "APY bhi ek kar dunga, 20 tarikh tak" 3. "Theek hai madam, dhanyavaad" |

What to point at while it runs:
- the greeting says it is Eko's AI assistant and that the call is recorded (● REC on the status bar);
- **What the agent understood**: the use case and the details filling in;
- **Open items**: the ticket (A, B) or the CSP's commitment with its date (D) appearing live;
- the timing line under each reply (silence · STT · brain · voice);
- after Hang up (or when the agent ends the call): **Call notes** with summary, discussed, decided, open items, next
  steps, the recording player, **Copy for WhatsApp**, **Download Word**. The same notes and recording are on
  Ops → the call.

Reset between rehearsals and the real run (closes earlier test tickets so A/B raise a fresh one and C still has its
pending request): run any one call of `python -m evals.brain_speed --variants rules --cases A --runs 1`, or close the
tickets on the Tickets page.

## Latency to expect

Brain 2.0 s median (worst 4.1 s). Caller stops → agent speaks about 3.2-3.7 s on a good network: 0.8 s silence,
0.4-0.9 s speech-to-text, 2 s brain, and the reply's first words ("समझ गई जी।") are ready-made, so they play at once.
On a bad network speech-to-text and the voice each add seconds.

## If something fails mid-demo

| What you see | Do this |
|---|---|
| A reply takes > 6 s, or a turn shows **fell back to Rules** | Keep talking: the rules engine answers that turn and the call continues. If it repeats, hang up and start the call again (the CLI session restarts). |
| Speech-to-text error or nothing heard | Type the line in the box (same effect), or tap the mic again. |
| The agent's voice doesn't play | It falls back to the browser's voice; if silent too, untick "speaks aloud" and read the replies from the screen. |
| Notes say "Writing the notes…" for > 30 s | They appear on Ops → the call when ready; Copy/Download work from there. |
| No recording player | Record the call was off, or the mic was blocked: the transcript and notes are still saved. |
| Claude CLI not working at all (login expired, no network to Anthropic) | Start the call with Brain = Rules: use cases A-D are still recognised (details are weaker in A and C). |
| Laptop network down | The live site with Brain = Groq, only if Groq has tokens left that day (otherwise it answers with rules too). |
| Email the RM says "no email address" / "not set up" | Expected: test RMs have no email and SMTP is not configured. Show Copy for WhatsApp instead. |

## Not in this demo

Real phone calls (Knowlarity): built and rehearsed in the simulator, but no real call is placed until Knowlarity has
answered the questions in [KNOWLARITY_TELEPHONY.md](KNOWLARITY_TELEPHONY.md) and only your number is allowed.
