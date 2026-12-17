# Digital Brain — Revalidation results

Companion to `REVALIDATION_TRACKER.md` (one row per requirement, its status, tests, evidence and
remaining dependency). This document says what was done, how it was verified, how to deploy and
roll it back, and what that evidence does and does not support. The review and revalidation
reports (`DIGITAL_BRAIN_REVIEW.md`, `DIGITAL_BRAIN_REVALIDATION.md`) are unchanged.

Sections 1-4 describe the **first pass** (merged as PR 2, `872fe5b`). Section 8 is the **second
pass**, the desktop handover. Section 9 is the **third pass**, the fifth independent evaluation.
Section 10 is the **fourth pass**, the sixth. Section 11 is the **fifth pass**, the seventh.
Section 12 is the **sixth pass**, the eighth. Section 13 is the **seventh pass**, the ninth. Section 14 is the **eighth pass**, the tenth.
Section 15 is the **ninth pass**, the eleventh. Section 16 is the **tenth pass**, the twelfth. Sections 5-7 are current: they cover all ten.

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
and the command that measures it. [ACTION-REGISTER.md](revalidation/ACTION-REGISTER.md) says who must do what next.
The table is the first 95 rows. The fifth pass's seven are in section 11: all verified but F8, which the
eighth evaluation reopened and section 12 corrects. Of the baseline of 102, 87 are verified, 14 blocked and
F8 waits for somebody else to confirm it:

| Workstream | Verified | Blocked: owner and next action |
|---|---|---|
| A Confidentiality | A1-A8, A11-A17 | A9: integration engineering provides an approved SharePoint/ServiceNow test tenant and a delegated OAuth registration. A10: the data owner approves or amends `revalidation/A10-metadata-visibility-rule.md` (the open decisions are listed there) |
| B Permission refresh | B1-B8 | B9: the data owner sets the longest acceptable revocation delay (72 h today). B10: a Jira administrator provides a tenant to measure against |
| C PostgreSQL | C1-C3, in CI | none. A deployed production database is D4-D5 |
| D Recovery | D1-D3, D7-D10 | D4: operations restores PostgreSQL with WAL replay in staging (RTO 60 min, RPO 15 min). D5: failover and rollback in staging. D6: availability over an agreed window |
| E Desktop | E1-E10, E12-E20 | E11: the product owner recruits participants and times them |
| F AI quality | F1, F2, F4, F5, F7, F13 | F3: subject experts review 500 or more questions. F6: the budget owner approves data, provider and spend |
| G Performance | G1, G4-G10 | G2: operations provides PostgreSQL, Redis and split roles, with the pilot's expected peak. G3: the product owner agrees objectives |
| H Product | H1-H4, H7-H11 | H5: the product owner runs the 4-6 week pilot. H6: security and privacy commission an independent assessment |

## 6. Readiness decisions

These rest on the evidence and the blockers it leaves, not on a green run.

| Scope | Decision | Basis and what would change it |
|---|---|---|
| **Restricted pilot** (one organization, 3-5 applications, named users, approved data) | **Go, with conditions** | Confidentiality, bounded refresh and isolation hold in code and on PostgreSQL in CI, and a PostgreSQL restore, failover and rollback are rehearsed there on every push (D9). Before real data: B9 and A10 decided; one production-engine restore done (D4, at least once, timed); every connector that cannot check each member classified by its owner; each application has two owners (Handover says which do not) |
| **Departmental** | **Hold** | Needs the pilot's outcomes (H5), D4 and D5, live Jira at department size (B10), and mixed load on PostgreSQL and Redis (G2) |
| **Enterprise** | **Hold** | All of the above, A9, F3 and F6, G3, D6, E11 and H6 |
| **Multi-customer, one deployment** | **Hold** | Row security and the runtime role pass in CI, which is the second layer working as designed, not an assessment of it. Needs H6, and D4 proved for one customer's data without touching another's |

## 7. Outstanding risks

- **The production engine is proved only in CI.** Roles, row security, vectors, recovery, failover
  and mixed load pass on PostgreSQL 16 there, on small data and a shared machine. Nothing has been
  measured on deployed hardware.
- **Retrieval meets its target on questions nobody has reviewed.** The right source is found for 16 of 16
  benchmark questions and is in the first three for 15 (94%) on PostgreSQL and on SQLite, against 90%. All 16
  are unreviewed, and have guided the choice twice (section 14). The decision rests on F6, over F3's 500.
- **Revocation delay** is up to 72 h for a record not re-checked, measured at 71.5 h in simulation when Jira
  stops answering and 23.5 h when it keeps up (section 11). A deployment can set it shorter; which number is
  a policy decision (B9).
- **A name typed on a command line is not a signature.** The evaluation dataset now refuses an outdated, mixed-up or
  edited review sheet (F8), but whoever can write the file can write a decision into it. Who reviewed what is
  confirmed with the people named, as every approval is.
- **No release owner and no approval system are named.** Until they are, nothing here can become an approval.
- **Migration 0131 stops imports** for each connector nobody has classified, and **0135 closes
  learned sources** built from records with an access list, the day each deploys. Both say why on
  the row, and owners need telling first.
- **Answers kept from before this pass** do not record whose words a "Reached by" path quotes. They
  are held back from anyone with a hidden record, which hides some harmless ones too.
- **The expected peak is an assumption** (`revalidation/pilot-profile.json`, `agreed_by` empty).
  Two web processes hold four times it on a 4-core CI machine with several times to spare (G7). **One process
  does not hold that burst just after it starts**, and one is what a deployment without Redis runs. Size
  `web_processes` on the pilot's machine.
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

## 10. Fourth pass: the sixth independent evaluation

Base `7770191`, branch `revalidation/run6`. No migration. Nothing paid for, no live system asked, no approval recorded.

### What was wrong, and what it does now

| Row | Was | Is |
|---|---|---|
| P2 | B9 read as met from an unrelated role with no number | An approval counts only from each role a gate needs, for the criteria, evidence and policy as they stand. The reader says *attested* at most, never *met* or *go* |
| P3 | A one-phase trial, a run that held once in three, a gentler "burst" and an unnamed revision all read as load evidence | The whole profile, every repeat, at the multiple asked for, on a committed revision, agreed by the person who approves |
| P4 | A 24-hour revocation delay read as agreed while the deployment enforced 72 | `permission_rate --hours` says what is enforced, and the gate compares |
| D10 | Availability could leave out any amount as maintenance and not say so | The report says how much |
| G7 | The 4x burst missed three page limits | Two processes answer, beside the one running background work, wherever Redis is |
| G8 | CI was green when an objective was missed | The job fails, its page leads with the miss, and a phase that breaks no longer loses the report |
| G9 | A server listened before it had loaded | It loads its URLs, templates and modules first |
| G10 | An incident page scanned its records four times and read the grant twice; development on PostgreSQL opened a connection for every request | Once each; connections are kept, as production keeps them |

### The burst

**Why it missed.** `load_probe` recorded where each request's time went. In one process, pages, graph rebuilds and permission
checks share one interpreter, which is one core whatever the machine has: it ran at 0.97 cores with 24 requests running
and 22 more waiting, and an incident that needs about 80 ms of processor took 3.4 s. A server that had just started was worse,
since its first requests all waited on the same imports.

**What was measured.** Rates, limits and fixtures are the profile's, unchanged. One CI machine (4 cores, PostgreSQL 16,
Redis 7.4), one run after another. Each figure is the lowest and highest p95 over every run, in milliseconds; nothing is averaged.

| | Runs held | Home (1,000) | Search (2,000) | Incidents (1,000) | Incident (1,500) | Chat (3,000) |
|---|---|---|---|---|---|---|
| Before, `7770191` | **0 of 3** | 6,351-7,028 | 5,920-6,689 | 6,422-9,194 | 7,532-7,880 | 6,744-9,368 |
| Now, one process, just started | **0 of 3** | 1,966-3,610 | 1,564-3,194 | 2,314-3,975 | 3,809-4,674 | 2,902-8,052 |
| Now, one process, again | 3 of 3 | 576-819 | 474-652 | 358-571 | 718-952 | 731-858 |
| **Now, two processes** (the default with Redis) | **6 of 6** | 129-165 | 116-186 | 90-110 | 162-348 | 132-376 |
| Now, three processes | 6 of 6 | 122-155 | 128-159 | 87-99 | 160-342 | 137-311 |

