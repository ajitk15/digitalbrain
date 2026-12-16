# Digital Brain — Run 8 desktop review and Claude handoff

16 December 2026 · main · 5a23a0a372d3ef0815fb8bacff9dd1af943e65ff

**Decision** — Continue a limited pilot with approved shared data and human oversight. Hold unrestricted production. The exact-commit CI passed. Correct stale evaluation reviews before counting them toward AI acceptance. The documentation folder was excluded.

## Eight-run comparison

| Run | Revision | Tracker verified | Open | Source found / top three | Main result |
|---|---|---|---|---|---|
| 1 | Initial | No common tracker | Unknown | 15/16 · 12/16 historical | Original product and engineering review |
| 2 | e16b2eb | No common tracker | Unknown | 15/16 · 12/16 | Home, Jira visibility, bulk Overview and restore verifier |
| 3 | b9e0526 | 38/55 reported | 17 | 15/16 · 12/16 | Guided setup and permission checkpoints. B1 challenged |
| 4 | 872fe5b | 38/55 adjusted | 17 | 15/16 · 12/16 | C2 accepted and B1 reopened |
| 5 | fe9d799 | 55/69 | 14 | 15/16 · 12/16 | Three original closures plus 14 new verified rows |
| 6 | 7770191 | 72/86 | 14 | 16/16 · 12/16 | Derived access, recovery and load harness. Burst and approval gaps |
| 7 | b7e8f59 | 81/95 | 14 | 16/16 · 12/16 | Approval roles, warm-up, two web processes and load thresholds |
| 8 | 5a23a0a | 88/102 reported | 14 | 16/16 · 12/16 | Seven engineering rows added. Recommend reopening F8 |

Run 8 reported 86.3%. After the proposed F8 correction the independent assessment is **87/102 (85.3%), 14 external items and one engineering defect**. This file leaves the tracker unchanged. Six additional rows accepted since Run 7. The original 55 remain 41 accepted and 14 blocked. Added rows are G11 startup, G12 benchmark, P5 approvals, P6 evidence checks, F8 evaluation review, B12 revocation simulation and Z4 integrated validation. Tracker completion is not a production readiness score.

## First Claude task — F8 review integrity

