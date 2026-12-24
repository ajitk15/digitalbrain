"""What the personal desktop promises on each screen, held one area at a time (U02-U08).

Rules first, with no browser: what the Library, the workspace menu and an answer say.
Then the same screens in Chrome and Edge, measured as they are drawn: where the first
action sits, the sizes words and buttons have, the names painted on the Map.

Synthetic data only, and no model.
"""

import re
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.urls import reverse
from django.utils import timezone

from platform_core.graphs import rebuild
from platform_core.models import (
    Application,
    ApplicationGrant,
    ChatConversation,
    ChatMessage,
    Document,
    KnowledgeEntry,
    KnowledgeSource,
    LaneHeartbeat,
    Organization,
    OrganizationMember,
    Portfolio,
    Product,
)
from platform_core.workbench import add_knowledge

from .test_browser_desktop import (
    CLIPPED,
    CONTRAST,
    GEOMETRY,
    OUT_OF_SIGHT,
    SET_FONT,
    SIZES,
    UNNAMED,
)
from .test_browser_personal import FOCUSED, Edge, PersonalBrowserCase
from .test_personal import PersonalCase

SENTINEL = "Heron-Quill-77"


def somebody_elses(user, name, organization="Northfield", role="viewer"):
    """An application of an organization `user` joined, with a grant to it."""
    org, _ = Organization.objects.get_or_create(name=organization)
    OrganizationMember.objects.get_or_create(organization=org, user=user)
    portfolio, _ = Portfolio.objects.get_or_create(organization=org, name="Care")
    product, _ = Product.objects.get_or_create(portfolio=portfolio, name="Path")
    app = Application.objects.create(product=product, name=name)
    ApplicationGrant.objects.create(application=app, user=user, role=role)
    return app


# --- The Library ---------------------------------------------------------------------------


class LibraryCase(PersonalCase):
    def setUp(self):
        super().setUp()
        self.app = self.own()
        now = timezone.now()
        LaneHeartbeat.objects.create(lane="intake", owner="test", started_at=now, beat_at=now)

    def file(self, name, status="ready", text=None, days=0, owner=None, **fields):
        document = Document.objects.create(
            application=self.app, uploaded_by=owner or self.user, name=name, size=900,
            sha256="0" * 64, status=status, origin="upload", **fields,
        )
        at = timezone.now() - timedelta(days=days)
        Document.objects.filter(pk=document.pk).update(created_at=at)
        if text is not None:
            entry = add_knowledge(self.user, self.app.pk, name, text)
            KnowledgeEntry.objects.filter(pk=entry.pk).update(created_at=at, document=document)
        return document

    def library(self, **query):
        return self.page("documents", self.app.pk, **query)

    def titles(self, page):
        return [row["title"] for row in page.context["page"]]

    def counts(self, page):
        return {item["key"]: item["count"] for item in page.context["standings"]}


class LibraryFilterTests(LibraryCase):
    def setUp(self):
        super().setUp()
        add_knowledge(self.user, self.app.pk, "Garden plan", "Garlic in bed three.")
        add_knowledge(self.user, self.app.pk, "Boiler", "Serviced in May.")
        self.file("garden map.pdf", "failed", conversion_error="No text layer.")
        self.file("garden list.md", "queued")

    def test_each_button_says_how_many_it_shows_and_shows_them(self):
        page = self.library()
        self.assertEqual(
            self.counts(page), {"": 4, "ready": 2, "processing": 1, "attention": 1}
        )
        for key, said in self.counts(page).items():
            with self.subTest(state=key):
                shown = self.library(state=key) if key else page
                self.assertEqual(shown.context["page"].paginator.count, said)
        self.assertEqual(self.titles(self.library(state="attention")), ["garden map.pdf"])

    def test_a_search_a_standing_and_an_order_are_kept_together(self):
        page = self.library(q="garden", sort="source", dir="asc")
        self.assertEqual(
            self.counts(page), {"": 3, "ready": 1, "processing": 1, "attention": 1}
        )
        for item in page.context["standings"]:
            asked = parse_qs(item["query"])
            self.assertEqual(asked["q"], ["garden"], item)
            self.assertEqual((asked["sort"], asked["dir"]), (["source"], ["asc"]), item)
        # The box keeps the standing, and the way to every column keeps both.
        narrowed = self.library(q="garden", state="attention")
        self.assertContains(narrowed, '<input type="hidden" name="state" value="attention">')
        kept = parse_qs(narrowed.context["columns_query"])
        self.assertEqual((kept["q"], kept["state"]), (["garden"], ["attention"]))
        self.assertContains(narrowed, "under <strong>Needs attention</strong>")

    def test_words_that_are_not_a_standing_or_an_origin_narrow_nothing(self):
        for wrong in ({"state": "everything"}, {"state": "<b>"}, {"origin": "x"},
                      {"origin": str(uuid.uuid4())}):
            with self.subTest(**wrong):
                page = self.library(**wrong)
                self.assertEqual(page.context["page"].paginator.count, 4)
        other = somebody_elses(self.user, "CarePath", role="owner")
        theirs = KnowledgeSource.objects.create(
            application=other, added_by=self.user, name=f"{SENTINEL} share", provider="folder",
            url="folder://share",
        )
        page = self.library(origin=str(theirs.pk))
        self.assertEqual(page.context["page"].paginator.count, 4)
        self.assertNotContains(page, SENTINEL)

    def test_a_source_this_person_may_not_open_is_in_no_list_and_no_count(self):
        hidden = add_knowledge(self.user, self.app.pk, f"{SENTINEL} garden", "Secret beds.")
        KnowledgeEntry.objects.filter(pk=hidden.pk).update(
            access_principals=["somebody-else"], access_checked_at=timezone.now()
        )
        for query in ({}, {"q": "garden"}, {"state": "ready"}, {"columns": "all"}):
            page = self.library(**query)
            self.assertNotContains(page, SENTINEL)
        self.assertEqual(self.counts(self.library())["ready"], 2)
        self.assertEqual(self.counts(self.library(q="garden"))[""], 3)

    def test_every_column_is_one_press_away_and_keeps_every_source(self):
        page = self.library(columns="all")
        self.assertEqual(page.context["page"].paginator.count, 4)
        for heading in ("Document type", "File type", "Content", "Graph usage", "Added (UTC)"):
            self.assertContains(page, heading)
        self.assertContains(page, "Show fewer columns")


