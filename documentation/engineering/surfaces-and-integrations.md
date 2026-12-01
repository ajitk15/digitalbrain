# Surfaces and integrations

Architecture review item PS-03 asked what a dedicated UI costs as adoption grows,
when the same answers can be had headless. This page says what each way in is
for, how to connect the ones a pilot needs, and how to decide - from counts the
platform now keeps - whether a screen still earns its upkeep.

Nothing here adds a permission model. Every machine surface takes one bearer
token, a token is a user, and `api.authorize` runs the same `access()` checks a
browser request runs. Revoking that user's grant closes the token with no extra
code; deleting the token closes it at once.

## The surfaces

| Surface | Address | Spends the model budget | What it is for |
|---|---|---|---|
| Browser | `/applications/<id>/...` | Where a task calls a model | Everything: setting up, reviewing, approving, administering. The only place where a person decides (publish, approve a plan, confirm a cause). |
| REST graph search | `GET/POST /api/v1/applications/<ref>/graph/search/` | No (`spend=False`) | Verified evidence for a question, for a script or another system to read. |
| MCP | `POST /api/v1/applications/<ref>/mcp/` | No | The same search (`search_knowledge_graph`) and a triage run's brief (`triage_brief`), as tools an IDE assistant or an agent calls. |
| Chat API | `POST /api/v1/applications/<ref>/chat/` | Yes, gated on the `chat_api` feature | A cited answer, JSON or streamed, through the browser's own answering path. |
| Triage API | `POST /api/v1/applications/<ref>/triage/`, `GET .../triage/<run>/` | Yes, gated on `chat_api` | Start a ServiceOps triage for an incident and read its brief. |
| Automation API | `GET/POST /api/v1/applications/<ref>/automations/...` | No | List approved automations, invoke one, read a run. Owners only. |

`<ref>` is the application's id (or its readable address). An address that
names nothing answers exactly like a bad token, so a caller cannot learn which
applications exist.

## Getting a token

An application owner issues it on **API access** (`/applications/<id>/api-access/`).
The token is shown once and stored as a SHA-256 digest. Issue one per
integration, named for it ("teams-pilot", "jira-panel", "ide-alice"), so a
revoked integration closes alone and the audit trail names which one asked.

For a team integration, create a platform user for it (a service account) and
grant it **viewer** on the application: it then reads exactly what a viewer
reads, source permissions included, and nothing more. A personal IDE token is
the developer's own user and reads what they read.

## Connecting an IDE through MCP

The endpoint speaks JSON-RPC 2.0 over HTTP (the Streamable HTTP transport's
request/response half): `initialize`, `ping`, `tools/list`, `tools/call`.
Any MCP client that accepts a remote HTTP server with a header works. In a
client's configuration:

```json
{
  "mcpServers": {
    "digital-brain": {
      "type": "http",
      "url": "https://<host>/api/v1/applications/<application id>/mcp/",
      "headers": { "Authorization": "Bearer <token>" }
    }
  }
}
```

Check it by hand first:

```bash
curl -s https://<host>/api/v1/applications/<id>/mcp/ \
  -H "Authorization: Bearer $DIGITAL_BRAIN_TOKEN" -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

`search_knowledge_graph` takes `question` (and optionally `version`) and returns
the published Knowledge version's verified citations: source, excerpt, how it
was reached. It calls no model, so an assistant may call it freely; the
assistant's own model does the answering, over evidence this platform verified.
Keep the token out of the repository - an environment variable the client
expands, or the client's secret store.

## REST graph search and the chat API

```bash
# Evidence only, free
curl -s "https://<host>/api/v1/applications/<id>/graph/search/?q=How+long+are+audit+logs+kept" \
  -H "Authorization: Bearer $DIGITAL_BRAIN_TOKEN"

# A cited answer, paid from the application's budget
curl -s https://<host>/api/v1/applications/<id>/chat/ \
  -H "Authorization: Bearer $DIGITAL_BRAIN_TOKEN" -H "Content-Type: application/json" \
  -d '{"question": "How long are audit logs kept?", "mode": "ai"}'
```

The chat body takes `question`, `mode` (`search`, `ai` or `graph`; a follow-up
keeps its conversation's), `conversation_id` to continue a thread the token's
user owns, and `stream: true` for a `stream_url` to read as server-sent events.
The reply carries `answer` and `citations` (source id, title, excerpt), each
verified against the live source before it was returned.

## Pilot designs (not built)

Both pilots are thin adapters over the chat API. Neither needs code in this
repository, a new permission or a new token kind.

### Microsoft Teams bot

- **Shape**: a Bot Framework (or Teams AI library) bot hosted by the team that
  owns the pilot, registered in their Entra tenant. A message to the bot, or an
  @mention in a channel, becomes one `POST .../chat/` with `mode: "ai"`.
- **Identity**: one service-account user with viewer access, one token, held in
  the bot's secret store. Everyone in the channel gets what that viewer may
  read - so pilot it in a channel whose members could all open the application
  anyway. Per-person answers would need a token per person; do not add a
  token-to-Teams-user mapping here, which would be a second permission model.
- **Threads**: keep `conversation_id` per Teams thread in the bot's own state,
  so follow-ups keep their context.
- **Rendering**: an Adaptive Card with the answer as plain text (this platform
  never renders model Markdown, and neither should the card) and each citation
  as a title plus a link back to the source page in the browser.
- **Streaming**: optional. Teams edits a message in place; reading the
  `stream_url` and updating every second or so is enough.
- **Cost**: each message is a paid call on the application's budget and
  receipts, under the service account's name.

### Jira issue panel

- **Shape**: a Forge app (Cloud) with an issue-panel module. Opening the panel
  asks `POST .../chat/` with the issue's summary and description as the
  question, `mode: "graph"`, and shows the cited answer: related requirements,
  runbooks and past incidents.
- **Free alternative**: `graph/search/` with the same text returns evidence
  with no model call - a sensible default for a panel opened many times a day,
  with "Ask for an answer" as a button that spends.
- **Identity**: as for Teams - one service-account user, viewer, one token in
  Forge's secret storage. Jira's own issue permissions decide who sees the
  panel; this platform's grant decides what the token reads.
- **Writes**: none. The panel never posts a comment or moves an issue; a person
  copies what they want.

### IDE

Already possible: the MCP configuration above. A pilot is a handful of
developers with personal tokens, counted under MCP.

## Deciding from the counts

Every accepted use is counted once, by the code that accepts it, in
`UsageCount` (`usage_surface.py`): a day, an application, a surface and an
action, and a number - never who asked or what. **Administration → Operations**
shows the last 30 days by surface: uses, share, how many applications, and the
change against the 30 days before. Requests also carry a `surface` label on
`http.server.request.duration` for anyone with the collector.

Read them after a pilot has run a full window (30 days), and decide per area:

- **Keep investing in a screen** while the browser carries most questions and
  most applications use it, or where the action is a decision (publish,
  approve, confirm a cause): those stay in the browser whatever the counts say.
- **Treat a headless surface as primary for an area** when it carries more of
  that area's actions than the browser for two windows running, across more
  than one application. Then new work in that area goes to the API first and
  the screen gets maintenance only.
- **Stop a pilot** that carries under a few percent of questions after two
  windows, or whose count falls window on window: the integration's own upkeep
  (hosting, tokens, a tenant registration) is then the larger cost.
- **Look at spend beside it**: AI costs per application already show what each
  surface's questions cost; a surface that asks many paid questions nobody
  reads is a budget problem, not adoption.

A count is not satisfaction. "Wrong answer?" reports, Learned candidates and the
benchmark still say whether answers are good, on every surface alike.
