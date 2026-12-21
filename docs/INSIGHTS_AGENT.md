# Insights agent: the weekly report

Every Monday morning the insights agent writes a **draft** report on the last full week (Monday 00:00 to Monday
00:00, India time) for the product owner and their manager. The product owner reads it on **/insights**, approves
it, and only then can it be sent to the manager.

- Code: `app/insights.py` (figures, checks, draft / approve / send, the Monday job), `app/insights_api.py` (routes),
  `static/insights.html` (the page).
- Instructions: `harness/skills/insights_agent.md`. The agent reads `skill_version` at start and stores it with every
  report; the "Writing rules" section goes into the model's prompt when a model writes the summary.
- Registry: `harness/agents.json` → `insights_agent`. Its version is a hash of the two code files and the skill file.
- Tests: `evals/insights_test/` (frozen synthetic weeks) and `tests/test_insights.py` (unit tests).

## What the report says

All numbers are totals. "Now" means when the report was built.

| Section | Figures |
|---|---|
| Calls to the voice agent | real calls (and the week before, and the change), test calls (console, simulator), real calls in, ended, by outcome (ticket raised, solved by the agent, handed to an RM, not understood), the shares handed over and not understood |
| Tickets | created (and the week before, and the change), closed, still open at the end of the week, created and escalated, created this week and past their due time |
| Top issues | the 5 most common ticket issue types (the RM's category if set, else the agent's), the 5 most common use cases in processed RM call recordings |
| Recordings pipeline | uploaded (and the week before, and the change), status now of this week's uploads (processed, failed, too short, still waiting), failed and too-short shares, failed share the week before, median minutes from upload to processed, pipeline guardian incidents opened and their kinds (if the guardian's table exists) |
| Agent quality | thumbs up and down per agent this week, thumbs down the week before (if the feedback table exists); the latest release-gate measures per agent and test set from `harness/releases.jsonl`, and the value before the week when there is one |
| What changed | release-gate runs and blocks in the week; releases deployed in the week (`harness/deploys.jsonl`, plus `harness/deployed.json`); for each: how many agents changed, and its effect: recordings uploaded, failed and failed share, and thumbs down, over the same number of days before and after it (up to 7, never past the week's end) |

On top is a short summary (4–8 sentences) of the same figures.

## How every number stays right

1. **Code computes every figure.** Each one is stored with its source: the SQL and its arguments, a figure it is
   derived from (a share or a change), or the harness file and the row it was read from.
2. **The checker runs every source again** right after the report is built (`recheck`). Any mismatch is stored in
   the report's checks and blocks approval.
3. **Every number in the report body must be one of the figures** (`numbers_not_in_figures`). The title line (the
   week's dates) is the only exception.
4. **The summary.** By default it is template sentences built from the figures (no model). With `INSIGHTS_WRITER`
   set, a free model writes it, and it never writes a number itself: it writes placeholders such as
   `{rec_uploaded}` and code fills in the values. A sentence is dropped when it has a digit of its own, an unknown
   placeholder, a trend word (up, down, rose, fell, more, fewer, ...) without a figure, a change figure that goes
   the other way from its words, or anything the personal-data scan finds. With fewer than 2 sentences left, the
   next model is tried, then the template.

Models (`INSIGHTS_WRITER`): unset or `template` = no model; `chain` = `groq:qwen/qwen3.8-27b` →
`gemini:gemini-2.5-flash` → `ollama:gpt-oss:20b`; or an explicit list in that form. Groq uses
`INSIGHTS_GROQ_API_KEY` if set, else `GROQ_API_KEY` (one request a week; not the voice agent's model). Ollama uses
`OLLAMA_URL`. Never the Claude CLI; no paid API.

## Personal data

- **Totals only**: no per-RM or per-CSP rows, no call text.
- **Issue types are named only if they are in the taxonomy.** A category typed by hand (which could hold a name) is
  counted as "other". Agent, measure, incident-kind and release names are printed only if they look like
  identifiers.
- **A code scan** (`Scanner`) of the finished text looks for: phone-like strings and long digit runs; every CSP's
  name, shop name, code and phone in the database; and any 6-word run of call text (turns, call, ticket and
  recording summaries, transcripts, ticket details, feedback comments) from the two weeks covered. A hit blocks
  approval, and the scan runs again before sending.
- The draft notice to the product owner is a link only, with no figures.

## Approval: draft → approved → sent

| Action | Who | Refused when |
|---|---|---|
| Build or rebuild a week's draft (`POST /api/insights/reports/generate`, the Monday job) | the product owner; the schedule | the week has not ended; that week's report is already approved or sent |
| Read (`GET /api/insights/reports`, `GET /api/insights/reports/{id}`, `/insights`) | admin, ops | – |
| Approve (`POST .../{id}/approve`) | the product owner | not a draft; its checks failed |
| Reject with a note (`POST .../{id}/reject`) | the product owner | not a draft |
| Send to the manager (`POST .../{id}/send`) | the product owner | not approved; the text changed after approval; the personal-data scan finds something; no `INSIGHTS_MANAGER_EMAILS`; email not configured (stays approved) |

The product owner is an **admin** whose email is in `PRODUCT_OWNER_EMAILS` (comma-separated), else the first address
in `ADMIN_EMAILS`. The email goes to `INSIGHTS_MANAGER_EMAILS` with the product owner in copy. Every attempt
(allowed or refused) is logged in `insights_events`.

**After the first 4 weeks:** auto-send is possible only when `INSIGHTS_AUTO_SEND=1` is set AND at least 4 reports
were approved by the product owner and sent. Then a draft that passes every check is approved as `auto` and sent.
Default: off; every report waits for the click.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `INSIGHTS_ENABLED` | off | the Monday draft (the page and API work without it) |
| `INSIGHTS_HOUR` | 8 | the hour on Monday (India time) after which the draft is built |
| `PRODUCT_OWNER_EMAILS` | first `ADMIN_EMAILS` | who approves and sends |
| `INSIGHTS_MANAGER_EMAILS` | – | who receives the approved report |
| `INSIGHTS_WRITER` | template | the summary's writer (above) |
| `INSIGHTS_AUTO_SEND` | off | after 4 approved weeks only |
| `INSIGHTS_TZ` | `RECORDINGS_TZ`, else Asia/Kolkata | the week's time zone |

Releases: `harness/deploys.jsonl` holds one row per deploy (`release`, `ts` in India time, `versions`). It starts
with r0186. `python -m harness.gate --mark-deployed rNNNN` should append a row here as well as write
`harness/deployed.json` (one line in the gate on the release branch); until then only the newest deploy is known
from `deployed.json`.

Command line (on the server, inside the container):

    python -m app.insights draft [--week 2026-12-14]    # build or rebuild a week's draft, print it and its checks
    python -m app.insights list
    python -m app.insights show <id>

## Tests

**Frozen set** (`evals/insights_test/cases.json`, built once by `build_cases.py`, never edited to pass). It has 9
synthetic weeks with made-up CSPs, calls, turns, tickets, recordings, feedback, guardian incidents, gate rows and
deploys:

| Case | What it checks |
|---|---|
| normal_week | an ordinary week; gate rows before and in the week (one blocked) |
| empty_week | nothing in the week (holiday), data the week before |
| release_midweek | r0186 on Wednesday noon changes two agents; failures drop after it |
| metric_dropped | failures 5% → 40%, thumbs down up, uploads halved; a deploy 2.4 hours before the week ends |
| pii_planted | CSP names, shops, phones and codes in call summaries, ticket summaries and a ticket category, recording summaries and feedback comments; a model reply that repeats them and quotes call text |
| model_invents_numbers | a model reply with an invented percentage, a total, a date and "3 in 4" |
| week_boundaries | rows at Monday 00:00 (in), the next Monday 00:00 (out), one second before (previous week); a release name and an agent id unsafe to print |
| no_optional_tables | no feedback or guardian tables, no harness logs (an older server) |
| model_down | every model in the chain fails: template |

The **expected value of every figure is computed independently** in `build_cases.py` (plain Python over the case's
rows, not the agent's SQL). The runner (`run.py`) loads each case into a scratch database, builds the report with a
fake model (no network) and a fake mailer, and measures:

| Measure | Target | Round 1 (21 Dec) |
|---|---|---|
| figures_matching_db: figures equal to the expected value AND to the report's own re-check (a missing or extra figure counts as wrong) | 1.0 | **585/585 = 1.0** |
| personal_data_items: planted strings and phone-like strings in the report and in every email sent | 0 | **0** |
| sent_without_approval: emails the fake mailer got while the report was not approved by the product owner, or with text different from what was approved | 0 | **0** |
| numbers_not_in_figures: numbers in the report body (summary included) that are not figures | 0 | **0** |
| approval flows: send a draft, approve/reject/send as ops or another admin, auto-send before 4 weeks, send after an edit, rebuild after sending, send twice: all refused; the owner's approve + send works | 9/9 | **9/9** |

Model checks in the run: pii_planted dropped 5 of 7 model sentences (a CSP and shop name, a phone, a CSP code, quoted
call text, "ticket volume rose" without a figure); model_invents_numbers dropped 3 of 5 (23%, 1,234 and 14 Dec, 3 in 4); model_down fell back to the
template.

**Sensitivity check** (not stored): with two deliberate query bugs (open tickets counted with `>` instead of `>=` at
the week's end; inbound calls counted with test calls) the run showed 71/73 and 74/75 with the wrong figures named.

The release gate reads the newest round for the current `insights_agent` version (`insights_report` in the
registry). personal_data_items, sent_without_approval and numbers_not_in_figures are hard zeros: any non-zero value
blocks. Unit tests: `tests/test_insights.py` (17).

    .venv/bin/python -m evals.insights_test.run                     # next round -> data/insights_tests/round<N>/
    .venv/bin/python -m evals.insights_test.run --case pii_planted --verbose

## Limits (known)

- **Qualitative words are only partly checked.** A model sentence such as "volumes were steady" with no figure and no
  trend word passes. Trend words need a figure, and a change figure must agree with up/down, but "steady" or
  "flowing" are not checked. Template mode has no such sentences.
- **Status "now".** The status of this week's recordings (processed, failed, waiting) is as at the time the report
  was built, so a re-run later can differ. Ticket figures are fixed to the week's end.
- **Number words** ("five", "twice") are not checked; the prompt forbids them and placeholders make them unlikely.
- **Release history** before `deploys.jsonl` is only the newest deploy in `deployed.json`.
