# Digital Brain | Personal desktop acceptance

20 December 2026 · Windows · [Interactive comparison](PERSONAL_DESKTOP_ACCEPTANCE.html) · [Prior review](PERSONAL_DESKTOP_REVALIDATION.md)

**15 of 16 accepted, up from 13.** V01 and V03 passed independent before-and-after tests. All 16 have working implementations. D03 passed automated checks and still needs real people to demonstrate the usability goals. No further engineering handover is indicated for these items.

## Fixes verified

### V01 · [Open the menu comparison](PERSONAL_DESKTOP_ACCEPTANCE.html#s18)

With the personal workspace's tools disabled, open More on AI settings. Previously the label “Add code, tickets or incidents” ended near x=232 outside the 208 px sidebar. Its text now wraps, with the rightmost point near x=171. The table shows the sidebar's excess scroll width, which includes spacing around the link.

| Browser | Window | Previous overflow | Current |
|---|---|---:|---:|
| Chrome and Edge | 1024 × 576, 1093 × 614 | 34 px | 0 px |
| Chrome and Edge | 1280 × 720, 1366 × 768, 1920 × 1080 | 10 px | 0 px |

The project's tests additionally checked Home, wider fonts, 20% larger text, tab focus, keyboard and mouse activation, Ctrl+K, the collapsed rail and Focus mode. The independent probe measured the link and its clipping ancestor on both builds.

### V03 · [Open India](PERSONAL_DESKTOP_ACCEPTANCE.html#s19) · [Open New York](PERSONAL_DESKTOP_ACCEPTANCE.html#s20)

I inserted one fictional note with a fixed instant of **31 December 2026 at 23:45 UTC** into both versions. The previous brief view localized the time despite labeling the column UTC. Both browsers now keep the same calendar date and instant, including the full UTC tooltip.

| Browser time zone | Previous brief display, normalized to 24 hours | Current UTC column |
|---|---|---|
| Asia/Kolkata | Jan 1, 05:15 | Dec 31, 23:45 |
| America/New_York | Dec 31, 18:45 | Dec 31, 23:45 |
| Pacific/Auckland | Jan 1, 12:45 | Dec 31, 23:45 |
| UTC | Dec 31, 23:45 | Dec 31, 23:45 |

I compared cell text, the underlying datetime and tooltip in both brief and all-column views across the four zones in Chrome and Edge. All 16 current combinations agreed. The application tests separately exercised both scripts-on and scripts-off behavior, sort direction and a file row replaced during conversion.

## UI/UX comparison

| Dimension | Original | Prior | Current | Assessment |
|---|---:|---:|---:|---|
| Visual appearance | 7 | 8 | 8 | Clearer action hierarchy and more space. Map labels remain small. |
| Design consistency | 7 | 8 | 8.5 | UTC labels now match Library values and tooltips. |
| First impression | 6 | 8.5 | 8.5 | Sign-in now explains notes, files and verifiable answers. |
| Installation and startup | 5 | 7.5 | 7.5 | Ready-state launch and recovery work. Initial credentials and authenticator setup still take effort. |
| First-time onboarding | 4 | 9 | 9 | One workspace choice opens a ready-to-use note form. |
| Navigation simplicity | 6 | 8 | 8.5 | The expanded tools link wraps and stays readable on smaller laptop screens. |
| Dashboard usefulness | 5 | 9 | 9 | Search, recent questions and new files are immediately available. |
| Document management | 6 | 8 | 8.5 | Consistent UTC display, including live row updates and sorting. |
| Chat experience | 7 | 8.5 | 8.5 | Quoted titles are clearer. Relevant starters and highlighted passages remain. |
| Knowledge visualization | 7 | 8.5 | 8.5 | More space for the graph and citations. Labels still need a closer look at projection distance. |
| Personal use | 5 | 9 | 9 | Works from first note through resume without connectors or paid models. |
| Demo readiness | 5 | 8.5 | 8.5 | Isolated sample and repeatable script. A person still needs to rehearse. |
| **Overall** | **5.8** | **8.4** | **8.5** | Target 9.0 |

