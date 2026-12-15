# Claude Code task — Close and verify Digital Brain’s remaining gaps

Work in C:\workspace\digitalbrain. Act as the implementation engineer and release reviewer. Implement the outstanding work, run the tests, inspect the results and leave reproducible evidence for an independent reviewer. Continue beyond planning. Do not stop at the first successful change or the first blocked integration.

## 1. Establish scope and baseline

1. Read DIGITAL_BRAIN_REVALIDATION.md in full. Treat every sentence in its remaining acceptance work column and decision as in scope. Read DIGITAL_BRAIN_REVIEW.md for the original acceptance criteria, especially sections 5–13 and 16. Keep both reports unchanged. Exclude the documentation folder from this review and implementation. Follow applicable repository instructions.
2. Record current Git HEAD, working tree status, environment, relevant CI jobs and enabled services. Compare against e16b2eb if available. Preserve existing work. Recheck current behavior before editing. Do not reimplement working features or treat earlier conclusions as proof.
3. Create REVALIDATION_TRACKER.md at the repository root. Map every requirement to an individual row with a stable ID, original review section, expected behavior, priority, baseline, owner or dependency, status, test IDs, evidence path and remaining work. Split large items into independently testable rows. Include operational and human acceptance gates separately from code tasks.
4. Run a baseline before changes. Preserve reproducible failures, skipped tests and a fresh scorecard. If a historical artifact no longer exists, regenerate observations from the current code. Use synthetic fixtures and isolated databases. Preserve the existing modular Django design, application grants, audit history, approval gates, feature switches and direct URLs.
5. Complete all local work possible. Use only already authorized isolated services and approved data. Do not touch production, run disruptive tests against shared environments, send customer information to a provider, incur charges or trigger external writes without explicit authorization. When a dependency is unavailable, prepare the runnable check, identify exactly what is missing and continue independent work.

## 2. Mandatory verification protocol for every tracker row

Allowed statuses are OPEN, IN PROGRESS, IMPLEMENTED — VERIFICATION PENDING, BLOCKED, FAILED and VERIFIED. Only VERIFIED counts as complete.

1. Define a falsifiable acceptance criterion and expected result before editing. Define the test environment and any numeric thresholds before measuring.
2. Reproduce the defect or establish the missing behavior. Add a durable regression test that fails for the intended reason before the fix where feasible. For a performance issue, capture the before measurement. For a control already working, retain an independent passing test and code reference.
3. Implement the smallest maintainable fix at the shared decision point. Include necessary migrations, safe backfills, observability and rollback. Do not weaken a guard, delete a failing assertion, loosen a threshold, hide a skip or overwrite a benchmark baseline to make a result pass.
4. Run the new test, adjacent module tests, and affected integration and browser journeys. Cover positive, denied, empty, error, retry and concurrency cases where relevant. Reproduce the original scenario after the change. Inspect actual outputs, including rendered screens for UX changes.
5. Save sanitized evidence under a dedicated revalidation evidence directory. Record exact commands, working directory, revision and relevant working diff, environment, fixtures, expected versus actual results, duration, exit code and passed/failed/skipped counts. Retain reviewable summaries outside ignored runtime folders. Never include credentials or sensitive raw records.
6. If anything fails, diagnose and fix the cause, then rerun. A skipped, mocked, unavailable, flaky or unexecuted required check cannot establish the corresponding live claim. A passing mock may close a unit-test row only. Keep the parent item open while required child checks remain unresolved. Reopen a previously verified row if later changes invalidate its evidence.
7. Mark VERIFIED only after reviewing passing evidence for every acceptance condition. Update the tracker after each change. Rerun the integrated suite on the final revision and reconcile all statuses before reporting.

## 3. Workstreams in priority order

### A. P0 — Source confidentiality and revocation (7.1)

Start in platform_core/permissions.py, models/knowledge.py, connectors.py, graphs.py, chat_views.py, learning.py, factory_views.py and tests/test_permissions.py. Trace other consumers instead of assuming this list is exhaustive.

- Build a connector × role × surface matrix for Jira, ServiceNow, SharePoint and other enabled source types. Explicitly distinguish approved application-wide data from restricted or unclassified information. Verify application membership before source access.
- Implement delegated or equivalently verified per-user access for SharePoint and ServiceNow where available. When upstream access cannot be determined, keep restricted imports and reads unavailable and explain the limitation to administrators. Do not silently fall back to a broad service account. Keep connector parity pending until demonstrated against an approved environment.
- Define which metadata may be visible, including counts, badges, connector names, titles and relationships. Default to withholding restricted metadata unless an approved rule permits it. Apply decisions consistently to lists, details, downloads, exports, search, graphs, vector retrieval, chat, APIs, tools, code analysis, incident evidence, learning, background work and portfolio summaries.
- Preserve provenance for derived content. Re-evaluate authorization when reading cached results, saved answers, prior conversations, summaries and published versions. Handle mixed-source content, revocation, cache invalidation, in-flight work and legacy records. Document migration and rollback that preserve confidentiality.
- Verify with two members who have different upstream rights, an application outsider and a second organization. Test before and after warm cache, access removal, re-login, republication, source failure and restoration. Assert both permitted access and absence of unauthorized content in rendered responses, downloadable outputs, stored-result views and captured model inputs. Require zero unauthorized disclosures in this matrix.

