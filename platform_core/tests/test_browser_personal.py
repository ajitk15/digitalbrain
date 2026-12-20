"""A personal workspace and the sample, used as a person uses them (P01-V06).

Each journey starts with nothing stored and makes what it needs on screen: a first
note written, asked about and checked; a file taken through the real conversion; the
sample opened, asked, mapped, restarted and left, with a private note in the next
workspace that must never appear. Then the same pages at five desktop sizes, with
names as long as the form allows.

`REVALIDATION_EVIDENCE` names a folder for a picture of each step. Edge repeats the
whole module where it is installed.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from platform_core import personal
from platform_core.document_worker import process_next_document
from platform_core.models import (
    Application,
    ApplicationFeature,
    ChatConversation,
    ChatMessage,
    Document,
    FactoryRun,
    KnowledgeEntry,
    KnowledgeGraph,
    User,
)
from platform_core.workbench import add_knowledge

from .evidence import evidence_folder
from .test_browser import BrowserTestCase
from .test_browser_desktop import (
    BROKEN_WORDS,
    CLIPPED,
    CONTRAST,
    GEOMETRY,
    OUT_OF_SIGHT,
    SET_FONT,
    SIZES,
    UNNAMED,
)
from .test_documents import private_folder

SENTINEL = "Heron-Quill-77"
LAPTOP = {"width": 1366, "height": 768}
#: Where focus is, as something to compare.
FOCUSED = "document.activeElement.id || document.activeElement.className"


@override_settings(PERSONAL_WORKSPACES=True, DOCUMENT_AUTO_CONVERT=True)
class PersonalBrowserCase(BrowserTestCase):
    browser_name = "chrome"

    def setUp(self):
        # Not `BrowserTestCase.setUp`: that person already holds applications, and
        # these start from somebody with none.
        self.directory = private_folder(self)
        from django.test import override_settings as settings_for

        config = settings_for(BASE_DIR=Path(self.directory.name))
        config.enable()
        self.addCleanup(config.disable)
        self.owner = User.objects.create_user("ada", is_platform_admin=True)
        self.context = self.browser.new_context(viewport=LAPTOP)
        self.addCleanup(self.context.close)
        self.sign_in(self.owner)
        self.page = self.context.new_page()
        self.page.set_default_timeout(15000)
        self.script_errors = []
        self.page.on("pageerror", lambda error: self.script_errors.append(str(error)))
        self.page.on(
            "console",
            lambda said: self.script_errors.append(said.text)
            if said.type == "error" and "favicon" not in said.text else None,
        )

    def shot(self, name):
        folder = evidence_folder()
        if folder:
            shots = Path(folder, "personal", self.browser_name)
            shots.mkdir(parents=True, exist_ok=True)
            self.page.screenshot(path=str(shots / f"{name}.png"))

    def home(self):
        self.page.goto(self.live_server_url)

    def own(self, *notes):
        app = personal.create(self.owner, personal.OWN)[0]
        for title, text in notes:
            add_knowledge(self.owner, app.pk, title, text)
        return app

    def ask(self, words):
        self.page.fill("#home-question", words)
        self.page.click(".home-ask .button")
        self.page.wait_for_selector(".chat-assistant")


class FirstNoteTests(PersonalBrowserCase):
    def test_from_nothing_to_a_checked_source_and_back(self):
        self.home()
        self.assertTrue(
            self.page.get_by_role("heading", name="Find answers in your own notes and files.")
            .is_visible()
        )
        self.shot("01-first-run")
        # One press from signed in to somewhere to write.
        self.page.click("text=Create my workspace")
        self.page.wait_for_selector("#first-note-heading")
        self.assertEqual(self.page.locator("main .button:not(.secondary)").count(), 1)
        self.shot("02-first-note")
        self.page.fill("input[name=title]", "Boiler")
        self.page.fill(
            "textarea[name=text]",
            "Bought in 2019 from Marsh & Sons.\n\nOrla serviced the boiler in May. "
            "The pressure should read 1.4 bar.\n\nThe manual is in the hall cupboard.",
        )
        self.page.press("textarea[name=text]", "Control+Enter")
        self.page.wait_for_selector(".home-ask")
        self.assertIn("1 searchable source", self.page.inner_text(".home-standing"))
        self.assertIn("No published map", self.page.inner_text(".home-standing"))
        self.shot("03-home-one-source")

        self.ask("What pressure should the boiler read?")
        answer = self.page.inner_text(".chat-assistant")
        self.assertIn("1.4 bar", answer)
        self.assertEqual(self.page.locator("text=AI answers are not set up").count(), 0)
        self.shot("04-answer")

        # One press from the answer to the words, and Escape back to where it was.
        self.page.fill("#id_question", "A question not sent yet")
        chip = self.page.locator(".source-chip").first
        chip.focus()
        place = self.page.evaluate("document.querySelector('#chat-messages').scrollTop")
        self.page.keyboard.press("Enter")
        self.page.wait_for_selector("dialog[open] #passage mark")
        self.assertIn("1.4 bar", self.page.inner_text("dialog #passage"))
        self.assertEqual(self.page.inner_text("dialog h1"), "Boiler")
        title, passage = (
            self.page.locator(f"dialog {where}").bounding_box() for where in ("h1", "#passage")
        )
        for box in (title, passage):
            self.assertGreaterEqual(box["y"], 0)
            self.assertLessEqual(box["y"] + box["height"], LAPTOP["height"])
        self.shot("05-source")
        self.page.keyboard.press("Escape")
        self.page.wait_for_selector("dialog[open]", state="hidden")
        self.assertIn("source-chip", self.page.evaluate(FOCUSED))
        self.assertEqual(self.page.input_value("#id_question"), "A question not sent yet")
        self.assertEqual(
            self.page.evaluate("document.querySelector('#chat-messages').scrollTop"), place
        )

        # Back tomorrow: signing in lands here, and one press resumes it unasked.
        asked = ChatMessage.objects.count()
        self.home()
        self.page.wait_for_selector("#continue-heading")
        self.assertEqual(self.page.locator(".home-steps").count(), 0)
        self.shot("06-home-return")
        first = self.page.locator(".home-lists a", has_text="What pressure").bounding_box()
        self.assertLessEqual(first["y"] + first["height"], LAPTOP["height"])
        self.page.click(".home-lists a:has-text('What pressure')")
        self.page.wait_for_selector(".chat-assistant")
        self.assertEqual(ChatMessage.objects.count(), asked)
        self.assertNoScriptErrors()

    def test_words_not_saved_are_asked_about_before_they_go(self):
        app = self.own(("Boiler", "Serviced in May."))
        self.open("application", app.pk)
        self.page.click("text=Add note or file")
        self.page.wait_for_selector("dialog[open] textarea[name=text]")
        self.shot("07-add")
        self.page.fill("dialog textarea[name=text]", "Half a thought")
        asked = []

        def stay(dialog):
            asked.append(dialog.message)
            dialog.dismiss()

        self.page.once("dialog", stay)
        self.page.click("dialog .actions >> text=Cancel")
        self.assertEqual(len(asked), 1)
        self.assertEqual(
            self.page.input_value("dialog textarea[name=text]"), "Half a thought"
        )
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.click("dialog .actions >> text=Cancel")
        self.page.wait_for_selector("dialog[open]", state="hidden")
        self.assertEqual(KnowledgeEntry.objects.filter(application=app).count(), 1)
        self.assertNoScriptErrors()

    def test_the_first_steps_work_without_script(self):
        context = self.browser.new_context(java_script_enabled=False, viewport=LAPTOP)
        self.addCleanup(context.close)
        context.add_cookies(self.context.cookies())
        page = context.new_page()
        page.goto(self.live_server_url)
        page.click("text=Create my workspace")
        page.fill("input[name=title]", "Boiler")
        page.fill("textarea[name=text]", "The pressure should read 1.4 bar.")
        page.click("text=Save note")
        page.fill("#home-question", "What pressure should the boiler read?")
        page.click(".home-ask .button")
        page.click(".source-chip")
        self.assertIn("1.4 bar", page.inner_text("#passage"))
        page.click(".read-tools .button")
        page.wait_for_selector(".chat-assistant")


class FileTests(PersonalBrowserCase):
    def test_a_file_is_read_found_and_cited(self):
        """Nothing seeded: chosen, sent, converted by the worker's own step, asked about."""
        app = self.own()
        path = Path(self.directory.name, "allotment-plan.md")
        path.write_text(
            "# Allotment plan\n\n## Planting\n\nGarlic goes in bed three in October.\n",
            encoding="utf-8",
        )
        self.open("application", app.pk)
        self.page.click(".first-other >> text=files")
        self.page.wait_for_selector("dialog[open] .part-files input[type=file]")
        self.page.set_input_files("dialog .part-files input[type=file]", str(path))
        self.assertIn("can be searched", self.page.inner_text("dialog .part-files .file-outlook"))
        self.page.click("dialog .part-files button.button")
        self.page.wait_for_selector(".notice-success")
        said = self.page.inner_text(".notice-success")
        self.assertIn("1 document saved", said)
        self.assertNotIn("(s)", said)
        self.shot("10-file-queued")
        document = Document.objects.get(application=app)
        self.assertEqual(document.status, "queued")
        self.assertIn("document", self.page.inner_text("main").lower())

        process_next_document()
        self.open("documents", app.pk)
        row = self.page.locator("tr", has_text="allotment-plan.md")
        self.assertIn("Ready to search", row.inner_text())
        self.assertEqual(
            self.page.locator(".sources-table th:visible").all_inner_texts()[1:],
            ["State", "Last updated (UTC)", "Actions"],
        )
        self.shot("11-library-ready")
        row.get_by_role("button", name="Ask about").click()
        self.page.wait_for_selector("#id_question")
        # A question to edit, not one already asked.
        self.assertEqual(
            self.page.input_value("#id_question"), "What does “allotment-plan.md” say?"
        )
        self.assertFalse(ChatMessage.objects.exists())
        self.assertNotIn("allotment", self.page.url)
        self.page.fill("#id_question", "When does the garlic go in?")
        self.page.press("#id_question", "Enter")
        self.page.wait_for_selector(".chat-assistant .source-chip")
        self.page.click(".chat-assistant .source-chip")
        self.page.wait_for_selector("dialog[open] #passage")
        self.assertIn("bed three in October", self.page.inner_text("dialog #passage"))
        self.shot("12-file-source")
        self.assertNoScriptErrors()

    def test_a_file_that_cannot_be_read_says_what_to_do_and_is_tried_again(self):
        app = self.own(("Boiler", "Serviced in May."))
        document = Document.objects.create(
            application=app, uploaded_by=self.owner, name="scan of the lease.pdf", size=9,
            sha256="0" * 64, status="failed", origin="upload",
            conversion_error="This PDF has no text layer. Export it with text, or add a note.",
        )
        self.open("documents", app.pk)
        row = self.page.locator("tr", has_text="scan of the lease")
        self.assertIn("Could not be read", row.inner_text())
        self.shot("13-library-failed")
        self.assertEqual(row.get_by_role("button", name="Retry converting").count(), 1)
        self.open("application", app.pk)
        self.assertIn("1 could not be read", self.page.inner_text(".home-standing"))
        self.assertTrue(Document.objects.filter(pk=document.pk).exists())

    def test_the_library_keeps_its_search_while_a_source_is_read(self):
        app = self.own(*[(f"Note {n} about the garden", f"Bed {n}.") for n in range(8)])
        self.open("documents", app.pk, query="?q=garden")
        whole = self.page.locator("tbody tr").evaluate_all(
            "(rows) => rows.filter((r) => r.getBoundingClientRect().bottom <= innerHeight).length"
        )
        self.assertGreaterEqual(whole, 3)
        self.shot("14-library-search")
        self.page.click("tbody a.source-name >> nth=2")
        self.page.wait_for_selector("dialog[open] .read-view")
        self.page.keyboard.press("Escape")
        self.page.wait_for_selector("dialog[open]", state="hidden")
        self.assertIn("q=garden", self.page.url)
        # Closing hands the keyboard back to the row a moment after the source is gone:
        # typing before that can send Enter to the row instead of the search.
        self.page.wait_for_selector("tbody a.source-name:focus")
        self.page.fill("#document-search", "nothing has this in it")
        self.page.press("#document-search", "Enter")
        self.page.wait_for_selector("text=No matching sources")
        self.page.click("text=Clear search")
        self.page.wait_for_selector("tbody tr >> nth=7")


