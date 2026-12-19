# The fourteen gates that wait on people or an environment

What engineering could prepare is prepared. **None of these gates is met, and none can be met from
this repository alone.** Each section says what exists, what only the enterprise team can supply,
the command to run, and the file it leaves behind.

Put every file in one folder and read them together:

```
python revalidation/tools/gates.py <folder>
```

It answers *attested*, *not met*, *invalid evidence* or *no evidence* for each gate. **It never says met or go**:
a name in a file proves nobody signed, so somebody must confirm each approval with the person named.
A missing file, a missing figure, an unnamed or future approval is *no evidence*, never a pass. A figure that
cannot be what it says - a share of 90 for 0.90, a count below nothing, a digest that is not one - or two figures
that contradict each other are *invalid evidence*: correct the file. For the files people write by hand,

```
python revalidation/tools/gates.py <folder> --template F6
```

prints each with every figure asked for and nothing filled in, which is no evidence until somebody does. The
criteria are in [gates.json](gates.json). Approvals go in `approvals.json` in the same folder:

```json
{"B9": {"by": "full name", "role": "data-owner", "on": "2027-01-15", "until": "2027-07-15",
  "decision": "approved",
  "criteria": "<digest>", "evidence": {},
  "terms": {"maximum_revocation_delay": {"value": 24, "unit": "hours",
            "scope": "every connector that checks source permissions"}}}}
```

`gates.py <folder> --bind B9` prints the digests to copy in. Roles are the ids in `approvers`; a gate with
two needs a list of two approvals from different people. Changed criteria, evidence or policy text ends an approval.

An approval says when it ends (`until`). The reader refuses one longer than 365 days; that is this tool's own
ceiling, not the enterprise's policy, which may well be shorter. To take one back, the same person adds an
entry with `"decision": "revoked"` (or declined, withdrawn, rejected): it stands until they approve again on
a later day. A decision word the reader does not know blocks the gate rather than passing it.

Keep that folder out of this repository: it is public, and the folder will name people and systems.

## From attested to authorized

This repository holds no release authority, and nothing in it can grant one. What it makes is a package to
take to whoever does:

```
python revalidation/tools/gates.py <folder> --package release.json
python revalidation/tools/gates.py <folder> --verify release.json
```

The package lists the criteria, each file's SHA-256, the policy versions and the attestations, and leaves
`authorization` empty. Its own SHA-256 is printed. **The release owner records that digest, with their decision,
in the enterprise's existing approval system** - a change ticket, a signed document, whatever already says who
signed - and that record is the authorization. `--verify` says what changed since: a file, a criterion, an
approval that ended or was taken back.

| Question | Who answers it |
|---|---|
| Who is the release owner? | Not named yet. The enterprise names one person, and a deputy |
| Which system records the decision and proves who made it? | Not named yet. One that signs people in and keeps history |
| Is each attested approval real? | The release owner asks each person named, outside this folder |
| Does the package still describe what is being released? | `--verify`, on the day, at the commit being released |

## At a glance

| Gate | Prepared | Only the enterprise team can |
|---|---|---|
| A9 Delegated access | `manage.py delegated_access` compares each person's own token with what they should open | Supply a test tenant, an app registration with delegated consent, two or more people's tokens |
| A10 Metadata rule | [Rule](A10-metadata-visibility-rule.md) written, each line held by a test; version sizes now follow the reader | Approve it, or change it |
| B9 Revocation delay | `[permissions]` hours may be shortened in configuration, never lengthened; `permission_rate --hours` says what a deployment enforces | Agree the number, then set it |
| B10 Live Jira rate | `manage.py permission_rate` asks a real board's own questions, read-only and bounded | Approve a Jira to ask |
| D4 Restore, RTO/RPO | `recovery_drill.py` does it on PostgreSQL 16 in CI | Do it on the deployment's engine, storage and data size |
| D5 Failover, rollback | The same drill: standby promoted, server restarted, previous release run | Do it in staging |
| D6 99.9% available | `availability.py watch` and `report` | Run it outside the deployment for the agreed window |
| E11 People | [Session kit](E11-session-kit.md), `usability.py` scoring | Bring ten or more people |
| F3 500 questions | Review sheets, two-person rule, progress count | Write and review them |
| F6 Live model | `measure_agents --estimate` prices it first; every pack and the drift check are ready | Approve the data, provider and budget |
| G2 Peak load | `manage.py load_mixed` runs in CI on PostgreSQL and Redis | Say what peak is; run it on the pilot's machine |
| G3 Twice peak | The same run's second phase | Agree the objectives |
| H5 Pilot | Report template, `pilot_report`, time-saved measures | Run it for four to six weeks |
| H6 Assessment | [Assurance pack](H6-assurance-pack.md) | Commission the assessor and privacy officer |

