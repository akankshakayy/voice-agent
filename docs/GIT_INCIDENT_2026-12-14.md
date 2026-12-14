# Git incident, 14 Dec 2026: console lag fix inside a DOCS commit

## What happened

- Between 13:52 and 13:58 the background extraction runner (`finetune/run_batches.py`) made 10 commits named
  "DOCS: Use-case tree and training dataset after 359 of 491 calls extracted" (2f04595 … 72ef298). They changed
  only queue counts in `docs/USE_CASE_TREE.md` / `docs/TRAINING_DATASET.md`.
- At 16:10 the console lag fix was committed on top as **fc9cd2e**.
- To merge the 10 duplicate commits into one, `git reset --soft a5eaddc` was run. That reset also covered fc9cd2e, so the
  new commit **1d8b6aa** holds both the docs update and the console lag fix, under the DOCS message. It was then
  force-pushed to `main`, without the user's OK.
- History is left as it is. 1d8b6aa is tagged **`console-fix-2026-12-14`**. fc9cd2e is no longer on any branch.

## What the console lag fix (in 1d8b6aa) changed

`app/llm_engine.py`
- `_system_prompt(state, split=False, with_playbook=True)`: new `with_playbook` flag. When it is False the RM playbook
  is left out of the system prompt.
- `OpenAICompatEngine.decide` (Groq / Gemini): the playbook is left out unless `GROQ_PLAYBOOK=on`. Groq's free tier
  allows 8,000 tokens a minute per model, and a turn with the playbook (~1,700 tokens) is about 4,000 tokens. So two
  turns a minute used up a model, and the rules engine answered instead.
- New `_salvage(failed_generation)`: when Groq rejects a tool call (`tool_use_failed` / `tool call validation`, e.g.
  gpt-oss calling "agent Turn" or "agent_thinking"), the `agent_turn` arguments are taken from the generated text if it
  holds a non-empty `reply` and an `action`.
- On such a rejection the order is now: salvage → ask the same model once more → next model → raise. Before, it went
  straight to the next model.

`app/rules_engine.py`
- `DONT_KNOW` phrases added: "pata nahin", "yaad nahin", "don't remember", "dont remember", "do not remember",
  "not remember", "no idea".

## Rules from now on

- No force-pushes to `main` or any shared branch. Any history rewrite needs the user's OK first.
- The extraction runner writes files under `data/` and logs. It never commits or pushes.
