# Claude implementation brief | Digital Brain personal desktop, 9/10 in every category

**Baseline** · Windows desktop, `fa9f9cf` including application changes from `f0c14e3`. [Independent acceptance report](PERSONAL_DESKTOP_ACCEPTANCE.md) · [Interactive gallery](PERSONAL_DESKTOP_ACCEPTANCE.html) · [First personal handover](CLAUDE_PERSONAL_DESKTOP_HANDOFF.md).

## Start here

Implement this entire brief in one coordinated iteration. Deliver working software, regression tests, an offline screenshot comparison and a measured result for each of the twelve categories. Continue through failures and retest within this pass. No approval is needed for routine implementation choices within scope. Do not stop after a proposal or CSS refresh. Keep the existing Windows launcher, Django application, local search and optional provider model. No mobile redesign, enterprise rollout work, paid calls, new external services or blanket reskin. Do not use the documentation folder. Preserve uncommitted work, existing configuration, personal content and earlier reports. Work in disposable test profiles. Do not start or reset the user's live sample.

**Success is a minimum of 9 in every category.** The current equal-weight mean is 8.5. Nine dimensions are below target, three are at target. An overall average cannot offset a weak category. The existing 15 accepted handover items and the automated portion of D03 are the regression baseline. A functional pass and a design rating answer different questions. The targets below are proposed acceptance criteria. A reviewer must judge the delivered screens and a person must complete the usability tasks. Do not assign a 9 automatically, invent human results or defer achievable engineering work because a participant is unavailable.

## Scorecard and backlog

| ID | Dimension | Now | Gap to 9 | Required result |
|---|---|---:|---:|---|
| U01 | Installation and startup | 7.5 | 1.5 | Guided setup, no command recall, safe recovery and predictable launch |
| U02 | Visual appearance | 8 | 1 | A clear focal point, comfortable type and spacing at laptop and presentation size |
| U03 | Design consistency | 8.5 | 0.5 | Shared controls, terms, actions, states and time conventions |
| U04 | First impression | 8.5 | 0.5 | Explain the benefit and distinguish personal from sample in 30 seconds |
| U05 | Navigation simplicity | 8.5 | 0.5 | Users can predict what each search does and return without losing context |
| U06 | Document management | 8.5 | 0.5 | Clear intake, readiness, recovery and actions for similar files |
| U07 | Chat experience | 8.5 | 0.5 | Quickly identify the matching passage, verify it and continue safely |
| U08 | Knowledge visualization | 8.5 | 0.5 | Legible labels, discoverable connections and keyboard parity |
| U09 | Demo readiness | 8.5 | 0.5 | Accurate progress, safe exit, repeatability and a witnessed five-minute show |
| U10 | First-time onboarding | 9 | 0 | Keep the first note one choice away and prove the unassisted journey |
| U11 | Dashboard usefulness | 9 | 0 | Keep the answer, resume and recent sources easy to reach |
| U12 | Personal use | 9 | 0 | Preserve private, offline everyday use without extra steps |

### Implementation order within this iteration

1. **Record and reproduce.** Record HEAD, diff and browser versions. Capture unchanged fixtures first, including the open picker, a failed upload, a multi-source answer, busy map and partially completed demo. Write failing tests for the observed checklist behavior and other reproduced defects. Identify existing components before introducing new ones.
2. **Remove setup friction.** U01 and U04 together. Leave authentication and recovery controls intact. Keep the local sample separate from the advanced `-Demo` builder.
3. **Make the daily journey coherent.** U02–U03 shared styles and language, then U05–U07. Apply changes to actual screens as you go. Protect U10–U12 throughout.
4. **Make the demonstration reliable.** U08 and U09. Use the same real search, passage and map paths in the sample and private workspace.
5. **Verify and finish.** Run the tests below, compare the pictures, repair regressions and repeat failed cases before the final integrated run. If participants are available, run the human tasks in the same iteration. Deliver the evidence even if those tasks remain pending.