class LibraryRowTests(LibraryCase):
    def test_sources_with_one_name_say_what_is_different(self):
        self.file("invoice.md", text="Oak.", days=3)
        self.file("invoice.md", text="Pine.", days=40)
        self.file("lease.md", text="Ends in May.")
        rows = {str(row["document"].pk): row for row in self.library().context["page"]}
        apart = [row["apart"] for row in rows.values() if row["title"] == "invoice.md"]
        self.assertEqual(len(set(apart)), 2)
        for words in apart:
            self.assertRegex(words, r"^added \w{3} \d\d, \d\d:\d\d UTC$")
        self.assertEqual(
            [row["apart"] for row in rows.values() if row["title"] == "lease.md"], [""]
        )
        # Added in the same minute, only the id is left to tell them by.
        Document.objects.filter(name="invoice.md").update(created_at=timezone.now())
        again = [row["apart"] for row in self.library(q="invoice").context["page"]]
        self.assertEqual(len(set(again)), 2)
        self.assertTrue(all(words.startswith("id ") for words in again), again)

    def test_a_file_that_could_not_be_read_says_why_and_what_to_do(self):
        self.file("scan.pdf", "failed", conversion_error="This PDF has no text layer.")
        self.file("plan.dwg", "failed", conversion_error="No reader.")
        page = self.library(state="attention")
        self.assertContains(page, "This PDF has no text layer.")
        self.assertContains(page, "Retry, or paste its words into a note.")
        self.assertContains(page, 'aria-label="Retry converting scan.pdf"', count=1)
        self.assertContains(page, "Paste its words into a note to search them.")
        self.assertContains(page, 'aria-label="Write a note for plan.dwg"')

    def test_removing_says_which_conversations_rest_on_it_first(self):
        entry = add_knowledge(self.user, self.app.pk, "Boiler", "The pressure should read 1.4 bar.")
        address = reverse("source-remove", args=[self.app.pk, entry.pk])
        self.assertNotContains(self.client.get(address), "of your conversations")
        for _ in range(2):
            self.client.post(
                reverse("chat", args=[self.app.pk]),
                {"mode": "search", "question": "What pressure should the boiler read?",
                 "submission": str(uuid.uuid4())},
            )
        asked = self.client.get(address)
        self.assertContains(asked, "2 of your conversations")
        self.assertTrue(KnowledgeEntry.objects.get(pk=entry.pk).active)

    def test_a_reader_is_offered_nothing_they_may_not_do(self):
        add_knowledge(self.user, self.app.pk, "Boiler", "Serviced in May.")
        self.file("scan.pdf", "failed", conversion_error="No text layer.")
        ben = self.another()
        OrganizationMember.objects.create(
            organization=self.app.product.portfolio.organization, user=ben
        )
        ApplicationGrant.objects.create(application=self.app, user=ben, role="viewer")
        self.client.force_login(ben)
        page = self.library()
        for offered in ("Remove Boiler", "Delete scan.pdf", "Retry converting", "Write a note"):
            self.assertNotContains(page, offered)
        self.assertContains(page, "Ask")
        entry = KnowledgeEntry.objects.get(title="Boiler")
        self.assertIn(
            self.page("source-remove", self.app.pk, entry.pk).status_code, (403, 404)
        )

    def test_what_was_searched_is_found_in_the_source_and_gone_back_to(self):
        entry = add_knowledge(
            self.user, self.app.pk, "Boiler", "# Boiler\n\nBought in 2019.\n\nServiced by Orla.\n"
        )
        read = reverse("source-read", args=[self.app.pk, entry.pk])
        self.assertContains(self.library(q="orla"), f'href="{read}?q=orla"')
        page = self.client.get(read, {"q": "orla"})
        self.assertContains(page, "<mark>Serviced by Orla.</mark>")
        self.assertContains(page, f'href="{reverse("documents", args=[self.app.pk])}?q=orla"')
        # Words that are not in it mark nothing and say nothing.
        self.assertNotContains(self.client.get(read, {"q": "zinc"}), "<mark>")
        odd = self.client.get(read, {"q": "<script>alert(1)</script>"})
        self.assertNotContains(odd, "<script>alert(1)")

    def test_the_four_searches_have_four_names(self):
        add_knowledge(self.user, self.app.pk, "Boiler", "Serviced in May.")
        home = self.page("application", self.app.pk)
        self.assertContains(home, "Find a passage</button>")
        library = self.library(q="boiler")
        self.assertContains(library, ">Find files</button>")
        self.assertContains(library, "Find a passage about “boiler”")
        self.assertContains(self.page("chat", self.app.pk), ">Send</button>")
        # One way to filter the Library on the Library, not two that look alike.
        self.assertNotContains(library, 'id="find-content-q"')
        self.assertContains(home, 'id="find-content-q"', count=1)
        with patch("platform_core.views.chat_ai_enabled", return_value=True):
            self.assertContains(self.page("application", self.app.pk), "Open draft")
            self.assertContains(self.library(q="boiler"), "Open draft about “boiler”")


# --- The workspace menu ----------------------------------------------------------------------


class WorkspaceNameTests(PersonalCase):
    def test_two_of_one_name_say_where_each_is(self):
        self.own()
        for organization in ("Northfield", "Southfield"):
            somebody_elses(self.user, "Billing", organization)
        page = self.page("applications", q="Billing")
        places = re.findall(r'data-place="([^"]*)"', page.content.decode())
        self.assertEqual(len(places), 2)
        self.assertEqual(len(set(places)), 2)
        self.assertTrue(any("Northfield" in place for place in places), places)

    def test_ones_own_is_said_to_be_and_names_no_company_levels(self):
        app = self.own()
        page = self.page("applications")
        self.assertContains(page, 'data-place="Your own"')
        self.assertNotContains(page, f'data-place="{app.product.portfolio.organization.name}')

    def test_what_may_not_be_opened_is_not_found_by_name(self):
        self.own()
        ben = self.another()
        somebody_elses(ben, f"{SENTINEL} workspace")
        page = self.page("applications", q=SENTINEL)
        self.assertNotIn(f"{SENTINEL} workspace", page.content.decode())


# --- An answer -------------------------------------------------------------------------------


