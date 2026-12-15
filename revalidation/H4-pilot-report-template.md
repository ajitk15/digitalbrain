# H4 — Pilot report template (anonymized)

Fill from `manage.py pilot_report --days <window> --json <file>` (counts only: no application,
person, question or answer is named) and from the people in the pilot. Every figure states its
window and denominator. Nothing below is estimated by the platform.

## 1. Scope
- Window: `<from>` to `<to>` (`window` in the JSON). Applications in the pilot: `<n>` (count only).
- Participants: `<n>` by role (owner / contributor / viewer). Selection: `<how chosen>`.
- Baseline: how the same tasks were done before, measured on `<dates>` with `<method>`.

## 2. Measured by the platform (`pilot_report`)
| Measure | Value | Denominator / note |
|---|---|---|
| Chat answers | `chat.answers` | complete: `chat.complete` |
| Marked helpful | `chat.helpful` | of `chat.answers` |
| Reported wrong | `chat.reported_wrong` | of `chat.answers` |
| Unanswered (gap candidates) | `chat.unanswered` | |
| Triage runs / incidents / verdicts | `triage.runs` / `triage.incidents` / `triage.verdicts` | |
| Code Factory runs / delivered / failed | `code_factory.*` | |
| AI spend (receipts) | `ai_spend.amount` | `ai_spend.receipts` receipts, `ai_spend.applications` applications |
| Use by surface | `surfaces.rows[*].count` | share and change against the previous window |
| Knowledge health (per role) | `manage.py knowledge_health --as <pilot account>` | measures known of total |

## 3. Role-based task scenarios (timed by an observer, not the platform)
| # | Role | Task | Success criterion | Target |
|---|---|---|---|---|
| 1 | Owner | Set up a new application with prepared credentials to a first answer | First cited answer shown | ≤ 15 min setup, ≤ 5 min to first answer |
| 2 | Viewer | Open a frequently used application from the Overview | Application home shown | ≤ 2 interactions (measured 1, `E-interaction-counts.json`) |
| 3 | Operations engineer | Start an investigation of a new incident | Triage started | ≤ 3 interactions (measured 3) |
| 4 | Contributor | Find why an answer is missing and fix the source | Gap resolved, answer cites it | observer records time |
| 5 | Owner | Restrict a source and confirm answers stop citing it | No answer cites it | immediate |

Record per scenario: completed (y/n), time, errors, assistance needed, and a 1–5 confidence rating.
Usability scores come from people; browser automation does not establish them (E11).

## 4. Outcomes against the baseline
- Time per task, before and after (median and range, n).
- Repeat incidents and time to resolution, from the operations team's own records.
- Hours saved: only where a baseline exists; label as an estimate, avoid double counting.

## 5. Risks, incidents, decisions
- Security or privacy events, disclosure reports, permission-refresh backlog (`permissions.backlog`).
- Go / no-go recommendation, with the evidence row for each criterion.