class SampleTourTests(PersonalBrowserCase):
    def setUp(self):
        super().setUp()
        self.app = self.own(
            (f"Private {SENTINEL}", f"The {SENTINEL} key is under the mat.")
        )
        self.before = list(
            KnowledgeEntry.objects.filter(application=self.app).values()
        )

    def nothing_of_theirs(self):
        body = self.page.content()
        for theirs in (SENTINEL, "under the mat", str(self.app.pk), "My workspace"):
            self.assertNotIn(theirs, body, self.page.url)
        self.assertTrue(self.page.locator(".demo-badge").is_visible())
        self.assertTrue(self.page.locator("#demo-exit").is_visible())

    def test_the_five_minute_walk_with_nothing_private_on_screen(self):
        # Their own workspace first: its page, its draft and its settings are theirs.
        self.open("application", self.app.pk)
        self.page.click(".workspace-picker > summary")
        self.page.wait_for_selector("#switcher-q")
        self.shot("20-picker")
        self.page.click("text=Open the sample workspace")
        # 0:00
        self.page.wait_for_selector(".demo-badge")
        self.assertIn("Sample workspace", self.page.inner_text(".demo-badge"))
        self.assertTrue(self.page.locator(".home-starters button").first.is_visible())
        self.assertTrue(self.page.locator(".demo-steps").is_visible())
        self.nothing_of_theirs()
        self.shot("21-sample-home")
        # 0:30
        self.page.click(f".home-starters >> text={personal.CHECK_QUESTION}")
        self.page.wait_for_selector(".chat-assistant .source-chip")
        answer = self.page.inner_text(".chat-assistant")
        self.assertIn("sketchbook", answer)
        self.assertIn("water", answer)
        # On screen as it opens, not scrolled past.
        quoted = self.page.locator(".chat-assistant >> text=Bring a sketchbook").first
        box = quoted.bounding_box()
        composer = self.page.locator("#id_question").bounding_box()
        self.assertTrue(52 < box["y"] < box["y"] + box["height"] < composer["y"], box)
        self.nothing_of_theirs()
        self.shot("22-sample-answer")
        # 1:20
        self.page.fill("#id_question", "Where do we meet")
        self.page.click(".chat-assistant .source-chip >> nth=0")
        self.page.wait_for_selector("dialog[open] #passage")
        self.assertIn("sketchbook", self.page.inner_text("dialog .read-text"))
        self.assertEqual(self.page.locator("dialog >> text=Manage source").count(), 0)
        self.shot("23-sample-source")
        self.page.keyboard.press("Escape")
        self.page.wait_for_selector("dialog[open]", state="hidden")
        self.assertEqual(self.page.input_value("#id_question"), "Where do we meet")
        # 2:00
        self.page.click(".application-menu >> text=Map")
        self.page.wait_for_selector("#graph-canvas")
        top = self.page.locator("#graph-canvas").bounding_box()["y"]
        self.assertLessEqual(top, 230)
        self.page.fill("#graph-search", personal.SHARED_REFERENCE)
        self.page.wait_for_selector(f"#graph-inspector h2:has-text('{personal.SHARED_REFERENCE}')")
        told = self.page.inner_text("#graph-inspector")
        self.assertIn("Joins 3 of your sources", told)
        for title in ("itinerary", "Packing note", "Meeting point"):
            self.assertIn(title, told)
        self.nothing_of_theirs()
        self.shot("24-sample-map")
        self.page.click("#graph-inspector .graph-evidence a >> nth=0")
        self.page.wait_for_selector("dialog[open] #passage")
        self.assertIn(personal.SHARED_REFERENCE, self.page.inner_text("dialog #passage"))
        self.page.keyboard.press("Escape")
        self.page.wait_for_selector("dialog[open]", state="hidden")
        # 3:00
        self.page.click(".application-menu >> text=Library")
        self.page.click("text=Add note or file")
        self.page.wait_for_selector("dialog[open] textarea[name=text]")
        self.page.fill("dialog input[name=title]", "Call with Haru")
        self.page.fill("dialog textarea[name=text]", "Haru will carry a yellow umbrella.")
        self.page.press("dialog textarea[name=text]", "Control+Enter")
        self.page.wait_for_selector("tr:has-text('Call with Haru')")
        self.shot("25-sample-library")
        self.page.click(".application-menu >> text=Home")
        self.ask("What will Haru carry?")
        self.assertIn("yellow umbrella", self.page.inner_text(".chat-assistant"))
        # 4:15
        self.page.click(".application-menu >> text=Home")
        self.page.click(".home-lists a:has-text('What should I bring')")
        self.page.wait_for_selector(".chat-assistant")
        self.page.click(".application-menu >> text=Home")
        self.assertEqual(self.page.locator(".demo-steps .is-done").count(), 6)
        self.nothing_of_theirs()
        self.shot("26-sample-done")
        self.page.click("text=Restart sample")
        self.page.wait_for_selector("dialog[open] >> text=Restart the sample?")
        self.assertIn("not touched", self.page.inner_text("dialog"))
        self.shot("27-restart")
        self.page.click("dialog >> text=Cancel")
        self.page.wait_for_selector("dialog[open]", state="hidden")
        self.assertEqual(ChatConversation.objects.filter(application__personal_kind="sample")
                         .count(), 2)
        self.page.click("text=Restart sample")
        self.page.click("dialog button:has-text('Restart the sample')")
        self.page.wait_for_selector(".notice-success")
        self.assertEqual(self.page.locator("#continue-heading ~ a").count(), 0)
        self.nothing_of_theirs()
        self.page.click("#demo-exit")
        self.page.wait_for_selector(".home-ask")
        self.assertIn(SENTINEL, self.page.content())
        self.assertEqual(
            list(KnowledgeEntry.objects.filter(application=self.app).values()), self.before
        )
        self.assertNoScriptErrors()

    def test_back_after_exit_and_after_entering_shows_the_right_side(self):
        self.open("application", self.app.pk)
        self.page.click(".workspace-picker > summary")
        self.page.click("text=Open the sample workspace")
        self.page.wait_for_selector(".demo-badge")
        self.page.go_back()
        # What was theirs is asked for again, and is not there.
        self.page.wait_for_load_state("networkidle")
        self.assertNotIn(SENTINEL, self.page.content())
        self.script_errors.clear()
        self.home()
        self.page.wait_for_selector(".demo-badge")
        self.page.click("#demo-exit")
        self.page.wait_for_selector(".home-ask")
        self.assertEqual(self.page.locator(".demo-badge").count(), 0)

    def test_escape_finds_the_way_out_and_focus_mode_keeps_it(self):
        self.client.force_login(self.owner)
        self.home()
        self.page.click(".workspace-picker > summary")
        self.page.click("text=Open the sample workspace")
        self.page.wait_for_selector("#demo-exit")
        self.page.keyboard.press("Escape")
        self.assertEqual(self.page.evaluate("document.activeElement.id"), "demo-exit")
        self.page.click("#focus-toggle")
        self.page.wait_for_selector(":root.focus-mode")
        self.nothing_of_theirs()
        bar = self.page.locator(".topbar").bounding_box()
        self.assertEqual(bar["y"], 0)
        heading = self.page.locator("main h1").bounding_box()
        self.assertGreaterEqual(heading["y"], bar["height"])
        self.shot("28-sample-focus")
        self.page.keyboard.press("Escape")
        self.page.wait_for_selector(":root:not(.focus-mode)")
        # Their own choice of focus mode is not the demonstration's.
        self.page.click("#focus-toggle")
        self.page.click("#demo-exit")
        self.page.wait_for_selector(".home-ask")
        self.assertEqual(self.page.locator(":root.focus-mode").count(), 0)

    def test_the_walk_needs_no_script_to_be_private(self):
        context = self.browser.new_context(java_script_enabled=False, viewport=LAPTOP)
        self.addCleanup(context.close)
        context.add_cookies(self.context.cookies())
        page = context.new_page()
        page.goto(f"{self.live_server_url}{reverse('application', args=[self.app.pk])}")
        page.click(".workspace-picker > summary")
        page.click("text=Open the sample workspace")
        page.click(".application-menu >> text=Map")
        self.assertIn(personal.SHARED_REFERENCE, page.inner_text("#map-list"))
        self.assertNotIn(SENTINEL, page.content())
        page.click("text=Restart sample")
        page.click("button:has-text('Restart the sample')")
        page.click("#demo-exit")
        self.assertIn(SENTINEL, page.content())


