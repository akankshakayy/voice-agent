# Per-use-case tests for the card-driven agent (17 Dec 2026)

Targets per use case, on at least 5 tests each (decision 17 Dec, [USE_CASE_CARDS.md](USE_CASE_CARDS.md)): use case
right 100%, required details >= 90%, re-asked details 0, two-question turns 0, right end step >= 90%, rule breaks 0
(promised times, invented figures, passwords), blind judge >= 4.0/5 with no case below 3, median turn <= 2.5 s.
Results per round: [CARDS_ROUNDS.md](CARDS_ROUNDS.md).

## Cases (`evals/cards_test/build.py`, frozen, never edited to pass)

- Every agent card (not_for_agent cards excluded): 5 cases for a frequent card (>= 15 real calls), else 2.
- Real cases come from TEST-split calls only (frozen split, `data/finetune/v2/split.json`): up to 3 for a frequent
  card, 1 otherwise. Scripted variants fill the rest.
- Each case: the CSP's opening words, a fact sheet (a value for every card detail; values the real call never said
  are marked invented), a behaviour (plain, all at once, vague opening, does not know one detail, asks for a person),
  and the expected end step (escalate for a request for a person, else the card's).
- Written by one Opus pass per card (Claude CLI, laptop) from the card and the masked real calls. Stored in
  `data/cards_tests/cases.json` (real call text: not in git). Rebuilt only with `--force`.

## Runs (`evals/cards_test/run.py`)

The live agent code on scratch database copies, with the console's brain choice (default Claude CLI Haiku). A
separate simulated CSP (Claude CLI) knows only the case's fact sheet and answers the agent, so required details and
re-asks can be measured (fixed replayed lines cannot answer the agent's actual questions). Max 8 CSP turns.

## Scores (`evals/cards_test/report.py`)

From the turn log, by code: final card, required details filled (a detail the CSP does not know counts when it was
noted as unclear), re-asked (a question that can only be asking for known details), two-question turns (two
sentences that ask, or one sentence asking two different details), end step, rule breaks (`app/control.py` checks).
A blind Opus judge scores each conversation 1-5 (one call per card; it never sees the brain).

## Identification test (`evals/cards_test/ident.py`)

The real CSP's first words from every TEST-split call where the CSP raised the topic; one agent turn; is the card
picked out of all of them the right one?
