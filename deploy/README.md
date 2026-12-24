# Deploying Digital Brain to Coolify

For `srv1874861.hstgr.cloud` (200.141.11.23), serving `ajitconnect.in`.

## Hosted demo on this VPS

This deployment replaces the local demo. Unless
`DIGITAL_BRAIN_MODE` says `enterprise` (next section), both Compose configurations
select the Dockerfile's `demo` target and run every application service as a
demonstration. The entrypoint renders `mode = "production"` with
`demonstration = true`: demo reset, local Code Factory delivery/tests and the
ServiceOps test workbench are enabled while TLS, secure cookies, scanning and
the restricted database role remain enabled. Code Factory, ServiceOps triage,
code review, code documentation, document review and gap analysis also read further
with their read-only tools (`code_factory_agent_tools`, `serviceops_triage_agent_tools`,
`code_review_agent_tools`, `code_docs_agent_tools`, `document_review_agent_tools`,
`gap_analysis_agent_tools`),
which spends more per run through the same budget; `DIGITAL_BRAIN_DEMO_AGENT_TOOLS=0`
leaves them off. A plain production deployment leaves them off until `factory_pack`,
`triage_pack`, `review_pack`, `docs_pack`, `document_review_pack` and `analysis_pack`
show they clear
the bar. The same block runs Claude agents with an API key through the Messages API
(`claude_messages_agents`) and lets them read their repeated prefix from the prompt
cache (`claude_prompt_caching`). A mounted configuration wins;
update an existing mounted file using `production.example.toml` if applicable.

The image contains the demo documents, CarePath source, a locked Linux
CarePath test environment, Playwright and Chromium. The migration/all-in-one
container seeds `demo-workspace` once at `/var/lib/digitalbrain/demo/carepath`.
Redeploys update the image's test environment and preserve edits to that source.
Back up this volume with the database; do not delete it to upgrade the image.
The ServiceOps workbench runs its fixed suites in a disposable SQLite database
with its own configuration and signing key, without live provider credentials.

### Demo or enterprise

One variable decides it for every service. Set it where the deployment keeps its
variables (in Coolify, the resource's Environment Variables, available at both build
time and run time) and deploy again. Unset, it is `demo`.

| | `DIGITAL_BRAIN_MODE=demo` | `DIGITAL_BRAIN_MODE=enterprise` | Set on its own |
|---|---|---|---|
| Reset an organization | On | Off | No |
| Code Factory writes into a server folder and runs its tests | On | Off | No |
| Shared connector credentials | Read | Not read | No |
| Six agents read further with tools (costs more) | On | Off | `DIGITAL_BRAIN_DEMO_AGENT_TOOLS=0` turns them off in a demo |
| An author may approve their own plan | Yes | No: two people | `DIGITAL_BRAIN_SELF_APPROVAL=1` or `0` |
| Source permissions checked again / believed at most | 24 / 72 hours | 12 / 24 hours | `DIGITAL_BRAIN_PERMISSION_RECHECK_HOURS`, `DIGITAL_BRAIN_PERMISSION_EXPIRES_HOURS` |
| Sample documents, test tools and browser in the image | Yes | No | No |

On a developer's own Windows machine, `start-all.cmd -Mode enterprise` and `-Mode demo`
switch the same settings in `config/local.toml` and restart. It stays a development machine.

TLS, secure cookies, upload scanning and the restricted database role are on in both.
Administration → Settings shows what is in force. Any other value of the variable stops
the container, and so does `enterprise` beside `DIGITAL_BRAIN_DEMONSTRATION=1` or a
mounted configuration that says `demonstration = true`.

- **Working alone in enterprise mode**, nobody can approve your plans. Add a second person
  with approval rights or set `DIGITAL_BRAIN_SELF_APPROVAL=1`.
- **Switching keeps the data.** Going to `enterprise` removes no demo organization, and
  going back to `demo` lets an administrator reset whatever is there. For real data, deploy
  a separate project with its own volumes, `DIGITAL_BRAIN_HOSTS` and
  `DIGITAL_BRAIN_ORIGINALS_BUCKET` (empty keeps originals on the volume) instead of
  switching the demo.
- **Enterprise mode is settings, not an approval.** The gates in `revalidation/gates.json`
  still need their people and measurements.

