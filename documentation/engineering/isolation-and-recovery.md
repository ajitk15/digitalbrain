# Isolation and recovery: what is proved, and what is left to whoever runs it

This answers §7.3 and §7.4 of `DIGITAL_BRAIN_REVIEW.md` as far as code can. It covers
three things:

- what the tests now prove about one application reading another's rows;
- how a restored database is checked;
- what still belongs to the people running the infrastructure.

## Isolation

The platform keeps applications apart in two layers.

1. **The code.** Every view resolves its application through `policy.application_for`
   and filters by it. Agent tools are bound to one application before a run starts.
2. **The database.** PostgreSQL row-level security on every table with a required
   application (`tenancy.py`, migration 0091). The platform connects as a role that can
   only touch rows (`database_roles.py`).

### What the tests prove

`platform_core/tests/test_isolation.py` builds its fixture to be as confusable as
possible:

- two organizations named alike all the way down: organization, portfolio, product and
  application;
- the same source text in each, so the same digest;
- a second application beside the first in one organization.

| Claim | Layer | Where it runs | Test |
|---|---|---|---|
| Keyword retrieval answers from its own application only | code | both | `test_retrieval_answers_from_its_own_application_only` |
| A graph built from identical text names its own sources, through the per-process fragment cache; graph answers cite only them | code | both | `test_graph_answers_and_built_graphs_name_their_own_sources` |
| The Check sources cache is keyed by application | code | both | `test_the_source_check_cache_is_keyed_by_application` |
| Vectors with the same digest stay with their application, cached matrix included | code | both | `test_a_vector_with_the_same_digest_stays_with_its_application` |
| Portfolio search never reaches another organization, even when asked by portfolio id | code | both | `test_portfolio_search_never_reaches_another_organization` |
| Another organization's pages, export and records read as not found, including its record under one's own application | code | both | `test_another_organizations_rows_read_as_not_found` |
| Bound to one application, **every** secured table holds no other application's row, the sibling in the same organization included | database | PostgreSQL | `test_every_secured_table_reads_only_the_bound_application` |
| A failed step leaves its connection unbound, and the next step sees only its own rows | database | PostgreSQL | `test_consecutive_steps_on_one_connection_inherit_nothing` |
| A write that moves a row to another application is refused | database | PostgreSQL | `test_a_write_for_another_application_is_refused_even_by_its_twin` |
| **The real runtime role**, made by `database_roles.ensure` and signed in through the ORM with committed rows, reads and writes only its bound application | database | PostgreSQL, superuser to make the role | `RuntimeRoleIsolationTests` |
| A reconnect inside a bound block stays bound | database | PostgreSQL, as the runtime role | `test_a_reconnect_inside_a_bound_block_stays_bound` |

The PostgreSQL tests skip on SQLite, as the earlier tenancy tests do, and run in CI's
PostgreSQL 16 job.

### The defect this found

A binding is a session setting (`set_config(..., false)`). `tenancy.bound()` read it from
the Django connection wrapper, and the wrapper outlives a session. If a connection closed
and reopened inside a bound block, the new session had nothing set. That can happen
through `close_old_connections`, a failed health check or an explicit close. The rest of
the block then read every application's rows, while `bound()` still named one
application. It failed open.

The fix is `tenancy.rebind`, called from a `connection_created` receiver
(`apps.keep_tenant`): every new session of a bound wrapper is bound again before it is
used.

### Contexts that run unbound, by design

None of these is reached with a request's application binding. Each is either
authorized on its own or reads only what its caller already may.

| Context | Why it is unbound | What authorizes it |
|---|---|---|
| Management commands, migrations, `apply_migrations` | operator tools on the host | access to the host |
| A lane choosing its next row (`jobs.claim`, `document_worker`, the run, triage, review and index lanes) | finding work reads every queue | binds to the claimed row's application for the step (`tenancy.scoped`) |
| The maintenance lane's sweeps (retention, leases, rescans, vector fill, partitions) | each sweep is per table, not per application | nothing a person asks for; counts are logged, never rows |
| Platform administration (`console.py`, Structure) | the operator's view of the tree | `is_platform_admin`, and an authenticator app is required (a demonstration or development may put it off for a session); it shows names, states and counts only, and opens no application |
| The overview and Attention | lists the person's own applications | `policy.applications_for` |
| Portfolio search | across the person's applications | `applications_for` plus `access(..., "knowledge")`, each searched under `tenancy.scoped`, audited with counts |
| Sign-in, SSO, SCIM | before an application exists in the request | their own authentication |
| Tables in `tenancy.UNSCOPED` (grants, features, logos, gateway admissions, invitations) | read across applications by design | the reason is written beside each in `tenancy.py` |

### Still open

These need people or customers, not code:

- independent security assurance before more than one customer shares a deployment;
- tenant-specific encryption keys, where a customer requires them;
- load tests of concurrent requests from two tenants on production hardware.

## Recovery

`manage.py verify_restore` (`restore_check.py`) checks the database the platform is
running on. It writes nothing and calls no model.

**Consistency checks.** Any failure fails the command:

- every migration is applied;
- every source's digest is the SHA-256 of its text, retired sources included;
- graph rows read back exactly as their JSON;
- every published version loads;
- every original file that is kept is in the store and hashes to its upload. A bucket
  that does not answer is reported as unanswered, never as missing;
- on PostgreSQL, the audit partitions are made ahead.

**Comparison with the source system.** `--record manifest.json` writes numbers and
fingerprints, never text:

- counts of applications, users, grants, sources, documents, graph versions, audit
  events and receipts;
- fingerprints over source ids and digests, over the published version numbers, and over
  original files' SHA-256;
- how many benchmark questions the published versions answer;
- how many applications cannot read their model credential or masking key;
- the newest audit event, source and receipt.

`--compare manifest.json` fails on any difference. The one exception is fewer unreadable
secrets, which is not a loss.

**Output.** The command prints the recovered data point (the newest rows) and its own
elapsed time. Queued work is reported, not judged: a job a dead process held is put back
by the maintenance lane when its lease ends.

### A restore drill

1. When the backup is taken, on the live system:
   `manage.py verify_restore --record /backups/<date>/manifest.json`.
   Keep the manifest beside the backup. It holds no content.
2. Restore the database, the originals (the `app-runtime` volume, or the bucket) and the
   secret directory into an isolated environment.
3. Run `apply_migrations`, then
   `manage.py verify_restore --compare /backups/<date>/manifest.json`.
4. Record the elapsed time from step 2 to a clean step 3 as the recovery time, and the
   printed newest rows against the incident time as the recovery point.
5. Sign in, open an application, ask a question and run one queued job. These are the
   review's "application access, retrieval and queued work"; the command has already
   checked integrity, publication and the benchmark.

### Left to whoever runs the infrastructure

The review's targets (99.9% availability, recovery time 60 minutes, recovery point
15 minutes) depend on infrastructure this repository does not run:

- PostgreSQL high availability and point-in-time recovery;
- encrypted, automated backups of the database, the originals and the secret directory;
- Redis, which holds copies in transit only, so losing it costs live streams, not
  records;
- deployment rollback;
- a staging drill that kills components.

`deploy/README.md` says the same under "What is not covered here". This command is how a
drill shows it worked.