class EveryDesktopSizeTests(PersonalBrowserCase):
    """The same pages at five sizes, with names as long as the form allows."""

    maxDiff = None

    def test_every_personal_page_fits_is_named_and_is_readable(self):
        app = self.own(
            ("Coordination meeting about the Household_insurance_renewal_" + "x" * 40,
             "# Cover\n\n## Renewal date\n\nPolicy HOME-12 renews on 3 March."),
            ("Policy letter", "# Letter\n\nHOME-12 covers the shed."),
            ("Boiler", "# Boiler\n\nThe pressure should read 1.4 bar."),
        )
        Application.objects.filter(pk=app.pk).update(
            name="Household Coordination and Family Administration Workspace for the Whole Street"
        )
        Document.objects.create(
            application=app, uploaded_by=self.owner, name="scan of the lease.pdf", size=9,
            sha256="0" * 64, status="failed", origin="upload",
            conversion_error="This PDF has no text layer. Export it with text, or add a note.",
        )
        from platform_core.graphs import rebuild

        rebuild(app.pk)
        self.open("application", app.pk)
        self.ask("What pressure should the boiler read?")
        conversation = self.page.url.partition("?")[2]
        entry = KnowledgeEntry.objects.filter(application=app, title="Boiler").get()
        screens = [
            ("home", "application", [app.pk], ""),
            ("library", "documents", [app.pk], ""),
            ("library-every-column", "documents", [app.pk], "?columns=all"),
            ("chat", "chat", [app.pk], f"?{conversation}"),
            ("chat-new", "chat", [app.pk], "?new=1"),
            ("map", "graph", [app.pk], ""),
            ("read", "source-read", [app.pk, entry.pk], "?line=3"),
            ("add", "source-add", [app.pk], ""),
            ("overview", "overview", [], ""),
            ("script", "demo-script", [], ""),
        ]
        problems = []
        for size, (width, height) in SIZES.items():
            self.page.set_viewport_size({"width": width, "height": height})
            for name, route, args, query in screens:
                self.open(route, *args, query=query)
                self.page.wait_for_load_state("networkidle")
                where = f"{self.browser_name}/{size}/{name}"
                over = self.page.evaluate(GEOMETRY)
                if over["overflow"] > 1:
                    problems.append(f"{where}: {over['overflow']}px too wide, {over['widest']}")
                for check, words in ((UNNAMED, "no name for"), (CONTRAST, "contrast"),
                                     (CLIPPED, "cut off"), (BROKEN_WORDS, ""),
                                     (OUT_OF_SIGHT, "out of sight")):
                    problems += [f"{where}: {words} {text}" for text in self.page.evaluate(check)]
                if name == "map" and width >= 1100:
                    top = self.page.locator("#graph-canvas").bounding_box()["y"]
                    if top > 230:
                        problems.append(f"{where}: the map starts at {top:.0f}px")
                if name == "library" and height >= 768:
                    whole = self.page.locator("tbody tr").evaluate_all(
                        "(rows) => rows.filter((r) => r.getBoundingClientRect().bottom"
                        " <= innerHeight).length"
                    )
                    if whole < 3:
                        problems.append(f"{where}: {whole} rows in view")
                if evidence_folder():
                    shots = Path(evidence_folder(), "personal-sizes", self.browser_name)
                    shots.mkdir(parents=True, exist_ok=True)
                    self.page.screenshot(path=str(shots / f"{name}-{width}x{height}.png"))
                # Nor only in Segoe UI: Verdana is as wide as Linux's own font.
                self.page.evaluate(SET_FONT, "Verdana, 'DejaVu Sans', sans-serif")
                over = self.page.evaluate(GEOMETRY)
                if over["overflow"] > 1:
                    problems.append(
                        f"{where}, wide font: {over['overflow']}px too wide, {over['widest']}"
                    )
                for check in (CLIPPED, BROKEN_WORDS, OUT_OF_SIGHT):
                    problems += [f"{where}, wide font: {t}" for t in self.page.evaluate(check)]
        if evidence_folder():
            Path(evidence_folder(), f"personal-sizes-{self.browser_name}.json").write_text(
                json.dumps(problems, indent=1), encoding="utf-8"
            )
        self.assertEqual(sorted(set(problems)), [])
        self.assertNoScriptErrors()


