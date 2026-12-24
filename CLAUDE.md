# Digital Brain — working notes

Django 6.1 / Python 3.12, server-rendered, no JavaScript build step. WSGI under
waitress, or under uvicorn with the answer streams on its event loop wherever Redis is
configured. SQLite locally, PostgreSQL in production.

## Verify before calling anything done

All five must be clean:

```bash
.venv/Scripts/ruff.exe check digitalbrain platform_core scripts manage.py
.venv/Scripts/python.exe manage.py makemigrations --check --dry-run
.venv/Scripts/python.exe manage.py test
.venv/Scripts/python.exe scripts/production_preflight.py
.venv/Scripts/python.exe manage.py scorecard --check
```

**The scorecard is the fifth gate** (`platform_core/scorecard.py`, about 90 seconds).
It builds its own workspace from files in this repository - the CarePath documents
through `scripts/extract_text.py`, the Jira export through the real Jira connector
code, `benchmarks/*.json` - in a throwaway database with stable ids, calls no model,
and measures retrieval, citation integrity, Code Factory's evidence against the
planted-bug answer key, the ontology, personal data and leaks, HIPAA §164.312 probes,
AI cost control and speed. `--check` fails on any score worse than
`benchmarks/baseline.json` past its tolerance; leak counts and safeguard probes must
match exactly. Raise the baseline (`--set-baseline`) only in the commit that earned
it, and `--record` each release into `benchmarks/history/`. `--replay <commit>`
re-runs the ranking of an older commit on today's corpus, for the day-one comparison.
**What times a page asks for full speed first** (`overview_bench.full_speed`: the scorecard,
`bench_overview`, `bench_compare`, `profile_queries`): Windows runs a process with no window about
four times slower on battery, in processor time too. `bench_compare` also shows full garbage
collections and the mean beside its verdict, since a cheaper page elsewhere can move them onto the
heaviest one and raise its median; the rule stays the median's. `--as-served` measures one handler, slowed
as Windows likes, as a server is. An owner's Overview at 500 applications meets a full collection (50 to
70 ms) in a quarter to two fifths of its requests, which is its whole p95 tail: handing the template less did not change
how often.

**LLM drift is measured, not assumed** (`platform_core/drift.py`,
`manage.py llm_drift <app> --as <user> --record`). It sends the frozen
`benchmarks/drift-pack.json` to the application's configured models - about ten paid
calls, receipted and budgeted as usual - scores extraction with `graph_ai.judge` and
answers by their citation markers, and compares with that model's first and latest
recorded runs. Run it after changing a model, a prompt or a provider, and on a
schedule. Never rebuild the pack casually: a new pack starts a new reference.

`manage.py test` includes **browser tests** (`platform_core/tests/test_browser.py`):
Playwright (dev dependency) drives the installed Chrome against a live test server, with
the model patched out, so the JavaScript runs for real. They exist because a script error
made every in-place progress update throw for a day while every HTML test passed. They skip
and say why where Playwright or Chrome is missing, or with `DIGITAL_BRAIN_BROWSER_TESTS=0`.
Changing `static/*.js`, a CSP-affecting template or a `data-live`/`data-modal` flow means
adding or updating one there. Wait on selectors, never `wait_for_function`: that evaluates a
string, and the CSP refuses it - as it should. Where Chrome is not installed but Playwright's
Chromium is (a Linux container), run them with `DIGITAL_BRAIN_BROWSER_CHANNEL=chromium` and
`PLAYWRIGHT_BROWSERS_PATH` naming its folder.
**A process that may not write in a private folder cannot run the upload tests** (`tests/scratch.py`): a
tool's sandbox on Windows may make a folder of mode 0700 and not write in it, and originals are kept in
such folders on purpose. The fixture says so, and a server logs `document_not_stored` with the class of the
failure.
**A browser that is installed and will not start fails its tests** (`tests/browsers.py`): it used to
read "not installed" and skip. A missing one skips, or fails where the job requires it
(`DIGITAL_BRAIN_REQUIRE_BROWSER` for Chrome, `DIGITAL_BRAIN_REQUIRE_EDGE` for Edge). CI's Windows
`desktop` job requires both and keeps its screenshots.

CI runs the suite under `coverage` (`[tool.coverage]` in `pyproject.toml` holds the floor -
raise it with the suite, never lower it to pass) and audits every locked dependency with
`pip-audit` against `uv export --frozen`, so a known advisory in `uv.lock` fails the build.
Tests never need the network: one that submits a link answers DNS itself
(`test_link_sources.offline`). `tblib` is a dev dependency so `--parallel` reports a failure
instead of crashing on its traceback.

**CI runs the suite and the scorecard twice: on SQLite and on PostgreSQL 16**, the
second because the advisory lane locks, `SKIP LOCKED` claims and full-text indexes
exist only there. A `[database]` table (`name`, `user`, `host`, `port`, optional
`sslrootcert`) in a development config points the process at PostgreSQL, with the
password in the secret directory's `database_password` file like everything else. To
run it locally, start a throwaway `pgvector/pgvector:pg16` (plain `postgres:16-alpine` works too;
the vector index tests then skip and say so), add that table to a copy of the
config and set `DIGITAL_BRAIN_CONFIG` to it. Two things it has caught that SQLite
cannot: `select_for_update` beside a `select_related` on a nullable key must say
`of=("self",)`, because PostgreSQL refuses to lock the nullable side of an outer join;
and a test that lets `close_old_connections` or `request_finished` run inside a
`TestCase` loses its connection there, because the test's transaction makes autocommit
differ from settings - SQLite's in-memory database ignores the close, PostgreSQL does not.

After changing anything under `static/`, run `manage.py collectstatic` **and restart the
server**. Templates resolve hashed filenames through the staticfiles manifest, which the
running process caches at boot — otherwise you will be testing the previous asset and
wondering why your change does nothing.

## Development runs production's services

The Hostinger VPS is now the hosted demonstration, replacing the local demo.
`docker-compose.yaml` and the scale overlay pass `DIGITAL_BRAIN_MODE`, `demo` unless the
deployment sets `enterprise`; it names the Docker target and, in the entrypoint, only the
**defaults** of the settings (`DIGITAL_BRAIN_DEMONSTRATION`, `_SELF_APPROVAL`,
`_PERMISSION_*_HOURS`), each of which still wins when set. Enterprise is no demonstration,
two-person review and permissions believed for 24 hours; a misspelt mode, or enterprise
beside anything that says demonstration, stops the container. Every service must render the
same mode, since they share one configuration volume. Administration → Settings shows what is
in force and changes nothing: a browser switch would let an administrator's session turn a
safeguard off. Demo renders production mode with
`demonstration = true`, allowing reset and Code Factory local write/tests and
enabling the ServiceOps test workbench. All transport, cookie, scanner and
database security remains production-grade; host Claude login is still refused.
`scripts/init_vps_demo.py` seeds the persistent CarePath workspace once, keeping
approved edits over redeploys. Its `.venv` points to the image's locked Linux
test environment. `scripts/rebuild_demo.py` accepts a declared hosted demo,
validates rather than rewrites its config, and prompts for new-account passwords.
It also asks before it spends - typing, enrichment and generation are paid - and
builds without AI (tasks left off) when declined or unattended; `--ai`/`--no-ai`.
See `deploy/README.md` for setup and credentials. Statements below restricting
reset/local delivery to development have this explicit demonstration exception.

`start-all.cmd` brings up `docker-compose.dev.yaml` (project `digitalbrain-dev`) before
anything else: PostgreSQL 16 on 127.0.0.1:5442, Redis 7.4 over TLS on 6390 and a ClamAV
daemon on 3310 - production's images, TLS from a CA made in a volume (only `ca.crt` leaves,
into `.runtime/dev-ca`), passwords as files in `.runtime/secrets`. So Redis means uvicorn,
row security and the runtime role hold, exactly as deployed, and uploads are scanned once
`scan_documents = true` is written (see below).
`scripts/init_local.py --services` points `config/local.toml` at them once and writes
`config/local.runtime.toml` on every start: **`local.toml` is the owner's** - migrations,
`manage.py`, the gates - and the server is started with the runtime file, which connects
as `digital_brain_runtime`, the way the entrypoint renders two configurations. Migrations
run through `apply_migrations`, which makes and corrects that role. Addresses, never
`localhost`: Windows tries ::1 first, which Docker does not publish, and every connection
waited ten seconds for it. `scripts/move_to_postgres.py` copies `.runtime/local.sqlite3`
in once (never into a database that already has a user; the file stays as the backup;
`.runtime/moved-to-postgres` records it). A `DIGITAL_BRAIN_CONFIG` set beforehand skips all
of it. What still differs is what production refuses by design - `claude_use_host_login`,
`allow_demo_reset`, Code Factory's local write and tests, the shared connector folder -
and the bucket's name. `manage.py test` follows `local.toml`, so the suite runs on that
PostgreSQL too; `digitalbrain/test_runner.py` blanks Redis, the scanner, OTel, the bucket
and the web server for tests, as it blanks the shared connector folder.

**Docker is optional.** When Docker is not installed or not running, or with
`start-all.cmd -NoDocker`, start-all warns and starts the way a laptop does: SQLite at
`.runtime/local.sqlite3`, no Redis (so waitress, every stream in this process), no ClamAV,
and every worker lane in the server process as always. `scripts/init_local.py
--no-services` writes `config/local.nodocker.toml` - `local.toml` without `[database]`,
`[redis]`, `clamd` and `scan_documents`, regenerated on every such start and deleted when
`local.toml` names no service - and start-all runs every command and the server with it;
a machine that never ran Docker has no such file and runs `local.toml` itself. Run the
gates against it with `DIGITAL_BRAIN_CONFIG=config/local.nodocker.toml`. **An upload is
not virus-scanned there**: that is the existing development rule, not a new flag -
`DOCUMENT_SCAN_REQUIRED` is `PRODUCTION or scan_documents`, so production scans whatever
the file says and development scans only where `scan_documents = true` (which the Docker
path does not write either; the ClamAV daemon there is configured but asked only when it
is). Where the data had been moved to PostgreSQL, the first such start copies
`local.sqlite3` to `local.before-nodocker.sqlite3` before writing to it, and says it is
reading the copy from before the move. Nothing is copied back when Docker returns.

**Development switches everything on.** `init_local.py` adds, on every start, each key of
`DEVELOPMENT` that `local.toml` does not mention - `claude_use_host_login`,
`allow_demo_reset`, `code_factory_local_write`, `code_factory_local_tests`,
`code_graph_local_roots` (the folder holding the checkout, or the checkout when that is a
drive root), `managed_secret_directory`, the six agents' tools,
`claude_messages_agents` and `claude_prompt_caching` (accepted in production, where they
stay off), `ocr` and
`tesseract_path` where Tesseract is
installed - above the first table, so no table swallows it. A key written down, true or
false, is never changed, except when somebody asks with `start-all.cmd -Mode enterprise`
(`init_local.set_mode`): it writes what a deployment's enterprise mode leaves off, keeps each
line as it was in a `# demo:` comment above, restarts, and `-Mode demo` puts them back.
`claude_use_host_login` is not part of it, since it says whose account pays. `load_config`'s production refusals are untouched, and
`test_setup` checks each one is still refused. Onboarding's connector question starts
with every kind ticked, so saving it as offered switches nothing off. So with no
`claude_<application id>` mounted, Claude calls go to the CLI on this machine's own
`~/.claude` login - one-shot calls too, because `uses_messages_api` is false for an
empty credential - and a new application is seeded with Claude when no `_default`
template exists.

On a first start the ClamAV image can keep serving its bundled signatures after freshclam
replaced them; the platform then refuses every scan as stale, correctly. A restart of the
`clamd` service loads the new ones.

**The local event log is one file set a process** (`digitalbrain/local_logging.py`,
`.runtime/events-<pid>.jsonl`): Windows cannot rename a file another process has open, so
one shared rotating file lost events. `revalidation/tools/restore_drill.py` makes its own
new folder inside the parent it is given and never removes one it did not make.

## Invariants — do not weaken these without a deliberate decision

**Deny by default.** Application access is re-checked on every request and on every tool
call. A user with no grant gets `Http404` from `policy.application_for`, not `403` — the
platform does not confirm that an application exists. Platform administration does not
imply application access.

**Scope is closed over, never model-supplied.** Agent tools in
`platform_core/agent_runtime/tools.py` are bound to one application and one user before a
run starts. Model arguments may only narrow an already-scoped queryset. A foreign id must
read as "not found", never raise and never leak.