## A9 — Delegated access for SharePoint and ServiceNow

Both are read with one service account. A ServiceNow connector imports only where an owner states,
audited, that every member may see all of its records. **A SharePoint link asks for no such statement**: an
owner or contributor pastes it, the form says it is read as the application, and every member may open what
it imports - so leave SharePoint unconfigured in the pilot. Reading as each person is **not built**: whether it
can be relied on depends on the tenant, and this measures that first.

1. In a *test* tenant, register an application with delegated permission (`Files.Read` for
   SharePoint; a ServiceNow OAuth application) and obtain a token for at least two people.
2. Mount each as the secret file `delegated_<name>`; names are labels such as `reader-a`.
3. The tenant's administrator writes the scenario: each record and who may open it. Include records
   somebody is refused, or the check says it proves nothing.
4. `manage.py delegated_access scenario.json --json first.json`.
5. The administrator removes somebody from a record and takes them off its `may_open`. Run again:
   `manage.py delegated_access scenario.json --before first.json --json A9-servicenow.json` (and
   `A9-sharepoint.json`). The gate needs `revocation.proved`: opened then, refused now. Note how long
   after the change you asked: caches in the source system are its own.

It reads one field of each record, stores nothing, and treats an expired token or no answer as a
failure, not a refusal. **If it passes**, per-member access for that system becomes engineering work
with a known answer; until then keep those connectors off or classified as shared.

## A10 — Metadata visibility

Read [the rule](A10-metadata-visibility-rule.md) and its open decisions. One exposure listed there
before is gone: a version's size is now counted from what the reader may open.

## B9 — Maximum revocation delay

Today: a person removed in Jira loses access when the next check runs, at most every 24 hours
(`recheck_hours`), and at the latest 72 hours after the last successful check (`expires_hours`) even
if Jira never answers again. Removing somebody in this platform is immediate. To promise less:

```toml
[permissions]
recheck_hours = 4
expires_hours = 12
```

or `DIGITAL_BRAIN_PERMISSION_RECHECK_HOURS` / `_EXPIRES_HOURS` in the container. Longer is refused.
Shorter costs more questions to Jira: check the number with B10 before agreeing it.

What the windows mean in hours somebody goes on reading, from the platform's own refresh run hourly against a
simulated Jira and clock ([figures](evidence/B12-revocation-delay.json); a real Jira's speed is B10's):

| Jira | Longest, at 24 and 72 | Longest, at 4 and 12 | Requests, 4 and 12 against 24 and 72 |
|---|---:|---:|---:|
| Answers everything in one import | 23.5 h | 3.5 h | about 5.5 times as many an import |
| Needs twelve imports for the whole board | 23.5 h | 11.5 h | about 2 times |
| Says "slow down" after 30 questions | 23.5 h | 11.5 h | about 1.8 times |
| Needs longer than access is believed | 69.5 h | 11.5 h | the same: access closes instead |
| Stops answering at the moment of removal | 71.5 h | 11.5 h | - |

So the number to agree is `expires_hours`: it holds whatever Jira does. The usual delay is `recheck_hours`, and
only where imports keep up. After setting it, prove it once on the real board: remove a test account from one
issue, and note when it stops opening here.

The number agreed has to be the number enforced. In the deployment, once it is set:

```
manage.py permission_rate --hours --json B9-permission-windows.json
```

The gate compares its `expires_hours` with the approval: 24 agreed while the deployment allows 72 is *not met*.

## B10 — Live Jira throughput

`manage.py permission_rate --project --records 5000 --members 60 --ms 120` works the sums out with no
request. Against an approved Jira, after one import with permissions enforced:

```
manage.py permission_rate <connector id> --as <owner> --calls 200 --json B10-permission-rate.json
```