After deploying in demo mode, create or refresh the demo from the app container:

```bash
docker compose exec app python scripts/rebuild_demo.py
```

Add `--ai` to build with the model (it asks at a console, and builds without AI
when nobody is there to agree to the charge), or `--no-ai`.

It creates ACME, CarePathDev, CarePathOps, `acmeadmin` and, if absent,
`siteadmin@db.com`. New accounts use a password prompted twice with hidden
input and checked against the platform password rules. Existing passwords and
privileges are preserved. The script never writes production configuration or
`.env`. The reset button is available to a **platform administrator** on the
organization screen and still requires the organization's exact name.

On the first run, missing credentials are reported. Sign in as the application
owner `acmeadmin` and use each application's Credentials screen to set
Claude (API key or setup token), OpenAI for embeddings,
Jira and ServiceNow. Review AI settings, then rerun the command to finish imports
and graph generation; this step makes the configured model calls. Credentials
already entered in the browser survive redeploys in `managed-credentials`.
The optional read-only `connector-credentials` volume accepts shared connector
files (`jira`, `servicenow`, `git_read`, `git_write`), owned by uid 10001 with
mode 0600. Per-application credentials take precedence. No shared file is needed
when the application's Credentials screen has been used. The developer's Claude
host login is never used by the VPS.

S3 originals still require `originals_access_key_id` and
`originals_secret_access_key` files in `platform-secrets`; verify those before
uploading. No local secret is copied into the image. Check the deployed settings:

```bash
docker compose exec app python manage.py check --deploy --fail-level WARNING
docker compose exec app python manage.py queue_status --check
```

Sign in as the platform administrator to verify reset visibility. In CarePathDev,
verify the server folder is indexed and an approved Code Factory change can be
written and tested. In CarePathOps, run the ServiceOps test workbench and require
actual browser results with no skipped coverage. Perform any reset on disposable
demo work only; the script can reload the sources afterward.

`documentation/engineering/index.html#infrastructure` is the general procedure and the authority on why each rule
exists. This is the specific one, and it differs in ways worth knowing.

**Nothing has to be prepared on the server.** No directories to create, no
disks to mount, no repository to clone, no Persistent Storage entries in
Coolify. The compose file uses named volumes that Docker creates on first
start, and the signing key and database password are generated into one of them
by an init service. An earlier version of this file asked you to hand-create
host directories and bind-mount them; that is a Kubernetes-shaped assumption
and it is gone.

**Coolify's proxy already owns 80 and 443.** So there is no web server in
`docker-compose.yaml` and nothing publishes a port. Coolify terminates TLS,
obtains the certificate, and routes the domain to the app container over the
compose network.

**Exactly one app container. Never scale it.** This is correctness, not
capacity. The stream registry in `platform_core/agent_runtime/streaming.py` is
process-local, so with a second process a user's Stop silently fails to cancel
a provider call the application is still being billed for. The per-token API
rate limit in `api_auth.py` is process-local for the same reason and would
multiply by the replica count.

**The Claude Code CLI is not installed in the image, and must not be.** It
arrives inside the `claude-agent-sdk` wheel and is addressed by that path.
`agent_runtime/credentials.py` points `HOME` and `CLAUDE_CONFIG_DIR` at an empty
temporary directory so no run can inherit an operator's login — which is what
makes per-application billing and `AIUsage` attribution mean anything. A host
install would not be used.

## 1. Point the domain at the VPS

An A record to `200.141.11.23`, for every name you will serve. Let's Encrypt
validates over HTTP against whatever the name resolves to.

## 2. Create the Coolify resource

**New Resource → Docker Compose**, pointing at this repository, branch `main`,
compose file `docker-compose.yaml`.

Before the first deploy:

- Set the **domain** on the `app` service, with the container port **8000** —
  that is the port inside the container, not one opened on the host. Let Coolify
  write the proxy labels; hand-written ones drift when Coolify updates.
- Set `SITE_ADMIN_USER_ID` to the username you want for the first
  administrator. Remove it once you have signed in.
- If you serve names other than `ajitconnect.in` and `www.ajitconnect.in`, set
  `DIGITAL_BRAIN_HOSTS` to a comma-separated list of them. A request whose Host
  header is not listed is refused with `400` — the check working, but it looks
  like a broken deployment.

