# Digital Brain — Revalidation results

Companion to `REVALIDATION_TRACKER.md` (one row per requirement, its status, tests, evidence and
remaining dependency). This document says what was done, how it was verified, how to deploy and
roll it back, and what that evidence does and does not support. The review and revalidation
reports (`DIGITAL_BRAIN_REVIEW.md`, `DIGITAL_BRAIN_REVALIDATION.md`) are unchanged.

Sections 1-4 describe the **first pass** (merged as PR 2, `872fe5b`). Section 8 is the **second
pass**, the desktop handover. Section 9 is the **third pass**, the fifth independent evaluation.
Sections 5-7 are current: they cover all three.

## 1. Environment and method

| | |
|---|---|
| Base revision | `e16b2eb` (the first pass; committed since, and merged to `main` as `872fe5b`) |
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
it does not have), fixed since (`evidence/C1-postgres-ci-first-run.txt`). The green runs that
followed are in section 8.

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

See `REVALIDATION_TRACKER.md` for every row's tests and evidence, and
[P-blocked-gates.md](revalidation/P-blocked-gates.md) for what each blocked gate needs, from whom,
and the command that measures it. Summary of the three passes:

| Workstream | Verified | Blocked: owner and next action |
|---|---|---|
| A Confidentiality | A1-A8, A11-A17 | A9: integration engineering provides an approved SharePoint/ServiceNow test tenant and a delegated OAuth registration. A10: the data owner approves or amends `revalidation/A10-metadata-visibility-rule.md` (the open decisions are listed there) |
| B Permission refresh | B1-B8 | B9: the data owner sets the longest acceptable revocation delay (72 h today). B10: a Jira administrator provides a tenant to measure against |
| C PostgreSQL | C1-C3, in CI | none. A deployed production database is D4-D5 |
| D Recovery | D1-D3, D7-D9 | D4: operations restores PostgreSQL with WAL replay in staging (RTO 60 min, RPO 15 min). D5: failover and rollback in staging. D6: availability over an agreed window |
| E Desktop | E1-E10, E12-E20 | E11: the product owner recruits participants and times them |
| F AI quality | F1, F2, F4, F5, F7 | F3: subject experts review 500 or more questions. F6: the budget owner approves data, provider and spend |
| G Performance | G1, G4-G6 | G2: operations provides PostgreSQL, Redis and split roles, with the pilot's expected peak. G3: the product owner agrees objectives |
| H Product | H1-H4, H7-H11 | H5: the product owner runs the 4-6 week pilot. H6: security and privacy commission an independent assessment |

## 6. Readiness decisions

These rest on the evidence and the blockers it leaves, not on a green run.

| Scope | Decision | Basis and what would change it |
|---|---|---|
| **Restricted pilot** (one organization, 3-5 applications, named users, approved data) | **Go, with conditions** | Confidentiality, bounded refresh and isolation hold in code and on PostgreSQL in CI, and a PostgreSQL restore, failover and rollback are rehearsed there on every push (D9). Before real data: B9 and A10 decided; one production-engine restore done (D4, at least once, timed); every connector that cannot check each member classified by its owner; each application has two owners (Handover says which do not) |
| **Departmental** | **Hold** | Needs the pilot's outcomes (H5), D4 and D5, live Jira at department size (B10), and mixed load on PostgreSQL and Redis (G2) |
| **Enterprise** | **Hold** | All of the above, A9, F3 and F6, G3, D6 and H6 |
| **Multi-customer, one deployment** | **Hold** | Row security and the runtime role pass in CI, which is the second layer working as designed, not an assessment of it. Needs H6, and D4 proved for one customer's data without touching another's |

## 7. Outstanding risks

- **The production engine is proved only in CI.** Roles, row security, vectors, recovery, failover
  and mixed load pass on PostgreSQL 16 there, on small data and a shared machine. Nothing has been
  measured on deployed hardware.
- **Retrieval is below its target.** The right source is found for 16 of 16 benchmark questions and
  is in the first three for 12 (75%), against 90%. All 16 are unreviewed. Embeddings, which would
  help two of the four, need an approved credential.
