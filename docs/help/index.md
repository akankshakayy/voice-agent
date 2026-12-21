# Sahayak help: pages

One help file per page of the Eko Sahayak web app. Each file says who can open the page, what each section and
button does (and which role may use it), common tasks step by step, the URL filters the page reads, and its rules
and limits. The in-app assistant answers only from these files and cites them, e.g.
`docs/help/recordings.md#correct-a-summary`.

Roles: **admin** (everything), **ops** (staff: call console, dashboards, all RMs' data), **rm** (own CSPs, tickets and
recordings only), **pending** (no access yet: only the account page).

| Page | URL | Who can open it | Help file |
|---|---|---|---|
| Home | `/` | admin, ops, rm | [home.md](home.md) |
| Call console | `/call` | admin, ops | [call.md](call.md) |
| RM dashboard | `/rm` | admin, ops, rm | [rm.md](rm.md) |
| Recordings | `/recordings` | admin, ops, rm | [recordings.md](recordings.md) |
| Agent and model performance | `/ops` | admin, ops | [ops.md](ops.md) |
| Engineering harness | `/harness` | admin, ops | [harness.md](harness.md) |
| Performance Trends | `/metrics-trends` | admin, ops | [metrics-trends.md](metrics-trends.md) |
| Monitoring Dashboard | `/monitor` | admin, ops | [monitor.md](monitor.md) |
| Admin Panel | `/admin` | admin | [admin.md](admin.md) |
| Users | `/users` | admin | [users.md](users.md) |
| Your account | `/account` | admin, ops, rm, pending | [account.md](account.md) |

## Where to do common things

- Run a test call with the voice agent: Call console ([call.md](call.md#run-a-test-call)).
- Update a ticket's status or fix the agent's summary/category: RM dashboard ([rm.md](rm.md#update-a-tickets-status)).
- Add recordings by hand, correct a transcript, summary or issue: Recordings ([recordings.md](recordings.md#correct-a-summary)).
- Add a DC, an employee, an allowed number, applicant numbers, an RM voice sample: Admin Panel ([admin.md](admin.md#add-a-dc)).
- Change someone's role, create or revoke a recorder upload token: Users ([users.md](users.md#create-a-recorder-upload-token-for-a-phone)).
- Change your own password or email: Your account ([account.md](account.md#change-your-password)).
- See live calls, accuracy, latency, cost: Agent and model performance ([ops.md](ops.md)); trends over time:
  Performance Trends ([metrics-trends.md](metrics-trends.md)).
- Check the AutoGMap and Prachi hand-offs: Monitoring Dashboard ([monitor.md](monitor.md)).
- See why the agent decided something on one call: Engineering harness ([harness.md](harness.md)) or the call
  drawer on /ops.

## Rules that apply everywhere

- Every page and API needs a signed-in account; the server checks the role on every page and every action.
- An RM only ever sees their own CSPs' calls, tickets and recordings.
- Real CSPs are never called while the server setting REAL_CSP_CALLS is off; it cannot be changed from the app.
- The menu at the top hides pages your role cannot open. The Harness (/harness) and Monitor (/monitor) pages are not
  in the menu; open them by address.

- [Sahayak assistant, feedback buttons and Review](assistant.md)
- [Issue types](issue-types.md)

Not a page: [agents.md](agents.md) lists the app's AI agents, what each does and its status; the assistant's own
models, memory and feedback rules are in [assistant.md](assistant.md#about-the-assistant-itself).
