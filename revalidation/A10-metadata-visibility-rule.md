# Metadata visibility rule — draft for data-owner approval (tracker A10)

Version: 2

Status: **draft written by engineering, not approved.** It describes what the code
does at the revision recorded in `REVALIDATION_RESULTS.md`; each line names the test
that holds it. Approval (or a change of rule) is a security/data-owner decision.

"Restricted record" below means a record from a connector whose sharing mode is
*restricted* (Jira with "Enforce source permissions"), which the reader's Jira
account may not open, or whose check is older than `EXPIRES_HOURS` (72 h unless the deployment
set fewer).

| Metadata | Rule in code | Held by |
|---|---|---|
| Record title, key, text, quotes | Never shown, cited, exported or handed to a model for a reader who may not open it; 404 on its own page | `test_disclosure_matrix`, `test_permissions.EveryScreenTests` |
| Record id (UUID) | Never in any response to such a reader | `test_disclosure_matrix` (searches every response for the id) |
| Counts of records (tab badges, Feed stage of the knowledge cycle, Tickets/Automations counts) | Count only what the reader may open | `test_permissions.EveryScreenTests.test_counts_follow_the_reader` |
| Graph nodes, edges, relationships, themes, health | The record's nodes and edges are dropped for the reader (a copy; the stored version is unchanged) | `test_the_graph_drawn_and_exported`, matrix "graph page/export/map" |
| Earlier chat answers that cited the record | Withheld whole (text and chips) when read again; restored if access returns | `test_a_past_answer_is_withheld_once_its_source_is_closed` |
| A published version's size (sources, coverage, nodes, relationships), how far it moved from its sources, and the same figures in an export | Counted from the reader's own copy; another version's size is shown as "—" to a reader with any record hidden | `test_open_gates.ReaderSizesTests` |
| A source learned from a record (an accepted incident learning or change record) | Keeps the audience of the records it came from, and closes when they do | `test_derived_audience` |
| That some records are hidden | **Can be inferred**: a "—" instead of a version's size says something is hidden from this reader, though not what or how many | — (accepted exposure, needs approval) |
| Connector name, kind, schedule, and owners' "N records waiting for a check" | Shown to owners only (Connectors screen is owner-only); members see no connector screen | existing connector tests |
| Code documentation, stored benchmark/release reports, run pictures | Read as nobody (`viewer=None`): only records with no access list | `test_a_stored_benchmark_never_names_a_listed_record` |
| Connectors that cannot check per member (ServiceNow, GitHub, automation sources) | Import only after an owner states, audited, that every member may see everything they import; otherwise refused before any call | `test_connector_sharing` |

Open decisions for the data owner:

1. Is it acceptable that a reader can tell some records are hidden from them, without learning how many? The alternative is to hide version sizes from every reader who is not an owner.
2. What is the maximum revocation delay when Jira stops answering? 72 h is the default and the longest allowed, with a normal re-check every 24 h; a deployment can set fewer (`[permissions]`, tracker B9).
3. Is an owner-level statement sufficient for ServiceNow knowledge bases, or must those wait for delegated per-user access (tracker A9)?

Changed since the first draft: version sizes used to be one number shared by every reader, listed here as an accepted exposure. They are now the reader's own (2026-12-15).