**Every agent runs through the harness** (`agent_runtime/harness.py`, Phase 0 of
`documentation/engineering/agentic-ai-plan.md`; chat, and Code Factory when switched on). An agent
chooses what it reads, never what it writes, who it acts as or what counts as evidence.
Its tools are a closed registry (`agent_runtime/registry.py`: a tool serves the purposes it
names and no others, and every one is read-only) that both provider runtimes build from -
OpenAI and Claude are shown the tools exactly as before the registry, wording and schema,
and `test_agent_harness` pins both, because changing what a model reads is measured for
drift first. `run_agent` authorizes, asks admission for the worst case of **every** turn
(`gateway.turn_costs`: each later turn re-reads the prompt, the replies before it and the
tools' results, bounded by `tools.RESULT_CHARACTERS`) and runs only as many turns as the
budget's headroom pays for - one turn means no tools, from the evidence alone, and fewer
turns a smaller tool budget (`tool_budget`) - writes one receipt a turn, raises again a
refusal a tool met (a provider SDK turns it into text and carries on; the answer is lost,
the receipts kept) and authorizes once more. After Stop no further tool runs
(`tools.STOPPED`). Each call is an `AgentStep` row (migration 0107, secured like 0104):
tool, the **shape** of its arguments (`tools.shape`: numbers, ids and lengths, never a
string), outcome, result size, duration - never what was asked or read; it goes with its
message, whose link carries no database constraint so the release before can still delete
messages. **Out of turns is not a lost bill** (Phase 5): every runtime ends a run that used
every turn without answering with `usage.TurnLimit`, carrying the usage of the turns it
sent - the CLI's `error_max_turns` result before its non-zero exit, the OpenAI SDK's
`MaxTurnsExceeded` - so each gets its receipt; it used to fail as the SDK failed it, the
answer and the receipts lost. Chat asks for `wrap_up`: one turn more is reserved and kept
back (`WRAP_UP_FROM`, three or more allowed), the agent itself still given `TURNS` and their
tool budget, and out of turns it is asked once more with no tools over
`verified_citations()` (`WRAP_UP`), so the person gets an answer from what was read. Stop,
a refusal or no turn to spare fail as before, receipts kept. Background agents do not ask
for it: their evidence is not only citations. A provider failure is `AgentFailure`, its class
name only. `agent_runtime/scripted.py` is a model that follows a script, never selectable
by configuration, so every guardrail is tested with no provider; the scorecard's "Agent
guardrail probes passing" must stay 100%. A new tool is one registry entry with its
purposes, read-only, scoped by `ToolScope` (`run_id`/`snapshot_id` for a run pinned to
one snapshot) - never a write. **What a run found is everything it read that verifies**
(`CitationRecorder.found_citations`, `AgentResult.found`), bounded only by the tool budget:
it used to stop at 24 passages, so a run of twelve calls of five had every later passage
refused when cited - a measured gap analysis lost ten citations on one ticket that way, and
a document's other source, a review's requirement and triage's hypotheses had the same cut.

**Code Factory's agents may read the snapshot with tools - off in production until measured**
(`agent_runtime/code_tools.py`, `code_factory_agents.consult`, Phase 1). With
`code_factory_agent_tools = true` (a boolean, off unless written down - development and the
hosted demo write it on, see below - accepted in production: it
spends more through the same budget and receipts and reads only the run's own snapshot),
the implementation, test and review agents of a run with a pinned `CodeSnapshot` go
through `run_agent` with six tools - list files, read a file by line window, search,
find a symbol, what depends on a file, which tests cover it - each a lookup among that
snapshot's `CodeFile` rows *of a repository of this application*: nothing opens a file,
so no path a model writes reaches the disk, and another application's snapshot reads as
no files. Each call re-authorizes `plan_drafting`. **What a run may change is unchanged**:
the same numbered files, the same `collect_changes`, the same instructions plus
`TOOL_GUIDANCE`; the work order, verification and delivery never take tools. Each read is
a note on the run under its phase and an `AgentStep` with `run` and `phase` (migration
0108); the phase's receipt is the turns' totals. The Claude runtime keeps only the last
turn's text for such an agent (`final_only`), since prose before a tool call is not the
JSON asked for. **Turn it on only after `manage.py factory_pack <app> --as <user>
[--record]`** (paid: each `benchmarks/factory-pack.json` ticket one-shot and with tools,
asked exactly what a run asks - `implementation_question` over `reference_files` - and
scored by rules: changed a target, each hand-labelled `expect`/`forbid` inside a symbol,
dependencies in front of the model, cost) says it clears the plan's bar: no fewer fixed,
no fewer checks met, at most `COST_BAR` (2x) the cost. The labels are tested against the
CarePath code, so a check cannot describe a bug that is not there; they are a proxy, and
CarePath's own suite is the proof. The scorecard's agent probes include the code tools.
**A run never pays twice for what it holds** (`ToolSpec.once`, `remembers`,
`CitationRecorder.shown_whole`/`already_read`, step outcome `repeat`, migration 0118). Every
later turn re-sends every earlier result, and a measured run read a target it was handed whole
three times (174,970 prompt tokens against 18,570 one call). So a code tool's exact repeat is
answered `REPEATED`, `read_file` of a target handed over whole points at its evidence number
(`SHOWN_WHOLE`; not for a quoting purpose, whose evidence ids differ), and lines already
returned are `ALREADY_READ`. **A repeat is still a call**: the tool runs first - authorized,
read - and only what the model is shown changes, so a grant revoked since refuses it; it
counts against the tool budget. Chat's and triage's tools are not `once`: what those models
read is measured for drift first. `TOOL_GUIDANCE` says the numbered files are in front of the
model already. Measure it with `factory_pack`, as every change to what a model reads is.

**ServiceOps triage may look past its pack with tools - off in production until measured**
(`agent_runtime/ops_tools.py`, `serviceops_triage.ask_model`, Phase 3). With
`serviceops_triage_agent_tools = true` (a boolean, off unless written down, on in development
and the demo, accepted in production), triage's one call over its evidence pack becomes a harness run with four
read-only tools: `incident_context` (another incident's neighbourhood, through the same
`evidence_pack` and `neighbourhood` the page uses), `search_published_knowledge` (the
published graph, `spend=False`), and `search_knowledge`/`fetch_source`, which serve triage
too (`tools.SOURCE_PURPOSES`) - each call held to the `serviceops_triage` rule, not
chat's. **Everything a triage tool shows the model is `redact`ed** (`tools.shown_to_model`),
as the pack always was - every word but the record ids, which the pack hands over outside
the redacted text too: `redact` read a run of digits in a UUID as a telephone number, so an
id came back half `[phone]` and could not be cited; PostgreSQL's random ids caught it. The
citations keep the source's words, since they are verified, never shown. What the tools found (`CitationRecorder.found_citations`, verified) joins the
pack as `agent_read` rows, so a hypothesis may cite it and `run_still_verified` re-checks
it on every read; a quote the model never read is still refused, the next-step rule and
the band are unchanged (an agent-read source alone is one uncorroborated source, and the
scorer withholds it), and the cache key says which way the answer was made. An
incident's **own** confirmed cause is never shown for it (`evidence_pack(...,
own_confirmed=False)`): a cause confirmed on a similar incident is a lead, the asked
one's own is the answer. No tool can start an automation. Steps are kept as `AgentStep`
rows with `triage` (migration 0109). **Turn it on only after `manage.py triage_pack <app>
--as <user> [--record]`** (paid: each incident with a cause people confirmed, newest per
incident, asked one-shot and with tools over its pack without that confirmation, scored by
whether and where a kept hypothesis cites the confirmed cause, and cost) clears the same
bar as Phase 1. The scorecard's agent probes include the triage tools.
**Its `TOOL_GUIDANCE` asks for the checks, it does not permit them** (prompt v4): Claude
Sonnet 5.5 read "You may look further" as leave to answer from the pack and never called a
tool (0 reads in 13 runs) where Sonnet 5 read four times a run; asked to check a prior
incident and the leading idea's component, it reads about twice a run and cited every
labelled cause first (`benchmarks/triage/2026-12-04T1529-claude-sonnet-5-5.json`). Other
agents' guidance written as "may" deserves the same check on Sonnet 5.5.
**Where no cause was confirmed, triage is measured against labels** (`benchmarks/triage-pack.json`,
`triage_pack --load-incidents` and `--labelled`, Phase D of `agentic-ai-next-plan.md`).
Fourteen CarePath incidents and changes, written exactly as `connectors.sync` stores a
ServiceNow import - title, the connector's header, text, at its `incident.do` or
`change_request.do` address - added once through `add_knowledge` (unchanged is skipped, a
changed pack record retired and added again; new sources rebuild the graph, which with
automatic AI on is a paid build). Five open incidents each name the record that is their cause,
with distractors: a change on another CI, one outside `ops_graph.BEFORE_WINDOW`, and a second
change before the same incident. `test_triage_labelled` holds every label to the records as
`ops_graph.plan` links them. A labelled run records the pack's digest, so it is a reference of
its own; `measure_agents` runs it labelled where nobody confirmed a cause. The labels were
drafted from the documents, not by a person.

**A code review's AI step may read further with tools - off in production until measured**
(`code_review.review_answer`/`agent_review`, Phase 4). With `code_review_agent_tools = true`
(a boolean, off unless written down, on in development and the demo, accepted in production),
"Ask AI to review" becomes a harness run
over the same material with Phase 1's snapshot tools - the review's **base** snapshot, the
code before the change - plus `read_diff` (the whole stored diff of a file this review
touches, `code_review` only, scoped by `ToolScope.run_id` to the review and its
application) and `search_published_knowledge`; each call held to the `code_review` rule.
For a review only, `read_file` hands back its window as evidence `code:<file id>` and says
so (`code_tools.QUOTING`); Code Factory reads the same file and is handed nothing to
quote. What was read (`AgentResult.read`, a knowledge passage only once verified) joins the
material, so a finding may quote it, and `judge` checks every quote against `live_texts` as
before - a quote the model never read is still refused, a requirement finding still needs
both quotes, and the page checks each again when drawn. The cached result's rubric says
which way it was made (`-agent`). Steps are `AgentStep` rows with `review` (migration
0110). **Turn it on only after `manage.py review_pack <app> --as <user> [--record]`** (paid:
each `benchmarks/review-pack.json` change - a rename, a new required argument, swapped
parameters, a requirement's bound removed, each a find-and-replace whose label is tested
against CarePath - applied to the application's CarePath snapshot as a temporary review,
asked one-shot and with tools, scored by whether a kept finding quotes a file the label names
or is the category it names, findings that do neither counted as noise; the review is removed
after) clears Phase 1's bar, with no more noise. The scorecard's agent probes include the
review tools. It also clears when it finds as many as one call with at most `NOISE_CREDIT` (a
half) of its noise - a judgement set after the first clean run, which sits on it.

**Code documentation's AI step may read the snapshot with tools - off in production until
measured** (`code_docs.describe`/`agent_describe`). With `code_docs_agent_tools = true` (a
boolean, off unless written down, on in development and the demo, accepted in production),
"Ask AI to describe components" becomes a harness run over the same material - the opening
lines of a few files of each of the largest components - with Phase 1's six snapshot tools
over the documented snapshot (`code_tools.CODE_PURPOSES`, never `read_diff`), each call held
to the `code_docs` rule, and the question lists each component's files (`agent_question`).
`read_file` hands back its window as evidence `code:<file id>` (`code_tools.QUOTING`); what
was read joins the evidence, and `judge` holds every quote, as before, to one window it
was shown, word for word in the file as it stands, and to a file of the component it
describes - now any of the component's files (`owners`), not only the ones handed over.
The cached result's rubric says which way it was made (`-agent`); steps are `AgentStep`
rows with `docs` (migration 0113). **Turn it on only after `manage.py docs_pack <app> --as
<user> [--record]`** (paid: the newest documentation's components described one-shot and
with tools through `describe` itself, nothing stored on the documentation; scored by rules
- components described, paragraphs kept, files quoted, the share of paragraphs that kept
their quotes, cost) clears the same bar. The documentation's snapshot is the pack's
reference. The scorecard's agent probes include two for it.

**A document's AI review may search the other sources - off in production until measured**
(`document_ai.review_answer`/`agent_review`). With `document_review_agent_tools = true` (a
boolean, off unless written down, on in development and the demo, accepted in production),
"Ask AI to review it" becomes a harness run under `document_review` (owner-only, its rule
held on every call) with `search_knowledge` and `fetch_source` (`tools.SOURCE_PURPOSES`),
so it can find what other sources say about the facts a document states, and read past
`MAX_CHARACTERS` by fetching the document itself. A finding still quotes the document
exactly; one may name **another source it contradicts** (`other`: source id and quote), and
`judge_other` keeps that side only when the source is one the run read and verified
(`AgentResult.found`: active, unchanged, not restricted, permitted to the owner), is not the
document itself, and the quote is in what was read and in the source exactly - otherwise
the finding is dropped (`other source not verified`), since it rests on it. The page checks
both quotes again (`still_holding`), and shows the other side as a link. The cached
review's rubric says which way it was made (`-agent`), and `panel` shows whichever is kept.
Steps are `AgentStep` rows with `entry` (migration 0114). **Turn it on only after
`manage.py document_review_pack <app> --as <user> [--record]`** (paid: each
`benchmarks/document-review-pack.json` item replaces one line of a plain-text CarePath
document **in memory only** with a value another document contradicts - audit retention, a
Sev-1 page time, a token's rotation - each label tested against the file under
`documentation/demo/docs/`; reviewed one-shot and with tools through `review_answer`;
scored on found, a kept contradiction quoting the planted text, and linked, its other side a
source the item names) clears the same bar. One call can never link. The scorecard's agent
probes include two for it.

**Code Factory's gap analysis may search for its own evidence - off in production until
measured** (`code_factory_analysis.analyse`, `gather_evidence`). Analysis is where a plan
item gets its evidence, and it was one call over what retrieval chose. With
`gap_analysis_agent_tools = true` (a boolean, off unless written down, on in development and
the demo, accepted in production) it is a harness run spending under `plan_drafting`, in a
**tool scope of its own**, `gap_analysis` (`tools.TOOL_RULES`, `rule_for`: a scope that is
not a gateway purpose chooses the tools and every call is held to the named purpose's rule) -
so it is given `search_knowledge`/`fetch_source` and the six snapshot tools while the
implementation, test and review agents under `plan_drafting` keep exactly theirs. Same
question, same numbered evidence (`numbered_evidence`), the same instructions plus
`ANALYSIS_TOOL_GUIDANCE`. A passage a source tool returns is numbered after the evidence, as
the run numbers it, and an item may cite it by that number (or its source's id) **only once it
verifies against its live source** (`found_evidence` over `AgentResult.found`): it is stored
with origin `knowledge_source`, "Found by search" (`FOUND`, `code_factory_evidence.ORIGINS`),
never as the published knowledge, with the system it came from. What the code tools read
informs and is never cited. A number it was never shown, or a passage that no longer
verifies (restricted mid-run, another application's), is refused like any citation. Each
read is a note under the phase and an `AgentStep` with the run and `analysis`; the catalog
tells it from Code Factory's own agent by phase (`Agent.phases`, `tool_purpose`). **Turn it
on only after `manage.py analysis_pack <app> --as <user> [--record]`** (paid: each ticket of
the scorecard's own answer key, `benchmarks/seeded-evidence.json`, analysed one call and with
tools through `gather_evidence`/`analyse`/`collect_items` with an empty triage, as the
scorecard asks it; scored on the planted identifiers the plan's **items cite**, against those
in what it was handed - the scorecard measures the second, free, at 100% - plus items with
evidence and cost; nothing is written but receipts) clears the same bar. The scorecard's agent
probes include three for it.

**Development and the hosted demo switch the six agents on; production does not.**
`init_local.development` writes `code_factory_agent_tools`, `serviceops_triage_agent_tools`,
`code_review_agent_tools`, `code_docs_agent_tools`, `document_review_agent_tools` and
`gap_analysis_agent_tools` as
true into `local.toml` where it does not mention them (a key written down, true or false, is the developer's), and the
entrypoint writes them in its demonstration block unless `DIGITAL_BRAIN_DEMO_AGENT_TOOLS=0`.
A configuration that names none of them - production's - reads all six as off, so a
deployment spends more only once its own comparison cleared the bar or an operator wrote
them down. That is a deliberate trade for seeing every agent at work where the money is the
developer's or the demo's, before it is measured. `digitalbrain/test_runner.py` pins all
six off, so a developer's config cannot change what the suite asserts; each agent's tests
switch it on themselves. Run with the first three on, the suite's only failures were tests
written for the one-shot path - a fake of the single call, or the off-by-default behaviour
asserted on purpose.

**Where an agent runs is said where it runs** (`agent_catalog.py`, `{% agent_badge %}` in
`templatetags/agent_badges.py`). A closed registry of the eight agents - chat, Knowledge
upkeep, code review, document review, code documentation, gap analysis, Code Factory, triage - each naming its gateway purpose, the feature
its screen needs, the setting that gives it tools, where it runs and its limits (read from
the modules that hold them). Its tools are **never written there**: they are
`registry.for_scope` for its purpose, the list the harness hands the model, and
`test_agent_catalog` holds the two equal. A badge sits beside
every control that starts one - Chat's heading, Learned, a review's AI review card, a
document's AI review, a repository's "Ask AI to describe components", Code Factory, an
incident's triage button - and opens that agent's page (`agent`) as a popup
(`data-modal`): what it does, when and where it runs, its tools with their own descriptions,
turns and tool calls, its safeguards, and the last `ACTIVITY_DAYS` of its `AgentStep` rows
here as counts by tool and outcome - never what was asked or read, which is never kept.
`agents` lists them all as one compact table - a row per agent: its name (opening its page as a popup), state, measurement, where it runs (a link) and its runs and steps in `ACTIVITY_DAYS`; what it does with why tools help (`Agent.what`/`why`); and its tools as chips, each titled with its description. Anyone who can open the application may look; nothing there starts
an agent or changes a setting. A new agent is one registry entry and a badge.
**The badge forecasts the next run from the checks the run itself makes, in its order**
(`agent_catalog.status`): Off when its feature or AI settings task is off; "Can't run" when
`ai.credential_problem` names a missing credential or this month's budget is spent (what the
button would be refused for); "One call" when the deployment's switch is off, when a Code
Factory run here would have no snapshot (`pin_repository`'s rule: Code Graph on and exactly
one indexed repository, else the ticket must name one), or when the budget's headroom pays
for one turn at the agent's usual size (`prompt_estimate`), since the harness gives a
one-turn run no tools; else On. The turn count is admission's own rule
(`gateway.affordable`, which `try_admit` calls) over `gateway.headroom`, a read without the
lock - a forecast, which admission works out again, exactly, when a call starts. **What an agent made carries an Agent tag** (`{% agent_tag application key calls %}`):
a chat answer, a drafted fix, a review's AI result, a Code Factory step and a triage run show
"Agent · N steps" when their agent made N tool calls to produce them, counted from their
`AgentStep` rows in one query per page (`agent_catalog.calls`, `factory_views.agent_calls_by_phase`)
or from the result's own count (`draft["steps"]`, a review's `tool_calls`), and nothing when it
made none - a single call to the model is not an agent at work. **Every list that shows such
a result carries it too**: Chat's conversation list (as text, `link=False`, since each row is
a link), Code Repos → Reviews, Code Factory's run rows on its home and history, ServiceOps'
incident list and runs list, Learned's decided table; and AI settings puts each agent's badge
on the task it runs under (`agent_badge_for`). **One place, one badge**: agents that start from the same control - Code
Factory's gap analysis and its own agent, Knowledge's upkeep and document review - share one
"Agents" badge (`agent_badge application "a" "b"`; "Mixed" when they differ) that opens the
agents index narrowed to them (`?agent=`), and a badge beside what its agent made counts that
result's steps inside it (`calls=`) rather than a second chip. A list view counts its rows' steps in one query
with `agent_catalog.mark(rows, field)`, which sets `agent_calls`, and the tag reads it from the
row. While chat's agent is searching,
its "Searching sources" line is labelled Agent by CSS alone (`.chat-tool::before`), so
`chat.js` is unchanged. Class names are checked against the stylesheet first: `.agent-facts`
and `.agent-list` were Code Factory's already, which is why these pages use
`.agent-page-facts` and `.agents-index`.

**How an agent measured is shown on its page** (`agent_measurements.py`, `AgentMeasurement`,
migration 0112, `_agent_measurement.html`). `factory_pack`, `review_pack` and `triage_pack`
with `--record`, and `learning_upkeep --record` (free, by use: drafted questions accepted
against undrafted, `MIN_DECIDED` before it judges), keep one row each beside their JSON
file: each way's totals as **numbers only** (`numbers_only` - no ticket, finding or text)
and the state the pack's **own** `verdict` gave (`state_of`), so the page never re-judges.
The popup draws the newest as paired bars (one call against with tools, a figure judged
better or worse by its `Figure.better`), every recorded run of the pack's main figure as a
trend with a dashed line where the model or pack digest changed - a new reference, not a
comparison - and the last `ACTIVITY_DAYS` of use from `AgentStep` (runs, calls a run, the
share that met a limit or a refusal, median call). Spend and the Cost row are shown only
where `usage_reports` is on, the rule AI costs already follows; the index carries a
"Measured" chip. Server-drawn SVG like `graph_trend.chart`. **A run's own page lists its tool
calls** (`_agent_steps.html`, `agent_catalog.step_rows`): Code Factory's agent page per phase, a
code review and a triage run - tool, the argument shape as words (`shape_text`: lengths,
numbers and ids, never text), outcome, size, time and how many were repeats - to anyone who
may open the page, since a step holds nothing that was asked or read. `manage.py agent_measurements
<app> --load <file>` keeps a record made on another machine (the folder under `benchmarks/`
names its pack), and `--forget <file>` removes one kept by mistake - its row and its file. A measurement switches nothing on: tools stay an operator's setting. **`manage.py measure_agents <app> --as <user>` checks every pack at once** (`measure_agents.py`, free): each pack's own prerequisite - the task configured, the planted files' snapshot, documentation with components, the CarePath documents, benchmark questions, confirmed incident causes - and what to set up for each one not ready; `--load-questions` copies the demo's benchmark questions into an application with none; `--run` runs every ready pack with `--record` (chat with `--routed` when Chat searching routes), then `llm_drift --record`. **A run that compared nothing is not a measurement** (`nothing_compared`: either way failed every case or had none - a pack's documents or tickets not in this application; both ways failed most cases - a provider's rate limit failed 15 of 16 chat questions both ways on the first real run; or both ways kept nothing to score - code documentation describing no component either way): every pack's `verdict` says `NOTHING_COMPARED` rather than "no better", and `--record` keeps neither the file nor the row. **Nor is a tools way that never called a tool** (`tools_unused`, `TOOLS_UNUSED`): it was one call asked twice - `docs_pack`'s first real run "failed" that way - so every pack counts its tools way's `tool_calls`. **Every record says how it was carried** (`carried_by`, `stamp`, `AgentMeasurement.runtime`): `cli`, `messages`, `messages-cached` or `openai`, read as `harness.runtime_for` reads it; a different runtime is a new reference on the trend, as a model or pack is, since the same model costs differently through each. A case's receipts are counted once and **by id** (`measuring` on every pack's `run`, `mark`, `case_receipts`, `services.RECEIPTS_WRITTEN`): `record_ai_usage` notes each receipt it writes while a pack runs, in that run's context, so a case totals only what its own calls wrote - by time alone a receipt written in the tick the next case started was counted again, and a development server in use added that person's own Code Factory calls to a measured run. Runs an hour apart start cold: the CLI writes to the hour-long prompt cache, so a rerun inside the hour reads one call's prompt back at a tenth, which a fresh ticket never does. **Every pack's cost is its receipts' amount** - the bill - never tokens priced in the pack: `factory_pack`, `review_pack` and `triage_pack` priced tokens at the input rate, which ignored the prompt cache - the CLI writes every one-call prompt to the hour's cache at twice the rate and a tool run reads most of its prompt back at a tenth - so one call read at about half its bill and tools at about 1.4x theirs, and a run that failed after it was billed cost nothing. **`--run --repeat N` (1-5) runs each pack N times** and `combine` says whether most runs cleared - two of three; a run that compared nothing counts against - since four or five cases are not a verdict. A second record in the same minute is named `-2` (`unused`), never written over the first.

**Gap analysis and code review are also replayed against real history** (`replay_pack.py`,
`github_history.py`, `manage.py replay_mine` and `replay_pack <app> --as <user> --pack
stories|fixes [--record]`, paid; QG-02 and QG-04). Every other pack's cases were written for
it. A replay case is a ticket and the change that closed it, mined from history: a merged pull
request (`github_history`: closed pull requests a page at a time up to `MAX_PAGES`, merged only,
ticket keys by regex in title, branch or body, each file read at `base.sha` and
`merge_commit_sha` - read-only, through `github_write.call`/`read_file`, so through `fetching`;
no third fetcher) or, with `--from-git <commit> --key`, a commit of this repository, read with
`git show` here only and mapped from `demo-artifacts/carepath/` to today's CarePath paths. The
ticket is the application's import, or for `--from-git` without `--app` the repository's Jira
export read as the connector reads it; its `Type:` line chooses the kind (Bug is a fix). The
Jira import is never asked where a fix is: it carries no pull request link, and adding one to
`connector_kinds.header` would supersede every record. **The labels come from the change by
rule, never a person or a model** (`labels`): files it changed that are not tests, the line
ranges it wrote in the text after it, the definitions those lines sit in, the references its
added lines name that the text before did not. A snapshot cannot be indexed at a past commit,
so each case reads an **overlay** (`overlay`): the newest snapshot of this application holding
the case's files, copied - files and relationships as indexed - into a repository of its own
with the case's text swapped in, removed with every review and step in `finally` (`remove`),
also when a case fails. **Stories** ask gap analysis exactly as `analysis_pack.ask_ticket`
does, over the code *before* the change, and score recall and precision of the files its items
cite, the definitions named and the references cited. **Fixes** put the bug back - the whole
fixed text replaced by the whole text before, one review file per changed source file, tests
not put back since a review shown removed tests has been told - over the code *after* the fix,
and count a kept finding a hit when a quote falls inside a fix hunk or names a fixed definition;
every other kept finding is noise. Verdicts are worded as every pack's (`state_of`). Records go
to `benchmarks/replay/stories|fixes/` and are kept as `AgentMeasurement` rows with pack
`replay-stories` or `replay-fixes` under `agent_measurements.GROUND_TRUTH` - **never in
`PACKS`**: one pack per agent decides its switch, so `measurements` and `latest_by_agent` read
`PACKS` only and the agent page shows replays in a "Ground-truth replays" block of their own,
numbers only. `measure_agents` checks both (the pack, a snapshot holding a case's files, for
stories the ticket imported and something published) and runs them as `replay_pack --pack`.
`benchmarks/replay-pack.json` starts with one real fix, commit 9300775 for CARE-401, as a story
and as a fix; `test_replay_pack` holds its `after` to today's CarePath file and its `before` to
the commit's parent (skipped where the clone is shallow). Two cases are a floor, not proof:
mine more before reading a verdict as one. On that story, retrieval over the code before the
fix hands analysis the consent service, not the export route the fix changed.

**Chat's agent is measured by `chat_pack`** (`chat_pack.py`, `manage.py chat_pack <app> --as
<user> [--record]`, paid): each of the application's own `BenchmarkQuestion`s, its evidence
found once as chat finds it (`seeded`, reranked where reranking is on) and asked twice through
`run_agent` - one turn, which the harness gives no tools, and chat's own turns with the turn
kept back - so only the tools differ. Scored by rules on what the page shows: a `[n]` marker
read into the run's verified citations exactly as `chat_text.source_chips` numbers them, the
expected source (`benchmark.matches`) cited, cited first, in front of the model at all, and
markers to nothing; cost and turns from the receipts the case wrote, so a run out of turns
still counts. The questions' digest is the pack, so a changed list is a new reference.
**It also asks what chat should not simply answer** (`benchmarks/chat-abstention.json`):
unanswerable questions, scored `abstained` when the answer says what it cannot establish
(`ABSTAINING`, by rule), and ambiguous ones, `clarified` when it names two of the label's
readings or asks which is meant. A label is asked only where it is true of the
application's answerable sources (`holds`: no source holds an unanswerable question's
`absent` terms, every reading is in some source), counted apart from the benchmark
questions so "Expected source cited" is unchanged, and in the digest when asked;
`--no-abstention` leaves them out. Tools that decline or clarify less than one call do
not clear the bar. The scorecard's "Abstention labels true of the corpus" holds the
labels to CarePath and must stay 100%.
With `--routed` it asks a third way, with Chat searching's model choosing the searches (see
model routing); the agent's page keeps the first two, the routed totals stay in the file.
**A chat answer's [n] names one source everywhere** (`tools.CitationRecorder.record`/
`numbered`). The page numbers the run's whole list, seeded evidence first; a search reply
used to number its passages from [1] on every call, so an answer citing a passage it searched
for was shown beside another source. Now `record` gives each citation its place in the run's
list (one already held keeps its number), `search_knowledge` and `fetch_source` write their
replies with those numbers (`ToolResult.numbered`), and a prose answer - `KNOWLEDGE_PURPOSES`
with no `instructions` - ends through `numbered`: what still verifies, every cited source
first up to `MAX_CITED`, then the rest up to `MAX_CITATIONS`, kept in the run's order and
numbered from 1, the answer's markers moved onto the new numbers and a marker to a source not
kept taken out. The turn kept back is asked over that same list, with the turns' text already
moved onto it. Agents that cite by id (triage, upkeep, review, Code Factory - whose JSON may
hold code) keep `verified_citations` and their text untouched. It changed what the model
reads - the reply numbers, and a fetched window's `[n]` prefix - so measure it the way every
such change is: `chat_pack` and `llm_drift`.

**The platform connects as a role that can only touch rows** (`database_roles.py`). The
role Postgres's image creates is a superuser - it can read the server's files, `COPY ...
TO PROGRAM`, drop anything, and is never held to row security - and the platform used to
run as it. Now the migrate step connects as that owner (`[database] user`, plus
`runtime_user` naming the role to make) and `apply_migrations` creates or corrects the
runtime role under its lock: LOGIN and nothing else - no superuser, CREATEDB, CREATEROLE,
REPLICATION, BYPASSRLS or membership of the owner - with SELECT, INSERT, UPDATE and
DELETE on every table and default privileges for tables a later migration adds. Every run
states it all again, so a privilege added by hand is undone. Everything else - web,
worker, `manage.py` through `docker exec` - reads the configuration that connects as the
runtime role (`user = "digital_brain_runtime"`, `password_secret =
"database_runtime_password"`; `password_secret` is one of two names, never a path). The
password is a mounted file like every secret, sent to the server as a SCRAM verifier
computed here, so a server logging DDL logs no password; replacing the file and deploying
rotates it. The entrypoint renders both configurations; `DIGITAL_BRAIN_DATABASE_RUNTIME_ROLE=0`
connects as the owner again (in the split, set it on every service), and an operator's
mounted file is used for both. Runtime
code must never need DDL - there is none today, and the role cannot run it.

**Row security is the second layer, under the code's own scoping** (`tenancy.py`,
migration 0091). Every table with a required application has a PostgreSQL policy,
FORCEd, reading the session setting `digitalbrain.tenant`: bound, a connection reads and
writes only that application's rows; unbound, it sees everything. `TenantMiddleware`
binds a request under `applications/<uuid:pk>/` to that `pk` before its view runs and
clears it whatever the view did; `api_auth.authenticate` binds once a token names its
application; the chat answer thread runs inside `tenancy.scoped`. So a query that forgot
its `application=` filter reads another application's row as not found and a write for
another application is refused - it does not replace the code's checks, which still
decide access, and it defends against a missing filter, never against SQL injection.
Background work is bound too: a job to its `application_id` (`jobs.run_next`), a lane
step to the row it claimed - a document, a run, a triage, a review, an index - for the
length of its work. Choosing the next row reads every application's queue, so that and
management commands, migrations and platform administration run unbound. `tenancy.UNSCOPED` names the four tables a request reads across applications
(grants, features, logos, gateway admissions) and why; `test_tenancy` fails when a new
model with a required application is in neither the policy list nor that set, so a new
table chooses in its own migration. A superuser bypasses row security entirely, which is
one more reason the platform no longer connects as one. SQLite has none: there the code
is the only layer. **A binding survives a reconnect** (`tenancy.rebind`, the
`connection_created` receiver `apps.keep_tenant`): it is a session setting, and a
connection closed and reopened inside a bound block used to come back unbound - reading
every application's rows while `bound()` still named one. `test_isolation` holds both
layers against two organizations named alike to the last level with identical text, and,
on PostgreSQL, signs in as the real runtime role through the ORM; the unbound contexts and
why each is allowed are listed in `documentation/engineering/isolation-and-recovery.md`.

**A restore is checked, not assumed** (`restore_check.py`, `manage.py verify_restore`).
Consistency any sound database passes - migrations applied, every source's digest the
SHA-256 of its text, graph rows reading back, published versions loading, every kept
original hashing to its upload (a store that does not answer is never "missing"), audit
partitions ahead - fails the command. `--record <file>` writes a manifest of numbers and
fingerprints only (counts, fingerprints over source ids and digests, published versions and
originals' SHA-256, benchmark questions found, unreadable credentials and masking keys, the
newest audit event, source and receipt) when a backup is taken; `--compare <file>` after a
restore fails on any difference, and prints the recovered data point and its own elapsed
time. A manifest is never written over. Backups, PITR and high availability stay the
operator's.

**Recovery on PostgreSQL is drilled in CI** (`revalidation/tools/recovery_drill.py`, job
`recovery`; needs Docker): point in time against a manifest, a lost server from the archive alone,
the standby promoted and the server restarted under the running application, and the previous
release's code on this one's schema. It makes and removes its own servers. **It proves the
procedure, not a deployment's times**: `revalidation/gates.json` accepts those from staging only.

**Citations are verified against live sources.** Before anything is stored or rendered,
each citation must still be active, have an unchanged digest, and its excerpt must still
appear in the source. What the model claims is not evidence. Same discipline as the quote
checking in `graph_ai.py`.

**Secrets live in files, never in the database.** `digitalbrain/configuration.py:read_secret`,
one file per provider per application, owner-only permissions on POSIX. Never environment
variables, never a database row, never an audit detail, never sent back to the browser.
`.env` accepts only `SITE_ADMIN_USER_ID`.

This rule used to end "never a form field" as well. **That half was traded, deliberately,
for self-service**: an application owner can set their own credentials on the Credentials
screen, because needing an operator for every Jira board made the platform unusable
without one. `platform_core/secrets.py` is the only thing that writes them, and what it
writes is a file with the same name, in the same shape, at mode 0600 — so every property
the rule protected except "a secret never travels in a request body" is intact, and
`test_managed_credentials.py` pins each one. The screen is owner-only, the value is never
redisplayed, and `ManagedCredential` holds who set it, when, and a digest salted with the
file name — never the secret.

**Two directories, and the operator's wins.** `secret_directory` is what a deployment
mounts, read-only, and `application_secret` reads it first. `managed_secret_directory` is
where the browser writes, must be a different directory, and is **unset by default** — a
deployment that does not configure it behaves exactly as it did before, credentials
operator-only. A credential projected from a secret manager is never overridden by one
someone typed into a form. `platform_core/secrets.py:MANAGEABLE` is the closed registry of
what can be set this way: application-scoped credentials only. `django_secret_key` and
`database_password` are deliberately absent — the process cannot serve the screen without
them, so offering to set them there would be offering to lock the platform out of itself.
A name never comes from a request: the form posts a registry key and the file name is
built from that key and the application id. The screen says how long ago each credential
changed (`secrets.changed_at`: the record's time for one it wrote, else the file's
modification time - never the value) and marks one unchanged for `ROTATE_DAYS` (90)
**Rotate**; it is a prompt and stops nothing. `deploy/secret-managers.md` is how an operator
keeps the mounted files filled from Vault, AWS Secrets Manager or Azure Key Vault; the
platform itself never connects to one.

**A shared connector folder, for demos.** `connector_secret_directory` (unset by
default) holds one file per connector named only `jira`, `git_read`, `git_write`
and `servicenow` (`secrets.SHARED_NAMES`), read by **every** application that has
no credential of its own. That deliberately gives up "one application cannot read
another's credential" for connectors, and only for connectors: model providers
are never read from it, because `AIUsage` billing depends on per-application
keys. It is consulted **last** - operator mount, then browser-managed, then
shared - and the browser never writes or clears it. Tests run with it blanked
(`digitalbrain/test_runner.py`) so a file on the developer's machine cannot
change what "not set" means.

`scripts/ai_setup.py` (run by `start-all.cmd` on a first run, or `-ConfigureAI`) asks for the
credential once on a console and writes `<provider>_default`. That file is a **template,
not a fallback**: `ai.seed_application_ai` *copies* it to `<provider>_<application id>`
when an application is created, and `provider_credential` still resolves only the
per-application name. Nothing reads `_default` at request time, so a deleted
per-application file stays an error and one application still cannot read another's
credential. Do not make it a read-time fallback — that is the whole distinction.

**The Claude CLI never uses a host login in production.** The SDK drives the
bundled Claude Code CLI, which would otherwise fall back to an interactive session
in `CLAUDE_CONFIG_DIR`. The sandbox points that (plus `HOME`/`USERPROFILE`) at an
empty temp directory and blanks the environment, so no run can inherit another
application's credential or the operator's own. This is deliberate: per-application
billing and `AIUsage` attribution depend on it. The mounted file may hold either an
API key or a `claude setup-token` OAuth token; `agent_runtime/credentials.py`
decides which variable the CLI is given, and blanks the other.

The one exception is `claude_use_host_login = true` in `config/local.toml`, a
development convenience that lets the CLI see the real `~/.claude` when an
application has no mounted Claude credential. `load_config` **refuses** it when
`mode = "production"` rather than ignoring it, `settings.CLAUDE_USE_HOST_LOGIN`
forces it off there anyway, and a mounted credential always takes precedence over
it. A missing secret with the setting off is still an error — it must never
quietly become "spend the operator's account".

**AI settings is the only place that says so**, and it is owner-only. Chat carried
the same notice and it was removed as redundant for owners, which is a deliberate
trade: on a shared development instance a viewer asking questions is not told whose
account is paying. The AI settings notice says that too, so the page cannot imply a
warning nobody sees. Mount `claude_<application id>` before other people use that
instance, rather than putting the banner back.

**Single sign-on authenticates and grants nothing** (`sso.py`,
`documentation/engineering/single-sign-on.md`). Microsoft Entra ID OpenID Connect, code flow with
PKCE, pinned to one tenant: `load_config` refuses `common`/`organizations`, and
the ID token must be RS256 by a key the tenant publishes (fetched through
`fetching`, never taken from the token), with exact `iss`, `aud`, `tid` and
`nonce`. The client secret is the mounted file `entra_client_secret`. Accounts
are keyed on tenant + object id (`SignInIdentity`, deliberately not
`ExternalIdentity`, whose rows are written by email lookups); a first sign-in
links by sign-in name only when exactly one user matches, that user is not
linked elsewhere and **is not a platform administrator** - an operator links
those with `manage.py link_sso`. `entra_create_users` (off) makes an account
with no password, no membership and no grant. Entra groups and roles are never
read: mapping them to grants would let the directory widen access without an
audited grant here.

**Provisioning creates and deactivates accounts, and grants nothing** (`scim.py`,
SCIM 2.0 at `/api/scim/v2/Users`, `scim_provisioning`, refused without the Entra
ids; bearer token the mounted `scim_token`, at least 32 characters). Entra's
provisioning service creates an account - no password, no membership, no grant -
updates its name and email, and deactivates it when the person is unassigned or
deleted, so access ends with the directory. It may touch only `ProvisionedUser`
rows: accounts it created, and one existing account matched by sign-in name
(audited `account.directory_linked`). **Never a platform administrator.** Groups
are refused, so the directory still cannot widen access; a user is never deleted,
because the audit trail and receipts name them. Each change is audited by the
non-login `entra-provisioning` account, field names only. Off by default, and a
404 while off.

**API tokens are users, not a second permission model.** `api_auth.authenticate`
returns (user, application); `api.authorize` then runs the same `access()` checks a
session request runs. Never add a token role or a token-specific permission table -
the point is that revoking a grant closes the token with no extra code. Bearer only
on `/api/v1/`, cookies only on the browser routes; accepting both would make the API
CSRF-able. Secrets are stored as a SHA-256 digest and compared with
`hmac.compare_digest`.

**A connector may import on its own, as the person who created it.** A ticket
board is stale knowledge the moment somebody moves a card, so `Connector.sync_interval_minutes`
lets an owner schedule an unattended import, run by the `connectors` worker lane.
There is no background identity: `connectors.process_next_connector` calls the
ordinary `sync` as `created_by`, which re-checks their owner grant inside the same
transaction a button press does. **Revoking the grant stops the schedule, with no
code that knows about schedules** - the same property API tokens have. A connector
whose creator is gone or demoted records why on the row and stops. The schedule
counts from `last_attempt_at`, written on success *and* failure, so an unreachable
instance waits its interval instead of being retried every tick.

**Status is part of the record, not metadata beside it.** `connector_kinds.header`
puts type, status, priority and labels into the imported body, because the digest
is computed over the stored content: with status outside it, a ticket moving to
Done read as an identical record and imported nothing. A board could be synced all
day and never show that anything had been fixed.

**Absence is not deletion unless the owner says the filter is complete.**
`connectors.prune` retires knowledge for records a connector no longer returns, and
only when all three hold: `prune_missing` is ticked, the result is complete
(`connector_kinds.complete`: a plain list at `MAX_RECORDS` is a page, not an answer;
every kind follows its source's paging - Jira's is `nextPageToken` on Cloud, `startAt`
on Data Center - for up to `MAX_PAGES` and returns a `Page` saying whether it reached
the last one; a read since a high-water mark never prunes), and no other enabled connector
shares the same `Kind.namespace` (two connectors onto one Jira with different
filters would otherwise retire each other's imports). Retiring is `active=False`,
the same supersede an updated record performs - nothing is deleted. Leave it
default-off: under `updated >= -30d`, absence means the ticket is old.

**ServiceNow is read both ways, and its dates as stored** (`sysparm_display_value=all`,
`connector_kinds.servicenow_fields`/`servicenow_utc`): names and choice labels from the
display value, every date from the stored value - UTC, written `...T14:05:00Z` - and a date
alone (`valid_to`) as ISO. Read for display only, a date came in the account's own time zone
with no offset and was taken as UTC: a Pacific developer instance's incidents opened eight
hours early. Changing it changes every ServiceNow record's text, so the next import
supersedes them all.

**Every kind pages, and says whether it read to the end.** GitHub reads up to
`MAX_PAGES` of issues (a short page is the last, counted before pull requests are
dropped); ServiceNow reads any table but `incident` to its end the same way, so a
knowledge base past one page imports; AWX is asked for page numbers and never
fetched at the `next` address it writes; Rundeck, Azure Automation and an
automation list are handed their whole list and keep up to `MAX_LISTED`, complete
only when nothing was cut (and, on Azure, no `nextLink`). Each returns a `Page`, so
`prune` holds every kind to the same "complete" rule.

**A scheduled import reads what changed since its high-water mark**
(`Connector.high_water`, `connectors.changes_since`, kinds with `incremental`:
GitHub and Jira). The mark is the newest `Record.updated` a read saw, never moved
back. A read since it starts `OVERLAP` (five minutes) earlier and goes oldest first
- GitHub `since=`, Jira a *relative* `updated >= "-Nm"` clause, because JQL reads an
absolute date in the account's own time zone - so a read stopped at `MAX_PAGES`
still read everything older than its newest. A button press always reads the whole
filter, and so does a schedule whose last full read (`last_full_read_at`) is
`FULL_READ_EVERY` (a day) old; **only a full read prunes**, and nothing changed since
the mark is an ordinary answer, not an empty filter. Saving a different filter
clears both, since the mark said nothing about the new set.

`graph/search/` and the MCP server call no model: they pass the token's user as
the viewer and `spend=False` to `graph_citations`, so source permissions apply and
no question embedding or rerank is paid for, whatever the application has switched
on (`test_api` pins it). `utility/api_chat.py` does - it is the
one API surface that spends the application's provider budget - so it is gated on
the `chat_api` feature switch. It used to be **opt-in**, unticked on the create
form through `services.OPT_IN_FEATURES`. **That was traded, deliberately, for
convenience**: a new application now starts with it ticked like every other
feature, and `OPT_IN_FEATURES` is empty but kept as the mechanism. What still
holds: migration 0036's explicit disabled row for every application that existed
before it is untouched, so no release turned it on anywhere; the person creating
an application sees the box and can untick it; and the endpoint is unreachable
without an API token an owner issues. It answers through `workbench.answer_question` and the
browser's own streaming worker - no second answering path, and no way for a
caller to choose a model or a credential.

`platform_core/utility/` holds surfaces built **on** the platform rather than
part of it. The dependency runs one way: nothing in `platform_core` imports from
it, so anything in there can be deleted without the platform noticing. Not named
`tools` because `agent_runtime/tools.py` already owns that word.

**Outbound fetches are address-checked and pinned.** `platform_core/fetching.py` is
the only place this server retrieves a user-supplied URL. It resolves first, refuses
private, loopback, link-local, multicast and reserved addresses unless an operator
named the host in `fetch_allow_hosts`, then pins the connection to the validated
address so DNS cannot change the answer underneath it. Every resolved address is validated,
and they are dialled in turn until one connects - the request itself is sent once. Pinning
to only the first used to fail every GitHub download whenever the resolver listed an
unreachable CDN address first. http/https only, no redirects
followed, 8 MB, and 20 s for the **whole** request - connect, headers and body, read
with `read1` so the deadline is checked between reads (`fetching.Deadline`); per read, a
server dripping a byte at a time held a worker indefinitely - no credentials attached. Do not add a second code path
that fetches URLs.

`code_graph_clone.py` is the one exception, and it is one because it takes no
URL. Code Graph reads a repository by cloning it: the REST path spent one
request per file against an anonymous budget of sixty an hour, so a repository
of any size exhausted the quota before it finished. The caller supplies
`owner/name`, validated by `code_graph_ingest.valid_name`, and the remote is
built against a hardcoded `github.com` - no input chooses the host, which is
what the rule above exists to prevent. The clone reads content and never runs
it: hooks are redirected to an empty directory, submodules are not followed,
and `HOME`/`USERPROFILE`/git config are pointed at a scratch directory so a run
cannot reach the operator's own git credentials. The token is written to that
scratch config rather than passed in argv, where the process list would expose
it. Do not widen this to accept a URL, and do not add a third fetcher.

**A server folder is read only inside roots an operator lists.** Code Graph's
"From a folder on this server" (`code_graph_local.py`) lets an owner or
contributor type a path, which is a browser user choosing what part of the
server's disk to read - so it exists only when `code_graph_local_roots` names
folders in the config, and is unset by default. `load_config` refuses a drive
root the way `fetch_allow_hosts` refuses a wildcard. The path is resolved before
it is judged, so a symlink is held to where it lands; a folder inside any secret
directory is refused and none is walked into; symlinks, junctions, `SKIP_DIRS`
and hidden folders are not entered. Its Browse button lists server folders (`repository_browse`) under the same rules, because a browser's own folder picker uploads files and never reveals a path. All of it is checked again when the index
runs, because the operator can shorten the list. **git is never executed in the
folder** - a working tree's own config can name programs git would start - so
the commit is read from `.git/HEAD` and the ref files as text, and a folder that
is not a checkout is pinned by its manifest digest. It fetches nothing and is
not a third fetcher. Local repositories are `provider="local"`.

**Code Factory can deliver into that folder instead of a pull request**, beside
the GitHub path rather than replacing it - the run's pinned snapshot decides
which. A local run is never handed the GitHub write token (`code_factory_build.gate`),
so every agent reads the snapshot and nothing contacts GitHub; a test pins that
with GitHub refused. `apply_local` is the local `publish`: off unless
`code_factory_local_write = true`, which `load_config` refuses under production;
approval rights required; every file checked against the snapshot before any is
written (changed or removed since means nothing is written), paths held inside
the folder and out of hidden and skipped folders, each file replaced atomically
with its line endings kept. Nothing is committed - the folder's own git decides.
`FactoryRun.delivered_to` is the folder, the counterpart of `pull_request_url`,
and Refresh re-indexes that folder.

**"This platform never runs the code it writes" has one exception, and it is
opt-in.** A folder has no CI, so `run_local_tests` runs its pytest suite after a
change was written into it: off unless `code_factory_local_tests = true`
(refused under production), only on an approver's button press, with the
folder's own `.venv` interpreter, an environment stripped to PATH and system
variables, and a five-minute limit. The verdict is stored in `FactoryRun.checks`,
where a pull request's CI verdict goes, so the Tests stage reads the same. Do not
run anything automatically, and do not use this server's interpreter. **Such a run
moves on to Refresh only once its tests pass** (`FactoryRun.tests_required`: written
to a folder, local tests on, a pytest suite declared; `refresh_gate` refuses
otherwise). A folder with no `.venv` is shown the commands that make one
(`code_factory_local.setup_steps`, from its requirements files, `pyproject.toml` or
`uv.lock`) and a button that runs them and then the tests (`set_up_environment`):
**a second, deliberate exception to "never runs the code"**, since installing runs
packages' build code and downloads from the person's index. Same gates as the tests -
`code_factory_local_tests`, an approver's press, a written change, a time limit - with
an environment trimmed to PATH, system, home/config, proxy and CA variables (no
credential variable), and the venv made by the system's Python: this server's own
interpreter is refused.

**Code Graph is read under Knowledge → Code Repos** (`code_graph.code_repositories`,
`documentation/engineering/knowledge-code-repos-plan.md`). Knowledge's tabs are Documents · Code Repos ·
Tickets · Graph · Quality · Versions, and there is no Code Graph menu item. Code Repos is
the one place a repository is added, branch-checked, re-indexed, retired or (a
"Documents only" repository a GitHub link import made) indexed for the first time;
Structure, Reviews, Documentation and a file's page open one of its repositories and
show Code Repos as the current tab. Code Repos is gated on `code_graph`, not on
`knowledge`, and each Knowledge tab on its own feature, so an application with Knowledge
off still reaches its repositories and the menu shows Knowledge when either is on. Only
navigation moved: every `code-graph*` URL, route name and the feature key are unchanged,
a Check/Refresh/Retire POST to `code-graph` still works, and the worker lane named
`code-graph` is a lane, not a screen. Code is not a knowledge source - chat and the
knowledge graph do not read it, and the page says so. Onboarding's two repository steps
route to `code-repositories`, because Remove lives there.

**The knowledge cycle is shown, never driven** (`lifecycle.py`,
`documentation/engineering/knowledge-lifecycle-plan.md`). Set up → Feed → Build → Check → Publish → Use is
worked out from records already kept, with no model: `stages` is the cycle at the top of
onboarding, above each consumer's gates (which are what Use needs; `readiness.steps` keeps
Code Factory's list because `prevalidate` narrates it); `summary` is the status strip
every Knowledge page draws above its tabs (`_knowledge_status.html`, from the nav
include): what answers, a draft ready to publish, a published version behind its sources,
origins and repositories that moved; `attention` adds those to the Overview's list as the
`knowledge` kind, for owners and contributors only. A draft is "ready" only while its
fingerprint is today's. Every stage links to the screen that acts, with its own
permission check and audit event - nothing here writes. The strip costs four queries on
every Knowledge page whatever the library's size (`test_feature_cache` holds the budget).

**An application opens on its home** (`views.application_home`, the menu's Home). It used
to redirect to Knowledge's graph, so somebody arriving met a canvas before knowing what the
application was for or that a plan waited on them. It is the Overview narrowed to one
application - `attention.items` and `attention.actions` - and the cycle onboarding draws
(`_knowledge_cycle.html`); nothing writes, every screen keeps its own URL, and
`application_for` still runs first, so no grant is a 404. **The Overview reads every
application at once**: `attention.items` used to ask each application's features,
knowledge summary, Learned inbox and watches in turn - about eighteen queries a grant, 919
at fifty. `services.prime_features`, `lifecycle.summaries`/`attention_for`,
`graphs.fingerprints`, `learning.open_counts` and `screening.attention_for` read the same
rules in bulk; measured at 1, 10, 100 and 500 grants, the page stays at 35-37 queries.
`OverviewAtScaleTests` holds the count flat and each bulk reader equal to the one it
replaces. Only setup, for an application that has not finished it, is still read one at a
time - and only for the first `attention.SETUP_DETAIL` such applications; the rest get an item
that says setup is not finished, since the page shows `MAX_ITEMS` at most. Reading every one
took the Overview to 1.5 s at 500 applications (`manage.py bench_overview`, which builds 1, 10,
100 and 500 applications in a throwaway database and reports p50/p95/p99 and queries for an
owner and a viewer).
What still grows with applications is rows, not queries: at 500 an owner's page spends 12 ms in
the database and 71 ms building 4,004 rows, half of them applications and grants
(`revalidation/tools/profile_queries.py --time 10,100,500`).

**A list costs the same however many rows it draws** (`test_lists_stay_flat`): a list that narrows
its sources with `only()` names every field its rows read, `source_library.TAG_FIELDS` included. Two
missing ones made the incident queue 125 queries a page, now 25.

**The look is one cascade layer, loaded last** (`static/enterprise.css`; `@layer legacy, redesign,
enterprise` in `tokens.css`). A rule there beats the two below it whatever its specificity, so a
lower layer's media query is repeated there where it is still wanted. White across the top is the
platform, navy down the side is where you are (`workspace_menu.html` over every application,
`application_menu.html` in one: its name and place, its modules, then the organization tree).
Brand colour means "you are here" and the one filled button a screen has; lists are rows, not
cards; a status is a word beside its colour. New rules go in that file and use its tokens, and a
changed screen is photographed by `test_desktop_gallery` (`REVALIDATION_EVIDENCE` names the folder,
`GALLERY_ONLY` the screens) over `desktop_fixture`'s synthetic workspace - look at the picture,
since a test of geometry cannot say a page reads well. An application drawn twice is one in view:
the gallery counts distinct ids, with links and rows apart (`test_gallery_count`).

**A home reads its facts once**: `readiness.Facts`, `lifecycle.held` and the request's grant are
handed down rather than read again by each card, 64 -> 49 queries for an owner and 47 -> 38 for a
viewer. `test_overview` holds both; a new card takes them, it does not query again. The Overview's
list reads where each application stands for anyone, and what moved at its origin only for somebody who
can act on it (`lifecycle.summaries(acting=)`).

**Finding an application is a list, never the whole tree** (`shortcuts.py`,
`ApplicationShortcut`, migration 0132, `static/switcher.js`). The topbar's "Find an
application" (Ctrl+K) is a GET form onto `/applications/`, which the script turns into a
combobox over that same page; both read `applications_for`, so a revoked grant leaves
recents, results and counts at once. A visit to a home records it recent; Pin is a plain
POST. The Overview draws pinned and recent applications as rows - what each answers from, how old
that is and what it waits on - and links the rest, and the sidebar tree
folds a product's applications into one link past `TREE_APPLICATIONS`. The home shows
freshness (`lifecycle.freshness`) and **one** next task, worded for what the role can do,
with the cycle folded below. `test_browser_desktop` holds nothing to be wider than the
window, unnamed, unreadable or cut at five laptop and monitor sizes, in Chrome and, where
installed, Edge, and no control past the edge of its own table: a new main screen belongs in its
`SCREENS`. The incident queue must show at least `LEAST_ROWS` before anybody scrolls - one full row
and six compact at 1024x576, a laptop at 150%, in Verdana too - so what is added above it at a
short height has to come off something else there.

**Looking after knowledge is work with a name and a date** (`stewardship.py`, `value.py`,
`health_views.py`, migration 0133; Knowledge health, linked from the home and Quality). A
document nobody confirmed or replaced for `REVIEW_DAYS` (180) is due a check: an owner or
contributor gives it to somebody who can change it **and open it** (`SourceReview`, one
open a source, audited `knowledge.review_assigned`/`_confirmed`), it is an Attention item
for them, "Still correct" or a newer version ends it, and offboarding hands it on. Being due
changes no answer. "What rests on this" (`source-impact`) lists what cites the references a
source defines, the benchmark questions expecting it and the incidents linked to it;
`/impact/` finds a component or service across the applications whose ServiceOps a person
may open, each read under its own tenant. Handover is owners' only. **A shared name
is a possible link, never a fact** (`identity.py`, `ComponentIdentity`, migration 0136): it is
*confirmed* only when both applications recorded the same repository or catalogue id for it, and
two different ids say the name means different systems. That decides a label and nothing else. **Unknown is never
zero and never a pass**: a check with nothing to read says so. **Time saved exists only
where an owner recorded how long the work took before, now, over how many, and how it was
measured** (`TaskBaseline`, audited): minutes are outcomes a person accepted - a Helpful
answer, an accepted idea, an approved plan, each counted once - times that difference, and
work that takes longer now counts against it. Never estimate one. Each count stands
beside what it is out of, work nobody timed is named, and a timing older than `BASELINE_DAYS` (180)
still counts but is marked out of date. `/health/` sums the same
measures over permitted applications, at most `MAX_APPLICATIONS`, and says what it left out.

**The kinds of source are a registry** (`source_kinds.KINDS`: Documents, Code Repos,
Tickets, Automations, Learned, like `services.FEATURES`). Automations (`automation_library`)
lists records whose header says `Type: Automation` - `ops_graph.typed`, the operations
graph's own test - shown only where some were imported, read-only for anyone who may open
Knowledge; running one stays ServiceOps → Run automation, owner only. Learned is `last`: drawn
after Versions, since what use taught comes back once the cycle has run. Each `Kind` names its feature, page, icon, the
`knowledge_view`s its tab is current on, how to count it and when its tab shows; the
Knowledge tabs (`workspace.source_tabs` in `knowledge_nav.html`) and the cycle's Feed stage
are drawn from it, so a new kind is one entry and its own page - no navigation code. It
is a way of reading, never of storing, and each kind's page keeps its own queries and
checks. Code is the one kind with `feeds_graph=False`: the knowledge graph never reads it.
The refactor was held to the tabs rendering byte for byte as before.

**A version is checked before it answers** (`release.py`, migration 0103). Publishing
used to refuse only a version whose evidence changed; now every publish - the Versions
table's "Check and publish" popup (`graph-release`), the old `action=publish` form,
`graphs.publish_revision`, `rebuild_demo.py` - goes through `release.publish`, which
checks the version against the one that answers now, by rules, with no model. **Hard**
checks refuse whatever the reason: a source changed or retired since it was built, a
quoted relationship whose quote, digest or source no longer verifies, a source since
restricted. **Soft** checks compare with the published version, never an ideal: fewer
benchmark questions found or a lower MRR (or unscored against a scored one), AI that took
answers away (AI that added nothing is said, never failed - a check that warns on every
version trains people to override it), a source the published version read and this one
does not, more documents below Ready, a larger share of AI proposals refused or outside
the ontology. A soft failure publishes only with a typed reason (`REASON_LENGTH`), kept
on `GraphRevision.publish_reason` and in the `graph.published` audit event beside the
failed checks' keys. With nothing published only the hard checks run, and a version is
never compared with itself. Every saved version is checked after its benchmark
(`benchmark.run_after_save` → `check_after_save`, never failing the save) and the report
stored on `GraphRevision.release` under `RULES_VERSION` - a report the strip, Versions and
Attention read, never a verdict: publishing always checks again. The scorecard's "Release
check probes passing" stages each outcome in a rolled-back savepoint and must stay 100%.

**A version publishes itself only if an owner said so** (`release.auto_publish`,
`KnowledgeGraph.auto_publish_by`, migration 0105, the bar on Versions). Off by default;
only an owner switches it (`graph-auto-publish`, audited `graph.auto_publish_on`/`_off`).
After each saved version's check (`check_after_save`), the newest version publishes
itself - through the same `publish` a button runs, as that owner, audited as
`graph.published` with `automatic` - only when every check passed, hard **and** soft,
against a version that answers now, and the version was scored on the benchmark.
Anything less stays a draft, and `auto_publish_note` says why on Versions. The first
version is always a person's: with nothing published the soft checks never ran. The
authority is the owner's grant, re-read each time, like a connector's schedule: an owner
demoted, removed or deactivated (offboarding included) stops it, audited
`graph.auto_publish_stopped`, and it stays off until an owner switches it on again.
Without the release check it must not exist.

**Published knowledge may be mirrored to Git, one way** (`mirror.py`, `KnowledgeMirror`,
migration 0121, the "Mirror to Git" card on Versions). The database stays the record and
nothing is ever read back. Off until an owner names a repository (`code_graph_ingest.valid_name`),
a branch under `github_write.BRANCH_PREFIX` (default `digital-brain/knowledge`) and a folder
(`knowledge-mirror`, a plain POST, audited `mirror.on`/`.off`/`.changed`). Then each
published version is one commit of `<folder>/versions/v<N>/graph.json`, its `README.md` -
the release check's labels and outcomes, counts, sources, every relationship with its quote,
labelled structural or AI-inferred - and `<folder>/index.md`; code documentation added to
knowledge is `<folder>/code-docs/<repo>/snapshot-<n>.md`, through `code_docs.markdown` over
`checked_ai` and traceability narrowed the same way. **Only what may leave, leaves**, read
against the live sources at commit time (`shareable`): nothing outside `answerable()`, nothing
with `access_principals` set, nothing the personal-data scan flagged or a person marked, no
node or relationship read from those, and no relationship that fails `release._citations`'
rule - the README counts each, naming none. A check's detail, who published and a typed
reason stay here; commit messages carry the version and counts only. `release.publish` and
`code_docs.add_to_knowledge` enqueue `knowledge_mirror` (graph lane, one attempt) inside their
transaction, so a rolled-back publish - the scorecard's probes - asks for nothing. The job
re-reads `enabled_by`'s owner grant (lost: off, `last_error`, audited `mirror.stopped`),
commits every published version above `last_version` in number order, `MAX_VERSIONS` a run,
audits `mirror.committed` (version, sha, files), and on failure writes `last_error` - the
class and, for a refusal, its words with the token taken out - for the next publish or
Mirror now to retry. A version published after a higher one was mirrored is not
back-filled. It commits with the `github_write` credential through `commit_files` (the git
data API: a tree on the head, a commit, the branch moved without force - `fetching` now
allows PATCH for that one call; a missing branch is made from the default one), which keeps
the prefix rule, `safe_path` and `MAX_COMMIT_BYTES`. The credential is offered on Credentials
once a mirror exists. A demonstration reset keeps the mirror and counts again from v1.

**What use teaches comes back as candidates, never as knowledge** (`learning.py`,
`LearningCandidate`, migration 0104, Knowledge → Learned). Rules - never a model - build a
candidate from four records already kept: a Code Factory run delivered after an approved
plan with every check concluded and passing (a change record), a verdict that confirmed a
cause from triage's own citations (an incident learning), a complete answer that cited
nothing (a gap), and an answer its asker marked wrong ("Wrong answer?" on a chat answer, a
`data-modal` page of its own, `chat-report`). What a model wrote is quoted as what the plan
or triage said. A rejected plan item is deliberately not a signal: a judgement, not a fact.
Nothing is knowledge until an owner or contributor accepts it, audited
(`learning.accepted`/`.rejected`): a change record or incident learning goes through
`add_knowledge` - masking, the scan, restriction - under `LEARNED_PREFIX`
(`learned://<kind>/<id>`), which `code_knowledge.derived()` excludes from requirement
evidence beside `DERIVED_PREFIX`, so the platform never cites its own output as proof of
itself; a question becomes a `BenchmarkQuestion` only with the source it should cite, so
the release check gets harder to pass as the application is used. Each signal is a
nullable one-to-one, which is "offered once" (a rejection is remembered) and how a
withdrawn signal shows: a retracted verdict retires its accepted learning
(`serviceops` calls `withdraw`), and a conversation removed by its owner or chat retention
blanks its question whatever was decided, so the inbox never keeps what retention removed.
**Questions people asked are shown to owners and contributors, without who asked** - a
deliberate trade, said on the page and the report form; the inbox and its tab are theirs
only (`Kind.writers`), and a question the personal-data scan flags is never copied (a
report with one is refused). `collect` reads at most `BATCH` signals a kind from
`WINDOW_DAYS`, when the inbox is drawn and from the maintenance lane every
`COLLECT_SECONDS`, which keeps the Attention item true. New tables after 0091 secure
themselves through 0091's `secure` under a `SECURED` list `test_tenancy` reads. The
scorecard's "Learning loop probes passing" must stay 100%.

**A Learned question may be drafted by an agent, which proposes and never decides**
(`learning_draft.py`, Phase 6 of the agentic plan). On a waiting gap or wrong answer an
owner or contributor presses **Draft a fix** (a plain POST, `action=draft` on `learned`,
synchronous): a harness run under the `knowledge_upkeep` purpose - its own AI task, owner
or contributor with knowledge write, seeded on for a new application like every task, and
configured in AI settings for one made before it (`drafting_problem` says so in place of the
button) - with `search_knowledge`/`fetch_source` (`tools.SOURCE_PURPOSES`), each call held
to that rule, seeded with what `workbench.retrieve` finds unpaid and keeping a turn back
(`wrap_up`). The reply is judged by rules (`judged`): a proposed source counts only when
the run was **shown** it (`AgentResult.citations`, verified), it is answerable, unchanged
and visible to the person, and the quote is in its text exactly - naming the right source
without having read it is a guess and is dropped; otherwise a note of what is missing,
quoted as what the AI said and dropped if the personal-data scan flags it. It is stored on
`LearningCandidate.draft` (migration 0111, nullable, with `drafted_by`/`drafted_at`),
audited `learning.drafted`, steps kept as `AgentStep` rows with `candidate`; **it is never
knowledge or a benchmark question**: it pre-fills "Should cite", and `accept` still takes
the person's own value, noting `accepted_as_drafted`. `shown` checks it again when the page
is drawn, a changed, retired or restricted source reading as no longer holding. Measured by
use, not a pack: `manage.py learning_upkeep <app> [--days]` (free) counts drafted questions
accepted, and with the drafted source, against questions decided with no draft. The
scorecard's agent probes include it.

**A rule only adds a check** (`rules.py`, `KnowledgeEntry.rules_by`, migration 0106).
An owner marks a source - a coding standard, a security design, a control matrix - as
rules, on its source or document page (`knowledge-rules`, audited `knowledge.rules_on` /
`_off`); "Convert again" carries the mark. Its statements are read by rules, never by a
model: a numbered rule heading (with its section, so a "must" in it is the same rule), a
table row starting with an identifier, a prose line that says must, shall or never. Each
is quoted from one line and shown only while that line is unchanged in an `answerable()`
source, like a citation. Code Factory's plan review shows the ones that apply to the
ticket and plan (`for_run`): BM25 over each rule's section, at least `MIN_SHARED` shared
terms, and nothing under `RELATIVE` of the best, so a reviewer sees what clearly applies
rather than a checklist. A rule never approves, refuses, relaxes a gate or grants
anything; a person still decides the plan. The scorecard's "Rules" aspect holds the
ranking to `benchmarks/rules-pack.json` (the coding-standard rule each seeded ticket
breaks, labelled from the gaps document): shown and first recall, quotes verified 100%,
and rules shown on tickets that break none. Three labelled tickets are a floor, not
proof - add to the pack before widening it to code review or triage.

**Business capabilities are an organization's map, kept by rules and people**
(`capabilities.py`, `capability_views.py`, migration 0120). An organization's
administrators keep an L1/L2/L3… hierarchy (`Capability`, the organization's
Capabilities page, `organization-capabilities`: add, edit, move, retire, CSV import - all
or nothing - audited `capability.*`); it is the first edit screen at organization level
and, like the rest of the tree, opens no application. An owner maps an application to the
capabilities it serves (`ApplicationCapability`, SECURED; Settings → Business
capabilities, audited `application.capabilities_set`). **Only the mapping changes what AI
extraction reads**: `capabilities.refresh` writes the mapped capabilities and those under
them to `Application.capability_names`, and `ontology.with_capabilities` adds a
Capability type, `realizes` and `supports`, and the names to the prompt, with
`-cap-<digest>` on the rubric and a `capabilities` key in the fingerprint - **only when
the list is non-empty**, so an unmapped application is byte-for-byte the prompt, rubric
and fingerprint it had (`Ontology.plain`; `test_capabilities` pins it). It is read with
the application row (`ontology.for_app`), so the Knowledge strip's query budget holds. A
rename or retirement of a mapped capability is a new list: the next AI run reads again,
answers paid for under a list stay cached under it. A source's capability is a person's
choice (`KnowledgeEntry.capability`, audited `knowledge.capability_set`, carried across
"Convert again" and re-imports), else the rules' (`detect`: the source's own title and
headings name one capability, file-name separators read as spaces, `MIN_SCORE` and
`MIN_MARGIN` ahead of any rival, a parent beside its child being the child), else the
application's only mapped one; never a model. **Ranking by capability is off unless an
owner switches it on** (`KnowledgeGraph.capability_ranking`, audited): a stable sort that
puts the question's capability's sources first within each group - direct matches, the
walk, the expansion - in `graph_ai.citations_from` and after `fuse` in
`workbench.retrieve`; nothing named, or nothing tagged, is exactly the order before. The
scorecard's "Capabilities" aspect holds tagging to `benchmarks/capability-pack.json`
(fourteen labelled CarePath documents) and measures ranking off against on: on, both MRRs
rose and some questions ranked worse, which is why it stays an owner's choice. **Searching
across applications widens nothing** (`portfolio_search.py`, `/search/`): only
applications `applications_for` returns and `access(..., "knowledge")` passes, each
searched as itself under `tenancy.scoped` with `spend=False`, narrowed by portfolio,
product or capability, audited with counts only. It is not on the token API, since a
token is bound to one application. Deleting an organization removes its capabilities.