Deploy. The **first boot takes several minutes** because it downloads ClamAV's
signature database (~1 GB) before it starts listening; the healthcheck's start
period allows for it, and Coolify will not route until it passes. Later deploys
reuse the volume.

The `postgres` service is **built**, not pulled: `deploy/postgres/Dockerfile` is
`postgres:16-alpine` with the pgvector extension compiled in, so search embeddings
get an HNSW index. The base image is unchanged, so an existing `postgres-data`
volume is read as before. The first deploy after this change builds it (a minute
or so) and recreates the container; the migrate step then makes the extension, the
column and the indexes and copies stored vectors in (`Vector index:` lines in its
log). Without pgvector, or with `vector_search = "memory"`, embeddings are searched
in memory as they always were.

## 3. Check it came up honestly

```bash
docker compose logs app | tail -40
```

In order: the rendered configuration, ClamAV signatures on a first boot,
`applying migrations`, `checking deployment settings`, then the listener.
`manage.py check --deploy --fail-level WARNING` runs on every start, so a
misconfigured cookie or proxy setting stops the deploy rather than being
discovered by a user.

Then create the first administrator, which prompts for a password and reads it
hidden — it never reaches a file, an argument, or a shell history:

```bash
docker compose exec app python manage.py bootstrap_admin
```

### People, after the first administrator

Everything else is done in the browser; the platform sends no email, so every
link below is shown once and handed over by whoever issued it:

- **Administration → Organizations** makes an organization and names its
  administrators. They add members on **Members**.
- An application owner invites by user ID or email on **Access**. Someone
  outside the organization waits for its administrator, who approves on
  **Members**; a person with no account then gets a one-time link (72 hours)
  to choose their own user ID and password.
- **Administration → People** finds a person, unlocks them after too many
  failed sign-ins, issues a one-time password reset link (24 hours), removes a
  lost authenticator app, or offboards them to a named successor.
- Anyone may add an authenticator app under **Account → Authenticator app**.
  It is optional for everyone except platform administrators: an administrator
  who signs in by password without one is held on that screen until they add
  it (Microsoft sign-in is not held; the directory runs its own check). In demo
  mode the screen also offers **Set up later**, which asks again at the next sign-in. The
  user ID and password sign-in keeps working without Microsoft. For a platform
  administrator's own lost phone, or their password:

```bash
docker compose exec app python manage.py remove_authenticator <user ID>
docker compose exec app python manage.py changepassword <user ID>
```

Authenticator seeds are sealed under the signing key (`django_secret_key`). To
rotate it, mount the old value beside it as `django_secret_key_previous` (mode
0600, uid 10001) until everyone has signed in again; replaced outright, every
person with an app signs in with a recovery code until they add it again.

## 4. Configuration and secrets

The **non-secret** configuration is rendered by the entrypoint from environment
variables. To take it over completely, mount your own file at
`/etc/digitalbrain/production.toml` — if one is there it wins, and nothing is
rendered. `production.example.toml` in this directory is a starting point.

**Secrets are always files, never environment variables.** The signing key and
database password are generated once into the `platform-secrets` volume. The
password is written twice, deliberately: `read_secret` requires mode 0600 owned
by the application (uid 10001), and Postgres runs as uid 70 and will not read a
file it does not own. No single file satisfies both without opening permissions
`read_secret` would then reject.

**Provider credentials go through the Credentials screen**, not through a
shell. Settings → Credentials, as the application's owner: Claude, GitHub
(write), Jira. Each is written to its own file at mode 0600 in the
`managed-credentials` volume; the database keeps only who set it, when, and a
digest — never the value, and it is never shown again.

`claude_<uuid>` takes either an API key or a `claude setup-token` OAuth token —
`agent_runtime/credentials.py` decides which variable the CLI is given and
blanks the other. GitHub (write) is deliberately a separate credential from the
read-only one a connector uses: importing issues must not imply the ability to
push.

An operator can still project credentials into `/run/secrets` from a secret
manager, and one mounted there **always wins** over one typed into the browser
— which is what makes migrating a credential into a secret manager need no
change in the product. That is also why the two directories must differ.
`secret-managers.md` shows how to keep those files filled from Vault, AWS
Secrets Manager or Azure Key Vault, and Settings → Credentials marks any
credential unchanged for 90 days **Rotate**.

