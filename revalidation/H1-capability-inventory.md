# H1 — Section 10 capability inventory

Status read from the code at this revision; each claim names where it lives. "Exists" means a
user can do it today through the browser with grants enforced; "partial" means a foundation
that does part of it; "missing" means nothing does it.

| Capability (review §10) | Status | Evidence in code | What is missing |
|---|---|---|---|
| Role-based application home | Exists | `views.application_home`, `attention.items`; one setup prompt and a non-owner route (tracker E3/E4); browser journeys for owner/contributor/viewer (`test_browser_journeys`) | — |
| Guided onboarding | Exists | `readiness.STAGES` five stages, delivery never required (`readiness.required`), `templates/onboarding.html` | Human first-use timing (E11) |
| Application knowledge health | Partial → exists as a reader | `knowledge_health.py` (H2): sources, Ready share, answerable share, published, current, benchmark found/top-3, gaps waiting; unknowns explicit; viewer-scoped; `manage.py knowledge_health` | Not yet drawn on a page; no trend over time beyond `graph_trend` |
| Portfolio dashboard | Partial | Overview (`attention.items`, bounded, `bench_overview`), `portfolio_search.py`, `knowledge_health.portfolio` (pooled sums over permitted applications) | No browser page for the portfolio sums; no drill-down screen |
| Cross-application impact analysis | Missing | `code_graph` reach is within one repository; `ops_graph` within one application | Anything across applications |
| Dependency visualization | Partial | Knowledge → Graph Map per application (`graphs.graph_map`), operations layer (`ops_graph.map_layer`) | Across permitted applications |
| SME and ownership mapping | Partial | Console Overview lists applications nobody owns (`console.py`); access review (`access_review.py`); offboarding names a successor | Single-person dependency detection; SME from authorship |
| Incident recurrence | Exists | `serviceops.score_pair`/`same_event`, `ops_graph.neighbourhood`, confirmed causes and corrections (`TriageVerdict`), `triage_record.undone_fixes` | Measured precision on real incidents (H5) |
| Knowledge gap recommendations | Partial | `learning.py` gap and wrong-answer candidates, Draft a fix (`learning_draft.py`) | Prioritization and assignment to a person |
| Business value analytics | Partial | Receipts (`AIUsage`), `leaderboard.py`, `usage_surface.report`, `pilot_report.collect` | A documented baseline and outcomes; hours saved are not estimated anywhere |
| Transition assessment | Missing | Offboarding moves ownership only | Handover material, owner and risk gaps |
| Modernization readiness | Partial | `code_docs.py`, Code Graph structure, `code_review.py` | Change history and migration risk view |
| Teams and Slack | Missing | Chat API (`utility/api_chat.py`) is the intended base; pilots described, not built (CLAUDE.md) | Both integrations |
| Additional connectors | Exists | Jira, GitHub, ServiceNow, SharePoint, AWX, Rundeck, Azure Automation, links, CSV (`connector_kinds.py`); sharing classification (A3) | Per-user permissions beyond Jira |