class AnswerTests(PersonalCase):
    def setUp(self):
        super().setUp()
        self.app = self.own()

    def ask(self, question, **fields):
        return self.client.post(
            reverse("chat", args=[self.app.pk]),
            {"mode": "search", "question": question, "submission": str(uuid.uuid4()), **fields},
            follow=True,
        )

    def test_passages_are_drawn_in_the_order_they_were_answered_in(self):
        for number, words in enumerate(("bronze", "iron", "copper")):
            add_knowledge(
                self.user, self.app.pk, f"Valve note {number}",
                f"# Valve note {number}\n\nThe radiator valve is {words}.\n\nBled in May.",
            )
        page = self.ask("What is the radiator valve made of?")
        answer = ChatMessage.objects.get(role="assistant")
        drawn = next(m for m in page.context["message_page"] if m.pk == answer.pk)
        self.assertEqual(
            [passage["chip"]["title"] for passage in drawn.passages],
            [citation["title"] for citation in answer.citations],
        )
        body = page.content.decode()
        at = [body.index(f">{c['title']}<") for c in answer.citations]
        self.assertEqual(at, sorted(at))
        # Every word answered is on the page, and the copy is the answer as stored.
        for word in ("bronze", "iron", "copper"):
            self.assertIn(word, body)
        self.assertEqual(body.count("data-plain="), 1)

    def test_two_notes_that_disagree_are_both_seen_before_anything_is_opened(self):
        add_knowledge(self.user, self.app.pk, "Old meeting", "We meet at the north gate at nine.")
        add_knowledge(self.user, self.app.pk, "New meeting", "We meet at the south gate at ten.")
        body = self.ask("Where do we meet, at which gate?").content.decode()
        closed = re.search(r"<details class=\"passage\"><summary>(.*?)</summary>", body, re.S)
        self.assertIsNotNone(closed)
        shown = body[body.index("passage is-first"):body.index("<details class=\"passage\"")]
        self.assertEqual(
            {"north" in shown or "north" in closed[1], "south" in shown or "south" in closed[1]},
            {True},
        )

    def test_how_it_answers_is_said_once(self):
        add_knowledge(self.user, self.app.pk, "Boiler", "Serviced in May.")
        body = self.ask("When was the boiler serviced?").content.decode()
        conversation = body[body.index('id="chat-messages"'):]
        self.assertNotIn('class="message-mode"', conversation)
        self.assertEqual(body.count('<span class="answer-kind">Source excerpts</span>'), 1)

    def test_nothing_found_offers_the_library_and_a_note(self):
        add_knowledge(self.user, self.app.pk, "Boiler", "Serviced in May.")
        page = self.ask("zirconium")
        self.assertContains(page, "Nothing in your notes and files matches that.")
        self.assertContains(page, "See what is in the Library")
        self.assertContains(page, "Add a note about it")
        ApplicationGrant.objects.filter(application=self.app).update(role="viewer")
        self.assertNotContains(self.ask("zirconium again"), "Add a note about it")

    def test_a_provider_that_failed_leaves_a_way_to_find_it_anyway(self):
        add_knowledge(self.user, self.app.pk, "Boiler", "Serviced in May.")
        conversation = ChatConversation.objects.create(
            application=self.app, user=self.user, title="Boiler", mode="ai"
        )
        shared = {"application": self.app, "user": self.user, "conversation": conversation}
        ChatMessage.objects.create(
            role="user", body="When was the boiler serviced?", mode="ai", sequence=1, **shared
        )
        failed = ChatMessage.objects.create(
            role="assistant", body="", mode="ai", status="failed", sequence=2,
            error="The AI provider could not be reached.", **shared,
        )
        page = self.page("chat", self.app.pk, conversation=conversation.pk)
        self.assertContains(page, "The AI provider could not be reached.")
        self.assertContains(page, "Find a passage instead")
        self.assertContains(page, "No AI is used.")
        # The piece the browser swaps in says it too, and needs its own grant read.
        piece = self.page("chat-message", self.app.pk, failed.pk)
        self.assertContains(piece, "Find a passage instead")
        self.assertContains(piece, 'value="When was the boiler serviced?"')

        # Asked after the composer sent something: on the composer's own key, which that
        # send used, this opened the old conversation and searched nothing.
        body = page.content.decode()
        composer, passage = (
            re.search(r'name="submission" value="([^"]+)"', body[body.index(start):])[1]
            for start in ('id="chat-composer"', 'class="answer-next"')
        )
        self.assertNotEqual(composer, passage)
        chat = reverse("chat", args=[self.app.pk])
        self.client.post(chat, {"mode": "search", "question": "Boiler?", "submission": composer})
        self.client.post(chat, {
            "mode": "search", "question": "When was the boiler serviced?", "submission": passage,
        })
        found = ChatMessage.objects.filter(role="assistant", mode="search", status="complete")
        self.assertEqual(found.count(), 2)
        self.assertEqual(found.values("conversation").distinct().count(), 2)

    def test_a_source_removed_since_says_so_and_is_no_dead_link(self):
        entry = add_knowledge(self.user, self.app.pk, "Boiler", "Serviced in May.")
        self.ask("When was the boiler serviced?")
        self.client.post(reverse("source-remove", args=[self.app.pk, entry.pk]))
        answer = ChatMessage.objects.get(role="assistant")
        page = self.page("chat", self.app.pk, conversation=answer.conversation_id)
        self.assertContains(page, "Ask again for an answer from what stands now")
        self.assertNotContains(page, reverse("source-read", args=[self.app.pk, entry.pk]))

    def test_access_that_ended_hides_the_whole_answer(self):
        entry = add_knowledge(self.user, self.app.pk, f"{SENTINEL}", f"{SENTINEL} is in May.")
        self.ask("When is it, in May?")
        KnowledgeEntry.objects.filter(pk=entry.pk).update(
            access_principals=["somebody-else"], access_checked_at=timezone.now()
        )
        answer = ChatMessage.objects.get(role="assistant")
        page = self.page("chat", self.app.pk, conversation=answer.conversation_id)
        self.assertNotContains(page, SENTINEL)
        self.assertContains(page, "cited a source you can no longer open")

    def test_a_title_with_marks_in_it_is_words(self):
        title = "Bills & “quotes” <b>2026</b>; it's 100% done?"
        add_knowledge(self.user, self.app.pk, title, "The gas bill is paid in March.")
        page = self.ask("When is the gas bill paid?")
        body = page.content.decode()
        self.assertNotIn("<b>2026</b>", body)
        self.assertIn("Bills &amp; “quotes” &lt;b&gt;2026&lt;/b&gt;", body)

    def test_the_full_workspace_draws_an_answer_as_it_did(self):
        add_knowledge(self.user, self.app.pk, "Boiler", "Serviced in May.")
        Application.objects.filter(pk=self.app.pk).update(simple_view=False)
        body = self.ask("When was the boiler serviced?").content.decode()
        self.assertIn('class="message-mode"', body)
        self.assertIn("message-sources", body)
        self.assertNotIn("passage is-first", body)