#: What the focused control shows for it, and whether it can be seen.
FOCUS_RING = """() => {
  const el = document.activeElement;
  if (!el || el === document.body) return null;
  const style = getComputedStyle(el), box = el.getBoundingClientRect();
  return {
    name: `${el.tagName}.${el.className}#${el.id} ${(el.innerText || '').trim().slice(0, 24)}`,
    ring: (style.outlineStyle !== 'none' && parseFloat(style.outlineWidth) >= 2)
      || style.boxShadow !== 'none',
    seen: box.width > 2 && box.bottom > 0 && box.top < innerHeight
      && box.right > 0 && box.left < innerWidth,
  };
}"""
#: Anything that still moves for somebody who asked for nothing to.
MOVING = """() => document.getAnimations()
  .filter((a) => a.playState === 'running'
    && a.effect.getComputedTiming().duration * a.effect.getComputedTiming().iterations > 200)
  .map((a) => `${a.effect.target.tagName}.${a.effect.target.className}`)"""


#: Every letter that much larger, as a reader's own text size makes it.
BIGGER = """(by) => {
  const all = [...document.querySelectorAll('body *')].filter((el) => el.style?.setProperty);
  const sizes = all.map((el) => parseFloat(getComputedStyle(el).fontSize));
  all.forEach((el, n) => el.style.setProperty('font-size', `${sizes[n] * by}px`, 'important'));
}"""