The highest p99 with two processes was 718 ms (chat). Then the whole profile ran four times, each on a machine of its own: peak, twice peak,
burst and noisy neighbour held in all four, nothing failed, and no graph waited over 2 s. Every run is in
`evidence/G7-burst-runs.json` and `evidence/G7-whole-profile-ci.json`.

**What it does not show.** The profile is still an engineering assumption and the machine is CI's, so G2 and G3 stay blocked.
A third process bought nothing here. One process, which is what runs without Redis, still misses a cold burst.

### Deploying and rolling back

- With Redis, the web container now runs three processes, about 110 MB more for each that answers.
  `DIGITAL_BRAIN_WEB_PROCESSES=1` is the old shape; each replica of the split runs as many.
- The processes share the page and stream threads one had, so database connections do not multiply.
- On Windows the stop script ends the web processes with their server, and a killed server takes them with it: both were run.
- A server without Redis takes a second or two longer to start, because it loads first.
- Rollback is the previous release. Nothing in the database changed.

### A test that failed by chance

`test_one_unchanged_for_the_rotation_window_is_marked_rotate` failed once in this pass's second full run and once in six repeats. It is
older than this pass: it aged a file by exactly 100 days, which read as 99 when Windows' clock had not ticked before the page was drawn.
The test now allows an hour (20 of 20), and the runs below are on that commit.

### The fourteen blocked gates

None moved: 0 of 14 met, 0 attested, no evidence file supplied. B9, G2, G3, D4, D5 and F6 now ask for more (P3, P4), so
evidence gathered later cannot pass by leaving something out.

### Final verification

CI run 49716902152 on `8474cbf`, read from its logs. Commits after it change documents only.

| Job | Result |
|---|---|
| verify (SQLite, Chrome and Edge, coverage) | 4,045 tests OK, 66 skipped; 88% coverage; scorecard: no regressions |
| postgres (PostgreSQL 16, pgvector, Redis) | 36 role, isolation and vector tests OK, 1 skipped; then 4,045 tests OK, 15 skipped; scorecard: no regressions |
| desktop (Windows, Chrome and Edge required) | 18 tests OK, none skipped |
| recovery | 5 of 5 |
| mixed-load | Every objective held in every phase; burst p95 122-216 ms (`evidence/Z3-mixed-load-ci.json`) |
| audit, slo-rules | No known vulnerabilities; rules valid and alerts fire |

On this machine: 4,045 tests OK with 68 skipped, Chrome and Edge required; ruff clean, no missing migration, `production_preflight`
and `scorecard --check` exit 0, and the restore drill 7 of 7 (`evidence/Z3-final-gates.txt`). Overview and Home time is unchanged from
`7770191` when run alternately (`evidence/G9-bench-paired.json`).

### Compared with Run 6

| | Run 6 (`7770191`) | Now |
|---|---|---|
| Original 55 rows | 41 verified, 14 blocked | 41 verified, 14 blocked |
| All rows | 72 of 86 | 81 of 95 |
| External gates met | 0 of 14 | 0 of 14 |
| 4x burst, unchanged limits | Missed | Held in 10 of 10 runs with two processes |
| Right source found / in first three | 16 / 12 of 16 | 16 / 12 of 16 |
| Reviewed evaluation questions | 0 | 0 |
| Disclosure matrix | 875 checks, 0 disclosures | 875 checks, 0 disclosures |

The nine new rows are this evaluation's findings and checks, not original defects. **Readiness is unchanged**: section 6 stands,
a restricted pilot with conditions and a hold on everything wider, because every remaining condition needs a person or an environment.

## 11. Fifth pass: the seventh independent evaluation

Base `b7e8f59`, branch `revalidation/run7`. No migration. Nothing paid for, no live system asked, no approval recorded. The
evaluation accepted both corrections of the fourth pass; neither was changed. Environment for every local figure: Windows 11,
14 cores, 15.5 GB, Python 3.12, SQLite.

### What was asked, and what came of it

| Row | Expected | Found | Now |
|---|---|---|---|
| G11 | The two-process server starts, or says why it did not | The Run 7 timeout gave no reason: the test discarded everything the server wrote. Looking for it found five defects, below | Each failure names the exit code, the time waited and the server's own log. 112 overloaded starts on the corrected code: 111 answered, one stopped and said why |
| G12 | Run 6's and Run 7's revisions compared fairly, 30 repetitions or more | No regression: the two revisions are within 3.7 ms of each other on every page, with the same queries | `bench_compare.py`: alternating blocks, the same code measured twice as a control, load recorded |
| P5 | Approvals end, can be taken back, and never become a release here | An approval lasted for ever; "revoked" counted for nothing; one name twice in the file hid the first | An end date, refusals that stand, unknown words refused, and a package whose digest the enterprise records |
| P6 | The gates ask for all the handover lists | D4 accepted `passed` with nothing about files or keys; A9 never asked about access taken away | Both do, and `delegated_access --before` measures the second |
| F8 | The count of reviewed questions cannot be wrong by accident | A file edited to say "reviewed", and an author reviewing under another spelling, both counted towards 500 | Neither does. People add questions from a spreadsheet, near-duplicates across the split are pointed out, and a share carries its 95% interval |
| B12 | A measured revocation delay to agree B9 on | Only the configured windows were known | Never past the window in twelve simulated runs, whatever Jira does |
| Z4 | Every gate on the final code | - | 4,080 tests, the five local gates and all seven CI jobs pass |

### The startup timeout

Run 7 saw a server running, refusing connections and silent for 60 seconds. **Its cause cannot be proved afterwards**: nothing was
kept. These are what repeated starts found, each reproduced before it was changed:

1. **Nothing was said.** The supervisor logged a replaced process at a level this platform does not write, and several log calls
   carried no event name, so their lines were empty.
2. **One silent process hid another that had ended, for up to a minute.** uvicorn waits on each in turn. This gives exactly Run 7's
   symptom, and needs only one process slow and one refused - which Windows does when it is short of memory (exit code 0xC0000142,
   seen on this machine).
3. **A shared socket can be refused its own `listen`** (error 10022) when two processes start together: 987 of 3,000 pairs made to,
   none of 3,000 once they take turns (`evidence/G11-listen-race.json`, `G11-listen-race-in-turn.json`).
4. **A process that could never start was started again for ever**, about 180 times before it was stopped by hand.
5. **Stopping sent Ctrl+Break to the whole console**, which ended the test run itself, and any terminal the server was started from.

`digitalbrain/supervisor.py` corrects all five. Overloaded starts, 28 busy processes on 14 cores and four servers at once, 56 of each:

| | Answered | Middle | Slowest |
|---|---:|---:|---:|
| Before, `b7e8f59` | 56 of 56 | 21.3 s | 40.5 s |
| Now | 56 of 56 | 19.8 s | 29.9 s |

