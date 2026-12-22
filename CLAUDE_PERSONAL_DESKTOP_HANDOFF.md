# Digital Brain | Personal desktop and demo implementation handover

19 December 2026 · Windows · a2c981b plus existing local edits · [Open the 17-screen visual review](https://github.com/ajitk15/digitalbrain/blob/fa9f9cf/PERSONAL_DESKTOP_REVIEW.html)

## Assignment for Claude

Implement the changes below in a single coordinated pass. Start with the visible personal journey, then the repeatable demo and the remaining desktop polish. Deliver running code, tests, matched screenshots and a short verification report. Do not stop after a plan, a styling change or a passing suite. Use the existing Django templates and browser code. No mobile work, enterprise gates, documentation folder, framework migration or live integration setup. Preserve the user's existing changes, especially launcher, local mode and settings work. Do not switch modes, rebuild the user's demo, overwrite their configuration or reset their data for testing.

**Product decision.** The desktop should let one person collect a note, find the exact passage and come back to it later. A presenter should be able to demonstrate the same workflow with safe sample data. Keep engineering and operations tools available in the full workspace. Treat personal presentation as an opt-in workspace experience. Never infer a personal workspace from a single grant, demo permissions, development mode or administrator status.

## Review verdict

The login panel, navy navigation, indigo selection, readable tables and in-place citation dialog form a coherent base. The strongest moment was finding the correct Kyoto passage without a model. The weakest moments were getting there from a new account and returning afterward. The product repeatedly prioritizes connector setup even when a useful source can already be searched. A polished demo currently requires the presenter to explain too much administration.

| Journey | Observed outcome | Priority |
|---|---|---|
| Launch and first session | Launcher reports a URL. An administrator with no membership gets a second administrative task. | First |
| Capture | File selection works. No quick note in Add a source. Conversion, publication and AI notices compete. | First |
| Find and verify | Correct excerpt, traceable citation and keyboard return work. Prompts do not follow the content. | First |
| Return | Recent question exists but is visually subordinate to unfinished setup. | First |
| Present | Map is visually distinctive. Setup banners, dense controls and account context occupy much of the projection. | First |
| Expert screens | Tables scale well. Long tree labels, technical statuses and settings hierarchy burden casual users. | Next |

### Evidence and limits

Fresh isolated live-server browser tests ran against this working copy. Of 73 tests, 72 passed and one incident navigation test timed out. Both incident tests passed on an isolated rerun. Chrome and Edge each passed 110 automated layout checks over 22 screens at five desktop sizes. These checks cover geometry, names and sampled contrast. They do not measure comprehension, typographic hierarchy or human task times.

Three additional browser checks passed. The personal walk opened sign-in, used fixture sessions for administrator and owner, visited first-use pages, asked a question, opened the source, escaped and revisited Overview. Separately, the file test uploaded a synthetic Markdown file to the queue with automatic conversion disabled. The searchable note was seeded separately with add_knowledge. The map used a third fixture and exercised selection and Map/Detail switching. No claim of a continuous file-to-answer run. The launcher and demo builder were reviewed in code. No live installation, real account reset, hosted AI, connected systems, paid calls, CarePath rebuild or human usability study. The zero-membership admin was in a test database containing other users. Do not assume it represents every clean install.

## Proposed experience

First signed-in screen for an eligible new local owner

    Digital Brain                                     Account
    Find answers in your own notes and files.
    [Create my workspace]   [Try the sample workspace]
    Already have a workspace? Open it                     Advanced setup

Returning personal desktop at 1280 × 720

    Digital Brain     My workspace ▾        Find notes and files      Account
    Home              What would you like to find?
    Library           [ Ask about your sources …                ] [Ask]
    Conversations     3 searchable sources · Source excerpts        + Add note
    Map
                      Continue                          Recently added
                      Kyoto studio tour                 Kyoto.md · Ready
                      [Resume]                          [Open library]
    More ▾            Optional setup and background activity, collapsed

These are layout proposals. Use real counts and authorized history. Prefer one wide main column and a compact secondary column. If empty, replace the question box with the capture action. No generic dashboard statistics or duplicate navigation trees.

## Implementation backlog

Each ID includes a required acceptance check. Screen numbers correspond to the HTML review. Suggested module names are starting points. Trace existing views and permission checks before editing.

### P0 | First use through first verified answer

**P01 · Windows launch and recovery** — start-all.cmd, start-all.ps1, stop-all.cmd. The normal success path prints the URL and the command window may close. After health readiness, open exactly one local browser tab on interactive launch, including an already-running instance. Offer a no-browser option for scripts. If auto-open fails, keep a selectable URL and recovery action visible. Explain missing administrator, failed prerequisites and port conflicts in plain language. Preserve process ownership and existing install flags. Test fresh profile, repeated launch, occupied port, failed readiness, no-browser and stop/restart in a disposable directory. Never launch a browser before readiness or stop unrelated processes.

**P02 · Personal entry and sign-in** — screens 1–2, templates/registration/login.html, dashboard.html, organization creation services. Replace administrator-only help on explicitly local personal setup with a first-run route. Offer the two choices above after authentication where authorized. Create a dedicated private workspace atomically through existing organization, portfolio, product and application services with explicit owner membership. Hide hierarchy defaults from the user. If the person lacks creation rights, show the appropriate request path. No automatic access to existing data. Test double submission, rollback on failure, return sign-in, existing memberships and a regular denied user. A new eligible owner should need at most two selections from signed-in Overview to the first capture panel.

**P03 · Setup follows intent** — screens 3–4, application_home.html, onboarding.html, application_nav.html. The observed engineering/operations configuration shows five stages and ten required steps. Give personal workspaces three milestones — add material, find a passage, open the source. Show one next action. Make integrations optional and move the knowledge cycle, publishing and ticket setup under More. Keep genuine blockers visible. Test no connectors, no AI, one searchable source without a published graph, restricted viewer and full engineering setup. No connector reminder on personal Home, Library, Chat or Map unless explicitly requested.

**P04 · Capture a note or file** — screens 5–6, source_add.html, documents.html, _source_row.html, static/documents.js, platform_core/documents.py. Add a Note option with title, plain text, keyboard save and cancel with unsaved-work protection. Use existing authorized ingestion, content safety, provenance and audit paths. Keep file, folder and link. Explain saved-only versus searchable formats before submission. Show one current state per item with details available. Replace “Uploaded 1 document(s)”, “0 of 0” and premature “No content” with meaningful singular, queued, processing, ready, failed and stored-only states. Preserve scanner enforcement. On readiness offer Ask about this source with real scope or an explicit editable question. Test duplicate submits, invalid file, unavailable scanner, stopped worker, retry, refresh and permission removal. Verify both a saved note and an actual supported file through conversion, search and citation in separate uninterrupted browser tests. Do not seed a ready record in those tests.

**P05 · Make Home useful on return** — screens 3 and 10, dashboard.html, application_home.html, _questions.html, _knowledge_state.html. A large empty left column and a narrow right column put the latest question near the bottom. Prioritize Resume and recent sources. Distinguish “1 searchable source” from “No published map”. Use a single personal landing page, keep Overview as the full-workspace switcher. Show the most recent permitted question and source above the fold. Test 0, 1 and many sources, long names, changed permissions and expired history. Resume in one click without submitting the question again.

**P06 · Match questions to content** — screens 7–8, chat.html, _chat_message.html, static/chat.js. An empty workspace and a Kyoto note both offered deployment and incident questions. With zero sources, explain how to add one. Derive editable starters only from readable material or safe sample prompts. Avoid paid generation. One compact indicator should explain “Source excerpts” or “AI answer”. Do not offer an unavailable AI mode as an immediate action. Explain configured retention in natural language. Preserve explicit Send, Enter, Shift+Enter and private draft handling. Test no answer, offline provider, stale citation, duplicate Send, long reply, a private draft and a second user. No draft in URLs or logs. Hide unrelated clear-all actions in a confirmed conversation menu.

**P07 · Evidence first** — screens 8–9, _source_chip.html, knowledge_detail.html, static/modal.js. The short passage opened with its title out of view while AI classification, rules and archive controls dominated. Provide a focused read view with sticky title, matched passage, surrounding context, source date and Close. Keep access restrictions visible and management controls behind a permitted Manage link. Retain the full source view. Test short and long sources, exact passage targeting, keyboard focus, Escape returning to the original chip, preserved scroll and draft, withdrawn access and no hidden record counts. Source proof should be reachable in at most two activations from the result.

### P0 | A safe, repeatable demonstration

**D01 · Sample workspace without external prerequisites.** The existing start-all.ps1 -Demo route invokes scripts/rebuild_demo.py with connector, model and local data dependencies. Keep that advanced route separate. Add an explicit authenticated sample choice using a small deterministic local fixture, e.g. a Kyoto itinerary, packing note and meeting-point update with a shared reference. Use real ingestion and retrieval with approved fictional content. Provide an actual graph built by the supported local path. Verify question, passage and relationship during preparation. Show ready, still preparing or actionable failure. No real credentials, hidden model calls, prewritten answers presented as generation, or network dependency. Test with outbound services unavailable and repeat creation twice without duplicates.

**D02 · Presenter privacy and restart.** Extend the existing Focus mode and clearly label Sample throughout. Limit suggested content, recent history, switcher, search, graph, previews and deep links to the sample during presentation. Enforce boundaries on the server. Do not rely on CSS to hide personal records. Keep visible Exit demo and a keyboard escape path. Existing organization reset preserves some documents and configuration, so do not use it as a personal demo restart. Offer an explicit sample-only restart with scope confirmation, preferably recreating a disposable session. Test cancellation, a second session, browser Back, restart twice and exit. Verify a personal sentinel note, prior drafts, settings and personal history remain unchanged and never appear in the demo.

**D03 · Five-minute rehearsal.** Include a dismissible checklist with links to the real screens and a resume option. Give the presenter a short script. Test without AI keys and with an unavailable worker. Keep a working search fallback if mapping is unavailable and label that degraded state.

| Time | Presenter action | Expected proof |
|---|---|---|
| 0:00–0:30 | Open sample | Sample badge, purpose and starter question visible |
| 0:30–1:20 | Ask “What should I bring on the Kyoto studio tour?” | A real excerpt mentions sketchbook and water with citation |
| 1:20–2:00 | Open citation, check passage, Escape | Title and quoted passage visible together. Draft retained |
| 2:00–3:00 | Open map and select shared reference | Related sources and the reason for the connection are readable |
| 3:00–4:15 | Add a short fictional meeting note and find it | Real completion status and a new result with provenance |
| 4:15–5:00 | Resume prior question, exit and restart sample | No personal content visible, clean repeatable starting state |

### P1 | Desktop design and navigation

**V01 · Simplify the shell** — screens 10–11. Work in templates/base.html, application_nav.html, static/navigation.js, switcher.js and focus.js. The global and app sidebars change contents, the organization tree repeats the workspace, and “Coordination” splits mid-word at 1093 × 614. Use a consistent personal rail and hide hierarchy in a workspace picker. Keep Ctrl+K, pinning, focus mode and full navigation. Provide separate labels for finding workspaces and searching content. Long names should take at most two lines with full text available by keyboard, hover and accessible name. Test long names and 500 grants, inactive permissions, keyboard focus and persistence per user.

**V02 · Make the interface readable from a meeting table** — all screens. Preserve the existing logo, navy rail and indigo active state. Use static/tokens.css, app.css, redesign.css and enterprise.css in their current layer order. Scope personal styling explicitly. Avoid another global override stylesheet. Aim for 15–16 px reading text, at least 14 px actionable labels, 20–24 px page headings, a consistent 8 px spacing scale and 36–40 px primary controls. Keep compact expert tables available. Prefer one filled primary action per task region. Reserve amber for conditions that require attention. Replace recurring setup and disabled-AI banners with one contextual status. Test focus visibility, non-color status cues, 4.5:1 normal text contrast, large system fonts and reduced motion. Compare actual screen pairs at equal viewport size.

**V03 · Library and recovery** — screens 6, 12. Default columns should be source, current state, last updated and actions. Put graph, quality, conversion history and origin details in an expandable area. Retain sort, search, filters, UTC detail and expert view. Explain which subset quality evaluates. Keep remove actions named, scoped and confirmed. Test long filenames, empty search, failed conversion, pending scan, duplicate names and return from details with filters intact. The first three ordinary rows should fit at 1366 × 768.

**V04 · Make the map understandable** — screens 13–15, templates/graph.html and static/graph.js. The canvas starts at y=357 on the 1366 × 768 fixture. Prioritize search, Fit and focus. Move secondary controls under More, group draft/version status and keep the legend collapsible. Target canvas start at or above 230 px at 1366 × 768 in personal mode. Keep a visible zoom reset. Lead the inspector with a plain-language relationship and the supporting source. Suppress irrelevant code diagnostics. Preserve keyboard node selection and an equivalent source list. For pending work show last activity, searchable fallback and authorized retry. Test empty, pending, failed, small, dense and restricted data. Retain Map/Detail selection and back navigation.

**V05 · Settings and advanced actions** — screens 16–17. Keep Code Factory, ServiceOps, portfolio health, audit and connector configuration available through More where entitled. Explain local excerpt search, optional paid answers and budget before bulk changes. Hide irrelevant setup warnings. Do not silently switch models or expose credentials. Test no provider, missing key, exhausted budget, viewer permissions and full-workspace restoration. Keep compact incident previews and queue filters.

**V06 · Incident navigation reliability** — the combined run hit a 15-second timeout after clicking Open incident in the older-incident workflow. Both incident tests passed on isolated rerun. Do not claim a reproducible product bug without evidence. Trace click-to-response, browser navigation, server timings and return state. Repeat five times under typical load and in the combined suite. Fix any confirmed cause. Do not merely raise the timeout. Keep this branch out of the primary personal demo.

## Verification and delivery contract

1. Save the baseline revision, diff summary and clean synthetic fixtures. Implement P01–P07 and D01–D03 first. Apply V01–V05 to those screens during implementation. Investigate V06 independently. Keep full-workspace behavior under regression tests.
2. Add durable browser tests for a blank authorized profile, existing user, real file processing, offline sample, rejected access, retry, safe restart and exit. Add unit tests for creation idempotency, role boundaries, authorization changes and sample isolation. Test consumer-visible behavior with JavaScript enabled. A green geometry test alone cannot close a design item.
3. Run the current suite below plus new tests, Django checks, migration drift, lint and full CI. Record failures and skips. Preserve the user's unrelated changes.

   ```powershell
   $env:REVALIDATION_EVIDENCE = "$PWD\.runtime\personal-after"
   .venv\Scripts\python.exe manage.py test platform_core.tests.test_browser_desktop platform_core.tests.test_browser_start platform_core.tests.test_chat_draft platform_core.tests.test_demo_reset platform_core.tests.test_browser.KnowledgeMapTests
   .venv\Scripts\python.exe manage.py check
   .venv\Scripts\python.exe manage.py makemigrations --check --dry-run
   .venv\Scripts\ruff.exe check .
   ```

4. Verify Chrome and Edge at 1920 × 1080, 1366 × 768, 1280 × 720, 1093 × 614 and 1024 × 576. Match the 17 gallery states before and after, with identical viewport, role and data. Add first capture, failure, restart and privacy evidence. Inspect each image. Confirm no horizontal page overflow, hidden controls or clipped focus. Never attach personal data.
5. Proposed acceptance targets, not measured baselines — an unfamiliar person can explain the purpose within 30 seconds, save a note and verify a passage within five minutes without assistance, and resume in one click. Run three consecutive offline rehearsals under five minutes each. Record measured times, wrong turns, clicks and assistance separately from automation. If human checks are unavailable, leave them pending.
6. Deliver PERSONAL_DESKTOP_RESULTS.md and a local before/after gallery. For every ID report implemented, verified, failed or pending with changed files, test name, screenshot and remaining limitation. State exact startup instructions for personal and sample use. No enterprise sign-off or public deployment.