class EverythingOnTests(PersonalBrowserCase):
    """A workspace of one's own with code, tickets and incidents added to it (P03)."""

    def test_the_tools_are_added_found_under_more_and_their_work_is_on_home(self):
        app = self.own(("Boiler", "# Boiler\n\nThe pressure should read 1.4 bar."))
        self.open("application", app.pk)
        self.page.click(".rail-more > summary")
        self.page.click(".rail-more a:has-text('Add code, tickets or incidents')")
        self.page.wait_for_selector("main h1:has-text('Features')")
        ApplicationFeature.objects.filter(application=app).update(enabled=True)
        FactoryRun.objects.create(
            application=app, requested_by=self.owner, ticket_external_id="HOME-12",
            ticket_title="Export the boiler readings", status="failed", number=1,
            finished_at=timezone.now(),
        )
        self.open("application", app.pk)
        waiting = self.page.wait_for_selector(".home-waiting")
        self.assertIn("HOME-12", waiting.inner_text())
        self.assertLess(waiting.bounding_box()["y"], 400)
        self.page.click(".rail-more > summary")
        tools = self.page.locator(".rail-more nav").first.inner_text()
        for tool in ("Setup checklist", "Code Repos", "Code Factory", "ServiceOps"):
            self.assertIn(tool, tools)
        self.assertNotIn("Add code", tools)
        for check in (CLIPPED, BROKEN_WORDS, OUT_OF_SIGHT, CONTRAST, UNNAMED):
            self.assertEqual(self.page.evaluate(check), [])
        self.shot("30-everything-on")
        self.page.click(".rail-more a:has-text('Setup checklist')")
        self.page.wait_for_selector(".onboard-stages")
        self.assertIn("required steps", self.page.inner_text("main"))
        self.shot("31-setup-checklist")
        self.page.click(".rail-more a:has-text('ServiceOps')")
        self.page.wait_for_selector("main h1:has-text('Incident triage')")
        self.page.click("text=Show the full workspace")
        self.page.wait_for_selector(".application-menu a:has-text('Code Factory')")
        self.shot("32-full-workspace")
        self.assertNoScriptErrors()


