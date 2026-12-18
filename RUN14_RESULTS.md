# Run 14 results

18 December 2026 · Windows desktop · start `2cf6c618bab0870199a6997c86796f70d65c9b2b` · tested code `198578cbf2e33432a4b44b9694cd828c70e942bb` · branch `run14` · [CI run 50275189109](https://github.com/ajitk15/digitalbrain/actions/runs/50275189109), seven of seven jobs passed

Features stayed frozen. This is for independent revalidation: nothing here is self-signed. Evidence index: [revalidation/RUN14-EVIDENCE.md](revalidation/RUN14-EVIDENCE.md). Tracker: [REVALIDATION_TRACKER.md](REVALIDATION_TRACKER.md).

## The three counts

| Count | Result |
|---|---|
| Engineering items independently confirmed | **1 of 3**: E31. P1 and D12 had further defects, which this pass corrected, so each needs somebody other than its author to confirm it again |
| Qualifying external closures | **0 of 14** |
| External blockers left | **14**: A9, A10, B9, B10, D4, D5, D6, E11, F3, F6, G2, G3, H5, H6 |

Tracker: **117 of the fixed 133** verified (116 at the start), 2 pending, 14 blocked. No row was added, though new defects were found.

## Fixes

| Fix ID | Before and failure evidence | Change and files | Regression and control results | Final SHA and evidence | Verdict |
|---|---|---|---|---|---|
| **D12** availability | On `2cf6c61` a missed answer counted as up: with every other answer unreadable it read 100% up, met, exit 0. Two new tests fail there | `revalidation/tools/availability.py`, report version `availability/3`; `revalidation/gates.json` version 9; `P-blocked-gates.md`. An answer speaks for at most one and a half intervals, and never past a line that cannot be read | Replay 21 of 21. 2,591 and 2,592 s down pass; 2,593 and 2,594 fail | `ceb9e53`; [P1-run14-reader.txt](revalidation/evidence/P1-run14-reader.txt) | **Pending** independent confirmation |
| **P1** gate reader | On `2cf6c61`, 112 reports with an impossible figure beside the decided ones were attested. The new test fails 53 subtests there | `revalidation/tools/gates.py`: a figure a tool writes must be of its kind and agree with the report's own raw figures | 0 attested of 678 retyped values. Valid controls for all 14 gates still attest | `ceb9e53`; same file | **Pending** independent confirmation |
| **E31** usability | Corrected in Run 13 | None: `usability.py` is unchanged since `18692ed` | 27 cases read the same at the start and on the candidate; both row orders of a duplicate survey fail | The handoff's own independent replay; same file | **Verified** |
| **Perf 1** sidebar | Past 60 applications every page built 132 model objects, and judged purposes for applications it does not draw. Test fails on `2cf6c61` | `platform_core/templatetags/workspace.py`: rows instead of objects, purposes only for what is drawn | Viewer's Overview and both Homes faster (below); one query fewer on a Home; same links by role | `acf0287`, `bddbf99`; [G15-run14-overview.json](revalidation/evidence/G15-run14-overview.json) | **Verified** by paired control |
| **Perf 2** Overview | Perf 1 alone raised the owner's Overview median, from about 165 to 208 ms in the steady blocks, with its mean unchanged: Python's full garbage collections moved onto that page. It made a product object a row; the new test finds 5 where 2 are needed | `platform_core/policy.py` (`sharing_parents`), `platform_core/views.py`: one request's rows share the product, portfolio and organization they name. Nothing is kept between requests; access rules are untouched | Measured alone (`bddbf99` to `11d1f19`, 21 blocks, other programs 2.5%): owner's Overview 188.8 to 164.5 ms, -12.8% (-15.3 to -11.3), no regression on the other three pages. The page is identical with and without it, for owner and viewer; 88 and 76 queries; disclosure matrix passes | `11d1f19`; same file | **Verified** by paired control |
| **Perf 3** benchmarks | The same code read 165 and 720 ms in two blocks: Windows slows a process with no window on battery or with the screen off. Four new tests fail before | `overview_bench.py`, `bench_compare.py`, `profile_queries.py`: each measuring process opts itself out and records its power source; collections are shown beside the verdict | The verdict rule is unchanged, and a test holds it so | `4ac2fbc`; same file | **Verified** |
| **Perf 4** scorecard | On battery the fifth gate failed on its four speed figures alone (graph answer 21.8 ms against 5.1). `2cf6c61` fails the same way. New test fails before | `management/commands/scorecard.py`: the same opt-out. Baseline, tolerances and checks unchanged | Opted out, both revisions pass; left to Windows, both fail | `ee00e42`, `198578c`; [Z11-final-gates.txt](revalidation/evidence/Z11-final-gates.txt) | **Verified** |
| **Test tie** | On Windows one lifecycle test failed 3 times in 400: two benchmark runs in one clock tick have no newest. 194 of 400 with the tie forced. Older than Run 14; Linux never showed it | `platform_core/tests/test_lifecycle.py`: test data a second apart, as `test_release` already does. No assertion changed | 0 failures in 2,000, half of them with the tie forced | `f1b499d`; same file | **Verified** |

## Performance

**Run 13's slower Overview was the machine, not the code.** No Overview code changed from `9a072e5` to `2cf6c61`. On battery, the same fixed work took 219-234 ms left to Windows and 53-55 ms opted out of its power throttling. At full speed that comparison shows no page slower.

Start against candidate, in alternating blocks with the same code measured twice as control. The rule: slower when the 95% interval of the median's change is wholly above +5%. Measured `2cf6c61` to `4ac2fbc`; only tests and the scorecard command changed after it.

| 500 applications, 21 blocks, 210 requests a page | Start median | Candidate median | Change (95% interval) | Same code twice | Verdict |
|---|---:|---:|---|---:|---|
| Owner, Overview | 241.3 ms | 237.8 ms | -1.5% (-4.3 to +11.8) | -6.3% | not shown slower |
| Viewer, Overview | 180.0 | 115.6 | -35.8% (-39.9 to -29.6) | -1.6% | faster |
| Owner, Home | 61.5 | 44.0 | -28.5% (-32.8 to -22.8) | -2.1% | faster |
| Viewer, Home | 57.1 | 39.7 | -30.6% (-35.4 to -25.1) | -2.8% | faster |

- **The owner's Overview is the weak result.** A rise of up to 11.8% cannot be ruled out. Its p99 was higher (489.9 to 573.2 ms) and it met more full collections (63 to 84 in 210 requests), though the means are equal (245.5 and 245.6). In the two pairs of `bench_overview` runs below it was faster. Perf 2's own gain is real but is all fewer collections (105 to 84 in 210 requests): apart from them its requests take the same time.
- A prototype that froze the start-up heap cut a collection from about 100 to 10 ms. That changes how the server starts, so it was not made here.
- Other programs used 12% of the processor in the typical sample and 37% at most. They are not this pass's, so none was stopped.
- At 100 applications both Homes are 10-11% faster and neither Overview is slower. At 1 application no page is shown slower; the viewer's Overview there is **inconclusive**, because its own control missed zero.
- Profile at 500: owner 184.5 to 149.2 ms, side menu 21.9 to 9.5; viewer 103.0 to 90.7 ms, side menu 21.3 to 9.7.

## Retrieval

Unchanged, and nothing was tuned. 16 of 16 found, 15 of 16 in the first three, MRR 0.8489583 on SQLite and PostgreSQL; every question keeps its rank on both. Both 672-question draws reproduce exactly (640 and 646 in the first three), with every question's and source's fingerprint equal to Run 13's.

"How are API tokens issued and rotated?" stays fourth. The accepted source holds one of the question's four terms ("token"); the operations runbook holds three. It is a vocabulary gap, not a ranking fault. The label was kept: only a knowledge owner can judge between the two ([F16-retrieval-run14.json](revalidation/evidence/F16-retrieval-run14.json)).

## Enterprise requirements

The reader returns *no evidence* for every row: 0 met, 0 attested, no-go. No authorized system, artifact or signer was available, and nothing was invented in their place.

| Enterprise ID | Starting state | Evidence and signer role | Reader outcome | Independent decision | Missing dependency and next action |
|---|---|---|---|---|---|
| A9 | Blocked | None. Security owner and tenant administrator | No evidence | None | Test SharePoint and ServiceNow with two test people each. Run `delegated_access` before and after one person's access is withdrawn |
| A10 | Blocked | None. Data owner | No evidence | None | A decision on version 2 of the [metadata rule](revalidation/A10-metadata-visibility-rule.md), by digest |
| B9 | Blocked | None. Data owner | No evidence | None | One agreed number of hours, at most 72. Then `permission_rate --hours` on the deployment |
| B10 | Blocked | None. Jira administrator | No evidence | None | Permission for 200 or more read-only questions to a real board. Then `permission_rate` |
| D4 | Blocked | None. Operations lead | No evidence | None | Staging with PostgreSQL 16, WAL archiving and production-sized data. Timed restore, then `verify_restore --compare` |
| D5 | Blocked | None. Operations lead | No evidence | None | The same staging with a standby. Promote, restart and roll back in the same exercise |
| D6 | Blocked | None. Operations lead | No evidence | None | 30 days of `availability.py` from a machine outside the deployment. Start on `availability/3`, once D12 is confirmed |
| E11 | Blocked | None. Product owner | No evidence | None | Ten or more real people, three a role, some with Windows scaling or a screen reader ([session kit](revalidation/E11-session-kit.md)) |
| F3 | Blocked | 16 draft questions, 0 reviewed. Knowledge owner | No evidence | None | 484 more questions, and two or more reviewers for all 500 |
| F6 | Blocked | None. Data owner and budget owner | No evidence | None | F3's approved file, a provider credential and an amount |
| G2 | Blocked | CI's run uses an assumed profile, so it does not count. Pilot owner | No evidence | None | The real peak and its limits, signed. Then `load_mixed` on production-sized PostgreSQL and Redis |
| G3 | Blocked | As G2. Pilot owner | No evidence | None | Agreement to the limits at twice the peak; the same run |
| H5 | Blocked | None. Business sponsor | No evidence | None | Time three tasks the old way **before** a pilot starts, then 4-6 weeks with 30-50 people |
| H6 | Blocked | None. Security officer and privacy officer | No evidence | None | An independent assessor and a completed privacy review |

First of all, the sponsor names a release owner, a deputy and the approval system ([action register](revalidation/ACTION-REGISTER.md)). D6 and H5 take weeks whatever else happens, so start them first.

## Side by side

| | Run 13 | Run 14 start `2cf6c61` | Run 14 final |
|---|---:|---:|---:|
| Tracker verified, of the fixed 133 | 116 | 116 | **117** |
| Pending confirmation | 3 | 3 | 2 |
| External closures, of 14 | 0 | 0 | 0 |
| External blockers | 14 | 14 | 14 |
| Retrieval: found, first three, MRR | 16, 15, 0.849 | 16, 15, 0.849 | 16, 15, 0.849 |
| Disclosures in the scorecard, both databases | 0 | 0 | 0 |
| Owner's Overview at 500, p50 / p95 / p99 ms | 250.5 / 389.7 / 433.0 | 204.1 / 280.7 / 292.8, then 182.1 / 258.5 / 260.4 | 167.3 / 236.8 / 239.8, then 165.5 / 239.1 / 244.5 |
| Viewer's Overview at 500 | 107.7 / 190.2 / 190.4 | 108.2 / 190.4 / 193.2, then 114.0 / 199.0 / 199.3 | 101.3 / 176.2 / 182.3, then 99.1 / 180.9 / 182.8 |
| Owner's Home at 500 | 50.1 / 125.0 / 133.5 | 51.4 / 125.5 / 126.0, then 50.8 / 118.9 / 120.2 | 39.8 / 42.1 / 45.4, then 39.6 / 43.7 / 44.2 |
| Viewer's Home at 500 | 45.1 / 119.5 / 121.0 | 46.6 / 118.9 / 120.3, then 48.7 / 119.0 / 126.7 | 36.7 / 41.5 / 105.1, then 35.9 / 39.3 / 113.4 |
| Queries at 500: Overview owner, viewer; Home owner, viewer | 88, 76; 49, 38 | 88, 76; 49, 38 | 88, 76; 48, 37 |
| Burst p95 ms: Home, Search, queue, detail, Chat | 107.0, 94.5, 75.1, 142.4, 91.8 | 154.7, 137.3, 118.0, 195.0, 137.9 | 90.8, 84.5, 61.6, 129.3, 75.9 |
| Mixed load requests offered, failed | 3,272, 0 | 3,272, 0 | 3,272, 0 |
| Coverage | 88% | 88% | 88% |
| Tests in CI: SQLite (skipped), PostgreSQL (skipped), desktop | 4,242 (70), 4,242 (17), 82 | 4,242 (70), 4,242 (17), 82 | 4,256 (70), 4,256 (17), 82 |

- Run 14's timings are `bench_overview`, 30 requests a page, two runs a revision in turn, opted out of throttling, on mains, all on `4ac2fbc`. Run 13's column is its last recorded run; its two earlier ones read 337.0 / 994.1 and 795.9 / 1,065.8 for an owner. It could be throttled, so compare the two Run 14 columns with each other.
- Mixed-load figures move with the CI machine. The limits are 1,000, 2,000, 1,000, 1,500 and 3,000 ms.

## Final checks

All on `198578c` in a clean checkout; the record, with every skip named, is [Z11-final-gates.txt](revalidation/evidence/Z11-final-gates.txt).

| Check | Result |
|---|---|
| ruff, `check`, migrations, collectstatic, `production_preflight` | Pass |
| Full suite on Windows, Chrome and Edge required | 4,256 tests OK, 72 skipped: the same 72 as Run 13, each for something this machine lacks |
| Desktop list from the handoff | 86 tests OK; the 2 skipped for want of an evidence folder were then run with one and pass |
| `scorecard --check` | No regressions |
| Gate reader | 0 of 14, no-go, exit 1 as it must be |
| CI: verify, postgres, desktop, recovery, mixed-load, audit, slo-rules | All pass, first attempt |

Two failures came up and were diagnosed, not rerun away: the test tie and the scorecard's timings (both in the fix table). CI runs on `acf0287` and `ee00e42` failed lint on a new test and were corrected in the next commit. No new skip, no timeout, no retry.

## Corrections to what this pass said on the way

- "Nothing measured slower", said of `bddbf99`, was wrong: the comparison was too noisy to show that the owner's Overview median had risen. Correcting it led to Perf 2.
- The interim version of this file called P1 and D12 "reopened". They were still pending from Run 13; this pass found further defects in them.

## Recommendation

| Scope | Recommendation | Why |
|---|---|---|
| Restricted pilot | **Justified, with conditions** | Engineering checks pass and no disclosure was found. It still needs the release owner's decision, A10, B9, one timed D4 restore, every connector classified, and two owners for each application |
| Departmental rollout | **Hold** | Needs the pilot's result (H5), D4, D5, B10 and G2 |
| Enterprise release | **Hold** | 0 of 14 gates have evidence or an accountable decision |