- **Revocation delay** is up to 72 h for a record not re-checked. A deployment can now set it
  shorter; which number is a policy decision (B9).
- **Migration 0131 stops imports** for each connector nobody has classified, and **0135 closes
  learned sources** built from records with an access list, the day each deploys. Both say why on
  the row, and owners need telling first.
- **Answers kept from before this pass** do not record whose words a "Reached by" path quotes. They
  are held back from anyone with a hidden record, which hides some harmless ones too.
- **The expected peak is an assumption** (`revalidation/pilot-profile.json`, `agreed_by` empty).
  One process holds it, and twice it, with room. **It does not reliably hold a burst of four
  times**: of CI's five runs one held and four did not, from narrowly to ten seconds a page, with the same code doing both
  (`evidence/G5-burst-runs.txt`). Size the web processes on the pilot's machine.
- **Usability and accessibility** were measured by script - geometry, names, contrast, keyboard -
  and not with people or a screen reader.
- **Time saved is unknown** everywhere until somebody times the work. The report says so rather
  than showing zero.

## 8. Second pass: the desktop handover

Base `872fe5b`, branch `revalidation/desktop-handover`, the same machine. No production write, paid
call, customer data or external message. Pushing the branch, so that CI could run, is the only
thing that left this machine.

### What was wrong, and what it does now

| Finding | Before, on 872fe5b | After |
|---|---|---|
| Retries escaped the permission budget (B1, B7) | 2,001 calls against 2,000; the supplied test failed | Every request is charged before it is sent; at most 2,000 at each size to 2,001 members, with failures injected, and the work finishes |
| Disclosure matrix reads more (A8) | 392 checks, 16 surfaces | 560 checks, 22 surfaces, 494 denials, 0 disclosures |
| ServiceOps ignored source permissions (A11, **new**) | 12 tests of its screens, triage, API and tools each showed an incident Jira hides from the reader | None does |
| The local log lost events (D7) | 5,661 of 6,000 kept by two processes | 6,000 of 6,000 by three, no lock errors |
| The restore drill deleted the folder it was given (D8) | A sentinel file was removed | It survives; 7 of 7 checks, twice |
| Desktop (E12-E17) | No way to find an application but scrolling; incidents past the newest 100 unreachable; setup showed every check; Send below the window at 125% scaling | See the tracker. 60 screens in each of Chrome and Edge, 0 problems |
| Knowledge upkeep (H2, H3, H7-H9) | A command and no page; nobody's job | Health and portfolio pages; documents due a check given to a person with a date; what rests on a source or a component; handover checks; time saved only from a recorded timing |

### Speed

`manage.py bench_overview`, 10 repetitions, median in ms (`evidence/G1-bench-872fe5b.json`,
`G1-bench-desktop.json`; both after the log fix, so neither carries its errors):

| 500 grants | Before | After | Queries |
|---|---|---|---|
| Owner Overview | 340 | 213 | 123 -> 129 |
| Viewer Overview | 251 | 116 | 112 -> 114 |
| Owner Home | 75 | 55 | 44 -> 62 |
| Viewer Home | 77 | 51 | 33 -> 47 |

At one grant the owner's Overview went from 23 to 27 ms, and at 100 its p95 from 128 to 152 ms.
Portfolio health takes 200 ms and Dependency impact 276 ms at 500 grants.

### Test expectations that changed

Two, both stated here because changed tests deserve a reader. `test_readiness` expected the words
"connect sources - next, connectors chosen"; the handover asks for "Choose connectors".
`test_code_repositories` opens its page once before counting queries, since a first visit now
records the application as recent. No assertion was removed, no threshold moved and the scorecard
baseline is unchanged.

### Migrations and rollback

| Migration | What it does | Rollback |
|---|---|---|
| 0132_application_shortcut | Recent and pinned applications, with row security | `migrate platform_core 0131` drops the table; pins are lost |
| 0133_source_reviews_and_baselines | Documents given to people to check, and recorded timings, with row security | `migrate platform_core 0132` drops both; assignments and timings are lost, the audit trail keeps who did what |