# --- As drawn --------------------------------------------------------------------------------

#: Each kind of words and control the scale names, with the size it has.
SCALE = r"""() => {
  const shown = (el) => el.checkVisibility({ visibilityProperty: true })
    && el.getBoundingClientRect().width > 2;
  const size = (el) => parseFloat(getComputedStyle(el).fontSize);
  const all = (where) => [...document.querySelectorAll(where)].filter(shown);
  const said = (el) => `${el.tagName}.${el.className} "${el.innerText.trim().slice(0, 30)}"`;
  return {
    h1: all('main h1:not(.sr-only)').map((el) => [size(el), said(el)]),
    h2: all('main h2:not(.sr-only)').map((el) => [size(el), said(el)]),
    buttons: all('main .button')
      .map((el) => [size(el), said(el), el.getBoundingClientRect().height]),
    reading: all('main .read-text p, .passage p, .first-run > p').map((el) => [size(el), said(el)]),
    least: all('main *').filter((el) => [...el.childNodes]
      .some((node) => node.nodeType === 3 && node.textContent.trim()))
      .map((el) => [size(el), said(el)]).sort((a, b) => a[0] - b[0])[0],
  };
}"""
#: The buttons drawn in the brand's colour, by what they say.
FILLED = """() => {
  const probe = document.createElement('i');
  probe.style.setProperty('background-color', 'var(--c-brand)');
  document.body.append(probe);
  const brand = getComputedStyle(probe).backgroundColor;
  probe.remove();
  return [...document.querySelectorAll('main .button')]
    .filter((el) => el.checkVisibility() && getComputedStyle(el).backgroundColor === brand)
    .map((el) => el.innerText.trim());
}"""
IN_VIEW = """(where) => {
  const el = document.querySelector(where);
  if (!el) return null;
  const box = el.getBoundingClientRect();
  return box.width > 0 && box.top >= 0 && box.bottom <= innerHeight
    && box.left >= 0 && box.right <= innerWidth;
}"""
#: Where everything pressable in the open menu is.
PLACES = """() => [...document.querySelectorAll('.workspace-picker a, .workspace-picker button, '
  + '.workspace-picker input')].filter((el) => !el.closest('#switcher-results'))
  .map((el) => { const box = el.getBoundingClientRect();
    return `${el.textContent.trim() || el.id} ${Math.round(box.x)},${Math.round(box.y)}`; })"""


class ScreenTests(PersonalBrowserCase):
    """What somebody sees first, and the sizes it is drawn at (U02, U03, U04)."""

    def at(self, size):
        width, height = size if isinstance(size, tuple) else SIZES[size]
        self.page.set_viewport_size({"width": width, "height": height})

    def ready(self, route, *args, query=""):
        self.open(route, *args, query=query)
        self.page.wait_for_load_state("networkidle")

    def in_view(self, *wheres):
        for where in wheres:
            self.assertTrue(self.page.evaluate(IN_VIEW, where), f"{self.page.url}: {where}")

    def test_the_first_thing_to_do_is_on_the_screen_at_every_size(self):
        for width, height in SIZES.values():
            self.at((width, height))
            self.home()
            # Both ways in together, and nothing to scroll for either.
            self.in_view(".first-run-start button")
        app = self.own()
        for width, height in SIZES.values():
            self.at((width, height))
            self.ready("application", app.pk)
            heading = self.page.inner_text("main h1").split(",")[0].strip()
            self.assertEqual(heading, "Write your first note")
            self.in_view("main h1", "input[name=title]", ".first-note textarea")
            if height >= 720:
                self.in_view(".first-note .button", ".first-steps")
        add_knowledge(self.owner, app.pk, "Boiler", "The pressure should read 1.4 bar.")
        self.at((1280, 720))
        self.ready("application", app.pk)
        self.ask("What pressure should the boiler read?")
        for width, height in SIZES.values():
            self.at((width, height))
            self.ready("application", app.pk)
            self.in_view("main h1", "#home-question", ".home-ask .button",
                         ".home-lists .row-list li a")
            if height >= 720:
                self.in_view(".home-lists section:nth-child(1) li a",
                             ".home-lists section:nth-child(2) li a")

    def test_one_button_is_filled_on_each_screen(self):
        app = self.own(("Boiler", "The pressure should read 1.4 bar."))
        for route in ("application", "documents", "chat"):
            self.ready(route, app.pk)
            filled = self.page.evaluate(FILLED)
            self.assertEqual(len(filled), 1, f"{route}: {filled}")

    def test_the_same_words_and_buttons_are_the_same_size_everywhere(self):
        app = self.own(("Boiler", "# Boiler\n\nThe pressure should read 1.4 bar.\n\nSee HOME-12."),
                       ("Policy", "# Policy\n\nHOME-12 renews in March."))
        rebuild(app.pk)
        entry = KnowledgeEntry.objects.get(title="Boiler")
        self.ready("application", app.pk)
        self.ask("What pressure should the boiler read?")
        conversation = self.page.url.partition("?")[2]
        wrong = []
        for route, args, query in (
            ("application", [app.pk], ""), ("documents", [app.pk], ""),
            ("chat", [app.pk], f"?{conversation}"), ("graph", [app.pk], ""),
            ("source-read", [app.pk, entry.pk], "?q=pressure"), ("authenticator", [], ""),
        ):
            self.ready(route, *args, query=query)
            found = self.page.evaluate(SCALE)
            wrong += [f"{route}: h1 {size} {said}" for size, said in found["h1"]
                      if not 24 <= size <= 28 and route != "chat"]
            wrong += [f"{route}: h2 {size} {said}" for size, said in found["h2"]
                      if not 15 <= size <= 20]
            wrong += [f"{route}: button {size}, {tall} tall {said}"
                      for size, said, tall in found["buttons"]
                      if size < 14 or not 30 <= tall <= 44.5]
            wrong += [f"{route}: reading {size} {said}" for size, said in found["reading"]
                      if not 15 <= size <= 16]
            if found["least"][0] < 13:
                wrong.append(f"{route}: smallest words {found['least']}")
        self.assertEqual(wrong, [])

    def test_a_control_shows_focus_work_success_and_failure(self):
        self.home()
        start = self.page.locator(".first-run-start button").first
        before = start.bounding_box()
        start.focus()
        ring = start.evaluate("(el) => parseFloat(getComputedStyle(el).outlineWidth)")
        self.assertGreaterEqual(ring, 2)
        self.shot("40-focus")
        # An empty reply leaves the page as it is, so the moment in between can be looked at.
        sent = []

        def nothing(route):
            sent.append(route.request.url)
            route.fulfill(status=204)

        self.page.route(f"**{reverse('workspace-create')}", nothing)
        start.click()
        self.page.wait_for_selector("form[aria-busy=true] button:has-text('Making your workspace')")
        busy = start.bounding_box()
        self.assertEqual((busy["y"], busy["height"]), (before["y"], before["height"]))
        # Pressed again while it works, it sends nothing more.
        start.click()
        self.page.wait_for_timeout(200)
        self.assertEqual(len(sent), 1)
        self.assertEqual(self.page.evaluate(CONTRAST), [])
        self.shot("40-working")
        self.page.unroute_all()
        self.home()
        start.click()
        self.page.wait_for_selector(".first-note")
        self.page.fill("input[name=title]", "Boiler")
        self.page.fill("textarea[name=text]", "The pressure should read 1.4 bar.")
        self.page.click("text=Save note")
        self.page.wait_for_selector(".notice-success")
        self.assertEqual(self.page.evaluate(CONTRAST), [])
        self.shot("40-saved")
        app = Application.objects.get(personal_to=self.owner)
        Document.objects.create(
            application=app, uploaded_by=self.owner, name="scan of the lease.pdf", size=9,
            sha256="0" * 64, status="failed", origin="upload",
            conversion_error="This PDF has no text layer.",
        )
        self.ready("documents", app.pk)
        failed = self.page.locator(".source-state", has_text="Could not be read")
        # Told by its words and its mark's shape, not by a colour alone.
        self.assertIn("This PDF has no text layer.", failed.inner_text())
        self.assertEqual(self.page.evaluate(CONTRAST), [])
        self.shot("40-failed")

    def test_the_way_in_says_what_this_is_for(self):
        for width, height in ((1920, 1080), (1366, 768), (1093, 614), (1024, 576)):
            with self.subTest(size=(width, height)):
                context = self.browser.new_context(viewport={"width": width, "height": height})
                self.addCleanup(context.close)
                page = context.new_page()
                page.goto(f"{self.live_server_url}{reverse('login')}")
                uses = page.locator(".login-uses strong").all_inner_texts()
                self.assertEqual(uses, ["Find answers", "Plan code changes", "Resolve incidents"])
                # The whole story is read without scrolling, first line to last.
                self.assertGreaterEqual(page.locator(".login-story h1").bounding_box()["y"], 0)
                last = page.locator(".login-story > small").bounding_box()
                self.assertLessEqual(last["y"] + last["height"], height)
                self.assertEqual(page.evaluate("document.activeElement.name"), "username")
                for check in (CONTRAST, UNNAMED, CLIPPED):
                    self.assertEqual(page.evaluate(check), [])

    def test_the_way_in_is_chosen_with_the_keyboard(self):
        self.home()
        self.page.locator(".first-run-start button").focus()
        self.page.keyboard.press("Enter")
        self.page.wait_for_selector(".first-note")
        self.assertNoScriptErrors()


