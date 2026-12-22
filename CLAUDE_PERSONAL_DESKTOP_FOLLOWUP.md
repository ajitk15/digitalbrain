# Claude handover | Personal desktop acceptance fixes

20 December 2026 · reviewed revision `8a92459` · Windows desktop only

Read [the independent review](PERSONAL_DESKTOP_REVALIDATION.md) and [the matched browser gallery](https://github.com/ajitk15/digitalbrain/blob/fa9f9cf/PERSONAL_DESKTOP_REVALIDATION.html). Fix the two reproduced issues below in one pass. Do not repeat the full redesign, open enterprise work or change the user's local installation. Leave the documentation folder, existing edits, working data, security policy and demo credentials alone. Use isolated profiles, fixture content and disposable databases. No remote providers or connector calls.

## V03 · Library reports the wrong time zone

**Reproduce.** Open a personal workspace with a note or uploaded file in a non-UTC browser. Open Library and compare the time under Last updated (UTC) with the time element's datetime attribute. Gallery screens 6 and 12 show this column. I measured both Chrome and Edge. A UTC timestamp of 20 December 2026 08:13 appeared as 1:43 PM local in India under a UTC header. Hover showed “Dec 20, 08:13” without the zone. The difference is 5 hours 30 minutes. Other time zones can also change the displayed calendar date.

**Trace.** Start with `platform_core/source_library.py` in the updated sort column, `templates/_source_row_brief.html`, and `localTimes` in `static/documents.js`. The server labels the column UTC. JavaScript localizes individual values and replaces a qualified title with unqualified text. Inspect all uses of the same formatter and all-column mode. Preserve the underlying instant and chronological sort.

**Implement.** Choose one consistent display contract. The smallest fix is keeping this explicitly UTC column in UTC with the full UTC tooltip. If keeping local time, make the active zone clear in the heading or cell, preserve a full UTC tooltip and accessible equivalent, and leave the server-rendered UTC fallback correct when scripts are off. Preserve unrelated time fields. Handle rows replaced by live updates. No stored date changes.

**Proof required.**

- Write a failing browser test first. Use a fixed instant close to midnight, for example 2026-12-20T23:45:00Z. In Asia/Kolkata this corresponds to 21 December at 05:15. In UTC it is 20 December at 23:45. Derive expectations from the chosen display contract. Test both zones and America/New_York, in Chrome and Edge. Do not change the operating system clock.
- Check text, zone, date, machine-readable instant, tooltip and sorting before and after conversion or row replacement. Cover brief and all-column views, uploaded files and notes, and JavaScript disabled. Existing `FileTests` checks the heading literal. Supplement that assertion with a value check.
- Capture the corrected Library with the displayed zone and matching instant, plus a brief record of the pre-fix failure. The keyboard/screen-reader experience should not require a mouse tooltip to identify the zone.

## V01 · Expanded More menu clips text

**Reproduce.** In a new personal workspace with engineering and operations tools off, open More and navigate to AI settings. At 1093 × 614 and 1024 × 576, the last part of “Add code, tickets or incidents” is cut off. See [screen 17](https://github.com/ajitk15/digitalbrain/blob/fa9f9cf/PERSONAL_DESKTOP_REVALIDATION.html#s17). In each browser the text range ended at approximately x=232 while the sidebar ended at x=208. Its scroll width reached 242 px. A document-level overflow check missed this nested container.

**Implement.** Inspect the link produced in `platform_core/templatetags/workspace.py`, the application menu and `static/enterprise.css` rules for `.personal .rail-more .application-menu a`. Allow wrapping at word boundaries, let the label shrink within its flex container, preserve icon alignment and let row height grow. Keep the full accessible link name, target and visible focus. Preserve the collapsed icon rail, Focus mode, demo navigation and regular workspace. Avoid hiding overflow, reducing label type size, adding horizontal scrolling or suppressing the link.

**Proof required.**

- Extend `platform_core/tests/test_browser_personal.py` with the expanded menu on AI settings and Home, including defaults with tools off. The current personal geometry list does not include AI settings. Confirm the unmodified code fails the new check.
- In expanded mode measure every visible label's text rectangles against its clipping ancestors, including sidebar padding. A DOM Range over the label and getClientRects can test each wrapped line. Also assert sidebar scrollWidth ≤ clientWidth + 1 and whole-link keyboard visibility. Do not treat an intentional screen-reader-only label as painted text.
- Test 1024 × 576, 1093 × 614, 1280 × 720, 1366 × 768 and 1920 × 1080, plus 20% larger text. Try mouse, Tab and Enter. Confirm vertical scrolling reaches the last item, full view remains reachable and Ctrl+K still focuses the workspace picker. Capture both formerly failing widths in Chrome and Edge.

## D03 · Human acceptance remains open

The automated sample script and the user trial are separate. Do not create synthetic human observations. Prepare a short blank result sheet if needed. The product owner can use the steps below.

1. Give an unfamiliar user a disposable signed-in session. Ask what they think the product does after 30 seconds without telling them which button to press.
2. Ask them to save a fictional note, ask a question and show the exact passage in under five minutes, without help. Record elapsed time, wrong turns, requests for help and whether Home resumed it in one click. Keep installation and authenticator setup timings separate.
3. A presenter should run the Kyoto sequence three times under five minutes each. Check the sample badge, excerpt, citation, map, new note, resume and restart. Share just the sample window and stop sharing before Exit demo returns to private Home. Record each actual time and any private content seen. Use fictional data only.

Keep D03 marked human-pending until real observations are supplied. These checks can proceed independently of the two code fixes. No new feature is needed for D03.

## Verification and stop condition

Run targeted failures before the fix and again after. Use a new evidence folder. Run the existing tests, your new tests, Django checks and the repository's CI. Record commit, failures, skips and before/after images for the affected screens.

```powershell
$env:REVALIDATION_EVIDENCE = "$PWD\.runtime\personal-followup"
.venv\Scripts\python.exe manage.py test platform_core.tests.test_browser_personal platform_core.tests.test_personal platform_core.tests.test_personal_gallery platform_core.tests.test_browser_desktop platform_core.tests.test_launcher platform_core.tests.test_ops_graph platform_core.tests.test_chat_draft
.venv\Scripts\python.exe manage.py check
.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.venv\Scripts\python.exe revalidation/tools/demo_rehearsal.py --out .runtime/personal-followup/rehearsal --runs 3
```

Return a concise result for V01, V03 and D03. Keep the other 13 items closed unless a regression is reproducible. Optional copy polish only if touching the relevant form — quote source titles in prompts such as “What does ‘My travel notes’ say?” Ensure edited prompts still retrieve the expected source and retain the draft until Send. Do not count this wording suggestion as another blocking item.
