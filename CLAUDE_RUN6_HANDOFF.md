# Digital Brain | Run 6 independent review and Claude handoff

Reviewed 77701912d3baac0ff83f9a122f1144857430d101 on main. Desktop scope. Excluded the documentation folder. **Decision — approve only a restricted pilot using mutually authorized data and human approvals. Hold broader production.** The gate reader reports zero of 14 external gates met against the available evidence directory. This does not establish what evidence might exist elsewhere.

## Six-run comparison

| Run | Revision | Verified / tracked | Outstanding | Graph found / top three | Major change |
|---|---|---|---|---|---|
| 1 | Initial working tree | No comparable tracker | Unknown | 15/16 · 12/16 historical baseline | Identified source visibility, setup and scale gaps |
| 2 | e16b2eb | No comparable tracker | Unknown | 15/16 · 12/16 | Application Home, Jira filtering, restore verifier and bulk Overview |
| 3 | b9e0526 | 38/55 reported | 17 reported | 15/16 · 12/16 | Five-stage setup and checkpointing. Independent retry test challenged B1 |
| 4 | 872fe5b | 38/55 adjusted | 17 | 15/16 · 12/16 | Reopened B1 and accepted CI guard C2 |
| 5 | fe9d799 | 55/69 · 79.7% | 14 | 15/16 · 12/16 | Three old items closed and 14 new verified rows |
| 6 | 7770191 | 72/86 · 83.7% | 14 | 16/16 · 12/16 | 17 new verified rows and zero previously blocked gates closed |

Original 55 remain 41 accepted and 14 blocked, or 74.5%. Current 72 is the tracker count, not a count of independent production fixes. New rows are A12–A17, D9, E19–E20, F7, G4–G6, H10–H11, P1 and Z2. The approval-reader gap below warrants reopening part of P1 or a separate defect. G5 verifies that the harness measures load, not that every objective passed.

## Evidence

