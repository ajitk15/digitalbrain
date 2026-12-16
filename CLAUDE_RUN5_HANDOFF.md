# Digital Brain — Run 5 review and Claude handoff

**Reviewed revision** fe9d799a732dea6c9d2419c25011f83c145ea2d0. Desktop only. The documentation folder was excluded. Keep the restricted pilot. Hold unrestricted production, regulated deployments and multi-customer expansion.

## What changed

| Evaluation | Original 55 accepted | New accepted | Outstanding | Evidence |
|---|---:|---:|---:|---|
| 1 — initial | — | — | — | No common tracker yet |
| 2 — e16b2eb | — | — | — | No common tracker yet |
| 3 — b9e0526 | 38 reported | — | 17 reported | B1 subsequently challenged |
| 4 — 872fe5b | 38 adjusted | — | 17 | B1 reopened, C2 accepted |
| 5 — fe9d799 | 41 | 14 | 14 | 55 of 69 current tracker rows marked verified |

Three original rows advanced since Run 4. B1 now passes the exact one-retry regression. C1 and C3 have database CI evidence. C2 was already counted. The 14 added rows are A11, D7–D8, E12–E18, H7–H9 and Z1. They include new features and verification work. They do not represent 14 additional original defects. Original completion is 74.5%, expanded tracker completion is 79.7%. Neither is a production readiness probability. The 14 external gates remain open. The risk review below is additional to the tracker.

## Evidence and limits