Both only add tables, so the release before runs against them.

### Final verification

CI run 49549338373 on `944774c`, read from its logs. Commits after it change documents only.

| Job | Result |
|---|---|
| verify (SQLite, Chrome and Edge, coverage) | 3,879 tests OK, 66 skipped; 88% coverage; scorecard: no regressions |
| postgres (PostgreSQL 16, pgvector, Redis) | 36 role, isolation and vector tests OK, 1 skipped; then 3,879 tests OK, 15 skipped; scorecard: no regressions |
| audit | No known vulnerabilities |
| slo-rules | 34 rules valid; alert tests pass |

On this machine: ruff clean, no missing migration, 3,879 tests OK with 68 skipped and browsers
required, `production_preflight` and `scorecard --check` exit 0. A last change to the search box's
width and the geometry test followed that run; the 74 browser tests and CI cover it.

`evidence/C1-ci-skips-944774c.txt` names every skip. On PostgreSQL, 7 role tests skip in the full
suite because it runs without a superuser; they ran in the step before it. Four are SQLite's own
cases, 2 need a server without pgvector or repeat that skip, 2 need git history a shallow clone
lacks, and 1 needs Tesseract. **Not covered by CI**: OCR through real Tesseract, and the 2 history tests (they pass here).

**What CI caught.** The run before it, 49543193714 on `dc8e63a`, failed both test jobs: Linux fonts
are wider than Segoe UI, the top bar wrapped, and Send ended below a 1280x720 and a 1024x576
window. The bars now keep one row on a short window, and the geometry test measures a wide font too.

**One failure not explained.** A local full run stopped when
`test_the_filter_panel_opens_inside_the_pane_where_the_toolbar_wraps` waited 15 s for the Map to
settle. That test was not changed here, and it passed in every run since, local and CI. Load from
ten parallel workers is likely, and not proved.

## 9. Third pass: the fifth independent evaluation

Base `fe9d799`, branch `revalidation/run5`, the same machine; PostgreSQL, Redis and Docker only in
CI. No production access, paid call, customer data or external message. Only pushes to this
repository left this machine. CI on the base itself was confirmed first:
runs 49552432352 and 49552421964, every job green.

### What was wrong, and what it does now

| Finding | Before | After |
|---|---|---|
| **A graph answer quoted hidden sources** (A16, found in this pass) | 54 disclosures in the matrix, once it held an AI relationship through the hidden record: "Reached by: ..." printed that record's sentence | 0. Kept answers and plan items are held back too |
| **Learning from a restricted record opened it to everyone** (A12-A14) | One person's accept published it to every member | It keeps the audience of every record behind it; wider needs a redacted text and a second owner |
| Hidden sources took candidate places (A17) | With enough hidden, a source the reader may open was never ranked | Permissions come before every limit |
| A version's size was one number for everybody (A15) | Counted hidden sources | Counted from what the reader may open |
| Edge read "not installed" when it failed to start (E19) | A skip | A failure that says why; Windows CI requires Edge |
| Incidents in view (E20) | 3 at 1366x768, 9 at 1920x1080 | 9 and 18 in one-line rows |
| A list asked two more questions for every row (G6) | Incident queue 125 queries for 50 rows; Tickets and Automations one a row | 25, and flat |
| Queries (G4) | Owner Home 64, viewer 47; Overview at 500 grants 131 and 114 | 49 and 38; 88 and 72 |
| Graph retrieval (F7) | 15 of 16 found, MRR 0.711; first three 174 of 288 on sampled questions | 16 of 16, MRR 0.769; 231 of 288. **Benchmark first three unchanged at 12 of 16** |
| A shared component name read as a link (H10) | Not stated | Possible, until both applications record the same id |
| Time saved (H11) | No denominator or age | Out of all the work done, old timings marked |
| PostgreSQL recovery and mixed load (D9, G5) | Never run | Two CI jobs, on every push. Recovery passes; the load job reports a 4x burst as not assured |

### The fourteen blocked gates

