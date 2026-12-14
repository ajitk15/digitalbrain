# Source permissions: what each screen shows

A connector with **Enforce source permissions** (Jira only) stores on each record the
platform users Jira lets open it (`KnowledgeEntry.access_principals`) and when that was
checked (`access_checked_at`). Until December 2026 this only filtered **answers**: every
member could still open the record on Tickets, its own page and the graph. It is now a
confidentiality boundary. Every screen a member reads applies the same rule.

**The rule.** `permissions.permitted(entry, viewer)` for one record, and
`KnowledgeEntry.objects.visible_to(viewer)` for a queryset. They are the same test:

- A record with no list is open to everyone.
- A record with a list is open to a person on it, while the check is newer than
  `EXPIRES_HOURS` (three days).
- `viewer=None` (a system caller, or a page everyone shares) sees only records with no list.
- `EVERYONE` (the benchmark's measurement) sees all.

`test_visible_to_is_the_same_rule_as_permitted` holds the two together.

**Where it is enforced.** At the database: jsonb `@>` on PostgreSQL, one pass over the
listed rows on SQLite. Not in templates. A hidden record reads as **not found** (404), the
same answer as a record that does not exist, so its existence is not confirmed.

Tests are in `platform_core/tests/test_permissions.py`. `EnforcementTests` covers answers
and `EveryScreenTests` covers screens. In both, the owner may open KAN-1 and the viewer
may not.

## Answers (already filtered before this change)

| Surface | How | Test |
|---|---|---|
| Graph citations, and what embeddings found | `graph_ai` with `user=` | `test_graph_answers_follow_the_asker` |
| Keyword and passage search | `workbench.retrieve(..., user)` | `test_keyword_search_and_tools_follow_the_asker`, `test_chunks` |
| Chat tools: search, fetch, citation check | `tools.verify_citations`, `fetch_source` | `test_keyword_search_and_tools_follow_the_asker` |
| Code Factory evidence and ticket picker | as the run's requester; `ticket_choices(viewer=)` | `test_code_factory_will_not_take_a_ticket_its_requester_cannot_open` |
| ServiceOps triage brief | re-checked for whoever reads it | `test_serviceops.test_a_saved_brief_is_rechecked_for_whoever_reads_it` |
| MCP `fetch_source` | the token's user, `permitted` | `test_the_mcp_fetch_tool` |
| REST graph search, portfolio search | `graph_citations` with the token's or session's user | through `test_graph_answers_follow_the_asker`; no test of its own |
| Git mirror | `mirror.shareable` leaves out any record with a list | `test_mirror` |

## Screens (filtered by this change)

| Surface | Before | Now | Test |
|---|---|---|---|
| Knowledge → Tickets, Documents, Automations lists | every record | `visible_to(request.user)` | `test_the_tickets_list_and_a_source_page` |
| A source's page (`knowledge-detail`) | opened in full | 404 | `test_the_tickets_list_and_a_source_page` |
| Rules mark on a source (`knowledge-rules`) | allowed | 404 | through `knowledge-detail`'s lookup |
| Graph canvas, Map, JSON export, themes, health | every node and edge | `graphs.for_viewer` on a copy: the record's edges dropped, its own nodes dropped, shared nodes kept without its line | `test_the_graph_drawn_and_exported`, `test_for_viewer_never_changes_what_it_is_given` |
| Check sources popup | every title | `source_map.for_person`, uncached when something is hidden | `test_check_sources` |
| Code file → related knowledge, code-to-requirement links | every linked passage | `code_knowledge.references(revision, viewer)` | `test_requirement_links_follow_the_reader` |
| Code review: requirement passages and AI findings | every finding | held to the reader; a finding quoting a hidden source is not drawn | `references` test, and `checked_findings(review, viewer)` |
| Code Factory: home, history, run, agent, before/after, plan, plan item, plan review | every run | a run or plan whose ticket the person may not open is 404 and left out of lists | `test_a_code_factory_run_about_a_hidden_ticket` |
| A plan item's quotations | every quotation | quotations from hidden sources withheld, with a count | `plan_item` view |
| Overview → Attention | every run | runs about a hidden ticket left out | `test_attention_leaves_out_a_run_about_a_hidden_ticket` |
| Knowledge → Learned | every candidate | a change record about a hidden ticket, or an answer citing a hidden source, left out and refused if posted | `test_the_learned_inbox` |
| Stored benchmark result (`cited`) | titles | a listed record is named "A record with source-system permissions" | `test_a_stored_benchmark_never_names_a_listed_record` |
| Release report: "sources lost" | up to three titles | titles of records with no list only; the count is unchanged | `release._lost` |

Pages that everyone shares are computed once and read as `viewer=None`, so they show
only records with no list:

- code documentation's traceability;
- a run's before-and-after picture;
- a stored benchmark or release report.

## Still shown, deliberately

- **Counts.** Tab badges, the Feed stage, a version's source count, `at_a_glance`. A
  count says a record exists, not what it is.
- **The connector**, its filter and its permission backlog: owners only.
- **Chat history.** A conversation is only ever shown to the person who asked it, and
  its citations were checked for that person when it was answered. If their Jira access
  is removed later, their old answers keep the excerpts they were shown.
- **Quality notes on a graph version** can name up to five sources whose AI reply could
  not be read (`graph_ai`). This is a known gap: the note is shown to members.
- **Retired records.** Their list is no longer renewed, so after `EXPIRES_HOURS` an old
  version hides them from everyone. This fails closed.

## Adding a screen

A screen that lists, opens or names a record must read it through `visible_to`, or
`hidden_ids` when it is drawing stored ids. Give it a row in the table above and a test in
`EveryScreenTests` that shows the owner the record and the viewer nothing.
