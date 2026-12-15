# H1 — Section 10 capability inventory

Status read from the code at this revision; each claim names where it lives. "Exists" means a
user can do it today through the browser with grants enforced; "partial" means a foundation
that does part of it; "missing" means nothing does it.

| Capability (review §10) | Status | Evidence in code | What is missing |
|---|---|---|---|
| Role-based application home | Exists | `views.application_home`, `attention.items`, freshness and one next task (`lifecycle.freshness`), switcher, pinned and recent (`shortcuts.py`); one setup prompt and a non-owner route (tracker E3/E4); browser journeys for owner/contributor/viewer (`test_browser_journeys`) | — |
| Guided onboarding | Exists | `readiness.STAGES` five stages, delivery never required (`readiness.required`), `templates/onboarding.html` | Human first-use timing (E11) |
| Application knowledge health | Exists | `knowledge_health.py` (H2): sources, Ready share, answerable share, published, current, benchmark found/top-3, gaps waiting; unknowns explicit; viewer-scoped; `manage.py knowledge_health`; browser page (`health_views.application_health`) with documents due a check, assigned and confirmed (`stewardship.py`) | No trend over time beyond `graph_trend`; the 180-day review age is a default, not an agreed policy |
| Portfolio dashboard | Exists | Overview (`attention.items`, bounded, `bench_overview`), `portfolio_search.py`, `knowledge_health.portfolio` (pooled sums over permitted applications) | Trend over time. Browser page `/health/` with drill-down to each application; at most 50 applications, and it says how many it left out |
| Cross-application impact analysis | Partial | `/impact/` (`stewardship.component_impact`): a component or service by name across the applications whose ServiceOps a person may open; `source_impact`: what rests on one source; a link is *confirmed* where both applications recorded the same repository or catalogue id, *possible* on a name alone (`identity.py`, tracker H10) | Code dependencies across repositories; somebody has to record the ids |
| Dependency visualization | Partial | Knowledge → Graph Map per application (`graphs.graph_map`), operations layer (`ops_graph.map_layer`) | Across permitted applications |
| SME and ownership mapping | Partial | Console Overview lists applications nobody owns (`console.py`); access review (`access_review.py`); offboarding names a successor | SME from authorship. Single-person dependency and owners who cannot act any more are handover checks (`stewardship.handover`) |
| Incident recurrence | Exists | `serviceops.score_pair`/`same_event`, `ops_graph.neighbourhood`, confirmed causes and corrections (`TriageVerdict`), `triage_record.undone_fixes` | Measured precision on real incidents (H5) |
| Knowledge gap recommendations | Partial | `learning.py` gap and wrong-answer candidates, Draft a fix (`learning_draft.py`); an accepted one keeps the audience of the records behind it (`audience.py`, A12) | Prioritization; a stale document can be assigned to a person, a waiting question cannot |
| Business value analytics | Exists, unknown until timed | Receipts (`AIUsage`), `leaderboard.py`, `usage_surface.report`, `pilot_report.collect` | Real baselines (H5). `value.py` reports time saved only from a timing an owner recorded, over outcomes people accepted, out of all the work done, with untimed work named and a timing over 180 days old marked (H11) |
| Transition assessment | Partial | Owners' handover checks (`stewardship.handover`): owners, setup, current knowledge, authorship, stale documents, runbook and design present, schedules | A handover pack to export; risk scoring |
| Modernization readiness | Partial | `code_docs.py`, Code Graph structure, `code_review.py` | Change history and migration risk view |
| Teams and Slack | Missing | Chat API (`utility/api_chat.py`) is the intended base; pilots described, not built (CLAUDE.md) | Both integrations |
| Additional connectors | Exists | Jira, GitHub, ServiceNow, SharePoint, AWX, Rundeck, Azure Automation, links, CSV (`connector_kinds.py`); sharing classification (A3) | Per-user permissions beyond Jira |