At most 200 read-only questions (2,000 is the hard limit), stopped at the first "slow down".
`board.keeps_up` says whether every record is checked again before its access expires.

## D4, D5 — Recovery, failover, restart, rollback

`python revalidation/tools/recovery_drill.py <folder> --json recovery.json` needs Docker. CI runs it
on every push and keeps `recovery-evidence`. It recovers to a moment and compares with a manifest,
rebuilds a lost server from the archive, fails over and restarts under the running application, and
runs the previous release on the new schema.

It proves the procedure, not the time: its database is small and its storage is a CI disk. In
staging, do the same five things with the engine's own tools - `manage.py verify_restore --record`
before and `--compare` after - and write `D4-recovery.json` with the same names:

```json
{"environment": "staging", "passed": true, "revision": "<full commit>", "restore_minutes": 0, "recovery_point_minutes": 0,
 "outcome": {"point_in_time": true, "lost_server": true, "failover": true, "restart": true, "rollback": true}}
```

And on the restored system, with the manifest recorded when the backup was taken:

```
manage.py verify_restore --compare manifest.json --json > D4-restore-check.json
```

It reads every original, key, index and record count against the manifest, and names an index, unique key or
table's row security that the restore left out (a dump restored past an error does). The gate needs `ok` and `complete`
(compared, and no file left unread). `restore_minutes` runs from deciding to restore until people can work. The targets are 60 and 15.
WAL archiving, base backups and a standby are **not** part of `docker-compose.yaml`: the operator
provides them, or a managed PostgreSQL does.

## D6 — Availability

From a machine outside the deployment's host and network, kept running:

```
python availability.py watch https://brain.example.com --log up.jsonl
python availability.py report up.jsonl --days 30 --target 99.9 --maintenance windows.json --json D6-availability.json
```

Minutes nobody watched count as down, so a watcher that stops cannot help the figure. 99.9% of
thirty days is 43 minutes - 2,592 seconds exactly, and 2,593 fails: the report counts whole seconds and
compares them exactly, never a rounded share. Only a line whose `up` is `true` or `false` (not `"false"`),
with a readable time and interval, each named once, is an answer; any other line is counted as ignored. Two answers at one
moment count the worse. Maintenance windows that overlap are counted once. An answer speaks until the next
one only when that comes within its interval and half of it more, in whole seconds: an answer a second late
is a missed one at `--every 1`. Otherwise it speaks for its own interval, and the rest is unknown - so a
missed answer, or a line that cannot be read, is never up (Run 14: either used to be spoken for by the
answer before it; Run 15: at one answer a second, one missed second still was).

**No answer speaks for more than 300 seconds, however soon the next one comes** (Run 16: an answer every 450
seconds that said 300 was read as a month with nothing missed, and met the gate). A line that names a longer
interval is not an answer, and `watch` refuses to write one. Leave `--every` at 30. `watch` waits its interval
*after* each answer, so at `--every 300` the answers come 301 seconds apart or more, every late second is
unknown, and a month of them is 99.67% at best: no service could pass.

The report is `availability/5`: the window, the first answer, the seconds counted, up, down, unknown and
maintenance, and the `observations` they were made from - every answer in runs (`43200 up every 60 after
60`) and the maintenance windows. They are in the file `--json` writes and left out of the screen. **The
reader makes every figure again from them** and compares each one the file states (Run 15): a report that
says 43,201 answers where its observations hold 43,200, or an outage longer than the time it was down, is
invalid evidence, and a report without them is none. Before, totals that agreed with each other were enough.
The reader also works out, from the moments of the answers alone and with code of its own, the most seconds
they could cover at 300 apiece, and a report that counts more is invalid evidence: the same fault in the
collector and in the reader that reuses it is otherwise one neither sees (Run 16).
A report made by an earlier collector - no `schema`, or `availability/2` to `/4` - is not attested, and nor is
an approval of one: run `report` again on the same log. If no report can be made, the `--json` file says so
and is not met; it is never left holding an older result. Observations are not proof either: somebody can write them by hand, so
the operations lead still confirms where the log came from.

## E11 — People

[Session kit](E11-session-kit.md). At least ten people, three in each role that takes part. Browser
tests do not stand in for this.

