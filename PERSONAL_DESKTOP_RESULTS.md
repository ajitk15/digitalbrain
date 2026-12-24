# Personal desktop: results

20 December 2026, Windows 11 laptop, Chrome and Edge. Your configuration,
database and demo data were not touched; every test used a throwaway database or folder.

**All 16 items are built and their automated checks pass. One thing is pending: no person has
tried it yet**, so "understands it in 30 seconds" and "useful within five minutes" are not proven.

**Since this report (24 December 2026):** the sample workspace, its five-minute walk and
`demo_rehearsal.py` were removed. What is said about them below is the record of that day.

An [independent review](PERSONAL_DESKTOP_REVALIDATION.md) found two faults that this report had
marked verified. Both are fixed; see [After the independent review](#after-the-independent-review).

Pictures: [PERSONAL_DESKTOP_COMPARISON.html](https://github.com/ajitk15/digitalbrain/blob/fa9f9cf/PERSONAL_DESKTOP_COMPARISON.html) (17 matched
before/after pairs, 8 new screens, and a table of where everything went). Raw evidence stays on the machine that ran it, in `.runtime/personal-after/`.

## Start it

For your own notes:

1. Double-click `start-all.cmd`. A browser tab opens when the site is ready.
2. Sign in. An administrator account must add an authenticator app the first time.
3. Choose **Create my workspace**. If you already have applications, the button is on **Overview**.

For a demonstration:

1. Choose **Try the sample workspace**, or open the workspace menu at the top and choose
   **Open the sample workspace**.
2. Follow the checklist on the page. **What to say** opens the script.
3. **Restart sample** clears only the sample. **Exit demo** brings your own pages back.

The next start applies one database migration (0137, which only adds columns and one uniqueness rule) and adds
`personal_workspaces = true` to `config/local.toml` if the file does not mention it.

## Results by item

Verified means an automated check of the acceptance criteria passed. Test files are in
`platform_core/tests/`.

| Item | Status | What changed | Evidence | Limits |
|---|---|---|---|---|
| **P01** Launcher | Verified | Opens one tab once the site is ready, also when it was already running. `-NoBrowser`. Plain messages for no administrator, a taken port and a failed start | `test_launcher` (6). Launcher drill in a disposable folder, 9 of 9 steps | Windows only, as before |
| **P02** Entry | Verified | New sign-in copy and first page. Workspace made in one step, with the company levels hidden | `test_personal.CreatingTests`, `test_browser_personal.FirstNoteTests` | An administrator still has to add an authenticator app before this page. That rule was kept |
| **P03** Setup by intent | Verified | Three steps, one next action, the rest under More. Work waiting on you shows on Home. The full checklist is still there | `SimpleHomeTests`, `NothingLostTests`, `EverythingOnTests`, `ShellTests` | **Corrected after review:** the first version did not show waiting work on Home. Code, tickets and incidents start switched off in a new personal workspace |
| **P04** Capture | Verified | Write a note. Formats explained before sending. One state per item. Retry. Ask about this source | `FirstNoteTests`, `FileTests` (a real file converted, found and cited, nothing seeded), `StatesTests` | The unavailable scanner is shown from a recorded failure; refusing to open an unscanned file is covered by `test_documents` |
| **P05** Home on return | Verified | Opens your own workspace with your last questions and newest files in view, no scrolling. One click reopens an answer. Expired conversations left out | `SimpleHomeTests`, `StatesTests` | |
| **P06** Chat | Verified | Starters from readable sources only. Source excerpts or AI answer label. Retention in words. Clear all in a confirmed menu | `StatesTests`, `test_chat_stream`, `test_chat_draft` | Starters changed in every workspace, not only personal ones |
| **P07** Evidence view | Verified | Title, marked passage and date, with Manage behind one link. One press from the answer. Escape returns to the same place | `ReadingTests`, `FirstNoteTests`, `SampleTourTests` | |
| **D01** Sample | Verified | Three fictional Kyoto notes through the real ingestion, map and search. Called ready only after its own question is answered | `SampleTests`, rehearsal with outside connections refused | |
| **D02** Presenter privacy | Verified | The server serves only the sample while presenting. Exit and Escape. Sample-only restart | `PresentingTests`, `SampleTourTests` | Applies to the browser session that is presenting, not to others you are signed in on |
| **D03** Rehearsal | Verified by program, **human part pending** | Checklist and script on screen. Works without AI keys and with no worker | `revalidation/tools/demo_rehearsal.py`; times below | Nobody has presented it yet |
| **V01** Shell | Verified after a fix | One personal rail, a workspace picker, long names on two lines | `EveryDesktopSizeTests`, `OpenMenuTests`, `ShellTests` (500 other workspaces add no queries to Home) | **Corrected:** a long name in the open More menu was cut off |
| **V02** Readability | Verified | Larger text and controls, one filled action per area, amber only for attention | `EveryDesktopSizeTests` (contrast, clipping, names at 5 sizes), `ComfortTests` (focus, reduced motion, 20% larger text) | Not judged from across a real meeting table |
| **V03** Library | Verified after a fix | Source, State, Last updated and Actions. Three rows fit at 1366 × 768. Search kept after reading a source | `LibraryTimeTests`, `FileTests`, `ReturningTests`, `StatesTests` | **Corrected:** local times showed under a UTC heading. Short columns are the default in the personal view only. The full workspace keeps every column |
| **V04** Map | Verified | Map starts at 184 px (was 357). Plain sentence, then the quoted line from each source. Equivalent list | `SampleTourTests`, `StatesTests`, `test_browser.KnowledgeMapTests` | |
| **V05** Settings | Verified | Free excerpts and paid answers explained before any control. Choosing one model for all tasks turns nothing on | `SettingsTests` (no provider, missing key, spent budget, viewer, full workspace) | No paid AI call was made |
| **V06** Incident timeout | Verified, cause fixed | See below | `test_ops_graph`, `test_browser_desktop.IncidentQueueTests`, 10 timed runs before and 10 after | The timeout itself was not raised |

### V06: what caused the timeout

The first incident opened after an import rebuilds the incident links. 130 similar incidents
produced 17,160 links. Each incident now keeps its 10 strongest links for each audience.

| First open after an import | Before | After |
|---|---|---|
| Idle machine, 5 runs | 1.8 to 2.9 s | 0.46 to 0.69 s |
| Machine overloaded on purpose, 5 runs | 3.1 to 16.0 s | 1.6 to 5.2 s |

Incidents with more than 10 near-identical neighbours now link only to the closest 10. This
applies to every workspace that uses ServiceOps.

## After the independent review

Pictures: [PERSONAL_DESKTOP_FIXES.html](https://github.com/ajitk15/digitalbrain/blob/fa9f9cf/PERSONAL_DESKTOP_FIXES.html).

| Fault | Cause | Fix |
|---|---|---|
| **V03** Local times under “Last updated (UTC)” | A script turned the column's times into the reader's own, and dropped “UTC” from the hover text | The column stays in UTC, with the full date and zone on hover. Same with every column shown, and without script. Elsewhere, a time shown locally now always names UTC on hover |
| **V01** “Add code, tickets or incidents” cut off in the open menu | Menu names were held on one line. At the three larger sizes it also let the menu slide 10 px sideways | A long name takes a second line. The icon-only menu and focus mode are unchanged |

Also changed: suggested questions quote the title, as in What does “My travel notes” say? A test
checks that each one still finds the source it names and that nothing is sent until Send.

The eight new browser tests run in Chrome and in Edge. On the code before the fixes, 14 of those 16
runs fail; the other two check the icon-only menu, which was never wrong. With the fixes, all 16 pass.
They cover the five window sizes, wider and 20% larger letters, mouse and keyboard, three time
zones, sorting, and a row replaced while its file is being read. The earlier size checks missed
both faults because they never opened the menu and only compared the column's heading.

| Check on the fixed code | Result |
|---|---|
| Whole suite, browsers included | 4,448 tests, 0 failures, 75 skipped |
| The set the review named (personal, desktop, launcher, incidents, drafts) | 202 tests, 0 failures, in Chrome and Edge |
| `ruff`, `manage.py check`, migration drift, production preflight | Passed |
| Scorecard | No regressions |

The rehearsal and check tables below are from the first delivery. D03 stays pending until real
people have tried it.

## Rehearsal

Run by `demo_rehearsal.py` against a real server, with no AI key and every connection outside
this machine refused. Pauses are for speaking at 130 words a minute, reading at 200 and typing
at 5 characters a second.

| Run | With pauses | Pages only | Clicks |
|---|---|---|---|
| 1 | 4 min 25 s | 4.0 s | 14 |
| 2 | 4 min 24 s | 2.8 s | 14 |
| 3 | 4 min 24 s | 2.6 s | 14 |
| With no worker running | not paced | 2.9 s | 14 |

A new administrator went from the sign-in page to their own checked passage in 18 s with typing
pauses, and 8 clicks. Nothing private appeared on any page while presenting. Neither the server
nor the browser tried to reach anything outside this machine.

**Pending, needs people:** explain the purpose within 30 seconds, save a note and check a passage
within five minutes without help, resume in one click, and three rehearsals by a presenter. Note
the time, wrong turns, clicks and help given.

## Checks

| Check | Result |
|---|---|
| Whole suite, browsers included | 4,431 tests, 0 failures, 75 skipped |
| Handover suite | 77 passed |
| Personal journeys | 15 in Chrome and the same 15 in Edge passed |
| Matched pictures | All 17 states, before and after, in Chrome and Edge |
| Five sizes, 1920 × 1080 to 1024 × 576 | No page too wide, no hidden or clipped controls, in Chrome and Edge |
| `manage.py check`, migration drift, production preflight | Passed |
| Scorecard | No regressions |
| `ruff` on the code folders | Passed |
| `ruff check .` | **1,345 findings, all in `documentation/`**, which the handover excludes. None are in changed files |

**Not run here:** PostgreSQL, Redis and the real virus scanner, because Docker is not available on
this machine. That accounts for most of the skipped tests. The continuous integration build runs
PostgreSQL; see its result on the commit that added this file.

## Is anything lost in the simpler Home and Setup?

No page or action is. `NothingLostTests` follows every link in both views with every tool switched on:
everything the full workspace reaches, the simple one reaches too. Workspaces you already have still
open on the same Home and Setup pages; neither was changed. The comparison page has a table showing
where each thing went.

What is different in a **new personal workspace**:

- Code Factory, Code Repos, ServiceOps, connectors and API access start switched off.
  **More → Add code, tickets or incidents** turns them on.
- Some administration pages take one more click, because they are behind the workspace's name.
- **More → Show the full workspace** brings the original layout back.

The review found two faults, both fixed: work waiting on you (a plan to review, a failed run or
import, a source to check) was missing from the simple Home, and nothing in the menu said the
switched-off tools existed.

## Changes outside the personal view

- **Chat starters** come from the workspace's own sources. An empty workspace offers none.
- **A citation** opens the new reading view. The management page is one link further.
- **Add a source** has a Write a note option.
- **Saved messages after a popup** now show on the page it leads to. They used to be lost.
- **Recovery codes** page has a Continue button.
- **Same-event links** between incidents are limited to 10, as above.

Four existing test files were changed because the behaviour they described changed on purpose:
chat starters (`test_chat_stream`, `test_browser`), the number of ways to add a source
(`test_link_sources`), and the list of settings production accepts (`test_setup`).

## Files

- **New code:** `platform_core/personal.py`, `presenting.py`, `reading.py`, migration
  `0137_personal_workspaces.py`, `static/notes.js`, `static/personal.js`, and 15 templates.
- **New tests and tools:** `test_personal.py`, `test_browser_personal.py`,
  `test_personal_gallery.py`, `test_launcher.py`, `revalidation/tools/launcher_drill.py`,
  `revalidation/tools/demo_rehearsal.py`.
- **Changed:** `start-all.cmd`, `start-all.ps1`, `scripts/runtime-common.ps1`,
  `scripts/init_local.py`, `platform_core/` (`views`, `chat_views`, `documents`,
  `source_library`, `graphs`, `ops_graph`, `ai`, `policy`, `middleware`, `workbench`,
  `knowledge_views`), existing templates, `static/enterprise.css`, `chat.js`, `graph.js`,
  `modal.js`, `switcher.js`, `SETUP.md` and `CLAUDE.md`.
