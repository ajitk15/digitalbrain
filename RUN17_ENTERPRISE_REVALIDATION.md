# Digital Brain · Run 17 follow-up and enterprise decisions

19 December 2026 · Windows desktop · local main `5c02ff3ec8cd03bdb2b1b0b239656308e2f4c783`

**0 of 14 enterprise requirements closed.** The latest change adds deployment settings. The available evidence shows no authenticated approval or qualifying deployment report for any of the 14. The existing 119 engineering confirmations remain separate. Do not count this change as an enterprise closure. The [prior independent review](RUN17_RESULTS.md) covered earlier code. This check covers the change since that review.

[Open the assignment register](ENTERPRISE_ACTIONS.csv) · [Prior implementation handover](CLAUDE_RUN17_HANDOFF.md) · [Gate definitions](revalidation/gates.json)

## What the sponsor needs to do now

1. **Name the release owner and deputy.** Identify the authenticated approval system, private evidence folder and accountable person with a due date for each row. If evidence exists elsewhere, provide its authorized location and decision references for revalidation. Do not send tokens or private session data in chat. Copy the blank register into a private location before adding names or links.
2. **Get the data owner’s decisions.** For A10, review [metadata rule v2](revalidation/A10-metadata-visibility-rule.md). Decide whether a reader can infer that hidden records exist, and whether an owner’s declaration is sufficient for a shared source without per-user checks. Record the approved policy version and digest or request revision. A10 requires a recorded policy decision.
3. **Set the access expiry limit with the data owner.** B9 asks how long a previous permission decision may be trusted if a source becomes unavailable. The new enterprise default is 24 hours, with rechecks every 12 hours. Recommend asking the data owner whether 24 hours is acceptable or a shorter limit is required. The gate permits a positive maximum no higher than 72 hours. Record the decision and have operations measure the deployed configuration. Do not treat the default as an approval.
4. **Authorize a representative staging environment and timed recovery drill.** Operations owns D4. Ask for production-sized PostgreSQL 16 staging, backups, WAL, a disposable recovery target and an agreed exercise window. Verify recovery in at most 60 minutes with at most 15 minutes of lost data and a full comparison. Schedule D5 in the same exercise.
5. **Select the pilot cohort before onboarding.** One organization, 3–5 applications, two owners per application, classified connectors, named people and approved data. Capture baseline times for at least three tasks before launch. Plan 30–50 participants for 4–6 weeks. No pilot launch until A10, B9, timed D4, connector classifications, application ownership and the release owner's decision are in place.

## What Claude implemented and what remains unverified

The commit adds a Docker Compose mode selection and a read-only administrator panel. The default Compose selection is demo. Setting `DIGITAL_BRAIN_MODE=enterprise` selects the enterprise image target and rendered defaults for the app, migration, worker and sandbox services. Demo functions default off and the author cannot self-approve by default. Explicit overrides and mounted configuration can change the effective settings. The administrator panel reports settings. It cannot provide an approval.

I checked the local runtime with `manage.py permission_rate --hours`. It reported **development, recheck 24 hours, expiry 72 hours**. This is not a measurement of the remote deployment. Docker was unavailable on this host, so I could not start or inspect an actual enterprise container stack. No live environment was changed. Ask operations to record the exact build revision, check the administrator panel and get the machine-readable result on the target deployment.

```powershell
python manage.py permission_rate --hours --json B9-permission-windows.json
```

Run in the deployment using a new private output location. Confirm production mode, expected enterprise configuration, appropriate overrides and expiry no greater than the signed limit. A production result alone does not establish the other enterprise requirements.

Additional Windows launcher edits appeared during this review. I ran all 42 setup and deployment tests against those working files. The sandbox child processes failed to initialize on the first attempt. All 42 passed outside the sandbox. The tests overlap the checks below. The local switch `start-all.cmd -Mode enterprise` retains existing custom permission settings and stays in development. The CI results below cover the committed revision only.

## Independent validation