These are equally weighted design judgments rounded to one decimal. The original and prior ratings come from the two previous reviews. The small increase reflects specific fixes to consistency, navigation and document handling. The broader layout remains familiar. Quoted note titles make [suggested questions](PERSONAL_DESKTOP_ACCEPTANCE.html#s7) clearer without changing the Chat score. No measured human satisfaction score is claimed.

**Using the gallery.** Choose Original or Previous on screens 1–17. Both baselines use preserved independent screenshots from the prior review. The Current side was captured again. Screens 18–20 are newly reproduced controlled comparisons with the previous commit. Screens 21–24 show the current sample. The gallery contains 122 images across both browsers. I exercised the selectors and zoom and verified that both browsers decoded every image. For times, compare the identical test instant on screens 19–20, since the routine Library captures were taken at different times.

## All 16 decisions

| ID | Previous → now | What I checked |
|---|---|---|
| P01 | Pass → Pass | 9/9 Windows start, repeat, failure, stop and restart checks on a disposable copy with a browser launch recorder. |
| P02 | Pass → Pass | Authenticated first-use journey, new workspace, permissions and duplicate creation. |
| P03 | Pass → Pass | First note and three milestones, advanced setup still accessible. |
| P04 | Pass → Pass | Note and file capture, actual Markdown conversion, retrieval, citation, failure and retry. |
| P05 | Pass → Pass | Resume, recently added, expiry and visibility rules. |
| P06 | Pass → Pass | Quoted titles, editable question, no automatic send from the Library draft action, retrieval and draft controls. |
| P07 | Pass → Pass | Marked passage, source metadata, return and preserved draft. |
| D01 | Pass → Pass | Offline sample, searchable material, related sources, worker-free walkthrough. |
| D02 | Pass → Pass | Session separation, private marker, Back, restart, exit and return to personal data. |
| D03 | Human pending → Human pending | Paced software rehearsals passed. No human result supplied. |
| V01 | Partial → Pass | Expanded menu fits at all five sizes in both browsers. |
| V02 | Pass → Pass | Contrast, control naming, visible focus, large fonts and reduced motion. |
| V03 | Partial → Pass | Time-zone correctness, refresh, sort, brief and expanded views. |
| V04 | Pass → Pass | Map starts at y=172 at 1366 × 768 versus original y=357. Selection, references, list and detail checked. |
| V05 | Pass → Pass | Free search, missing key, budget, viewer permissions and advanced settings. |
| V06 | Pass → Pass | Older incident found, opened and returned to the filtered list. Five extra runs finished with click durations of 0.68–1.66 seconds, well inside the 15-second timeout. Durations are diagnostic click times only. |

## Test scope and evidence

- 277 local tests passed, including 16 V01/V03 regression cases across both browsers. Three extra Edge gallery tests passed. The standard 10 personal and 22 full-workspace screens at five sizes and two browsers yielded 320 combinations with zero reported geometry issues. I also ran the same independent probes on the old and current code.
- The nine launcher steps used a simulated browser opener. The application workflows ran in real Chrome and Edge against disposable local data. Django checks, migration drift and lint on the changed Python modules passed. No provider credentials, production configuration, live antivirus service or personal records were needed. The documentation directory was excluded.
- Three consecutive offline demos took 264.7, 263.9 and 263.7 seconds at 14 clicks each with scripted speaking, reading and typing pauses. The additional worker-free run took 2.7 seconds without pauses. The test found no outbound requests or personal marker in the presented pages. These times measure a program. Human task times remain unknown.
- Code commit `f0c14e3` and reviewed HEAD `fa9f9cf` differ only in review files. The nine changed code and test files matched the versions recorded during validation. [GitHub Actions 50608814392](https://github.com/ajitk15/digitalbrain/actions/runs/50608814392) passed all seven jobs. Each database ran 4,448 tests, with 79 skips on SQLite and 26 on PostgreSQL. Coverage was 88%. The desktop job passed 82 tests. Mixed load offered 3,272 requests with 0% failed across five phases. CI and local checks overlap.

## Only remaining acceptance item · D03

Have an unfamiliar user explain the purpose after 30 seconds, then create a fictional note, find the answer and verify the source unaided in under five minutes. Ask them to resume it in one click. Separately, time three actual Kyoto presentations, each under five minutes. Record help and wrong turns. Share only the sample window and stop sharing before exiting to private Home.

| Observation | Target | Actual | Assistance or wrong turns |
|---|---|---|---|
| Explain the product | 30 seconds | | |
| Note to verified answer | Under 5 minutes unaided | | |
| Resume | One click | | |
| Live rehearsal 1 | Under 5 minutes | | |
| Live rehearsal 2 | Under 5 minutes | | |
| Live rehearsal 3 | Under 5 minutes | | |

Once the human evidence exists, record D03 against the build tested. Reopen engineering only if the trial uncovers a reproducible problem.
