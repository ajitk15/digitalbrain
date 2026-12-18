# Run 16 results

19 December 2026 · Windows desktop · start `633448d7ec9bd8cdfd03b02aed4bae06eeb5e9ca` · tested code `0ffc6262079bf3615045c5dda4c6ea86fcce9a66` · branch `run16`, not merged · [CI run 50372975579](https://github.com/ajitk15/digitalbrain/actions/runs/50372975579), seven of seven jobs passed on the first attempt

Features stayed frozen. This is for independent revalidation: nothing here is self-signed. Evidence index: [revalidation/RUN16-EVIDENCE.md](revalidation/RUN16-EVIDENCE.md). Tracker: [REVALIDATION_TRACKER.md](REVALIDATION_TRACKER.md).

## The counts

| Count | Run 15 | Now |
|---|---:|---:|
| Tracker verified, of the fixed 133 | 116 | **115** |
| Waiting for independent confirmation | 3 (P1, D12, E31) | **4** (P1, D12, E31, F8) |
| Blocked on people or an environment | 14 | **14** |
| External closures, of 14 | 0 | **0** |

**F8 was reopened by this pass itself.** Looking for E31's fault in other places found it in the question review sheets. No row was added, and nothing here earns tracker credit.

## Fixes

| Item | On the start `633448d` | Change | After, on `0ffc626` | Status |
|---|---|---|---|---|
| **D12** five-minute limit | Answers declared every 300 s and arriving every 450 s read 100% up, met, exit 0. So did answers declared every 400 s | No answer speaks for more than 300 s, however soon the next comes. A longer interval is not an answer, in the log or in a report. `availability/5` | 1,728,000 s up, 864,000 unknown, not met, exit 1. 400 s: nothing was watched, exit 1. A true 300 s log still passes | **Pending** |
| **P1** the reader agreed with the fault | It made the figures again with the collector's own code, so both were wrong together | `gates.coverable` works out, with code of its own, the most seconds the answers could cover. `gates.json` version 11 names the 300: approvals of version 10 no longer count | With the old fault put back into the collector and the reader at once, the report is *invalid evidence* | **Pending** |
| **E31** two columns of one name | `helped` as `y`, then again as `n`: 100% unassisted, met. The other order: 0%, with no fault named | The first row, and each row's length, are checked before any row is read. `usability/4` | Refused by name in both orders: exit 2, a score that is not met, no older result left behind. All 16 columns tested both ways | **Pending** |
| **F8** the same, in a review sheet | Two `decision` columns, `reject` then `accept`: recorded as accepted | `--reviews` and `--questions` refuse a column named twice | Refused in both orders, nothing written | **Pending** |
| **D12, F8** the same, in JSON | `"up": false, "up": true` was up. A second `state` in the question file hid the first | A name given twice makes a log line unreadable and a question file refused | Never up; not read. The gates' reader already did this | **Pending** |

- **A score no longer holds a participant's label.** The file says "somebody"; which person it was is printed on the observer's own screen.
- **A reviewer can confirm a score.** The same sheet scored again makes the same file, byte for byte, on Windows or Linux, whatever order it is in. The raw sheet stays private.
- **Reports made before this have to be made again** from the same log or sheet. No real log, sheet or question file has any of these faults.
- **Leave `watch --every` at 30.** It waits its interval after each answer, so at 300 a month is 99.67% at best and no service could pass.

The handoff's probe: five failures on the start, none now. The new tests: 153 failures and 3 errors on the old code, all passing now. 27 guards were taken out in turn, and the tests notice every one that changes a result. [Evidence](revalidation/evidence/P1-run16-reader.txt).

## Performance

**No page is shown slower.** 500 applications, 21 alternating blocks of ten (210 requests a page), the same code measured twice as control, on mains. Nothing in this pass touches these pages, so this is a regression check:

| Page | p50, before → after | p95 | p99 | Change (95% interval) | Same code twice | Verdict |
|---|---:|---:|---:|---|---:|---|
| Owner, Overview | 168.5 → 168.0 ms | 231.3 → 234.6 | 244.6 → 257.9 | -0.3% (-2.7 to +2.5) | +0.6% | no regression |
| Viewer, Overview | 96.3 → 94.2 | 103.2 → 105.7 | 107.4 → 117.4 | -2.2% (-5.2 to +1.5) | +0.2% | no regression |
| Owner, Home | 35.5 → 35.1 | 39.3 → 40.1 | 41.9 → 46.4 | -1.1% (-4.0 to +1.2) | -0.8% | no regression |
| Viewer, Home | 32.2 → 31.9 | 36.5 → 36.6 | 38.7 → 40.3 | -0.8% (-3.4 to +1.9) | +0.1% | no regression |

As a server serves it (one handler, Windows free to slow it, 9 blocks, 90 requests a page):

| Page | p50 | p95 | p99 | Change (95% interval) | Verdict |
|---|---:|---:|---:|---|---|
| Owner, Overview | 185.1 → 182.1 ms | 249.3 → 252.7 | 258.7 → 265.4 | -1.6% (-3.9 to +4.5) | **no regression**; Run 15 left it inconclusive |
| Viewer, Overview | 100.5 → 102.3 | 110.8 → 113.8 | 125.3 → 168.1 | +1.7% (-2.4 to +5.9) | not shown slower |
| Owner, Home | 32.4 → 31.9 | 36.9 → 37.4 | 41.3 → 41.8 | -1.4% (-6.3 to +2.3) | no regression |
| Viewer, Home | 29.1 → 28.3 | 32.3 → 33.3 | 35.3 → 39.3 | -3.0% (-5.8 to -0.4) | no regression |

- That is the second as-served run. The first read the owner's Overview 10.3% faster, because Windows left standby inside it and slowed two blocks of the old code. It is kept beside this one and is not a gain.
- The owner's slow tail is still garbage collection: a full one falls in 4 requests of 10, as before. Collection was not changed.
- Queries stay at 88 and 76. Processor time, memory and collections a block are in the [evidence](revalidation/evidence/G17-run16-overview.json).

## Retrieval

Both held-out draws, five fresh processes each, sources stored in five shuffled orders:

| | Required | First draw | Pass-9 draw |
|---|---|---|---|
| Questions answered in another order | 0 | 0 of 672 | 0 of 672 |
| Expected source in the first three | 640 and 646 | **640** | **646** |
| Rank or citation order different from Run 15 | none | none | none |
| Benchmark | 16 found, 15 in three, MRR 0.8489583333 | 16, 15, 0.849 | 16, 15, 0.849 |

The scorecard gives the same on SQLite and PostgreSQL, with MRR 0.8489583333. "How are API tokens issued and rotated?" stays fourth; no rule was written for it. [Evidence](revalidation/evidence/F18-retrieval-run16.json).

## External gates

The reader finds *no evidence* for all fourteen: 0 attested, no-go, exit 1. Nobody supplied a system, an artifact or a signer, and nothing was invented in their place.

| Gate | Owner role | Missing | Next action |
|---|---|---|---|
| A9 | Security owner, tenant administrator | Test SharePoint and ServiceNow, two test people each | `delegated_access` before and after one person's access is withdrawn |
| A10 | Data owner | A decision | Approve version 2 of the [metadata rule](revalidation/A10-metadata-visibility-rule.md) by digest, or change it |
| B9 | Data owner | One agreed number of hours, at most 72 | `permission_rate --hours` in the deployment |
| B10 | Jira administrator | Permission for 200 read-only questions to a real board | `permission_rate` |
| D4 | Operations lead | Staging: PostgreSQL 16, WAL archiving, production-sized data | Timed restore, then `verify_restore --compare` |
| D5 | Operations lead | The same staging, with a standby | Promote, restart and roll back in the same exercise |
| D6 | Operations lead | A machine outside the deployment for 30 days | Once there is one, start `availability.py watch` at its default 30 s: the log keeps, and is reported on when D12 is confirmed |
| E11 | Product owner | Ten or more people, three a role, some with scaling or a screen reader | Run the [session kit](revalidation/E11-session-kit.md) once P1 and E31 are confirmed |
| F3 | Knowledge owner | 16 questions wait, 0 reviewed | Write 484 more; two or more people review all 500, once F8 is confirmed |
| F6 | Data owner, budget owner | F3's approved file, a provider credential, an amount | One live evaluation within the amount |
| G2 | Pilot owner | The real peak and limits; the pilot's environment | `load_mixed` on production-sized PostgreSQL and real Redis |
| G3 | Pilot owner | Agreement to the limits at twice the peak | The same run |
| H5 | Business sponsor | Three tasks timed the old way **before** a pilot | 4-6 weeks with 30-50 people |
| H6 | Security officer, privacy officer | An independent assessor and a privacy review | Commission both |

Three things need nobody's environment and can be settled this week: the sponsor names a release owner, a deputy and the system that records approvals; the data owner decides A10 and B9 ([action register](revalidation/ACTION-REGISTER.md)).

## Final checks

On `0ffc626` in a clean checkout. The record, with every skip: [Z13-final-gates.txt](revalidation/evidence/Z13-final-gates.txt).

| Check | Result |
|---|---|
| ruff, `check`, migrations, collectstatic, `production_preflight` | Pass |
| Full suite on Windows, Chrome and Edge required | **First run: 1 error in 4,301. Second run: 4,301 OK**, 72 skipped, the same 72 as Run 15 |
| `scorecard --check` | No regressions |
| Authorization matrix | 875 checks, 0 disclosures, 0 permitted reads lost, the same row for row |
| CI: verify, postgres, desktop, recovery, mixed-load, audit, slo-rules | All pass. SQLite 4,301 tests (70 skipped), PostgreSQL 4,301 (17 skipped) and 36 (1 skipped), desktop 82; coverage 88% |
| Desktop, from CI | 110 screens in Chrome and 110 in Edge with no problem; geometry and queue rows as in Run 15 |
| Mixed load, from CI | All five phases held: 3,272 requests offered, 0 failed. Burst p95 ms: Home 97.6, Search 77.0, queue 65.3, detail 140.2, Chat 108.4. The workload is still an assumption |

**One failure is not explained.** In the first full run, one browser test waited 15 seconds for the Graph page and gave up before checking anything. Nothing this pass changed is read by that page. It has not come back in nine runs since: the second full run, CI's two, and six repeats under the same load. A stall of the test server under parallel load is likely and was not proved, so it is written down as open.

## Recommendation, for whoever decides

| Scope | Recommendation | Why |
|---|---|---|
| Restricted desktop pilot | Justified, with conditions | Engineering checks pass and no disclosure was found. It still needs the release owner's decision, A10, B9, one timed D4 restore, every connector classified, and two owners for each application |
| Departmental | Hold | Needs the pilot's result (H5), D4, D5, B10 and G2 |
| Enterprise | Hold | 0 of 14 gates have evidence or an accountable decision |

These are recommendations. No release has been decided.

**To confirm P1, D12, E31 and F8**, somebody other than their author runs the Run 16 handoff's probe on `0ffc626`, then tries a review sheet with two `decision` columns.
