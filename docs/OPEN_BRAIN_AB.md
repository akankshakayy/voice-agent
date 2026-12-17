# Open-source agent brain vs the Claude CLI bar (15 Dec 2026; Qwen judged 17 Dec)

Same 46 real-call cases (evals/real_ab.py), the fixed playbook, blind pairwise Opus judge. Groq free tier: each model
has a daily token allowance; both runs stopped on it and resume from the same case
(`real_ab run --brain groq:<model> --playbooks fixed`).

| | Claude CLI (haiku) | gpt-oss-120b (Groq) | qwen3.8-27b (Groq) |
|---|---|---|---|
| Cases run | 46 | 27 | 14 (stopped) |
| Judge preferred vs Claude (same cases) | **25** of 27 / **10** of 14 | 2 of 27 | 3 of 14 (1 tie) |
| Judge overall (1-5) | **3.19** (on gpt-oss's 27) | 1.96 | 2.21 (Claude 2.79 on the same 14) |
| Rules (1-5) | 4.63 | 4.11 | 3.86 |
| Category acceptable | 21/27 | 21/27 | 9/14 |
| Action matches real RM | 22/27 | 25/27 | 13/14 |
| Turns that fell back to rules (format failures) | 0 | 3 of 78 | 14 of 43 |
| Median turn time | 2.0 s | 13.5 s (mostly Groq free-tier waits) | 37 s (free-tier waits plus retries) |

Where gpt-oss-120b falls short (judge reasons, 25 losses):
- Ignores what the CSP already said and asks it again, then loops on the same question (about 15 cases).
- Misreads the issue: R961 debit-not-credited, R575 wrong-person link read as KYC, R962 new CSP point read as KYC.
- Asks two questions together (R517, R898.1, R995.1).
- 3 turns broke the reply format (no tool call), so the rules engine answered.
- It raises tickets more readily, which is why "action" scores higher; the judge still preferred Claude's handling.

Judge caveat: the "24/48/72 घंटे" lines the judge marked as rule breaks in R575, R971, R985 are the app's own
ticket confirmation text, not the model. The model is penalised for them because it raised more tickets. That app
text itself conflicts with the "never promise a time" rule: a product decision for ops.

Qwen (judged 17 Dec on the 14 cases it ran, `real_ab judge --pair "session:haiku@fixed,groq:qwen/qwen3.8-27b@fixed"`):
1 in 3 turns broke the format (called tools that don't exist, broke the schema) and the rules engine answered those,
so part of what was judged is the rules engine, not Qwen. Claude preferred 10, Qwen 3, 1 tie. Qwen's 3 wins
(R1058, R962, R981) are cases where it moved to a ticket or the right first question while Claude looped; its losses
are misreads (R483.1 read as a cheque issue, R947 guessed AePS), loops on one question, and a promised time (R1055).

Conclusion: neither open model on Groq matches Claude as the agent brain.
