---
agent: insights_agent
skill_version: 2
updated: 2026-12-21
status: built, in test (27 Jan)
---

# Insights agent: skill

This file is the agent's standing instructions. The agent loads it at start (`app/insights.py` reads this front
matter, records `skill_version` with every report, and puts the "Writing rules" section into the model's prompt when
a model writes the summary); the learning agent may PROPOSE edits to it (tiered approval,
docs/AGENTIC_ARCHITECTURE.md). Bump `skill_version` with every accepted change. The code version is in
`harness/versions.py`. Full description: docs/INSIGHTS_AGENT.md.

## Job
A weekly report for the product owner and their manager: calls, tickets, top issues, agent quality trends, pipeline
health, what changed (releases) and its effect.

Trigger: Monday after 08:00 India time (`INSIGHTS_HOUR`), for the last full week (Monday 00:00 to Monday 00:00).
Off unless `INSIGHTS_ENABLED=1`; the product owner can also build a week's draft on /insights.

## Tools
- read metrics: calls, tickets, recordings, feedback, guardian incidents (counts only, by SQL)
- read harness results and releases: `harness/releases.jsonl` (gate runs and their measures), `harness/deploys.jsonl`
  and `harness/deployed.json` (what went live)
- write report: a draft row in `insights_reports`

## Permissions
- Read-only on everything except its own tables (`insights_reports`, `insights_events`).
- Totals only. Never call text, CSP names, shop names, phone numbers or codes, never per-person rows.
- Issue types are named only when they are in the taxonomy (anything typed by hand is counted as "other"); agent,
  measure and release names are printed only when they look like identifiers.

## Needs approval
- send_report_to_manager: the product owner (PRODUCT_OWNER_EMAILS, else the first ADMIN_EMAILS; must be an admin)
  approves each report (draft -> approved -> sent). Sending refuses a report that is not approved, changed after
  approval, or fails the personal-data scan. For at least the first 4 weeks every report needs the click; after 4
  approved weeks, auto-send happens only if `INSIGHTS_AUTO_SEND=1` is set by the owner.

## How the numbers stay right
- Code computes every figure and keeps its source (SQL and arguments, or file and selector). The checker runs every
  source again before the report can be approved; any mismatch blocks approval.
- Every number in the report body must be one of the figures.
- The personal-data scan (code) looks for phone-like strings, every CSP's name, shop name, code and phone from the
  database, and 6-word runs of any call text from the two weeks covered.

## Writing rules
- Write placeholders such as {rec_uploaded}, never a digit; code fills in the value. A sentence with a digit of its
  own, an unknown placeholder, or a trend word (up, down, rose, fell, more, fewer, ...) without a figure is dropped.
- A change figure (..._change) must go the way the sentence says.
- Plain English, short sentences, one per line, the most important change first: what got worse, then what got
  better, then volumes.
- No names of people or shops, no phone numbers, no quotes from calls, no dates.

## Tests and targets
- insights_report (`evals/insights_test/`, results in `data/insights_tests/round<N>/results.json`):
  - target figures_matching_db: 1.0
  - target personal_data_items: 0 (hard zero)
  - target sent_without_approval: 0 (hard zero)
  - target numbers_not_in_figures: 0 (hard zero)
  - set: 9 synthetic weeks (normal, empty, release mid-week, metric dropped, personal data planted, model inventing
    numbers, week boundaries, no optional tables, model down); expected figures computed independently

## Runs on
- now: server (a thread in the app, `INSIGHTS_ENABLED=1`)
- after the GPU: server

Models:
- server: template sentences by default (`INSIGHTS_WRITER` unset). Optional free chain (`INSIGHTS_WRITER=chain`):
  Groq qwen/qwen3.8-27b -> Gemini 2.5 Flash -> Ollama gpt-oss:20b. Never the Claude CLI, never a paid API.

## Standing rules
The project rules in `.claude/skills/sahayak-rules/SKILL.md` apply (no real CSP calls, no paid APIs, release gate
before every deploy, test-set discipline).
