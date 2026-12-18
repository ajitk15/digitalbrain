# Run 15 results

18 December 2026 · Windows desktop · start `16c80ce3cdc3e82f88413f787a49ecd740be443f` · tested code `711eab00f56e6e6db9f94d2d80bc8311591d2dcb` · branch `run15`, not merged · [CI run 50313998255](https://github.com/ajitk15/digitalbrain/actions/runs/50313998255), seven of seven jobs passed

Features stayed frozen. This is for independent revalidation: nothing here is self-signed. Evidence index: [revalidation/RUN15-EVIDENCE.md](revalidation/RUN15-EVIDENCE.md). Tracker: [REVALIDATION_TRACKER.md](REVALIDATION_TRACKER.md).

## The counts

| Count | Run 14 | Now |
|---|---:|---:|
| Tracker verified, of the fixed 133 | 117 | **116** |
| Waiting for independent confirmation | 2 (P1, D12) | **3** (P1, D12, E31) |
| Blocked on people or an environment | 14 | **14** |
| External closures, of 14 | 0 | **0** |

**E31 went back to pending.** Its duplicate rule is unchanged and its cases read the same, but the scoring around it was rewritten for P1, and changed code needs confirming again. No row was added, and nothing here earns tracker credit.

## Fixes

| Item | On the start `16c80ce` | Change | After, on `711eab0` | Status |
|---|---|---|---|---|
| **D12** one missed second counted as up | At one answer a second, every other second missing for 6,000 s read 100% up, met, exit 0 | `availability.py`: an answer speaks until the next only within its interval and half of it more, in whole seconds. One answer never speaks for more than 5 minutes. Report `availability/4` | Up 2,589,000 s, unknown 3,000, 99.88426%, not met, exit 1, missing or unreadable alike. Down 2,591 and 2,592 s pass; 2,593 and 2,594 fail | **Pending** |
| **P1** figures nobody could have observed | Four altered D6 and E11 reports were attested: 1 answer for 30 days; 43,200 answers at one moment; 43,202 outages; ten people with two attempts | Both tools keep what their figures came from, and `gates.py` makes every figure again from that. `usability/3`, `gates.json` version 10: approvals of version 9 no longer count | All four are *invalid evidence*. A valid control for each of the 14 gates still attests. 17,888 altered reports: attested only where the change claims nothing, or moves no figure a limit is judged by | **Pending** |
| **Retrieval** ranks that moved between runs | Equal matches were ordered by when sources were stored. One library stored in five orders answered 328 of 1,360 graph questions in another order | `ranking.standing`: title, then digest, then id, in the graph (memory and rows) and in both keyword paths. No weight, label or token changed | The same library in five orders: 0 of 1,360 answered differently, on each of the four paths. Both draws in five fresh processes: 0 of 672 differ | Corrected |
| **Windows upload** in a tool's sandbox | 68 tests gave 105 failures and errors, 29 of them "Document matching query does not exist" | The sandbox may make a private folder and not write in it. The log now says why a file was not stored, and the test fixture names the folder. Folders stay private; scanner and production policy untouched | Default temporary folder and one inside the checkout: 71 tests OK, 2 skipped. In the sandbox all 71 fail with the real reason | Corrected |

Each has a test that fails on `16c80ce` and passes now. Evidence: [reader](revalidation/evidence/P1-run15-reader.txt), [retrieval](revalidation/evidence/F17-retrieval-run15.json), [upload](revalidation/evidence/W1-run15-windows-upload.txt).

## Performance

**No page is slower, and Run 14's open question is settled.** 500 applications, 21 alternating blocks of ten (210 requests a page), the same code measured twice as control, on mains.

Start against candidate. Nothing between them touches these pages, so this is a regression check:

| Page | p50, before → after | p95 | p99 | Change (95% interval) | Same code twice | Verdict |
|---|---:|---:|---:|---|---:|---|
| Owner, Overview | 163.5 → 166.2 ms | 226.1 → 226.3 | 239.5 → 237.5 | +1.6% (-0.9 to +3.1) | -0.7% | no regression |
| Viewer, Overview | 94.6 → 93.8 | 101.7 → 103.4 | 111.8 → 110.7 | -0.8% (-2.0 to +1.0) | -0.9% | no regression |
| Owner, Home | 34.3 → 34.3 | 38.1 → 39.2 | 40.3 → 42.7 | -0.1% (-1.9 to +1.9) | -0.8% | no regression |
| Viewer, Home | 31.2 → 31.2 | 35.3 → 36.2 | 37.4 → 38.9 | -0.1% (-1.5 to +1.5) | -0.9% | no regression |

Run 13's end (`2cf6c61`) against the candidate, the comparison Run 14 left inconclusive for an owner (-4.3 to +11.8%):

| Page | p50 | p95 | p99 | Change (95% interval) | Full collections in 210 |
|---|---:|---:|---:|---|---:|
| Owner, Overview | 219.4 → 158.9 ms | 237.4 → 224.4 | 244.1 → 230.6 | **-27.6%** (-29.1 to -26.7) | 147 → 84 |
| Viewer, Overview | 103.0 → 91.7 | 165.7 → 98.0 | 169.5 → 104.5 | -11.0% (-12.2 to -9.6) | 21 → 0 |
| Owner, Home | 47.3 → 33.2 | 105.8 → 36.5 | 116.4 → 38.8 | -29.7% (-31.1 to -28.7) | 21 → 0 |
| Viewer, Home | 44.4 → 30.1 | 109.7 → 33.2 | 115.1 → 34.6 | -32.1% (-33.4 to -30.7) | 42 → 0 |

- **As a server serves it** (one handler, Windows free to slow it, 9 blocks): owner's Overview 165.9 ms p50, 261.5 p95, 331.3 p99; viewer's 85.6, 125.4, 150.9. No page is shown slower. **The owner's is inconclusive**: its interval is -16.9 to +21.6% and the same code twice differs by 11.6%.
- **The owner's tail is garbage collection**: a full collection takes 50-70 ms and falls in 4 requests of 10. In a trial, handing the template less left them at 20 in 80 requests, and reading no summaries as well made it 18; the p95 did not improve, so no code was changed. Doing better means not building about 3,250 rows for one page, which is a redesign. Collection was not switched off or tuned.
- Queries stay at 88 and 76.
- Windows was in Modern Standby for part of the first comparison and all of the others. No block was suspended, and the blocks before and after it agree.

Every block's p50, p95, p99, processor time, full collections, memory and power state: [G16-run15-overview.json](revalidation/evidence/G16-run15-overview.json).

## Retrieval

| | Start | Candidate |
|---|---|---|
| First draw, five processes: questions answered in another order | 18 of 672 | **0** |
| The same, sources stored in five shuffled orders | 150 | **0** |
| Pass-9 draw, five processes | 16 of 672 | **0** |
| The same, shuffled | 172 | **0** |
| One library, five storage orders, graph / keyword by source / by passage | 328 / 11 / 14 of 1,360 | **0 / 0 / 0** |
| First draw, found and in the first three | 663 and 640 | 663 and 640 |
| Pass-9 draw | 662 and 646 | 662 and 646 |
| Benchmark | 16 found, 15 in three, MRR 0.849 | the same |

- **Exact rank changes: none.** Asked once on each revision, all 1,344 questions place their expected source the same. Nothing left the first three and nothing entered it.
- The one that moved by itself on the start, `02-design/adr/0004-fhir-profile-scope.md | source | 2`, read second, then first four times. It is now first in every run.
- 373 and 365 questions have equal matches among what they show. Each one's order is in the [evidence](revalidation/evidence/F17-retrieval-run15.json), with ranks, source digests and hash seeds.

- CI's scorecards on SQLite and PostgreSQL are the same as Run 14's in every value but the timings: 16 of 16 found, 15 in the first three, MRR 0.8489583333.
- "How are API tokens issued and rotated?" stays fourth. Reaching 16 in the first three needs a knowledge owner to judge between the two documents; no rule was written for it.

## External gates

The reader finds *no evidence* for all fourteen: 0 attested, no-go, exit 1. There is no authenticated decision for any of them. Nobody supplied a system, an artifact or a signer, and nothing was invented in their place.

| Gate | Reader | Decision | Owner role | Missing dependency | Next action |
|---|---|---|---|---|---|
| A9 | No evidence | None | Security owner, tenant administrator | Test SharePoint and ServiceNow, two test people each | `delegated_access` before and after one person's access is withdrawn |
| A10 | No evidence | None | Data owner | A decision | Approve version 2 of the [metadata rule](revalidation/A10-metadata-visibility-rule.md) by digest, or change it |
| B9 | No evidence | None | Data owner | One agreed number of hours, at most 72 | `permission_rate --hours` in the deployment |
| B10 | No evidence | None | Jira administrator | Permission for 200 read-only questions to a real board | `permission_rate` |
| D4 | No evidence | None | Operations lead | Staging: PostgreSQL 16, WAL archiving, production-sized data | Timed restore, then `verify_restore --compare` |
| D5 | No evidence | None | Operations lead | The same staging, with a standby | Promote, restart and roll back in the same exercise |
| D6 | No evidence | None | Operations lead | A machine outside the deployment for 30 days | Start `availability.py` once D12 is confirmed. A log already kept is reported on again |
| E11 | No evidence | None | Product owner | Ten or more people, three a role, some with scaling or a screen reader | Run the [session kit](revalidation/E11-session-kit.md) once P1 and E31 are confirmed |
| F3 | No evidence | None | Knowledge owner | 16 questions wait, 0 reviewed | Write 484 more; two or more people review all 500 |
| F6 | No evidence | None | Data owner, budget owner | F3's approved file, a provider credential, an amount | One live evaluation within the amount |
| G2 | No evidence | None | Pilot owner | The real peak and limits; the pilot's environment | `load_mixed` on production-sized PostgreSQL and real Redis |
| G3 | No evidence | None | Pilot owner | Agreement to the limits at twice the peak | The same run |
| H5 | No evidence | None | Business sponsor | Three tasks timed the old way **before** a pilot | 4-6 weeks with 30-50 people |
| H6 | No evidence | None | Security officer, privacy officer | An independent assessor and a privacy review | Commission both |

First, the sponsor names a release owner, a deputy and the system that records approvals ([action register](revalidation/ACTION-REGISTER.md)). D6 and H5 take weeks whatever else happens.

## Final checks

On `711eab0` in a clean checkout. The record, with every skip: [Z12-final-gates.txt](revalidation/evidence/Z12-final-gates.txt).

| Check | Result |
|---|---|
| ruff, `check`, migrations, collectstatic, `production_preflight` | Pass |
| Full suite on Windows, Chrome and Edge required | 4,279 tests OK, 72 skipped: the same 72 as Run 14. Two of them need an evidence folder and pass with one |
| `scorecard --check` | No regressions |
| Authorization matrix | 875 checks, 0 disclosures, 0 permitted reads lost, the same row for row |
| CI: verify, postgres, desktop, recovery, mixed-load, audit, slo-rules | All pass. SQLite 4,279 tests (70 skipped), PostgreSQL 4,279 (17 skipped) and 36 (1 skipped), desktop 82; coverage 88% |
| Desktop, from CI | 110 screens in Chrome and 110 in Edge with no problem; geometry and queue rows as in Run 14 |
| Mixed load, from CI | All five phases held: 3,272 requests offered, 0 failed. Burst p95 ms: Home 88.7, Search 78.7, queue 63.5, detail 117.6, Chat 84.0. The workload is still an assumption |

**What failed on the way**

- **CI's first run, on `69b6d0c`, failed its PostgreSQL job** on one new test of this pass: a request through the real handler closes its connection, which SQLite ignores and PostgreSQL does not. The test was corrected in `675ee91`, which passed all seven jobs. No product code was involved.
- The first scorecard run here timed out while Windows was in standby. Awake, it passes. The full suite was started four times before its counted run and never finished: once from the wrong folder, once in a checkout holding two uncommitted edits that are not this pass's, and twice on commits that then changed.
- **One of those stopped runs, on `69b6d0c`, had three failures, the authorization matrix among them.** Windows had gone into standby in the middle of it. Moving the clock forward the same way reproduces all three: an expired session, or a converter past its time limit. The matrix failed by showing an owner less; in 48 tries it never showed anybody more. All three pass in the counted run and in CI.

## Recommendation, for whoever decides

| Scope | Recommendation | Why |
|---|---|---|
| Restricted pilot | Justified, with conditions | Engineering checks pass and no disclosure was found. It still needs the release owner's decision, A10, B9, one timed D4 restore, every connector classified, and two owners for each application |
| Departmental | Hold | Needs the pilot's result (H5), D4, D5, B10 and G2 |
| Enterprise | Hold | 0 of 14 gates have evidence or an accountable decision |

These are recommendations. No release has been decided.
