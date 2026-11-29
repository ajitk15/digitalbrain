# Digital Brain

**Trusted AI answers for engineering and IT operations teams. Every answer shows where it came from, and every source is checked again before it is shown.**

Digital Brain turns a team's documents, tickets, incidents and code into a knowledge
base for each application. People ask questions, plan code fixes, review changes and
work through incidents. AI agents do the reading and drafting. The platform decides
what counts as evidence, who sees what, and what it costs.

---

## 1. The problem

The knowledge already exists, but it is spread across files, Jira, ServiceNow,
SharePoint, GitHub and people's heads. AI agents look like the answer, but on their own
they bring new problems:

| What goes wrong with AI agents on their own | Why it matters |
|---|---|
| They sound confident even when wrong, and can make up citations | Nobody can trust an answer without checking it again |
| A source changes; the agent keeps quoting the old one | Out-of-date answers about runbooks, controls and requirements |
| They read whatever they can reach | Data leaks between teams or clients, and patient data reaches the model |
| Each agent has its own keys and loops | Spend nobody can predict, cap or charge back |
| Several agents passing work to each other add to every risk above | Each hand-off can lose or invent facts, and nobody knows which agent got it wrong |
| A new model or prompt quietly changes behaviour | Quality drops without anyone noticing |

**More agents don't fix trust. Agents need a framework that checks their work.**

## 2. How Digital Brain solves it

| Principle | In practice |
|---|---|
| **Evidence, not claims** | A citation is shown only if its source still exists, is unchanged and contains the exact quoted words |
| **Agents read, never write** | Every agent tool is read-only and limited to one application and one user |
| **People decide** | AI drafts; a person approves plans, publishes knowledge and accepts what the system learns |
| **Measured, not assumed** | Quality, safety and cost are scored on every change; agent tools stay off in production until they beat a single AI call |
| **Isolated by default** | Each application is walled off; access is checked on every request and again by the database |
| **Spend is controlled** | A key and monthly budget per application, and a receipt for every paid call |

## 3. Where it can be used

| Who | Typical use |
|---|---|
| **Engineering teams** | Ask about requirements and design; turn a Jira ticket into an evidence-backed fix; review code changes |
| **IT operations / SRE** | Incident triage that cites runbooks, past incidents and recent changes |
| **Regulated industries** (healthcare, insurance) | Patient and personal data detected and masked, sensitive sources kept away from AI, six-year audit trail |
| **Service providers and leadership** | Many clients on one platform, fully separated, with cost and quality tracked per application |

The demo, **CarePath**, is a fictional healthcare product: 42 documents, Jira tickets,
code with planted bugs and ServiceNow incidents.

## 4. Key features

| Area | What it does |
|---|---|
| **Knowledge** | Upload PDF, Word and scanned files, or import from Jira, GitHub, ServiceNow and SharePoint. Each source is quality-checked, typed and scanned for personal data |
| **Knowledge graph** | Built from the sources, enriched by AI, and checked before it is published. Nothing answers from a draft |
| **Chat** | Streamed answers with verified citations |
| **Code Repos** | Reads a repository's structure, reviews changes and writes documentation from the code |
| **Code Factory** | Ticket → evidence → plan → a person approves → pull request, with tests run |
| **ServiceOps** | Incident triage, similar-incident matching, and links to knowledge articles and automations (simulated, never run) |
| **Learning loop** | Fixes, confirmed causes and unanswered questions come back as suggestions a person accepts or rejects |
| **AI control** | Claude or OpenAI, a budget per application, and an on/off switch for every AI task |
| **Access** | Owner, contributor and viewer roles; Microsoft sign-in; access reviews; offboarding to a named successor |

## 5. The eight agents

Each agent has a badge on its screen that shows its tools, limits, recent activity and
measured results.

| Agent | What it does |
|---|---|
| **Chat** | Answers questions from published knowledge |
| **Knowledge upkeep** | Drafts a fix for a question the system answered badly |
| **Document review** | Finds unclear parts of a document and where it contradicts other sources |
| **Code review** | Reviews a code change against the existing code and requirements |
| **Code documentation** | Describes the parts of a codebase, quoting the files |
| **Gap analysis** | Finds the evidence a ticket needs before a plan is made |
| **Code Factory** | Drafts the code change, tests and review for an approved plan |
| **Incident triage** | Suggests likely causes of an incident, each with citations |

