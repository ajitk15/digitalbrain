# Digital Brain — Run 7 report and Claude handoff
16 December 2026 · main · b7e8f594a9a6fbb1084f663ee113ec5123559bcf · desktop only

**Release decision** — The two Run 6 engineering issues passed their retests within the tested scope. Continue a restricted pilot with approved shared data and human approvals. Hold unrestricted production. No external acceptance gate closed in this run. Source code, tests and CI evidence were used. The documentation folder was excluded.

## Compare all seven runs

| Run | Revision | Tracker accepted | Outstanding | Graph found / top three | Main evidence |
|---|---|---:|---:|---|---|
| 1 | Initial tree | No common tracker | Unknown | 15/16 · 12/16 baseline | Product review, original gaps |
| 2 | e16b2eb | No common tracker | Unknown | 15/16 · 12/16 | Application home, Jira checks, Overview optimization |
| 3 | b9e0526 | 38/55 reported | 17 | 15/16 · 12/16 | Onboarding, checkpoints, B1 challenged |
| 4 | 872fe5b | 38/55 adjusted | 17 | 15/16 · 12/16 | CI skip guard accepted, retry overrun reopened |
| 5 | fe9d799 | 55/69 | 14 | 15/16 · 12/16 | Three original items closed plus 14 newly verified |
| 6 | 7770191 | 72/86 | 14 | 16/16 · 12/16 | Derived access, recovery and load harness. Wrong-role and burst issues |
| 7 | b7e8f59 | 81/95 | 14 | 16/16 · 12/16 | Approval binding, server warm-up, two web processes and checked load thresholds |

Run 7 adds nine verified tracker items D10, P2–P4, G7–G10 and Z3. Two address prior review findings. The original cohort remains 41/55 accepted and 14 blocked. Expanded completion moved from 83.7% to 85.3%. This is a record of accepted work, not a production confidence score. The historic qualitative enterprise assessment was 6.5, 7.5, 8, 8, 8.5 and 8.5 out of 10. Keep 8.5 provisionally until externally validated.

## Evidence and retests