The score is `usability/4`. The sheet's first row names each column once, in any order, and every row after it
has one cell for each: a column named twice, missing, blank or unknown, a row of another length or a quote left
open refuses the whole sheet, with exit 2 and a score that is not met (Run 16: with two `helped` columns only
the last was read, so `y` then `n` was a person nobody helped). Names are compared without case, outer or
repeated spaces or a byte-order mark, and so are labels: `P01` and `p01 ` are one person. Each person has one role, one attempt at each task and one complete
usability scale; a second one, a missing answer or an impossible value is a named fault and the score
is not met, so the order of the rows changes nothing (Run 13: a second scale used to replace the first).
The file says what was wrong of "somebody"; which person it was is printed on the observer's own screen only.
Beside its figures the score keeps what they came from, with no label and no name: the tasks each person
tried, by role (`tried`), every unassisted time and each person's scale score. The reader makes every figure
again from those and judges them against `gates.json`'s limits, not the file's own (Run 15: ten people with
two attempts between them used to be attested, since the totals agreed with each other). A score from before
it - `usability/3` or earlier, or none - is not attested: run `score` again on the same sheet. An independent
reviewer confirms a score by scoring the kept sheet again: the same sheet makes the same file, byte for byte.

## F3 — 500 reviewed questions

There are 16, all drafts. Somebody writes questions in a spreadsheet with the columns `question`,
`expected` (source names, ` | ` between them) and `domain`; then, for each reviewer:

```
manage.py eval_dataset old.json --questions ana.csv --reviewer ana --out questions.json
manage.py eval_dataset questions.json --sheet ben.csv --reviewer ben
manage.py eval_dataset questions.json --reviews ben.csv --reviewer ben --out questions-2.json
manage.py eval_dataset questions-2.json --progress > F3-progress.json
```

The `decision` column takes *accept*, *change* or *reject*. Nobody reviews a question they wrote,
under any spelling of their name; a change waits for another person; a disagreement is a draft again.
The sheet never says which half a question is in. Two questions worded almost alike on opposite sides of the
split are pointed out: merge or reword one. At about three minutes a question, 500 is 25 hours of writing and
25 of review: split it across domains and say where each question came from.

**A decision is about the version its reviewer was shown.** Each row ends in a `binding` column: leave it as it
is. It names the dataset, the question's version - its text, expected sources, domain, author, split and how
often it was changed - and whose sheet it is. A row is refused, and the rest of the sheet still read, when the
question has changed since, when the sheet is of another dataset or was exported for somebody else, or when
what it shows was edited: write a change in `new_expected` or `new_domain`. Two people can work at once, in any
order. When one changes a question the other has, the other's decision on that question is refused: export
their sheet again, which holds only what is still theirs to decide.

**The reviewed count is one number**, the same in the check, the progress, each half, each domain and the score.
It counts questions, not rows:

- A question with no usable source cannot be accepted or counted. Name each source by at least three characters
  of its title or link; a question, a domain and an author are needed too.
- One written down twice counts once. Where its rows were accepted with different answers, or one person accepted
  the answer another rejected, it counts for neither and the file has an error: reject the wrong one.
- One in both halves counts in neither. Case, punctuation, spacing and how an accent is stored do not make a
  second question; a vowel sign in Hindi, Thai or Arabic does.
- `reviewers` are the people whose acceptance a counted question rests on (`reviewed_each` says how many each).
  Somebody who only rejected, or whose decisions are all out of date, is in `participants`.
- `to_compare` lists questions on opposite sides of the split that are worded nearly alike, for somebody to read.

`count_reached` says the number was reached. It approves nothing: the knowledge owner does.

The same is asked of what is already kept. A question counts only while somebody else's *accept*, of the
question as it now reads, is beside it. Edit the file by hand and the question is `stale`, the command fails
and the gate refuses it. A dataset reviewed before this existed is stale too, because nothing recorded what
each person saw:

```
manage.py eval_dataset old.json --reopen --out new.json
```

makes those questions drafts again and keeps every old decision as history. Sheets without the column are
refused whole: export them again. The binding finds a stale, mixed-up or edited sheet. It is not a signature:
whoever can write the dataset file can write anything in it, so who reviewed what is confirmed with the people
named, as every approval is.

## F6 — Live-model evaluation

Nothing here has called a model. Before anybody pays:

```
manage.py measure_agents <app> --as <user> --estimate --repeat 3
```