None moved, and none could: each needs a person's approval or an environment. Each now has written
criteria, the command or form that produces its figures, and one reader
(`revalidation/tools/gates.py`) that says "no evidence" for anything missing. It reads 0 of 14 met.

### Merged with this pass

`claude/admiring-austin-06c49a`, two commits of 4 December that had stayed on their own branch:
triage's agent is asked to check with its tools rather than permitted to, measured then on the
labelled incidents (`benchmarks/triage/2026-12-04T1529-claude-sonnet-5-5.json`). It cited every
labelled cause, at just over twice the cost of one call, so it did not clear the cost bar. Nothing was
paid for or measured again here, and production keeps triage's tools off.

### Migrations and rollback

| Migration | What it does | Rollback |
|---|---|---|
| 0134_derived_audience | Which records a source was written from, and requests to widen an audience, with row security | `migrate platform_core 0133` drops both; sources keep the access list they have |
| 0135_learned_sources_keep_their_audience | Data only: gives sources already learned the audience of their records | A no-op by design: rolling back never reopens one |
| 0136_component_identity | Identifiers recorded for a component, with row security | `migrate platform_core 0135` drops them |

Each runs under the release before it; CI's `recovery` job runs the previous revision's code
against this schema.

### Test expectations that changed

Two, and one rule. `test_restore_check` lists one more check, that learned sources keep their
audience. `test_stewardship` expects the time-saved total to name what nobody timed. A browser that
is installed and will not start now fails its tests; it used to skip. Every other test change adds
to what was asserted. The scorecard baseline was **raised** for graph answers in the commit that
earned it (`8a5c839`), and nothing in it was lowered.

### What CI caught

PostgreSQL refused `select_for_update` outside a transaction in both new jobs, which SQLite allows;
the failover probe started after the failover; one function name belonged to two worker lanes; and
PostgreSQL returned equally ranked passages in storage order. Looking into the last one led to A17
and A16.

### Final verification

CI run 49601157568 on `e400bb7`, read from its logs. Commits after it change documents only.

| Job | Result |
|---|---|
| verify (SQLite, Chrome and Edge, coverage) | 4,004 tests OK, 66 skipped; 88% coverage; scorecard: no regressions |
| postgres (PostgreSQL 16, pgvector, Redis) | 36 role, isolation and vector tests OK, 1 skipped; then 4,004 tests OK, 15 skipped; scorecard: no regressions |
| desktop (Windows, Chrome and Edge required) | 60 screens in each, 0 problems |
| recovery | 5 of 5 (`evidence/D9-recovery-ci.json`) |
| mixed-load | Peak, twice peak and noisy neighbour within every objective; **the 4x burst missed its page times**, nothing failed (`evidence/G5-mixed-load-ci.json`). The job passes when it runs, not when its objectives are met |
| audit, slo-rules | No known vulnerabilities; rules valid and alerts fire |

On this machine: 4,004 tests OK with 68 skipped, Chrome and Edge required; ruff clean, no missing migration, `production_preflight` and
`scorecard --check` exit 0 (`evidence/Z2-final-gates.txt`). Every skip in CI is named with its
reason in `evidence/C1-ci-skips-run5.txt`; `evidence/local-skips-run5.txt` names the local ones, listed on
the commit before the last code change (the same number). **Not covered by CI**: OCR
through real Tesseract, and the 2 history tests (they pass here).

## 10. Fourth pass: the sixth independent evaluation (unfinished)

Base `7770191`, branch `revalidation/run6`. **Only the approval defect was addressed.** The supplied test
failed first (`evidence/P2-approval-before.txt`), then passed with 59 of 59 in `test_open_gates`
(`evidence/P2-approval-after.txt`). The reader no longer says *met* or *go*: an approval in a local file
is *attested* at most, for a person to confirm. P1's claim did not cover who approved; P2 does.

Not done: the 4x burst (G7), showing a missed objective in CI (G8), the full suite, the CI matrix,
scorecard, recovery, desktop and benchmark runs on this change. No gate moved: 0 of 14 met. The readiness
decisions in section 6 stand.