### B. P0 — Bounded permission refresh (7.2)

- Confirm MAX_CHECKS, current 24-hour refresh and 72-hour expiry. The previous first-issue exception could exceed 2,000 checks for 2,001 matched accounts. Implement resumable bounded batches with stable checkpoints, safe concurrency, retry handling, rate-limit handling and fairness for older records under continuous arrivals.
- Define how membership, source revision or policy changes invalidate outstanding batches. Never publish incomplete grant lists as authoritative. Apply known revocations promptly. A failed refresh must not extend expired access. Expose backlog, oldest pending age, errors and last successful completion without leaking protected information.
- Test 10, 100, 500, 1,000, 2,000 and 2,001 matched users. Count actual issue-permission calls separately from identity lookups and retries. Prove the configured budget is respected, every eligible issue progresses, interrupted batches resume safely, stale approvals expire, and later completions cannot restore revoked access. Include boundary timestamps, worker overlap and persistent new arrivals.
- Measure time to revoke and refresh. Obtain an agreed maximum revocation delay from the appropriate owner. Until agreed, record measured behavior and mark the policy decision pending. Do not treat the existing expiry as automatic approval.

### C. P0 — PostgreSQL isolation and vector retrieval (7.3)

- Inspect .github/workflows/ci.yml, platform_core/tenancy.py, database_roles.py and tests/test_isolation.py, test_database_roles.py and test_vector_index.py. Reproduce the intended PostgreSQL and pgvector setup with separate migration and least-privileged runtime identities.
- Reconcile the previous 16 skips by test name, including five vector, five role and six row-security cases. Run each in the correct supported environment, including separate CI jobs if required. Require evidence that relevant tests executed. Add CI checks so missing prerequisites cannot generate a misleading green production-engine job.
- Verify cross-organization and same-organization application isolation, legitimate reads and writes, connection reuse, reconnects, exceptions, worker cleanup, caches, files, vector matches and scoped portfolio aggregation. Confirm the runtime identity actually exercised the intended database policies.

### D. P0 — Backup, recovery and availability (7.4)

- Inspect platform_core/restore_check.py, management/commands/verify_restore.py and deployment configuration. Inventory external infrastructure before duplicating it. Prepare a repeatable isolated drill using synthetic records, original files, knowledge versions, indexes, queued work and test credentials.
- Record the verifier manifest consistently with a real backup. Restore into a separate disposable environment, compare with the manifest, then validate application reads, retrieval, permissions, original files, job resumption and graph integrity. Confirm the verifier reports an intentionally inconsistent synthetic fixture.
- Exercise staging failover, service restarts, interrupted workers and deployment rollback. Verify retry safety and no duplicated side effects using isolated adapters. Record elapsed outage, time to validated service and the latest recoverable committed marker. Compare with proposed RTO ≤60 minutes and RPO ≤15 minutes. A successful consistency check alone does not close recovery or availability. Track 99.9% availability separately over an agreed observation window.

### E. P0/P1 — Onboarding, home and mobile UX (5–6)

- Use platform_core/readiness.py as the authoritative readiness model. Group the existing checks into five guided stages — select application, choose outcome, connect sources, process and validate, then ask or investigate. Keep all necessary detailed checks, publication and approvals. Require delivery credentials only for the workflows that need them.
- Preserve the useful Home actions and show a single setup prompt with progress and the next permitted action. Support resume, retry without duplicate imports, disabled modules, pending processing, failed imports, unpublished knowledge and AI-off modes. Give non-owners a useful route forward.
- Fix the isolated sixth knowledge-cycle tile on desktop. Ensure mobile navigation makes every destination discoverable and the next step remains readable. Check keyboard navigation, focus, screen readers, contrast, zoom, long names and touch interaction. Verify default and custom branding using a realistic static-assets fixture before changing the logo implementation.
- Add persistent Playwright journeys for owners, contributors and viewers with empty and populated applications. Include home, overview, setup, chat, operations, graph and documents. Capture before/after evidence at 390 × 844, tablet and 1280 × 720 or wider. Test actual reachability, internal clipping and keyboard use, not just page width.
- Measure first useful answer under five minutes, basic setup under 15 minutes with prepared credentials, frequent app access within two interactions and investigation start within three. Track representative first-time users separately against the original unassisted completion and usability targets. Browser automation cannot establish human usability scores.

### F. P1 — AI quality, retrieval and evidence (8)