Read [apply_reviews](platform_core/eval_dataset.py#L256), [CSV command](platform_core/management/commands/eval_dataset.py#L102) and [tests](platform_core/tests/test_eval_dataset.py). An obsolete sheet can approve a replacement expected source when ID and question remain the same. The importer checks the question but does not bind the decision to all the content reviewed.

I reproduced this in memory. B and C exported the same draft. C changed the expected source to billing-v2. B accepted an old sheet showing billing-v1. The importer recorded one acceptance, zero refusals, current item reviewed by B, progress reviewed=1 and no schema errors. The seed contains zero reviewed items. No real decision was changed.

Add a regression to the Django evaluation tests. The final assertions describe the required result and currently fail.

~~~python
from platform_core import eval_dataset as e

d = {"version": 1, "name": "synthetic", "items": [{
    "id": "q1", "author": "A", "question": "Who owns billing?",
    "expected": ["billing-v1"], "domain": "ops", "split": "dev",
    "review": {"state": "draft"}
}]}
b = e.sheet(d, "B")[0]
c = e.sheet(d, "C")[0]
assert e.apply_reviews(d, [dict(c, decision="change", new_expected="billing-v2")],
                       "C", "2026-12-15") == (1, [])
done, refused = e.apply_reviews(d, [dict(b, decision="accept")], "B", "2026-12-16")
assert done == 0 and refused
assert e.progress(d)["reviewed"] == 0
~~~

1. Bind each exported row to a stable dataset identity and item revision covering ID, question, expected sources, domain, author and split. Do not invalidate an unrelated question solely because another row changed. Do not trust edited spreadsheet cells as authoritative provenance.
2. Validate the binding before accepting, rejecting or changing an item. Refuse stale and unbound decisions with an actionable re-export message. Preserve earlier decisions as history. Define migration for old sheets and prior acceptances.
3. Test command-level CSV round trips for changed sources, changed domains, stale changes and rejections, refreshed acceptance, disputed results, duplicate decisions, unrelated edits and different datasets reusing IDs. Ensure stale decisions cannot increase F3 counts or enter held-out scoring.
4. Rerun evaluation, gate tests and full CI. Mark F8 verified only when the stale import fails safely and a fresh one succeeds. Keep F3 and F6 open until actual independent reviews and approved live-model evidence exist.

## Evidence

[Exact-commit CI](https://github.com/ajitk15/digitalbrain/actions/runs/49808167274) passed. Standard and PostgreSQL suites each ran 4,080 tests with 66 and 15 skips respectively. Database subset 36 with one skip. Windows desktop job 51. Coverage 88%. Recovery simulation passed. Both scorecards retained 16/16 found and 12/16 top three. Totals overlap. A separate workflow for the same SHA was running at first check.

- [Local engineering run](.runtime/run8-tests.log) passed 501 of 506. Five server tests failed while Python reconstructed a socket in the Windows sandbox. [Full module rerun](.runtime/run8-web.log) outside the sandbox passed all 33, including the five. No application edits between attempts. Retain the diagnostics. The exact environmental cause is unconfirmed.
- [Desktop tests](.runtime/run8-browser.log) passed 19/19. [Chrome](.runtime/run8-desktop/E-desktop-chrome.json) and [Edge](.runtime/run8-desktop/E-desktop-edge.json) each passed 60 screen checks. These are automated checks, not human acceptance.
- [Disclosure matrix](.runtime/run8-engine/A-disclosure-matrix.json) recorded 875 synthetic checks, 794 denials, zero observed disclosures and no missing authorized reads. [Simulated removal](.runtime/run8-engine/B12-revocation-delay.json) reached 71.5 hours at 72-hour expiry and 11.5 hours at 12-hour expiry. Neither is an approved business requirement.
- [Controlled comparison](revalidation/evidence/G12-dashboard-repeat.json) compared Runs 6 and 7 at 500 grants with 210 requests per page per arm in 21 retained blocks. No page met the defined slowdown rule. This resolves the Run 7 timing concern for those revisions.

CI offered 3,070 requests in four assumed-profile phases with 0% failures. Burst p95 in milliseconds at 404 requests in 30 seconds follows.

| Route | Run 6 | Run 7 | Run 8 | Limit |
|---|---:|---:|---:|---:|
| Home | 2202.1 | 166.0 | 143.8 | 1000 |
| Search | 1920.4 | 145.2 | 118.9 | 2000 |
| Incident queue | 1544.6 | 118.0 | 90.7 | 1000 |
| Incident detail | 2623.1 | 225.3 | 169.7 | 1500 |
| Chat | Within limit | 178.5 | 151.6 | 3000 |

## Remaining 14 external gates

The local gate reader reported 0/14 confirmed and 0/14 attested using revalidation/evidence. It cannot authenticate external sign-off. Use the existing [action register](revalidation/ACTION-REGISTER.md) and identify external evidence separately.

| IDs | Owner | Required action |
|---|---|---|
| A9, A10 | Security, integration and data owners | Demonstrate delegated SharePoint and ServiceNow access, withdrawal, metadata, derived records and exports. Approve the versioned policy |
| B9, B10 | Data owner and Jira administrator | Define allowed revocation delay, match expiry to the decision and measure real backlog, outage, throttling and retry behavior |
| D4–D6 | Operations | Stage full-size PostgreSQL recovery, files, keys, indexes, failover and rollback. Record ≤60 min recovery, ≤15 min loss and 99.9% availability with maintenance exclusions |
| E11 | Desktop product owner | Real Windows scaling and assistive technology. First useful answer under five minutes, setup under 15 minutes, over 90% unassisted task success and usability score above 80 |
| F3, F6 | Knowledge owners and AI lead | Fix F8 first. The seed has 16 unclassified drafts, two held out and zero reviewed. Obtain 500+ independent reviews, at least two reviewers and 80 held-out items. Target ≥90% top-three retrieval, ≥95% supported claims and zero unauthorized exposure in approved evaluation |
| G2, G3 | Service owner and performance team | Agree actual workload, peak, duration and limits. Repeat the two-warmed-process profile in representative infrastructure. Record all p95/p99, errors, resource use, fairness and recovery through twice peak, burst and noisy-neighbour tests |
| H5, H6 | Delivery, security, privacy and operations | Establish baselines. Pilot 3–5 apps with 30–50 users for 4–6 weeks. Measure outcomes, obtain independent assurance and a formal decision |

## Claude handback

Check HEAD and preserve unrelated edits. Maintain desktop scope, exclude the documentation folder and preserve earlier evaluations. Begin with F8. Update REVALIDATION_TRACKER.md and REVALIDATION_RESULTS.md with before/after evidence, commands and tested revision. Keep original 55 and expanded 102 denominators separate. Never close a production requirement from local attestations, simulations or skipped tests.

Run affected Django modules, Windows process supervision outside the restricted sandbox where authorized, Chrome and Edge journeys, the scorecard and full CI. Continue independent work where external evidence is missing. No production changes, customer data transfers, paid calls or external messages without authorization. Return a verified/failed/blocked matrix, residual risks and rollout decision. Local .runtime links are workspace-only.
