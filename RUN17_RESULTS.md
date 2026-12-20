# Digital Brain · Run 17 final engineering acceptance

19 December 2026 · Windows desktop · independent review on main at `9e42a6d5e14ce610c2d4b89f262ecae60b134956`

**Accept the engineering release candidate. Keep deployment on hold.** The four pending corrections passed independent checks. The [tracker](REVALIDATION_TRACKER.md) now has 119 verified, 0 engineering items awaiting confirmation and 14 external requirements blocked out of 133. This review grants no operational approval. No product change, release tag, deployment or external sign-off was made.

## Scope and stopping decision

The [Run 16 report](RUN16_RESULTS.md) recorded a branch before integration. Local main contains tested commit `0ffc6262079bf3615045c5dda4c6ea86fcce9a66`. The diff to the reviewed HEAD only adds review records. The [four Run 16 evidence files](revalidation/RUN16-EVIDENCE.md) matched their published SHA-256 values after LF normalization. No new engineering blocker emerged within the agreed acceptance scope. End the numbered engineering cycle here. Reopen only for a reproducible release blocker, an actual data disclosure, incorrect approval or a failed mandatory gate. Routine improvements use the backlog.

| Fixed scope | Verified | Pending engineering | External blockers |
|---|---:|---:|---:|
| Run 15 | 116 | 3 | 14 |
| Run 16 before independent review | 115 | 4 | 14 |
| Run 17 after independent review | **119 (89.5%)** | **0** | **14** |

The change from Run 16 is four independent confirmations, not four new product fixes. The 119 engineering requirements are verified within their recorded scopes. All 14 enterprise requirements remain separate. The percentage measures tracker completion.

## Four decisions

| ID | Independent checks | Decision |
|---|---|---|
| P1 | Version 11 reader. The independent coverage bound rejected a shared calculation error. Valid temporary controls for every gate attested, while missing figures, altered evidence, old decisions and inconsistent totals did not. The actual empty bundle stayed no-go. | Verified as an evidence reader |
| D12 | With 300-second intervals over 30 days, a regular log passed. A 450-second gap pattern yielded 1,728,000 up and 864,000 unknown, exit 1. Declaring 400 seconds failed. A duplicate JSON up key could not produce an up reading or leave a previous passing result. | Verified for availability/5. D6 still blocked |
| E31 | Both orders of contradictory helped columns failed with exit 2. Assisted and unassisted controls were distinguished. Reversing a valid 10-participant sheet produced byte-identical JSON. A malformed replacement did not preserve the old pass or export the test participant label. | Verified for usability/4. E11 still blocked |
| F8 | Nine independently constructed invalid inputs were refused. They included conflicting decision columns in both orders, a normalized duplicate, id, binding, expected, and duplicate JSON state, id and question. The source and temporary copy stayed unchanged during rejected imports. No output dataset was created. | Verified for review integrity. F3 still blocked |

The prior acceptance probe now passed all nine assertions including the five earlier failures. The independent command tests used synthetic data, temporary directories and test decisions only. Their attestations cannot be promoted to production.

## Verification ledger

- Local Django checks, migration drift and Ruff passed. The 241 tests in test_open_gates, test_review_integrity and test_eval_dataset passed with no skips. Seven more targeted tests passed across the disclosure matrix, both browser draft transfers, Knowledge Map and Waitress/Uvicorn traces. Drafts transferred by POST with no marker in the URL and cleared on refresh. No disclosure or missing permitted read was reported.
- The isolated Knowledge Map test that timed out once in the contributor run passed here. Its original cause remains unknown. Keep it as a reliability watch item. Capture server and browser timing if it recurs. Do not extend the timeout to manufacture a pass.
- I verified [CI 50372975579](https://github.com/ajitk15/digitalbrain/actions/runs/50372975579) at the tested SHA. All seven jobs passed. SQLite and PostgreSQL each ran 4,301 tests with 70 and 17 skips respectively. The separate database subset ran 36 with one skip. Windows ran 82. Coverage was 88%. CI also passed recovery, audit, mixed load and SLO rules. These results are distinct from the focused local runs.
- The [release reader](revalidation/tools/gates.py) reported 0 met, 0 attested and no-go for the 14 gates in the available evidence. No real private monitoring log or session sheet was identified for regeneration. The replacement workflow was exercised on synthetic material only. No live tenant, paid provider, real user study or production recovery exercise was used.

## Performance and retrieval

I recalculated p50, p95 and p99 from all recorded arms in the [paired and served samples](revalidation/evidence/G17-run16-overview.json), including the earlier standby-affected trial. They matched within the precision of the saved samples. The controlled comparison used 210 requests per page per arm. The 90-request serving comparison used the final tested code. The first serving trial was affected by workstation power state and is excluded from claims of improvement.

| 500 applications | Controlled p95 before → after ms | Served p95 before → after ms | Served median change, recorded 95% interval |
|---|---:|---:|---:|
| Owner Overview | 231.3 → 234.6 | 249.3 → 252.7 | −1.6% [−3.9%, +4.5%] |
| Viewer Overview | 103.2 → 105.7 | 110.8 → 113.8 | +1.7% [−2.4%, +5.9%] |
| Owner Home | 39.3 → 40.1 | 36.9 → 37.4 | −1.4% [−6.3%, +2.3%] |
| Viewer Home | 35.3 → 36.6 | 32.3 → 33.3 | −3.0% [−5.8%, −0.4%] |

No median change interval was entirely above the existing +5% regression threshold. Viewer Overview remains worth monitoring because its served interval extends beyond +5% and p99 went from 125.3 to 168.1 ms. Overview retained 88 owner and 76 viewer queries. Under assumed CI load, 3,272 requests were offered with zero reported failures. Burst p95 for Home, search, queue, detail and Chat was 97.6/77.0/65.3/140.2/108.4 ms, below limits of 1,000/2,000/1,000/1,500/3,000 ms. This cannot establish actual enterprise capacity.

I recomputed the downloaded SQLite and PostgreSQL scorecards. All 16 source ranks matched Run 15 on each backend. Discovery 16/16, top three 15/16 (93.75%), MRR 0.848958. The token issuance and rotation source remains fourth. I compared the [Run 16 generated draws](revalidation/evidence/F18-retrieval-run16.json) with [Run 15](revalidation/evidence/F17-retrieval-run15.json). The question and source fingerprints matched. Five recorded storage orders per draw yielded 640/672 and 646/672 top-three hits, with no reported citation order changes. No independent human or live model accuracy claim follows. The seed still has 16 waiting, zero reviewed and zero reviewers.

## What happens next

Start the [stakeholder workstream](revalidation/ACTION-REGISTER.md). Use [the versioned gate definitions](revalidation/gates.json) and [execution instructions](revalidation/P-blocked-gates.md). Require the release owner's decision, A10, B9, one timed D4 restore, classified connectors and two owners per app before a restricted pilot. Departmental and enterprise deployment stay on hold. Rebuild earlier availability and usability reports from the same private sources, preserve the original observation window and obtain current evidence-bound approvals. Do not carry forward approvals of the old criteria.