## Work packages

### U01 · Guided Windows launch and recovery

**Evidence.** `start-all.ps1` already waits for readiness and opens the browser. Its missing-administrator branch prints two commands. The first run may involve an ID, password, optional AI provider and mandatory administrator authenticator enrollment. The previous rehearsal starts with a provisioned test account. It does not establish clean-install ease.

**Build.** Edit `start-all.cmd`, `start-all.ps1`, `scripts/runtime-common.ps1`, `scripts/ai_setup.py`, `templates/authenticator.html` and the relevant registration templates. Use the existing launcher where possible. Provide a single interactive route from double-click to a usable workspace. Present short named stages for preparing components, creating the owner, starting the service and opening the browser. Explain long waits and identify the failing step. Give an actionable retry or explicit exit. Keep detailed diagnostics in the existing logs. Do not show fake percentages.

- For an eligible local copy with no administrator, offer a guided “Finish setup” path that invokes existing bootstrap checks. Avoid making the owner type stop/start commands. Never reset an existing identity, promote an arbitrary signed-in user or stop unrelated processes. Route noninteractive starts to clear instructions without prompts.
- Make local search with no key the obvious default for a new personal installation. Defer paid AI choices to Settings. Preserve configured providers, explicit `-ConfigureAI`, `-NoBrowser`, advanced setup, noninteractive automation and installed data. Explain actual prerequisites and network needs for installation separately from offline use after installation.
- Before enrollment explain why the authenticator is required, what to have ready and what to do with recovery codes. Provide safe validation, retry and back paths. Preserve current password policy, mandatory administrator MFA, recovery acknowledgement and secure secret handling. No passwords, codes, OTP seeds or private paths in logs or screenshots.

**Pass evidence.** In a disposable clean Windows profile, double-click to get to a working personal page without terminal commands, Docker, a model key or manual config edits. Record the cold start, first authenticated visit and three warm starts separately. On an already-ready server, open exactly one tab for an interactive request. Open none on failed readiness or no-browser. Recheck the nine launcher scenarios plus missing administrator, declined setup, interrupted enrollment, absent prerequisites, browser failure and rerun with existing data. Verify an actual browser launch separately from the URL recorder. Report wall time and intervention count. Keep recovery safe even when scripts are redirected.

### U02 · Visual hierarchy and desktop readability