class ComfortTests(PersonalBrowserCase):
    """Keyboard focus, less motion and bigger letters (V02)."""

    def setUp(self):
        super().setUp()
        self.app = self.own(("Boiler", "# Boiler\n\nThe pressure should read 1.4 bar."))
        self.screens = ("application", "documents", "chat", "graph")

    def test_every_stop_of_the_tab_key_can_be_seen(self):
        for screen in self.screens:
            self.open(screen, self.app.pk)
            self.page.wait_for_load_state("networkidle")
            stops = []
            for _ in range(24):
                self.page.keyboard.press("Tab")
                stop = self.page.evaluate(FOCUS_RING)
                if stop is None:
                    break
                stops.append(stop)
            self.assertGreater(len(stops), 8, screen)
            lost = [stop["name"] for stop in stops if not (stop["ring"] and stop["seen"])]
            self.assertEqual(lost, [], screen)

    def test_nothing_moves_for_somebody_who_asked_for_less(self):
        KnowledgeGraph.objects.update_or_create(
            application=self.app, defaults={
                "status": "building", "stage": "Reading sources", "started_at": timezone.now(),
            },
        )
        self.open("graph", self.app.pk)
        self.page.wait_for_selector(".map-progress")
        self.assertTrue(self.page.evaluate(MOVING), "nothing to hold still")
        self.page.emulate_media(reduced_motion="reduce")
        for screen in self.screens:
            self.open(screen, self.app.pk)
            self.page.wait_for_selector("main")
            self.assertEqual(self.page.evaluate(MOVING), [], screen)

    def test_bigger_and_wider_letters_still_fit(self):
        problems = []
        for width, height in ((1366, 768), (1093, 614), (1024, 576)):
            self.page.set_viewport_size({"width": width, "height": height})
            for screen in self.screens:
                self.open(screen, self.app.pk)
                self.page.evaluate(SET_FONT, "Verdana, 'DejaVu Sans', sans-serif")
                self.page.evaluate(BIGGER, 1.2)
                where = f"{width}/{screen}"
                over = self.page.evaluate(GEOMETRY)
                if over["overflow"] > 1:
                    problems.append(f"{where}: {over['overflow']}px too wide, {over['widest']}")
                for check in (CLIPPED, BROKEN_WORDS, OUT_OF_SIGHT):
                    problems += [f"{where}: {said}" for said in self.page.evaluate(check)]
        self.assertEqual(problems, [])


#: Each time column of the Library: its heading, then what every cell says, the
#: instant it stands for and what hovering adds.
TIME_CELLS = r"""() => [...document.querySelectorAll('.sources-table th')].flatMap((th) => {
  if (!/^(Added|Last updated)/.test(th.innerText.trim())) return [];
  const at = [...th.parentElement.children].indexOf(th);
  return [...document.querySelectorAll('.sources-table tbody tr')].map((row) => {
    const time = row.children[at].querySelector('time');
    return {
      heading: th.innerText.trim().split('\n')[0], row: row.querySelector('strong').innerText,
      shown: row.children[at].innerText.trim(), at: time && time.getAttribute('datetime'),
      hover: time && time.title,
    };
  });
})"""


