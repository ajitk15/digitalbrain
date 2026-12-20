# Enterprise pilot revalidation — 19 December 2026

**HOLD. 0 newly closed, 0 of 14 confirmed, 0 attested, 14 without evidence in the reviewed workspace.** No pilot or broader rollout is authorized by this review. The earlier 119 engineering confirmations were outside the closure count. No change was made to the tracker or deployment.

## What changed

[Claude’s status](ENTERPRISE_PILOT_STATUS.md) describes a pre-commit snapshot. The hidden-record count fix, two test updates and A9 guidance correction are committed in `a2c981bf7e774094916dc36df7dd331c68789438`. The local Windows launcher, configuration and settings panel edits are separate working-tree changes. CI covers the commit. Local focused tests also exercised the working copy. The full dirty working tree was not certified.

## Three decisions before a restricted pilot

| Gate | Independent result | What closes it |
|---|---|---|
| A10 | The restricted reader saw permitted records and a generic notice, with no hidden or total source count. The fully authorized owner retained the total. The new regression passed. | Data owner approves [policy v2](revalidation/A10-metadata-visibility-rule.md) for a build containing the fix, with scope, conditions and expiry recorded privately. If the policy changes, bind the new version before signing. |
| B9 | Six simulated enterprise cases used 12-hour checks and 24-hour expiry. Longest observed delay was 11.5 hours with normal responses and 23.5 hours during outage. Local export showed development with 24/72 hours. | Data owner agrees a positive maximum up to 72 hours for all applicable connectors. Operations measures the actual enterprise deployment, checks app and worker agreement and records B9-permission-windows.json. Verify production mode, enterprise settings and expiry within the agreed limit. Bind approval to the measurement. |
| D4 | PostgreSQL 16 CI passed point-in-time and lost-server restore, failover, restart and rollback. Restore 0.06 min, recovery point 0.38 min. CI used disposable containers. | Authorize isolated representative staging with backups, archived WAL, originals and keys. Operations verifies full restore in ≤60 min with ≤15 min loss, compares the original manifest and supplies D4-recovery.json and D4-restore-check.json plus operations-lead approval. Include standby and rollback for D5. |

**A10 decision scope.** Decide whether readers may infer hidden records exist and whether owner declarations suffice for shared imports. Plan items and benchmark questions can display withheld quotation or question counts. Decide whether to allow these related counts. Keep the optional mirror off and limit pasted links to sources all participants can read. SharePoint and GitHub links need special attention because they can bypass the owner declaration used for connector imports. Require changes before approval if these conditions are unacceptable. The tested v2 policy digest was `9e886f9dddeaceb62592436644e67559b52e42d44eae6b712edeaf71b5a5871b`. Recompute with `python revalidation/tools/gates.py <private-folder> --bind A10` at decision time.

## Evidence checks

- Ran the evidence reader on revalidation/evidence. All 14 entries reported no evidence. No qualifying private reports or approvals were located in the reviewed workspace. The documentation folder was excluded. No external approval system or authorized staging target was supplied. Docker was unavailable locally.
- In a separate temporary folder, supplied the genuine local B9 export and the current CI recovery file. The reader rejected development mode and the disposable recovery environment, identified missing terms, restore comparison and approvals. This did not change the evidence register.
- Local working copy ran 350 targeted tests covering reader visibility, permissions, revocation, gates, restore, setup and desktop flows. 348 passed, two skipped for database capabilities. Three overlapping tests were repeated to export measurements. The disclosure matrix had 875 checks, 794 denied, zero disclosures and zero missing authorized reads. The count regression was tested separately.
- [CI run 50466327873](https://github.com/ajitk15/digitalbrain/actions/runs/50466327873) passed all seven jobs. Each database suite ran 4,310 tests, with 70 skips on SQLite and 17 on PostgreSQL. Coverage was 88%. Desktop ran 82 tests. Mixed load offered 3,272 requests with zero failures across five phases. On both databases all 16 retrieval ranks matched the previous commit, 15/16 in the top three (93.75%). This regression set does not qualify for F3 or F6.

## Sponsor and delegated work

1. Name a sponsor, release owner, deputy, data owner and operations lead. Provide the authorized private evidence location and approval references if records already exist. Keep credentials and raw records out of chat and Git.
2. Obtain A10 and B9 decisions and schedule D4/D5. Use the [operator instructions](ENTERPRISE_PILOT_STATUS.md#b9--operator-instructions). Get release-owner authorization before launch.
3. Choose one organization, 3–5 applications, two owners per app, classified connectors, approved data and 30–50 participants. Time at least three tasks before enrollment.
4. Assign the [14-row register](ENTERPRISE_ACTIONS.csv) privately. Start D6 monitoring (30 days), F3 (500 reviewed questions including 80 held out) and H6 independent security and privacy review early. Arrange A9 tenant tests, B10 Jira checks and G2/G3 signed load validation. Follow F3 with F6 funded evaluation. Run H5 for 4–6 weeks after authorization and observe E11 usability with at least ten users.

Reassess on receipt of evidence. A passing test or an approval template alone cannot close a requirement.
