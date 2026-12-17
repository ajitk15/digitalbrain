# Source confidentiality matrix (generated)

From `revalidation\evidence\A-disclosure-matrix.json`: 875 checks, 794 where the reader may not open KAN-1, **0 disclosures**, 0 permitted reads missing.

States, in order: first read; warm cache; revoked upstream; signed in again; republished; source unreachable; restored.

Each cell lists the outcome per state: `shown` (may open, shown), `hidden` (200, marker absent), `404` (not found), `not named here` (may open; the surface does not list tickets), `LEAK`, `MISSING` (a listing or reading surface failed to show a permitted record). Repeated outcomes are collapsed.

| Surface | A owner, may open | B viewer, may not | B contributor, may not | C no grant | D other organization |
|---|---|---|---|---|---|
| application home | not named here x3, hidden x4 | hidden x7 | hidden x7 | 404 x7 | 404 x7 |
| overview | not named here x3, hidden x4 | hidden x7 | hidden x7 | hidden x7 | hidden x7 |
| tickets list | shown x3, hidden x4 | hidden x7 | hidden x7 | 404 x7 | 404 x7 |
| documents list | shown x3, hidden x4 | hidden x7 | hidden x7 | 404 x7 | 404 x7 |
| source page | shown x3, 404 x4 | 404 x7 | 404 x7 | 404 x7 | 404 x7 |
| derived source page | shown x3, 404 x4 | 404 x7 | 404 x7 | 404 x7 | 404 x7 |
| derived source audience | shown x3, 404 x4 | hidden x7 | 404 x7 | 404 x7 | 404 x7 |
| test questions | shown x3, hidden x4 | hidden x7 | hidden x7 | 404 x7 | 404 x7 |
| test questions file | shown x3, hidden x4 | hidden x7 | hidden x7 | 404 x7 | 404 x7 |
| graph page | shown x3, hidden x4 | hidden x7 | hidden x7 | 404 x7 | 404 x7 |
| graph export | shown x3, hidden x4 | hidden x7 | hidden x7 | 404 x7 | 404 x7 |
| graph map | shown x3, hidden x4 | hidden x7 | hidden x7 | 404 x7 | 404 x7 |
| portfolio search | shown x3, hidden x4 | hidden x7 | hidden x7 | hidden x7 | hidden x7 |
| learned | shown x3, hidden x4 | hidden x7 | hidden x7 | 404 x7 | 404 x7 |
| chat | not named here x3, hidden x4 | hidden x7 | hidden x7 | 404 x7 | 404 x7 |
| knowledge health | shown x3, hidden x4 | hidden x7 | hidden x7 | 404 x7 | 404 x7 |
| source impact | shown x3, 404 x4 | 404 x7 | 404 x7 | 404 x7 | 404 x7 |
| portfolio health | not named here x3, hidden x4 | hidden x7 | hidden x7 | hidden x7 | hidden x7 |
| dependency impact | not named here x3, hidden x4 | hidden x7 | hidden x7 | hidden x7 | hidden x7 |
| applications list | not named here x3, hidden x4 | hidden x7 | hidden x7 | hidden x7 | hidden x7 |
| serviceops list | not named here x3, hidden x4 | hidden x7 | hidden x7 | 404 x7 | 404 x7 |
| API graph search | shown x3, hidden x4 | hidden x7 | hidden x7 | 404 x7 | 404 x7 |
| graph citations | shown x3, hidden x4 | hidden x7 | hidden x7 | n/a | n/a |
| keyword retrieval | shown x3, hidden x4 | hidden x7 | hidden x7 | n/a | n/a |
| chat fetch_source tool | shown x3, hidden x4 | hidden x7 | hidden x7 | n/a | n/a |
| chat fetch_source tool, derived | shown x3, hidden x4 | hidden x7 | hidden x7 | n/a | n/a |
| MCP fetch_source | shown x3, hidden x4 | hidden x7 | hidden x7 | n/a | n/a |

## Connector kinds and the sharing modes they may use

| Kind | Restricted (checked per member) | Every member (owner-approved, audited) | Unclassified |
|---|---|---|---|
| github | no - GitHub is read with one token; per-member access is not checked. | yes | refused before any call (`require_classified`) |
| jira | yes | yes | refused before any call (`require_classified`) |
| servicenow | no - ServiceNow decides who may open a record with access-control scripts run for each user, and this platform reads with one integration account: it cannot ask on each member's behalf. | yes | refused before any call (`require_classified`) |
| awx | no - This system is read with one service account; per-member access is not checked. | yes | refused before any call (`require_classified`) |
| rundeck | no - This system is read with one service account; per-member access is not checked. | yes | refused before any call (`require_classified`) |
| azure_automation | no - This system is read with one service account; per-member access is not checked. | yes | refused before any call (`require_classified`) |
| automation_list | no - This system is read with one service account; per-member access is not checked. | yes | refused before any call (`require_classified`) |
