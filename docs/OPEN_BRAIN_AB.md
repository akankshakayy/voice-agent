# Open-source agent brain vs the Claude CLI bar (15 Dec 2026, partial)

Same 46 real-call cases (evals/real_ab.py), the fixed playbook, blind pairwise Opus judge. Groq free tier: each model
has a daily token allowance; both runs stopped on it and resume from the same case
(`real_ab run --brain groq:<model> --playbooks fixed`).

| | Claude CLI (haiku) | gpt-oss-120b (Groq) | qwen3.8-27b (Groq) |
|---|---|---|---|
| Cases run | 46 | 27 | 14 (stopped) |
| Judge preferred, same 27 cases | **25** | 2 | not judged |
| Judge overall (1-5) | **3.19** | 1.96 | - |
| Rules (1-5) | 4.63 | 4.11 | - |
| Category acceptable | 21/27 | 21/27 | - |
| Action matches real RM | 22/27 | 25/27 | - |
| Turns that fell back to rules (format failures) | 0 | 3 of 78 | 14 of 43 |
| Median turn time | 2.0 s | 13.5 s (mostly Groq free-tier waits) | - |

Where gpt-oss-120b falls short (judge reasons, 25 losses):
- Ignores what the CSP already said and asks it again, then loops on the same question (about 15 cases).
- Misreads the issue: R961 debit-not-credited, R575 wrong-person link read as KYC, R962 new CSP point read as KYC.
- Asks two questions together (R517, R898.1, R995.1).
- 3 turns broke the reply format (no tool call), so the rules engine answered.
- It raises tickets more readily, which is why "action" scores higher; the judge still preferred Claude's handling.

Judge caveat: the "24/48/72 घंटे" lines the judge marked as rule breaks in R575, R971, R985 are the app's own
ticket confirmation text, not the model. The model is penalised for them because it raised more tickets. That app
text itself conflicts with the "never promise a time" rule: a product decision for ops.

Qwen: 1 in 3 turns broke the format (called tools that don't exist, broke the schema), so it was not judged.

Conclusion so far: no open model on Groq matches Claude as the agent brain.