- Preserve the original scorecard and rerun it after every retrieval change. Historical graph results were 15/16 found and 12/16 top-three across 42 sources. Diagnose misses on a development set, improve retrieval and ranking where justified and retain regression coverage. Keep held-out evaluation data separate from tuning data.
- Build tooling and an evaluation set of at least 500 distinct, representative questions spanning applications, knowledge, code and incidents. Include role restrictions, ambiguities, contradictions, stale sources and unanswerable questions. Record expected evidence, answer criteria, reviewer, review state, dataset version and duplicates. Generated drafts do not count as independently reviewed examples.
- Score correct top-three retrieval, citation validity, factual support per material claim, answer correctness, abstention, clarification, unauthorized disclosure, latency and cost separately. Publish denominators, failures and per-domain results. Target ≥90% correct top-three retrieval, ≥95% citation support and zero unauthorized disclosure in the access suite. Re-resolving a link does not establish claim support.
- Run live-model evaluations only with approved data, provider and budget. Record model, prompt, retrieval and dataset versions. Keep independent review and live quality gates pending when unavailable.

### G. P1 — Representative performance and reliability (9)

- Turn the previous temporary dashboard probe into a reproducible benchmark. Test 1, 10, 100 and 500 applications, incomplete and completed setup, different roles and realistic PostgreSQL data. Compare against the original single-request SQLite observations without treating them as service guarantees.
- Define workload mix, host resources, warm-up, duration, repetitions, concurrency and pass thresholds before running. Include parallel dashboard requests, search, streaming chat, incident work, ingestion, permission refresh and AI queues. Exercise sustained load, bursts, noisy tenants and recovery. Separate simulated provider throughput from real provider performance.
- Measure request count, throughput, p50/p95/p99, errors, queue age, time to first token, completion, memory, CPU, database connections and tenant fairness. Profile, fix measured bottlenecks, then rerun the identical workload. Demonstrate sustained twice-expected pilot peak against agreed objectives before claiming capacity. If pilot peak or objectives are unknown, report exploratory data separately.

### H. P1/P2 — Portfolio intelligence, business value and pilot (10–13)

- Inventory each original section 10 capability explicitly. Implement remaining portfolio health, knowledge gaps, ownership, stale information, recurrence, dependency and impact analysis, authorized drill-down and ROI reporting. Reuse existing features. Track transition, modernization and integration opportunities separately where dependencies or business decisions remain. Do not broaden connector rollout before authorization is verified.
- Define each metric, denominator, time window, owner, source evidence and unknown state. Distinguish measured outcomes from estimates. Test mixed permissions, incomplete data, duplicates, stale inputs, contradictory evidence, empty sets and exact calculations on known fixtures. Verify aggregates respect the viewer’s scope.
- Prepare repeatable role-based task scenarios, baseline measurement, instrumentation and an anonymized pilot report. Use the original 3–5 applications, 30–50 users and 4–6 weeks as proposed pilot scope. Track onboarding, search, investigation, ticket effort, repeated SME questions, weekly adoption, satisfaction and disclosure against section 12. Report actual measurements only. Leave real participation, external assurance, operational ownership and sign-off open until evidence exists.

## 4. Final integrated verification

Use the repository's actual environment and CI commands. On Windows the following are starting points from the repository root. Verify the database is disposable before running. If long Windows paths interfere, use a short dedicated temporary directory for the current process and record the workaround.

~~~powershell
$env:DIGITAL_BRAIN_REQUIRE_BROWSER = '1'
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.\.venv\Scripts\python.exe manage.py collectstatic --noinput
.\.venv\Scripts\python.exe manage.py test
.\.venv\Scripts\python.exe manage.py scorecard --check
~~~

Check every exit code. Run targeted tests during development and the full relevant CI matrix at the end, including lint, production preflight, PostgreSQL, pgvector, browser tests and migrations from representative prior state. Run recovery, performance, AI and manual acceptance checks separately. Explain every skip and rerun it in its proper environment. Record remaining blockers explicitly. Reconcile differences from the original 420 checks, which included a temporary browser probe. Do not optimize for matching a test count.

## 5. Required delivery

Leave the working implementation, durable tests, safe migration and rollback instructions, REVALIDATION_TRACKER.md and REVALIDATION_RESULTS.md. Keep reports concise and link each result to its evidence. Include the final tested revision or working-tree fingerprint, exact commands, reproduced defects, fixes, before/after metrics, screenshots, unresolved risks and decisions required. Remove temporary sensitive artifacts without deleting user files.

End with a table containing requirement ID, verified outcome, evidence, status and remaining dependency. Give separate decisions for restricted pilot, departmental deployment, unrestricted enterprise use and multi-customer deployment. Keep unrestricted rollout on hold while applicable P0 gates lack evidence. State precisely which fixes passed, which are implemented but awaiting verification and which remain blocked. Never substitute a readiness score, test count or code inspection for the required acceptance evidence.

Begin now with the baseline and tracker. Then implement and verify workstream A and proceed through all remaining workstreams without waiting for routine confirmation. If context is interrupted, resume from the tracker and recheck the current revision before continuing.
