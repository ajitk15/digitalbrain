# Closing the gaps against the reference architecture

The v1 comparison (`reference-comparison-v1.html`) scored 29 boxes: 15 in place,
11 partly there, 3 missing. This plan closes them in the order the owner asked
for: every **partly there** box first, then the **missing** ones, then a v2 of
the comparison checked against the code.

**Done:** Secrets manager (Security section). Credentials now show their age and
are marked **Rotate** after 90 days, `deploy/secret-managers.md` explains how to
feed the files from Vault, AWS or Azure, and platform administrators must use an
authenticator app. That moves the box to *in place*, so 10 partly-there boxes
are left.

## One pipeline for the guardrail boxes

Six boxes read text and decide whether it is acceptable: PII detection,
prompt injection, custom content filters, custom threat metrics, toxicity and
tonality. Building six separate scanners would give six code paths that could
drift apart, so they share one module.

- **`screening.py`** holds a closed registry of checks, in the style of
  `services.FEATURES`. Each check names the points where it runs and what it may
  do there: tag, count, mask or refuse.
- **It runs at three points, each only once:**
  - **source stored:** `add_knowledge`, the place masking already runs;
  - **question asked:** `chat_views` and `api_chat`, where `usage_surface.count`
    already sits;
  - **answer finished:** the stream worker and the synchronous path.
- **Every check is rules first, with no model call.** A check that needs a model
  goes through the gateway under its own purpose, so it is budgeted and
  receipted like any other call.
- **Results are stored as flags and counts, never as the matched text.** Flags go
  on the row; counts go in a `ScreenCount` per day, kind and point, like
  `UsageCount`. Tags appear where personal-data tags already do. Owners see
  totals in AI settings, and the Overview's Attention list shows a check that
  crossed its threshold.
- **The scorecard gains a "Screening" aspect** built from labelled samples in
  `benchmarks/screening-pack.json`, a set of cases that should fire and cases
  that should not, in the same spirit as `phi-samples.json`. A false positive
  counts against the aspect exactly as a miss does.

## Stage 1: partly there

