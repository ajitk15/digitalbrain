# Digital Brain — independent revalidation, 15 December 2026

Reviewed b9e0526 against e16b2eb, the original review and the Claude handoff. Documentation folder excluded. Keep a restricted shared-data pilot. Hold unrestricted enterprise, regulated and multi-customer rollout. No application source or prior tracker was edited.

## Findings to act on

1. **Reopen B1, P0.** The strict 2,000-call limit fails under retries. [sync_jira](platform_core/permissions.py#L435) charges once per account/issue pair, while [ask](platform_core/permissions.py#L340) can call the provider again. An independent synthetic run returned asked=2000, retries=1, actual issue calls=2001. Standard 2,001-member simulation finished five issues in six syncs with 10,005 issue calls and 12,006 identity lookups, but zero retries. Count every actual provider attempt before dispatch, retain separate logical and retry counters, checkpoint on exhaustion, and verify that resumption neither skips an unfinished check nor publishes partial access. Test a retry on the last available call and multiple transient errors. Recheck B7 for retry coverage.
2. **Windows local logging.** The final targeted run emitted 982 WinError 32 matches for rotating .runtime/events.jsonl. Tests still passed. This is a local logging reliability issue, not evidence of a production outage. Isolate test log files per process or use a shared log writer. Verify concurrent local processes can rotate without dropped events, then repeat timings.
3. **Recovery drill safety.** [restore_drill.py](revalidation/tools/restore_drill.py) removes an existing directory supplied as its base. Change the helper to create a unique child and refuse existing targets. Add a sentinel preservation test. For this review only, the in-memory runner rejected existing directories and wrote its report separately. All seven SQLite drill checks passed, including inconsistent data detection and exactly one interrupted-job recovery. No production-engine restore, PITR or HA drill was performed.
4. **Evidence boundaries.** Claude’s tracker counted 38 verified, 3 pending and 14 blocked out of 55. These are tracker labels, not independent completion counts. The results file still identifies an uncommitted e16b2eb baseline. Record final tested HEAD and CI outcomes. H1 is an inventory, not delivery of every capability. F2 validates tooling, not reviewed AI quality.

## Reproduce the additional failing test

Add this method to BudgetAtScaleTests in platform_core/tests/test_permission_refresh.py using its existing imports and fixtures, then run that test in isolation. The independent probe used the same Fixture in memory. No live Jira calls.

~~~python
def test_retry_budget(self):
    self.members(10)
    self.issues(201)
    jira = Jira(fail=lambda n: ValidationError("temporary") if n == 2 else None)
    result, actual = self.refresh(jira)
    self.assertEqual(result["retries"], 1)
    self.assertLessEqual(actual, permissions.MAX_CHECKS)
~~~

## What passed and what remains

| Area | Independently checked | Outstanding |
|---|---|---|
| A | Disclosure matrix 392 checks, 344 denied, zero disclosures or missing permitted reads. Classification required before import. | SharePoint and ServiceNow delegated access, metadata approval. Restrict shared imports to universally authorized content. |
| B | Checkpoint, expiry, fairness and normal-case scale tests passed. | Retry budget above, live Jira throughput and agreed revocation deadline. |
| C | SQLite application checks passed. [GitHub run](https://github.com/ajitk15/digitalbrain/actions/runs/49483102024) had audit and SLO jobs passing, verify and postgres still running at last check. | Verify actual production-engine test results before closing C1–C3. |
| D | Isolated SQLite manifest, restore, consistency and interruption drill passed. | PostgreSQL recovery within 60 min and 15 min loss objectives, failover, rollback, availability history. |
| E | 126 browser combinations, 3 roles, 3 sizes, 2 states, 7 pages. All returned 200. One interaction to open app, three to start investigation. Mobile tabs fit, duplicate setup prompt removed, desktop cycle fits and logo renders. | Human task completion and accessibility validation. Simplify competing progress labels (five stages, ten checks, six lifecycle tiles). Replace “next, connectors chosen” with “Choose connectors”. |
| F | Scorecard passed. Graph retrieval 15/16, top three 12/16, citation recheck 100%, restricted hits zero in tested paths. | Seed validation found 16 drafts, 14 development and 2 held out, zero reviewed. Need 500+ independently reviewed items, 90% top-three, 95% claim support and live evaluation. |
| G | Local single-client SQLite benchmark at 1, 10, 100 and 500 apps. At 500 the dashboard median was 472 ms owner and 358 ms viewer. Query counts held at 123 and 112 respectively from 100 to 500. | Three repetitions plus logging errors make timings exploratory. Different fixtures from prior review. Test sustained mixed workloads on PostgreSQL, twice pilot peak with agreed thresholds. |
| H | Knowledge health and portfolio test modules passed. Pilot measurement scaffolding exists. | Real outcomes, baseline ROI, impact analysis, user studies, operational and independent assurance. |

## Local evidence

The .runtime files are local only. Targeted suite selected all changed test modules since e16b2eb plus database_roles, vector_index, restore_check, overview and browser.PagesTests. Used SQLite, Chrome required, short temporary paths and an existing REVALIDATION_EVIDENCE directory. First run had five evidence path errors because the output folder was missing. Rerun 387 total, 371 passed, 16 skipped. The additional retry assertion failed separately.

- [Suite](.runtime/independent-final.log), [retry](.runtime/independent-retry.log), [disclosure matrix](.runtime/independent-review/A-disclosure-matrix.json), [refresh](.runtime/independent-review/permission-refresh-scale.json)
- [Drill](.runtime/independent-review/drill.json), [scorecard](.runtime/independent-score.log), [benchmark](.runtime/independent-review/bench.json)
- [Browser results](.runtime/independent-review/E-browser-journeys.json), [mobile](.runtime/independent-review/screens/empty-owner-application-phone.png), [desktop](.runtime/independent-review/screens/empty-owner-onboarding-desktop.png)