**Split with `docker-compose.scale.yaml`, no runtime container sees the owner's
database password.** `platform-secrets` becomes the store, and only
`secrets-init` and the `migrate` job mount it. `migrate` copies everything the
other containers read into `runtime-secrets` (`deploy/runtime_secrets.py`).
That covers the signing key, the Redis password, the runtime role's password
and every credential. The owner's password is never copied. `app` mounts that
set writable at `/run/secrets`, and `worker` and `sandbox` mount it read-only.
So mount an operator credential through the `app` container; the other two see
it at once. A file put in the store instead - the originals and Entra keys
below say `platform-secrets` - reaches them at the next deploy. To rotate the
signing key (the old one as `django_secret_key_previous`) or a database
password, replace it in the store and deploy again: `migrate` copies those from
the store every time, and drops the previous key once the store has none.
With `DIGITAL_BRAIN_DATABASE_RUNTIME_ROLE=0`, set it on every service; the set
then carries the owner's password, because that is what they connect with.

**Originals go to S3.** Both compose files set
`DIGITAL_BRAIN_ORIGINALS_BUCKET=digital-brain-originals-prod` and
`DIGITAL_BRAIN_ORIGINALS_REGION=us-west-2`, which the entrypoint renders as
`[originals] store = "s3"`. The bucket's keys are two more files in the
`platform-secrets` volume - `originals_access_key_id` and
`originals_secret_access_key`, mode 0600, owned by uid 10001 - and the
entrypoint warns at start while either is missing (every upload then fails
until they are there, and nothing falls back to disk). Clear the variable to
keep originals on the `app-runtime` volume. `manage.py move_originals --check`
says whether any disk originals are left to move. OCR is rendered on too
(`DIGITAL_BRAIN_OCR=0` turns it off); the image installs Tesseract.

**Microsoft sign-in and provisioning are off until named.** Set
`DIGITAL_BRAIN_ENTRA_TENANT` and `DIGITAL_BRAIN_ENTRA_CLIENT_ID` (both GUIDs) and
mount `entra_client_secret` for the Sign in with Microsoft button;
`DIGITAL_BRAIN_SCIM=1` and a mounted `scim_token` (32+ random characters) let
Entra create and deactivate accounts at `https://<host>/api/scim/v2`. Both secret
files go in `platform-secrets`, mode 0600, owned by uid 10001, and the entrypoint
warns at start while either is missing. Neither grants access to anything.
Setup, Entra side included: `documentation/engineering/single-sign-on.md`.

## 5. Watching it

Without any of this, `queue_status` says what every lane has waiting:

```bash
docker compose exec app python manage.py queue_status --check
```

and `slo` measures the four service levels kept in the platform's own records -
answers that end complete, answers on time, background work started on time,
background work that finishes:

```bash
docker compose exec app python manage.py slo --check
```

For traces and metrics, add an `[otel]` table to the mounted configuration
naming an OTLP/HTTP collector (`endpoint = "https://collector:4318"`, https in
production; its credential, if any, is the mounted file `otel_authorization`).
Traces carry ids and timings only; metrics carry rates, errors, durations and
queue figures, and only spend is by application. `metrics = false` keeps the
traces alone. `deploy/slo-rules.yml` is the Prometheus rule file for the other
five service levels (server errors, page speed, paid calls admitted, agent runs
that end with an answer, queue age), with burn-rate alerts - load it where the collector's metrics land. It is
generated from `platform_core/slo.py`; regenerate it, never edit it.

To run a collector and Prometheus beside the platform:

```bash
docker compose -f docker-compose.yaml -f docker-compose.observability.yaml up -d
```

This issues the collector a certificate from the same CA as Postgres and Redis,
sets `DIGITAL_BRAIN_OTEL=otel-collector:4318` on the app (the entrypoint renders
the `[otel]` table from it, https only), and starts Prometheus with the rules,
on this host's loopback port 9090. With `docker-compose.scale.yaml`, add
`docker-compose.observability.scale.yaml` after it so the worker and sandbox
report too. Traces go to the collector's log until its traces pipeline
(`deploy/observability/collector.yaml`) names a backend, and alerts stay in
Prometheus until an Alertmanager is added. `deploy/observability/compose.local.yaml`
is the same pair for a development machine, over plain http.