- [CI for e400bb7](https://github.com/ajitk15/digitalbrain/actions/runs/49601157568) passed on the same executable code. HEAD changed only tracker, reports and evidence. Standard suite 4,004 tests, 66 skipped, 88% coverage. PostgreSQL suite 4,004 tests, 15 skipped. Dedicated database run 36 with one skip. Windows desktop 18 tests. These overlap. Do not sum them. [Exact HEAD run](https://github.com/ajitk15/digitalbrain/actions/runs/49606668397) was in progress at last check.
- [Disclosure matrix](.runtime/run6-engine/A-disclosure-matrix.json) grew from 560 to 875 synthetic checks. 794 denials, zero disclosures and no missing permitted reads. Restricted learning now carries audience restrictions and provenance. Revocation, reviewed publication and filtering before retrieval have regression coverage. A9 and A10 still require external proof.
- [Desktop](.runtime/run6-7770191/E-desktop-chrome.json) compact incident rows showed nine instead of three cases at 1366 × 768, and 18 instead of nine at 1920 × 1080. Automated geometry does not certify human usability. Browser launch failures and missing installations now have separate handling.
- [Five-repeat local SQLite benchmark](.runtime/run6-bench.json) at 500 grants, single client. Owner Overview median 248.5 ms vs 326.7 ms in Run 5, owner Home 67.0 vs 75.6, viewer Overview 130.7 vs 197.4, viewer Home 71.5 vs 61.6. Owner Home query count dropped from 64 to 49. Viewer Home timing rose despite fewer queries. Repeat on comparable infrastructure before calling that a regression. Grants are not concurrent users.
- [PostgreSQL recovery drill](revalidation/evidence/D9-recovery-ci.json) reports successful point-in-time restore, standby promotion, restart, lost-server recovery and previous-release rollback on a seven-source fixture. These are CI results, not a production-sized staging exercise.
- [Mixed workload](revalidation/evidence/G5-mixed-load-ci.json) passed assumed peak, twice peak and noisy-neighbour phases, but its overall result is false. Four-times burst offered 404 requests in 30 seconds, with zero failed requests and no unfinished work. Home p95 2,202 ms vs 1,000 limit, incident queue 1,545 vs 1,000, incident detail 2,623 vs 1,500. Search and chat met their limits. [Repeated runs](revalidation/evidence/G5-burst-runs.txt) vary widely. This workload used an assumed profile.
- Standard and PostgreSQL scorecards both found 16/16 graph sources, up one. Top three remain 12/16. Local evaluation seed has 16 drafts, two held out and zero independently reviewed. A perfect source-found figure on 16 items does not establish answer accuracy.

- Local rerun passed [377 targeted engineering tests](.runtime/run6-tests.log) and [19 desktop/browser tests](.runtime/run6-browser.log) without skips. Chrome and [Edge](.runtime/run6-7770191/E-desktop-edge.json) each reported 60 screen checks without layout problems. The new checklist probe below was separate. Live integrations, production recovery and pilot participation were not exercised locally.

## Claude implementation brief

Work from the current tree. Read the current tracker and results. Leave earlier reviews intact. Exclude the documentation folder. Desktop is the target. Start with these two issues and keep the 14 external gates separate from engineering preparation.

### 1. Correct the release checklist before relying on its decision

[Approval reader](revalidation/tools/gates.py#L61) checks for a populated role but never compares it to the required approver. [Gate definitions](revalidation/gates.json) have empty evidence lists for A10 and B9. I reproduced B9 reporting met in isolation with an unrelated role and no recorded deadline. This is a reporting integrity issue. It did not change a real approval or demonstrate a runtime access failure.

Regression fixture using only an in-memory mock from the project root:

~~~python
import json
from unittest.mock import patch
from revalidation.tools import gates
b = next(g for g in json.loads(gates.Path("revalidation/gates.json").read_text(encoding="utf-8"))["gates"] if g["id"] == "B9")
fake = {"B9": {"decision": "approved", "by": "Synthetic tester",
               "role": "Test observer", "on": "2026-01-02"}}
with patch.object(gates, "read", return_value=fake):
    result = gates.judge([b], ".")
    assert result["met"] == 0
~~~

This assertion currently fails. Add a durable test in test_open_gates.py. Define structured required approver roles, support multiple distinct approvals where required, and validate against a trusted sign-off source or label manual attestations as unverified. Separate display labels from policy. B9 needs an explicit numeric maximum delay with units and scope. A10 needs a versioned policy reference. Bind approvals to evidence revisions, reject missing, malformed, mismatched, obsolete or declined decisions, and test positive controls. Do not fabricate real approvals. Report the residual limits of a local JSON checker.

### 2. Address burst latency and distinguish a completed measurement from a passing objective

Reproduce the supplied peak, twice peak, burst and noisy-neighbour profile on isolated PostgreSQL and Redis. Use the same fixtures and thresholds. Collect queue wait, CPU, worker saturation, connection wait, query time, renderer time, completion time and errors. Compare one and multiple web processes under equal resources. Profile before choosing a fix. Repeat at least three times and retain every run. Include p95 and p99. Do not hide failures by averaging them. Surface a failed assumed profile in the CI summary. For an agreed release profile require all mandatory phases to pass. Preserve the current load report when a phase fails. Keep G2 and G3 open until the pilot owner agrees the profile and a representative deployment passes.

### 3. Finish the remaining evidence with named owners

| IDs | Owner | Next evidence required |
|---|---|---|
| A9, A10 | Integration, security and data owners | Demonstrate delegated SharePoint and ServiceNow access including revoked rights, downstream derived records and exports. Approve metadata policy. Use only approved shared sources until then |
| B9, B10 | Data owner and Jira administrator | Set maximum revocation delay, then demonstrate real throughput, quota behavior, backlog and refresh delay against it |
| D4, D5, D6 | Operations | Restore production-sized staging data with files, keys, indexes and queued work. Verify ≤60 min recovery and ≤15 min loss, failover, rollback and 99.9% over agreed observation window |
| E11 | Desktop product owner | Real Windows scaling, assistive technology, first answer under five minutes, setup under 15, over 90% unassisted completion and usability score above 80 |
| F3, F6 | Knowledge owners and AI evaluation lead | 500+ independently reviewed questions, at least two reviewers and 80 held out. Diagnose four top-three misses without tuning on held-out data. Evaluate approved models, target ≥90% top-three and ≥95% claim support. Report abstention and unauthorized disclosures independently |
| G2, G3 | Performance engineering | Resolve the measured burst misses and validate the agreed pilot profile as above |
| H5, H6 | Delivery, privacy, security and service owners | Baseline and measure 3–5 applications, 30–50 users for 4–6 weeks. Record actual time, adoption and quality outcomes, independent assurance and go/no-go |

### Verification and handback

Update REVALIDATION_TRACKER.md and REVALIDATION_RESULTS.md. Use distinct IDs for new defects. Show original 55 and expanded 86 separately. Record regression before fix, commands, expected and observed behavior, test failures and skips, links to sanitized evidence and exact tested revision. Rerun both desktop browsers, relevant integration tests, CI database jobs, scorecards and the gate reader on the final code. Keep blocked work open until evidence exists. No production changes, paid calls, external sharing or live customer data without explicit authorization. Continue locally feasible work independently. Local .runtime links may not travel with Git.
