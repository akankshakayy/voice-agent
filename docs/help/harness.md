# Engineering harness

URL: /harness
Who can open it: admin, ops

## What it is for

An engineering view of one voice-agent call at a time: every turn's trace (what the model heard, the context it was
given, what it decided, tokens and latency), with tools to review risky actions and to redact pieces of context.
It is for checking why the agent behaved as it did. The page has no top menu bar; open it by its address.
(The test results, targets and release gate of the agentic harness live in `harness/` files on the server, not on
this page.)

## Sections

### Header
- **Call ID**: a list of recent calls ("<number> · <CSP name> (<time>)"), newest first; the newest is opened.
- **↻ Refresh**: reloads the traces of the selected call.
- A status text: how many calls / traces were loaded, or the error.

### Worker Execution Trace
The left pane: one item per turn ("Turn N"), with latency in ms, what was heard, the intent decided, its confidence
and the engine (rules, model or guard). Click one to see its details on the right.
- Above the list, a token bar and counts split into **System**, **Context**, **History** and **Output** tokens for
  the whole call.

### Evaluator · Trace Details
The right pane, for the selected turn:
- **Decision Metadata**: engine, model, latency, tokens in/out, error. Turns that created a ticket or escalated
  are marked "REQUIRES APPROVAL (Phase 3)".
- **Token Tier Breakdown** with hints when history is over 50% or context over 40% of the tokens.
- **Input Context**: heard, CSP, RM, past tickets, history turns.
- **Decision Output**: intent, confidence, understood, language.
- **Extracted Slots**, **System Prompt (tier structure)** (first 400 characters), **Messages** (last two),
  **Raw LLM Output**.
- **⚠️ Approval Required (Phase 3)** with **Show Approval Modal** (only for create-ticket or escalate turns).
- **🔐 Context Chips (Phase 4)**: the pieces of context given to the model, grouped as CSP Data, Past Tickets,
  Extracted Slots and Messages. Each chip has a **✕** to wipe it.

### Approval modal
"Action Requires Approval ⚠️": the action, call, trace and proposed decision, with **Approve** and **Deny**
(`/api/approvals/...`, admin and ops). It finds the pending approval request for that turn or creates one.
This reviews a past decision; it does not change the call.

### Wipe Context Chip modal
"Wipe Context Chip 🔐": chip type, current value and **Reason (required)**. **Wipe Chip** is enabled only after a
reason is typed; **Cancel** closes. Wiping marks the chip as redacted, records who did it and why, and cannot be
undone (`POST /api/traces/{id}/wipe`, admin and ops).

### Debug Assistant
A chat box under the panes ("Ask about metrics, transcription, latency...") with **Ask**. It sends the question and
the selected call's traces to `POST /api/calls/{id}/analyze` (admin and ops) and shows the answer.
Errors from Ask: it used to call an analyze route that needs an Anthropic API key, which the server does not have, so
it returned an error; the Sahayak assistant now answers it instead, reading the call and its traces with your own
permissions. If it still errors, the assistant may be busy (Groq's free limit): try again in a few minutes.

### Footer
The call number and token usage as a % of a 200k limit.

## How to ...

### See why the agent decided something on a call
1. Pick the call in **Call ID**.
2. Click the turn in **Worker Execution Trace**.
3. Read **Input Context**, **Decision Output** and **Raw LLM Output** on the right.

### Redact a piece of context from a trace
1. Select the turn, find the chip under **Context Chips**, click its **✕**.
2. Type a **Reason (required)** and click **Wipe Chip**. This cannot be undone.

### Review a ticket or escalation decision
1. Select a turn marked "REQUIRES APPROVAL".
2. Click **Show Approval Modal**, read the proposed decision, click **Approve** or **Deny**.

## Filters and links
- The call is picked in **Call ID**. `harness?tab=approvals|log|feedback` opens the Review panel on that tab.

## Good to know
- Calls made before tracing started have no traces, so the panes stay empty.
- The Debug Assistant ("Ask about this call") is answered by the Sahayak assistant, which reads the call and its
  traces with your own permissions (it used to need an Anthropic API key the server does not have).
- The "📊 Drift Detection" button is hidden and never shown by the page.
- Approve and Deny record the reviewer as "harness-ops", not your own name.