| # | Box | Today | Change | Done when |
|---|---|---|---|---|
| 1 | **PII detection** | Sources are scanned. Chat questions and answers are not. | Run `sensitivity.scan` on questions and answers through screening. Where the owner's masking policy is on, mask the question before it is stored or sent to a model. `ChatMessage.personal_data` (migration 0123) records what was found, tagged PHI or PII on the message. | Tests cover masking off, masking on, a missing key (refused), streaming, regenerate and the API. The pack's PII cases all hold. |
| 2 | **Prompt injection** | The attempt is contained (agents only read) but never detected. | A rule check for instruction-like text: "ignore previous", role tags, tool-call syntax, hidden Unicode, instructions aimed at "the assistant". It tags a source when the source is stored and a question when it is asked, and counts each hit. It refuses nothing. | The pack's injection cases are found and clean CarePath documents raise zero flags. The source page shows the tag. |
| 3 | **Custom content filters** | Owners can restrict a source or mask kinds of personal data, but cannot write a rule of their own. | Owner-written filters on a new AI settings card: a phrase, or a regex under a size and time limit. Each filter has a point (source, question or answer) and an action (tag, mask or refuse a question). Every change is audited. A filter never lifts a restriction. | Each action works at each point. A bad regex is refused when it is saved. |
| 4 | **Tool selection quality** | Packs measure whether tools helped overall, but no single call is scored. | Score every `AgentStep`: was the call **used** (something it returned was cited), a **repeat**, or **empty**? Show the used share on the agent page and in each pack's record. Nothing a model wrote is stored. | Each agent's page shows its used share. The scorecard's agent probes include a run whose calls are all wasted. |
| 5 | **Feedback and leaderboard** | A wrong answer can be reported and becomes a test question. There is no thumbs-up and no comparison between models. | Add Helpful/Wrong on every answer, as a plain POST that works with JavaScript off. Helpful is a count; Wrong keeps today's report form. A **leaderboard** on AI settings lists, per model used here: helpful share, wrong reports, cost per answer, and pack and drift results from `AgentMeasurement`. It shows numbers only, never questions. | Counts appear by model. A test shows that a question's text never reaches the leaderboard. |
| 6 | **MCP** | The server offers two tools, and Digital Brain's own agents cannot use outside MCP servers. | **6a.** Add read-only tools to the server: source fetch, code search, incident neighbourhood, release status. Each uses the same token-scoped access checks as today. **6b (needs a decision).** Let an operator name outside MCP servers in config. Each would be called through `fetching`, read-only, with results treated as untrusted. | 6a: the token tests cover every tool. 6b only if you approve it. |
| 7 | **Embedding service** | Embeddings are OpenAI only, so an application with only a Claude key searches by words and graph. | **Needs a decision.** Add a local embedding model (fastembed/ONNX) as a second provider: no credential, no network after the image is built. The current provider choice stays as it is. | Benchmark MRR with local vectors is no worse than words alone. The scorecard measures it. |
| 8 | **Vector store** | Vectors are rows in the main database, searched in memory. | **Needs a decision.** Add an optional pgvector index on PostgreSQL behind `vector_index = "pgvector"`. It is used only when an application's vectors pass a size trigger, like `graph_scale`, and in-memory search stays the default. | The scorecard shows identical citations both ways, plus the time each takes. |
| 9 | **Custom agent** | Eight fixed agents; nobody can define their own. | **Needs a decision.** Owner-defined *agent profiles*: a name, instructions, and a subset of one existing purpose's tools from the closed registry. They run only through `run_agent`, under that purpose's rule and budget, with a badge and a catalog entry. A profile cannot add a tool or a write. | A profile cannot reach a tool outside its purpose. The guardrail probes cover profiles. |
| 10 | **Autogen agent** | Code Factory's agents run in a fixed order and do not talk to each other. | One bounded **revise round**. When the review agent's findings quote the change, they go back to the implementation agent once, and its revision is reviewed again. A person still approves, and both rounds are receipted. | Measured with `factory_pack`: no fewer fixes and at most twice the cost, the same bar as Phase 1. |

### Stage 1 status (2026-12-13)

All ten are built, uncommitted. The owner said to go ahead with the four that
needed a decision.

| # | What was built | Where | Left |
|---|---|---|---|
| 1 | Questions screened before storage or a model: personal data masked under the owner's policy, found kinds tagged PHI/PII on the message. | `screening.py`, `ChatMessage.screening` (0123) | - |
| 2 | Injection rules (override, role, persona, exfiltrate, tool call, hidden Unicode) tag sources and questions and count. Clean docs raise none. | `screening.injection` | - |
| 3 | Owner filters: a phrase or a bounded regex, per point, tag/mask/refuse; audited. | `ContentFilter`, AI settings → Screening | - |
| 4 | Each tool call marked **used** when the answer cites what it returned; used share on the agent page, "Used" on step rows. | `tools.mark_used`, `AgentStep.used` (0124) | Not yet in the pack records' JSON. |
| 5 | **Helpful** on answers (plain POST, toggles, audited); **Models compared** on AI settings: answers, helpful, wrong, cost an answer, newest measurements. | `leaderboard.py`, `ChatMessage.rating` (0125) | - |
| 6a | MCP server: `fetch_source`, `search_code`, `incident_context`, `release_status`, each behind its feature and the token's access. | `mcp_tools.py` | - |
| 6b | `[[mcp_servers]]`: an operator names a server, its tools and purposes; called through `fetching`, re-authorized per call, injection-screened, never evidence. | `agent_runtime/outside_tools.py` | Stateless servers only (no `Mcp-Session-Id`). |
| 7 | `[local_embeddings]`: a fastembed model from an operator's folder, no network, no credential, no receipt; vectors under `local:<model>`. | `embeddings.py` | fastembed is not in the lock; the MRR comparison has not been run. |
| 8 | pgvector **not built**: a fourth `graph_scale` trigger counts vectors in the largest application (200,000 → revisit). | `graph_scale.vectors` | The index itself, once the trigger fires. |
| 9 | Owner **agent profiles**: name, instructions, a subset of chat's tools; chosen when a conversation starts; narrows only. | `profiles.py`, `AgentProfile` (0126) | Chat only; no badge or catalog entry yet. |
| 10 | One **revise round**: files the review rejected go back to the implementation once with its reasons, then a final review. `code_factory_revise`, on in development and the demo. | `code_factory_build.revise` | Not measured with `factory_pack` yet. |