- 249 local tests passed across deployment mode, all 14 gate controls, review integrity and evaluation datasets. This exercises test configuration rendering and the read-only panel. Django system checks, migration drift and Ruff passed.
- 25 local desktop tests passed. Chrome and Edge each returned 110 geometry checks with no reported problems. Both draft transfer replays, trace checks, navigation and the previously intermittent Knowledge Map case passed. 875 authorization checks had zero disclosures and zero missing permitted reads.
- Local Overview at 500 applications, SQLite, one client, 30 repetitions, measured owner p50/p95 of 191.2/297.0 ms and viewer 129.8/209.3 ms. Query counts were 88/76 at both 100 and 500 applications. All tested pages returned HTTP 200. This is a local measurement only.
- [GitHub Actions 50442788746](https://github.com/ajitk15/digitalbrain/actions/runs/50442788746) passed all seven jobs on `5c02ff3`. Each database suite ran 4,309 tests with 70 skips in verify and 17 in PostgreSQL. Coverage was 88%. The separate desktop job ran 82 tests.
- Mixed load offered 3,272 requests across five phases with zero failures. At 4× burst, p95 in milliseconds was 146.7 home, 108.4 search, 114.2 incident list, 162.2 incident detail and 134.9 chat. All passed CI limits. G2/G3 still need the pilot workload signed off and tested on representative infrastructure.
- SQLite and PostgreSQL had identical rankings to the previous Run 17 scorecards on all 16 questions. Top three was 15/16 (93.75%) and mean reciprocal rank was 0.849. The API token issuance and rotation question remained outside the top three. The small regression set cannot establish F3 or F6.
- `gates.py revalidation/evidence` returned 0 met, 0 attested, 14 with no evidence and no-go. No matching approvals, qualifying named gate reports or original up.jsonl/sessions.csv were located in the reviewed workspace. The documentation folder was excluded. External private systems remain unverified. The reviewed seed had 16 drafts awaiting review, zero reviewed and zero reviewers. No real external exercise was simulated or signed.

## Delegate the remaining work

| Gate | Role to assign | Action and completion test |
|---|---|---|
| A10 | Data owner | Route the version 2 metadata policy to the data owner for a private decision. Accept or revise the hidden-record inference and sharing rule for sources with no per-user access. Record the exact policy digest and expiry. |
| B9 | Data owner | Get an agreed maximum permission revocation delay for every applicable connector. Consider 24 hours only if acceptable. Operations export permission_rate --hours in the actual production deployment. Expiry must be within the approved positive limit of at most 72 hours. |
| D4 | Operations lead | Provide representative PostgreSQL 16 staging, backups, WAL and a maintenance window. Timed lost-server and point-in-time restore with full manifest comparison including originals and keys. Recovery within 60 minutes and loss at most 15 minutes. |
| D5 | Operations lead | Schedule standby promotion, restart and rollback with D4. Record each outcome against the same staged revision and verify the app after every transition. |
| D6 | Operations lead | Provide an outside monitor and agreed maintenance windows or the original authorized log. At least 30 days and 99.9% availability with unknown time counted as down. Use availability/5. Keep the underlying log private. |
| A9 | Security owner + tenant administrator | Arrange approved SharePoint and ServiceNow test tenants and delegated identities. Test two or more identities per tenant before and after withdrawal. Verify lost access and unchanged authorized access. |
| B10 | Jira administrator | Authorize a bounded read-only run against an actual board. At least 200 scheduled checks answered with zero failures. Demonstrate sustainable throughput within the recheck window. |
| G2 | Pilot owner | Approve actual peak requests per minute, workload mix and response limits. Representative PostgreSQL and real Redis. All repeats pass peak, 4x burst, after-burst and noisy-neighbour limits. No assumed workload. |
| G3 | Pilot owner | Agree the limits at twice the measured peak. Pass sustained 2x peak on the same signed profile and revision. |
| H5 | Business sponsor | Select one organization, 3–5 apps, two owners per app and 30–50 named participants. Approve data and classify connectors. Time three or more tasks before and after a 4–6 week authorized pilot. Compare results and confirm zero disclosures. |
| E11 | Product owner | Recruit at least 10 users with at least 3 per participating role, including accessibility and scaling coverage. Observed unassisted completion above 90%, SUS above 80, median first answer under 5 minutes and setup under 15. Re-score the original private sheet with usability/4. |
| F3 | Knowledge owner | Assign subject experts and at least two reviewers to build the independent dataset. 500 unique source-backed reviewed questions, at least 80 held out. No ambiguous, disputed or stale decisions. Freeze digest. |
| F6 | Data owner + budget owner | Approve dataset scope, provider, credentials through the secret store and spend limit. Use the F3 digest. Score every question, report held-out counts separately. At least 90% top-three and 95% supported claims, no disclosures, drift or regression, within budget. |
| H6 | Security officer + privacy officer | Commission independent security assessment and a privacy review. Both officers confirm completion after retest, with no critical or high findings open. |

Start D6 early once authorized. It needs 30 days and at least 99.9% availability. Reuse valid original records if available, regenerate reports as availability/5 and usability/4, and bind fresh decisions to version 11 criteria. Run the 4–6 week pilot alongside monitoring where permitted. Schedule E11 during the pilot, F3 review and H6 assessment in parallel, and F6 after the knowledge owner freezes the dataset. Use the same signed environment for G2 and G3. Keep raw logs, reviewer identities and approvals outside the public repository.

**Next decision point.** Reassess the pilot when A10, B9 and D4 artifacts and the scope decisions are available. Departmental and enterprise release remain on hold. Recheck as evidence arrives. No additional numbered engineering run is needed for approvals.