class PickerTests(PersonalBrowserCase):
    """Going from one workspace to another, by name and by keyboard (U05)."""

    def results(self, words=""):
        return self.page.locator(f"#switcher-results a:has-text('{words}')")

    def test_the_keyboard_finds_one_and_opens_it(self):
        app = self.own(("Boiler", "Serviced in May."))
        there = somebody_elses(self.owner, "Allotment")
        self.open("application", app.pk)
        self.page.wait_for_load_state("networkidle")
        self.page.keyboard.press("Control+k")
        self.page.wait_for_selector("#switcher-results:not([hidden]) a")
        self.assertEqual(self.page.evaluate(FOCUSED), "switcher-q")
        here = self.results("My workspace")
        self.assertIn("is-here", here.get_attribute("class"))
        self.assertIn("Open now", here.inner_text())
        # Escape shuts it and gives the keyboard back to its button.
        self.page.keyboard.press("Escape")
        self.page.wait_for_selector(".workspace-picker:not([open])", state="attached")
        self.page.keyboard.press("Control+k")
        self.page.keyboard.type("allot")
        self.page.wait_for_selector("#switcher-results a:has-text('Allotment')")
        self.results("My workspace").wait_for(state="detached")
        self.page.keyboard.press("ArrowDown")
        self.page.keyboard.press("Enter")
        self.page.wait_for_url(f"**{reverse('application', args=[there.pk])}**")
        self.assertNoScriptErrors()

    def test_nothing_moves_under_the_pointer_as_the_names_arrive(self):
        app = self.own(("Boiler", "Serviced in May."))
        for number in range(500):
            somebody_elses(self.owner, f"Team {number:03}")
        for size in ((1366, 768), (1093, 614), (1024, 576)):
            self.page.set_viewport_size({"width": size[0], "height": size[1]})
            self.open("application", app.pk)
            self.page.wait_for_load_state("networkidle")
            self.page.click(".workspace-picker > summary")
            before = self.page.evaluate(PLACES)
            self.page.wait_for_selector("#switcher-results:not([hidden]) a")
            self.assertEqual(self.page.evaluate(PLACES), before, size)
            self.page.keyboard.type("Team 499")
            self.page.wait_for_selector("#switcher-results a:has-text('Team 499')")
            self.assertEqual(self.page.evaluate(PLACES), before, size)
            self.assertLessEqual(self.page.evaluate(GEOMETRY)["overflow"], 1)
            for check in (CLIPPED, OUT_OF_SIGHT, UNNAMED, CONTRAST):
                self.assertEqual(self.page.evaluate(check), [], size)
            panel = self.page.locator(".workspace-picker .nav-popover").bounding_box()
            self.assertLessEqual(panel["y"] + panel["height"], size[1])

    def test_each_place_is_one_press_from_every_other(self):
        app = self.own(("Boiler", "Serviced in May."))
        self.open("application", app.pk)
        for name, route in (("Library", "documents"), ("Conversations", "chat"), ("Map", "graph"),
                            ("Home", "application")):
            self.page.click(f".application-menu a:has-text('{name}')")
            self.page.wait_for_url(f"**{reverse(route, args=[app.pk])}**")
            current = self.page.locator(".application-menu a[aria-current]").all_inner_texts()
            self.assertEqual([words.strip() for words in current], [name])

    def test_back_and_closing_a_source_keep_what_was_searched(self):
        app = self.own(*[(f"Note {n} about the garden", f"Bed {n}.") for n in range(4)])
        self.open("documents", app.pk)
        self.page.fill("#document-search", "garden")
        self.page.press("#document-search", "Enter")
        self.page.wait_for_url("**q=garden**")
        self.page.click(".standings a:has-text('Ready')")
        self.page.wait_for_url("**state=ready**")
        asked = parse_qs(urlsplit(self.page.url).query)
        self.assertEqual((asked["q"], asked["state"]), (["garden"], ["ready"]))
        self.assertEqual(self.page.input_value("#document-search"), "garden")
        self.page.click(".application-menu a:has-text('Home')")
        self.page.wait_for_selector(".home-ask")
        self.page.go_back()
        self.page.wait_for_selector(".standings a[aria-current]:has-text('Ready')")
        self.assertEqual(self.page.input_value("#document-search"), "garden")
        self.page.click("text=Find a passage about")
        self.page.wait_for_selector(".chat-assistant")
        # What was looked for is asked, and is in no address on the way.
        self.assertIn("garden", self.page.inner_text(".chat-user"))
        self.assertNotIn("garden", self.page.url)


