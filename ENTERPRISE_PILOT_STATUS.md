# Enterprise pilot status

19 December 2026 · revision under test: `a2c981bf7e774094916dc36df7dd331c68789438`, pushed to `main` ([checks](#what-was-tested))

## Decision: HOLD

**0 of 14 enterprise requirements are confirmed, the same as before. 0 are attested.** The restricted pilot cannot
start: A10, B9 and D4 have no approval and no qualifying evidence, no release owner is named, and there is no
enterprise deployment to measure. Departmental and enterprise rollout stay on hold.

A10 needs only a person's decision and can be approved today. One defect that made its wording untrue was found and
fixed here. B9 also needs a running enterprise deployment, and D4 needs staging.

## Before and after

| Measure | Before | After |
|---|---:|---:|
| Enterprise requirements confirmed | 0 of 14 | **0 of 14** |
| Attested, waiting for the release owner | 0 | 0 |
| Qualifying evidence files found | 0 | 0 |
| Engineering confirmations in the tracker | 119 | 119, not changed here |
| Pages found telling a reader how many source records are hidden from them | 1 | **0** |
| Enterprise 12/24-hour default tried against a failing Jira (simulated) | Never | 6 cases, longest delay 23.5 h |
| A10, B9, D4 and D5 forms checked against the gate reader | No | Yes, with invented values, since deleted |
| Independently reviewed questions (F3) | 0 of 500 | 0 of 500 |

**Verified closures: none.** Nothing done here counts as enterprise evidence.

### Fixed here

- **A reader was told how many records were hidden from them.** A source written from restricted records and later
  shown to every member said "Written from 2 records" and "1 you cannot open". The A10 rule says a reader cannot learn
  how many. The page now says only that some are not listed. The regression test failed before the fix and passes after
  it. No title, text or id was shown. The 875-check disclosure matrix looks for those, not for counts, so it had passed.
- **The enterprise permission default had never been simulated.** The existing revocation test now covers 12 and 24 hours.
- **The A9 instructions were wrong about SharePoint.** They said its imports need an owner's sharing statement. They do not.

## The 14 gates

"None" means no evidence file and no approval was found in this workspace. Private systems were not available to check.

| Gate | Evidence checked | Result | Blocker | Next owner and action |
|---|---|---|---|---|
| **A10** Metadata rule | Rule v2 against the code; disclosure and permission tests | None. Ready to decide | A decision | Data owner: [approve or revise](#a10--decision-for-the-data-owner) |
| **B9** Revocation delay | This machine: development, 24/72 h. Enterprise default: 12/24 h | None | No deployment; no signed limit | Data owner signs a number; operations [export it](#b9--operator-instructions) |
| **D4** Restore | CI drill on `a2c981b`: passed on a small made-up database, restored in 0.06 min, 0.38 min lost | None. The gate refuses CI figures | Staging, backups, WAL | Operations: [run the exercise](#d4-and-d5--one-recovery-exercise) |
| **D5** Failover, rollback | Same CI drill: failover, restart and rollback passed | None. Same reason | Staging with a standby | Operations: same exercise |
| **D6** Availability | Searched for an original monitoring log: not found | None | 30 days of outside monitoring | Operations: start the watch the day staging or the pilot is up |
| **A9** Delegated access | Tool and its help | None | Test tenants, two or more people's tokens | Security owner and tenant administrator: approve test tenants |
| **B10** Live Jira rate | Tool and its help | None | Permission to ask a real board | Jira administrator: approve at least 200 read-only questions |
| **G2** Peak load | CI mixed load on `a2c981b`: passed, on an assumed workload | None. `agreed_by` is empty | Signed workload; representative hardware | Pilot owner: sign the real peak and limits |
| **G3** Twice peak | Same CI run | None. Same reason | Same | Pilot owner: agree the limits at twice peak |
| **H5** Pilot | Report template, pilot counts command | None | Release approval; cohort; baseline | Business sponsor: name scope and people, time three tasks first |
| **E11** Usability | Searched for an original session sheet: not found | None | 10 or more real users | Product owner: recruit, at least three in each role |
| **F3** Reviewed questions | Seed file: 16 drafts, 0 reviewed, 0 reviewers | None | 484 more questions; two or more reviewers | Knowledge owner: assign writers and reviewers |
| **F6** Live-model evaluation | Nothing to read; needs F3's frozen digest | None | F3, provider, budget | Data owner and budget owner: approve after F3 |
| **H6** Independent assessment | Assurance pack | None | An assessor and a privacy officer | Security and privacy officers: commission both |

The 16-question regression score (15 in the first three) is kept apart. It says nothing about F3 or F6.

## A10 — Decision for the data owner

**Policy:** [A10-metadata-visibility-rule.md](revalidation/A10-metadata-visibility-rule.md), version 2
**Policy digest:** `9e886f9dddeaceb62592436644e67559b52e42d44eae6b712edeaf71b5a5871b`
**Criteria digest:** `480b24e353d65270990d64cb0769a11b8e9708ecb7a735b04e96b23ed9d870b1`

> **Request.** Approve or revise metadata visibility rule version 2, for one restricted pilot in one organization with
> 3–5 applications, until the date you give (at most 365 days; we suggest the end of the pilot).
>
> 1. **Can a person tell that hidden records exist?** Yes. They never see a title, text or id, or how many records are
>    hidden. They can tell that some are: a version's size shows as "—", and an old answer says it cited a source they
>    can no longer open. Is that acceptable?
> 2. **When does an owner's statement replace a check of each person?** For ServiceNow, GitHub and automation
>    connectors. An owner states, on the record, that every member may see everything the connector imports. After
>    that, nobody's individual access is checked. Is that enough for the pilot's sources?
> 3. **Decision:** approve version 2 with the conditions below / revise (say what to change) / decline.

**Differences between the rule and the product. Read these before signing:**

| What the rule does not say | Suggested condition for the pilot |
|---|---|
| SharePoint and GitHub **links** need no owner's statement. An owner or contributor pastes one and every member can read what it imports | Leave SharePoint unconfigured. Use GitHub links only for repositories every member may read |
| A plan item says how many quotations were held back. The test-questions page says how many questions are about records the reader cannot open | Accept both, or ask for them to be removed |
| The optional Git mirror writes counts of withheld sources into the repository | Leave the mirror off, which is the default |
| The rule gives 72 and 24 hours as the defaults. Enterprise mode uses 24 and 12 | The B9 number is the one that counts |
| The count defect above is fixed from `a2c981b` onwards | Approve for that build or a later one |

**Recommendation:** approve version 2 with these conditions. A change to the rule's text makes a version 3 with a new
digest, and this request would need to be issued again.

To record it, the data owner adds this to the private `approvals.json`, and the approval system holds the real decision:

```json
{"A10": {"by": "", "role": "data-owner", "on": "", "until": "", "decision": "approved",
  "criteria": "480b24e353d65270990d64cb0769a11b8e9708ecb7a735b04e96b23ed9d870b1", "evidence": {},
  "policy": {"version": "2", "sha256": "9e886f9dddeaceb62592436644e67559b52e42d44eae6b712edeaf71b5a5871b"}}}
```

## B9 — Operator instructions

**First, the data owner signs one number:** the most hours a removed person may go on reading if the source system
stops answering. It must be over 0 and at most 72, for "every connector that checks source permissions". Today that is
Jira only.

What the settings mean, simulated with an import every hour. A real Jira's speed is B10:

| Recheck / expiry | Jira answers normally | Jira stops answering | Questions sent to Jira, per import |
|---|---:|---:|---:|
| 24 / 72 h (standard) | 23.5 h | 71.5 h | 19 |
| **12 / 24 h (enterprise default)** | **11.5 h** | **23.5 h** | **36** |
| 4 / 12 h | 3.5 h | 11.5 h | 102 |

**Then, in the target deployment,** from the folder it is deployed from. Use a new private folder for the output:

```bash
git rev-parse HEAD && docker compose images app
docker compose exec app python manage.py permission_rate --hours --json /tmp/B9-permission-windows.json
docker compose cp app:/tmp/B9-permission-windows.json <private folder>/
```

1. Check that the file says `"mode": "production"` and that `expires_hours` is no more than the signed number.
2. **Check that Administration → Settings says Enterprise.** A hosted demo also reports `production`, so the file alone
   does not show which one it is.
3. If workers run separately, run the first `exec` line in `worker` as well. The figures must match: the worker does the checks.
4. If the number is too high, set `DIGITAL_BRAIN_PERMISSION_EXPIRES_HOURS` and `DIGITAL_BRAIN_PERMISSION_RECHECK_HOURS`
   for every service and deploy again. Expiry must be at least twice the recheck. A mounted configuration file overrides both.
5. Print what the approval must carry: `python revalidation/tools/gates.py <private folder> --bind B9`. The entry also needs
   `"terms": {"maximum_revocation_delay": {"value": <hours>, "unit": "hours", "scope": "every connector that checks source permissions"}}`.

**Missing inputs:** the signed number, the deployment's address, somebody with access to it, and the private folder.
This machine reads `development`, 24 and 72, which cannot close B9.

## D4 and D5 — One recovery exercise

**Nobody has been authorized to run this, and nothing was run.** It needs written authorization naming an isolated staging
target, and a window. `recovery_drill.py` cannot stand in for it: it makes its own small database, and the gate refuses
its report. Use it only to practise (it needs Docker): `python revalidation/tools/recovery_drill.py <folder> --json practice.json`.

**Have ready**

- PostgreSQL 16 with production-sized data, WAL archiving, a finished base backup and a streaming standby.
  `docker-compose.yaml` provides no archiving, backup or standby.
- Copies of the originals (the bucket, or the `app-runtime` volume), `platform-secrets`, `managed-credentials` and
  `connector-credentials`. Without the keys, masking and authenticator data cannot be read.
- An empty, isolated restore target with **outbound network blocked**. Otherwise its scheduled imports and paid AI calls run for real.
- The full commit being tested, the previous release's image, and somebody writing down times.

**Stop if** the target is not the authorized one; `failed_count` in `pg_stat_archiver` is rising or the last archive is over
15 minutes old; the base backup or the keys have no second copy; the restored system can reach the internet; or the window is
about to end. Keep the old primary stopped, not deleted, until operations sign.

| # | Step | Pass |
|---|---|---|
| 1 | `SELECT last_archived_time, failed_count FROM pg_stat_archiver;` and `SELECT client_addr, state FROM pg_stat_replication;` | Recent, not failing, `streaming` |
| 2 | Stop the application. `manage.py verify_restore --record manifest.json`, then note `SELECT clock_timestamp();` as **T**. Start it again, add one marked test source, run `SELECT pg_switch_wal();` | Manifest written, T noted |
| 3 | **Point in time. Start the clock at the decision to restore.** On the isolated target: base backup, `restore_command`, `recovery_target_time = 'T'`, `recovery_target_action = 'promote'`, `recovery.signal`. Put back originals and secrets | Server promoted |
| 4 | `manage.py verify_restore --compare manifest.json --json > D4-restore-check.json`. Sign in, open an application and a source. **Stop the clock** when people could work | `ok` and `complete` are true; the test source is absent |
| 5 | **Failover (D5).** Write a timestamp every second to a scratch table. Kill the primary, run `SELECT pg_promote(true, 60);` on the standby, move the address. Do not restart the application | `/health/ready` recovers; `verify_restore` passes; a write works |
| 6 | **Restart (D5).** Restart the new primary under the running application | Same three checks |
| 7 | **Lost server. Start the clock.** Build a server from the base backup and the archive only. `manage.py verify_restore`, then sign in. **Stop the clock.** Data lost = last timestamp written, less the newest one recovered | Passes; at most 60 minutes, and 15 lost |
| 8 | **Rollback (D5).** Run the previous release on the current schema, without migrating. Sign in, open, search. Return to this release and run `verify_restore` | Works both ways |
| 9 | Remove the isolated copy, since it holds real data and keys. Drop the scratch table. Rebuild the standby | Staging as it was |

**Write `D4-recovery.json`** from what was measured. D5 is read from the same file. `restore_minutes` is the longer of steps 4
and 7. Each outcome is true only if its step passed, and `passed` only if all five are:

```json
{"environment": "staging", "passed": null, "revision": "<full commit>", "restore_minutes": null, "recovery_point_minutes": null,
 "outcome": {"point_in_time": null, "lost_server": null, "failover": null, "restart": null, "rollback": null}}
```

## Pilot scope, once the hold is lifted

One organization, 3–5 applications, two owners for each, 30–50 named people, approved data, every connector classified by its
owner. Run it for 4–6 weeks with `DIGITAL_BRAIN_MODE=enterprise`. Before anybody is added, time at least three tasks the old
way (answering a question, investigating an incident, analysing a ticket) and enter them under Knowledge health.

## What was tested

| Check | On | Result |
|---|---|---|
| **CI, seven jobs ([run 50466327873](https://github.com/ajitk15/digitalbrain/actions/runs/50466327873))** | `a2c981b`, which has this session's fix | **Passed** |
| Full suite in CI, on SQLite and again on PostgreSQL 16 | Same | 4,310 run each, 0 failed; 70 and 17 skipped |
| Scorecard in CI, on both databases | Same | No regressions |
| Full suite on this laptop | The earlier commit plus all local changes, without the CarePath edit | 4,320 run, 72 skipped, **4 errors** while the laptop slept. The two modules they were in passed when run again (29 tests) |
| Full suite on this laptop | Working copy before the fix | 4,319 run, **3 failed**, 72 skipped |

**Why four errored on the laptop.** It went to sleep during the run. Two errors are the browser reporting that the network
was suspended, and two are timeouts. CI ran the same tests without interruption and they passed.

**Why three fail in the working copy.** An uncommitted edit under `documentation/demo/carepath` fixes a bug that
`test_factory_pack` expects to find there. It looks like a Code Factory demonstration result. It was left as it was and is
not a product fault. Do not commit it with the rest.

**Not covered by CI:** the changes that were here before this session and are still uncommitted: the Windows `-Mode` switch,
its settings panel, its tests and the notes about it. They passed on the laptop, apart from the interruption above. Docker
is not installed on this machine, so no container was run here.

## Needed from you

1. **Is there an enterprise sponsor and a deployment?** Without an organization, named people and a place to run it, none
   of the 14 can close. If this stays a personal project for now, leave it on hold; there is nothing more to engineer.
2. **Name** a release owner and a deputy, the approval system that records decisions, and a private evidence folder.
3. **A10:** send the request above to the data owner, or decide it yourself if that is your role.
4. **B9:** get one number of hours from the same person. 24 is the enterprise default.
5. **D4 and D5:** authorize an isolated staging target, an operations lead and a date.
6. **Pilot:** name the organization, applications, two owners each, 30–50 people, approved data and each connector's
   classification. Set a date for timing the three tasks.
7. **Start now, because they take longest:** an independent assessor and a privacy officer (H6), and question writers with at
   least two reviewers (F3).
8. **Access, when ready:** test SharePoint and ServiceNow tenants (A9), a Jira board (B10), the real peak load and its limits
   (G2, G3), a provider and budget (F6), ten or more users (E11), and a machine outside the deployment for 30 days (D6).
9. **Original logs:** if a monitoring log or usability sheet exists anywhere, say where. Both can be scored again.

Keep names, approvals, credentials and raw logs out of this repository: it is public.
