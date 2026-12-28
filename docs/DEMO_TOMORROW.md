# Live call: one-page checklist (28 Dec 2026)

**Use this order: Plan A WhatsApp cable. Plan B phone on loudspeaker. Twilio only if the account is already upgraded.**
Test CSPs only. Call only your own second phone or a colleague who has agreed. Never a real CSP.

**The agent handles five use cases only** (`app/cards/demo.json`); anything else is noted and the RM calls back.

| Show | Direction | Purpose in the console | The other person says |
|---|---|---|---|
| Documents | Outbound | Pending document reminder | "नहीं, अभी नहीं किया", or "link नहीं खुल रहा" |
| Slab, enrolments left | Outbound | Slab reminder: enrolments left | "हो जाएगा", or "customer नहीं आ रहे" |
| Slab, simple | Outbound | Slab reminder: simple, no counts | "हाँ, 31 तारीख तक", or "मेरे सारे target पूरे हैं" |
| Password locked | Inbound | Support | "मेरा login password lock हो गया है" |
| Device mapping | Inbound | Support | "नया fingerprint device map करवाना है" |

## 1. Before the call (start 45 minutes early)

| # | Do this | You should see |
|---|---|---|
| 1 | **Do not use the Wi-Fi of 27 Dec** (up to 37% of packets lost to the router itself). Use a phone hotspot by USB cable, or a LAN cable. Turn Wi-Fi off. | `ping -c 20 8.8.8.8`: 0% loss, average under 100 ms |
| 2 | **Unmute the laptop's microphone** (Settings > Sound > Input). It was muted on 27 Dec; Plan B cannot work without it. | the check in step 4 says "microphone is on" |
| 2b | Plug in the charger. Close other heavy apps (VS Code's Java and Gradle too). Plug in earphones. | |
| 3 | `cd ~/eko-rm-voice-agent && git switch demo-call` | |
| 4 | `scripts/demo_start.sh check` | every line **OK**, then "Ready." |
| 5 | `scripts/demo_start.sh run` (leave the window open) | "Open http://localhost:8000/call" |
| 6 | In **Firefox** open http://localhost:8000/call. Line = **Live: this computer's mic and speaker**, brain = **Claude CLI**, CSP = **TST01004**. Do one practice call yourself. | the words you say appear on the page; "first sound" is under 1.5 s |

## 2. Plan A: WhatsApp call from the laptop

1. `scripts/whatsapp_cable.sh up`, then `scripts/whatsapp_cable.sh test`: two lines **OK**.
2. In Firefox open web.whatsapp.com, open the chat of the person you will call. **No call button at the top of the chat? Go to Plan B.**
3. In a spare terminal: `scripts/whatsapp_cable.sh watch` (leave it running: it connects the sound of every call by itself).
   **Open the console in Brave, WhatsApp in Firefox, side by side.** In one Firefox window, going to the console hides WhatsApp's tab; five calls on
   28 Dec dropped around that moment ("Reconnecting"). The cause is not proven; if it still drops, use Plan B.
4. In the console choose Line = **Live: WhatsApp call (virtual cable)**, language = **Hindi**, direction and purpose from the table above,
   brain = Claude CLI, RM first, then CSP = TST01004. Do not start yet.
5. Call from WhatsApp Web. Microphone = **Eko-agent-mic**, speaker = **Eko-caller-ear** (never Eko-agent-voice: the agent then hears nothing).
   When they answer, wait 3 seconds and press **Start call** in the console. The agent greets first. You hear both sides in your
   earphones; nothing you say goes into the call. Do not play anything else in Firefox during the call: the agent would hear it.
6. After the call: hang up in WhatsApp, then `scripts/whatsapp_cable.sh down`.

## 3. Plan B: phone on loudspeaker

1. Earphones **unplugged**. `scripts/plan_b.sh up` (microphone on, the agent's own voice removed from it), then reload the call page.
2. Call from your phone (WhatsApp or normal), loudspeaker on, phone next to the laptop.
3. Afterwards `scripts/plan_b.sh down`: the sound settings go back to how they were.

Console: Line = **Live: this computer's mic and speaker**, then **Start call**. Quiet room; laptop volume about 60%.
The agent recognises its own voice in the microphone and ignores it. To interrupt it here, say a few words (a short sound will not stop it).

## 4. Is the agent hearing correctly?

- The level bar moves when the caller speaks. No movement: the sound is not reaching the agent (run `route` again).
- The caller's words appear on the page. Wrong words: ask them to speak closer to the phone.
- "Listening" beside "हाँ जी" is right: the agent does not stop for it.

## 5. If something fails during the call

| What happens | Do this |
|---|---|
| The agent is silent for more than 6 s | Type the caller's words in the text box: it answers from there |
| It does not hear the caller | `scripts/whatsapp_cable.sh route`; still nothing: type the words |
| The voice turns robotic | The network is slow and the laptop's own voice took over. Carry on |
| The caller hears nothing | `route` again; else hang up and use Plan B |
| "Brain failed → Rules" on a line | One answer used the simple rules. Carry on; twice in a row: end the call and start again |
| The agent says something wrong | Press **Hang up**, tell the person yourself. The call and transcript are saved |
| Everything stops | Ctrl-C, `scripts/demo_start.sh run`, reload the page, start a new call |

Good first call: password locked. *"मेरा login password lock हो गया है"* → "main ID" → "हाँ सही है" → "नहीं, धन्यवाद". Then try "आप robot हो क्या?",
"मेरा OTP है…", and a question outside the five ("मेरा commission कब आएगा?").

---

# Twilio: exact steps (only you can do 1 to 5)

Possible in a few hours **only after a card upgrade**: a trial account removes `<Stream>`, the part that carries live audio
([Twilio trial limits](https://www.twilio.com/docs/usage/trials/try-out-voice)), so there is no free test first.
Our side is written and unit-tested, but **has never been connected to Twilio**. Do not make it the plan for the meeting
unless a practice call has worked.

1. Sign up at twilio.com, verify your email and phone. **Upgrade** with a card (Twilio shows the minimum top-up).
2. Buy one **US number with Voice**. Calls to India must come from a non-Indian number
   ([India rules](https://www.twilio.com/en-us/guidelines/in/voice)); to an Indian mobile it costs about
   [$0.05 a minute](https://www.twilio.com/en-us/voice/pricing/in) plus $0.0044 for the audio stream.
3. Console → Voice → Settings → **Geo permissions** → tick **India**. Without it the call fails with
   [error 21215](https://www.twilio.com/docs/api/errors/21215).
4. Add to `.env` (never share these; the allowed number is the phone you will ring, with that person's agreement):
   ```
   TWILIO_ACCOUNT_SID=AC...
   TWILIO_AUTH_TOKEN=...
   TWILIO_NUMBER=+1...
   TWILIO_STREAM_KEY=<output of: openssl rand -hex 16>
   TELEPHONY_ALLOWED_CALLERS=<10-digit number>
   TWILIO_OUTBOUND=1
   ```
5. The tunnel program is not on the laptop (about 40 MB, one file, inside the project):
   `mkdir -p data/bin && curl -L -o data/bin/cloudflared https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 && chmod +x data/bin/cloudflared`
6. `scripts/twilio_tunnel.sh`: copy the `TELEPHONY_PUBLIC_WSS=...` line it prints into `.env`. It changes every time. Leave it running.
7. In a second window: `.venv/bin/python -m app.twilio_line check`, until it says "Everything is set".
8. `.venv/bin/python -m app.twilio_line call --to <10-digit number> --csp TST01004`. The phone rings from the US number.
9. Afterwards remove `TWILIO_OUTBOUND=1` and stop the tunnel (Ctrl-C). Problems: `data/logs/twilio_app.log`.

Only `/telephony/...` is reachable through the tunnel, only allowed numbers can be dialled, and only as a test CSP.
Knowlarity's code is unchanged.