class LibraryScreenTests(PersonalBrowserCase):
    """The list, its menus and what it says aloud (U06)."""

    def files(self, app):
        for number in range(16):
            add_knowledge(self.owner, app.pk, f"Workshop note {number}", f"Shelf {number}.")
        made = {}
        for name, status in (("timber quote.pdf", "converting"), ("delivery dates.docx", "queued"),
                             ("scan of the lease.pdf", "failed"), ("floor plan.dwg", "failed")):
            made[name] = Document.objects.create(
                application=app, uploaded_by=self.owner, name=name, size=1800, sha256="0" * 64,
                status=status, origin="upload",
                conversion_error="No text layer." if status == "failed" else "",
            )
        return made

    def test_twenty_files_leave_at_least_three_whole_rows(self):
        app = self.own()
        self.files(app)
        # The four that need words of their own come first in the whole list.
        for (width, height), query, least in (
            ((1366, 768), "", 6), ((1280, 720), "", 5), ((1093, 614), "", 3),
            ((1093, 614), "?state=ready", 5), ((1024, 576), "?state=ready", 4),
        ):
            self.page.set_viewport_size({"width": width, "height": height})
            self.open("documents", app.pk, query=query)
            self.page.wait_for_load_state("networkidle")
            # Nor only in Segoe UI: Verdana is as wide as Linux's own font.
            for font in ("", "Verdana, 'DejaVu Sans', sans-serif"):
                self.page.evaluate(SET_FONT, font)
                whole = self.page.locator("tbody tr").evaluate_all(
                    "(rows) => rows.filter((r) => r.getBoundingClientRect().bottom <= innerHeight)"
                    ".length"
                )
                self.assertGreaterEqual(whole, least, f"{width}x{height} {query} {font}")

    def test_a_rows_menu_is_worked_by_the_keyboard_and_is_whole(self):
        app = self.own()
        self.files(app)
        for width, height in ((1366, 768), (1024, 576)):
            self.page.set_viewport_size({"width": width, "height": height})
            self.open("documents", app.pk)
            self.page.wait_for_load_state("networkidle")
            menus = self.page.locator("tbody .row-menu > summary")
            for at in (0, menus.count() - 1):
                menu = menus.nth(at)
                menu.scroll_into_view_if_needed()
                menu.focus()
                self.page.keyboard.press("Enter")
                panel = self.page.locator("tbody .row-menu[open] .row-menu-panel")
                panel.wait_for()
                box = panel.bounding_box()
                self.assertGreaterEqual(box["x"], 0)
                self.assertLessEqual(box["x"] + box["width"], width)
                self.assertLessEqual(self.page.evaluate(GEOMETRY)["overflow"], 1)
                self.page.keyboard.press("Tab")
                self.assertTrue(
                    self.page.evaluate("!!document.activeElement.closest('.row-menu-panel')")
                )
                for check in (CLIPPED, UNNAMED, CONTRAST):
                    self.assertEqual(self.page.evaluate(check), [])
                self.page.keyboard.press("Escape")
                panel.wait_for(state="hidden")
                self.assertTrue(menu.evaluate("(el) => el === document.activeElement"))
        self.assertNoScriptErrors()

    def test_a_file_read_meanwhile_moves_the_counts_and_is_said_once(self):
        app = self.own()
        made = self.files(app)
        self.page.add_init_script(
            """window.spoken = [];
            addEventListener('DOMContentLoaded', () => {
              const said = document.querySelector('[data-announce]');
              if (said) new MutationObserver(() => {
                if (said.textContent.trim()) window.spoken.push(said.textContent.trim());
              }).observe(said, { childList: true, characterData: true, subtree: true });
            });"""
        )
        self.open("documents", app.pk)
        self.page.wait_for_selector(".standings a:has-text('Being read 2')")
        # Looked at again and again with nothing new, and nothing is said.
        self.page.wait_for_timeout(4500)
        self.assertEqual(self.page.evaluate("window.spoken"), [])
        entry = add_knowledge(self.owner, app.pk, "timber quote.pdf", "Oak is dear.")
        KnowledgeEntry.objects.filter(pk=entry.pk).update(document=made["timber quote.pdf"])
        Document.objects.filter(pk=made["timber quote.pdf"].pk).update(status="ready")
        self.page.wait_for_selector(".standings a:has-text('Being read 1')")
        self.page.wait_for_timeout(2500)
        spoken = self.page.evaluate("window.spoken")
        self.assertEqual(len(spoken), 1, spoken)
        self.assertIn("1 being read", spoken[0])
        self.assertNoScriptErrors()

    def test_a_quarter_to_midnight_on_the_last_day_stays_there(self):
        """The instant the review used, in four time zones, with and without script."""
        at = datetime(2026, 12, 31, 23, 45, tzinfo=UTC)
        app = self.own(("Year end", "The last note."))
        KnowledgeEntry.objects.filter(application=app).update(created_at=at)
        wrong = []
        for zone in ("Asia/Kolkata", "America/Los_Angeles", "Pacific/Auckland", "UTC"):
            for script in (True, False):
                context = self.browser.new_context(
                    viewport={"width": 1366, "height": 768}, timezone_id=zone,
                    java_script_enabled=script,
                )
                context.add_cookies(self.context.cookies())
                page = context.new_page()
                for columns in ("brief", "all"):
                    page.goto(f"{self.live_server_url}{reverse('documents', args=[app.pk])}"
                              f"?columns={columns}")
                    page.wait_for_load_state("networkidle")
                    time = page.locator("tbody td.nowrap time").first
                    said = (time.inner_text(), time.get_attribute("title"))
                    if said != ("Dec 31, 23:45", "Dec 31, 2026 23:45 UTC"):
                        wrong.append((zone, script, columns, said))
                context.close()
        self.assertEqual(wrong, [])