**No agent can** change data, run code, start an automation, act as another user or cite
something it did not read.

## 6. How we keep AI under control

### The harness: one gate for every agent

| Step | What happens |
|---|---|
| **Check access** | Before the run and again on every tool call |
| **Check budget** | Reserves the most the run could cost; if the budget is short, the run is shorter or refused |
| **Limit tools** | A fixed list of read-only tools, limited to this application |
| **Keep records** | A receipt per AI call and a log of every tool used, never what was asked or read |
| **Verify** | Only citations that match their live source are kept |

### LLM drift: measured, not assumed

| What | How |
|---|---|
| **Fixed test set** | The same questions go to the model each time (about ten paid calls) |
| **Compared with history** | Each run is compared with that model's first and latest runs |
| **When** | After any change of model, prompt or provider, and on a schedule |
| **Agents too** | Each agent is tested with and without its tools before tools go on in production |

### Personal data (PII) and patient data (PHI)

| Safeguard | How it works |
|---|---|
| **Detect** | Rules find labelled identifiers (patient record numbers, member numbers, patient names) and tag the source PHI or PII |
| **Mark by hand** | A person can tag what the rules miss, such as a diagnosis written in prose |
| **Mask before storing** | Values are replaced with a stable code such as `[MRN-QZKTWBAF]` before saving, so no model ever sees them |
| **Restrict** | A restricted source is never read or cited by AI; only an owner can lift it |

### Security in one line each

| Area | What is in place |
|---|---|
| Isolation | No access shows "not found"; the database enforces the same separation |
| Secrets | Kept in protected files, never in the database, logs or browser |
| Uploads | Virus-scanned and converted offline |
| Audit | Six-year audit trail and a receipt for every AI call |

## 7. What to show an audience

| Highlight | Evidence (from the automated scorecard and recorded agent runs) |
|---|---|
| **Citations you can trust** | 100% of citations re-verify; 0 given after their source changed |
| **Right source found** | 15 of 16 benchmark questions |
| **Drift under watch** | Latest drift run: every answer cited the expected source, none invented |
| **Data stays where it belongs** | 100% of planted personal data found; 0 restricted sources reached AI |
| **Agents measured honestly** | With tools, document review found 4 of 5 planted contradictions (2 without); Code Factory met 100% of checks (60% without) |
| **Tools only where they help** | Triage did better *without* tools (5 of 5 vs 4 of 5, at half the cost), so it stays without tools in production |
| **No surprise bills** | 0 calls started past the budget; one changed source costs one AI call, not a full rebuild |
| **Live demo moments** | Edit a source → its citation disappears; restrict a document → AI stops reading it; open an agent badge → see its tools and results |

Agent results come from small recorded test sets (4–16 items each), so treat them as a
direction, not proof. The full scorecard rebuilds the demo in about 90 seconds with no
AI calls and fails the build if any score drops.

## 8. How to start

On Windows, **double-click `start-all.cmd`**. The first run installs everything, asks
for an administrator sign-in and an AI key, then opens **http://127.0.0.1:8000**.

| Command | Use it for |
|---|---|
| `start-all.cmd` | First run and every normal start |
| `start-all.cmd -Install -Demo` | First run with the CarePath demo |
| `stop-all.cmd` | Stop the server |

Docker is optional; without it the platform runs on SQLite. All options are in
[`SETUP.md`](SETUP.md).

**Built with** Django 5.2, Python 3.12, PostgreSQL 16 or SQLite, optional Redis.

## 9. More

| Document | For |
|---|---|
| [`SETUP.md`](SETUP.md) | Installing, options, Docker, password reset |
| [`deploy/README.md`](deploy/README.md) | Deploying to the hosted server |
| [`documentation/product/index.html`](documentation/product/index.html) | User guide |
| [`documentation/engineering/index.html`](documentation/engineering/index.html) | Architecture and engineering handbook |
| [`CLAUDE.md`](CLAUDE.md) | Rules for changing the code |
