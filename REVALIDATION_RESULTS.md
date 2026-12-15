# Digital Brain — Revalidation results

Companion to `REVALIDATION_TRACKER.md` (one row per requirement, its status, tests, evidence and
remaining dependency). This document says what was done, how it was verified, how to deploy and
roll it back, and what that evidence does and does not support. The review and revalidation
reports (`DIGITAL_BRAIN_REVIEW.md`, `DIGITAL_BRAIN_REVALIDATION.md`) are unchanged.

## 1. Environment and method

| | |
|---|---|
| Base revision | `e16b2eb` (all changes are uncommitted on `main`'s working tree) |
| Machine | Windows 11, Python 3.12.16, 14 CPUs, 15.5 GB RAM |
| Database | SQLite (local config has no `[database]`); **no PostgreSQL, Docker or WSL available** |
| Browser | Installed Chrome through Playwright (`DIGITAL_BRAIN_REQUIRE_BROWSER=1`: a browser skip fails the run) |
| Model providers | None called. No credential used, nothing paid, no customer data sent anywhere |
| Baseline for "before" | A clean worktree of `e16b2eb` (`C:\dbt\base`), where each defect was reproduced before its fix |

Each row followed the prompt's procedure: a falsifiable criterion; the defect reproduced on the
baseline (a test failing for the intended reason) where feasible; the smallest fix at the shared
decision point; adjacent, integration and browser tests; sanitized evidence in
`revalidation/evidence/`. No guard was weakened, no assertion deleted, no threshold loosened, no
skip hidden and the scorecard baseline was not changed. Evidence holds counts, outcomes and
synthetic fixture names only — no credential and no real record.

## 2. What changed

### A — Confidentiality (P0)
- **Counts follow the reader** (A2): Tickets/Automations tab badges, the Feed stage and source
  counts read through `visible_to(user)` (`source_kinds.py`, `ticket_library.py`,
  `automation_library.py`, `lifecycle.py`, `views.py`).
- **Connectors without per-user checks must be classified** (A3): a connector of a kind that cannot
  check per-user access (ServiceNow, SharePoint, GitHub, automation sources) — or a Jira one that
  does not enforce — imports nothing until an owner confirms every member may see everything it
  imports (`permissions.require_classified`, checked in `connectors.sync` **before any call goes
  out**; recorded and audited `connector.sharing_approved`/`_withdrawn`). Migration **0131**
  disables existing unclassified connectors and says why on the row.
- **Past answers withheld** (A4): an answer that cites a source the reader can no longer open is
  hidden — text and chips — on the conversation page and the streamed fragment
  (`chat_views.withhold`); nothing is changed in the database and restored access shows it again.
- Cached/derived results, model inputs and outsiders (A5–A7) were verified by a generated
  disclosure matrix: **392 checks, 344 denials, 0 disclosures, 0 permitted reads missing**
  (`test_disclosure_matrix.py`, `revalidation/A1-confidentiality-matrix.md`); a mutation that
  removes `visible_to` is caught (`evidence/A-matrix-mutation.txt`).

### B — Bounded, resumable permission refresh (P0)
`permissions.sync_jira` now never makes more than `MAX_CHECKS` permission calls per sync at any
membership size (2,001 tested), checkpoints a part-checked issue (`KnowledgeEntry.access_progress`)
and publishes a grant only when the issue is complete, applies a known "no" at once, discards a
checkpoint when membership changes (fingerprint), interleaves old and new records fairly, and on a
429/503 stops the batch, keeps the checkpoint and never extends expired access. The connector page
shows oldest pending age, errors and last complete refresh. Migration **0130** adds the fields.
Simulated at 10/100/500/1,000/2,000/2,001 members (`test_permission_refresh.py`).

### C — PostgreSQL isolation (P0)
`digitalbrain/test_runner.py` fails a run in which a forbidden PostgreSQL-only test skips when
`DIGITAL_BRAIN_FORBID_SKIPS` names it; CI's PostgreSQL job sets it (`.github/workflows/ci.yml`).
The tests could not be run on this machine (no PostgreSQL). Their **first CI run**
(run 49482619239, after the merge of PR #2) applied every migration on PostgreSQL 16 with pgvector
and ran the 32 PostgreSQL-only tests: 30 passed, 1 correct skip, and 1 error that was a bug in a
test that had never run on PostgreSQL (`test_isolation`, `KnowledgeChunk` filtered by a foreign key
it does not have), fixed since. The full suite and scorecard on PostgreSQL run after that step and
have not run yet (`evidence/C1-postgres-ci-first-run.txt`).

### D — Backup and recovery (P0)
An isolated, repeatable drill (`revalidation/tools/restore_drill.py`): seed, record a manifest,
back up (SQLite online backup + originals), restore elsewhere, `verify_restore --compare`,
validate reads/retrieval/permissions/originals/graph, tamper with a copy and a post-backup change
(both detected), and an interrupted job (lease expiry → dead → reconcile rebuilds once, a second
reconcile builds nothing). Backup 1.67 s, restore+verify 1.77 s (`evidence/D-restore-drill.json`).

### E — Onboarding, home and mobile
- Setup is **five guided stages** over `readiness.py` (select, outcome, connect, process, use),
  every detailed check kept; delivery credentials are never required or offered as the next step
  (`readiness.STAGES`, `required`, `templates/onboarding.html`). A stage is shown done only after
  every stage before it. Connector credentials sit under Connect.
- Home shows **one** setup prompt with the stage and next step; non-owners are told who finishes
  setup and what already works (`attention.py`, `application_nav.html`).
- Layout: the knowledge cycle never leaves one tile alone; on a phone the menu is a one-row tab bar
  (icon over label, equal columns) so every section is on screen and the existing one-row test
  still holds — a first attempt that wrapped it to two rows failed that test and was replaced; the setup strip wraps instead of truncating; a table's screen-reader label no longer
  widens ServiceOps on a phone (`static/redesign.css`). The default logo is read from beside the
  code rather than `BASE_DIR`, and a failed read is not cached (`views.default_logo`).
- **Browser journeys** (`test_browser_journeys.py`): owner/contributor/viewer × empty/populated ×
  7 pages × 390×844, 768×1024, 1280×720 = 126 page loads checking overflow, menu reachability,
  strip clipping, lone tiles, broken images and script errors. **Baseline: 99 problems; now 0**
  (`evidence/E-browser-journeys-BASELINE.json` vs `E-browser-journeys.json`, 48 screenshots).
  Overview → application **1 click**; application → investigation start **3**; setup reached by
  keyboard on a phone in **13 Tab presses**.

### F — AI quality
- Scorecard rerun: **no regressions** (graph 15/16, top-3 12/16, MRR 0.711; citations re-verify
  100 %; 0 leaks). Baseline not raised.
- `eval_dataset.py` + `manage.py eval_dataset`: schema, version, author/reviewer, review state
  (self-review refused), duplicates, held-out leaks as errors, a stable hash split, per-domain
  figures with denominators through the benchmark's own ranking. The 16 CarePath questions are
  loaded as **drafts** — none is independently reviewed.
- Six misses diagnosed (`revalidation/F4-retrieval-miss-diagnosis.md`): four are vocabulary gaps
  that embeddings address (credential needed); no ranking change, as 2 held-out questions cannot
  show a non-regression.
- `claim_support.py`: per-sentence claim support graded **apart from** citation integrity (a real
  citation to the wrong passage is unsupported; changed numbers/references never supported). A
  lexical proxy, stated as such.

### G — Performance
`manage.py bench_overview` (`overview_bench.py`): 1/10/100/500 applications in a throwaway
database, half complete and half unfinished, owner and viewer, Overview and application home,
repetitions, p50/p95/p99 and query counts (`--concurrency` above 1 is refused on SQLite, whose
shared in-memory test database locks; it is for PostgreSQL, G2). It **found** that the Overview worked out
full setup readiness for every unfinished application (~14 queries each) to show at most 8 items.
Bounded to `attention.SETUP_DETAIL`:

| 500 applications | Before p95 | After p95 | Queries after (100 → 500) |
|---|---|---|---|
| Owner Overview | 1,492 ms | 356 ms | 123 → 123 |
| Viewer Overview | 1,478 ms | 298 ms | 112 → 112 |

(`evidence/G1-bench-before.json`, `G1-bench-after.txt`; SQLite, one process.)

### H — Product measures
`knowledge_health.py` (measures with numerators, denominators, explicit unknowns and next steps,
viewer-scoped; portfolio sums pooled, never a mean of shares, over permitted applications only;
`manage.py knowledge_health --as`), `pilot_report.py` (`manage.py pilot_report`, counts only, no
names), `revalidation/H1-capability-inventory.md`, `revalidation/H4-pilot-report-template.md`.

## 3. Final verification (Z1)

All on the final code, `revalidation/evidence/Z1-final-gates.txt`:

| Gate | Command | Result |
|---|---|---|
| Lint | `ruff check digitalbrain platform_core scripts manage.py` | All checks passed |
| Migrations | `manage.py makemigrations --check --dry-run` | No changes detected |
| Django | `manage.py check` | No issues |
| Static | `manage.py collectstatic --noinput` | Collected |
| Tests | `manage.py test --parallel 10` with `DIGITAL_BRAIN_REQUIRE_BROWSER=1` | **3,779 run, OK, 68 skipped** (the baseline's 68: PostgreSQL/Redis/pgvector only; baseline was 3,747 run). 253 s |
| Preflight | `scripts/production_preflight.py` | Passed ("Real infrastructure is not validated") |
| Scorecard | `manage.py scorecard --check` | No regressions against `benchmarks/baseline.json`; baseline unchanged. 33 s |

A first full run failed one existing browser test (`PhoneHeaderTests`: the phone menu must be one row),
which a two-row wrapping fix had broken. The fix was redesigned to satisfy both tests, not by
changing either assertion.

## 4. Migrations and rollback

| Migration | What it does | Expand/contract | Rollback |
|---|---|---|---|
| 0130_permission_batches_and_sharing | Adds `Connector.permission_run` (JSON), `shared_approved_at`, `shared_approved_by` (nullable FK, SET_NULL) and `KnowledgeEntry.access_progress` | Add-only, nullable/`db_default`: the previous release runs against it | `manage.py migrate platform_core 0129` drops the columns; checkpoints and approvals are lost (refresh restarts from scratch; nothing is granted by the loss) |
| 0131_unclassified_connectors_stop | Data only: disables enabled connectors that neither enforce permissions nor were approved for every member, with a stated reason | No schema change | Reverse is a no-op **by design**: rolling back leaves those connectors disabled, never re-enables an unclassified import. An owner re-enables each after classifying it |

Deploy order: apply migrations (`apply_migrations`), then the code. After deploying, each owner
must classify connectors that 0131 stopped (Connectors → edit → "Who may see what it imports", or
enforce source permissions for Jira). Run `scripts/rebuild_demo.py` for the demo: it classifies the
demo's own connectors.

## 5. Outcome by requirement

See `REVALIDATION_TRACKER.md` for every row's tests and evidence. Summary:

| Workstream | Verified | Blocked (dependency) | Pending |
|---|---|---|---|
| A Confidentiality | A1–A8 | A9 (approved SharePoint/ServiceNow tenant, delegated OAuth), A10 (data/security owner approves the metadata rule, `revalidation/A10-metadata-visibility-rule.md`) | — |
| B Permission refresh | B1–B8 | B9 (revocation-delay policy), B10 (live Jira at scale) | — |
| C PostgreSQL | — | — | C1–C3: first CI run 30 of 32 passed (1 test bug fixed, 1 correct skip); a green rerun of the postgres job is the evidence still needed |
| D Recovery | D1–D3 | D4–D6 (production engine, staging, availability window) | — |
| E UX | E1–E10 | E11 (human participants) | — |
| F AI quality | F1, F2, F4, F5 | F3 (≥ 500 reviewed questions), F6 (approved live-model evaluation) | — |
| G Performance | G1 | G2, G3 (PostgreSQL + Redis, pilot peak, objectives) | — |
| H Product | H1–H4 | H5 (real pilot), H6 (independent security/privacy assessment) | — |

## 6. Readiness decisions

These rest on the evidence above and the blockers it leaves, not on a test count.

| Scope | Decision | Basis |
|---|---|---|
| **Restricted pilot** (one organization, 3–5 applications, named users, synthetic or approved data, Jira with enforcement or connectors classified for every member) | **Go, with conditions** | P0 confidentiality verified in code with 0 disclosures over 392 checks; refresh bounded; recovery drilled on SQLite. Conditions: deploy on PostgreSQL only after the CI PostgreSQL job runs green with the skip guard (C1–C3); agree the revocation delay (B9) and the metadata rule (A10) before real data; run the pilot under `H4-pilot-report-template.md` |
| **Departmental rollout** | **Hold** | Needs C1–C3 green, a production-engine restore within RTO/RPO (D4), mixed-workload results on PostgreSQL (G2), live Jira refresh at department membership (B10), and the pilot's results (H5) |
| **Unrestricted enterprise rollout** | **Hold** | All of the above plus delegated per-user access for SharePoint/ServiceNow (A9), ≥ 500 reviewed evaluation questions and approved live-model evaluation (F3/F6), twice-peak load (G3), availability evidence (D5/D6) and an independent security and privacy assessment (H6) |
| **Multi-customer (one deployment, several customers)** | **Hold** | Isolation across organizations is verified in code and by the disclosure matrix on SQLite, but row security and the runtime role (the second layer) are unverified here (C1/C3), and no independent assessment exists (H6) |

## 7. Outstanding risks

- **PostgreSQL is unexercised here.** Row security, the runtime role, vector index, `SKIP LOCKED`
  and advisory locks were not run on this machine; the new skip guard makes CI fail if they skip.
- **0131 stops imports** for every existing unclassified connector until an owner acts — deliberate,
  but visible to users the day it deploys.
- **Revocation delay** is up to `EXPIRES_HOURS` (72 h) for a record not re-checked; the agreed
  maximum is a policy decision (B9).
- **Retrieval quality** rests on 16 unreviewed questions; four misses need embeddings.
- **Performance** figures are one process on SQLite on a laptop; they show the Overview no longer
  grows in queries, not production capacity.
- **Usability** targets (time to first answer, setup time, SUS) were not measured with people.