class LibraryTimeTests(PersonalBrowserCase):
    """A column headed UTC holds UTC, whoever reads it and wherever they are (V03)."""

    maxDiff = None

    #: A quarter to midnight in London's winter: already tomorrow in Kolkata.
    LATE = datetime(2026, 12, 20, 23, 45, tzinfo=UTC)

    def setUp(self):
        super().setUp()
        self.app = self.own(("Late note", "Written before midnight."), ("Old note", "Earlier."))
        entries = KnowledgeEntry.objects.filter(application=self.app)
        entries.filter(title="Late note").update(created_at=self.LATE)
        entries.filter(title="Old note").update(created_at=self.LATE - timedelta(hours=20))
        # A file sent before either note and read after both.
        self.file = Document.objects.create(
            application=self.app, uploaded_by=self.owner, name="lease.md", size=9,
            sha256="0" * 64, status="converting", origin="upload",
        )
        Document.objects.filter(pk=self.file.pk).update(
            created_at=self.LATE - timedelta(hours=30)
        )

    def read(self):
        """What the worker leaves when it has read the file."""
        entry = add_knowledge(self.owner, self.app.pk, "lease.md", "The lease ends in May.")
        KnowledgeEntry.objects.filter(pk=entry.pk).update(
            created_at=self.LATE + timedelta(minutes=10), document=self.file
        )
        Document.objects.filter(pk=self.file.pk).update(status="ready")

    def reader(self, zone, script=True):
        context = self.browser.new_context(
            viewport=LAPTOP, timezone_id=zone, java_script_enabled=script
        )
        self.addCleanup(context.close)
        context.add_cookies(self.context.cookies())
        self.page = context.new_page()
        self.page.set_default_timeout(15000)

    def wrong(self, where):
        """Every cell that does not show, in UTC, the instant it stands for."""
        cells = self.page.evaluate(TIME_CELLS)
        self.assertGreaterEqual(len(cells), 3, where)
        found = []
        for cell in cells:
            self.assertRegex(cell["heading"], r"\(UTC\)$")
            if not cell["at"]:
                found.append(f"{where}: {cell['row']} names no instant, only {cell['shown']}")
                continue
            instant = datetime.fromisoformat(cell["at"]).astimezone(UTC)
            if cell["shown"] != instant.strftime("%b %d, %H:%M"):
                found.append(f"{where}: {cell['row']} at {instant:%H:%M} UTC reads {cell['shown']}")
            if cell["hover"] != instant.strftime("%b %d, %Y %H:%M UTC"):
                found.append(f"{where}: {cell['row']} hover reads {cell['hover']}")
        return found

    def rows(self):
        return self.page.locator(".sources-table tbody strong:visible").all_inner_texts()

    def test_the_time_under_a_utc_heading_is_utc_in_every_time_zone(self):
        self.read()
        found = []
        for zone in ("Asia/Kolkata", "America/New_York", "UTC"):
            for script in (True, False):
                self.reader(zone, script)
                for columns in ("brief", "all"):
                    self.open("documents", self.app.pk, query=f"?columns={columns}")
                    self.page.wait_for_load_state("networkidle")
                    where = f"{zone}, {columns}, {'script' if script else 'no script'}"
                    found += self.wrong(where)
                    if script and columns == "brief":
                        self.shot(f"V03-library-{zone.replace('/', '-')}")
        self.assertEqual(found, [])

    def test_it_is_utc_at_every_desktop_size(self):
        self.read()
        self.reader("Asia/Kolkata")
        found = []
        for name, (width, height) in SIZES.items():
            self.page.set_viewport_size({"width": width, "height": height})
            self.open("documents", self.app.pk)
            self.page.wait_for_load_state("networkidle")
            self.shot(f"V03-library-{width}x{height}")
            found += self.wrong(name)
        self.assertEqual(found, [])

    def test_the_order_is_the_order_of_the_instants(self):
        self.read()
        self.reader("Asia/Kolkata")
        self.open("documents", self.app.pk)
        newest = ["lease.md", "Late note", "Old note"]
        self.assertEqual(self.rows(), newest)
        self.page.click(".sources-table th a:has-text('Last updated')")
        self.page.wait_for_url("**dir=asc**")
        self.assertEqual(self.rows(), newest[::-1])
        self.assertEqual(self.wrong("oldest first"), [])

    def test_a_row_replaced_while_it_is_read_still_says_utc(self):
        self.reader("Asia/Kolkata")
        self.open("documents", self.app.pk)
        self.assertEqual(self.wrong("being read"), [])
        self.read()
        self.page.wait_for_selector(
            "tr:has-text('lease.md') .source-state:has-text('Ready to search')"
        )
        cells = {cell["row"]: cell for cell in self.page.evaluate(TIME_CELLS)}
        self.assertEqual(cells["lease.md"]["shown"], "Dec 20, 23:55")
        self.assertEqual(self.wrong("read"), [])

    def test_a_time_shown_locally_keeps_its_zone_on_hover(self):
        """Elsewhere a time that says UTC itself is turned into the reader's own."""
        self.reader("Asia/Kolkata")
        self.open("documents", self.app.pk)
        hovers = self.page.evaluate(
            """(at) => {
              const made = ['Dec 20, 23:45 UTC', 'Dec 20'].map((words) => {
                const time = document.createElement('time');
                time.dateTime = at;
                time.dataset.local = '';
                time.textContent = words;
                document.querySelector('main').append(time);
                return time;
              });
              const titled = made[1].cloneNode(true);
              titled.title = 'Dec 20, 2026 23:45 UTC';
              document.querySelector('main').append(titled);
              localTimes(document);
              return [...made, titled].map((time) => [time.textContent, time.title]);
            }""",
            self.LATE.isoformat(),
        )
        for shown, _ in hovers:
            # Edge writes the day first on a machine set to do so.
            self.assertRegex(shown, "Dec 21|21 Dec")
        self.assertEqual(
            [hover for _, hover in hovers],
            ["Dec 20, 23:45 UTC", "Dec 20 UTC", "Dec 20, 2026 23:45 UTC"],
        )