So load alone did not reproduce the failure on either. Another 56 under the same load on the corrected code answered 55 and stopped the
last after 30 s with a reason: Windows had refused six starts in a row (`evidence/G11-loaded-starts-hunts.txt`, with an earlier build's 51 of 54). That is still possible on a machine out of memory; it now exits with
code 3 instead of holding a port nobody answers. CI's Windows job now runs these tests; it never had.

### The dashboard

Run 7 read four pages up to twice as slow from five requests each, while other tests ran. Repeated with `bench_compare.py`: `7770191` against
`b7e8f59`, 500 applications, one machine, identical data and warm-up, 21 blocks of ten requests a page for each revision (210), turn about, and
`7770191` measured a second time as a control. Other work used 5% of the machine (middle), 14% at most. Times in milliseconds.

| Page | Queries | `7770191` middle / p95 | `b7e8f59` middle / p95 | Change (95% interval) | Same code against itself |
|---|---|---|---|---|---|
| Owner, Overview | 88, 88 | 187.3 / 255.6 | 191.0 / 261.7 | +2.0% (-1.2% to +7.4%) | +1.4% |
| Viewer, Overview | 72, 72 | 110.4 / 179.1 | 110.5 / 184.8 | +0.1% (-4.1% to +6.2%) | -0.9% |
| Owner, Home | 49, 49 | 50.8 / 122.7 | 51.8 / 123.2 | +2.0% (-2.0% to +6.5%) | +3.5% |
| Viewer, Home | 38, 38 | 47.7 / 117.0 | 50.2 / 119.3 | +5.4% (+0.3% to +9.7%) | +1.8% |

The rule, fixed before any figure was read: slower only when the whole interval is over +5%. None is, so nothing was profiled. A first run of nine blocks, kept
as well, gave changes of -7.4% to +1.1% with two blocks disturbed by other work. **What it cannot rule out** is a rise under about 10%, at most 5 ms on a home page.
Processor time is recorded too, but Windows counts it in steps of 15.6 ms, too coarse to judge these pages by. Every request is in
`evidence/G12-dashboard-repeat.json` and `G12-dashboard-first.json`.

### How long a removed person goes on reading

The platform's own refresh, run hourly against a simulated Jira and clock: 40 issues, 10 members, one removed
(`evidence/B12-revocation-delay.json`). It says nothing about a real Jira's speed, which is B10.

| Jira | Longest, at 24 and 72 hours | Longest, at 4 and 12 hours |
|---|---:|---:|
| Answers everything in one import | 23.5 h | 3.5 h |
| One question in four fails and is asked again | 23.5 h | 3.5 h |
| Needs twelve imports for the whole board | 23.5 h | 11.5 h |
| Says "slow down" after 30 questions | 23.5 h | 11.5 h |
| Needs longer than access is believed | 69.5 h | 11.5 h |
| Stops answering at the moment of removal | 71.5 h | 11.5 h |

### Retrieval

**No ranking change was made.** The right source is found for 16 of 16 questions and is in the first three for 12: 75%, with a 95% interval of
51% to 90%. Sixteen unreviewed questions cannot choose a ranking, and the variants already tried each lost something
(`evidence/F7-retrieval-variants.json`). Of the four misses, two need meaning rather than words and two need a person to say whether
another source answers as well. Both are in the action register.

### The fourteen blocked gates

None moved: 0 of 14 met, 0 attested (`evidence/P5-approval-after.txt`). A9, D4 and F3 now ask for more, so evidence gathered later cannot pass
by leaving something out. Criteria are version 4.

### Deploying and rolling back

- No migration and no new setting. An approval written for version 3 of the criteria needs its new digest and an end date; none exists.
- A server with several web processes that cannot start any now exits with code 3. A service manager that restarts on failure will restart it.
- Rollback is the previous release.

### Final verification

CI run 49804035280 on `abbd61f`, read from its logs. Commits after it change documents and evidence only.

| Job | Result |
|---|---|
| verify (SQLite, Chrome, coverage) | 4,080 tests OK, 66 skipped; 88% coverage; scorecard: no regressions |
| postgres (PostgreSQL 16, pgvector, Redis) | 36 role, isolation and vector tests OK, 1 skipped; then 4,080 tests OK, 15 skipped; scorecard: no regressions |
| desktop (Windows, Chrome and Edge required) | 51 tests OK, none skipped, the startup tests among them for the first time |
| recovery | 5 of 5 |
| mixed-load | Every objective held in every phase; burst p95 108-208 ms, on an assumed peak (`evidence/Z4-mixed-load-ci.json`) |
| audit, slo-rules | No known vulnerabilities; rules valid and alerts fire |

On this machine: 4,080 tests OK with 68 skipped, Chrome and Edge required; 120 desktop screens with no problem; ruff clean, no missing migration,
`production_preflight` and `scorecard --check` exit 0; restore drill 7 of 7; 875 disclosure checks, 0 disclosures (`evidence/Z4-final-gates.txt`).

### Compared with Run 7

| | Run 7 (`b7e8f59`) | Now |
|---|---|---|
| Original 55 rows | 41 verified, 14 blocked | 41 verified, 14 blocked |
| Baseline of 95 rows | 81 verified, 14 blocked | 81 verified, 14 blocked |
| External gates met | 0 of 14 | 0 of 14 |
| Right source found / in first three | 16 / 12 of 16 | 16 / 12 of 16 |
| Reviewed evaluation questions | 0 | 0 |

**Readiness is unchanged.** Section 6 stands: a restricted pilot with conditions, and a hold on departmental, enterprise and multi-customer use.
8.5 of 10 stays the evaluators' provisional figure; nothing here is a reason to raise it, because every condition left needs a person or an
environment.

## 12. Sixth pass: the eighth independent evaluation

Base `5a23a0a`, branch `revalidation/run8`. No migration and no new setting. Nothing paid for, no live system asked, and no
review, approval or measurement recorded on anybody's behalf. The evaluation accepted everything in the fifth pass but F8, which it
reopened. Environment for every local figure: Windows 11, 14 cores, 15.5 GB, Python 3.12, SQLite.

### What was asked, and what came of it

| Row | Expected | Found | Now |
|---|---|---|---|
| F8 | A review counts only for what the reviewer was shown | The evaluation's reproduction failed as it said: B's old sheet, showing billing-v1, approved billing-v2 | The same sheet is refused with what to do about it. **Verification pending**: somebody else has to confirm it |
| F9 | Scoring a dataset prints a score | Without `--json` the command always crashed | It prints |
| F10 | 500 questions are 500 different questions | One question written twice counted as two, and was scored as two | Counted and scored once |
| P7 | The gates hold F3 and F6 to the above | F3 could pass on decisions out of date; F6 could be measured on questions nobody reviewed | Criteria version 5 refuses both |
| D11 | A restore check covers files, keys and indexes, as the handover lists | A database missing the unique key that keeps one change from being worked twice was called whole | The missing key is named; so is missing row security |
| G13 | Load evidence says what was used, and whether the service recovers | Neither was recorded | The peak is measured again straight after the burst; memory is kept for each process |
| Z5 | Every gate on the final code | - | All pass, locally and in CI's seven jobs |

### The outdated sheet

A row of a sheet used to carry a question and an id. It now also carries what it was exported as: the dataset, the version of that one
question - its text, expected sources, domain, author, split and how often it was changed - and the reviewer. A decision is kept with the
version it was about, and that is asked again every time it is counted or scored. So:

- **The evaluation's case**: refused, "it has changed since this sheet was exported: export it again". A fresh sheet is accepted
  (`evidence/F8-stale-sheets-after.txt`, at the command line).
- **Two people at once**: either may come back first. Where one changed a question, only that row of the other's sheet is refused. A
  change to one question leaves every other row good.
- **Changed and changed back** is still not the question on an old sheet: two people disagreed in between.
- **A rejection** is held to the same rule as an acceptance. One whose question has changed no longer removes it from the score.
- **History** is kept: each replaced, outdated or disputed decision stays in the file with who made it, when and what it was about.
  Before, a person's second decision overwrote their first.
- **Editing the file by hand** after a review makes that question `stale`: the count leaves it out, the command fails and the gate
  refuses the file.

Four further ways to a wrong count were found by taking the rule apart, and closed with it: one person's sheet read back under
another's name, the same question decided twice in one sheet, a "change" that changed nothing but made the reviewer its author, and
one name stored in two ways read as two people.

How it was checked, beyond the cases written for it: 400 random orders of export, edit, decide and import against a separate, simpler
model of the rule; and each of 21 guards taken out of a copy in turn, every one noticed by a test (`evidence/F8-mutation.json`).

**What it does not do.** The binding finds a sheet that is out of date, mixed up or edited. It is not a signature: anybody who can write
the dataset can write a decision into it. No question has been reviewed: the seed holds 16 drafts, and F3 stays at 0 of 500.

### The five server tests that failed in the evaluation's sandbox

The evaluation's log shows where each stopped: a new web process asked for its shared socket through a Windows named pipe the supervisor
had opened, and Windows answered that no such pipe exists. The server then stopped with code 3 and said why, as G11 made it do. A sandbox
that keeps the two processes' pipes apart would give exactly this; that is the likely cause, and it cannot be proved from here. The same
tests pass outside it, here and in CI's Windows job. Nothing was changed.

### The fourteen blocked gates

None moved: 0 of 14 met, 0 attested. F3, F6, D4 and G2 now ask for more, so evidence gathered later cannot pass by leaving it
out. Each was read again for work that needs nobody else; D11, G13 and P7 are what was left. Every one now waits on a
person, an approval, an account or a server: [who, and what](revalidation/ACTION-REGISTER.md).

### Deploying and rolling back

- **No migration.** Nothing a running deployment does has changed. `verify_restore` can now fail where it passed, on a database that was
  already missing something.
- **Review sheets exported before this are refused whole**: export them again. No real review exists, so none is lost.
- **A dataset with reviews from before this** needs `manage.py eval_dataset old.json --reopen --out new.json`: its questions become drafts and
  each old decision is kept as history.
- A manifest recorded before this still compares; it says nothing about the number of indexes.
- Approvals written for criteria version 4 of F3, F6 or G2 need new digests; none exists. An agreed load profile needs an `after-burst`
  phase straight after its `burst`.
- Rollback is the previous release. It ignores what this one adds to a dataset file, and would count an outdated review again.

### Test expectations that changed

None was loosened. Review sheets in older tests are now built with their binding, and reviewed items in fixtures name the version reviewed;
one score that counted the same question twice now expects it once; the assumed load profile has five phases, not four.

### Final verification

CI run 49846188545 on `e0c3c3a`, read from its logs. Commits after it change documents and evidence only.

| Job | Result |
|---|---|
| verify (SQLite, Chrome, coverage) | 4,119 tests OK, 68 skipped; 88% coverage; scorecard: no regressions |
| postgres (PostgreSQL 16, pgvector, Redis) | 36 role, isolation and vector tests OK, 1 skipped; then 4,119 tests OK, 15 skipped; scorecard: no regressions |
| desktop (Windows, Chrome and Edge required) | 51 tests OK, none skipped |
| recovery | 5 of 5 |
| mixed-load | Every objective held in every phase; burst p95 89-190 ms, straight after it 63-141 ms, at most 192 MB a process, on an assumed peak (`evidence/Z5-mixed-load-ci.json`) |
| audit, slo-rules | No known vulnerabilities; rules valid and alerts fire |

The run before it, 49842073624, failed one new test on PostgreSQL: the test wrote to a system table its owner may not write to. The test was
corrected; what it checks was not changed.

On this machine, in a clean checkout: 4,119 tests OK with Chrome and Edge required, 70 skipped (two more than before, both needing
PostgreSQL); 60 desktop screens in each browser with no problem; 875 permission checks with no disclosure; the restore drill 7 of 7; the
scorecard with no regression (`evidence/Z5-final-gates.txt`).

**In the working folder three tests of `test_factory_pack` fail**, and not because of this pass. Somebody's uncommitted correction of the
CarePath search limit (CARE-412) takes out a bug those tests need to be there. It was left as it is and is not committed. If it is kept,
that ticket's label in `benchmarks/factory-pack.json` has to change with it.

### Compared with Run 8

| | Run 8 (`5a23a0a`) | Now |
|---|---|---|
| Original 55 rows | 41 verified, 14 blocked | 41 verified, 14 blocked |
| Baseline of 102 rows | 88 reported; 87 after F8 was reopened | 87 verified, F8 corrected and waiting for confirmation, 14 blocked |
| Outdated sheet approves a changed question | Yes | Refused |
| External gates met | 0 of 14 | 0 of 14 |
| Right source found / in first three | 16 / 12 of 16 | 16 / 12 of 16 |
| Reviewed evaluation questions | 0 | 0 |
| Tests | 4,080 | 4,119 |
| Restore missing a unique key | Called whole | Refused, and the key named |
| Recovery after a burst, memory | Not measured | Held; at most 192 MB a process |

**Readiness is unchanged.** Section 6 stands: a restricted pilot with conditions, and a hold on departmental, enterprise and
multi-customer use. Once F8 is confirmed, no known engineering defect is open in the baseline.

## 13. Seventh pass: the ninth independent evaluation

Base `6cf7a2d`, branch `revalidation/run9`. No migration and no new setting. Nothing paid for, no live system asked, and no review,
approval, label or measurement recorded on anybody's behalf. The evaluation confirmed F8, accepted F9, D11, G13 and Z5, and reopened F10
and P7. Environment for every local figure: Windows 11, 14 cores, 15.5 GB, Python 3.12, SQLite.

### What was asked, and what came of it

| Row | Expected | Found | Now |
|---|---|---|---|
| F10 | One reviewed count, of questions that can be scored | Every reproduction failed as the evaluation said | Corrected. **Verification pending**: somebody else has to confirm it |
| P7 | Evidence is checked before it is compared | The same | Corrected. **Verification pending**, as above |
| F11 | 15 of 16 right sources in the first three, or the best safe result and what blocks more | 12 of 16 | **13 of 16** on PostgreSQL, 14 on SQLite; 15 was reachable only by making other questions worse |
| E21 | 1 full and 3 compact incidents in view at 1024x576 | 0 and 2 | 1 and 6 |
| F12 | Found beside F10 and P7 | Six further ways for a hand-written file to slip through or crash | Closed |
| External gates | Forms only where a tool leaves a gap | Nothing printed the files a person has to write | `gates.py <folder> --template <GATE>` prints each one empty. 0 of 14 met |

### The reviewed count and the evidence reader

`evidence/F10-P7-before.txt` and `F10-P7-after.txt` are the evaluation's examples run on both revisions.

| Example | Before | Now |
|---|---|---|
| One question under two ids, both accepted | 2 in one output, 1 in another | 1 in every output; the rows are counted apart, under their own name |
| दिन and दीन, two Hindi words | One question | Two |
| 500 accepted questions with no source, a second person only rejecting | 500 reviewed by 2 people; every F3 figure passed | 0 reviewed by 0; refused |
| `null` or `42` in place of a question | AttributeError | The item is named, and nothing is written |
| F3 and F6 both naming the dataset `''`, `mistake`, `123` or `false` | Agreed | Invalid evidence |
| `top_three_share` 90, `claim_support_share` 95, `disclosures` -1 | Passed | Invalid evidence |

- **Invalid is not missing.** A figure that cannot be true, or two that contradict each other, is named as invalid; one nobody gave is still
  *no evidence*. Each figure has its own unit in `gates.json`, so a share of 90 is refused and 90 days is not.
- **F6 gives its counts beside its shares**: 450 of 500 rather than 0.9. It counts only beside an F3 whose own checks hold.
- **`reviewers`** are the people whose acceptance a counted question rests on. Those who took part are listed apart, under that name.
- **Possible overlap** between development and held-out questions is reported for a person to settle.

How it was checked, beyond the cases written for it: each of 64 guards taken out of a copy in turn,
every one noticed by a test (`evidence/F10-P7-mutation.json`). Five were not at first; each now has a test that fails without it.

### Retrieval

A source used to be placed by its best relationship and its best passage. It is now placed, too, by all its matching passages together, and
a little by how much of the question its title holds. This only reorders what already verified, and only among sources the person asking
may open. Code Factory's evidence does not use it.

Measured on SQLite unless it says otherwise:

| | Before | Now |
|---|---:|---:|
| Benchmark: right source found, both databases | 16 of 16 | 16 of 16 |
| **Benchmark on PostgreSQL: in the first three / mean reciprocal rank** | 12 of 16 / 0.769 | **13 of 16 / 0.820** |
| Benchmark on SQLite: in the first three / mean reciprocal rank | 12 of 16 / 0.769 | 14 of 16 / 0.830 |
| Benchmark questions ranked lower, on SQLite | - | 0 |
| Development questions, in the first three | 426 of 448 | 440 of 448 |
| **Held-out questions, in the first three** | 584 of 672 (87%) | **628 of 672 (93%)** |
| Held-out questions, mean reciprocal rank | 0.764 | 0.843 |
| Planted evidence found for Code Factory | 100% | 100% |
| Time for one answer, middle / p95 | 7.4-7.7 / 13.9-16.5 ms | 8.1-8.3 / 16.0-17.2 ms |

- **What got worse.** Of the held-out questions 191 rank higher and 36 lower; 46 come into the first three and 2 drop out. Questions made from
  one open line fell slightly (mean reciprocal rank 0.876 to 0.871), and so did the operations documents (0.826 to 0.824).
- **PostgreSQL gives 13, not 14.** Production runs PostgreSQL, so 13 is the figure to use. "Which risks are still open?" holds third place on
  SQLite by 0.00006, with three other sources within 0.0002; the two databases offer slightly different passages, and
  there it is sixth. The other fifteen rank the same on both. CI kept only PostgreSQL's totals before this pass, so question by question
  it cannot be compared with them. With
  PostgreSQL's word matching simulated here, the held-out result is the same 628 of 672, at a mean reciprocal rank of 0.840.
- **A way to make both databases agree was tried and refused.** Reading every passage of a source, not the ones the search offers, gives the
  same order on both, at 13 of 16, and ranks the development questions slightly lower (0.927 to between 0.919 and 0.922).
- **How far to trust it.** Development and held-out questions are sampled from source text by rule: they compare one order with another and are
  not a quality figure. The sixteen were used as a guard while choosing, so neither 13 nor 14 of 16 is independent proof.
- **What blocks 15.** On PostgreSQL three questions are left: the one above, and two more. "How is login protected against credential stuffing?" comes fourth, behind three sources that also
  name credential stuffing, where only one is accepted: a reviewer has to say whether that is a miss. "How are API tokens issued and
  rotated?" comes fifth: the right document has one of the question's four words, so words cannot find it. Searching by meaning might; it
  needs the security owner's yes.
- **15 was reached and refused.** Giving titles more weight gets there, and puts 7 to 30 fewer of 448 development questions in the first three than
  the old order did. Matching neighbouring words took the benchmark down to 10. All of it is in `evidence/F11-retrieval-placement.json`.

### The incident queue

Incidents in view before anybody scrolls, full rows and compact rows, the same in Chrome and Edge:

| Window | Before | Now |
|---|---:|---:|
| 1920x1080 | 9 and 18 | 9 and 18 |
| 1366x768 | 3 and 9 | 3 and 9 |
| 1280x720 | 2 and 7 | 2 and 7 |
| 1366x768 at 125% (1093x614) | 1 and 3 | 2 and 7 |
| **1536x864 at 150% (1024x576)** | **0 and 2** | **1 and 6** |

On a short window the page no longer repeats the application's name and the explanation above its title, and the rest is closer together.
The setup link, the trail, help, filters, sort, priority, Preview and where the keyboard was are tested there, with a long application name
and in a wider font. Screenshots: [before](revalidation/evidence/desktop/E21-before-1024x576-full.png),
[now](revalidation/evidence/desktop/E21-after-1024x576-full.png), and compact [before](revalidation/evidence/desktop/E21-before-1024x576-compact.png),
[now](revalidation/evidence/desktop/E21-after-1024x576-compact.png). These are simulated window sizes: real Windows scaling, with people, is E11.

### The fourteen blocked gates

None moved: 0 of 14 met, 0 attested. Every one waits on a person, an approval, an account or a server:
[who, and what](revalidation/ACTION-REGISTER.md). Two of them cannot be hurried, so they should start first: D6 watches for 30 days and H5
runs for 4 to 6 weeks.

### Deploying and rolling back

- **No migration.** Graph answers may list their sources in another order; a saved version is not rebuilt.
- **A dataset can fail a check it passed**: one with a question that has no source, a blank author or domain, or the same question under two ids
  with different sources. The CarePath seed still passes, with 0 reviewed.
- **Evidence for F3 and F6 written before this has to be made again**, and approvals for those gates need new digests: criteria version 6. None exists.
- Rollback is the previous release. It reads the same files, and would count those questions again.

### Test expectations that changed

None was loosened. Fixtures for F6 now give counts beside shares; two assertions follow the new shape of what a placement returns; the
incident queue's test, which only asked that compact rows beat full ones, now has a minimum for each window; and
`test_a_question_naming_no_reference_follows_none` compared Code Factory's citations with chat's, whose order is now further from it, and
compares them with Code Factory's own order instead.

The scorecard's baseline is **higher than before this pass** for the three figures it improved, so that losing them fails the check: right source in
the first three 12 to 13, mean reciprocal rank 0.769 to 0.82, and the same with capability ranking on 0.847 to 0.896. The first two were
briefly 14 and 0.83 (see the final verification). No other figure in it changed. A failed check now names the questions it is about, and CI
keeps the whole scorecard from each database.

### Final verification

On this machine, in a clean copy (`evidence/Z6-final-gates.txt`): 4,164 tests OK with Chrome and Edge required, 72 skipped, none of them a
browser test; 60 desktop screens in each browser with no problem; 875 permission checks with no disclosure; the scorecard with no
regression against its raised baseline; migrations, lint and the production preflight clean.

CI run 49887827090 on `b271683`, read from its logs: **all seven jobs pass.** Commits after it change documents and evidence only.

| Job | Result |
|---|---|
| verify (SQLite, Chrome, coverage) | 4,165 tests OK, 68 skipped; 88% coverage; scorecard: no regressions |
| postgres (PostgreSQL 16, pgvector, Redis) | 36 role, isolation and vector tests OK, 1 skipped; then 4,165 tests OK, 15 skipped; scorecard: no regressions |
| desktop (Windows, Chrome and Edge required) | 54 tests OK, none skipped |
| recovery | 5 of 5 |
| mixed-load | Every objective held in every phase; burst p95 74-164 ms, straight after it 50-111 ms, on an assumed peak (`evidence/Z6-mixed-load-ci.json`) |
| audit, slo-rules | No known vulnerabilities; rules valid and alerts fire |

The run before it, 49881267165 on `96a9294`, failed the `postgres` scorecard: 13 in the first three against a baseline of 14. That baseline was
this pass's own, raised on SQLite's figures before PostgreSQL had been asked. It was lowered to what both databases reach, and no ranking was
changed to make the job pass.

Three tests of `test_factory_pack` still fail in the working folder, for the reason given in section 12: an uncommitted correction of CARE-412
that is not part of this pass.

### Compared with Run 9

| | Run 9 (`6cf7a2d`) | Now |
|---|---|---|
| Original 55 rows | 41 verified, 14 blocked | 41 verified, 14 blocked |
| **The fixed 108** | 92 verified, 2 reopened, 14 blocked | 92 verified, 2 corrected and waiting for confirmation, 14 blocked |
| The same, once F10 and P7 are confirmed | - | 94 of 108 (87.0%), and 94 of 94 engineering rows |
| External gates met | 0 of 14 | 0 of 14 |
| Right source found / in first three, PostgreSQL | 16 / 12 of 16 | 16 / **13** of 16 |
| Incidents in view at 1024x576, full / compact | 0 / 2 | 1 / 6 |
| Reviewed evaluation questions | 0 | 0 |
| Tests | 4,119 | 4,165 |

**Readiness is unchanged.** Section 6 stands: a restricted pilot with conditions, and a hold on departmental, enterprise and
multi-customer use. Once F10 and P7 are confirmed, no known engineering defect is open in the fixed 108.

## 14. Eighth pass: the tenth independent evaluation

Base `05c1001`, branch `run11-ui`. No migration and no new setting. Nothing paid for, no live system asked, and no review, approval, label or
measurement recorded on anybody's behalf. The evaluation accepted F11, E21, F12 and Z6, kept F10 and P7 open, and asked first for a desktop
whose change people can see. Environment for every local figure: Windows 11, 14 cores, 15.5 GB, Python 3.12, SQLite.

### What was asked, and what came of it

| Row | Expected | Found | Now |
|---|---|---|---|
| E22 | A redesign visible at 1366x768 and 1920x1080 | Little had changed in ten reviews | New look everywhere, new layout on the main pages: [figures](revalidation/run11-ui/figures.json) |
| F10 | A value that is not text is refused | 12 of 12 tries ended in a traceback | Corrected. **Verification pending**: somebody else has to confirm it |
| P7 | A part that cannot be one of its whole is refused | 450 of 500 with 0 of 80 held out was accepted | Corrected. **Verification pending**, as above |
| F13 | 15 of 16 in the first three on both databases | 13 on PostgreSQL, 14 on SQLite | **15 on both**, the same rank for every question |
| E23 | The queue keeps its rows at five sizes | 9/18, 3/9, 2/7, 2/7, 1/6 | 14/23, 5/13, 5/14, 3/12, 2/9 |
| Quality | 19 lint findings in the review tools | 19 | 0 |
| External gates | Stay visible, with nothing filled in | 0 of 14 met | 0 of 14 met |

### F10 and P7

`evidence/F10-P7-run11-before.txt` and `F10-P7-run11-after.txt` are the same tries on both revisions.

| Example | Before | Now |
|---|---|---|
| A question of `0` or `[]`, a domain of `false` or `{}`, through `check`, `--progress` and `--sheet` | TypeError, 12 of 12 | The item is named, "question must be text", and nothing is written |
| 450 of 500 right, with 0 or 29 of the 80 held out | Accepted | Invalid evidence: it leaves 450 or 421 of the other 420 |
| The same with 30 or 72 of the 80 | Accepted | Accepted |
| A part called `extra` | Accepted | Invalid evidence: only `dev` and `heldout` are defined |

Each of 75 guards was taken out of a copy in turn, and a test noticed every one (`evidence/F10-P7-run11-mutation.json`). The criteria are
version 7, so evidence and approvals for F3 and F6 would have to be made again. None exists.

### Retrieval

PostgreSQL and SQLite gave different answers because the order used the passages each database's search had offered. It now uses the text that is
read anyway to check the citations, so both give the same order. A source is placed by its best line, its best passage, the whole of it, how much of it
is about the question, and the share of the question its title holds. It still only reorders what verified, among sources the person may open.

| | Before | Now |
|---|---:|---:|
| Right source found, both databases | 16 of 16 | 16 of 16 |
| **PostgreSQL: in the first three / mean reciprocal rank** | 13 of 16 / 0.820 | **15 of 16 / 0.849** |
| **SQLite: in the first three / mean reciprocal rank** | 14 of 16 / 0.830 | **15 of 16 / 0.849** |
| Development questions, in the first three / mean reciprocal rank | 440 of 448 / 0.927 | 440 of 448 / 0.920 |
| Held-out questions, in the first three / mean reciprocal rank | 628 of 672 / 0.843 | 640 of 672 / 0.857 |
| Held-out questions, found at all | 664 | 663 |
| Planted evidence found for Code Factory, which does not use this order | 100% | 100% |

Ranks on both databases, question by question: 1 1 1 1 1 1 1 3 2 1 1 4 1 1 1 2. Before, PostgreSQL gave 1 1 1 1 1 1 1 4 2 1 1 5 1 1 1 6.

- **What got worse.** Of the held-out questions 55 rank higher and 12 lower; 15 come into the first three and 3 drop out; one is no longer found.
  Of the development questions 21 rank higher and 21 lower.
- **How far to trust it.** The choice was made on the development half and the held-out half was read once, after it. The sixteen were the guard, for
  the second pass running, so 15 of 16 is not independent proof. Nobody has reviewed them.
- **What is left.** "How are API tokens issued and rotated?" is fourth: the right document has one of the question's four words.
- **Guarded on each database.** The baseline was raised to 15 and 0.849 after PostgreSQL had been asked, and CI checks each database against it.
  CI keeps the ranks by question from both, also when it passes.

### The desktop

RUN11_UI_COMPARISON.md has the pictures, the figures, the clicks and what stayed as it was. It and its pictures, all of made-up records, stay out of
this public repository until publishing them is agreed; [the figures](revalidation/run11-ui/figures.json) are here. Four faults were found on the way:

- **Records with a colon in their title** lost their number, status and priority on Tickets (E25). An old fault, in how the header is read.
- **Four tables hid a control** past their right edge at laptop widths, where the old check could not see it. The check now can.
- **Linux's wider font hid more**, which CI found twice. Every screen is now held to a font that wide on any machine.
- **Chat scrolled on past its end**, by 646 px once it held a few answers: labels only a screen reader hears were placed against the page. Every
  screen is now held to ending where its content ends.

What it costs: an owner's Overview 2 to 12 ms more and no query; a viewer's 8 to 15 ms and five queries more, at 1 application and at 500 alike.

### The fourteen blocked gates

None moved: 0 of 14 met, 0 attested. Every one waits on a person, an approval, an account or a server: [who, and what](revalidation/ACTION-REGISTER.md).

### Deploying and rolling back

- **No migration.** Run `collectstatic` and restart, as after any change to `static/`.
- Graph answers may list their sources in another order; a saved version is not rebuilt.
- Rollback is the previous release. Removing `static/enterprise.css` alone is not enough, because the pages' markup changed with it.

### Test expectations that changed

None was loosened.

- `LEAST_ROWS`, the queue's floors, went up at all five sizes, to the ones this evaluation asked for: from 7/16, 2/7, 1/5, 1/3 and 1/3
  to 9/18, 3/9, 2/7, 2/7 and 1/6.
- `test_workbench` looked for an application's sections in a bar across the page, and for none of them in the side menu. They are in the side menu now.
- `test_shortcuts` counts the Overview's rows where it counted its cards.
- `test_passage_placement` held that the order falls back to lines alone until every source has passages. The order no longer depends on passages, so the
  test is replaced by one that holds both databases' candidates to the same order.
- `test_web_processes` waits 70 ms before it asks for at least 45, where it waited 50: Windows tells the time in steps of 16 ms, and it failed once.
  The 45 stands. The chat test waits for a scroll to end, where one equal reading was enough.
- `test_hidden_sources_steer_nothing` asked the passage ranking that is gone; it asks the order that replaced it, for the same two people.

### Final verification

On this machine, in a clean copy (`evidence/Z7-final-gates.txt`): 4,186 tests pass with 74 skipped, the scorecard has no regressions, and 75 of 75 guards are noticed when taken out.

CI run [50015255710](https://github.com/ajitk15/digitalbrain/actions/runs/50015255710) on `303f801`: **all seven jobs pass.** Commits after it change documents and pictures only.

| Job | Result |
|---|---|
| verify (SQLite, Chrome, coverage) | 4,186 tests, 70 skipped, 88% coverage; scorecard: no regressions |
| postgres (PostgreSQL 16, pgvector, Redis) | 36 role, isolation and vector tests, 1 skipped; 4,186 tests, 17 skipped; scorecard: no regressions |
| desktop (Windows, Chrome and Edge required) | 56 tests, none skipped |
| recovery | Passed |
| mixed-load | Every objective held in every phase: 3,272 requests offered, 0 failed. The traffic is still an assumption |
| audit, slo-rules | No known vulnerabilities; rules valid and alerts fire |

Two earlier runs of this branch failed, [50000431241](https://github.com/ajitk15/digitalbrain/actions/runs/50000431241) and
[50004770032](https://github.com/ajitk15/digitalbrain/actions/runs/50004770032): Linux's wider font hid a table's last column, put a phone's tabs 2 px too low, and cut
"In Progress" in the compact queue. All three were faults of the new pages, and were corrected there. No limit was moved.

### Compared with Run 10

| | Run 10 (`05c1001`) | Now |
|---|---|---|
| Original 55 rows | 41 verified, 14 blocked | 41 verified, 14 blocked |
| The fixed 108 | 92 verified, 2 pending, 14 blocked | The same |
| **The fixed 112** | 96 verified, 2 pending, 14 blocked | The same |
| The same, once F10 and P7 are confirmed | - | 98 of 112 (87.5%), and 94 of 94 engineering rows of the 108 |
| External gates met | 0 of 14 | 0 of 14 |
| Right source in the first three, PostgreSQL / SQLite | 13 / 14 of 16 | **15 / 15** of 16 |
| Incidents in view at 1024x576, full / compact | 1 / 6 | 2 / 9 |
| Reviewed evaluation questions | 0 | 0 |
| Tests | 4,165 | 4,186 |

**Readiness is unchanged.** Section 6 stands: a restricted pilot with conditions, and a hold on departmental, enterprise and multi-customer use.
E11, whether people find this desktop better, is still to be asked.

## 15. Ninth pass: the eleventh independent evaluation

Base `02f283a`, on `main`. No migration and no new setting. Nothing paid for, no live system asked, and no review, approval, label or
measurement recorded on anybody's behalf. The evaluation confirmed F10 and P7, accepted the eighth pass's six rows, and asked first for a fault
it had found: a question typed on a home went into an address before anybody sent it. Environment for every local figure: Windows 11, 14 cores,
15.5 GB, Python 3.12, SQLite.

### What was asked, and what came of it

| Row | Expected | Found | Now |
|---|---|---|---|
| F10, P7 | Confirmed by somebody other than their author | Confirmed by the evaluation's own replay | **Verified** |
| E26 | Unsent words are in no address | In the request, the referrers after it and the final address | In none. **Verification pending**: somebody else has to confirm it |
| E27 | An application counted once | 13 of 12, and 6 | 8, and 5 |
| E28 | A draft's button and its result stay together | Apart in 15 of 20 tries | Together in all 20 |
| G14 | The Overview's extra cost explained | 5 queries and 15 ms more for a viewer | 4 queries and 7 ms more |
| F14 | The lower ranks explained, one fresh evaluation | Twelve lower, one of them lost | Explained. No ranking change |
| External gates | Stay visible, with nothing filled in | 0 of 14 met | 0 of 14 met |

### The question nobody had sent

The box on an application's home was a form that put its words in the address Chat opened at. They were in the browser's history, in a copied
link, and in any log that keeps addresses. The box now posts them to a page of its own, which draws Chat with the words in the composer.

- The button says **Open in Chat**, and the line beside it that nothing is sent until Send.
- Access is asked again when the words arrive. Nothing is written, counted or sent to a model before Send, and Send asks once.
- It works with script off. With script on, the address is put back to a new chat's.
- Refreshing Chat before Send drops the words, on purpose: keeping them would mean storing them.
- A link that fills Chat's composer now does so only with one of the page's own suggestions.

### The desktop

Figures are applications in view before scrolling, for somebody with twelve (`evidence/E27-application-count.json`).

| | `05c1001` | `02f283a`, as recorded | `02f283a`, corrected | Now |
|---|---:|---:|---:|---:|
| 1920x1080: distinct applications | 3 | 13 | **8** (5 links, 8 rows) | 8 |
| 1366x768: distinct applications | 0 | 6 | **5** (5 links, 1 row) | 5 |
| 1366x768, somebody with one application | 0 | 0 | **1** | 1 |

- **The redesign is untouched.** Over all 72 pictures every figure is what it was, but for one line that wrapped with the time of day.
- **Versions.** "Check and publish" and "Warnings" are on one line. At 1093 and 1024 px an action used to be past the table's edge in every
  try; below 1200 px the table now leaves out two counts that the version's own pages show.
- **The Overview's cost.** Profiled first. A viewer was read what had moved at each application's origin, which only an owner or contributor is
  told: that query is gone. What is left over the old page, 7 ms and 4 queries at 500 applications, reads the new Knowledge column and the last
  questions. An owner's page differs by less than the same code differs from itself.

### Retrieval

Nothing in the ranking changed. `evidence/F14-retrieval-per-question.json` names every question.

- **The twelve.** In six the best line ranked high and the rest of its document is about something else: the order reads the document three ways and
  the line once. The one lost is one of these: second by its line, nineteenth by what its document is about. In five it was the reverse, and in one
  the two were level. Eleven are still cited.
- **Two ideas, neither taken.** Counting the line more lost more than it won. Counting words that stand side by side helped the questions
  made that way and put a benchmark question lower.
- **The token question**, "How are API tokens issued and rotated?", fourth. Its document holds one of the question's four words; the three ahead hold
  two or three. On fresh questions built like
  that, the right document is found 46 times in 128 and is in the first three 22 times. Words cannot close that gap. Matching by meaning might:
  it needs a credential or a local model, and was not measured.
- **A fresh evaluation**, read once, after all of that: in the first three 627 to **646** of 672, found 662 and 662, mean reciprocal rank 0.852 to
  **0.868**; 62 higher, 12 lower. These are sampled by rule from the same documents. They show the choice was not fitted to the first sample, and
  say nothing about answers: that is F3 and F6.

### The fourteen blocked gates

None moved: 0 of 14 met, 0 attested. Every one waits on a person, an approval, an account or a server: [who, and what](revalidation/ACTION-REGISTER.md).

### Deploying and rolling back

- **No migration.** Run `collectstatic` and restart, as after any change to `static/`.
- A bookmark of Chat with somebody's own words after `?q=` opens an empty composer.
- Rollback is the previous release.

### Test expectations that changed

None was loosened.

- `test_a_starter_fills_the_composer` opened Chat with words of its own in the address. Those are ignored now, so it uses a suggestion the page offers.
- The gallery's `applications_whole` is gone. `applications_in_view` counts distinct applications, with four figures for how they are drawn.

### Final verification

On this machine (`evidence/Z8-final-gates.txt`): 4,216 tests OK in a clean copy with Chrome and Edge required, 70 skipped; 110 desktop screens in
each browser with no problem; 875 permission checks with no disclosure; the scorecard with no regression; migrations, lint and the production
preflight clean.

CI run [50103156012](https://github.com/ajitk15/digitalbrain/actions/runs/50103156012) on `86e39e4`: **all seven jobs pass.** Commits after it change
documents and evidence only.

| Job | Result |
|---|---|
| verify (SQLite, Chrome, coverage) | 4,216 tests, 70 skipped, 88% coverage; scorecard: no regressions |
| postgres (PostgreSQL 16, pgvector, Redis) | 36 role, isolation and vector tests, 1 skipped; 4,216 tests, 17 skipped; scorecard: no regressions, 16 of 16 found, 0.849 |
| desktop (Windows, Chrome and Edge required) | 80 tests, with the draft tests among them now |
| recovery | Passed |
| mixed-load | Every objective held in every phase: 3,272 requests offered, 0 failed. The traffic is still an assumption |
| audit, slo-rules | No known vulnerabilities; rules valid and alerts fire |

### Compared with Run 11

| | Run 11 (`02f283a`) | Now |
|---|---|---|
| Original 55 rows | 41 verified, 14 blocked | 41 verified, 14 blocked |
| The fixed 108 | 92 verified, 2 pending, 14 blocked | **94 verified**, 14 blocked |
| The fixed 112 | 96 verified, 2 pending, 14 blocked | **98 verified**, 14 blocked |
| The fixed 118 | 102 verified, 2 pending, 14 blocked | **104 verified** (88.1%), 14 blocked |
| External gates met | 0 of 14 | 0 of 14 |
| Right source in the first three | 15 of 16 | 15 of 16 |
| Reviewed evaluation questions | 0 | 0 |
| Tests | 4,186 | 4,216 |

**Readiness is unchanged.** Section 6 stands: a restricted pilot with conditions, and a hold on departmental, enterprise and multi-customer use.
Before anybody types sensitive questions, somebody other than its author confirms E26.

## 16. Tenth pass: the twelfth independent evaluation

Base `9a072e5`, on `main`. No migration and no new setting. Nothing paid for, no live system asked, and no review, approval, label or
measurement recorded on anybody's behalf. The evaluation confirmed E26, accepted the ninth pass's six rows, and asked first for what the pages
say about an unsent question to be exact. Environment for every local figure: Windows 11, 14 cores, 15.5 GB, Python 3.12, SQLite.

### What was asked, and what came of it

| Row | Expected | Found | Now |
|---|---|---|---|
| E26 | Confirmed by somebody other than its author | Confirmed by the evaluation's own probe | **Verified** |
| E29 | The pages say where a draft goes, and what a refresh does | "Nothing is sent until you press Send there" | Home says Open in Chat sends it here; Chat says a refresh clears it |
| E30 | No log or trace keeps an unsent draft, on success or refusal | One log line had been checked | None does, eight ways, under both servers. A deployment's proxy is still to be checked |
| G15 | Where the Overview's time goes at 500 applications | Unexplained | Building rows, not asking for them |
| F15 | Draws of questions that can be told apart | The same names in both | Fingerprinted: 10 of 672 shared |
| External gates | Stay visible, with nothing filled in | 0 of 14 met | 0 of 14 met |

### What the pages say about a question nobody has sent

- Home's line is now "Open in Chat sends your draft to Digital Brain to edit. Press Send there for an answer." The evaluation's own sentence
  said the same in more words; this one stays on one row at 1366 pixels.
- A question brought from Home is now marked in Chat: "Not asked yet: refreshing this page clears your draft." It goes when Send is pressed.
  Without script a refresh offers to send the form again instead, so the line is not shown.
- Both are read out with their box by a screen reader.
- Pictures before and after, in Chrome and Edge at every size the gallery takes: no measured figure changed. They are kept out of this public
  repository.

### What a server keeps of it

The real server is started under each web server with tracing and metrics on, and a marked draft is posted eight ways: shown, no token, no
access, Chat off, signed out, too many fields, too large, and an unexpected error. Its output, event log, database, sessions and everything it
exported are then read. **The marker is in none.** The check was itself checked by keeping the draft on purpose: printed, logged, traced and put
in a session. The session was missed at first, because sessions are packed; the test now unpacks them.

This covers the application. **A proxy or log collector in front of a deployment is not covered**: it takes five minutes and a made-up marker on
staging ([how](deploy/README.md#5-watching-it)), and nobody has done it.

### Where the Overview's time goes

One person with 500 applications, medians of 25 (`evidence/G15-overview-where-time-goes.json`). Parts overlap, so they do not add up.

| | Owner, 100 | Owner, 500 | Viewer, 100 | Viewer, 500 |
|---|---:|---:|---:|---:|
| Queries | 88 | 88 | 76 | 76 |
| Rows read | 804 | 4,004 | 334 | 1,534 |
| In the database, ms | 5 | 13 | 4 | 8 |
| Reading and building rows, ms | 33 | 97 | 23 | 61 |
| Template, ms (most of it the side menu) | 13 | 27 | 12 | 27 |
| Whole page, ms | 79 | 195 | 58 | 115 |

- The queries stop growing at 100 applications; the rows do not. An owner's page grows by about 0.3 ms for each application.
- Half of an owner's rows, and nearly all of a viewer's, are applications and grants: that is the permission filter itself.
- Nothing was changed. 195 ms for one person with 500 applications is inside any page budget here, and a change would need the paired control.
- The same benchmark as the evaluation's (`bench_overview`, 30 requests a page): owner 281 ms and viewer 141 ms at the median with 500, where it
  measured 235 and 141. Two sessions, one busier; the paired comparison is G14.

### Retrieval

Nothing in the ranking changed, and every one of the 1,344 recorded ranks came out the same.

- **The two draws are different questions.** 10 of 672 have the same words, 7 the same text. They are drawn from the same 24 sources, so they
  test wording, never other documents. Each draw's name, a fingerprint of every question and the digest of every source are in
  `evidence/F15-retrieval-draws.json`.
- **The older order is not quite repeatable.** It breaks ties by the order the database returns rows, so its mean reciprocal rank moves between
  0.849 and 0.852 from run to run. The order in use has no such ties.

| Tracked question | Run 9's order | Now |
|---|---|---|
| "How are API tokens issued and rotated?" (benchmark) | 5 | 4 |
| A passage of the non-functional requirements (the newer draw) | 8 | Not found |
| A phrase of the user stories (the first draw) | 3 | Not found |

Nothing was tuned on them. Whether another source also answers the first is the knowledge owner's question, and is in the
[action register](revalidation/ACTION-REGISTER.md).

### The fourteen blocked gates

None moved: 0 of 14 met, 0 attested. Missing, once: named owners, an approval system, a staging deployment, approved test tenants, reviewed
questions, a budget, and people for the usability sessions and the pilot: [who, and what](revalidation/ACTION-REGISTER.md).

### Deploying and rolling back

- **No migration.** Run `collectstatic` and restart, as after any change to `static/`.
- Rollback is the previous release.

### Test expectations that changed

None was loosened.

- The wording test asked for "until you press Send". It now asks for both halves of the new sentence and refuses the old.
- `test_the_newest_documentation_of_the_named_repository_is_measured` wrote two records and asked for the newer. Windows' clock can stand still for
  15 ms, so now and then both had one time and either could come first. The first is now a minute older. With a clock held still the old test fails
  and the new one passes.

### Final verification

On this machine (`evidence/Z9-final-gates.txt`): 4,220 tests OK in a clean copy with Chrome and Edge required, 70 skipped; 110 desktop screens in
each browser with no problem; 875 permission checks with no disclosure; the evaluation's own probe passing in both browsers; the scorecard with
no regression; migrations, lint and the production preflight clean.

That was the second full run. In the first, two tests did not pass: the clock-dependent one above, and a graph that took over 15 seconds to settle
while Windows was installing updates. It settles in 4, and has passed six times since; the updates are the likely cause, not a proved one.

CI run [50142601242](https://github.com/ajitk15/digitalbrain/actions/runs/50142601242) on `f3ae8e7`: **all seven jobs pass.** Commits after it change
documents and evidence only.

| Job | Result |
|---|---|
| verify (SQLite, Chrome, coverage) | 4,220 tests, 70 skipped, 88% coverage; scorecard: no regressions, 16 of 16 found, 0.849 |
| postgres (PostgreSQL 16, pgvector, Redis) | 36 role, isolation and vector tests, 1 skipped; 4,220 tests, 17 skipped; scorecard: the same figures |
| desktop (Windows, Chrome and Edge required) | 82 tests |
| recovery | Passed |
| mixed-load | Every objective held in every phase: 3,272 requests offered, 0 failed. The traffic is still an assumption |
| audit, slo-rules | No known vulnerabilities; rules valid and alerts fire |

### Compared with Run 12

| | Run 12 (`9a072e5`) | Now |
|---|---|---|
| Original 55 rows | 41 verified, 14 blocked | 41 verified, 14 blocked |
| The fixed 108, 112, 118 | 94, 98, 104 verified | 94, 98, 104 verified |
| **The fixed 124** | 110 verified (88.7%) with the evaluation's own confirmation of E26, 14 blocked | **110 verified (88.7%)**, 14 blocked |
| External gates met | 0 of 14 | 0 of 14 |
| Right source in the first three | 15 of 16 | 15 of 16 |
| Queries on the Overview at 500 applications, owner and viewer | 88, 76 | 88, 76 |
| Reviewed evaluation questions | 0 | 0 |
| Tests | 4,216 | 4,220 |

**Release recommendation: keep the controlled desktop pilot, and hold broad enterprise release.** Section 6 stands. Nothing engineering can do
here closes one of the fourteen. Before people type sensitive questions in the pilot, whoever runs it checks its proxy's logs with a marker.