**Graphify is used for its deterministic parts only.** `code_graph_graphify.py`
calls `graphify.extract.extract` (Tree-sitter AST, cross-file calls and
inheritance) on text the clone already read, in a scratch directory of its own;
`graph_quality.themes` uses its Leiden clustering and hub labels. Its semantic
pass (`graphify.llm`) must never be called: it spends a model under Graphify's
own key, which bypasses per-application credentials and `AIUsage`, and its
edges carry no quote for `graph_ai` to verify. A Graphify failure degrades a
snapshot to partial, never to no snapshot.

**Code review compares a change with its snapshot, and reads it like indexing
does** (`code_review.py`, feature `code_review`, the Reviews tab on Code Graph).
The base is always the repository's latest `CodeSnapshot`. Working changes in a
folder are re-read through `local_sources` inside today's roots - git is still
never run, so "changed" means "different on disk from what was indexed", and the
page says so. A branch or pull request is read with the same clone indexing uses,
and one GitHub compare call (`github_write.call`, so through `fetching`) names the
files it touches against its merge base with the snapshot's commit; only those are
compared, so a branch behind main does not read as undoing main, and a merge base
other than the snapshot is said. A missing file counts as removed only when the
head was read completely. The changed files' head text is kept
(`CodeReviewFile`) so a quote from the change stays checkable after the branch
moves. The checks by rule (reach through the import graph, routes and symbols
added or removed, source with no test, requirement passages from
`code_knowledge`) call no model. The AI review (purpose `code_review`) runs only
on a button, on the code_graph worker lane as whoever pressed it; every finding
quotes the diff, a dependent file or a requirement, a `requirement` finding must
quote both a requirement and code, any quote not found exactly drops it, and each
quote is checked again against the live text when the page is drawn. Results are
cached in `DocumentAIResult` (task `change`) by the digest of what the model read.
Nothing is posted to GitHub.