Stage 2 so far: watches (11) and the toxicity lexicon (12) came with screening.
The optional moderation model and tonality (13) are still to do.

## Stage 2: missing

| # | Box | Change | Done when |
|---|---|---|---|
| 11 | **Custom threat metrics** | Owner-defined *watches*: a screening rule from step 3 with a daily threshold. A watch only counts and alerts in the Overview's Attention list. It never blocks. The rule and its counts are visible to owners. | A watch fires past its threshold, and its count matches `ScreenCount`. |
| 12 | **Toxicity** | A lexicon check on questions and answers, rules only and free, tagged and counted. An optional model check under a `moderation` purpose, off by default, is used only where an owner switches it on. | The pack's toxic and clean cases hold. The model check is receipted. |
| 13 | **Tonality** | The owner sets a style (plain, formal or brief) on the chat task, and it is added to the prompt. Rules measure every answer: sentence length, hedges, reading level, and how much it departs from the chosen style. Results appear in Quality by version and on the chat agent's page. The prompt change is measured with `chat_pack` and `llm_drift` before it is relied on. | Tone figures appear for each answer group, and drift records the prompt change. |

### Stage 2 status (2026-12-13)

| # | Box | State |
|---|---|---|
| 11 | Custom threat metrics | Done with step 3: watches count into `ScreenCount` and raise an Attention item past their daily threshold. |
| 12 | Toxicity | Done. The word list tags questions and answers. `moderation.py` is the optional model check (purpose `moderation`, seeded off on the small model, migration 0128): receipted through `invoke_ai`, it only tags, and any failure is no tag. |
| 13 | Tonality | Done. `tone.py` with the style on Chat conversation (`AIConfiguration.style`) and figures on every answer (`ChatMessage.tone`, migration 0127), shown on AI settings and the chat agent's page rather than Quality by version, because tone belongs to answers and not to a graph version. The paid `chat_pack` and `llm_drift` run for the style is **not yet recorded**. |

### Vector store (2026-12-13)

The one box left partly there after Stage 2. `vector_index.py` gives search embeddings
an HNSW index through pgvector in the same PostgreSQL, made by the owner on deploy,
filled as vectors are stored and by the maintenance lane, and asked only when it holds
every one of the application's vectors of that kind; otherwise the exact in-memory
search answers. The compose files build `postgres:16-alpine` with pgvector added
(`deploy/postgres/Dockerfile`); CI runs `pgvector/pgvector:pg16`. Comparison v2 now
reads 29 of 29 in place.

## Stage 3: check and republish

Run the five project checks after every step. Once all 13 are done, review each
box against the code again and publish comparison **v2**, both to the artifact
and as `documentation/engineering/reference-comparison-v2.html`. Each box will
say what moved and in which commit.

## Order and decisions

Steps 1 → 2 → 3 → 4 → 5 → 6a need no decision and are worth doing in that order.
Steps 1 to 3 build the screening pipeline that steps 11 to 13 reuse. Four steps
change a stated invariant and need a yes first:

- **6b.** Outside MCP servers would be a new outbound path. It would go through
  `fetching`, but it would still give agents a new source of input.
- **7.** A local embedding model makes the image larger and adds a dependency.
- **8.** pgvector changes the production database.
- **9.** Owner-defined agents widen what an "agent" can be, even inside the
  registry.