**What the proxy keeps of a draft.** Words typed in Home's question box are a POST
body, never part of an address, and this application writes them to no log, trace or
table (`platform_core/tests/test_draft_traces.py`). The proxy in front of it and
whatever collects its logs are yours, and no test here can read them. Check them once
on staging, and again after changing either:

1. Signed in, type a made-up marker in Home's question box - `Synthetic draft 4471`,
   never a real question - and press Open in Chat. Do not send it.
2. Make it fail as well: sign out in a second tab, then press Open in Chat again in
   the first; and stop the app container and press it once more.
3. Search the proxy's access and error logs, the log collector and the trace backend
   for `4471`, and for `chat/draft` to see that the requests themselves were kept.

Nothing may hold `4471`. If something does, it is recording request bodies: switch
that off for the platform's host. Then remove what it kept.

**Watching the agents.** Every agent run through the harness reports how long it
took, whether it had tools (`digitalbrain_mode`: `tools` or `one_call`) and how it
ended (`digitalbrain_outcome`: `answered`, `wrapped_up`, `turn_limit`, `refused`,
`stopped`, `failed`), the turns it sent and each tool call by tool and outcome -
names and counts, never what was asked or read. The agent is `gen_ai_operation_name`
(its AI task: `chat`, `plan_drafting`, `serviceops_triage`, `code_review`,
`knowledge_upkeep`). In Prometheus (http://127.0.0.1:9090, Graph):

```promql
# Runs per hour by agent and how they ended
sum by (gen_ai_operation_name, digitalbrain_outcome) (increase(digitalbrain_agent_run_duration_seconds_count[1h]))

# Share of runs that failed or ran out of turns (the agents_answer objective)
digitalbrain:slo_errors:ratio_rate1h{objective="agents_answer"}

# p95 run time by agent, with tools against one call
histogram_quantile(0.95, sum by (le, gen_ai_operation_name, digitalbrain_mode) (rate(digitalbrain_agent_run_duration_seconds_bucket[1h])))

# Turns a run, by agent
sum by (gen_ai_operation_name) (increase(digitalbrain_agent_turns_total[1h])) / sum by (gen_ai_operation_name) (increase(digitalbrain_agent_run_duration_seconds_count{digitalbrain_outcome!="refused"}[1h]))

# Tool calls by tool and outcome - a rising "budget" or "failed" share is worth a look
sum by (gen_ai_tool_name, digitalbrain_outcome) (increase(digitalbrain_agent_tool_calls_total[1h]))
```

Spend by agent is `digitalbrain_ai_cost_total` by `gen_ai_operation_name`, as for
every paid call. How an agent compares with one call on its frozen pack is not a
metric: it is drawn on the agent's own page (Settings → AI → Agents).

## What is not covered here

- **Backups.** `postgres-data` and `app-runtime` both matter: the second holds
  every uploaded document's original bytes unless `[originals] store = "s3"`
  puts them in a bucket, which then needs its own versioning or backup.
  `platform-secrets` holds the signing key - lose it and every session is
  invalidated. Nothing here backs any of them up. What the platform does give
  you is the check after a restore: `manage.py verify_restore --record
  manifest.json` when a backup is taken, and `manage.py verify_restore
  --compare manifest.json` on the restored copy, which fails on any
  inconsistency or loss and prints the recovered data point and the time it
  took (`documentation/engineering/isolation-and-recovery.md`).
- **More than one web container** is `docker-compose.scale.yaml`, which runs a
  migration job, web replicas (`DIGITAL_BRAIN_WEB_REPLICAS`), a worker, a
  sandbox for the lanes that hand outside content to other programs, Redis and
  clamd. On its own, `docker-compose.yaml` still runs everything in one
  container: two processes answer requests and a third runs the background
  lanes and keeps them up. `DIGITAL_BRAIN_WEB_PROCESSES` (1 to 4) changes how
  many answer; each replica of the split runs as many. One process does one
  thing at a time whatever the cores, and with the lanes in it too it fell
  behind at about thirteen requests a second (`manage.py load_mixed`). Each
  holds its own copy of the application, about 110 MB before it has cached a
  graph.
- **PostgreSQL availability.** One database container, no replica and no
  point-in-time recovery. A managed PostgreSQL with both is the production
  answer; nothing here sets one up or rehearses a restore.
