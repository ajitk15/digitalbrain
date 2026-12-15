# Digital Brain revalidation — 15 December 2026

Compared [original review](DIGITAL_BRAIN_REVIEW.md) with commits f06ccda, 37c51cb and e16b2eb after c5d1819. Code, tests and browser observations only. Documentation folder excluded. Keep the controlled pilot, hold unrestricted rollout. This report is an addendum, not a replacement for the original acceptance criteria.

## What changed and how to close the remaining gaps

| Original item | Verified progress | Remaining acceptance work |
|---|---|---|
| 7.1 Source permissions | [Query filtering](platform_core/models/knowledge.py#L225) and [regressions](platform_core/tests/test_permissions.py) cover Jira tickets, detail, graph/export, linked work, learning and tools. | [Policy](platform_core/permissions.py#L20) still allows some counts and connector visibility. ServiceNow and SharePoint lack delegated enforcement. Restrict pilots to mutually authorized data. Test historical answers, cached and derived content after revocation. Define metadata visibility and verify each connector before mixed-access use. |
| 7.2 Refresh | Never-checked records are prioritized. Checks due at 24h, expire at 72h. Backlog exposed. | [Loop](platform_core/permissions.py#L225) allows one entire issue even above the budget. At 2,001 matched accounts it can make 2,001 issue checks. Implement resumable bounded batches, avoid publishing partial grants, prove progress for older records under continuous arrivals and agree a revocation deadline. |
| 7.3 Isolation | [Tests](platform_core/tests/test_isolation.py) cover cross-application behavior and reconnects. Application-layer cases passed. | Run the skipped PostgreSQL role, row-security and pgvector cases in the production-like CI configuration. Retain evidence for reconnect and worker cleanup. |
| 7.4 Recovery | [Restore verifier](platform_core/management/commands/verify_restore.py) and consistency tests added. | Record a manifest alongside a backup, restore to isolated infrastructure, compare, exercise interrupted work and failover. Measure against 60 min recovery and 15 min data loss targets. |
| 5–6 UX | [Home](.runtime/recheck-application.png) offers four useful starting actions and attention items. [Setup](.runtime/recheck-onboarding.png) explains the two defaults. | Setup still shows 15 checks. Group them into five guided stages. Remove duplicate setup prompts. Keep the sixth cycle tile from sitting alone on desktop. Make [mobile tabs](.runtime/recheck-mobile.png) discoverable and expose the next step without clipping. Validate with populated data and non-owner roles. |
| 8 AI | [Chat evaluation](platform_core/chat_pack.py) adds abstention and clarification scoring. Scorecard passes. | No measured gain on original retrieval set. Extend to 500+ independently reviewed questions, grade claim support separately from citation integrity and evaluate live models under approved conditions. |
| 9 Scale | [Overview](platform_core/tests/test_overview.py#L314) bulk loading scales well in query count. | Measure incomplete setup, viewers, parallel users, realistic PostgreSQL data, ingestion and AI queues. Require sustained throughput, p95/p99, errors and recovery against agreed targets. |
| 10–13 Product and pilot | The new home is a useful starting point. | No new evidence establishing portfolio ROI, knowledge health, impact analysis, role-based task completion or pilot business outcomes. Retain original roadmap gates. |

## Independent test evidence

- 420 checks including temporary browser inspection. 404 passed, 16 skipped (5 pgvector, 5 roles, 6 row security). Local SQLite. First run had 31 errors and one failure. A shorter process-local TEMP and TMP under .runtime resolved them without source edits. [Rerun log](.runtime/recheck-short.log).
- To reproduce, use the original section 14 selection plus test_isolation, test_restore_check, test_overview, test_readiness, test_vector_index, test_chat_pack, test_graph_read_again, test_documents, test_serviceops and test_database_roles. The temporary capture and separate scale probe were in-memory tests. This is targeted coverage, not full CI.
- Chrome checked seven owner pages at 1280 and 390 px. No page-wide horizontal overflow. The missing logo is consistent with the fixture overriding BASE_DIR to a temporary folder. Normal default_logo() returned 334,188 bytes. Verify in a branded deployment before treating this as a product issue.
- [Scorecard](.runtime/recheck-scorecard.log) via manage.py scorecard --check, 42 sources and 16 questions. Graph retrieval 15/16, top three 12/16, citations reverified 100%, zero restricted-source hits in tested AI paths. No baseline regressions. Citation re-verification does not establish factual answer accuracy.
- Separate passing probe using OverviewAtScaleTests.add and queries, one timed Django test-client request per size including query capture, setup-complete synthetic owner, SQLite. 1 app = 27 queries / 65 ms, 10 = 29 / 36 ms, 100 = 29 / 158 ms, 500 = 29 / 286 ms. Single observations, no concurrency or production latency claims.

## Decision

First close connector and revocation policy gaps. In parallel collect production-engine isolation and recovery evidence. Then run mixed workload and AI evaluations and simplify first use. Keep sample data or approved shared-access sources in the pilot. The original business targets remain proposals. Local logs and screenshots referenced here live under .runtime and may not travel with a Git checkout.