#: Words in the rail that end outside what holds them: each line of each label
#: against every box that cuts it off, the rail's own padding left clear.
OUTSIDE_RAIL = r"""() => {
  const rail = document.querySelector('.sidebar'), found = [];
  const walker = document.createTreeWalker(rail, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const words = walker.currentNode.textContent.trim(), holder = walker.currentNode.parentElement;
    if (!words || !holder.checkVisibility({ visibilityProperty: true })) continue;
    const above = [];
    for (let el = holder; el; el = el.parentElement) above.push(el);
    // Kept for a screen reader alone, on purpose.
    if (above.some((el) => getComputedStyle(el).clipPath !== 'none')) continue;
    const range = document.createRange();
    range.selectNodeContents(walker.currentNode);
    for (const line of range.getClientRects()) {
      for (const el of above) {
        const style = getComputedStyle(el);
        if (style.overflowX === 'visible' && el !== rail) continue;
        const pad = el === rail ? [style.paddingLeft, style.paddingRight].map(parseFloat) : [0, 0];
        const left = el.getBoundingClientRect().left + el.clientLeft;
        const past = Math.max(line.right - (left + el.clientWidth - pad[1]),
          left + pad[0] - line.left);
        if (past > 1) found.push(`"${words}" ${Math.round(past)}px past ${el.className}`);
      }
    }
  }
  if (rail.scrollWidth > rail.clientWidth + 1) {
    found.push(`the rail is ${rail.scrollWidth}px wide inside ${rail.clientWidth}px`);
  }
  return [...new Set(found)];
}"""
#: Whether the focused link is in the rail whole, and its name.
WHOLE_IN_RAIL = r"""() => {
  const link = document.activeElement;
  const rail = link.closest('.rail-more') && link.closest('.sidebar');
  if (!rail) return null;
  const box = link.getBoundingClientRect(), within = rail.getBoundingClientRect();
  return {
    name: link.innerText.trim(),
    whole: box.left >= within.left && box.right <= within.right + 0.5
      && box.top >= within.top - 0.5 && box.bottom <= Math.min(within.bottom, innerHeight) + 0.5,
  };
}"""
ADD_TOOLS = "Add code, tickets or incidents"


class OpenMenuTests(PersonalBrowserCase):
    """More, opened, in a workspace as it starts: engineering and operations off (V01)."""

    maxDiff = None

    def setUp(self):
        super().setUp()
        self.app = self.own(("Boiler", "# Boiler\n\nThe pressure should read 1.4 bar."))

    def opened(self, route, size):
        self.page.set_viewport_size({"width": size[0], "height": size[1]})
        self.open(route, self.app.pk)
        if not self.page.locator(".rail-more[open]").count():
            self.page.click(".rail-more > summary")
        self.page.wait_for_selector(".rail-more[open] .rail-full")

    def test_every_label_of_the_open_menu_is_inside_it(self):
        found = []
        for name, size in SIZES.items():
            for route in ("ai-settings", "application"):
                self.opened(route, size)
                where = f"{name}/{route}"
                link = self.page.locator(f".rail-more a:has-text('{ADD_TOOLS}')")
                link.scroll_into_view_if_needed()
                self.shot(f"V01-{route}-{size[0]}x{size[1]}")
                found += [f"{where}: {said}" for said in self.page.evaluate(OUTSIDE_RAIL)]
                # Wider letters, as Linux draws them, then larger ones.
                self.page.evaluate(SET_FONT, "Verdana, 'DejaVu Sans', sans-serif")
                found += [f"{where}, wide: {said}" for said in self.page.evaluate(OUTSIDE_RAIL)]
                self.page.evaluate(BIGGER, 1.2)
                found += [f"{where}, larger: {said}" for said in self.page.evaluate(OUTSIDE_RAIL)]
        self.assertEqual(found, [])
        self.assertNoScriptErrors()

    def test_the_keyboard_and_the_mouse_reach_every_item_whole(self):
        for size in SIZES.values():
            self.opened("ai-settings", size)
            self.page.focus(".rail-more > summary")
            reached = []
            for _ in range(40):
                self.page.keyboard.press("Tab")
                stop = self.page.evaluate(WHOLE_IN_RAIL)
                if stop is None:
                    break
                self.assertTrue(stop["whole"], f"{size}: {stop['name']}")
                self.assertTrue(self.page.evaluate(FOCUS_RING)["ring"], stop["name"])
                reached.append(stop["name"])
            self.assertIn(ADD_TOOLS, reached)
            self.assertEqual(reached[-1], "Show the full workspace")
            # The name is the whole of it, however many lines it takes.
            link = self.page.get_by_role("link", name=ADD_TOOLS, exact=True)
            link.focus()
            self.page.keyboard.press("Enter")
            self.page.wait_for_selector("main h1:has-text('Features')")
            self.opened("application", size)
            self.page.get_by_role("link", name=ADD_TOOLS, exact=True).click()
            self.page.wait_for_selector("main h1:has-text('Features')")
            self.page.keyboard.press("Control+k")
            self.page.wait_for_selector("#switcher-q:focus")
        self.assertNoScriptErrors()

    def test_the_icon_rail_and_focus_mode_are_as_they_were(self):
        """Wrapping is for the open rail: an icon's row must not grow with its name."""
        self.opened("ai-settings", (1093, 614))
        self.page.click("#sidebar-toggle")
        self.page.wait_for_selector("html.sidebar-collapsed")
        for state in ("collapsed", "focus"):
            if state == "focus":
                self.page.click("#focus-toggle")
                self.page.wait_for_selector("html.focus-mode")
            self.shot(f"V01-{state}-1093x614")
            heights = self.page.locator(".rail-more a:visible").evaluate_all(
                "(links) => links.map((a) => Math.round(a.getBoundingClientRect().height))"
            )
            self.assertGreater(len(heights), 4, state)
            self.assertEqual(set(heights), {34}, state)


class Edge:
    browser_name = "edge"
    channel = "msedge"


class EdgeEverythingOnTests(Edge, EverythingOnTests):
    pass


class EdgeComfortTests(Edge, ComfortTests):
    pass


class EdgeFirstNoteTests(Edge, FirstNoteTests):
    pass


class EdgeFileTests(Edge, FileTests):
    pass


class EdgeSampleTourTests(Edge, SampleTourTests):
    pass


class EdgeEveryDesktopSizeTests(Edge, EveryDesktopSizeTests):
    pass


class EdgeLibraryTimeTests(Edge, LibraryTimeTests):
    pass


class EdgeOpenMenuTests(Edge, OpenMenuTests):
    pass