**Reverse-engineered documentation is never requirement evidence for its own
code** (`code_docs.py`, feature `code_docs`, the Documentation tab). It is written
by rules from one snapshot - Python models by `ast`, routes as indexed, components
as Graphify's Leiden clusters, traceability through `code_knowledge.links` - and
every section is labelled read from code, inferred, verified reference or
AI-written (purpose `code_docs`, on a button, every paragraph quoted and checked
against the file). It becomes a knowledge source only when someone adds it, under
`code-graph://<repository id>`, retiring the one before it (`active=False`).
`code_knowledge.references` excludes that prefix (`DERIVED_PREFIX`), and with it
every code-to-requirement link Code Factory and Code review use: a description
derived from the code cannot show the code meets a requirement. Chat may cite it.
A demonstration reset removes these entries with the code graph they came from.

**SharePoint reads as the application, not as the user.** `sharepoint.py` uses
app-only client credentials, so the app registration's grant is the boundary. Under
`Sites.Read.All` an importing user can obtain documents they could not open
themselves - a deliberate deployment choice, stated in the Sources panel. Do not
quietly widen it, and prefer `Sites.Selected` when asked; it needs no code change.

**A link is just a document.** `link_sources.py` records a pending `Document` and the
worker downloads it; conversion never learns URLs exist and MarkItDown is never handed
one. Keep it that way - the offline conversion subprocess patches `socket.connect` to
raise, and that guarantee is worth more than the convenience of fetching inside it.

**The converted text is the record; the original file is optional.** Citations verify
against `KnowledgeEntry.content`, so that is never dropped. `keep_original_documents`
(on unless written down as false, accepted in production) decides the uploaded file:
when off, `processing.remove_original` deletes it **on commit** of a successful
conversion and sets `Document.original_removed_at`; name, size, SHA-256 and
`conversion_report` (a PDF's pages and the ones with no text, read in the extractor
subprocess before the file can go) remain. A failed conversion always keeps its file.
"Convert again" is owner-only, needs the original, and goes through
`processing.supersede`: unchanged text keeps its entry, changed text retires the old one
(`active=False`, document released - the one-to-one allows one) and carries a
restriction over. A failed re-conversion leaves the document ready on its old text.

**Originals may live in a bucket** (`originals.py`, `[originals] store = "s3"`; `"disk"`
is the default and exactly the old file). Same key as the disk layout
(`<prefix>/<organization>/<application>/<id>.quarantine`), every read, write and delete
through `originals.store()` - nothing else touches the path. The scanner, the extractor
subprocess and the integrity check are handed a **local file**: for a bucket a private
copy (mode 0700 directory) removed when the block ends, so the extractor still makes no
network call. The keys are the mounted files `originals_access_key_id` and
`originals_secret_access_key`; botocore would otherwise take credentials, a profile, an
endpoint override (`AWS_ENDPOINT_URL_S3`), proxies and a CA bundle from the environment,
so `originals.connect` states every one (an isolated session, an explicit endpoint -
AWS's for the region when none is named - `proxies={}`, `verify`), and `test_originals`
plants each and checks the request botocore would send. The endpoint is the operator's,
like Redis's host, not a user-supplied URL, so it is not a `fetching` path; production
refuses one that is not https. Bucket failures are `StoreUnavailable(OSError)`: a
missing object is a missing file, and a bucket that does not answer is **never** read as
"upload it again" (`documents.original_stored` returns None, and conversion fails with
"not answering" so Retry works). `manage.py move_originals [--check]` moves disk
originals in after their recorded SHA-256 matches, removing each from disk only once the
bucket returns the same bytes. The entrypoint renders the table when
`DIGITAL_BRAIN_ORIGINALS_BUCKET` is set (the compose files name `digital-brain-originals-prod`,
region `DIGITAL_BRAIN_ORIGINALS_REGION`), and warns at start when the two key files are not
mounted; development uses `digital-brain-originals-dev`, so dev and production differ in
the bucket and nothing else.

**OCR is local and says which text it read.** Off unless written down; the entrypoint
writes it on (`DIGITAL_BRAIN_OCR=0` leaves it off) and so does the development config, so
both read scans the same way. `ocr = true` (with
`tesseract_path` if Tesseract is not on PATH; the Dockerfile installs it) makes the
extractor subprocess render each PDF page that has no text layer with pypdfium2, read it,
and read `.png`/`.jpg`/`.tif` uploads. Images are refused without it. Tesseract is handed
a file and makes no network call, so the subprocess's socket patch still holds. Each
page read that way is headed `## Page N (read by OCR, C% confidence)` in the text itself,
so a citation from it says so too. At most `MAX_OCR_PAGES` a document, which is
equal in `processing` and the extractor and tested; over it the document fails rather
than half-reads. A page under `LOW_CONFIDENCE` makes the Source check's "Readable text"
missing: text read badly is the one case where a quote can verify exactly and still be
wrong. `documentation/demo/docs/08-quality-samples/` holds scans and broken documents to
try it on (`documentation/demo/tools/quality-samples.md` says what each shows). The
scorecard reads them with the rest of `docs/` and skips only those the converter
refuses without OCR.

**Questions, answers and sources are screened, by rules** (`screening.py`, migration 0123;
AI settings → Screening). One pipeline at three points: a source as it is stored
(`masking.stored`), a question before it is stored or sent (`start_answer`,
`answer_question`), an answer as it is kept. Personal data in a question is masked under the
owner's masking policy and tagged PHI/PII; instruction-like text (`injection`) and a toxicity
lexicon tag and count; an owner's own filters - a phrase or a bounded regex (`pattern_problem`
refuses nested repeats, back-references and look-arounds) - tag, mask or refuse a question,
audited; a **watch** only counts and puts an Attention item up past its daily threshold.
Only the check's name is kept (`screening` JSON, `ScreenCount` a day), never the text.
Nothing here refuses a source or lifts a restriction.

**Each tool call says whether the answer used it** (`tools.mark_used`, `AgentStep.used`,
migration 0124): true when the answer cites something the call returned, by its run number or
source id; false for a call that returned something nobody cited, or nothing; null for one
that never ran. Read from the answer's text, never stored. The agent page shows the used share.

**Answers can be marked Helpful; models are compared in numbers** (`leaderboard.py`,
`ChatMessage.rating`, migration 0125). Helpful is a plain POST that toggles and is audited;
Wrong is the existing report. "Models compared" on AI settings: answers, helpful, reported
wrong, cost an answer from receipts, newest `AgentMeasurement`s - never a question.

**The MCP server has six read-only tools** (`api.py`, `mcp_tools.py`): graph search, triage
brief, `fetch_source` (answerable and permitted only), `search_code` (newest snapshot of each
repository), `incident_context` (triage's own pack), `release_status`. Each runs `access` for
its feature as the token's user, calls no model, and a failure is a tool result.

**An operator may name outside MCP servers; agents read them as untrusted text**
(`agent_runtime/outside_tools.py`, `[[mcp_servers]]`: name, url, tools, purposes, argument;
credential the mounted `mcp_<name>`). Only the tools written down are offered, to the purposes
named (`configuration.MCP_PURPOSES`), each call re-authorized and sent through `fetching` -
not a third fetcher. A reply is cut, withheld whole if `screening.injection` flags it, and
handed back labelled as outside text with **no citations**: never evidence. None configured
is exactly the registry; tests blank it.

**Embeddings may run on this machine** (`[local_embeddings]`: a fastembed `model` and the
absolute `path` it was downloaded to). Then an application with Embeddings on embeds locally:
`local_files_only`, no credential, no gateway, no budget, and **no receipt, because nothing is
billed** - not a paid call recorded as free. Vectors are keyed `local:<model>` at their own
size, and indexed by pgvector like any other (`vector_index`). fastembed is not locked; an
operator installs it.

**Owners may define agent profiles of chat's agent** (`profiles.py`, `AgentProfile`,
migration 0126). A name, instructions, and a subset of chat's tools; chosen when a
conversation starts. `ToolScope.allowed` only narrows `for_scope`; the instructions frame
the question as the owner's (`framed`), so chat's prompt, numbering and checks are unchanged.

**An owner may choose how answers read; every answer is measured by rules** (`tone.py`,
`AIConfiguration.style` on Chat conversation, `ChatMessage.tone`, migration 0127). None, the
default, asks the model nothing new; plain, formal or brief frames the question with one
line (`tone.framed`), so measure it with `chat_pack` and `llm_drift` first. Each answer
gets words, sentences, reading ease, hedges and, under a style, whether it fits and why not
- numbers only, on AI settings and the chat agent's page.

**Content moderation is an optional model check that only tags** (`moderation.py`, purpose
`moderation`, seeded off on the small model, migration 0128). Switched on, each question is
asked of it as its asker, through `invoke_ai` (gateway, budget, receipt), after masking;
categories outside `CATEGORIES` are dropped, and a flag is a screening tag and a count,
never a refusal. Any failure is no tag.

**Code Factory may revise once** (`code_factory_build.revise`, `code_factory_revise`, off
unless written down, on in development and the demo, accepted in production). Files the
change review rejected go back to the implementation with its reason added to their intent,
then everything is reviewed again, finally. Measure with `factory_pack` before relying on it.

**Usage is never silently zero.** A missing or malformed token count is an error, not a
free request — providers bill for calls whose usage we failed to parse. See
`agent_runtime/usage.py`. Multi-turn answers record one receipt per model turn, each keyed
on its own provider request ID. **A receipt says how many turns it bills** (`AIUsage.turns`,
`TurnUsage.turns`, migration 0117): one wherever a request can be keyed, the CLI's
`num_turns` for a Claude CLI run, which reports a whole run's usage once. Count turns with
`usage.turns_of` or `Sum("turns")`, never by counting receipts - every CLI run with tools
read as one turn that way, in the packs, the agent pages and `digitalbrain.agent.turns`.
**A CLI run that ends in an error result keeps its bill** (`claude_runtime.billed`,
`claude_agents.error_bill`/`BilledFailure`). The CLI ends a failed run - an API error, an
output limit - with an error result that still carries the run's usage, then exits non-zero;
only `error_max_turns` was read, so a live Code Factory run that failed after 16 s of turns
left no receipt. An agent run raises `usage.Billed` (the harness writes the receipt, then
fails as before); a one-shot call raises `BilledFailure`, a `ValidationError` carrying the
usage, so `invoke_ai` writes the receipt and every caller sees the same refusal. A result
whose usage cannot be read fails as it always did.

**A cached prompt token is a prompt token, priced at the cache's rate** (`ai.cost`,
`usage.claude_cache`, `AIUsage.cache_read_tokens`/`cache_write_tokens`, migration 0115).
`claude_usage` used to fold Anthropic's cache reads and writes into the input count at the
input rate, because `AIConfiguration` has no cache rate: a read billed at a tenth was
charged whole and a write billed at a quarter more was charged short - so a budget could
start a call it could not pay for. `input_tokens` is still every prompt token, so every sum
of it means what it meant; the receipt now says how many of them the cache served and
wrote, and prices them from the entered input rate: a write `CACHE_WRITE` (1.25x; an
hour's, which the usage names in `cache_creation`, `CACHE_WRITE_LONG`, 2x), a read the
model's `cache_read_share` - a tenth on Claude, `CACHE_READ` names the cheaper ones (Opus
and Sonnet 5.5 a twentieth, Fable and Mythos 5.1/5.2 a fortieth), and a model that is not
Claude the whole rate, never below the bill. Cache counts beyond the prompt are refused,
and they are part of a receipt's replay identity. Every Claude path reports them - the
CLI caches what it sends, one-shot and agent alike - so **admission reserves a Claude
prompt as written to the cache** (`gateway.prompt_rate`): the most it can cost. OpenAI's
automatic caching is still charged at the input rate: over the bill, never under it.

