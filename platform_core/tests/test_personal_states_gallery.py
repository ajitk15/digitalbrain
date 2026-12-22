"""States the seventeen standard screens do not show, before and after, over the same data.

`test_personal_gallery` photographs pages as somebody first meets them. This one
photographs them in use: the workspace list open, a library with files in every state,
an answer made of several passages, a map of four dots and of forty, the sample half way
through. It runs unchanged in a checkout from before this work and in this one, so two
pictures of one name are a pair. A state only one side has is named in `NEW`.

Same switches as `test_personal_gallery`: `REVALIDATION_EVIDENCE`, `PAIR_SIDE` and
`GALLERY_BROWSER`.
"""

from datetime import UTC, datetime, timedelta

from django.utils import timezone

from platform_core import personal
from platform_core.graphs import rebuild
from platform_core.models import Document, KnowledgeEntry, KnowledgeSource
from platform_core.workbench import add_knowledge

from .test_personal_gallery import LAPTOP, SCALED, WIDE, PersonalGalleryTests

SMALL = (1024, 576)
#: Pictures of something the earlier release has no counterpart for.
NEW = {"23-library-needs-attention", "24-library-row-menu", "38-no-answer-found"}
#: Twenty sources as a person really has them: names used twice, a name too long for its
#: column, two places they came from, a scan with no words in it, a kind of file nothing
#: here reads, and one still waiting.
LONG_FILE = "Scan of the signed lease for the workshop on Canal Street with all appendices 2026.pdf"


def mixed_library(app, owner):
    origin = KnowledgeSource.objects.create(
        application=app, name="Shared drive: receipts", provider="folder", added_by=owner,
    )

    def file(name, status, *, text="", source=None, error="", days=0, origin_kind="upload"):
        document = Document.objects.create(
            application=app, uploaded_by=owner, name=name, size=18_000 + days, sha256="0" * 64,
            status=status, origin=origin_kind, conversion_error=error, source=source,
        )
        at = timezone.now() - timedelta(days=days)
        Document.objects.filter(pk=document.pk).update(created_at=at)
        if text:
            entry = add_knowledge(owner, app.pk, name, text, document=document)
            KnowledgeEntry.objects.filter(pk=entry.pk).update(created_at=at)
        return document

    for number in range(8):
        add_knowledge(owner, app.pk, f"Workshop note {number + 1}", f"Bench {number}: ash and oak.")
    add_knowledge(owner, app.pk, "Invoice", "Invoice 114 for oak boards, 240 pounds.")
    file("invoice.md", "ready", text="Invoice 98 for glue and dowels.", days=40)
    file("invoice.md", "ready", text="Invoice 121 for the bandsaw blade.", days=3, source=origin,
         origin_kind="folder")
    file("lease.md", "ready", text="The lease ends in March 2027.", days=12)
    file("tool list.md", "ready", text="Bandsaw, plane, two chisels.", days=9)
    file(LONG_FILE, "failed", days=1,
         error="This PDF has no text layer. Export it with text, or add a note.")
    file("floor plan.dwg", "failed", days=2, error="No reader for this kind of file.")
    file("timber quote.pdf", "converting")
    file("delivery dates.docx", "queued")
    for number in range(3):
        file(f"receipt {number + 1}.md", "ready", text=f"Receipt {number}: screws.",
             days=5 + number)
    return origin