[Exact-commit CI](https://github.com/ajitk15/digitalbrain/actions/runs/49772826737) succeeded. Standard and PostgreSQL suites each ran 4,045 cases with 66 and 15 skips respectively. Dedicated role/isolation/vector selection ran 36 with one skip. Windows desktop job ran 18. Coverage 88%. CI recovery drill passed. Both scorecards retained 16/16 graph sources found and 12/16 top three. Suites overlap. The local seed remains 16 drafts, two held out, zero reviewed.

**Approval reader.** Repeated the Run 6 in-memory B9 test with role “Test observer” and no deadline. It now returns no evidence, zero attested, zero met and go=false. No approvals were modified. [Code](revalidation/tools/gates.py) checks required roles, distinct people, dates, criteria, terms and evidence bindings. The local reader intentionally never authorizes release. Its best result is attested. The actual release decision needs independent identity and evidence verification. Running the reader against revalidation/evidence returned zero attested and zero confirmed out of 14. This is limited to that directory.

**Burst retest.** Latest CI used PostgreSQL, Redis, two warmed web processes and an assumed pilot profile. All four phases met the configured objectives with 0% failed. Peak offered 606 requests in 180 s, 2× offered 1,212 in 180 s, 4× offered 404 in 30 s, noisy neighbour offered 848 in 90 s. CI now uses --check. Durations below are p95 milliseconds.

| Route | Run 6 | Run 7 | Limit |
|---|---:|---:|---:|
| Home | 2202.1 | 166.0 | 1000 |
| Search | 1920.4 | 145.2 | 2000 |
| Incident queue | 1544.6 | 118.0 | 1000 |
| Incident detail | 2623.1 | 225.3 | 1500 |
| Chat | Within limit | 178.5 | 3000 |

[Controlled repeat evidence](revalidation/evidence/G7-burst-runs.json) showed 0/3 on the old one-process configuration. After changes, one process passed 3/6, two passed 6/6 and three passed 6/6 across cold and warm samples. Retain two warmed processes as the tested reference. Confirm the actual deployment uses this topology. The CI workload does not establish a concurrent-user limit or a live AI provider SLA.

**Local verification.** [Engineering run](.runtime/run7-tests.log) passed 464 of 465. ServedTests timed out waiting for its two-process localhost server in the Windows sandbox. The same class passed in 3.532 seconds outside the sandbox. No code change. The isolated pass does not establish the exact cause. Retain both outcomes. [Desktop suite](.runtime/run7-browser.log) passed 19/19 with both browsers required. [Chrome](.runtime/run7-desktop/E-desktop-chrome.json) and [Edge](.runtime/run7-desktop/E-desktop-edge.json) each reported zero layout problems over 60 checks. [Disclosure matrix](.runtime/run7-engine/A-disclosure-matrix.json) had 875 checks, 794 denials, zero observed disclosures and zero missing permitted reads.

[Five-repetition SQLite benchmark](.runtime/run7-bench.json) at 500 grants, single client, median ms. Owner Overview 312 vs 248.5 last run, owner Home 138.7 vs 67, viewer Overview 231.6 vs 130.7, viewer Home 68.9 vs 71.5. Query counts unchanged at 88/49/72/38. Other tests overlapped and the sample is small. Recheck under controlled conditions before calling this a regression.

## Claude — next actions

Work from the current revision and preserve unrelated edits. Read REVALIDATION_TRACKER.md, REVALIDATION_RESULTS.md and this report. Exclude the documentation folder. Maintain desktop scope. Do not repeat completed work without a regression. Record status, command, environment, SHA, expected and actual results for each task. Do not modify prior evidence or invent approvals.

1. **Make release authority explicit.** Keep local attestations distinct from trusted release decisions. Identify the accountable release owner and existing external approval system. Prepare a signed-off evidence package with criteria, policy versions, evidence digests, approvers and dates. If a trusted verifier is required, implement only against agreed identity and authorization rules. Never convert editable local JSON into a release authorization. Test altered evidence, expired or revoked decisions, mismatched roles, duplicate people, missing deadlines and explicit declines.
2. **Check local reproducibility.** Repeat ServedTests inside the supported Windows environment. Capture sanitized child startup diagnostics on timeout in place of discarding all stderr. Check port cleanup and supervisor shutdown. Rerun the 500-grant owner/viewer benchmark on both revisions sequentially on the same idle host with identical data, warm-up and at least 30 repetitions. Record median, p95, query count and host load. Profile regressions only if reproducible. Preserve CI load thresholds and cold/warm repeats.
3. **Advance the following 14 gates.** Prepare runnable checks for missing data, assign a named owner and attach real evidence when authorized. Keep blocked gates open. Do not access production, contact others, use paid providers or transmit customer data without authorization.

| IDs | Owner | Required acceptance |
|---|---|---|
| A9, A10 | Integration, security and data owners | Validate delegated SharePoint and ServiceNow rights with real approved test accounts including revocation, metadata, derived knowledge and exports. Obtain approval tied to the visibility policy version |
| B9, B10 | Data owner and Jira admin | Agree maximum revocation delay with units and scope. Compare configured expiry and measured delay under throttling, backlog and outages. Record actual requests and retries |
| D4–D6 | Operations | Stage production-sized PostgreSQL point-in-time recovery including files, keys and indexes. Exercise failover, restart, rollback and duplicate prevention. Demonstrate ≤60 minutes recovery, ≤15 minutes loss, 99.9% availability over agreed window with maintenance exclusions shown |
| E11 | Product and desktop users | Test representative owner, contributor and viewer journeys, real Windows scaling and assistive technology. First answer under five minutes, setup under 15, over 90% unassisted and usability score above 80 |
| F3, F6 | SMEs and AI lead | Obtain 500+ independently reviewed examples, at least two reviewers, at least 80 held out. Current seed is all drafts. Diagnose four ranking misses on development data. Run approved live evaluation. Target ≥90% correct top-three, ≥95% claim support and zero unauthorized exposure. Preserve abstention and uncertainty reporting |
| G2, G3 | Service owner and performance engineering | Agree actual peak, workload, infrastructure and thresholds before testing. Rerun peak, twice peak, burst and noisy-neighbour phases on representative PostgreSQL/Redis infrastructure. Retain every repeat, including failures, p95/p99, error rate, queue age, saturation and recovery. Do not reuse an assumed profile as contractual proof |
| H5, H6 | Delivery, privacy, security and service owners | Record baselines, pilot 3–5 applications and 30–50 users for 4–6 weeks. Compare operational and onboarding outcomes with similar cases. Obtain independent assurance and a formal release decision |

### Handback

Reproduce with manage.py test for modules changed since 7770191 plus permissions, permission_refresh, local_tools, knowledge_health, serviceops_permissions, serviceops, disclosure_matrix, derived_audience, hidden_sources_steer_nothing, lists_stay_flat, overview, restore_check, stewardship, ranking, passage_placement and component_identity. Run test_browser_desktop, test_browser_start and test_browser.PagesTests with both browser requirements enabled. Use isolated databases. Run the full CI matrix on any new code. Recheck revalidation/tools/gates.py against the intended evidence directory. Never weaken the reader to obtain a pass.

Return changes, evidence links, remaining limitations and separate decisions for pilot, departmental, enterprise and multi-customer deployment. Keep the original 55 and current 95 denominators visible. Count a closed external requirement only when evidence and authorized independent confirmation exist. Local .runtime links are workspace-only. Preserve sanitized summaries separately.