**Evidence.** [Empty Home](PERSONAL_DESKTOP_ACCEPTANCE.html#s3), [returning Home](PERSONAL_DESKTOP_ACCEPTANCE.html#s10) and [Map](PERSONAL_DESKTOP_ACCEPTANCE.html#s14). The same workspace name appears in the picker, rail and page title. Several adjacent panels have similar visual weight. The graph uses small labels.

**Build.** Keep the navy rail, indigo selection and light canvas. Give each screen one dominant task. On Home, prefer a task heading over a third copy of the workspace name. Keep the full workspace identity accessible. Make the empty capture panel and returning question panel unmistakable. Group supporting metadata into a quiet line. Use compact neutral surfaces for secondary content and deliberate whitespace instead of a row of equally prominent cards. Avoid decorative dashboards, gradients, motion or illustrations that push the first action down.

**Pass evidence.** At 1280 × 720 and 1366 × 768, show the first capture or question, its primary button, and the essential next step without scrolling. In a populated returning fixture show the latest question and source above the fold. Preserve usability at 1024 × 576. Use the spacing and type rules in U03. Inspect actual pairs at 100% zoom and the projected sample in Focus mode. A reviewer should identify the main task without reading every label.

### U03 · Common design and language

**Evidence.** Home uses “Find it”, Library uses “Search”, conversations use “Send”, and note capture has different labels. These operations have different consequences. The current layout makes those differences easy to miss.

**Build.** In `static/tokens.css`, `static/enterprise.css` and shared personal templates consolidate repeated button, field, heading, empty, progress, status and focus treatments in the existing cascade. Reuse `app.css` and `redesign.css` where applicable. Scope personal changes. Suggested scale for primary desktop surfaces is 24–28 px page heading, 18–20 px section heading, 15–16 px reading text, at least 14 px primary action text, 36–44 px action height, 8 px spacing increments with 4 px small adjustments. Allow dense specialist tables to retain their existing sizing. Keep status text or icons alongside color. Preserve high contrast, reduced motion and high-DPI rendering.

Use one term for each task. For example, “Find files” filters the Library, “Find a passage” searches source text, “Open draft” takes a draft to Conversations and “Send” submits it. Never imply a paid answer is free or that a source is searchable just because it was stored. Keep UTC headings, tooltip and value aligned. Keep the V01 wrapping fix and V03 timestamp tests.

**Pass evidence.** Compare Home, Library, Chat, evidence, Map and demo side by side. Capture normal, focus, loading, disabled, success and error treatments. Check 4.5:1 normal text and 3:1 large text contrast, visible keyboard focus, larger type, nested overflow and readable icon names. Identify any intentional component exceptions.

### U04 · First impression

**Evidence.** [Login](PERSONAL_DESKTOP_ACCEPTANCE.html#s1) and [first session](PERSONAL_DESKTOP_ACCEPTANCE.html#s2) repeat the same promise. The two entry paths work, but a new user must imagine the result.

**Build.** On the local personal sign-in page keep a concise explanation and one clearly fictional example of a question, a quoted line and its source. Replace an existing explanatory block, never add a tall hero above the form. Do not display any actual private content before login. After login, lead with the choice “Start with my notes” or “Explore the sample”. Explain which begins empty and private, which is fictional and restartable, and that source search works without paid AI. Keep existing-workspace and advanced routes secondary but visible. Retain branding, access-denied handling and keyboard order. A sample preview must be labeled as an example and must never be passed off as a live result.

**Pass evidence.** Both choices visible together on a scaled laptop, no new mandatory dialog, direct keyboard access. Verify the clean eligible owner, existing account and non-creator separately. An unfamiliar viewer should explain the purpose and distinguish sample from personal in 30 seconds.

### U05 · Navigation and search intent

**Evidence.** The top bar, Home and Library can each offer search. The workspace picker in the captured personal fixture shows a repeated “Personal / Personal” hierarchy and puts administrative links above workspace search. The previous menu clipping defect is closed.

**Build.** In `templates/personal_topbar.html`, `personal_menu.html`, `personal_home.html`, `static/switcher.js`, `personal.js` and the picker results template, put workspace switching first. Keep Ctrl+K and mark the current workspace. Omit redundant hierarchy for generated personal containers. Retain meaningful disambiguation for duplicate workspace names. Move administrative links into a secondary group. Keep content search visually distinct from workspace selection. On Library, avoid two equivalent file filters and preserve the query when moving between catalog, passage and source. Keep drafts separate from URL parameters and logs. Preserve the existing sample-only navigation boundaries.

**Pass evidence.** Home, Library, Conversations and Map each take one rail selection. Ctrl+K, typing, arrows, Enter and Escape work with 1 and 500 permitted workspaces. Test identical names, no access, Back after opening a filtered result, two users, collapsed rail, Focus, 20% larger text and full workspace restoration. No horizontal scrolling or cut-off label in More. Measure the actual sidebar and label rectangles.

### U06 · Document management

**Evidence.** [Library](PERSONAL_DESKTOP_ACCEPTANCE.html#s12) has a useful four-column view. Long similar names remain difficult to distinguish. Ask opens an editable title-based prompt and can search the entire workspace. The current action could be mistaken for a single-document search.

**Build.** Keep the columns. Give each row a clear title, source type, current state and one contextual next action. Make duplicate names distinguishable using permitted origin, date or a safe unique suffix. Provide inline status filters for ready, processing and needs attention when relevant, preserving search and sort. Put uncommon actions in a keyboard-accessible menu. Keep removal confirmation explicit about what is affected. Retain the all-column option and retry protections. Show why a file is waiting and what the user can do when conversion cannot complete. Use live announcements only on meaningful changes.

Choose the smallest truthful Ask design. Keep the existing editable draft and explain that it searches all permitted sources unless genuinely scoped. For duplicate titles, open the intended source or provide an explicit verified source selection. Do not infer identity from a title. Never silently change retrieval scope or submit the draft.

**Pass evidence.** Mix 20 files including duplicate titles, long filenames, two origins, an unreadable scan, an unsupported type and a delayed conversion. Locate and open the intended item, retry safely and return with state preserved. Test role restrictions and denied sources. Require three ordinary rows fully visible at 1366 × 768. Preserve the fixed year-end instant across both views, UTC, Kolkata, New York and Auckland, with scripts on and off, after sorting and row replacement.

### U07 · Chat and evidence

**Evidence.** [Answer](PERSONAL_DESKTOP_ACCEPTANCE.html#s8) and [proof](PERSONAL_DESKTOP_ACCEPTANCE.html#s9). Excerpt mode is explained in the header and repeated in the answer. The Kyoto response contains multiple headings before the useful line. A busy answer and citations compete for a narrow column.

**Build.** Review `templates/chat.html`, `_chat_message.html`, `_source_chip.html`, `source_read.html`, `static/chat.js` and `modal.js`. Prioritize the returned passage and its citation. Keep an unambiguous answer-mode indicator. Minimize boilerplate, group extra sources under an accessible disclosure where space is tight and make the first citation directly actionable. Preserve original quotation text and order, full source access and the difference between excerpts and generated answers. Do not fabricate summaries, suppress contradictory context or hard-code sample answers. Show a useful next action for no result, stale sources and provider failure. Keep Rename and Delete discoverable but secondary.

**Pass evidence.** With a compact question and the standard Kyoto answer, see the first relevant text and its citation without scrolling at 1280 × 720. One action opens the marked passage. Escape restores the exact focus, scroll and draft. Verify long answers, unavailable provider, conflicting notes, no matches, a retired citation, revoked permission, title punctuation, duplicate Send, browser history and drafts with scripts disabled. The cited document must match the retrieved passage. Retain the existing retrieval scorecard and per-question comparisons.

### U08 · Knowledge visualization

**Evidence.** The [map](PERSONAL_DESKTOP_ACCEPTANCE.html#s14) starts at y=172 and the [inspector](PERSONAL_DESKTOP_ACCEPTANCE.html#s15) is useful. In `static/graph.js`, the node-label paint uses 12 × pixel ratio. The sample truncates a packing-note title even on a sparse canvas.

**Build.** Keep Fit, focus, reset, list view and keyboard search. Prioritize selected, hovered and keyboard-focused node names. Increase the effective selected-label size to at least 16 CSS px, and aim for 14 px for visible ordinary labels at default zoom. Use measured bounds, avoid collisions and reserve space for the legend. On sparse maps prefer full names where they fit. On dense maps progressively reduce background labels and supply the complete focused label in a keyboard-accessible inspector. Keep the source, quoted line and reason for the relationship visible. Respect device pixel ratio, system fonts, reduced motion, viewer permissions and the non-canvas list. Avoid introducing another visualization library.

**Pass evidence.** Test empty, pending, failed, four-node and dense maps, long names and restricted sources. Keep the canvas start at or above the original 230 px target at 1366 × 768. At default Fit on the sample the shared reference must be readable and selecting it must reveal all three supporting passages. Check screenshots at native size, 125% and 150% effective scaling. Measure painted label bounds as well as DOM geometry. Preserve selected node and list equivalence during format changes.

### U09 · Demonstration accuracy and safe delivery

**Observed code gap.** `platform_core/presenting.py::checklist` marks the question step from existence of a first conversation, the add-and-find step from existence of an added entry, and the resume-and-restart step from the resumed flag. These predicates are weaker than the displayed claims. A happy-path rehearsal may pass even if a step ticks early. The sample subtitle in `templates/personal_home.html` still says three notes after an added fourth source. Reproduce these states before changing them.

**Build.** Align checklist wording and evidence in `presenting.py`, `personal.py`, `_demo_checklist.html`, `demo_script.html` and the rehearsal. Use actual sample-scoped events or narrower step labels. A suggested question is complete when its answer is available, not when any conversation exists. “Add and find” needs retrieval of the newly added note. Separate “Resume” from “Restart sample”. Restart is an explicit confirmed reset and starts a fresh checklist. Avoid recording personal query text or creating tracking outside the sample. Describe the sample as starting with three fictional notes or derive copy from authorized state. Show one next action, retain the overview, script and visible Exit. Explain that exit returns to personal content before the presenter shares a private screen. Do not add a forced extra modal to every step.

**Pass evidence.** Test an unrelated first question, saving without searching, failed retrieval, a result from another source, resume without restart, canceled restart, repeated reset, interrupted tour, stale map and no worker. Ensure no false ticks. Verify server-side isolation across direct URLs, search, recent history, Back, another session and live updates. Rehearse three consecutive offline tours in under five minutes each with no outbound request or private marker. Retain the worker-free check and real data path. Confirm the presenter can do the same without automation.

## Protect the three existing 9s

| ID | What must remain true | Regression proof |
|---|---|---|
| U10 | One choice from eligible first session to an editable note. No integration wizard or tutorial as a prerequisite. | New owner → note → save → search → open proof. Include denied user, duplicate click and no-script paths. |
| U11 | Continue and Recently added remain visible and useful. “Searchable” and “published map” remain separate. | 0, 1 and many sources, long titles, expired history, changed access and pending work. One click resumes without sending. |
| U12 | A person can capture, search and return privately without provider keys or team setup. | Use a private sentinel in disposable data. Verify after restart and sample exit, ensure it never appears in presentation, and preserve advanced access and the full workspace. |

## Integration, comparison and release checklist

1. **Comparable evidence.** Capture Chrome and Edge before and after at 1920 × 1080, 1366 × 768, 1280 × 720, 1093 × 614 and 1024 × 576. Repeat the 320 standard screen/size/browser checks plus expanded More, time zones, dense Map and the states above. Compare the same role, zoom, source data and viewport for each pair. Save the original fixture where meaningful. For the UTC check use 2026-12-31T23:45:00Z. It must remain Dec 31, 23:45 in an explicitly UTC column.
2. **Test behavior before scoring.** Extend the current tests and run the commands below from the repo root in PowerShell on a disposable checkout. Use fresh output folders, exclude the documentation folder from the copy and lint targets, and do not commit raw test profiles. If a visual change updates a test selector, keep the original behavior assertion. Do not weaken fixtures, thresholds, contrast checks, privacy checks or timing limits. Verify process exit codes, failures and skips. Run expensive timing tests serially.

```powershell
$python = '.\.venv\Scripts\python.exe'
$out = Join-Path $PWD ('.runtime\desktop-nine-' + (Get-Date -Format yyyyMMdd-HHmmss))
New-Item -ItemType Directory -Path $out | Out-Null
$env:REVALIDATION_EVIDENCE = $out
$env:DIGITAL_BRAIN_REQUIRE_BROWSER = '1'
$env:DIGITAL_BRAIN_REQUIRE_EDGE = '1'

# Run this block before editing. Repeat it after implementation with PAIR_SIDE set to after.
$env:PAIR_SIDE = 'before'
foreach ($browser in 'chrome','edge') {
    $env:GALLERY_BROWSER = $browser
    & $python manage.py test platform_core.tests.test_personal_gallery
    if ($LASTEXITCODE -ne 0) { throw "Gallery failed in $browser" }
}
# After both captures, run the integrated checks on the final changes.
& $python manage.py check
& $python manage.py makemigrations --check --dry-run
.\.venv\Scripts\ruff.exe check platform_core digitalbrain scripts revalidation/tools
& $python manage.py test platform_core.tests.test_launcher platform_core.tests.test_authenticator platform_core.tests.test_browser_personal platform_core.tests.test_personal platform_core.tests.test_browser_desktop platform_core.tests.test_chat_draft platform_core.tests.test_chat_stream platform_core.tests.test_browser.KnowledgeMapTests platform_core.tests.test_ops_graph platform_core.tests.test_demo_reset
& $python manage.py scorecard --check --json "$out\scorecard.json"
& $python revalidation/tools/launcher_drill.py --out "$out\launcher.json"
& $python revalidation/tools/demo_rehearsal.py --out "$out\rehearsal" --runs 3
```

Run the entire test suite and normal CI in the authorized development workflow. If the excluded folder causes a fixture dependency, disclose exactly what could not run and continue independent tests. Keep local and CI evidence separate. The prior build passed 7/7 CI jobs, the launcher drill passed 9/9, and paced demonstrations took 264.7, 263.9 and 263.7 seconds with 14 clicks. Use these as comparison data. Investigate new delays and extra clicks. Never remove real work or shorten scripted pauses to hit a time.

3. **Human acceptance for this iteration.** Suggested small formative trial, not a statistical certification. Use an unfamiliar person if available, preferably three, with disposable profiles. Give no hints before the task. Have the presenter run the live demo three times. Stop sharing before exiting to personal Home. Keep all participant data private. If nobody is available, leave the human rows blank and deliver working software and an exact test script. Do not turn this into another engineering cycle.

| Task or prompt | Proposed target | Actual time, clicks, mistakes, help |
|---|---|---|
| “What can you do here? Which choice would you use for a demonstration?” | Correct purpose and choice in 30 seconds | |
| “Start this new copy for personal use.” | No typed commands or external instructions, no skipped authentication | |
| “Save a made-up note, find the answer and show exactly where it came from.” | Under five minutes unassisted from signed-in Home | |
| “Find the file that needs attention and explain the next action.” | Correct file, state and recovery path | |
| “Find your last answer again.” | One selection from Home, no resend | |
| “Show how two sources relate and read the supporting lines.” | Correct relationship, labels readable at presentation distance | |
| Live Kyoto tour 1 / 2 / 3 | Each under five minutes, no wrong workspace, no private content, accurate ticks | |

4. **Scoring and stop rule.** For each U01–U12 record the previous score, observed change, supporting test name, matched screenshot, open limitation and reviewer score or pending. A 9 means the core task is obvious, completed without workaround, readable at the specified desktop sizes, and handles the stated error and accessibility cases. In a category dependent on a human judgment, mark that judgment pending until observed. A 10 requires additional evidence of exceptional ease across repeated use. Report the minimum and equal-weight mean. Never round a category below 9 up to a pass. Do not pursue unrelated features to raise the average.

### Deliverables

- Working implementation and tests for U01–U09, with U10–U12 preserved. Keep a short changed-files list and explain irreversible or shared behavior changes.
- `PERSONAL_DESKTOP_9_RESULTS.md` with the 12-row scorecard, regression results, real timings, failures/skips, human trial sheet, startup and demo instructions, tested revision and any remaining actions.
- `PERSONAL_DESKTOP_9_COMPARISON.html` with embedded offline before/after pairs, Chrome and Edge selector, keyboard navigation, zoom, screen IDs and clear labels for new states. Validate every image, selector and link in both browsers. Use synthetic data only. Never include passwords, real notes, authenticator QR codes or recovery codes.
- Conclude with which categories have evidence for 9 or above, which still need design or human review, and exactly what remains. If the only gap is real-person validation, say that and stop.
