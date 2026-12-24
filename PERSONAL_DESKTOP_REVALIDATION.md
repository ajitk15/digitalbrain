# Digital Brain | Independent personal desktop revalidation

20 December 2026 · Windows desktop · original `a2c981b` → current `8a92459`

[Explore the screenshots](https://github.com/ajitk15/digitalbrain/blob/fa9f9cf/PERSONAL_DESKTOP_REVALIDATION.html) · [Claude follow-up](CLAUDE_PERSONAL_DESKTOP_FOLLOWUP.md) · [Original acceptance criteria](CLAUDE_PERSONAL_DESKTOP_HANDOFF.md)

**Ready for personal use and a rehearsed demonstration.** All 16 changes are implemented. I verified 13, found two partial items and left one awaiting a human trial. The new desktop is visibly easier to use. A new owner can capture a note immediately and check a search result without creating a hierarchy or choosing connectors. The most useful improvement for a presenter is the short, highlighted source dialog.

The two remaining code issues are reproducible in Chrome and Edge. The expanded More menu loses part of a navigation label on scaled laptops (V01). Library shows local times under a UTC heading (V03). D03 requires a person to complete the timed exercise. This review does not reopen enterprise items.

## UI/UX scorecard

| Dimension | Before | After | Change | Reason |
|---|---:|---:|---:|---|
| Visual appearance | 7 | 8 | +1 | Clearer action hierarchy and more space. Map labels remain small. |
| Design consistency | 7 | 8 | +1 | A shared personal rail and simpler cards. Timestamp labeling needs correction. |
| First impression | 6 | 8.5 | +2.5 | Sign-in now explains notes, files and verifiable answers. |
| Installation and startup | 5 | 7.5 | +2.5 | Ready-state launch and recovery work. Initial credentials and authenticator setup still take effort. |
| First-time onboarding | 4 | 9 | +5 | One workspace choice opens a ready-to-use note form. |
| Navigation simplicity | 6 | 8 | +2 | Four main destinations and More. One long menu label gets cut off. |
| Dashboard usefulness | 5 | 9 | +4 | Search, recent questions and new files are immediately available. |
| Document management | 6 | 8 | +2 | Note capture, clear states and retry. Library times are mislabeled. |
| Chat experience | 7 | 8.5 | +1.5 | Relevant starters and a one-click highlighted passage. Some generated starter wording is awkward. |
| Knowledge visualization | 7 | 8.5 | +1.5 | More space for the graph and citations. Labels still need a closer look at projection distance. |
| Personal use | 5 | 9 | +4 | Works from first note through resume without connectors or paid models. |
| Demo readiness | 5 | 8.5 | +3.5 | Isolated sample and repeatable script. A person still needs to rehearse. |
| **Mean** | **5.8** | **8.4** | **+2.6** | **Target 9.0** |

Scores are design judgments on the same 12 dimensions used previously. Each carries equal weight. The unrounded means are 5.833 and 8.375. The change column compares the displayed scores. The ratings are separate from user research and automated results.

## Matched screenshots and observed changes

Both code versions were exercised with the same browser gallery test, sample data, roles and viewport sizes. I recreated the old screens from an isolated checkout of the original application code with only the gallery test copied in. The initial setup screen follows the equivalent task on each version. The before screen uses the former team setup and the after screen uses the new personal path. The interactive gallery embeds 17 pairs and six new sample views per browser, 80 screenshots total. Select a browser, switch sides or click an image to enlarge it. All images decoded in both browsers. Screens contain synthetic data.

| View | Before | After |
|---|---|---|
| [First session](https://github.com/ajitk15/digitalbrain/blob/fa9f9cf/PERSONAL_DESKTOP_REVALIDATION.html#s2) | No organization membership | Create my workspace or try the sample |
| [First note](https://github.com/ajitk15/digitalbrain/blob/fa9f9cf/PERSONAL_DESKTOP_REVALIDATION.html#s3) | Connector setup, engineering and operations choices | Write or paste immediately, with three milestones |
| [Passage](https://github.com/ajitk15/digitalbrain/blob/fa9f9cf/PERSONAL_DESKTOP_REVALIDATION.html#s9) | 8 visible dialog controls, management tasks in view | 2 controls, title and highlighted passage together |
| [Returning Home](https://github.com/ajitk15/digitalbrain/blob/fa9f9cf/PERSONAL_DESKTOP_REVALIDATION.html#s10) | Setup prominent, last question at bottom right | Continue and Recently added next to each other |
| [Library](https://github.com/ajitk15/digitalbrain/blob/fa9f9cf/PERSONAL_DESKTOP_REVALIDATION.html#s12) | First row at y=326 | First row at y=222, 104 px higher |
| [Map](https://github.com/ajitk15/digitalbrain/blob/fa9f9cf/PERSONAL_DESKTOP_REVALIDATION.html#s14) | Canvas at y=357 | Canvas at y=172, 185 px higher, inside the 230 px target |
| [Settings](https://github.com/ajitk15/digitalbrain/blob/fa9f9cf/PERSONAL_DESKTOP_REVALIDATION.html#s17) | Models and spend first | Local excerpts and optional paid AI explained first. More link clipped |
| [Demo](https://github.com/ajitk15/digitalbrain/blob/fa9f9cf/PERSONAL_DESKTOP_REVALIDATION.html#s18) | No equivalent personal tour | Fictional Kyoto sample with checklist, restart and exit |

The row and canvas measurements refer to the matched 1093 × 614 and 1366 × 768 fixtures respectively. Both browsers agreed. The canvas figure is measured in this fixture, not the earlier reported 184 px. The matched gallery only shows a queued upload. The separate FileTests exercised the complete conversion, search and citation path.

## All 16 acceptance decisions

| ID | Decision | Independent evidence and limits |
|---|---|---|
| P01 | Verified | Nine disposable Windows launcher checks passed including repeat, stop, restart, occupied port, failure recovery and no-browser. Browser launch was recorded by a stand-in. Actual Chrome and Edge exercised the site separately. |
| P02 | Verified | Admin sign-in and authenticator flow in rehearsal, workspace choice, permissions and repeated creation tests passed. The authenticator step remains. |
| P03 | Verified | First note, three milestones, no connector requirement and access to the full checklist confirmed. |
| P04 | Verified | Keyboard note, unsaved-work warning, duplicate protection, uploaded Markdown file through conversion and citation, failed state and retry. No live antivirus service tested. |
| P05 | Verified | Recent material and conversations in view, one-click return with no resend. Changed access and expiry checks passed. |
| P06 | Verified | Source-based starters, empty state, draft privacy, repeat-submit controls and source-only answer confirmed. Minor wording polish possible for plural titles. No paid provider used. |
| P07 | Verified | Open citation in one action, highlighted lines, Escape and preserved draft. Changed sources and revoked access covered. |
| D01 | Verified | Deterministic sample, real passages and linked map with no provider. Failure paths and worker-free rehearsal passed. |
| D02 | Verified | Sample-only server checks, session separation, Back, Escape, reset, exit and personal sentinel checks passed. Exit deliberately returns to private Home. Stop screen sharing first. |
| D03 | Human trial pending | Scripted checklist, speaker pacing, add/find, resume and restart exercised. A new user's comprehension and actual presenter timing remain unmeasured. |
| V01 | Partial | Workspace picker, Ctrl+K and navigation work. In More the tools link extends about 24 px past the rail at 1024 and 1093 px widths. |
| V02 | Verified | Personal typography, visible keyboard focus, reduced motion, 20% larger type and standard layout checks passed. The expanded menu issue is counted once under V01. |
| V03 | Partial | Four-column library, sorting controls, three visible rows, search return and state handling work. Local dates under a UTC label can misstate when a file changed. |
| V04 | Verified | Canvas target passed. Node selection, three linked passages, text alternative, detail mode and recovery controls checked. |
| V05 | Verified | No-provider, missing key, budget, permissions, bulk selection and access to advanced features tested. |
| V06 | Verified | Original older-incident test passed in the combined run and five isolated fixture repeats. Open click returned in 0.299–0.375 s on this machine. This is click latency, not total page or stressed performance. The implementation caps same-event links at ten strongest per audience. |

## Validation record

- 170 focused tests and 55 additional desktop and regression tests passed. Separate checks used the same Django live-server test infrastructure. The seven additional diagnostic runs measured labels, timestamps, picker focus and incident latency. The two label/time probes collected values rather than asserting that those values were correct. Their results override the existing green checks on these points.
- Chrome and Edge each covered 10 personal screens and 22 full-workspace screens at five desktop sizes, 320 screen and size combinations. Both standard suites reported zero layout problems. Expanded AI settings and local-time semantics were missing from those checks.
- The sign-in and sample rehearsal used disposable data, network guards and a synthetic private marker. Three quick walkthroughs and one worker-free walkthrough succeeded. Three paced runs took 264.0, 263.5 and 263.7 seconds with 14 clicks each. The worker-free repeat took 2.7 seconds without pacing. No external requests or private markers were recorded during presentation. The scripted first use took 17.4 seconds, of which 14.8 seconds were from the workspace choice to verifying the passage. It automated sign-in with a fixture account. Reading, speaking and typing delays were simulated.
- [GitHub Actions 50599792755](https://github.com/ajitk15/digitalbrain/actions/runs/50599792755) passed all seven jobs on 8a92459. SQLite and PostgreSQL each ran 4,431 tests, with 79 and 26 skips respectively. Coverage was 88%. The separate desktop job passed 82 tests. Mixed load offered 3,272 requests across five phases with zero failures. These suites overlap the targeted checks above.
- No personal database or configuration changed. The documentation folder was excluded. This was an isolated Windows review. Production integrations, real paid AI, OS-level visual browser activation and human usability were outside the verified scope.

## What remains

1. Send [the narrow follow-up](CLAUDE_PERSONAL_DESKTOP_FOLLOWUP.md) to Claude for V01 and V03. The diagnostic steps include red tests and retest conditions.
2. For D03, give an unfamiliar user 30 seconds to explain the app and five minutes to save a note, find and verify an answer without prompting, then resume it in one click. Time three actual Kyoto presentations under five minutes each. Record errors and help separately. No general redesign is needed.
