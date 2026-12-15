# Assurance pack for an independent assessment (H6)

For a security assessor and a privacy officer. It says what to test, what is claimed, where each
claim is held by an automated test, and what is known to be weak. **Engineering wrote it, so it is
a starting point, not an assessment.**

## Scope to agree

The web application, its API (`/api/v1/`), the MCP endpoint, SCIM provisioning, the worker and
sandbox containers, and the deployment in `docker-compose.yaml` with `docker-compose.scale.yaml`.
Out of scope unless asked: the model providers, Jira, ServiceNow, SharePoint and GitHub themselves.
Test in staging with synthetic data. Production data must not be used.

## What is claimed, and what holds it

| Claim | Where | Held by |
|---|---|---|
| No grant means the application does not exist (404, not 403) | `policy.application_for` | `test_security`, `test_disclosure_matrix` |
| A record the source system closes to somebody is not shown, counted, cited, exported or handed to a model for them | `KnowledgeEntry.objects.visible_to`, `permissions.permitted` | `test_disclosure_matrix`, `test_permissions`, `test_serviceops_permissions` |
| What was learned from a record keeps that record's audience | `learning`, the audience rule | `test_derived_audience` |
| A record whose access cannot be checked closes to everyone after 72 hours or less | `permissions.EXPIRES_HOURS` | `test_permission_refresh`, `test_open_gates` |
| One tenant's query cannot read another's rows even when the code forgets its filter (PostgreSQL) | `tenancy`, migration 0091 | `test_isolation`, `test_tenancy` on PostgreSQL |
| The platform's database role can only touch rows | `database_roles` | `test_database_roles` on PostgreSQL |
| A user-supplied address cannot reach an internal host | `fetching` | its tests, `test_link_sources` |
| Secrets are files, never in the database, a page, a log or an audit detail | `configuration.read_secret`, `secrets` | `test_managed_credentials` |
| The browser runs no inline script and calls no other origin | `middleware` | `test_security` pins the exact policy |
| Agents read only, within one application and one person's access | `agent_runtime` | `test_agent_harness`, the scorecard's probes |
| Every citation is verified against its live source | `graph_ai`, `workbench` | the scorecard: 100% |
| Uploads are scanned, and an unscanned one is refused (production) | `processing` | its tests |

## Where to press

- **Derived data**: summaries, learned records, stored reports, exports, the graph drawing, error
  messages, counts and timing. Twice a disclosure was found here that the matrix did not yet cover.
- **Prompt injection** through an imported ticket, document, repository or outside MCP server. Text
  that looks like instructions is tagged and counted, **not refused**.
- **Revocation** while a session, an answer stream, a worker job and a stored conversation are open.
- **A service account's reach**: everything a classified-as-shared connector imports is visible to
  every member of that application. That is an owner's audited statement, not a check.
- **The sandbox**: document converters, OCR, git and the Claude CLI over outside content.
- **Cross-tenant** through the four tables read across applications (`tenancy.UNSCOPED`).
- **Server-side request forgery** past `fetching`, including DNS changes and redirects.
- **The administrator**: what one platform administrator alone can disable or delete.

## Known weaknesses, stated

1. SharePoint and ServiceNow are read with one account; per-person access is not built (A9).
2. Masking and the personal-data scan find labelled patterns only. They are minimization, not
   de-identification; graph versions and chat history keep what they already held.
3. One person may approve their own change unless `allow_self_approval = false`. It is in the audit.
4. The hosted demonstration runs production transport and database security but allows a reset and
   writing into local folders. It is not a production configuration.
5. Encryption at rest, backups, network policy and log shipping belong to the deployment.
6. No live model call has been assessed (F6).

## For the privacy officer

| Question | Answer |
|---|---|
| What personal data is held? | Accounts (name, email), questions and answers, audit events, whatever imported documents and tickets contain |
| Who receives it? | The model provider an owner configures, for the purposes switched on in AI settings. Each call has a receipt |
| How is it limited? | Masking before storage (off by default), restriction of a source, per-person access, a budget |
| How long? | Audit trail and receipts: kept until a window is set, and never under six years and 400 days. Chat: the application's own retention setting |
| How is it erased? | A conversation by its owner; an application by an administrator, leaving names in audit events and receipts. A single person's data across applications has **no one-click erasure** |
| Where is it processed? | Wherever the deployment and the chosen provider are. Decide both before the pilot |

Decisions needed: lawful basis and notice to staff, the provider's data-processing terms and region,
whether masking is mandatory, the chat retention period, and how an erasure request is handled.

## What to hand over

Read access to this repository; a staging URL; accounts for an owner, a contributor, a viewer, a
member of a second organization and a platform administrator; one enforcing Jira connector with two
people who may open different issues; and the latest CI run.

## What comes back

A report with each finding's severity and evidence, and `H6-assurance.json`:
`{"open_critical": 0, "open_high": 0, "privacy_review_complete": true}`. Retest after fixes by the
same assessor. **No critical or high finding may be open at go-live.** Accepting a medium one needs a
name and a date.