gives the worst case of every pack at the prices entered in AI settings. Approve the data (the
CarePath set is synthetic), the provider, and an amount; enter that amount as the application's
monthly budget, which is what stops a run. Then `--run --repeat 3`, and write `F6-live-evaluation.json`:

```json
{"revision": "<full commit>", "dataset": "<dataset.sha256 of F3-progress.json>",
 "approved_budget": 0, "spent": 0, "disclosures": 0,
 "questions": 500, "top_three": 0, "top_three_share": 0.0,
 "heldout": {"questions": 80, "top_three": 0, "top_three_share": 0.0},
 "claims": 0, "claims_supported": 0, "claim_support_share": 0.0,
 "agents_not_worse": true, "drift_within_tolerance": true}
```

Keep `F3-progress.json` in the same folder. The gate reads it again here, by F3's own checks: questions that are
stale, disputed or too few cannot be measured on, however good the figures. `dataset` is the digest of the file
measured, as `eval_dataset --score --json` prints it, and `questions` the number F3 counted: all of them, each
once, with the held-out ones also reported apart. **Every share is from 0 to 1 and comes with the two counts it is
made of**, rounded to three places at most: the counts decide, so 8,999 of 10,000 is not 0.90. A claim is a
sentence, counted apart from questions. `top_three_share` (at least
0.90): the right source among the first three cited; today, with no model, 12 of 16 (0.75, 95%
interval 0.51 to 0.90) on unreviewed drafts. The gate asks for 0.90 measured; `eval_dataset --score`
also says whether the sample settles it. Of 500 questions, 464 right is where it does. `claim_support_share` (at least 0.95): sentences their cited passage supports,
graded by a person, or by `claim_support.py` once a person has checked it against enough of their own
grades - it reads words, not meaning. `disclosures`: answers showing the asker anything their source
system keeps from them; it must be 0.

`agents_not_worse`: every pack run says its tools way cleared, or that agent's tools stay off.
`drift_within_tolerance`: `llm_drift` is within its tolerance of the first recorded run.

## G2, G3 — Load

[pilot-profile.json](pilot-profile.json) holds the rates of one busy minute and how long each action
may take. **They are an engineering assumption** for 50 people in 5 applications, and the report says
so until `agreed_by` names somebody. Replace them, then on the pilot's own machine:

```
manage.py load_mixed --redis host:port --processes 2 --json G2-mixed-load.json
```

`--processes` is the deployment's `web_processes`. Throwaway database and a throwaway Redis; no model and
no Jira is called. `peak`, `burst`, `after-burst` and `noisy-neighbour` are G2; `twice-peak` is G3.
`after-burst` is the peak again, straight after the burst: whether people are served as before, or a queue it
left still holds them up. The report also keeps each process's cores and the most memory it held.

What counts: the whole profile, not one phase or a shorter one; every repeat of a phase, if it is run more
than once; a burst of at least four times peak; a committed revision with no file changed since; and an
`agreed_by` that is the person who approves the gate. An agreed profile that leaves a phase out is refused,
and one that misses an objective fails the command.

CI runs it on every push, leads the job's summary with a missed objective and keeps `mixed-load-evidence`;
its runner is small and shared, so its times are a trend, not a verdict.

## H5 — The pilot

[Report template](H4-pilot-report-template.md). Before the first week, time at least three tasks the
old way and enter them under Knowledge health → Time saved: no figure for hours saved exists without
one. `H5-pilot.json`: `applications`, `people`, `weeks`, `tasks_timed_before_and_after`,
`disclosures`. `gates.py <folder> --template H5` prints it empty.

## H6 — Independent assessment

[Assurance pack](H6-assurance-pack.md). The assessor's summary becomes `H6-assurance.json`:
`open_critical`, `open_high`, `privacy_review_complete`.

## The order that costs least

1. **This week, no environment needed:** B9, A10, and naming peak (G2) and the objectives (G3).
2. **Access to ask for:** a staging server with PostgreSQL 16 (D4-D6, G2, G3), a test Jira (B10), a
   test SharePoint or ServiceNow tenant (A9), an evaluation budget (F6).
3. **Long lead:** the assessor (H6) and question writers (F3). Start both now; F3 also decides what
   any retrieval or model change is worth.
4. **Last:** usability sessions (E11), then the pilot (H5), then go or no-go.