#: Three notes about one booking, so an answer has one source and the Map one link.
BOOKING = "KYOTO-24"
TOUR = (
    ("Kyoto studio tour itinerary",
     f"# Kyoto studio tour itinerary\n\n## {BOOKING} Studio tour booking\n\n"
     "A half-day visit to three small workshops in Kyoto, for six people.\n\n"
     "- 09:30 Meet Haru at the north gate of the garden.\n"
     "- 11:30 Paper workshop, where each person makes two sheets.\n"),
    ("Packing note for the studio tour",
     f"# What to bring on the Kyoto studio tour\n\nFor booking {BOOKING}.\n\n"
     "Bring a sketchbook and a bottle of water. The dyeing studio has no photography, so "
     "a sketchbook is the only way to keep a pattern you like.\n"),
    ("Meeting point update",
     f"# Meeting point update\n\nChange to booking {BOOKING}.\n\n"
     "The north gate is closed for repairs. Meet Haru at the east gate at 09:15.\n"),
)
PACKING_QUESTION = "What should I bring on the Kyoto studio tour?"


class AnswerScreenTests(PersonalBrowserCase):
    """The passage and its source come first (U07)."""

    def test_the_first_passage_and_its_source_are_on_screen_at_1280(self):
        app = self.own(*TOUR)
        for width, height in ((1280, 720), (1366, 768), (1093, 614)):
            self.page.set_viewport_size({"width": width, "height": height})
            self.open("application", app.pk)
            self.page.wait_for_load_state("networkidle")
            self.ask(PACKING_QUESTION)
            marked = self.page.locator(".passage.is-first mark").first
            marked.wait_for()
            self.page.wait_for_load_state("networkidle")
            self.assertIn("sketchbook", marked.inner_text())
            bottom = self.page.locator(".chat-composer, #chat-form").first.bounding_box()["y"]
            for what in (marked, self.page.locator(".passage.is-first .source-open")):
                box = what.bounding_box()
                self.assertGreaterEqual(box["y"], 52, (width, height))
                self.assertLessEqual(box["y"] + box["height"], bottom, (width, height))
        self.page.locator(".passage.is-first .source-open").press("Enter")
        self.page.wait_for_selector("dialog[open] #passage mark")
        self.assertIn("sketchbook", self.page.inner_text("dialog #passage"))
        self.assertNoScriptErrors()

    def test_a_long_answer_keeps_the_place_and_the_words_not_sent(self):
        app = self.own(*[
            (f"Survey {n}", f"# Survey {n}\n\n" + "\n\n".join(
                f"The radiator valve in room {n}{line} was replaced in 20{10 + line}."
                for line in range(12)))
            for n in range(5)
        ])
        self.open("application", app.pk)
        self.ask("When was the radiator valve replaced?")
        others = self.page.locator(".chat-assistant details.passage")
        self.assertGreaterEqual(others.count(), 3)
        others.nth(2).locator("summary").click()
        self.page.fill("#id_question", "Half a question")
        link = others.nth(2).locator(".source-open")
        link.focus()
        self.page.wait_for_timeout(500)
        place = self.page.evaluate("document.querySelector('#chat-messages').scrollTop")
        self.assertGreater(place, 0)
        self.page.keyboard.press("Enter")
        self.page.wait_for_selector("dialog[open] #passage")
        self.page.keyboard.press("Escape")
        self.page.wait_for_selector("dialog[open]", state="hidden")
        self.assertTrue(link.evaluate("(el) => el === document.activeElement"))
        self.assertEqual(
            self.page.evaluate("document.querySelector('#chat-messages').scrollTop"), place
        )
        self.assertEqual(self.page.input_value("#id_question"), "Half a question")

    def test_renaming_and_deleting_are_in_a_menu_worked_by_the_keyboard(self):
        app = self.own(("Boiler", "Serviced in May."))
        self.open("application", app.pk)
        self.ask("When was the boiler serviced?")
        self.page.locator(".conversation-menu > summary").focus()
        self.page.keyboard.press("Enter")
        self.page.click(".conversation-menu >> text=Rename")
        box = self.page.locator("input[name=title]:visible")
        box.wait_for()
        box.fill("Boiler service")
        box.press("Enter")
        self.page.wait_for_selector(".conversation-title h2:has-text('Boiler service')")
        self.page.click(".conversation-menu > summary")
        self.assertTrue(self.page.locator(".conversation-menu >> text=Delete").is_visible())
        self.page.keyboard.press("Escape")
        self.page.wait_for_selector(".conversation-menu:not([open])", state="attached")
        self.assertEqual(ChatConversation.objects.count(), 1)
        self.assertNoScriptErrors()


#: What is wrong with the names on the Map, from the boxes they were painted in.
LABELS = r"""() => {
  const canvas = document.querySelector('#graph-canvas');
  const names = canvas.paintedLabels || [], wrong = [];
  const at = canvas.getBoundingClientRect();
  const over = (a, b) => a.x + 0.5 < b.x + b.w && b.x + 0.5 < a.x + a.w
    && a.y + 0.5 < b.y + b.h && b.y + 0.5 < a.y + a.h;
  const controls = [...canvas.parentElement.children]
    .filter((node) => node !== canvas && node.getClientRects().length)
    .map((node) => node.getBoundingClientRect()).filter((box) => box.width && box.height)
    .map((box) => ({ x: box.left - at.left, y: box.top - at.top, w: box.width, h: box.height }));
  names.forEach((name, n) => {
    if (name.size < (name.chosen ? 16 : 14)) wrong.push(`${name.text} at ${name.size}px`);
    if (name.x < 0 || name.y < 0 || name.x + name.w > at.width || name.y + name.h > at.height) {
      wrong.push(`${name.text} leaves the map`);
    }
    if (!name.chosen && controls.some((box) => over(name, box))) {
      wrong.push(`${name.text} is under a control`);
    }
    names.slice(n + 1).forEach((other) => {
      if (over(name, other)) wrong.push(`${name.text} on ${other.text}`);
    });
  });
  return {
    names: names.map(({ name, text, size, chosen }) => ({ name, text, size, chosen })), wrong,
  };
}"""


