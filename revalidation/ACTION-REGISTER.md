# Stakeholder action register

What is still needed before a production approval, who has to provide it, and how each is checked.
**0 of 14 external gates are met, and engineering cannot meet any of them.** The measuring is ready for
all fourteen: [how to run each](P-blocked-gates.md), [its exact criteria](gates.json).

The person column is empty because nobody has been named. The first action is to fill it in, in the
enterprise's own system: this repository is public and should hold no names.

## First: name two things

| # | Action | Who | Why it blocks everything |
|---|---|---|---|
| 1 | Name the **release owner**, and a deputy | Business sponsor | Somebody has to make the decision. Today the role does not exist |
| 2 | Name the **approval system** that records it: one that signs people in and keeps history | Release owner, with the security officer | A file here proves nothing about who wrote it |
| 3 | Name one person for each role below, with a date | Release owner | Each approval must come from a different person where a gate lists two roles |

## The fourteen gates

| Gate | Who provides it | What they provide | How it is verified |
|---|---|---|---|
| **A9** Delegated access | Security owner and the tenant's administrator | A test SharePoint and a test ServiceNow, a delegated app registration, tokens for two or more test people, and who may open what | `delegated_access`, run before and after one person's access is taken away: every answer as expected, and the removal proved |
| **A10** Metadata rule | Data owner | A yes to [the rule](A10-metadata-visibility-rule.md), version 2, or the change they want | Approval naming that version's digest |
| **B9** Revocation delay | Data owner | One number of hours, for every connector that checks permissions | `permission_rate --hours` in the deployment: what is enforced is no more than what was agreed |
| **B10** Live Jira rate | Jira administrator | Permission to ask a real board at least 200 read-only questions | `permission_rate`: 200 answered, none failed, and the board keeps up |
| **D4** Restore | Operations | Staging with PostgreSQL 16, WAL archiving and production-sized data | Restored within 60 minutes, losing at most 15; `verify_restore --compare` whole, files and keys included |
| **D5** Failover and rollback | Operations | The same staging, with a standby | Standby promoted, server restarted, previous release run, each with the application up |
| **D6** Availability | Operations | A machine outside the deployment for 30 days or more, and the maintenance windows | `availability.py`: at least 99.9%, time nobody watched counted as down |
| **E11** Usability | Product owner | Ten or more people, at least three in each role, some using a screen reader or Windows scaling | `usability.py`: over 90% unassisted, first answer under 5 minutes, setup under 15, score over 80 |
| **F3** Questions | Knowledge owner | Subject experts to write 484 more and review all 500 | `eval_dataset --progress`: 500 different questions reviewed, each with a source, on acceptances by two or more people; 80 or more held out; none disputed, ambiguous or decided on an earlier version |
| **F6** Live model | Data owner and budget owner | Approved data, a provider credential and an amount | On F3's own file, every question once: at least 90% right in the first three (450 of 500), 95% of claims supported, each share with its counts, held-out apart, nothing shown to anybody who may not see it, inside the amount |
| **G2** Peak load | Pilot owner | The real peak, in requests a minute, and the limits; the pilot's own machine | `load_mixed`, the whole profile and every repeat, on PostgreSQL and Redis |
| **G3** Twice peak | Pilot owner | Agreement to the limits at twice peak | The same run |
| **H5** Pilot | Business sponsor | 3-5 applications, 30-50 people, 4-6 weeks, three tasks timed the old way **before** it starts | `pilot_report` against those timings (`gates.py --template H5`) |
| **H6** Assessment | Security officer and privacy officer | An independent assessor, and a completed privacy review | No open critical or high finding; both officers approve (`gates.py --template H6`) |

## What each scope is waiting for

Decisions as they stand, from [section 6 of the results](../REVALIDATION_RESULTS.md). Nobody has approved any of them.

| Scope | Recommendation | Waiting for |
|---|---|---|
| Restricted pilot: one organization, 3-5 applications, named people, approved data | Go, with conditions | The release owner's decision, A10, B9, one timed D4, each connector classified by its owner, two owners for each application |
| Departmental | Hold | The pilot (H5), D4, D5, B10, G2 |
| Enterprise | Hold | All of those, and A9, F3, F6, G3, D6, E11, H6 |
| Multi-customer, one deployment | Hold | H6, and one customer's data restored without touching another's |

## By kind

**Credentials** - none is held, and none should be sent by chat or email. Each is a file an administrator
mounts: delegated tokens (A9), a read-only Jira token (B10), a model provider key (F6).

**Infrastructure** - one staging deployment serves D4, D5, D6, G2 and G3: PostgreSQL 16 with archiving and a
standby, Redis, and the same number of web processes as production (two, wherever there is Redis).

**People's time** - writers and reviewers (F3): if one review takes three minutes, which is a guess until
somebody times it, reviewing 500 once is about 25 hours in all, and writing 484 is on top. Ten usability
sessions (E11). The pilot (H5).

**Approvals** - all fourteen, from twelve roles. Each names its criteria and evidence by digest and the date
it ends; a changed file or an ended date needs a new one.

## Decisions engineering is waiting for

| Decision | Who | What it changes |
|---|---|---|
| May an embedding model run on the server itself? | Security owner | Searching by meaning without sending text anywhere or paying for it. It may help the one benchmark question whose source is not in the first three; nobody has measured it. Needs one package and one model file installed; no provider |
| How many hours may a removed person still read? | Data owner | `expires_hours`, now 72. Shorter costs more questions to Jira (B10) |
| Does another source also answer "How are API tokens issued and rotated?" The one accepted is fourth: it holds one of the question's four words, and the three above it hold two or three | Knowledge owner | Whether that one is a miss at all: 15 of 16 or 16. The label stays as it is until they say |

## Order

1. **This week, nothing to set up:** the release owner, the approval system, A10, B9, the peak and limits of G2 and G3.
2. **Ask for now, long lead:** the assessor (H6), question writers and reviewers (F3).
3. **When staging exists:** D4, D5, G2, G3; start the D6 watch the same day. The same day too, five minutes:
   [what the proxy keeps of a draft](../deploy/README.md#5-watching-it), before anybody types a real question. It is no gate.
4. **When tenants are approved:** B10, then A9. When a budget is: F6, after F3.
5. **Then:** E11, the pilot (H5), and the release owner's decision on the package
   `gates.py <folder> --package release.json` writes.
