# Digital Brain desktop review and Claude implementation handoff

15 December 2026 · main · 872fe5b552f8025d3b6f42e8138e727db7022b66

**Decision — proceed with a restricted desktop pilot. Hold broad production and multi-customer rollout.** CI is green on this revision. A separate retry-budget test fails. Enterprise load, recovery, upstream rights and live answer quality still require evidence.

## Instructions for Claude

Use this file as the current handoff. Read REVALIDATION_TRACKER.md and REVALIDATION_RESULTS.md for context. Use DIGITAL_BRAIN_REVIEW.md, DIGITAL_BRAIN_REVALIDATION.md and DIGITAL_BRAIN_REVALIDATION_2.md for historical criteria. Work from current code and tests without consulting the documentation folder. Desktop is the target. Earlier mobile recommendations are superseded. Preserve existing tests, avoid expanding mobile scope, and prioritize desktop workflows, keyboard use, window resizing and Windows display scaling.

Check HEAD and local changes first. Preserve unrelated work. Update the tracker with a separate status and dated evidence for each item below. Implement, test and verify each feasible item, starting with B1. Continue with independent work if a live dependency is missing. No production writes, paid calls, customer data transfers, external messages or disruptive tests without authorization. Use isolated fixtures. Leave prior reviews intact.

## Product and users

Digital Brain connects application knowledge, code and production experience. A team imports approved documents, tickets, incident history and code, builds and publishes knowledge, asks cited questions, investigates changes through Code Factory and triages incidents through ServiceOps. Review and learning can feed evidence back into later work. Preserve the separation between reading evidence, proposing a change, approving it and executing it.

| User | First valuable workflow | Measure |
|---|---|---|
| L2/L3, SRE and production support | Compare an incident with previous cases, runbooks and changes | Time to first useful evidence, investigation time, recurrence |
| Developers, QA and technical leads | Trace a ticket to code and tests, review a plan before delivery | Analysis effort, acceptance and rework |
| New joiners and analysts | Ask what an application does and verify the source | Time to first useful answer and onboarding time |
| Application owners and SMEs | Review stale publications, knowledge gaps and ownership | Coverage, time to publish and repeat questions |
| Architects and delivery managers | Examine portfolio dependencies and operational risk | Confirmed impacts and measured outcomes. Portfolio reporting remains partial |

Best initial market — application maintenance, legacy estates, support transitions and shared service teams. Start with one legacy app, one high-change app and one incident-heavy app. Restrict data to material every pilot member may see, keep human approvals and start read-only. Avoid promising delegated access or production capacity until validated.

## CI evidence and release interpretation