class MapScreenTests(PersonalBrowserCase):
    """Names that can be read, and the same sources in the picture and in the list (U08)."""

    def settled(self):
        self.page.wait_for_selector("#graph-canvas[data-nodes]")
        last = None
        for _ in range(40):
            self.page.wait_for_timeout(250)
            now = self.page.evaluate(LABELS)
            places = self.page.evaluate(
                "JSON.stringify((document.querySelector('#graph-canvas').paintedLabels || [])"
                ".map((l) => [l.id, Math.round(l.x), Math.round(l.y)]))"
            )
            if now["names"] and places == last:
                return now
            last = places
        self.fail("the map never came to rest")

    def tour(self):
        app = self.own(*TOUR)
        rebuild(app.pk)
        return app

    def dense(self):
        app = self.own(*[
            (f"Design record {n}: retention of shared records",
             f"# Design record {n}\n\nThis rests on BR-0{n % 7 + 1} and NFR-0{n % 5 + 1}.")
            for n in range(1, 41)
        ])
        rebuild(app.pk)
        return app

    def test_four_dots_have_their_whole_names_at_every_size_and_scaling(self):
        app = self.tour()
        titles = set(KnowledgeEntry.objects.filter(application=app, active=True)
                     .values_list("title", flat=True))
        for scale in (1, 1.25, 1.5):
            for width, height in SIZES.values():
                context = self.browser.new_context(
                    viewport={"width": width, "height": height}, device_scale_factor=scale
                )
                context.add_cookies(self.context.cookies())
                self.page = context.new_page()
                self.page.set_default_timeout(15000)
                self.open("graph", app.pk)
                drawn = self.settled()
                where = f"{width}x{height} at {scale}"
                self.assertEqual(drawn["wrong"], [], where)
                self.assertEqual(
                    {name["text"] for name in drawn["names"]},
                    titles | {BOOKING}, where,
                )
                context.close()

    def test_choosing_the_shared_booking_shows_its_three_passages(self):
        app = self.tour()
        self.open("graph", app.pk)
        self.settled()
        self.page.fill("#graph-search", BOOKING)
        self.page.wait_for_selector(f"#graph-inspector h2:has-text('{BOOKING}')")
        drawn = self.settled()
        chosen = [name for name in drawn["names"] if name["chosen"]]
        self.assertEqual([name["text"] for name in chosen], [BOOKING])
        self.assertGreaterEqual(chosen[0]["size"], 16)
        inspector = self.page.locator("#graph-inspector")
        self.assertEqual(inspector.locator("a").count(), 3)
        self.assertEqual(inspector.locator("blockquote, .graph-quote, q").count() >= 3
                         or inspector.inner_text().count(BOOKING) >= 4, True)
        # The list under "Show as a list" names the same three.
        listed = self.page.locator("#map-list").text_content()
        for title in inspector.locator("a").all_inner_texts():
            self.assertIn(title.strip(), listed)

    def test_a_crowded_map_shows_fewer_names_and_never_a_heap(self):
        app = self.dense()
        for width, height in SIZES.values():
            self.page.set_viewport_size({"width": width, "height": height})
            self.open("graph", app.pk)
            drawn = self.settled()
            self.assertEqual(drawn["wrong"], [], (width, height))
            texts = [name["text"] for name in drawn["names"]]
            self.assertEqual(len(texts), len(set(texts)), "two names cut to the same words")
            # What joins the sources is named before the sources are.
            self.assertGreaterEqual(sum(name.startswith(("BR-", "NFR-")) for name in texts), 8)
        self.page.set_viewport_size({"width": 1366, "height": 768})
        self.open("graph", app.pk)
        self.settled()
        self.page.fill("#graph-search", "Design record 17: retention of shared records")
        self.page.wait_for_selector("#graph-inspector h2:has-text('Design record 17')")
        drawn = self.settled()
        chosen = [name for name in drawn["names"] if name["chosen"]]
        self.assertEqual(chosen[0]["text"], "Design record 17: retention of shared records")
        self.assertEqual(drawn["wrong"], [])

    def test_a_long_name_is_whole_once_it_is_chosen(self):
        long = "Minutes of the residents' association meeting about the shared garden wall 2026"
        app = self.own((long, "# Minutes\n\nSee HOME-12."), ("Quote", "# Quote\n\nFor HOME-12."))
        rebuild(app.pk)
        for width, height in ((1366, 768), (1024, 576)):
            self.page.set_viewport_size({"width": width, "height": height})
            self.open("graph", app.pk)
            self.assertEqual(self.settled()["wrong"], [])
            self.page.fill("#graph-search", long)
            self.page.wait_for_selector("#graph-inspector h2:has-text('Minutes of')")
            chosen = [name for name in self.settled()["names"] if name["chosen"]]
            self.assertEqual(chosen[0]["text"], long)

    def test_a_source_closed_to_this_person_is_in_neither(self):
        app = self.own(("Policy", "# Policy\n\nHOME-12 renews."),
                       ("Letter", "# Letter\n\nHOME-12."),
                       (f"{SENTINEL} claim", "# Claim\n\nHOME-12 is claimed."))
        rebuild(app.pk)
        KnowledgeEntry.objects.filter(title__startswith=SENTINEL).update(
            access_principals=["somebody-else"], access_checked_at=timezone.now()
        )
        self.open("graph", app.pk)
        names = " ".join(name["name"] for name in self.settled()["names"])
        self.assertIn("Policy", names)
        self.assertNotIn(SENTINEL, names)
        self.assertNotIn(SENTINEL, self.page.content())

    def test_with_less_motion_it_is_still_and_named_at_once(self):
        app = self.tour()
        self.page.emulate_media(reduced_motion="reduce")
        self.open("graph", app.pk)
        drawn = self.settled()
        self.assertEqual(len(drawn["names"]), 4)
        self.assertEqual(drawn["wrong"], [])


class EdgeScreenTests(Edge, ScreenTests):
    """The same in Edge."""


class EdgePickerTests(Edge, PickerTests):
    """The same in Edge."""


class EdgeLibraryScreenTests(Edge, LibraryScreenTests):
    """The same in Edge."""


class EdgeAnswerScreenTests(Edge, AnswerScreenTests):
    """The same in Edge."""


class EdgeMapScreenTests(Edge, MapScreenTests):
    """The same in Edge."""