class PersonalStatesGalleryTests(PersonalGalleryTests):
    # The standard screens are the parent's, photographed by its own run.
    test_one_person_from_sign_in_to_coming_back = None
    test_long_names_on_a_scaled_laptop = None
    test_the_map_and_the_incident_queue = None

    def picker(self):
        self.page.click(".workspace-picker > summary")
        self.page.wait_for_selector("#switcher-results:not([hidden])")

    def show(self, selector):
        self.page.locator(selector).first.scroll_into_view_if_needed()

    def test_home_and_where_things_are(self):
        app = self.own()
        add_knowledge(self.owner, app.pk, "Boiler",
                      "# Boiler\n\nThe pressure should read 1.4 bar.\n\nServiced by Orla in May.")
        add_knowledge(self.owner, app.pk, "Garden plan", "# Garden\n\nGarlic goes in bed three.")
        add_knowledge(self.owner, app.pk, "Lease", "# Lease\n\nThe lease ends in March 2027.")
        self.at(WIDE, "application", app.pk)
        self.shot("18-home-with-sources")
        self.at(SMALL, "application", app.pk)
        self.shot("19-home-smallest")
        self.at(LAPTOP, "application", app.pk)
        self.picker()
        self.shot("20-workspaces-open")
        self.at(LAPTOP, "application", app.pk)
        self.page.click(".rail-more > summary")
        self.shot("21-more-open")
        self.keep("states-home")

    def test_a_library_with_files_in_every_state(self):
        app = self.own()
        mixed_library(app, self.owner)
        self.at(WIDE, "documents", app.pk)
        self.shot("22-library-every-state")
        self.at(WIDE, "documents", app.pk, query="?state=attention")
        self.shot("23-library-needs-attention")
        self.at(WIDE, "documents", app.pk, query="?q=invoice")
        menu = self.page.locator("tbody .row-menu > summary")
        if menu.count():
            menu.first.click()
        self.shot("24-library-row-menu")
        self.at(LAPTOP, "documents", app.pk, query="?q=invoice")
        self.shot("25-library-search")
        KnowledgeEntry.objects.filter(application=app, title="Workshop note 1").update(
            created_at=datetime(2026, 12, 31, 23, 45, tzinfo=UTC)
        )
        self.at(LAPTOP, "documents", app.pk, query="?q=Workshop")
        self.shot("26-library-times")
        self.keep("states-library")

    def test_the_sample_part_way_through(self):
        personal.create(self.owner, personal.SAMPLE)
        self.at(LAPTOP)
        self.page.evaluate(
            "() => [...document.querySelectorAll('form[action*=\"sample\"]')][0].submit()"
        )
        self.page.wait_for_selector(".demo-badge")
        self.page.wait_for_load_state("networkidle")
        self.shot("27-sample-home")
        self.page.click(f".home-starters >> text={personal.CHECK_QUESTION}")
        self.page.wait_for_selector(".chat-assistant .source-chip")
        self.page.wait_for_load_state("networkidle")
        self.shot("28-sample-answer")
        self.page.locator(".chat-assistant .source-chip").first.click()
        self.page.wait_for_selector("dialog[open] #passage")
        self.shot("29-sample-evidence")
        self.page.keyboard.press("Escape")
        self.page.wait_for_selector("dialog[open]", state="hidden")
        self.page.set_viewport_size({"width": WIDE[0], "height": WIDE[1]})
        self.page.click(".application-menu >> text=Map")
        self.page.wait_for_selector("#graph-canvas[data-state='settled']")
        self.shot("30-sample-map")
        self.page.fill("#graph-search", personal.SHARED_REFERENCE)
        self.page.wait_for_selector(f"#graph-inspector h2:has-text('{personal.SHARED_REFERENCE}')")
        self.page.wait_for_selector("#graph-canvas[data-state='settled']")
        self.shot("31-sample-map-chosen")
        self.page.click(".application-menu >> text=Home")
        self.page.wait_for_selector(".demo-steps")
        self.shot("32-sample-half-way")
        self.page.locator(".demo-steps").screenshot(
            path=str(self.folder / "32b-steps-only.png")
        )
        self.page.click("text=Restart sample")
        self.page.wait_for_selector("dialog[open]")
        self.shot("33-sample-restart")
        self.keep("states-sample")

    def test_a_map_of_forty(self):
        app = self.own()
        for number in range(40):
            refs = f"BR-{number % 9 + 1:02d} and NFR-{number % 5 + 1:02d}"
            add_knowledge(
                self.owner, app.pk, f"Design record {number + 1}: retention of shared records",
                f"# Design record {number + 1}\n\nThis rests on {refs}.\n",
            )
        rebuild(app.pk)
        self.at(WIDE, "graph", app.pk)
        self.page.wait_for_selector("#graph-canvas[data-state='settled']")
        self.shot("34-map-of-forty")
        self.page.fill("#graph-search", "BR-03")
        self.page.wait_for_selector("#graph-inspector h2:has-text('BR-03')")
        self.page.wait_for_selector("#graph-canvas[data-state='settled']")
        self.shot("35-map-of-forty-chosen")
        self.keep("states-map")

    def test_answers_that_are_long_or_empty(self):
        app = self.own()
        for number, room in enumerate(("Hall", "Kitchen", "Loft", "Study", "Cellar")):
            add_knowledge(
                self.owner, app.pk, f"{room} survey",
                f"# {room} survey\n\n" + "\n\n".join(
                    f"The {room.lower()} radiator valve {n} was replaced in {2015 + number + n}. "
                    "It is a half-inch lockshield valve and it turns clockwise to close."
                    for n in range(4)
                ),
            )
        self.at(LAPTOP, "chat", app.pk, query="?new=1")
        self.page.fill("#id_question", "When was the radiator valve replaced?")
        self.page.click("button:has-text('Send')")
        self.page.wait_for_selector(".chat-assistant")
        self.page.wait_for_load_state("networkidle")
        self.shot("36-answer-from-five")
        self.at(SCALED, "chat", app.pk)
        self.shot("37-answer-scaled-laptop")
        self.at(LAPTOP, "chat", app.pk, query="?new=1")
        self.page.fill("#id_question", "Zeppelin mooring fees")
        self.page.click("button:has-text('Send')")
        self.page.wait_for_selector(".chat-assistant")
        self.page.wait_for_load_state("networkidle")
        self.shot("38-no-answer-found")
        self.keep("states-answers")

    def test_before_the_authenticator(self):
        session = self.context.cookies()
        self.assertTrue(session)
        # The first page only: it holds no seed, no picture of one and no codes.
        self.at(LAPTOP, "authenticator")
        self.assertEqual(self.page.locator("main img, main svg.qr").count(), 0)
        self.shot("39-before-the-authenticator")
        self.keep("states-authenticator")