[GitHub Actions run 49494202353](https://github.com/ajitk15/digitalbrain/actions/runs/49494202353) completed successfully on the exact local SHA. The previous two runs failed. The fix provisions pgvector before switching to the non-superuser test owner, handles missing extension privileges and avoids retaining vector-index state from a transaction that can roll back. Keep the database and browser regression tests.

| Job | Confirmed result |
|---|---|
| Standard verification | 3,783 tests, 66 skipped, 88% coverage, lint and scorecard passed |
| PostgreSQL 16 + pgvector dedicated role/isolation/vector selection | 36 tests, one skip. The installed-vector environment excludes the fallback-only case. Forbidden-skip guard enabled |
| PostgreSQL full suite | 3,783 tests, 15 skipped. Non-superuser owner, Redis and Chrome required. Scorecard passed |
| Dependencies | Audit reported no known vulnerabilities in its scope |

The two suites overlap. Do not add their counts. Reconcile C1–C3 with [workflow](.github/workflows/ci.yml) and [isolation tests](platform_core/tests/test_isolation.py). Close the CI rerun dependency. Keep production runtime-role verification distinct from the owner-based test suite. Preserve dedicated role tests and the skip guard. Export named skip reasons and reconcile the prior 16 by name on the next run. Record the exact tested SHA in the tracker and replace stale “uncommitted” statements in the living results file.

## Independent local checks

- Current targeted run under Chrome and SQLite included 198 existing cases, 182 passed and 16 platform-specific skips. I added an in-memory probe to a base fixture that was also inherited by subclasses. Its five extra executions produced three identical cap failures and two duplicate fixture setup errors. Those errors belong to the probe setup. Use the isolated case below for acceptance. [Combined log](.runtime/check-872fe5b/local.log)
- [Disclosure matrix](.runtime/check-872fe5b/A-disclosure-matrix.json) recorded 392 checks, including 344 denied checks, no disclosures and no missing authorized reads. This covers tested synthetic paths.
- [SQLite drill](.runtime/check-872fe5b/drill.json) passed seven checks including manifest comparison, corruption detection and one interrupted job recovery. The in-memory runner refused existing paths and redirected evidence to keep the repository untouched. The shipped script still requires the safety change below.
- [Browser journeys](.runtime/check-872fe5b/E-browser-journeys.json) returned 200 for all 42 desktop combinations at 1280 × 720 across seven screens, three roles and empty/populated data. [Interaction counts](.runtime/check-872fe5b/E-interaction-counts.json) show one action to open the application and three to start an investigation. These measurements do not show time to resolution.
- Both CI scorecards retained 15/16 correct graph sources and 12/16 in the top three across 42 sources. The local carepath seed validator found 16 drafts, two held out and zero reviewed items. Claim support requires separate evaluation.

- [Desktop-only rerun](.runtime/desktop-872fe5b/E-browser-journeys.json) added 1366 × 768, 1920 × 1080 and 1093 × 614 CSS viewports using the same journey suite in memory with a separate log file. All 126 additional cases returned 200 with no journey assertions failing. Across four desktop sizes this is 168 screen combinations. The compact viewport approximates reduced workspace, not actual Windows DPI or a human usability study. The separate retry probe failed once in isolation.

## Desktop experience and acceptance work

The indigo palette, clear active tabs, application context, attention list, primary buttons and explicit source-only mode work well. Keep them. The largest remaining friction is finding the right action in dense navigation and understanding readiness.

| Screen and evidence | What to change | Acceptance |
|---|---|---|
| [Overview](.runtime/check-872fe5b/screens/populated-owner-dashboard-desktop.png) | Add a permission-filtered quick switcher, recent and pinned applications. Preserve portfolio context and filters. Avoid rendering hundreds of full cards up front | Find a known app within two actions using keyboard or mouse at 500 grants. Revoke a grant and verify recents, results and counts update |
| [Application Home](.runtime/check-872fe5b/screens/populated-owner-application-desktop.png) | Differentiate daily work from global Overview. Show freshness, last meaningful change and one role-appropriate task. Replace “next, connectors chosen” with “Choose connectors”. Move the lifecycle tutorial below daily work | Owner, contributor and viewer each see an actionable first screen. Preserve feature switches, empty states and deep links |
| [Viewer Home](.runtime/check-872fe5b/screens/populated-viewer-application-desktop.png) | Match action labels to actual permissions. Check attention.actions and target views. Offer “View investigations” where a user can only read. This is a usability finding, not evidence of an authorization bypass | Follow every visible action for each role. Verify allowed actions succeed, denied actions remain denied, and read-only links are clearly named |
| [Setup](.runtime/check-872fe5b/screens/populated-owner-onboarding-desktop.png) | Make five stages primary. Expand detailed checks within the active stage and move six lifecycle concepts into contextual help. Separate analysis readiness from delivery credentials | Resume without duplicate imports. Test failed sources, AI off, pending publication and setup by a different owner |
| [Chat](.runtime/check-872fe5b/screens/populated-owner-chat-desktop.png) | Consolidate repeated source-only notices. Keep input visible, show source age and open supporting passages alongside the answer | Keyboard-only ask, verify and return without losing draft or scroll. Verify stale or revoked evidence is handled |
| [ServiceOps](.runtime/check-872fe5b/screens/populated-owner-serviceops-desktop.png) | Keep priority and filters. Give the incident queue a clear older-record path beyond the visible recent 100. Add persistent sorting and a details pane if missing | Seed more than 100 cases. Locate an older permitted incident, triage and return with the prior filters and focus |

Test Windows desktop Chrome and Edge at common laptop and monitor sizes, with long names, zoom and 125–150% display scaling. Verify tab order, focus return, readable text, contrast, high-density tables, resizing and screen-reader labels. Collect human task times. Browser geometry alone cannot certify accessibility or usability.

## Next implementation sequence

### 1. P0 — Reopen B1 immediately and extend B7

The new CI fixes did not change [permission refresh](platform_core/permissions.py#L340). sync_jira charges one logical pair before ask, which can retry. An isolated synthetic run on 872fe5b made **2,001 actual issue calls against a 2,000 limit** with 10 accounts, 201 issues and one transient error. No live Jira calls. [Isolated reproduction](.runtime/desktop-872fe5b/local.log)

Add this regression once to BudgetAtScaleTests in platform_core/tests/test_permission_refresh.py. Do not add it to the shared base class.

~~~python
def test_retry_budget(self):
    self.members(10)
    self.issues(201)
    jira = Jira(fail=lambda n: ValidationError("temporary") if n == 2 else None)
    result, actual = self.refresh(jira)
    self.assertEqual(result["retries"], 1)
    self.assertLessEqual(actual, permissions.MAX_CHECKS)
~~~

Charge every attempt at the call site before dispatch. Keep separate counts for logical checks, provider attempts, identity lookups and retries. If the next attempt would exceed budget, persist only completed decisions and resume the unfinished pair. Do not publish partial grants or extend stale authorization. Test first, middle and last attempted calls, repeated failures, throttling, restarts, changed membership and overlapping workers. Rerun 10/100/500/1,000/2,000/2,001 account fixtures. Assert every sync stays bounded, all work eventually finishes, and older work cannot starve. Measure live throughput separately under B10.

### 2. P0 — Protect recovery inputs and make desktop logging reliable

- [Restore helper](revalidation/tools/restore_drill.py) removes an existing supplied directory. Remove this behavior. Refuse an existing target or allocate a fresh, uniquely named child inside an approved parent. Verify existing sentinel files survive successful, failed and repeated runs. Keep signed-off recovery evidence separate from transient outputs. Repeat all seven SQLite checks.
- [Local file logging](digitalbrain/settings.py#L427) produced 761 WinError 32 matches in the combined targeted log and 96 in the benchmark log. These are log matches, not counts of distinct lost events. Use a single writer or process-specific files and an explicit retention policy. Run two concurrent processes through forced rotation, verify all synthetic event IDs and no lock errors. Preserve redaction and production console behavior. Repeat performance measurements after fixing logging.
- Create the optional evidence directory in the test harness before writing outputs. Verify clean checkout runs and isolated parallel runs. Do not commit raw local logs.

### 3. P0 — Close external access and infrastructure gates

| IDs | Accountable group | Required evidence |
|---|---|---|
| A9, A10 | Integration engineering and data owner | Approved metadata visibility rules. Verify upstream delegated rights for ServiceNow and SharePoint, denial, outages, removal, historical answers, cache and exports. Until verified, restrict unsupported connectors to explicitly approved shared data |
| B9, B10 | Data owner and Jira administrator | Agree acceptable revocation delay and prove it under normal load, backlog, identity changes and outages. Measure actual provider calls and rate limits |
| C1–C3 | Engineering | Attach successful CI run, named tests and skip reasons. Demonstrate intended runtime-role behavior, reconnection and worker cleanup. Do not conflate database owner, migration role and application runtime role |
| D4–D6 | Operations | Restore PostgreSQL from a backup with WAL replay in staging, verify files, permissions, vector retrieval and jobs. Exercise failover and rollback. Measure RTO ≤60 minutes, RPO ≤15 minutes and 99.9% availability over an agreed window |
| H6 | Security, privacy and service owner | Independent assurance, operating ownership, incident escalation, data retention and formal go/no-go |

### 4. P1 — Prove enterprise scale, AI quality and user outcomes

[Current benchmark](.runtime/check-872fe5b/bench.json) used bench_overview with 1,10,100,500 applications, five repetitions and one client on SQLite. Synthetic data, warm-up and Windows logging errors make these exploratory medians. All measured routes returned 200.

| Applications per user | Owner Overview | Viewer Overview | Owner application Home | Viewer Home |
|---:|---:|---:|---:|---:|
| 1 | 28.7 ms | 21.1 ms | 49.0 ms | 31.8 ms |
| 10 | 82.4 ms | 63.2 ms | 43.5 ms | 34.1 ms |
| 100 | 129.9 ms | 119.5 ms | 57.7 ms | 48.8 ms |
| 500 | 445.7 ms | 333.4 ms | 91.5 ms | 86.4 ms |

Owner and viewer Overview query counts held at 123 and 112 between 100 and 500 grants while elapsed time increased. Profile template rendering, sidebar hierarchy, payload size and per-application processing before selecting optimizations. Batch or paginate visible content and retest correctness of permission-filtered aggregates.

- **G2/G3.** Use PostgreSQL, pgvector, Redis and separate web, worker and sandbox roles. Establish pilot peak, fixtures and latency targets before measurement. Run steady state, twice expected peak, burst, noisy tenant, interruption and recovery. Mix search, chat streams, ingestion, incident work and permission refresh. Measure throughput, p95/p99, queue age, errors, time to first token, resource use, cost and tenant fairness. Test viewer and owner with completed and incomplete setup. Verify pgvector is actually used, because the code permits memory fallback. Do not translate grant count into concurrent capacity.
- **F3/F6.** Diagnose the four top-three misses without tuning on held-out data. Preserve the existing scorecard. Obtain 500+ independently reviewed examples across code, knowledge and operations. Include conflicts, staleness, ambiguous and unanswerable questions. Evaluate authorized live providers only with approved data and budget. Targets are ≥90% correct top-three retrieval, ≥95% supported claims and zero unauthorized disclosures in the access suite. Report denominators by domain and role.
- **E11/H5.** Test the desktop changes with new users and experienced operators. Proposed goals include first useful answer under five minutes, setup under 15 minutes with prepared credentials, over 90% unassisted task completion and usability score above 80. Run a 4–6 week pilot, 30–50 users across 3–5 apps. Establish baselines first. Compare onboarding, incident investigation, ticket analysis, repeat SME questions, adoption and satisfaction. No invented savings.
- **H1–H4.** Preserve transparent knowledge health indicators and unknown values. Turn stale sources into assignable work with an owner. Add scoped dependency impact, handover readiness and time-saved reporting with drill-down evidence. Verify aggregates against fixture calculations, withdrawn access, duplicate data and unknown measurements. An inventory or report template alone does not establish delivered capability.

## Verification and handback

1. First reproduce the issue, write or identify the relevant tests, make a small change and rerun the failing scenario plus adjacent tests. Save sanitized before/after results with revision, command, dataset and environment.
2. Run targeted Django tests, the desktop browser journeys, migration checks, lint, production preflight, scorecard and the complete CI matrix on the final revision. Inspect actual job logs and explain skips. Never change the baseline simply to pass.
3. Update REVALIDATION_TRACKER.md and REVALIDATION_RESULTS.md. Use VERIFIED only for a demonstrated acceptance criterion. Distinguish implemented but unverified, failed and blocked work. External dependencies must identify owner and next action. Include a rollout decision for pilot, departmental, enterprise and multi-customer use.
4. Keep the application modular. Avoid a rewrite or new infrastructure without measurements. Prioritize B1, recovery safety and logging before expanding scope. Continue all locally feasible work while external checks are pending.
5. Links under .runtime are local evidence and may not travel with Git. Preserve a sanitized summary. The supplied terminal evidence concerns the tested revision only. Recheck any later commits.