[Green CI on 944774c](https://github.com/ajitk15/digitalbrain/actions/runs/49549338373) covers identical executable code. Only four Markdown files and one CI evidence text file changed through fe9d799. The two latest runs on fe9d799 were still executing at the last check. Confirm their final status before signing off Z1 against that exact SHA.

- Standard and PostgreSQL jobs each discovered 3,879 cases, with 66 and 15 skipped respectively. Dedicated database job ran 36 with one skip. Coverage 88%. Both scorecards passed without improvement. Do not sum overlapping suites.
- [Retry simulation](.runtime/run5-fe9d799/permission-refresh-retries.json) at 2,001 accounts and five issues completed in six syncs. At most 2,000 actual issue calls per sync, 10,106 provider attempts overall. Identity lookups are separate. No live Jira verification.
- [Disclosure matrix](.runtime/run5-fe9d799/A-disclosure-matrix.json) included 560 checks, 494 denials, zero observed disclosures and zero missing permitted reads. This is synthetic coverage.
- [Desktop results](.runtime/run5-fe9d799/E-desktop-chrome.json) show 12 screens across five Chrome viewport sizes, 60 checks with no layout problems reported. Tests passed for switching at 500 grants, finding an older incident, retaining sort, keyboard evidence navigation, guided setup and assigning stale knowledge. Viewport simulation cannot replace actual Windows scaling or human testing.
- [Home](.runtime/run5-fe9d799/desktop/chrome-laptop-1366x768-application.png) now presents Ctrl+K search, Pin, freshness and one highlighted next action. [ServiceOps](.runtime/run5-fe9d799/desktop/chrome-laptop-1366x768-serviceops.png) now supports incident search and preview. Long technical incident titles still wrap to many lines at laptop width. Consider an optional compact row with the complete accessible title in Preview. Test keyboard and pointer return, persistent filters and long identifiers. Do not remove existing accessibility assertions.
- AI retrieval remains 15/16 found and 12/16 top three. Local validator found 16 unclassified drafts, two held out, zero independently reviewed. A passing regression scorecard demonstrates stability only.

- [Local suite](.runtime/run5-fe9d799/tests.log) reported 266 tests with one Edge class skip in the sandbox. A separate [Edge run](.runtime/run5-fe9d799/E-desktop-edge.json) passed all 60 screen checks outside the sandbox. No WinError 32 matches in the local suite. Concurrent log rotation, sentinel preservation and signed-evidence protection passed.
- [SQLite recovery](.runtime/run5-fe9d799/drill-20261215-190626-liif6i6_/report.json) passed all seven checks using the shipped script. PostgreSQL recovery remains open.
- [Single-client SQLite benchmark](.runtime/run5-fe9d799/bench.json) used five repetitions. At 500 grants owner Overview median was 326.7 ms versus 445.7 ms last time, viewer 197.4 versus 333.4 ms. Owner Home median was 75.6 ms, viewer 61.6 ms. Run 4 logging errors and different host load confound comparisons. These are observations, not concurrent capacity.

## Instructions for Claude

Work against the current HEAD in C:\workspace\digitalbrain. Check Git status first, preserve unrelated changes and keep prior reviews intact. Use the desktop scope and the existing REVALIDATION_TRACKER.md and REVALIDATION_RESULTS.md. Exclude the documentation folder. Do not repeat closed work without evidence of regression. Continue independent engineering work when external approval or infrastructure is unavailable. Use synthetic data and isolated services. Do not access production, incur provider charges, transmit customer data or make external changes without explicit authorization.

### First changes to implement and verify

1. **Review the audience change when accepting learned knowledge.** See A11’s residual note, [learning.accept](platform_core/learning.py#L371), [workbench.add_knowledge](platform_core/workbench.py#L46) and [learned template](templates/learned.html). The existing decision to accept a restricted incident can turn its content into an application-wide source. The accepting user is checked. This is a deliberate policy boundary and risk, not a demonstrated unauthorized read. Add a regression with two users whose source rights differ. Verify the derived record’s provenance, visibility, downstream retrieval, history and revocation. Preserve the originating restrictions by default. If a broader publication is authorized, require an explicit audience preview, separate approval, redaction review and audit record. Resolve policy with A10. Test revocation between opening the review and committing it. Ensure deleted or unresolvable origins do not silently broaden access.
2. **Make the Edge check trustworthy.** In [EdgeDesktopTests](platform_core/tests/test_browser_desktop.py), distinguish missing executable from a launch failure. This run found Edge installed but a closed process was reported as “not installed”. Provide an explicit required-Edge mode for Windows validation. A present browser that fails to launch should fail that job with a sanitized reason. Test missing executable, launch failure and valid browser. Keep Linux CI portable.
3. **Profile before optimizing.** Measure query counts and timings for owner and viewer on comparable fixtures. At 500 applications the owner Home used 64 queries versus 44 previously. Trace the cost of freshness, role checks, pins and recent items. Avoid removing security checks. Require unchanged role results, no cross-user cache reuse and bounded query growth.
4. **Clarify impact and ROI.** H8 currently matches component names. Label candidate impacts as inferred, provide evidence and handle identical component names across distinct systems. Add stable service/repository identifiers before presenting confirmed cross-application links. H9 depends on owner timings. Display denominator, baseline age and missing measurements. Preserve negative savings and exclude duplicate results. Test mixed permissions, ambiguous names, stale baselines and revoked access.
5. **Improve investigation density.** In desktop ServiceOps, test long incident titles with a large queue. Offer an optional compact view while retaining full text in Preview, visible priority and keyboard focus. Compare time to identify and open a case. Treat this as product polish, not a production blocker.

### Remaining 14 tracker gates

| IDs | Who must contribute | Acceptance and next step |
|---|---|---|
| A9, A10 | Integration and data owners | Verify delegated ServiceNow and SharePoint permissions with approved accounts. Test loss of access, outages, cached results, counts, exported metadata and derived content. Obtain approval for the visibility policy. Until then use only explicitly shared data |
| B9, B10 | Jira administrator and data owner | Agree maximum revocation delay. Measure it on an approved tenant at peak membership and throttling. Count retries and identity calls separately. Retain the regression for the 2,000-attempt ceiling |
| D4, D5, D6 | Operations | Stage PostgreSQL point-in-time recovery including files, jobs and vectors. Record recovery time ≤60 minutes and loss ≤15 minutes, failover and rollback. Collect availability over an agreed period for the 99.9% objective |
| E11 | Product and representative desktop users | Test first useful answer under five minutes, basic setup under 15 minutes, over 90% unassisted completion and SUS above 80. Check real Windows scaling and screen-reader use |
| F3, F6 | SMEs and AI lead | Commission 500+ independently reviewed questions across domains, with role and evidence labels. Separate dev and held-out data. Diagnose four top-three misses, then evaluate approved models against ≥90% top-three retrieval, ≥95% claim support and zero unauthorized disclosures |
| G2, G3 | Performance engineering | Define pilot peak and latency/error budgets first. Combine ingestion, chat streams, incident work, search and refresh on PostgreSQL/pgvector and Redis. Sustain twice pilot peak. Record p95/p99, queue age, errors, fairness, throughput and recovery |
| H5, H6 | Delivery lead, privacy, security and operations | Collect baselines before a restricted 3–5 application, 30–50 person pilot over 4–6 weeks. Compare incident time, ticket effort, onboarding and repeat questions. Obtain independent assurance, service ownership and documented go/no-go |

### Completion protocol

For each row record expected behavior, baseline, regression test, implementation, exact command, environment, revision, result and evidence. Never mark a gate verified solely from a mock, a skip, tooling availability or a green aggregate. Run adjacent tests and full CI on the final code. Record named skip reasons, repeat the restore drill in a fresh disposable directory and verify desktop evidence. Keep real-world gates open until demonstrated. Report progress for the original 55 and expanded 69 separately. If adding new tasks, give them new IDs. Do not count an inventory as a delivered business result.

Local evidence under .runtime may be absent in another checkout. Reproduce with manage.py test for the changed test modules since 872fe5b plus test_permissions, test_knowledge_health and test_restore_check. Set REVALIDATION_EVIDENCE to a dedicated folder and DIGITAL_BRAIN_REQUIRE_BROWSER=1. Run manage.py bench_overview --sizes 1,10,100,500 --repetitions 5, manage.py eval_dataset revalidation/eval/carepath-seed.json and revalidation/tools/restore_drill.py with a disposable parent. Verify the database and credentials are isolated first.
