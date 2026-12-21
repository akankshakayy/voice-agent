# The AI agents in Eko Sahayak
URL: no page of its own; test results per agent are on `/harness`
Who can open it: everyone signed in can ask the assistant about the agents

## What it is for
Eko Sahayak has several AI agents. Each has one job, its own tests with targets, and limits on what it may do
alone; anything risky waits for a person's approval. The assistant can list them live ("how many agents are
there?") from the harness registry, with each one's status.

## Sections
### The agents (21 Dec 2026)
1. **Voice agent** (live): answers CSPs' calls for the RM, finds the use case, gives the answer or raises a ticket,
   escalates to the RM when needed.
2. **Recording analyst** (live): turns uploaded call recordings into transcripts, summaries and use cases.
3. **Sahayak assistant** (live): this chat; explains the app, opens pages, does setup tasks after you Confirm.
4. **Pipeline guardian** (going live): watches uploads and the recordings backlog, retries, alerts admins, names
   the likely cause; bigger fixes wait for approval.
5. **Learning agent** (built, in test): weekly, turns feedback and new calls into proposed improvements; each waits
   for approval.
6. **Taxonomy curator** (built, in test): prepares the ops review of the use-case tree and applies ops's decisions.
7. **Quality agent** (part of the harness): runs every agent's tests before each release and blocks a worse one.
8. **Follow-up agent** (built, in test): flags overdue tickets and open items and a CSP raising the same issue a
   3rd time.
9. **Insights agent** (built, in test): a weekly report of totals for the product owner, approved before it is sent.
10. **Outbound planner** (planned): drafts whom the RM should call; never dials.

### Approvals
Risky actions wait in one approvals inbox: medium changes need the product owner; high ones (money, escalation,
outbound calls, permissions) the product owner and a second admin. Escalations to an RM never wait.

## Good to know
- "Live" means in the app now; "built, in test" means finished and passing its tests, going live after its release
  check; "planned" means not built yet.