**Traces carry ids and timings only, and are off by default** (`telemetry.py`, an `[otel]`
table naming an OTLP/HTTP collector; https in production, its credential the mounted
`otel_authorization`). Three things are spans: a request (`TelemetryMiddleware`, first in
`MIDDLEWARE`: method, the route's *pattern*, status, request id, application id), a lane
step that did work (`run_lane`; an idle step is dropped by `drop_idle`) with the job kind,
and a paid call (`gateway.admitted`, from the first try for a slot to its release:
purpose, provider, model, wait, outcome, and an `ai.receipt` event per receipt - provider
request id and token counts). **What a span may say is the closed registry
`telemetry.ATTRIBUTES`**; anything else is dropped, so a prompt, answer, source text, name,
URL or query cannot reach a collector by accident. Exceptions are their class name, never
their message. No context is read from incoming headers or sent with outgoing calls, and
the global tracer provider is never set (the MCP SDK traces through the API, and records
nothing). The exporter is written here over the SDK's encoder because the OTLP package
merges headers, certificates and a CA from `OTEL_EXPORTER_OTLP_*` whatever it is given.
One attempt per batch and one warning per five minutes when the collector is down; the
batch queue drops rather than grows. A log line inside a span carries its `trace_id`. With
no table the SDK is never imported. Do not add an attribute to the registry that a person
or a model wrote.

**Metrics ride the same table and the same exporter** (`metrics.py`; `metrics = false`
turns them off alone, `metric_interval_seconds` sets the push, 60 by default). Rates,
errors and durations of requests (until the view returns, the route *pattern*, a stream
marked `streamed`), lane steps that did work, admission waits, admitted calls, answers
(question to end, by mode and outcome), receipt tokens and spend; gauges for each lane's
waiting work, oldest age, dead jobs and heartbeat age, calls in flight, answers streaming.
**Every admitted agent run is measured by the harness** (`harness.measured`): its duration
by purpose, provider, mode (`tools` or `one_call`) and outcome (`harness.OUTCOMES` -
answered, wrapped_up, turn_limit, refused, stopped, failed; a person's Stop is `stopped`
even with text kept), the turns it sent, and each tool call by its registry name and step
outcome. A run admission turned away reports nothing here - admission's own metric does -
and a metric that cannot be recorded is logged, never fails the run.
**What an instrument may carry is the closed registry `metrics.INSTRUMENTS`**, a subset of
`telemetry.ATTRIBUTES` with two more rules: nothing new on every call is a label (request
id, response id, token counts - those are trace attributes), and only spend carries an
application id. Gauges that read the database are read by the maintenance lane
(`observe`) and held for the reader, so one process reports them. Histograms are bucketed
in seconds at `metrics.SECONDS`; exemplars are off, temporality cumulative, and every
SDK default an `OTEL_*` variable could change is stated. **Each process reports as its
own `service.instance.id`** (`telemetry.INSTANCE`, a random id, so it names no host):
without it a web and a worker exported identical series and the collector kept the
last - two processes recording 100 tokens each read as 100 in Prometheus. The dashboard's
route pattern is "", reported as `/`; `unmatched` means nothing resolved.

**This has run against a real collector and Prometheus**
(`deploy/observability/`: collector 0.120, Prometheus 3.2). `compose.local.yaml` runs both
on a development machine; `docker-compose.observability.yaml` adds them to a deployment,
the collector serving https with a certificate from the Postgres CA (`otel-certs` copies
only its own key) and the entrypoint rendering `[otel]` from `DIGITAL_BRAIN_OTEL`
(host:port); `docker-compose.observability.scale.yaml` points the worker and sandbox at
it. Prometheus names an OTLP metric with dots as underscores, seconds as `_seconds`, a
counter's `_total` - and an **attribute by its dotted name**: `lane` arrives as
`digitalbrain_lane`. The rules once selected `lane=` and `objective=`, which no series
carries, so the queue and records alerts could never fire; `slo.label` now writes every
label from the registry, `test_slo` checks every selector's metric and labels against
`INSTRUMENTS`, and CI's `slo-rules` job runs `promtool check rules` and `promtool test
rules deploy/observability/slo-rules.test.yml`, which makes each alert fire from series
named as they really arrive (and fails on the old rules).

**Service levels are a registry, checked against records or ruled on metrics**
(`slo.py`, `manage.py slo [--check] [--json] [--rules]`). *Records* objectives - answers
end complete (a Stop is neither), a complete answer ends within `ANSWER_SECONDS`, a job
starts within `START_SECONDS` of falling due (one still waiting past it counts now), a
job ends done rather than dead - are counted from rows the platform keeps, over
`WINDOW_DAYS`, so they need no collector; `--check` fails a judged one below target, and
fewer than `MIN_EVENTS` is reported, never failed. The maintenance lane counts them every
`READ_SECONDS` for the `digitalbrain.slo.events` gauge and a `slo_status` log line.
*Metrics* objectives - no server error on a non-streamed request, a page under
`PAGE_SECONDS`, a paid call admitted rather than busy, an agent run that ends with an
answer rather than failed or out of turns (`agents_answer`, 95%; a Stop and access that
ended are neither), intake, graph and import work fresher than `QUEUE_SECONDS` - are Prometheus rules with multi-window burn-rate alerts,
generated from the registry and committed as `deploy/slo-rules.yml`; `test_slo` fails when
the two differ, so change the registry and regenerate, never edit the file. The synchronous
chat path writes its answer when it ends, so it reads as instant in `answers_in_time`.

**Audit events and receipts are kept until a deployment says otherwise**
(`retention.py`, `[retention]`). Nothing removes either by default - a trail and a bill
are records, not caches. `audit_days` and `usage_days` set windows, and `load_config`
refuses less than six years of audit trail (2,192 days, for HIPAA's documentation rule,
§164.316(b)(2)) or 400 days of receipts (the budget's month, a year's comparison, a late
invoice); 0 keeps everything. The maintenance lane deletes oldest first, `BATCH` rows a
statement and at most once an `INTERVAL`, so a first run against years of rows is many
short deletes rather than one lock on a table every request writes to, and logs counts,
never rows. Do not lower a floor to make a test or a disk happy.

**On PostgreSQL the audit table is partitioned by month** (`partitions.py`, migrations
0092-0093). The swap copied no row: 0092 built `(id, created_at)` concurrently and
validated a check that every row is older than a cut-over; 0093 renamed the table
`_history`, put a partitioned table with the same columns and Django's names under the
old name - so the release before kept writing to it - and attached the history for
everything before the cut-over, in milliseconds. A `_default` partition takes a row no
month was made for, so a write never fails. Making or dropping a partition is DDL, which
the runtime role cannot run, so `partitions.ensure` runs as the owner: in
`apply_migrations` on every deploy, and `manage.py partitions` for a schedule. It makes
`MONTHS_AHEAD` months, moves rows out of the default, and drops a partition only when
`audit_days` is set and every row in it is past the window - what the purge would delete
anyway. The maintenance lane warns (`partitions_short`) and `partitions --check` fails
when fewer than `MIN_AHEAD` months are made or the default holds rows. **`AIUsage` is
deliberately not partitioned**: PostgreSQL enforces a unique key across partitions only
if it includes the partition key, and the receipt key is what records a provider request
once - partitioned, the same request could be recorded again in a new month.

**The browser never renders model Markdown.** Streamed text is inserted with
`textContent`; finished messages are replaced by a server-rendered fragment from the
`chat_text` filter. That filter escapes first and deliberately produces no links. Keeping
one implementation is the point — do not reimplement it in JavaScript.

**Progressive enhancement is a contract, not a nicety.** Every chat control is a real
`<form method="post">` that works with JavaScript disabled and lands on the synchronous
path in `workbench.answer_question`. `static/chat.js` only intercepts. The synchronous
path stays tested and stays in the codebase.

**What somebody typed and has not sent is in no address** (`chat_views.chat_draft`,
tracker E26). The home's question box was a GET form, so unsent words were in the URL,
the browser's history and any log that keeps addresses. A box that starts a question
elsewhere is a POST to `chat-draft`: access is asked again, Chat is drawn with the words
in its composer, and nothing is written, counted, logged or sent until Send.
`chat.js` then puts the address back to `chat?new=1`, so a refresh drops the words.
`?q=` fills the composer only with one of the page's own starters (`chat_starters`);
any other text there is ignored. A new way to hand text to Chat posts it here.
`test_chat_draft` holds this with and without script, in Chrome and Edge.
**The words do reach this server, and the pages say so**: Home's line says Open in Chat
sends the draft here and Send asks, and the composer says a refresh clears it
(`#draft-note`, shown by `chat.js` alone, since without script a refresh posts it again).
Never write "nothing is sent". `test_draft_traces` starts the real server under waitress
and uvicorn, ends a marked draft eight ways - shown, refused, too large, an error - and
reads its output, event log, database, decoded sessions and exported telemetry for it. A
proxy's log is the deployment's to check (`deploy/README.md`).

Popups obey the same rule. `static/modal.js` turns any `<a data-modal href="…">` into a
dialog by fetching that href and lifting `<main>` out of the response — so the target
must always be a page that renders and submits on its own, and no view has a
"fragment mode". With JavaScript off the link simply navigates. A redirect in the POST
response means the view accepted it; a response at the same URL is a re-rendered form
with errors and replaces the dialog's contents. Native `<dialog>` is not decoration:
`style-src 'self'` forbids writing `style.top` from script, so its own centring and
focus handling are what make a popup possible at all.

**The CSP is pinned by a test.** `platform_core/middleware.py` sets it and
`test_security.py` asserts the exact string. `connect-src 'self'` exists for the chat
EventSource. No `unsafe-inline`, no external origins.

**Features are a registry, chosen at creation.** `services.FEATURES` is the single list;
`available_features()` filters it to what can actually be switched on. Adding one line
there puts a checkbox on the create form, a row on the Features screen and an entry in
the nav, with nothing else to change. A missing `ApplicationFeature` row means enabled,
so only unticked features are written. A feature switched off raises `services.FeatureOff`
(still a 403, and only after the grant was read, so nothing about an application someone
cannot open leaks): `views.forbidden` says it is switched off, and offers an owner Features,
where the generic page told the owner to ask an owner for access.

**What an application is for is the switches, not a field.** The create form asks
"What is this application for?" - Engineering (`code_graph`, `code_factory`), Operations
(`service_ops`) or Both - and `services.PURPOSES` turns the answer into those rows; only
the shared features are checkboxes. `services.purposes(app)` reads it back from the switches,
so changing sides is ticking features on the Features screen, which groups them by
`FEATURE_AREAS`. A caller that posts no purpose, or an unknown one, gets Both: a bad value
must never switch everything off. Onboarding (`readiness.all_steps`) shows the shared
connector question, then each purpose's gates on one page; `readiness.steps` stays exactly
the Code Factory list because `prevalidate` narrates it.

Knowledge stays a shared feature - triage cites runbook passages from the published
knowledge graph - and is called **Knowledge** in every application
(`services.knowledge_label`). An Operations-only application used to call it "Runbooks",
which beside ServiceOps' own tabs read as the same product twice; it holds documents,
tickets and automations, not only runbooks. ServiceOps' execution page is **Run
automation**, so it does not repeat a Knowledge tab's name.

**One graph screen, two stores** (`ops_graph.map_layer`, `graphs.operations_shown`).
The operations graph had a screen of its own - ServiceOps' Graph, then "Operations map" -
and beside Knowledge → Graph people read the two as two knowledge graphs. **That was
traded, deliberately, for one screen**: where ServiceOps is on, Knowledge → Graph's Map
lays the live operations graph (`explorer_data`, which leaves out a record that no longer
verifies) over the version shown. It is a drawing; the stores do not merge - the knowledge
graph stays versioned and publish-gated, the operations graph live and built by rules, and
neither reads the other's rows. They meet on what both hold: a record or a runbook
passage's document is the Map's node for that knowledge entry, and a component or service
the Map's node of that kind and name, so each is drawn once; symptoms, assignment groups
and records imported since are added, marked `operations`. Its links are marked
`operations` (a verdict also `confirmed`), drawn dotted (a verdict green), one line a pair
naming every rule that joined it, and a pair the Map already joins is left to the Map. The
layer is on the published and the newest version only - today's incidents beside an old
snapshot would read as what it knew - and the page says so on an older one; one filter
hides it whole. `serviceops-graph` checks the same grants and redirects to the Map
(`?view=map`), and an incident's "Show on the graph" opens it on its node (`?record=`).
The incident page's "Around this incident" stays, drawn on the server, for script off.
A failure in the layer is logged (`operations_layer_failed`) and the Map drawn without it.

**Connector kinds are features too** (`connector_github`, `connector_jira`,
`connector_servicenow`). Onboarding's connector question writes a row for every kind, so
"answered" differs from "not asked" (where every kind is still allowed). A kind switched
off is not offered, 404s on add and edit, and `sync` refuses it - which stops its schedule
with no code that knows about schedules. The Credentials screen lists only what the
application uses, and always lists a credential that is set so it can be cleared.

**Every level of the tree can be disabled and deleted by a platform administrator**
(`hierarchy.py`, the console's Structure page per organization). Deleting an
application used to have no screen - `manage.py delete_application` was the only way.
**That was traded, deliberately, for an operator who runs the platform from the browser**,
and three things hold it in place of "no screen". First, only a platform administrator,
and everyone else gets a 404 rather than a 403. Second, deleting is the second of two
steps: it is offered only for a level that is already disabled, and the name must be
typed exactly. Third, it is refused while anything under it is in flight - runs, indexes,
reviews, conversions, a streaming answer, an admitted paid call, a running job. That
check is made under a lock on the application rows, the lock `gateway.try_admit` takes.
It is allowed in production too.

**Disabling is reversible.** Organization, portfolio, product and application each have
their own `active` flag. An application is live only while all four are on
(`policy.LIVE`, read by `applications_for`, the gateway, connector scheduling and the
graph lane), so turning a parent back on restores exactly what was on. A disable fails
the work still *queued* under it, which has cost nothing, with `hierarchy.STOPPED`. A
step already running finishes, and its next paid call is refused. A schedule just waits.

**Deleting is not reversible, and it leaves a tombstone.** What the applications hold is
removed deepest first. Every level's row stays, with `deleted_at` set and hidden by
`LiveManager` (`objects`; `everything` sees it), because two kinds of record outlive it:
audit events name the organization (a real foreign key, kept six years) and `AIUsage`
receipts name the application. **Neither is ever deleted with what it describes** - the
command used to delete receipts, and no longer does. The slug is freed. Files go after
the commit: originals (a bucket that does not answer is counted in a `.files_left` audit
event) and credential files in the managed directory only. Each act is audited as
`<level>.disabled`, `.enabled` or `.deleted`.

Administering the tree still grants nothing: the Structure page shows names, states and
counts, and links no application. `manage.py delete_application <id> --confirm-name
<name> --as <admin>` remains the host's tool. It runs `hierarchy.delete` without the
disable step and also accepts an organization administrator.

Both the create form and the Features screen post a hidden `features_declared` marker.
An unticked checkbox is simply absent from a POST, so without the marker "every box off"
and "this caller never mentioned features" are the same bytes — and the second must not
silently disable everything. With the marker the checkboxes are taken literally.

**Two people review a change — unless a deployment says there is only one.**
`review_plan` refuses a plan approved by its own author, so whoever starts a run
cannot wave it through. **That was absolute and is now a setting**, traded
deliberately for the same reason the secrets rule was: an instance with one
operator deadlocked at the review gate, and there is no way out of it through the
UI — `change_grant` will not hand out `can_approve` to someone who lacks it, so a
single owner without the flag cannot even create a reviewer. `allow_self_approval`
is now **on unless written down as false** (`configuration.self_approval_allowed`) -
a second deliberate trade, because most instances are run by one person and the
off default made every new one deadlock first. Two-person review is
`allow_self_approval = false`. `load_config` **accepts** it under
`mode = "production"` where it used to refuse it. It is the one flag of the three that does; `claude_use_host_login` and
`allow_demo_reset` are still refused there, and the difference is intentional —
those spend somebody else's money and delete somebody else's work, while this one
only records a weaker fact about a change. It is not silent where it counts:
`ChangePlan` stores the approver, so a self-approved plan says so in the audit
record. The review screens used to carry a warning too; **that was removed,
deliberately**, because on a one-person instance it told the only reviewer the
same thing on every plan. The audit record is the part that must stay. `deploy/entrypoint.sh`
renders it explicitly, **on** by default; `DIGITAL_BRAIN_SELF_APPROVAL=0` writes
`false` where two people really do review every change.

For the same reason the create form's "Grant this owner Code Factory approval
rights" box starts **ticked**. An owner born without `can_approve` could never hand
it to anyone, so every reviewer an application would ever have had to exist before
it did. Holding the flag is not self-approval - `review_plan` still refuses an
author's own plan unless `allow_self_approval` is set.

Onboarding follows the same setting. With it on, `readiness.steps` does not ask for
"A second approver" - a step a one-person instance could never tick - and reports
only the case where nobody holds approval at all, as "An approver".

**Creating an application never widens access.** `views.create_application` writes the
portfolio, product, application, owner grant and feature rows in one transaction, but
the org admin who creates it still gets no access to it: `policy.applications_for`
requires an explicit grant, and `test_security` pins the 404. The create form's
"Also grant me owner access" checkbox records a real grant rather than implying one.

## Personal workspaces and the sample

**A personal workspace is asked for, never inferred** (`personal.py`, `Application.personal_to`/
`personal_kind`/`simple_view`, migration 0137). Where `personal_workspaces = true` (off unless written
down, on in development, accepted in production), a platform administrator - who could make the four
levels by hand - is offered **Start with my notes** and **Explore the sample**; anybody else is
told whom to ask (`may_create`). Never draw one from a single grant, a demonstration setting, development
mode or a role. One press makes organization, portfolio, product, application and owner grant in one
transaction, every paid AI task off, and a second press finds the first. `test_runner` pins the setting off.
**`simple_view` is how a page is drawn, never who may open it**: Home, Library, Conversations and Map
first, everything else under More, each screen keeping its own check. `NothingLostTests` follows every
link of both views and fails on a page or an action only the full one reaches. Its Home shows what waits
on this person (`attention.items(cycle=False)`), never setup or publishing. An owner switches it for any
application (`application-simple`). The full workspace draws as it did, the Library's columns included
(`?columns=all|brief` asks for either). Personal styling is scoped `body.personal`/`body.presenting` at the
end of `enterprise.css`. A source has **one** current state (`source_library.source_state`), "waiting" says
so when no intake lane is beating, and chat's starters come from readable sources alone (`personal.starters`).

**The simple view's words and sizes are one set** (`test_desktop_nine`, Chrome and Edge). **Find files**
filters the Library, **Find a passage** searches the words in sources, **Open draft** hands words to
Conversations unsent, **Send** asks. Headings are 24 to 28 px, nothing is under 13, one button a screen is
filled, and what is pressable never moves as names or counts arrive. The Library lists every file once, narrowed
by `?state=` and `?origin=` beside `?q=` (`of_standing`, by the rules `source_state` draws with); two sources of
one name say what differs (`tell_apart`). An answer that is passages is drawn from its own citations
(`chat_views.lay_out`), only while they are what the stored answer says, in the order answered. The Map
measures each name before painting it and leaves one out rather than lay it on another: `canvas.paintedLabels`
holds the boxes, which is what the tests read. The full workspace draws as it did.

**A citation opens its source at the passage** (`reading.py`, `source-read`): the address names the answer
and which citation, never the words, and only its asker's answer marks anything. Managing a source is the
page it always was, behind Manage.

**Presenting is enforced here, not by a stylesheet** (`presenting.py`, `PresentingMiddleware`).
While a session presents, `policy.applications_for` and `organizations_for` hold the person's sample and
nothing else, and a route outside `ROUTES`/`SAMPLE_ROUTES` is a 404: **a new page is not shown while
presenting until it is named there**, so ask first what it reads. It is the session's state, the session key
changes on the way in and out, and nothing of theirs is written. The sample is three fictional notes put
through the real ingestion, graph, release check and retrieval, and is ready only once its own question was
answered (`prepare`); restarting deletes only an application marked as that person's sample. The Kyoto
script is `templates/demo_script.html`. **A step of the walk is ticked by what happened** (`presenting.said`,
`found_again`): the suggested question once answered with its passage, a new note once it was found, never by a
page that was near it; nothing asked is kept. `revalidation/tools/demo_rehearsal.py --out <folder>` walks it
against a real server with every outside connection refused, timing pages and pauses apart; it never stands
in for a person.

**A popup's "Saved" is kept for the page it leads to** (`PopupMessagesMiddleware`): `modal.js` follows the
redirect once to learn the address, and that reading used to use the message up.

**The launcher opens one browser tab, once ready** (`start-all.ps1`, `scripts/runtime-common.ps1`): when
started by a person, also when already running, never with `-NoBrowser` or redirected output. It opens
nothing when nobody can sign in yet, and prints the address when the browser will not open.
`DIGITAL_BRAIN_OPEN_WITH` names a stand-in for tests; `revalidation/tools/launcher_drill.py` runs the whole
thing in a folder of its own, some steps in a real console (`console.py`); `--cold` downloads everything.
It names four steps and which one failed, offers Enter to try again (`start-all.cmd` loops on exit 4), and
asks for an account wherever there is none. Asked of a script, with nobody at the window, it asks nothing.
**What a program prints inside a function that returns a value is returned with it**, unseen: send it to
`Out-Host`, and put what must be read before an answer in the question itself (`bootstrap_admin`).

## People and access

**The user ID and password sign-in is the way in that always works**, with or without
Microsoft. Nothing here may make it depend on SSO, and there is deliberately no
"fallback only" switch and no guard on the last password account. Everything below is
added to it.

**An authenticator app is optional per person, except for a platform administrator**
(`authenticator.py`). **That was "never forced" and is now required for platform
administrators, deliberately**: an administrator can disable and delete any level of the
tree. Their password still signs them in - the way in that always works is unchanged - but a
session a password started for an administrator with no app is held to the Authenticator
screen (`RequireAuthenticatorMiddleware`, `REQUIRED_KEY`, only `authenticator` and `logout`
open) until one is added, and they cannot remove their own. Microsoft sign-in is not held:
the directory runs its own check. The flag is set only by the password sign-in, so
`force_login` in tests and sessions from before the change are not held.
RFC 6238 by hand (SHA-1, 30 s, six digits, one step of drift), each code accepted once
(`last_step`). The seed is sealed with Fernet under an HKDF key from the mounted Django
secret key, opened with `SECRET_KEY_FALLBACKS` too, so rotate by keeping the old key as a
fallback (the mounted `django_secret_key_previous`): replacing it outright makes every seed unreadable. Ten recovery codes, stored as
digests, shown once. A correct password for an enrolled person is held in the session
(`PENDING_SECONDS`) until `sign_in_code` accepts a code; a wrong code is an axes failure,
and `MAX_TRIES` (3) is under axes' five so the person is sent back to the password before
the lockout page. Microsoft sign-in skips the step. A lost phone: a recovery code, the
person page's removal (never for a platform administrator), or `manage.py
remove_authenticator` on the host.

**Owners invite; organization administrators decide who joins** (`invitations.py`). A
member of the organization is granted at once; anyone else is an `Invitation` waiting on
Members. Approved, an account is admitted, and someone with no account gets a one-time
link (`LINK_HOURS`, digest stored) to make their own - the password is theirs. The
inviter's owner and approval rights are checked again at approval and when the link is
used. An owner who administers the organization approves by inviting.

**Offboarding names a successor** (`offboarding.py`, the person page). The successor -
already a member of each organization, never the acting administrator - becomes owner
of everything the leaver owned (approval carried, never lowered) and administrator of
what they administered; the leaver's connectors in those applications import as the
successor; automatic AI refresh is stopped, not moved, because it spends as whoever
switched it on; then disable and token revocation as a disable does.

**Access can end on a date, and owners review it** (`access_review.py`). A viewer's or
contributor's grant may carry `expires_at`; `policy.applications_for` stops reading it the
moment it passes (in the same filter as the user, so the same join), and the maintenance
lane's `expire_due` revokes it, audited as the non-login `access-expiry` account - paused,
never misattributed, if a person holds that name. An owner's grant never expires. Owners
confirm their Access list every `REVIEW_DAYS`; confirming changes no grant.
`policy.CAPABILITIES` is what the screens say each role can do; `test_access_review`
holds it to `workbench.access` and `application_for(owner=True)`.

**Administration is seven pages and opens no application** (`console.py`): Overview
(what needs attention - no administrator, nobody owns, stale lanes, dead jobs, service
levels below target, lockouts, reviews due - as counts and links, then spend by
organization), People, Organizations, Sign-in and security, Operations (`queue_status`
and `slo` in the browser), Settings and Audit, as `platform_tabs.html` on each.
Platform administrators see every control-plane event in the audit log
(`services.control_plane`) and who holds which grant, names and roles only.

**Which way in people use is counted in the database, not inferred** (`usage_surface.py`,
`UsageCount`, migration 0122, PS-03). Metrics go to a collector the console cannot read,
and the audit trail missed the triage API and wrote a browser `chat.answered` beside every
non-streamed API question, so neither could say whether a dedicated screen still earns its
cost. `count(app, surface, action)` adds one to a row a day per application, surface
(`SURFACES`: browser, rest, mcp, chat_api, triage_api, automation_api) and action
(`ACTIONS`) - a number, never who asked or what. It is called **once, where each use is
accepted, by the code that knows its surface**: REST search, an MCP tool call (not the
handshake), the chat API (streamed or not), the triage API, an automation invoked through
the API, and in the browser a chat question (sent, streamed, edited or regenerated - in
`chat_views`, never in `workbench.answer_question`, which the API shares), a triage
pressed and a Code Factory run started. A refusal counts nothing. It never fails or slows
its caller: an `F()` update in a savepoint of its own, a create that lost the race adds
to the winner's row, and any error is logged `usage_count_failed` by class name. The table
is SECURED like every table with a required application, and goes with an application
deleted. Administration → Operations shows `report()`: the last 30 days by surface - uses,
share, applications, against the 30 before - and no application's name. The request
metric carries `surface` too (`digitalbrain.surface`, from the route's **name** through
`surface_of`, so a closed set; SCIM is `provisioning`). A new way in is a `SURFACES` word,
a `ROUTE_PREFIXES` row and one `count` where it is accepted.
`documentation/engineering/surfaces-and-integrations.md` says what each surface is for,
how to connect an IDE over MCP, the Teams and Jira pilots over the chat API (one token, a
user, no new permission model; not built) and how to decide from these counts.

## Graph lifecycle

Generate → draft → publish. The background worker keeps the **structural** graph current for
free; **AI enrichment calls a model only for a requested run**, carried on
`KnowledgeGraph.requested_model/_provider/_by` and cleared once consumed, so a rebuild can
never repeat a paid call - and automatic enrichment, on by default (see "Every version is
built with AI" below), is what requests one when sources change. A rebuild does reuse
cached answers, which costs nothing. Every run saves a `GraphRevision` as a draft.

**A running build touches its row; a person can stop it** (`graphs.rebuild`,
`KEEPALIVE_SECONDS`, `STALL_MINUTES`, `stop_generation`). `rebuild` holds a
`keepalive.KeepAlive` on its own claim (`status="building"` and its fingerprint) for the
whole build, through the opaque provider call, so a quiet row means a dead worker: the stall
window is three minutes, where it had to outlast the fifteen-minute extraction timeout and an
application whose worker died stayed locked that long. Stop (owners and contributors, on the
run card, audited `graph.generation_stopped`) fails the row with who stopped it; the run
notices between model calls (`enrich_graph`'s `should_stop`), never inside one, and saves no
version. Answers already paid for are cached, so the next run reads them free.

**The run card shows counts, never an estimate** (`graph_progress.py`, `KnowledgeGraph.progress`,
migration 0138, `_graph_progress.html`). A call is opaque but a run makes one a passage, so
`enrich_graph(on_progress=)` says how many it reads, has read, reused and leaves for later, and the
card draws its steps and a bar from those. The row holds numbers and a step's key, never a source's
title, and somebody with hidden sources is shown the step alone. It is swapped in place
(`data-live`); when the run ends `data-live-ends` loads the page again, or offers a link to a reader
who is exploring the graph.

`graph_snapshot(app_id, version=None)` resolves to the **latest published** revision, never
the working graph. Chat and Code Factory both go through it. No published revision is an
error, not a silent fallback to a draft. A conversation may still pin a specific version.

**A Code Factory run requires a published graph.** `evidence_for` used to swallow that
error and return no evidence, so a run without a graph quietly produced a plan whose items
cited nothing — a list of confident findings a reviewer cannot check, which is the one
output this pipeline must not make. It is refused in three places because they are three
different moments: `start_run` refuses at the button, `execute` re-resolves it before
spending anything because a revision can be withdrawn while a run waits in the queue, and
the plans screen replaces the form with the reason rather than offering a button that can
only fail. All three say it in the same words, `NO_GRAPH`.

**A model that cannot be reached is refused at the button too** (`ai.credential_problem`,
the one check behind `code_factory.model_problem`, `graphs.claim_generation` and the
Generate form). A run whose plan-drafting model had no credential used to queue, fail on the
worker and say "stopped unexpectedly" while onboarding listed the missing credential; a
graph generation the same. `start_run` refuses, the plans screen shows the reason in place of
the form, Generate pre-selects Structural only when the saved model has no credential, and a
claim with a model is refused. `provider_credential` raises `ai.MissingCredential` (still an
`ImproperlyConfigured`) whose message names the provider and Credentials, never a file;
`ai.failure_message` is how a run, chat or triage shows it rather than a generic fault.

A published graph that matches *nothing* is a different thing and still runs:
`graph_citations` returns an empty list for it and raises only when there is no graph, so
letting it raise fails exactly the case that should fail. The run says so, and the thin
evidence shows on every item it produces.

Neither path checks the live fingerprint — answering from a published snapshot is the point.
Safety comes from per-edge verification instead: active source, matching digest, exact quote.

**Sources are checked before a graph is built, and the check only suggests.**
`source_quality.py` scores each *document* (not typed records, not imported tickets - a
Jira ticket keeps `ticket_quality`) on a fixed rubric with no model, stored on
`KnowledgeEntry.quality` with `QUALITY_VERSION`; a stale version is re-run on read and
kept, and `manage.py check_sources` fills existing rows. Ready needs 80 **and** no check
missing outright. `source_map.py` reads the set `graphs.sources_for` would build from -
references defined and mentioned, table values keyed exactly as `build_graph` keys value
nodes - cached per `graphs.fingerprint`, shown as the Check sources popup, one line on
Sources and a warning on Generate. Nothing here ever disables Generate or leaves a
source out. Both read tables through `graphs.walk`, the walk `build_graph` itself makes:
**do not give either its own table parser**, or a finding will disagree with the graph.

**What a document is decides what it is judged against** (`document_types.py`). A closed
registry like `ontology.TYPES` - business requirements, ADR, runbook, postmortem and
sixteen more, plus Other - each naming the title words, document-number prefixes,
sections and table columns that identify it, and the checks its content must pass
(required sections, numbered requirements, a rationale and measure column, vague words
quoted by line, a timed timeline, owned actions...). It types a document from **its own
content** - title, headings, tables - and only weakly from the file name, because people
name files any way they like; no model, so the same text always gets the same type and
says which lines chose it. Only a document's **own** number counts - the first in its
opening - never one it cites (a release plan listing TST-CAREPATH-002 is not a test plan);
a `Document: … Version: … Owner:` control line is not a title, and nor is the first of
several top-level headings; one heading answers for one section. Nothing clearly ahead (`MIN_SCORE`, `MIN_MARGIN`) is **Other**,
judged by the source check alone: a confident wrong type would judge a document against
the wrong list. It is stored inside `KnowledgeEntry.quality` beside the source check as a
**separate** "Content check" score, so the source check's six checks and verdict are
unchanged. An owner or contributor can set the type (`KnowledgeEntry.document_type`, a
registry key or blank, audited); a person's choice always wins, survives "Convert again",
and the page still says what the rules would have chosen. `REGISTRY_VERSION` re-runs
stored results like `QUALITY_VERSION` does. The scorecard types every CarePath document
against `benchmarks/document-types.json`, as uploaded and with its title and file name
removed - the second is the honest measure of reading content rather than names.

**AI may help with the type, never above the rules** (`document_ai.py`). Two purposes,
both through `ai.invoke_ai` (grants, `budget.check`, an `AIUsage` receipt), both cached in
`DocumentAIResult` by text digest and rubric so the same text is never paid for twice -
a refused verdict included - and neither reads a source `answerable()` excludes.
`document_typing` (seeded on, like every task - see "Every AI task starts on") is asked only where the rules
say Other with low confidence and no person set a type: after conversion in the worker,
charged to whoever converted it, or by an owner's or contributor's "Ask AI what it is".
The model picks one registry key and quotes the lines that show it; a key outside the
registry, Other, no quote or **any** quote not in `KnowledgeEntry.content` exactly leaves
it Other. An accepted type is `quality["type"]` with `source="ai"` and its quotes, which
`source_quality.ai_named` checks against the text again every time the check is worked
out; content checks then judge it as that type. A person's type still wins.
`document_review` (seeded on, like graph generation: it spends only on an owner's button)
judges clarity, testability, contradictions and gaps for the current type; a finding whose
quote is not in the text is dropped, and the card sits beside the Content check as advice
and never changes its score. Both are plain POST forms. Measure a prompt or model change
with `manage.py typing_pack <app> --as <user> --record` (paid, one call per item of
`benchmarks/typing-pack.json`: documents the rules leave as Other, labelled by a person).
Prompt 1 named a type for two of seven Other documents - an on-call handover that
mentioned "the deployment runbook", an overview from its index tables; prompt 2
(`TYPING_VERSION`, part of the cache key) took precision 77.8% -> 100% at recall 87.5% on
claude-sonnet-5. It was tuned on those same fifteen items, so treat the pack as a floor,
not proof, and add to it before trusting a new model. Those figures are the registry-1
pack: registry 2 types four of its CarePath documents by rule, so the pack was rebuilt
(twelve items, four of them a type and eight Other) and has not been re-measured. Its
recall now rests on the four written items alone - more are the first thing to add.

`walk` promotes a wholly bold first row under a blank header to the header - how
MarkItDown writes a Word table whose header row is not marked as one. Stored text is
untouched, so digests and quotes are too; the generator is `structural-v2` so every
structural graph rebuilds once, as a draft. On CarePath it named 400 values that were
"column N", added 8 cross-source joins, and took graph MRR 0.709 -> 0.716 with two
questions ranked higher and none lower. A `**Label** | value` front-matter table is not
promoted and not flagged.

**A reference is a node, drawn and never cited** (`references.py`, `graphs.structure`,
`structural-v3`). A structural graph used to join two documents only through a table value
under the same column with the same text, so CarePath - whose documents name BR-05 in
sixteen places - drew as 28 separate pieces. Now each line naming a reference (BR-05,
NFR-03, ADR-0002, CARE-431: `references.REFERENCE`, standards and severities excluded)
links to one shared `reference` node, `defines` where `references.definitions` finds it
defined (a row whose first cell it is, a heading it starts, a numbered list of it) and
`cites` otherwise; a ticket defines its own keys (`own_keys`: the title's and its `Key:`
line's). CarePath became one piece of 38 documents and four quality-sample islands. The
source map reads the same module, so its "connected" and the graph agree. **Reference edges
(`"reference": true`, `graphs.is_reference`) repeat a line its section or record edge
already quotes, so nothing that ranks reads them**: `graph_ai.prepare` and the in-memory
expansion skip them, `graph_store.derive` gives them no text (so `RowsGraph` and `statistics`
never see them), and `code_knowledge.references` and `ops_graph`'s runbook passages skip
them. The scorecard holds every rank and citation to what it was. A generator bump moves
every fingerprint, which arms automatic AI where an owner has it on - a run that reads only
cached windows costs nothing, but a library with `unread_windows` pays for them.

**The graph opens on a Map** (`graphs.graph_map`, `knowledge-graph-map`, `static/graph.js`
Map | Detail). One node a source - coloured by `document_types.STAGES`, a ticket by its key -
joined through the reference nodes they define and cite, laid out around a ring by stage.
AI entities two sources share, table values shared by two to `MAX_VALUE_FANOUT` sources
(never "Status: Done") and references only one source names are in the payload and wait
for a filter tick: the Map opens on the links the sources state themselves.
A source's own key is folded into it, so a document citing CARE-431 points at the ticket.
Each source-to-node pair is one edge with its count and `MAP_EXAMPLES` quoted lines. Built
from the version's own data, is nothing more than a drawing; a version saved before
`structural-v3` has its references read from its own quoted lines (`drawn_references`, the
same ids and relations - `test_graph_references` holds the two Maps equal), so every version
and the published one draw connected. An imported record is what its `Type:` line says
(`RECORD_KINDS`: incident, change, automation, knowledge article, else a ticket), labelled by
its `Number:` or key; records meet on the configuration item their `CI:` line names (a
`component` hub) and the `Service:` they share (drawn, hidden until asked), and a ServiceNow
number another record names (`references.RECORD_NUMBER`, INC0010001 - no hyphen, so never a
`REFERENCE`) points at that record. Read from the version's own header lines, on the Map
only: the graph and retrieval do not change. A selected
node lights two steps out ("Dim the rest", on in Map, off in Detail), "Path to" draws the
shortest chain to another node, and "Open in Detail"/"Open in Map" keep the node: a document
and a reference are one id in both. The view is the browser's choice, kept in storage;
`KnowledgeMapTests` covers it and `KnowledgeGraphCanvasTests` pins itself to Detail. The
live operations layer is drawn on it too (see "One graph screen, two stores");
`OperationsOnTheMapTests` covers that.

**Retrieval changes are measured, not asserted.** `benchmark.py` scores every saved graph
version against an owner's questions (a version's score in Knowledge → Versions or Quality opens it, `manage.py benchmark`): is the
expected source among the citations, in the top three, and at what rank. It calls
`graph_ai.citations_from` - the ranking and verification an answer uses - and no model, so it
is free and runs automatically after each version is saved. It may score a **draft**: measuring
is not answering, and which graph answers is still `graph_snapshot`'s decision, which refuses
drafts. Change ranking only with a before/after benchmark run; CarePath's questions are in
`documentation/demo/demo-kit/benchmark-questions.json`.

**Every version is measured with its AI and without it** (`graph_trend.py`, Knowledge →
Quality → "Quality by version"). An AI-built version is two graphs - what the rules read
and what a model proposed and a quote verified - so `without_ai` removes its entity nodes
and every relationship that is inferred or touches one, and the same questions are scored
against that too (`BenchmarkRun.structure`, by `benchmark.score` itself; a version with no
AI is its own structure, and a reranked run is never scored twice, since that would be a
second paid rerank). The shape figures - cross-document links, largest connected piece,
orphans, quoted relationships - are taken both ways as well (`GraphRevision.measures`,
`MEASURES_VERSION`), beside the AI run's own counts (kept, verified share, refused,
outside the ontology). Both are reports *about* a version, filled by `run_after_save` and,
for an older version, the first time the Quality tab draws it; `data` is never written.
The chart is server-drawn SVG (points and classes, no script, no style attribute), and each
figure is marked better or worse than the version before, a change smaller than rounding
reading as none. No model is called.

Ranking is `ranking.py`: texts holding more of the question's terms first, BM25 second, then
`spread` - each source's best citation before any source's second. Both the graph path and
the keyword path (`workbench.retrieve`) use it. On CarePath v4 it took the benchmark from
11/16 found (MRR 0.53) to 15/16 (MRR 0.61). BM25 alone did not help; the spread did most of
it. Graphify's own scorer was not reused: it is private API tuned for code-symbol nodes.
`serviceops.stem` is `ranking.stem`, moved not changed - incident fingerprints depend on it.
Three later fixes removed every question that ranked worse than the old word count: an
identifier is its words (`max_page_size` → page, size), `ranking.term` folds a long
"-ment" ending (requirement → require) **outside `stem`**, so fingerprints are untouched,
and "against" is filler. Measured against HEAD 18dee62 on CarePath v4: graph 11/16 → 15/16
found, MRR 0.53 → 0.69; keyword 8/16 → 14/16, MRR 0.26 → 0.67; no question worse on
either path. Keyword search keeps each source's passage terms (`workbench.passage_counts`,
keyed by digest, title and length) and `term`/`stem` are memoised: 10 ms per question at
HEAD, 23 ms with BM25 alone, 4.4 ms now.

**A graph answer places a source by what its text says too** (`graph_ai.passage_order`,
`placed_by_passage`). A relationship is one line, so a question spread over a paragraph matched none
of it well. A source's places are added up as reciprocal rank fusion adds them: its best relationship,
its best passage, the whole of it (`WHOLE_WEIGHT`, 1), how much of it is about what was asked
(`ABOUT_WEIGHT`, 1; `BM25.about`, so a page about a thing comes before a manual that mentions it) and
the share of the question its title holds (`TITLE_WEIGHT`, 0.25 - a share, not a place, or every title
with one common word would have a first place to give). **It is worked out from the text already read to
verify citations, never from the passages a database's search offers**: the two offered them
differently, and one question's source was third on SQLite and sixth on PostgreSQL. It only
reorders what verified; only sources the person may open are read; rows and memory still agree,
and **Code Factory's `evidence_for` does not use it** (its recall is measured apart). Benchmark in the
first three: 12, then 13 on PostgreSQL and 14 on SQLite, now 15 on both, question for question;
on sampled questions over sources the weights were not chosen on, 584 -> 628 -> 640 of 672, with one
fewer found at all. Choose on `revalidation/tools/retrieval_lab.py`'s
development half, read `--heldout` once with the choice made, and treat the sixteen as a guard, never
proof. `--each` names every question that moved and what placed it; a draw read that way is spent, so
choose the next thing on another (`--sample`). `--each --out` keeps a draw's name, a SHA-256 of every
question and the digest of every source, and `--overlap` counts what two draws share: the two held-out
ones have 10 of 672 questions in common and every source (`F15-retrieval-draws.json`). `--gap` shows the limit of words: a source holding one of
a question's four is found about a third of the time whatever the order, which is why "How are API tokens
issued and rotated?" is fourth (`F14-retrieval-per-question.json`). What was tried is in `revalidation/evidence/F13-retrieval-text-order.json`, `F11-retrieval-placement.json`
and `F7-retrieval-variants.json`. **Raise a retrieval baseline only from both databases.**

**Two matches as good as each other are told apart by what they are, never by when they were
stored** (`ranking.standing`: title, then digest, then id; `graph_ai.reading_order` for a
version, the sort in `workbench.retrieve` for passages, digest at a database's cut). Ties went
by the order sources were added, and sources stored within one tick of the clock - most of an
import, on Windows - by their random ids: one library stored in another order answered 328 of
1,360 questions in another order, and one draw asked twice ranked a source first, then second.
Compared in Python, since two databases' collations differ; a new ranking sorts its input by it
first. `retrieval_lab.py --repeat N [--stored 0]` asks one draw in N fresh processes and fails
on any difference; `test_retrieval_order` holds memory, rows, sources and passages to it.

**AI extraction is typed by `ontology.py`**, a closed registry like `services.FEATURES`:
eight types and twelve relations, each relation with the types allowed at each end and the
phrasings it absorbs ("uses", "relies on" → `depends on`). The prompt is written from the
registry and the validator enforces it, so they cannot drift; a relationship outside it is
rejected and counted (`quality["outside_ontology"]`) like an unverified quote, and the
quote check still runs first - a type is a filter, never evidence. `merge_entities` then
joins typed entities across sources only on the same type and the same words (stem- or
long-typo-equal, word by word, numbers exact): whole-string similarity merged
`carepath-api` with `carepath-api-green`, which is CARE-444's mistake. Each edge keeps its
own source, digest and quote. Untyped entities in older versions are left alone.

**An application may follow an industry domain** (`Application.ontology`, `ontology.PACKS`:
the core registry, US insurance, healthcare). A pack adds its own types and relations to the
core ones and never replaces them; it writes the prompt, judges every proposal, is part of
the fingerprint and keys the extraction cache (`graph_ai.rubric`), so answers paid for
under one pack are kept but never carried into another. It is chosen on the create form
and changed on **Settings → Industry domain** (`graphs.domain_settings`, owner-only; the
Generate popup only links there, and its old `action=ontology` POST still works). Both go
through `graphs.change_ontology`: refused while a run is in flight, audited
`graph.ontology_changed`, then a refresh, which regenerates the graph. **The page says what
a change will do before anything is saved** (`graphs.domain_impacts`, no model): passages
to read again under each domain and how many are already cached there (free), runs, the
most it can cost (the gateway's `estimate` at the entered rates), who pays or
`automatic_ai`'s reason why nothing will be called, and what keeps answering. A change
takes a ticked box. The release report adds a note, never a check, when a version's AI
follows a different pack from the published one's (`release._domains`).

**A source may be the subject of what it says** (`graph_ai.own_names`, `Ontology.self_types`). A
ticket's body never repeats its own key, so under the exact-quote rule "CARE-401 violates
BR-05" could never verify: the drift check found 11 of 16 proposals were exactly that,
refused, while the prompt asked for "what a ticket affects". The subject may now be the
source itself - named by its title, the key its title starts with, or its imported `Key:`
or `Number:` line, all read from the record, never from the model - when typed as something a source
can be (Ticket, Runbook, Incident, Change). The object must still be in the quote and the
quote must still be exact; every other subject still has to be quoted. On the frozen pack
this took verified proposals from 25% (0% on a rerun) to 91%, and the two still refused
were correctly refused. Re-score a `judge` change against a record's `proposals` with
`drift.rescore` before paying for a run. **A ServiceNow record is named by its number**:
its title carries no key and `INC0010001` has no hyphen, so only its `Number:` header line
says it. Without it every "INC0010001 is on carepath-api-green" was refused; re-judging
CarePathOps' cached answers took kept proposals from 18 of 59 to 34, with no model call.
A postmortem naming its incident (INC-2026-0814) that is not its title or key is still
refused - that name is the document's claim, not its record's.

**Retrieval walks two hops, typed edges only.** `graph_ai.walk` goes breadth-first from the
best-ranked AI relationships along other AI relationships (`MAX_HOPS`), stops at hubs
(`MAX_FANOUT`), and its finds (at most `MAX_WALKED`) come **after every direct match**,
each saying "Reached by:". They used to take places ahead of weaker direct matches; on an
AI-enriched CarePath version that cost a benchmark question (14/16, MRR 0.678), and after
them it is 15/16, 0.691 - the walk only fills a place a direct match left empty.
`test_the_walk_never_displaces_a_direct_match` pins it. Structural edges are never walked
- a value node such as "Status: Done" joins hundreds of records. Every walked citation is
verified like any other.

**A reference is one term** (`ranking.identifiers`). `words` drops anything under three
characters, so "C-09", "BR-05" and "R-04" were no term at all and "NFR-06" was "nfr", which
every requirement shares; a question's twenty-word cap also cut off references late in a
long ticket. References are now indexed whole beside the words and kept beyond the cap.
That alone took the graph benchmark to 16/16, MRR 0.709. Ranking references *ahead* of
words was tried and measured worse (evidence recall 76% -> 60%): planted evidence such as
a risk register row is found by the ticket's words, not its references.

**Code Factory follows the references its ticket names** (`graph_ai.referenced`,
`MAX_REFERENCED`, asked for by `code_factory.evidence_for` only). After the eight direct
matches - exactly what chat cites, unmoved - up to four passages that name the most of the
question's references, read from the whole passage rather than its label (a table row's
label stops at its first cell), a source not yet cited breaking ties. A source naming its
own key is not a reference to it. Each is verified like any other citation and says
"Reached by: names C-09". A question naming no reference gets nothing extra, so chat and
the benchmark are untouched. The 96% once recorded was measured with a question no run
sends; the scorecard asks with Code Factory's own `evidence_question`, which asks an
imported ticket **without its title and connector header** (`connector_kinds.record_text`) -
with them a run found 76%, because the header's labels and dates outranked what the
ticket says. Triage still reads the whole record.

**Then one reference the evidence names** (`graph_ai.evidence_references`,
`MAX_FOLLOWED`, `follow=` on `citations_from`/`graph_citations`, Code Factory only;
Phase 2 of the agentic plan, by rule - no model). F-03 is named only by the control
matrix row for C-08, never by CARE-431, and R-02 only by the risk-register row for T-04;
92% found missed both. After the cross-references, each reference the cited evidence
names and the question does not is followed on its own, in the order the evidence names
them, taking the best passage naming it that is not already in front of the model - a
table row is several edges with one quote, and the row that *is* C-08 names C-08 in each.
A source titled by its own key (another ticket, an incident) lends none of its
references: it is cited for its likeness. Each is verified like any other citation and
says "Reached by: evidence names F-01". Measured on the planted bugs: one took recall
92% -> 100% for six more passages, two of them (both `SEV-2`, a severity label) carrying
no planted identifier; two found nothing more and added three more such passages; asked
as one combined query, BR-05 - which fifteen sources name - tied with C-08 and won.
Source counts do not separate a label from a reference (SEV-2 and T-04 are both named by
four sources), so no stoplist was added. Chat and the benchmark ask for none, and the
scorecard holds rows and memory to identical citations with it on.

**Published graphs are prepared once per process** (`graph_ai.prepared`, LRU of
`CACHE_SIZE`): parsed data, relationship texts and the BM25 index. Safe because a
revision's data never changes after it is saved; a `post_save` drops it anyway. Callers of
`graph_snapshot` must not mutate what it returns. ServiceOps runbook linking matches a
component name however it is punctuated (`ops_graph.name_pattern`) and also under names
the knowledge graph merged (`ontology.aliases_for`); `RULES_VERSION` rebuilds every
operations graph when a rule changes. The plan for the rest is
`documentation/engineering/retrieval-roadmap-plan.md`.

**Embeddings choose starting points, never citations.** `embeddings.py` (purpose
`embeddings`, OpenAI only - Anthropic has no endpoint - and **on only where the
application has an OpenAI credential of its own**, `ai.has_embeddings_credential`). A vector's nearest relationships or passages are fused with the BM25 order
(`fuse`); every one is then verified exactly as a word match is, and a passage found by
meaning is re-read and re-hashed against the text that was embedded. With no vector the
order is exactly the word order. Spend follows the extraction rule: relationships,
passages and benchmark questions are embedded only in a **requested** AI graph run or by
`manage.py embed --as`, never by a background rebuild; a question is embedded when asked
and charged to whoever asked (`user=` on `graph_citations`/`retrieve`), and a caller with
no user gets stored vectors only. Vectors are content-addressed per application
(`models.Embedding`), so nothing is paid for twice and one application never uses
another's. A failed question embedding answers by words and logs `embedding_unavailable`;
a failed indexing step warns on the version and keeps the relationships.

**Where pgvector is installed, vectors are searched by its index** (`vector_index.py`,
`vector_search = "auto"`, the default; `"memory"` never uses it). It used to be in-process
numpy only, deliberately, until a library outgrew memory; that was traded for a real index,
with the fallback kept exact. `ensure` - DDL, so the owner's, in `apply_migrations` on every
deploy (concurrently) and `manage.py vector_index` - creates the extension, an `embedding
vector` column Django does not know (like `search_vector`) and one partial HNSW index per
vector size (`vector_ip_ops` on `embedding::vector(N)` where `dimensions = N`; HNSW stops at
2,000), rebuilding one a failed concurrent build left invalid; with no pgvector, or an owner that
is not a superuser where nobody has created the extension, it says so and makes nothing. New
rows are copied into the column as they are stored (`copy_to_index`, never failing the store)
and older ones by the maintenance lane (`fill_step`). A search asks the index only when it can
answer what memory would: PostgreSQL, the switch on, an index for that
size, and **no row of that application, model and kind left uncopied** - else the matrix
answers, so nothing stored is missed. It runs on the request's connection, under row
security; pgvector 0.8+ scans the index iteratively so a small application among large ones
still gets its own rows. Relationships are asked for `RELATION_OVERSAMPLE` times as many and
narrowed to the version answering. `test_vector_index` holds the index's top ten to the exact
search's. The compose files build `deploy/postgres/Dockerfile` - `postgres:16-alpine` with
pgvector added, the same base so an existing data directory's collation is untouched - and CI
runs `pgvector/pgvector:pg16`. `graph_scale`'s vector limit is `MAX_VECTORS` in memory and
`MAX_INDEXED_VECTORS` once indexed.

**A monthly AI budget is checked before every paid call** (`budget.py`, `AIBudget`, owner
sets it in AI settings; no row means no cap). The three choke points are `ai.invoke_ai`,
`ai.chat_configuration` and `embeddings.embed` - a new paid path must call `budget.check`
too, and go through `gateway.admitted`. It caps *starting* spend from recorded receipts at the entered rates: a call in flight
is never cut off, and graph extraction that hits the cap keeps what it already paid for.

**Every paid model call passes the gateway** (`gateway.py`, built here rather than
bought). LiteLLM, Portkey or a cloud AI gateway would hold the provider keys and keep
their own prices and retry rules, which is four invariants above traded at once, so the
gateway is a pipeline in front of the SDKs already used: the purpose's rule, the
configuration, admission, the credential file, the adapter, the receipt, release, the
rule again. **Purposes are a closed registry** (`gateway.PURPOSES`), the switches and
roles each needs, read before the call and again after it - it used to be an if/elif
chain written twice, slightly differently. **Admission** (`AIAdmission`, one row per
call in flight) is a slot and a reservation: at most `max_calls_per_application` calls in
flight for one application and `max_calls_per_provider` across the deployment
(`[ai_gateway]` in the config, `load_config` checks it), so one batch cannot take every
connection a provider allows; and it reserves the call's most expensive outcome - every
prompt character a third of a token, the whole reply cap - so recorded spend plus calls in
flight must be under the cap, and two calls at the cap no longer both start. Admission
locks the application row (and a PostgreSQL advisory lock per provider) in a short
transaction of its own: no lock is held across a provider call. A caller waits
`slot_wait_seconds` and is then told nothing was sent - **never retried for it**. A
streamed answer holds its slot for the whole run, tool turns included. A row a dead
process left expires after `admission_minutes`; the maintenance lane sweeps it, and
`queue_status` counts calls in flight by provider. **A receipt is written for the
application authorized before the call** (`record_ai_usage(authorized=...)`): it looked
the grant up again, so a grant revoked while the model answered lost the receipt of a
call the provider had billed. The answer is still lost. The scorecard's "past a
reservation or a full gateway" must stay 0.

**A one-shot Claude call with an API key is one Messages request** (`claude_messages.py`,
the `anthropic` SDK), not a CLI subprocess. An OAuth token from `claude setup-token` is
accepted only by the CLI, and no credential is the development host login, so both still
go to `claude_agents`; `ai.invoke_ai` chooses by `uses_messages_api`, and
`claude_messages_api = false` sends every call to the CLI. Same prompt, instructions,
reply cap, timeout and checks; the receipt is keyed on the provider's message id. The
SDK reads credentials, a base URL, a profile and extra headers from the environment, so
the client is given the key and base URL explicitly, takes no proxy from the environment
and drops `ANTHROPIC_CUSTOM_HEADERS`; `test_claude_messages` plants all four and checks
the request. No retries. Tests run with it off (`digitalbrain/test_runner.py`) because
they mount made-up keys and patch the CLI adapter; a test of this path turns it on.
Code Factory's agents are one `ask()` → `invoke_ai` call each, with no tools, over files
Python chose beforehand - unless `code_factory_agent_tools` is on (below).

**A Claude agent run with an API key may skip the CLI too** (`agent_runtime/messages_runtime.py`,
`claude_messages_agents`, a boolean, off unless written down, on in development and the
demo, accepted in production). `harness.runtime_for(provider, token)` picks it for Claude
when the switch and `claude_messages_api` are on and the credential is an API key
(`uses_messages_api`); an OAuth token and the host login still need the CLI
(`claude_runtime`). It is the same loop in this process: `client_for`'s client (explicit key
and base URL, nothing from the environment, no retries), the CLI path's system prompt and
user turn (`prompt_for`), the tools under the names the CLI gives them
(`mcp__brain__<tool>`, `wire("claude")`), each call through `run_tool` on the caller's
thread, a tool the run was not given answered `NOT_GIVEN` and a tool's failure as text, as
the SDKs do. What it adds: no subprocess before the first token; **one receipt per turn
under the provider's message id**, where the CLI reports a run's usage once, summed, under
an id made here; and **a failure keeps the bill** - turns that completed before a later
one failed are raised with it (`usage.Billed`), and the harness writes their receipts
before it fails the run. A refusal a tool met ends the loop with the bill so far and the
harness raises it after the receipts; Stop runs no further tool; out of turns is
`TurnLimit` as everywhere. `harness.joins_turns` holds both Claude runtimes to the same
`final_only` and wrap-up joining. It changes how a run is carried, not what the model is
shown, but it is measured as any such change is - `chat_pack` (its seconds and cost too)
and `llm_drift` with the switch off and on - before production relies on it.

**Such a run may read its repeated prefix from Anthropic's prompt cache**
(`claude_prompt_caching`, a boolean, off unless written down, on in development and the
demo, accepted in production; `messages_runtime.cached`). Each turn sends again the tools,
the instructions, the evidence and every tool call and result before it. With the switch
on, a run **with tools** marks two breakpoints: the system prompt (as one text block - the
tools render before it, so it keeps them too) and the last block of the newest message, a
copy each turn so the marker moves forward; the first user turn is sent as a block on
every turn, so the prefix the cache holds is byte for byte the one sent again. A run with
no tools - one turn, the wrap-up turn included - marks nothing: nothing would be read back,
so a write would only cost more. The model reads the same request; what changes is the
bill, receipted as above, so it is switched on in production once `chat_pack`'s cost says
so. One-shot calls (`claude_messages._call`) mark nothing: their prompt is their evidence,
new each call.

**Every AI task starts on** (`ai.SEEDED_DISABLED` holds only Chat searching, below, and
Content moderation, a paid call before every question). It
used to list document typing, embeddings and reranking, so a new application had AI
features nobody knew to switch on. **That was traded, deliberately, for an application
that uses its model from the first day**: typing runs after conversion and reranking on
every answer, each charged and budgeted like any other call. The one condition left is
a credential: embeddings start on only where the application has its own OpenAI key
(`ai.has_embeddings_credential`), because Anthropic has no embeddings endpoint and a task
that could only fail is not "on". `seed_application_ai` copies `openai_default` like
`<provider>_default` - a template, never read at request time - and `rebuild_demo.py`
switches on whatever an older demo left off, Chat searching excepted. The budget and the
per-task switches in AI settings are how an owner says otherwise.

**Chat's searches may run on a cheaper model** (model routing; `ai.routing_config`, the
`chat_search` task "Chat searching", migration 0116). It is a task like any other - a
model, a switch, a row in Prices, its own spend - and the one in `SEEDED_DISABLED`: seeded
off on the provider's small model (`ROUTING_MODELS`), because it is not a feature but a
choice of which model reads the evidence, measured first. "One model for every task" leaves
it alone. Switched on, on Chat conversation's provider (the run holds that credential) and
with another model (else `routing_problem` says why on its page), chat's run in `run_agent`
sends its tool turns to that model with their text never streamed (`quiet`), then asks Chat
conversation's model once more, with no tools, the question as asked, over the evidence that
still verifies, numbered as the page shows it - the turn kept back, as `wrap_up` keeps it.
So the answer is always the larger model's, from what was read; what the searching model
wrote is dropped. Each turn's receipt is priced at its own model's rates and filed under its
own task (`chat_search` for the searches, `paying` for a failure mid-run); admission
reserves every turn at the dearer of the two models' rates (`ai.dearer`), and the agent page
forecasts with the same rule and says which model searches. Only prose answers are routed:
an agent with its own instructions answers in JSON from evidence that is not only
citations. Too few turns for a kept turn means one model does both, as before. Measure it
with `chat_pack --routed` (a third way, the tools way then asked with `routing=False`;
`routing_verdict`: no fewer expected sources cited or cited first, no more citations to
nothing or failures, and cheaper).

**A price belongs to a model; a reply cap to only four tasks** (AI settings, `ai.py`). The
page is one list - a row per task with its model, this month's spend and a switch that is a
real POST - and a task is edited on its own page (`ai_task`), opened as a popup. Rates still
live on each `AIConfiguration` row, but are set once per model in the Prices table, which
writes every row using it: six tasks on one model used to be priced six times. A model new
to an application takes the price it already has there, else its list price, else zero,
which the table flags as Not priced because spend - and so the budget - then reads $0.
Owner-set reply caps are `ai.output_limits` only: chat and graph answers (default
`ANSWER_TOKENS`, 1,024, once hard-coded in four places), Code Factory and ServiceOps
triage, read by `ai.reply_cap`. The rest are bounded by what they ask for and stay fixed
in code. A task whose feature is off is not listed.

**A restricted source is never read or cited by AI** (`sensitivity.py`). Every path that
hands a source to a model or verifies a citation goes through
`KnowledgeEntry.objects.answerable()` (active and not restricted) - graph builds via
`graphs.sources_for`, keyword and vector search, the chat tools, ServiceOps' record layers,
Code Factory intake and history resend. Because citations verify against `sources_for`,
restricting takes a source out of already-published versions at once. People with access
still read it. Personal data (`sensitivity.scan`) is only a suggestion on the source page;
a person decides. It is tagged **PHI** when a labelled health identifier is among what was
found (MRN, health plan member number, NHS number, `Patient name:`; `PHI_KINDS`) and
**PII** otherwise - each needs its label beside the value, so text *about* MRNs is not
flagged, and `benchmarks/phi-samples.json` holds both kinds of case. Anyone who may change knowledge can restrict; only an owner lifts it; a
re-import of the same record stays restricted. **Every source says which rules scanned it**
(`personal_scanned`, `SCAN_VERSION`, migration 0119): one stored before the scan, or before its
latest pattern, is scanned again by the maintenance lane a batch at a time (`rescan_step`,
resting while none is left) - raise `SCAN_VERSION` when `PATTERNS` change. **A person can mark
what the patterns cannot see** (`personal_marked`, PHI or PII: a name with no label, a
diagnosis in prose): it only raises the tag, never hides a finding (`category(found, marked)`);
anyone who may change knowledge raises it, only an owner lowers or removes it, audited
`knowledge.personal_marked`/`_unmarked`, and re-imports and "Convert again" keep it, like a
restriction. It restricts nothing. The tag is the same on Documents, Tickets and ServiceOps'
incidents (`source_library.personal`).

**Masking happens once, before a source is stored** (`masking.py`, `PersonalDataPolicy`,
the Personal data card in AI settings, owner-only, off by default). `workbench.add_knowledge`
replaces the ticked kinds before the digest is computed, so the stored text *is* the masked
text and every reader - digest, quote checks, graphs, extraction, embeddings, chat, Code
Factory, API, MCP - needs no masking of its own. **Do not move it to the model boundary**:
that is one masking call per path, and the structural graph would still carry raw values
into chat. Health identifiers are ticked by default, the rest opt-in. A value becomes
`[MRN-QZKTWBAF]`: label kept, letters an HMAC of the normalised value under
`masking_key_<application id>` - a secret file like any other (operator mount first, else
written to the managed directory when switched on, never the shared connector folder), so
the same MRN joins across documents and cannot be guessed back. Letters only, so the scan
never reads a placeholder as a value and masking is idempotent. A missing key with masking
on refuses the record; it never stores raw text. Anything that compares incoming text with a
stored digest compares the *stored* form (`masking.stored_content`): connector sync,
"Convert again", code docs. "Mask existing sources" rewrites every entry **in place,
retired ones included** - a deliberate exception to "prior revisions stay immutable",
because superseding would keep the values in the retired row; the changed digest takes old
citations out of published versions. It is minimization, not de-identification: only what
the scan's rules find, and graph revisions, chat history and cached AI results already
written keep what they hold. The page says both.

**AI graph runs are incremental, and every answer is cached as it arrives**
(`graph_ai.enrich_graph`). Each call's answer is written to `DocumentAIResult` (task
`extract`) keyed by the digest of exactly what the model read - title and window - under
the ontology version, before the next call starts. So nothing paid for is lost when the
version is not saved (a source changed mid-run, a later call failed, the budget ran out),
a superseded record with unchanged text is answered for free, and only windows with no
cached answer go to the model, up to `MAX_EXTRACTION_SOURCES` calls a run. **A run that
stops at that limit is continued** (`graphs.continue_extraction`): once its version is
saved, if it paid for at least one answer and stopped at the limit (`quality["capped"]`,
`quality["unread_windows"]`), the next automatic run is armed, decided by `automatic_ai`
like any other - the owner's switch, the payer's grant, the credential, the budget. It
used to stop after 25 windows, because the saved version matched the fingerprint and
nothing asked again: a large library, or any library after its industry domain changed,
stayed partly read. It ends because every answer is cached and a run that pays for none
arms nothing; each step is a draft. A source
longer than `MAX_SOURCE_CHARACTERS` is read in `windows`, cut at line ends and before a
heading, at most `MAX_WINDOWS`; text past them is counted on the version, never silently
dropped. An answer is kept whole even past `MAX_RELATIONSHIPS` (it stops new calls, not
answers). **A reply that cannot be read costs its source, never the run**
(`graph_ai.UnusableAnswer`): it is not cached, so the next run asks it again, it counts
against the run's calls, and the version names it; only every reply unreadable fails the
run. It used to stop the run, and on CarePathDev the same first source failed every time,
so 39 of 43 sources were never asked and versions carried two relationships. A JSON
object with a sentence around it is cut out whole (`answer_object`) and must still parse.
Proposals are judged on every build against the source the model was reading,
so an answer naming another source's id is refused. **Every rebuild carries cached answers
forward with no model call** (`enrich_graph(app_id, None, ...)`): a background rebuild
after a source change keeps the AI relationships of everything unchanged and names their
model on the version, instead of dropping to structure. `graph_ai.reusable` is only the
fallback for one-window sources extracted before the cache existed. A demonstration reset
deletes the cached answers (typing and review answers stay with the sources it keeps), so
the first rebuild after it is structure alone.
`data["ai_sources"]` records which sources have a complete extraction. **Every version is
built with AI unless an owner switched that off** (`graphs.automatic_ai`,
`arm_auto_refresh`). It used to be off until an owner switched it on, so every version a
source change made - the first upload's v1 included - was structure alone and Quality had
nothing to compare; **that was traded, deliberately**, as "Every AI task starts on" was.
A source change, the first upload, or a reset's idle row with new sources queues an
incremental AI run with the saved graph model, charged to the owner who switched it on or
else the application's first owner still able to open it (the bill is the application's
credential and budget either way; this is the receipt's name). Off is
`auto_refresh_declined`, remembered because an empty payer now means "the first owner";
migration 0102 kept it for any application whose last switch was off, and a demonstration
reset carries both. It is refused - and the version built from structure says why in its
Quality notes ("Built without AI: ...") - when graph generation is off in AI settings, no
owner can be charged, the provider credential is missing or the budget is spent. The
upload popup, the Knowledge page and Generate graph all show the same answer **before**
anything is uploaded or generated (`_graph_ai_plan.html`), and the Generate form selects
the saved model rather than Structural only. It produces drafts; the publish gate is
untouched.

**Answer reranking can only reorder** (`rerank.py`, purpose `reranking`, seeded on with
every other task since `SEEDED_DISABLED` was emptied). It sees verified citations and returns their numbers; anything else is
dropped and any failure keeps the original order. Measure it first with
`manage.py benchmark --rerank --as <user>` - the one benchmark run that spends.

**Keyword candidates come from full text on PostgreSQL** (`workbench.candidate_sources`);
SQLite keeps the substring scan. Its test skips outside PostgreSQL and says so. The
tsvector is a **stored generated column** (`search_vector`, migration 0088) with the GIN
index on it, for sources and passages both: the expression indexes of 0073 and 0087 let
`ts_rank` tokenize every matching row again on every question, which the first
PostgreSQL scorecard measured at 51 ms a keyword answer against SQLite's 5 (10 ms after).
Django does not know the column; PostgreSQL fills it on every write, in-place rewrites
included. `FULL_TEXT` and `chunks.CHUNK_TEXT` name it, table-qualified, because the
passage query joins both tables.

**Shared streams** (`shared_streams = true`, `StreamLease`) let Stop and `is_live` reach
every process when there is more than one and no Redis. Only those two cross processes
there - a stream and its worker share one - so a polled lease row, written by a keeper
thread and never by the SSE generator, is enough. `load_config` refuses it beside `[redis]`.

**With Redis, an answer outlives its connection** (`broker.py`, the Redis mode in
`agent_runtime/streaming.py`, a `[redis]` table; the password is the mounted
`redis_password`, and production refuses it without verified TLS). Each answer's events
are a Redis stream, and every reader - the request that started it, a browser reconnecting
with `Last-Event-ID`, a second tab, on any web process - replays it from the start or from
that id and follows it. So a dropped connection resumes (`chat.js` lets the EventSource
reconnect only when the start payload says `resumes`), and a reader leaving no longer stops
the answer: Stop does, pushed onto a list the writing process is blocked on, and
`MAX_STREAM_SECONDS` does. **Nothing is paid for twice**: the writing process holds an
owner key, renewed every `LEASE_POLL_SECONDS`; a reader that finds one follows, one that
finds events and no owner has found an answer whose process died and closes it out once as
interrupted (with the text it got to), and only an answer with no events is started. A
finished answer is replayed while its events last (`SESSION_TTL_SECONDS`) and never
started again - the views start or close out only a row still marked streaming. The
worker still owns every database write; readers touch Redis only, and hold a reader slot
each (`MAX_ACTIVE_STREAMS`, a waitress thread apiece). The API rate limit is one Redis
counter per token and window, refusing (503) when Redis cannot count. Redis holds copies
in transit, never a record, so the compose service has no volume: TLS from the Postgres
CA, a generated password in its own config file, `noeviction`. Without `[redis]` none of
it is used. `test_redis_streams` runs against fakeredis and again against a real Redis
when `DIGITAL_BRAIN_TEST_REDIS` names one, which CI's PostgreSQL job does and requires.
With it, and the migration job below, the web container can be more than one replica.

**Source-system permissions, on answers and on every screen** (`permissions.py`, connector "Enforce source
permissions", Jira only). Each record from an enforcing connector carries the platform
users Jira lets browse it (`access_principals`); every answer path filters by the asker
with `permissions.permitted`, and **fails closed**: unchecked records, members with no
matched account, and callers with no user see nothing restricted. Members are matched by
email (`ExternalIdentity`) or set by `manage.py link_identity`. The benchmark measures as
`EVERYONE` because it answers nobody. **It is a confidentiality boundary, not only an
answer filter**: what a person reads is filtered too, through one queryset method,
`KnowledgeEntry.objects.visible_to(user)` (the same rule as `permitted`; jsonb `@>` on
PostgreSQL, a pass over listed rows on SQLite) - Tickets, Documents, Automations, a source's
page and rules mark (404), the graph's canvas, Map, export, themes and health
(`graphs.for_viewer`, on a copy: a prepared revision is shared), Check sources
(`source_map.for_person`, uncached when something is hidden), code-to-requirement links
(`code_knowledge.references(revision, viewer)`), a review's findings, Code Factory's runs and
plans about a ticket the person may not open (`code_factory.hidden_tickets`, 404 and left out
of lists and Attention), a plan item's citations and Learned candidates. A page everyone shares
(code documentation, a run's picture, a stored benchmark or release report) reads as
`viewer=None`. Counts are still shown. A new screen that lists or opens a record reads through
`visible_to`; `documentation/engineering/source-permissions-matrix.md` lists every surface and
its test. Chat history keeps every row, but an answer
is held back whole on reading while the asker may not open something it quotes (`chat_views.withhold`).
**What somebody may not open steers nothing either** (`graph_ai.citations_from`, `chunks.candidates`,
`workbench.candidate_sources`, `embeddings.beyond_hidden`): the reader's permissions, AI restriction
and a changed digest are applied before anything is ranked, walked or cut to a limit, never only to
the citations at the end. The walk used to start from a hidden ticket and print its relationship as
"Reached by:", and hidden passages took the places of open ones. A citation whose path quotes other
sources names them in `via`, so whoever stores or re-reads one asks `permissions.quoted_sources` or
`withheld`, never its `id` alone; a path stored before `via` is kept from anyone anything is hidden
from. The disclosure matrix walks such a path in every state.
**ServiceOps reads through it as well** - the incident list, its page, the neighbourhood,
triage's pack and stored runs, the automation log, the triage API, the MCP and agent tools
and the operations layer on the Map: Jira calls an issue type "Incident", so an enforcing
connector fills that list too, and a similar incident somebody may not open lends them
neither its cause nor its number (`ops_graph._live`, `test_serviceops_permissions`). A
refresh charges **every request it sends, retries included**, to `MAX_CHECKS`, before it is
sent; a pair the budget cut off resumes next sync. ServiceNow and SharePoint are not supported:
both need delegated per-user access. **A check is believed for `EXPIRES_HOURS` (three
days), then closes the record to everyone**, owners included: the stored list used to
stand until a sync replaced it, so failing imports left a revoked member reading issues
indefinitely. A list with no `access_checked_at` is never believed, so a fixture that sets
a list sets the date too, and a query narrowed with `only()` names `permissions.FIELDS`.
A sync checks never-checked issues first (stated: PostgreSQL sorts NULL last), and always
at least one issue, so more members than `MAX_CHECKS` still progress. `permissions.backlog`
(due, hidden, overdue, unmatched - counts only) is shown under the connector, as an
Attention item once overdue, and as a line of `queue_status`.

**A deployment may promise a shorter delay, never a longer one** (`[permissions]`,
`configuration.PERMISSION_HOURS`): `recheck_hours` (24) and `expires_hours` (72), whole hours, the
second at least twice the first. `manage.py permission_rate` asks a real board's own questions,
read-only, at most 2,000, stopped at the first "slow down", and says whether it keeps up.

**A version's size is the reader's own** (`graphs.quality_for`, `revision_drift`/`revision_added`
with `hidden`): sources, coverage, nodes, relationships and drift are counted from what they may
open, in an export too, and another version's size is "—" to somebody with anything hidden.

**A source written from other records keeps their audience** (`audience.py`, `SourceOrigin`,
`AudienceRequest`, migrations 0134-0135). Accepting a change record or an incident learning used to
open a restricted incident to every member. Now the source's list is the intersection of its
records', dated by the oldest check among them, so `permitted` and `visible_to` need no second rule;
any write to a record recomputes what was built from it in the same transaction, and the maintenance
lane does it again for what wrote without saying so. A retired record is read until its check
expires, then closes; a deleted one that only some people could open closes the source. Showing it
to everyone takes **two people whatever `allow_self_approval` says**: one asks with the reviewed
text, an owner who may open every record approves that exact text. A stored benchmark never names a
question drafted from such a record. **New code that writes a source out of records calls
`audience.record`.**

**The operations layer is the one exception, and it is deliberate.** The operations layer
(incidents, changes and what connects them) is live, not publish-gated: it is rebuilt by rules
from imported records whenever they change, and every edge is re-verified against its records
when read. Documents stay publish-gated. Nothing a model says is written to either.
`platform_core/ops_graph.py` builds it (`OperationsGraph`/`OpsNode`/`OpsEdge`); `ensure_current`
rebuilds whenever the fingerprint over incident and change ids and digests, plus the published
knowledge-graph revision, has moved. Runbook passages join it only from the **latest published**
revision, by exact whole-word component or service name, and a passage from an older version
is skipped at read. **Knowledge articles and automations are operations nodes too** (`ops_graph.link_articles_and_automations`).
A ServiceNow `kb_knowledge` import joins the graph when **ServiceNow** says Published
and in date - that review is the gate, deliberately not this platform's publish
step, because the article was already published where it is written. Every
workflow state is imported, so an article retired there leaves at the next sync,
and the day is part of the fingerprint so an expiry takes effect without a record
changing. Automations come from AWX, Rundeck, Azure Automation, ServiceNow
`sys_hub_flow` or a team's CSV list, all reduced to one `Type: Automation` header
(`connector_kinds.automation_record`). Rules join them - covers, cites (a KB number
in an incident), targets, remediates, references, resolved by (a resolved
incident's notes name it) - and nothing a model says is written. An incident is
offered an automation only for a reason about it - resolved a similar incident, remediates
a symptom it shows, named in an article that applies (`automation_rows`); targeting its CI
or service is listed beside such a reason and never suggests one alone, since one service
shared by every record put every automation on every incident. **An automation
is never executed.** "Simulate run" (`serviceops.simulate_automation`) records an
`AutomationRun` with exactly what a launcher would send and sends nothing; a real
launcher would replace that function's body and keep its checks and audit row.

**An incident keeps its `SAME_EVENT_PER_INCIDENT` (10) strongest same-event links, for each audience**
(`RULES_VERSION` 3). Every alike pair used to be one, so 130 alike incidents wrote 17,160 links the first
time anybody opened an incident after an import: fifteen seconds on a busy machine, which is what the
incident browser test timed out on.

`neighbourhood()` is the one reader: the incident page and the triage
evidence pack both use it, so they cannot disagree, and `score_pair` / `same_event` are the one
definition of "similar" and "same event" for the page, triage, replay and the graph. The only
edge a person makes is `confirmed` (a verdict's actual cause, chosen from the idea's own
citations); a rebuild never touches it, and withdrawing the verdict deletes it. **One cause
an idea need not cite, deliberately**: a change of the run's own evidence whose words remove
what a similar incident was closed with (`triage_record.undone_fixes`/`run_undone`, by rule -
a sentence naming the precedent's number or a reference in its close note beside a removing
word, none denying it). The page says it first ("A change may undo the last fix"), the cause
picker offers it labelled so, and the verdict accepts it only when `run_undone` finds it again
on the records as they stand, its quote that sentence of the change. A model that never cited
the change used to leave the engineer only a note, which no later incident is shown.

## Chat shape

`ChatConversation` → many `ChatMessage`, one row per message with `role`, `status` and an
explicit `sequence`. Both halves of an exchange are written in one transaction, so
timestamps cannot order them — `sequence` does.

Answer mode lives on the **conversation**, not the message. Sending a message cannot
change it. `ChatMessage.mode` records what actually produced that answer.

Streaming: POST creates the question and a `status="streaming"` placeholder, then the
browser opens `chat-stream`. A worker thread owns the provider call **and every database
write** for that message; the SSE generator does no ORM work at all. That single-writer
rule is what makes a racing stop safe — completion is a guarded
`filter(status="streaming").update(...)`.

The stream registry in `agent_runtime/streaming.py` is **process-local** unless a deployment
shares it: through a database lease (`shared_streams`) or Redis, which also lets an answer
resume after a dropped connection - see "With Redis" above.

**Under uvicorn a reader holds no thread** (`digitalbrain/asgi.py`). **Uvicorn is the
default wherever `[redis]` is set**, waitress otherwise, and `web_server` names either
(`configuration.web_server`): without Redis a process follows `MAX_ACTIVE_STREAMS`
answers under either server, so there is nothing to gain. Under waitress each open
stream held a request thread for its whole life, so a process followed
`MAX_ACTIVE_STREAMS` readers at most. `asgi.Router` sends only `chat-stream` and
`api-chat-stream` to Django's ASGI handler and every other request to the same WSGI
application in a bounded `a2wsgi` pool, so views, middleware and the CSP are unchanged.
What the view returns is `streaming.attach(..., asynchronous=True)`
(`served_by_event_loop`), an `AsyncReader` that polls a local session's queue every
`POLL_SECONDS` or awaits Redis through `broker.async_client()` (one per event loop,
its pool sized `ASYNC_CONNECTIONS` - redis-py's default of 100 failed every reader past
it), with its own slots (`MAX_ASYNC_READERS`). The frames are the blocking readers' own
(`decoded`), and still no ORM work. The answers - a worker thread and a paid call each -
are bounded as before. uvicorn does none of waitress's edge work, so the router does it:
X-Forwarded-* is believed only from `--trusted-proxy` (its last hop) and removed from
anyone else, and a body over `MAX_BODY` (413) or of no stated length (411) is refused
before Django reads it. `digitalbrain/servers.py` holds both servers' options, for
`serve.py` and the load test alike.

**Two processes answer where Redis is, beside the one running the lanes**
(`web_processes`, 1 to `MAX_WEB_PROCESSES`, `configuration.web_processes`, `digitalbrain/web_process.py`).
One interpreter runs one thing at a time whatever the cores: pages, graph rebuilds and permission
checks in one fell behind at about thirteen requests a second, with everybody waiting. So
`scripts/serve.py` runs the lanes and supervises uvicorn's workers, which answer. It is unset by default:
2 with `[redis]`, else 1, and more than one is refused without `[redis]` or `shared_streams`, because
Stop would not reach an answer another process is writing. The processes **share** the page and stream
threads (`servers.page_threads`, `stream_threads`) rather than multiplying them, since each thread keeps
a database connection. A child ends when its supervisor does (`follow`), and `runtime-common.ps1`
recognises it by the parent it names. The children import `serve.py` again, so nothing in it runs
outside `main()`. **The supervisor is this repository's** (`digitalbrain/supervisor.py`, over uvicorn's
`Multiprocess`): it never waits on one process to look at another, logs each one that ends
(`web_process_replaced`, with its exit code), tries a failed start again a little later each time, and
after `FAILED_STARTS` with none serving stops with code 3 rather than hold a port nobody answers. On
Windows a stop goes over the process's own pipe - uvicorn's Ctrl+Break reached every program on the
console - and they start listening one at a time, since a socket duplicated just before another listened
is refused its own (error 10022, one pair in three). A server's test says why it never answered:
`tests/serving.Served` keeps what it wrote and its exit code. **A server loads before it listens** (`digitalbrain/warm.py`): URLs, templates and the
modules pages need, or a restart under load kept the first seconds' requests waiting on one another's
imports. It leaves out the provider SDKs, and a failure there is logged, never fatal. Development on
PostgreSQL keeps connections between requests as production does; `test_runner.unpooled` stops tests
doing so, because a kept connection holds the database a test run has to drop.

**Stream views share `STREAM_THREADS` lanes** (`asgi.Streams`). Django's ASGI handler
gives each request a thread for as long as its response lasts (asgiref's
`ThreadSensitiveContext`), so 400 open streams held 400 idle threads; one shared
thread instead admitted twenty readers a second. Each request now gets one of a fixed
set of thread-sensitive contexts, each with its executor made once, by setting
asgiref's `thread_sensitive_context` and filling `context_to_thread_executor` - what
`ThreadSensitiveContext` itself does - and `test_asgi` fails if asgiref renames them.
**A reader gathers words** (`streaming.GATHER_SECONDS`, both followers): after each read
it waits a tenth of a second, so the words written meanwhile come back in one Redis
read and leave in one write. A read and a write per word per reader was the measured
limit.

**Stream capacity is measured, not asserted** (`manage.py load_streams`,
`load_streams.py`). It runs the real application under each server with deployment's
options, in a throwaway database, against a throwaway Redis (`--redis host:port`, never
a deployment's; "fake" for fakeredis), with only the model replaced by a worker writing
twenty words a second. Readers arrive spread over each stage, the first of each answer
starting it, in a client process of their own (`load_clients`, which imports nothing
from Django) so their parsing is not counted against the server. On the development
machine: waitress accepted 12 readers and refused the rest; uvicorn held 50 with pages
at 547 ms p95 (waitress's 12: 594 ms) and 100 with every reader receiving and pages at
1.3 s p95; at 200 admission took ten seconds, so `MAX_ASYNC_READERS` is 100 and a
reader past it is refused (503) for another replica to serve. Change it only with a run.

## Web and worker can run apart

`scripts/serve.py` runs every worker lane inside the web process unless it is started with
`--no-worker`; `manage.py run_worker [--lanes a,b]` runs them in a process of their own
(`DIGITAL_BRAIN_ROLE=all|web|worker|migrate` in `deploy/entrypoint.sh`, and
`docker-compose.scale.yaml` for the split). Chat answers are not a lane - each runs on a
thread its stream request starts - so they stay in the web process either way.

**The lanes that hand outside content to another program run in a sandbox**
(`sandbox` in `docker-compose.scale.yaml`): intake (converters, OCR, the virus scan on
uploads), code-graph (git on a repository) and factory (the Claude CLI over a
repository's code). Same image, `DIGITAL_BRAIN_ROLE=worker` with those lanes, in a
container that is read-only but for `/tmp` and the runtime volume, drops every Linux
capability, cannot gain one (`no-new-privileges`), reads secrets and credentials
read-only and stops at a process and a memory limit - so a parser bug, a runaway
converter or a fork bomb is held to that container. The worker runs the other six lanes,
and a test holds the two lists to `LANES` with no lane in both. Each service's health
check names only its own lanes (`queue_status --check --lanes`). A container that waits
for migrations only reads `/run/secrets`; only the one that applies them must write it.
Still not in a sandbox: chat on Claude starts the CLI on the web container's stream
thread - unless `claude_messages_agents` is on and the application's credential is an API
key, when it is a Messages request from that thread and nothing is started.

**Each container is given only the secrets its role reads** (`deploy/runtime_secrets.py`).
In the split, `platform-secrets` is the store and holds the owner's database password, so
only `secrets-init` and the migrate job mount it. The migrate job writes `runtime-secrets`
from it as its last step. The signing key, the Redis password and the database password the
runtime configuration names are copied on every run, because they are made and rotated in
the store. So is the previous signing key, which is also removed once the store has none:
left behind, an old key would go on accepting sessions after its rotation. Every other
file (credentials) is copied when it is absent or newer in the
store. The other database password is never copied, and is removed if it is found there.
Web mounts the set writable at `/run/secrets`: `seed_application_ai` writes into it, and
it is where an operator mounts a credential now. The worker and sandbox mount it
read-only. `DIGITAL_BRAIN_DATABASE_RUNTIME_ROLE=0`, set on every service, makes the set
carry the owner's password instead. `DeploymentTests` reads both compose files and holds
the owner's password to secrets-init, Postgres and migrate, or `app` when it runs alone.
The store is never pruned, so a rollback finds what it left. Shared by all three still:
the SSO client secret and setup templates, which only web reads. Separate sets would keep
a credential seeded at creation from reaching the lanes until the next deploy. The
all-in-one container is unchanged: there, `/run/secrets` is the store.

**Migrations are applied once, under a lock** (`manage.py apply_migrations`). `migrate`
takes no lock of its own, so two containers starting together both applied the pending
list - which is what held the web container to one replica. The command holds a session
advisory lock on a connection of its own for the whole run; a second caller says it is
waiting, then finds nothing to do. It lifts the 10 s `statement_timeout` for its own
session (an index on a large table outlasts a request's limit) and keeps `lock_timeout`,
trying a migration again only on `lock_not_available` - each is one transaction on
PostgreSQL, so that undoes it whole. The entrypoint never calls `migrate` directly. The
scale overlay runs it as a one-shot `migrate` service (`restart: "no"`) that applies,
writes the signing key if there is none, runs `check --deploy` and exits; `app` and
`worker` start only after it exits cleanly, and the web container waits rather than
applies (`DIGITAL_BRAIN_MIGRATIONS=wait`), so `DIGITAL_BRAIN_WEB_REPLICAS` can be more
than one. The signing key is linked into place, so two writers still end up with one key.
**A migration must be one the previous release can run against**: the new schema is in
place while the old web containers still serve. Add a column nullable or with a
`db_default` - a Python `default` is dropped from the column once it is filled, so the old
release's inserts fail - and remove or rename only a release after the code stopped using
it. `test_migration_job.ExpandContractTests` refuses anything else after 0090 unless it is
named in `CONTRACTS`, the second half of such a pair.

**Every lane but maintenance runs in every process** (`document_worker.SHARED_LANES`).
Each step claims its own row before acting: a document by a conditional update, a job by
a row lock, a Code Factory run, triage, review or index by a guarded status change on
its job token, a poll (CI checks, a branch head) by moving its turn on. Work found by its
age - an index "indexing" ten minutes, a review "reading" fifteen - is touched while it
runs (`keepalive.KeepAlive`), so another process reads a stopped worker, never a slow
one, and a paid review is never paid for twice. Code Factory's lane claims only
`prepare_queued` (`prepare(queued=True)`): a run prepared or failed a moment ago is
finished, and a worker that loses a claim writes nothing to the run it lost.
`test_shared_lanes` stages each race. `run_worker --concurrency factory=2` gives a lane
more threads. **Maintenance is still held by one process** (`LaneKeeper`): a PostgreSQL
session advisory lock on a connection of its own, so `close_old_connections` between
steps never drops it, with a second holder standing by. Its sweeps are cheap and one is
enough. Adding a step to a shared lane means it claims first. **SQLite has no advisory
locks**: there every keeper holds, so never run `run_worker` beside a `serve.py` that runs
its own lanes on the same local database. A session lock does not survive a
transaction-mode pooler, so a worker reaches PostgreSQL directly.

A stop (`SIGTERM`) is honoured **between steps, never inside one**: a conversion or a paid
call that started is finished and recorded. Each holder writes `LaneHeartbeat`;
`manage.py queue_status [--json] [--check]` reports each lane's waiting work, oldest age and
heartbeat - counts and ages only, never a record - and the maintenance lane logs the same
figures every five minutes as `queue_status` events.

`clamd = "host:port"` (or an absolute socket path) scans through a running daemon instead
of a `clamscan` per file, which reloaded the whole signature database for every document.
Fail-closed rules are the same: anything the daemon does not answer `stream: OK` or
`… FOUND` to is unscanned, and signatures more than a week old (from the `VERSION` date)
are refused, as `--fail-if-cvd-older-than=7` refuses them for clamscan.

## Background work is asked for, not scanned for

`jobs.py` / `models.Job`. The graph lane used to compute every application's fingerprint
every two seconds and the connector lane read every connector every ten - a cost that grew
with applications, not with work. **A change now writes a `Job` in its own transaction**:
that is the outbox, so a rolled-back change takes its job with it and no event table is
drained. `triggers.py` asks for `graph_refresh` on anything in `graphs.fingerprint` - a
source saved or deleted, `KnowledgeEntryQuerySet.update`/`delete` on a `GRAPH_FIELDS` field
(querysets send no signal, so the queryset reports itself), graph generation settings, the
Knowledge switch - and `claim_generation` and Retry ask explicitly. `Job.application_id` is
deliberately not a foreign key: deleting an application deletes its sources, each asks for
a refresh, and a job referencing the row being deleted would fail the delete at commit.

**One waiting row per key** (a partial unique index): a burst folds into one job, earliest
due time wins, and `graph_refresh` waits five seconds so it can. `enqueue` folds with an
UPDATE, never a read, so a request racing a claim gets its own row rather than folding into
work already reading. A running job does not count, and `claim` never starts a key that is
running, so a change made mid-rebuild is rebuilt after it. Claims are `SELECT ... FOR
UPDATE SKIP LOCKED` on PostgreSQL and a conditional update on SQLite; an application holds
at most `TENANT_CAP` running jobs per lane. A lease (`LEASE`, renewed by a thread that
first waits a whole interval) is how a dead worker's job comes back: `jobs.maintain` in the
maintenance lane puts it back, or marks it dead past `max_attempts`. **Both kinds are one
attempt**: a failed rebuild was a failed paid call and the scan never repeated those, and
a half-finished import is not repeated by the queue - the schedule asks again. `Later` is
"not yet" (documents still converting) and uses no attempt.

Handlers decide who the work runs as from the thing itself - `run_scheduled` as the
connector's creator, `arm_auto_refresh` as whoever switched it on - re-checked as before.
The scan functions stay as one-shot catch-ups (`process_next_graph`,
`process_next_connector`); the lanes run `jobs.step_for(lane)`. **The reconcile pass**
(`graphs.reconcile_if_due`, every `RECONCILE_INTERVAL`, first as the lane starts) enqueues
every candidate application, for what changed without a trigger: a bulk feature `update`, an
organization reactivated, a restore. Connector scheduling (`connectors.schedule_due`) still
reads due connectors, but only to enqueue; the job re-checks due-ness, since a button press
may have run it meanwhile. `queue_status` counts graph work from jobs, connectors from
due-ness (jobs are written by the lane itself, so a stopped lane would read idle), and each
lane's `dead` jobs.

Intake takes turns (`document_worker.fairly`): the oldest document from an application with
nothing converting, else the oldest, so one large import cannot hold everyone's single upload.
**Jobs take turns the same way** (`jobs.claim`): an application with nothing running in the
lane first, else the oldest up to `TENANT_CAP`. **On PostgreSQL intake and graph run two
threads** (`document_worker.PARALLEL_LANES`, `default_concurrency`, in the web process and
`run_worker` alike; `--concurrency` overrides), so two applications convert and build side
by side - one thread a lane served them in turn, a whole library's conversion and AI build
ahead of the next application's. SQLite keeps one: a graph build holds its only write lock.
The demo build does the same (`rebuild_demo.drive`, one worker an application on PostgreSQL).

## Passages are rows

`KnowledgeChunk` (`chunks.py`) holds each **active** source's passages - the same
`PASSAGE_LENGTH`/`PASSAGE_STEP` windows `retrieve` cuts - written in the transaction that
writes the source: `triggers.entry_saved` and `KnowledgeEntryQuerySet.update` on a
`CHUNK_FIELDS` field call `chunks.sync`, a retirement clears them, a new title or text cuts
them again. They are a copy, never evidence: citations still verify against
`KnowledgeEntry.content`, and a passage counts only while its source's `chunked_digest`
equals its `digest`. Restricted sources keep theirs (lifting is common) and are excluded at
query time like every other path. `retrieve(candidates="chunks")` takes candidates from them
- PostgreSQL's GIN index over the stored `CHUNK_TEXT` column (migration 0088), a substring scan on SQLite -
with the source text deferred, then ranks exactly as the source path does.
`retrieval_candidates` (config) picks the path. The default is **"auto"**, since the
scorecard's Passage answers matched its Keyword answers exactly (14/16, MRR 0.674): an
application answers from passages only while every active source has current ones
(`chunks.complete`), and from sources otherwise - a source with none current is not among
the passages, so answering from them mid-backfill would miss it rather than rank it lower.
"sources" and "chunks" force one path; the maintenance lane backfills a batch at a
time and `manage.py chunk_sources --check` says when it is done. Counting deletions: a source's delete cascades to its passages, so count by model
(`QuerySet.delete()[1]`), never the total.

## Graph versions are rows too

`GraphElement` (`graph_store.py`) holds each source, node and edge of a version **once
for every version it is in**: `first_number`, and `last_number` empty while it is still
current. Version N is the rows with `first_number <= N` and `last_number` empty or
`>= N`, **in `key` order, and reads back exactly as its JSON** - same lists, same order.
Order is kept because a source's own edges are read in list order, in ranking and in the
one-hop expansion (the sources themselves by `graph_ai.reading_order`). A key is a sparse integer; a row stays open only while it keeps its
place among the rows that stay (`increasing`), new rows take keys in the gaps
(`placed`), and a list with no gap left is written afresh - one full write, never a wrong
order. `graphs.rebuild` calls `record` in the transaction that saves the version, so a
rebuild after one source changes closes that source's rows and adds its new ones - 1.4%
of a CarePath version, where the JSON was written whole again.

Edges also carry what ranking reads, derived exactly as `graph_ai.prepare` derives it:
their text, `ranking.terms` of it, the references they name, and whether `walk` may follow
them - all part of the digest, so a node relabelled under an unchanged edge makes a new
row rather than stale terms. PostgreSQL holds the terms and references as generated
arrays with GIN indexes (migration 0089); SQLite matches words in the padded text.

**`graph_candidates = "rows"` (the default) answers graph questions from them**
(`RowsGraph`), and `"memory"` from the prepared JSON; a version not yet recorded as rows
answers from memory either way. `citations_from` asks one interface of
either (`graph_ai.InMemory`): the edges holding a question's terms, ranked by the same
`rank_covering` with the whole version's size and average length (`BM25.population`,
`graph_store.statistics`) - every edge holding a query term is a candidate, so each term's
frequency is already right; the walk and the expansion read the rows touching the nodes
they reach; cross-references read the rows naming the question's references. Verification
is the one path both share. **The scorecard holds them to identical citations** on every
benchmark question and seeded ticket (Graph storage), and measures the cost: 21 ms
against 10 ms on CarePath, where memory is a warm cache - rows do not grow with the
graph, memory does, which is why rows became the default. A question with an embedding
still ranks in memory, where vectors are. Keep that metric at 100%.

The JSON is still written; rows are also read for which sources a version read
(`recorded_sources`, for drift on every chat page and the publish check), which is why
`published_revision` defers `data`. Versions are recorded in number order under a lock
on the application row; one older than the newest recorded is left to its JSON. The
maintenance lane records older versions a few at a time (`record_step`), and
`manage.py graph_store [--check]` does it all or fails on anything unrecorded or not
reading back exactly. **Old versions keep their lists only as rows**
(`graph_store.slim`, the maintenance lane's `slim_step`): once a recorded version reads
back exactly, its sources, nodes and edges leave its JSON and `data["slimmed"]` says so -
never the newest `KEEP_WHOLE` or the latest published. `GraphRevision.from_db` puts them
back on load, so every reader of `data` sees the whole version; a read that skips the
model (`values_list("data")`, `data__sources`) must inflate it too, as `graph_ai.prepared`
and `source_library.graph_usage` do.

**A graph is built a source at a time and takes every source** (`graphs.fragment`). It
used to take the oldest `MAX_SOURCES` (100) and cap the whole graph at 6,000 nodes, so a
large library answered from its oldest hundred documents and whether a row was included
depended on what came before it. Each source's structure is now built from that source
alone - `MAX_NODES_PER_SOURCE` and `MAX_RECORDS_PER_SOURCE` bound one source, never the
graph - and kept per process (`FRAGMENT_CACHE`) by application, entry, title and digest,
so a rebuild after one change reads one source: 1.9 ms for CarePath warm, 45 ms cold.
`build_graph` merges the fragments in source order, nodes in first-seen order with the
first source's copy of a shared value, so its output is **exactly** the single pass it
replaced (held equal on CarePath; `test_graph_per_source`), and it copies what it merges,
so a caller changing the graph never changes the cache. AI entities are capped per source
the same way (`source full`). The fingerprint's limits changed, so every graph rebuilt
once, as a draft. The source check is the one reader still bounded (`source_map.MAX_MAPPED`,
100): it compares every source with every other, and says when it read only the oldest.
What still grows with the library is a build holding every answerable source's text at
once, which AI carry-forward and quote checks read.

**A graph database is a decision with triggers, not a preference** (`graph_scale.py`,
PS-02 of the architecture review). Graphs stay rows in PostgreSQL - one database keeps row
security, backups, transactions and the audit trail together - until one of three measured
limits is reached: relationships in the largest application's newest recorded version
(`MAX_RELATIONSHIPS`, a million), the graph part of an answer on that graph at the 95th
percentile over its own benchmark questions (`RowsGraph.ranked` and the walk, no
verification or model; `MAX_QUERY_MS`, 200), and the hops retrieval may walk
(`graph_ai.MAX_HOPS` against `graph_scale.MAX_HOPS`, 2). Half a limit reads "watch"; the
limit reads "revisit", which means running the spike - Apache AGE inside PostgreSQL first,
then Neo4j, compared on the scorecard's graph questions - not switching. One graph across
applications does not exist by design and is stated, not measured. Administration →
Operations shows it (sizes and times only, no application named, a probe reused for
`CACHE_SECONDS`), Overview lists a limit crossed, `manage.py graph_scale --check` fails on
one, and the scorecard's "Graph database limits crossed" holds CarePath to none. Raising
`graph_ai.MAX_HOPS` past 2 is itself a trigger: decide the store before walking deeper.

## Verified against a live CLI

`agent_runtime/claude_runtime.py:TOOL_PREFIX` — **confirmed**. A live run reported
`mcp_servers: [{'name': 'brain', 'status': 'connected'}]` and a tool list of exactly
`['mcp__brain__fetch_source', 'mcp__brain__search_knowledge']`. The count of 2 also
confirms `tools=[]` disables every built-in tool, MCP tools being additive.

Do not iterate the `query()` stream only until `ResultMessage` and then `break`: that
strands the CLI subprocess, which on Windows keeps a handle on the working directory and
makes `TemporaryDirectory` cleanup fail with WinError 32. Drain to the end.

A live run also confirmed the rest of the Claude path end to end:
`include_partial_messages=True` yields real `StreamEvent` partials (120 events, 33 text
deltas, first delta ~8.7s), the model calls `mcp__brain__search_knowledge` and our handler
runs, and the tool's citations survive verification. Token streaming and the agentic tool
loop both work against the real CLI.

## Known unverified

**Fourteen gates need people or an environment, and no tool here can pass one**
(`revalidation/P-blocked-gates.md`). `revalidation/gates.json` names each gate's figures and who
approves it; `revalidation/tools/gates.py <folder>` reads them and says *attested*, *not met*, *invalid evidence*
(a figure that cannot be what `gates.json`'s `units` say it is - a share of 90, a negative count, a
digest that is not one - or two that contradict each other: a share is judged by its counts, a part
holds no more hits than it has or than the whole leaves for it, and a part nobody defined is refused) or
*no evidence*, never *met*: a local file cannot prove who approved. `--template <GATE>` prints the
files a gate reads with nothing filled in. An approval counts only from the role
ids a gate lists, for the criteria, evidence and policy digests `--bind` prints, and until the date it
names (at most a year); declined, revoked, withdrawn or rejected stands until the same person approves on a
later day. `--package` writes what a release would be decided on and prints its digest, which **the
enterprise's own approval system** records; its `authorization` stays empty and `--verify` says what changed. The measuring is ready:
`delegated_access` (each person's own token against SharePoint or ServiceNow), `permission_rate`,
`recovery_drill.py`, `availability.py` (time nobody watched counts as down), `usability.py` (both write
what their figures came from, and the reader makes every figure again from that rather than checking that
the totals agree; **it runs the collector's own code to do so, so each also needs a check that shares none of it**
- `gates.coverable` for seconds watched; a sheet that names a column twice is refused whole, `--reviews` too), `eval_dataset --questions/--sheet/--reviews/--progress` (people write and review in a spreadsheet; nobody
reviews their own question under any spelling, a change waits for another person, "reviewed" needs
somebody else's kept *accept* **of the question as it now reads** (each sheet row's `binding` names the
dataset, version and reviewer it was exported for; `standing` is the one state anything counts or scores,
and `--reopen` migrates older files; **the reviewed count is one number**, `tally`: different
questions, each with a usable source, whichever screen or file says it - rows are called rows; every
field's type is read before anything defaults it, so a malformed record is a named fault and no part of a
file is written - and
`normalised` keeps a vowel sign, which tells two Hindi words apart), and a share carries its 95% interval), `measure_agents --estimate` (prices a live evaluation, spends nothing), and
`load_mixed`: people, imports, permission refreshes and paid-call queues together at peak, twice it,
in a burst and beside a noisy application (`--processes` as deployed; `load_probe` says where each request's
time went; `--summary` is CI's page, where a missed objective leads), against `revalidation/pilot-profile.json` - whose rates
are **an assumption until `agreed_by` names somebody**. Never fill in an approval or a figure on
anybody's behalf.

No test makes a real provider call. OpenAI is exercised through the real Agents SDK over a
mocked HTTP transport; Claude's `query` is replaced outright, so the bundled CLI
subprocess and the environment scrub are never executed in CI. The OpenAI streaming
runtime has not been run against a live account at all — only its non-streaming sibling
has, through the mocked transport. The Claude Messages adapter is the real `anthropic` SDK
over a mocked transport and has not been run against a live API key, and neither has the
Messages agent runtime built on it (`messages_runtime`, tested the same way inside the real
harness).

Run live, read-only, on 2026-10-19: a scheduled changes-since read through
`jira_records` against the CarePathDev Jira (7 issues full, 1 inside the overlap, the
relative `updated >= "-Nm"` clause accepted) and `github_records` anonymously against a
public repository (148 issues over several pages, pull requests dropped; a read since a
mark returned only later issues, oldest first, all within the full read). The stream
load test has been run only on the development machine, not production hardware.

## Naming

**People read "Knowledge" and "Code"; the code still says graph.** The screens, tags and
messages name the published knowledge graph **Knowledge** ("Knowledge v7") and Code Graph
**Code** ("Code · acme/app v2"); the Graph tab inside Knowledge keeps its name, being the
graph. The feature key `code_graph`, every `code-graph*` URL and route, the worker lane,
module names and the `origin` keys `knowledge_graph`/`code_graph` are unchanged. A Code
Factory citation's stored `origin_label` still reads "Knowledge graph v7" - it is in every
plan already written and in the evidence titles the model reads - so pages and the pull
request body name it with `code_factory_evidence.origin_name` from its origin instead.
Prompts kept the old words deliberately: changing what a model reads is measured for drift
first, not renamed.

`platform_core/agent_runtime/` is deliberately not called `agents` — the OpenAI Agents SDK
owns the top-level `agents` module and is imported from inside this package.

`platform_core/models/` is a package by sub-domain - `accounts` (users, the organization
tree, applications, grants, the audit trail), `ai`, `knowledge`, `operations`,
`code_graph`, `chat`, `factory`, `runtime` - imported in that order, each needing only
those before it; a later one refers to an earlier one's model by its class, never the
other way round (use a string reference instead). Import every model from
`platform_core.models`, which re-exports all of them; a new model goes in its area's
module and in `__init__`. Moving a model between them changes no migration.

Code Factory after approval is five modules: `code_factory_build` (the gates, the
preparation queue, `prepare`, `publish`, the stall and checks sweeps, the refresh),
`code_factory_agents` (each agent, and delivery to GitHub - checks no grant, so call it
only behind `gate`), `code_factory_checks` (verification's checks by rule, pure: a change
that does not parse, or newly imports a module or name of this repository that neither the
change nor the snapshot holds, is refused - parsed with `ast`, never run), `code_factory_local`
(delivery into a folder, its tests) and `code_factory_picture`. **An agent changes only a
file it was shown whole** (`WHOLE_FILE_CHARACTERS`): a longer target is marked too large
and any answer for it dropped, a run whose every target is too large stops before a paid
call, and a changed file the review cannot be shown whole is not offered - a target cut at
that length used to come back without its end, and the review was shown the same cut. The agents module imports nothing from the build module. A test
that patches an agent the build module calls - `run_work_order`, `run_implementation` -
patches it on `code_factory_build`, where `prepare` looks it up; one that patches what an
agent calls patches it on `code_factory_agents`.

Before approval it is three: `code_factory` (the gates, phases, repository pinning,
`evidence_for`, `start_run`, `retry_analysis`), `code_factory_evidence` (code and ticket
passages, labelled by system; reads only) and `code_factory_analysis` (triage, analysis,
design, `ask`, `execute`, `build_plan`, `process_next_run`), which imports from both and
neither imports it. Patch `ask` and `collect_items` on `code_factory_analysis`.

`workbench` keeps writing knowledge, retrieval, conversation storage and
`answer_question`; `knowledge_views` holds the Knowledge screens and `chat_views` the chat
screens, submissions and the streamed answer (`answer_worker`, `run_answer`). Both import
from `workbench` and it imports neither. A test that posts to the chat view and patches
`answer_question` patches it on `chat_views`, where the view looks it up; one that
patches what `answer_question` calls (`lexical_citations`) patches it on `workbench`.
