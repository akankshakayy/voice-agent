# Conversation control: the card decides, the LLM phrases (17 Dec 2026)

The call console's agent follows use-case cards ([CARD_LIST.md](CARD_LIST.md), [USE_CASE_CARDS.md](USE_CASE_CARDS.md)).
What to ask next and when the call ends is decided in code (`app/control.py`); the brain (Claude CLI or Groq) only
identifies the use case, records the details it hears and phrases the reply. `AGENT_CARDS=off` runs the old playbook
prompt for comparison.

## Cards are data

- `app/cards/generated.json`: one card per use-case tree node (sub-case), generated from that node's real calls by
  `python -m finetune.build_cards generate` (Opus, Claude CLI). DRAFT until reviewed; regenerated when the node's
  calls, merges or ops decisions change (stable ids, changes in [CARDS_CHANGELOG.md](CARDS_CHANGELOG.md)).
- `app/cards/reviewed.json`: the 11 hand-reviewed cards; each covers the nodes it lists and wins for them.
- `app/cards/slots.json`: detail keys (also added to the live slot list).
- `data/cards/examples.json` (not in git, real call text): 2-3 good real RM exchanges per card, from **train-split
  calls only**. Absent on the server: the card alone guides.
- Nothing about a specific use case is in code. Outbound calls start with the card whose `outbound_purpose` matches.

## Per turn

1. The fixed prompt lists every card (id, title, typical CSP words). The brain returns `use_case` (card id,
   `off_tree`, `unknown`) and `other_use_cases`.
2. CALL STATE gives the current card: its details in order, which are KNOWN, the NEXT one to ask, never-say and
   hand-over lists, reviewed guidance (DRAFT cards give none: the agent never states an unreviewed fact), and the
   real RM examples.
3. Code re-plans from the slots after this message: next required missing detail, or the card's end step.
4. The reply is checked: exactly one question, about that detail and no known one; no promised time (also "soon"),
   no figure nobody gave, no password/OTP/PIN/Aadhaar request; at the end step, no question. A failing reply is
   regenerated once with the problems named; if it fails again, the code speaks an acknowledgement + the card's own
   question.
5. An unclear answer: the detail is asked once more, then marked `unclear` and skipped.
6. End step from the card: `create_ticket`, `escalate` (e.g. every settlement-account change), `resolved_by_agent`,
   `end_call` (outbound, after a dated commitment or when the CSP is busy). With another use case queued, its ticket
   is raised and the call continues with the next card.
7. A topic in no card: noted in the CSP's words, general ticket for the RM, queued for extraction
   (`off_tree_queue.jsonl` next to the database). A `not_for_agent` card goes to the RM.
8. Hard hand-overs (anger, asks for a person, fraud) still win, before and after the brain.

The ticket close line no longer says "within N hours" (decision 17 Dec).

## Tests

`tests/test_control.py` (card order, settlement change to RM, unclear-then-skip, reply checks, fallback, DRAFT
guidance blocked), `tests/test_llm_provider.py` (cards replace the playbook by default).
