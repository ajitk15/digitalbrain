"""Personal workspaces, the sample, and presenting it to other people."""

from datetime import timedelta
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import resolve, reverse
from django.utils import timezone

from platform_core import personal
from platform_core.chat_views import chat_starters
from platform_core.graphs import rebuild
from platform_core.models import (
    AIAdmission,
    AIBudget,
    AIConfiguration,
    AIUsage,
    Application,
    ApplicationFeature,
    ApplicationGrant,
    ApplicationShortcut,
    AuditEvent,
    ChatConversation,
    ChatMessage,
    Document,
    FactoryRun,
    GraphRevision,
    KnowledgeEntry,
    KnowledgeGraph,
    LaneHeartbeat,
    Organization,
    OrganizationMember,
    Portfolio,
    Product,
    User,
)
from platform_core.policy import applications_for
from platform_core.workbench import add_knowledge, retrieve

from .scratch import private_folder

SENTINEL = "Heron-Quill-77"


@override_settings(
    PERSONAL_WORKSPACES=True,
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class PersonalCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("ada", password="long-enough-words-1")
        self.user.is_platform_admin = True
        self.user.save()
        self.client.force_login(self.user)

    def another(self, name="ben", admin=False):
        user = User.objects.create_user(name, password="long-enough-words-2")
        if admin:
            user.is_platform_admin = True
            user.save()
        return user

    def own(self):
        return personal.create(self.user, personal.OWN)[0]

    def sample(self):
        return personal.create(self.user, personal.SAMPLE)[0]

    def page(self, name, *args, **query):
        return self.client.get(reverse(name, args=args), query)


class CreatingTests(PersonalCase):
    def test_signing_in_to_nothing_offers_two_ways_in(self):
        page = self.page("dashboard")
        self.assertContains(page, "Find answers in your own notes and files.")
        self.assertContains(page, "Create my workspace")
        self.assertContains(page, "Try the sample workspace")
        self.assertContains(page, "Already have a workspace?")
        self.assertContains(page, "Advanced setup")
        self.assertNotContains(page, "portfolio")

    def test_one_press_makes_the_levels_the_grant_and_opens_the_note_form(self):
        landed = self.client.post(reverse("workspace-create"), follow=True)
        app = Application.objects.get(personal_to=self.user, personal_kind="own")
        self.assertEqual(landed.redirect_chain[-1][0], reverse("application", args=[app.pk]))
        grant = ApplicationGrant.objects.get(application=app)
        self.assertEqual((grant.user, grant.role), (self.user, "owner"))
        organization = app.product.portfolio.organization
        self.assertTrue(
            OrganizationMember.objects.get(organization=organization, user=self.user).is_admin
        )
        self.assertContains(landed, "Write your first note")
        self.assertContains(landed, 'name="text"')
        # Where it is filed is made for them and never shown to them.
        for hidden in (organization.name, "Portfolio", "connector", "Publish"):
            self.assertNotContains(landed, f">{hidden}<")
        for action in ("organization.created", "application.created"):
            self.assertTrue(AuditEvent.objects.filter(action=action, actor=self.user).exists())

    def test_pressing_twice_makes_one(self):
        for _ in range(2):
            self.client.post(reverse("workspace-create"))
        self.assertEqual(Application.objects.filter(personal_to=self.user).count(), 1)
        self.assertEqual(Organization.objects.count(), 1)

    def test_a_failure_part_way_leaves_nothing(self):
        with patch("platform_core.personal.ApplicationGrant.objects.create",
                   side_effect=RuntimeError("stopped")):
            with self.assertRaises(RuntimeError):
                personal.create(self.user, personal.OWN)
        for model in (Organization, Portfolio, Product, Application, OrganizationMember):
            self.assertFalse(model.objects.exists(), model.__name__)

    def test_nobody_is_given_one_for_what_they_may_do(self):
        # An administrator, with one owner grant, in demonstration and development.
        organization = Organization.objects.create(name="Northfield")
        OrganizationMember.objects.create(organization=organization, user=self.user, is_admin=True)
        product = Product.objects.create(
            portfolio=Portfolio.objects.create(organization=organization, name="Care"), name="Path"
        )
        app = Application.objects.create(product=product, name="CarePath")
        ApplicationGrant.objects.create(application=app, user=self.user, role="owner")
        with override_settings(DEMONSTRATION=True, DEBUG=True):
            page = self.page("dashboard")
        self.assertContains(page, "<h1>Overview</h1>", html=True)
        self.assertNotContains(page, 'class="personal')
        app.refresh_from_db()
        self.assertFalse(app.simple_view)
        self.assertIsNone(app.personal_to)
        self.assertFalse(Application.objects.filter(personal_to=self.user).exists())

    def test_somebody_who_may_not_is_told_whom_to_ask(self):
        ben = self.another()
        self.client.force_login(ben)
        page = self.page("dashboard")
        self.assertNotContains(page, "Create my workspace")
        self.assertContains(page, "ben")
        self.assertContains(page, "administrator")
        self.assertEqual(self.client.post(reverse("workspace-create")).status_code, 403)
        self.assertEqual(self.client.post(reverse("sample-open")).status_code, 403)
        self.assertFalse(Application.objects.exists())

    @override_settings(PERSONAL_WORKSPACES=False)
    def test_a_deployment_that_does_not_offer_it_refuses_it(self):
        self.assertNotContains(self.page("dashboard"), "Create my workspace")
        self.assertEqual(self.client.post(reverse("workspace-create")).status_code, 403)

    def test_coming_back_lands_in_it_and_overview_still_shows_everything(self):
        app = self.own()
        self.client.logout()
        signed_in = self.client.post(
            reverse("login"), {"username": "ada", "password": "long-enough-words-1"}
        )
        self.assertEqual(signed_in.status_code, 302)
        # An administrator's password still stops at the authenticator screen until
        # one is added (`RequireAuthenticatorMiddleware`); this changes nothing there.
        self.assertRedirects(
            self.page("dashboard"), reverse("authenticator"), fetch_redirect_response=False
        )
        self.client = self.client_class()
        self.client.force_login(self.user)
        self.assertRedirects(
            self.page("dashboard"), reverse("application", args=[app.pk]),
            fetch_redirect_response=False,
        )
        self.assertContains(self.page("overview"), "<h1>Overview</h1>", html=True)

    def test_it_opens_nothing_else_and_to_nobody_else(self):
        theirs = personal.create(self.another("cleo", admin=True), personal.OWN)[0]
        app = self.own()
        self.assertEqual(list(applications_for(self.user)), [app])
        self.assertEqual(self.page("application", theirs.pk).status_code, 404)

    def test_it_spends_nothing_until_somebody_switches_ai_on(self):
        app = self.own()
        self.assertFalse(AIConfiguration.objects.filter(application=app, enabled=True).exists())
        self.assertFalse(AIUsage.objects.exists())

    def test_a_workspace_switched_off_is_said_and_not_made_again(self):
        app = self.own()
        Application.objects.filter(pk=app.pk).update(active=False)
        page = self.client.post(reverse("workspace-create"), follow=True)
        self.assertContains(page, "switched off")
        self.assertEqual(Application.everything.filter(personal_to=self.user).count(), 1)


class SimpleHomeTests(PersonalCase):
    def setUp(self):
        super().setUp()
        self.app = self.own()

    def test_one_next_action_and_no_setup_reminders(self):
        for name in ("application", "documents", "chat", "graph"):
            page = self.page(name, self.app.pk)
            self.assertEqual(page.status_code, 200, name)
            for reminder in ("connector", "Finish setting up", "No content"):
                self.assertNotContains(page, reminder, msg_prefix=name)

    def test_work_waiting_on_this_person_is_on_home(self):
        self.assertNotContains(self.page("application", self.app.pk), "Needs attention")
        ApplicationFeature.objects.filter(application=self.app).update(enabled=True)
        FactoryRun.objects.create(
            application=self.app, requested_by=self.user, ticket_external_id="KAN-4",
            status="failed", number=1, finished_at=timezone.now(),
        )
        home = self.page("application", self.app.pk)
        self.assertContains(home, "Needs attention")
        self.assertContains(home, "Run 1 · KAN-4: failed")
        # Setup and publishing wait under More: neither stops a search.
        for quiet in ("Continue setup", "to be published"):
            self.assertNotContains(home, quiet)
        full = self.client.get(reverse("attention"))
        self.assertContains(full, "Setup")

    def test_more_says_how_to_add_what_this_workspace_starts_without(self):
        offer = "Add code, tickets or incidents"
        features = reverse("application-features", args=[self.app.pk])
        self.assertContains(self.page("application", self.app.pk), offer)
        self.assertContains(self.client.get(features), "ServiceOps")
        ApplicationFeature.objects.filter(application=self.app).update(enabled=True)
        home = self.page("application", self.app.pk)
        self.assertNotContains(home, offer)
        for tool in ("Code Repos", "Code Factory", "ServiceOps", "Setup checklist"):
            self.assertContains(home, tool)
        self.assertNotContains(self.page("application", self.sample().pk), offer)

    def test_a_note_is_searchable_at_once_and_said_apart_from_the_map(self):
        landed = self.client.post(
            reverse("source-add", args=[self.app.pk]),
            {"action": "note", "title": "Boiler", "text": f"Serial {SENTINEL}. Serviced in May.",
             "next": "application"},
            follow=True,
        )
        self.assertContains(landed, "1 searchable source<")
        self.assertContains(landed, "No published map")
        self.assertContains(landed, "What does “Boiler” say?")
        self.assertContains(landed, "Ready to search")
        self.assertContains(landed, "Saved “Boiler”. You can search it now.")

    def test_the_same_note_sent_twice_is_one(self):
        form = {"action": "note", "title": "Boiler", "text": "Serviced in May.",
                "submission": "11111111-1111-4111-8111-111111111111"}
        for _ in range(2):
            self.client.post(reverse("source-add", args=[self.app.pk]), form)
        self.assertEqual(
            KnowledgeEntry.objects.filter(application=self.app, active=True).count(), 1
        )

    def test_a_question_is_kept_and_resumed_without_being_asked_again(self):
        add_knowledge(self.user, self.app.pk, "Boiler", "The boiler was serviced in May.")
        asked = self.client.post(
            reverse("chat", args=[self.app.pk]),
            {"mode": "search", "question": "When was the boiler serviced?",
             "submission": "22222222-2222-4222-8222-222222222222"},
        )
        self.assertEqual(asked.status_code, 302)
        conversation = ChatConversation.objects.get(application=self.app)
        home = self.page("application", self.app.pk)
        address = f"{reverse('chat', args=[self.app.pk])}?conversation={conversation.pk}"
        self.assertContains(home, address)
        before = ChatMessage.objects.count()
        page = self.client.get(address)
        self.assertContains(page, "When was the boiler serviced?")
        self.assertEqual(ChatMessage.objects.count(), before)

    def test_milestones_follow_what_happened(self):
        self.assertEqual([m.done for m in personal.milestones(self.app, self.user, 0)], [False] * 3)
        entry = add_knowledge(self.user, self.app.pk, "Boiler", "The boiler was serviced in May.")
        self.client.post(
            reverse("chat", args=[self.app.pk]),
            {"mode": "search", "question": "When was the boiler serviced?",
             "submission": "33333333-3333-4333-8333-333333333333"},
        )
        self.page("source-read", self.app.pk, entry.pk)
        self.assertEqual([m.done for m in personal.milestones(self.app, self.user, 1)], [True] * 3)

    def test_a_reader_is_told_who_adds_and_offered_no_form(self):
        ben = self.another()
        OrganizationMember.objects.create(
            organization=self.app.product.portfolio.organization, user=ben
        )
        ApplicationGrant.objects.create(application=self.app, user=ben, role="viewer")
        self.client.force_login(ben)
        page = self.page("application", self.app.pk)
        self.assertContains(page, "The owner of this workspace can add notes and files")
        self.assertNotContains(page, 'name="text"')
        self.assertNotContains(page, "Show the full workspace")
        refused = self.client.post(
            reverse("source-add", args=[self.app.pk]),
            {"action": "note", "title": "Mine", "text": "Words."},
        )
        self.assertEqual(refused.status_code, 403)

    def test_the_full_workspace_is_one_press_away_and_back(self):
        self.client.post(reverse("application-simple", args=[self.app.pk]), {"simple": "0"})
        page = self.page("application", self.app.pk)
        self.assertNotContains(page, 'class="personal')
        self.assertContains(page, "workspace-tree")
        self.client.post(reverse("application-simple", args=[self.app.pk]), {"simple": "1"})
        self.assertContains(self.page("application", self.app.pk), 'class="personal')

    def test_only_an_owner_chooses_the_view(self):
        ben = self.another()
        ApplicationGrant.objects.create(application=self.app, user=ben, role="contributor")
        OrganizationMember.objects.create(
            organization=self.app.product.portfolio.organization, user=ben
        )
        self.client.force_login(ben)
        answer = self.client.post(
            reverse("application-simple", args=[self.app.pk]), {"simple": "0"}
        )
        self.assertIn(answer.status_code, (403, 404))
        self.app.refresh_from_db()
        self.assertTrue(self.app.simple_view)

    def test_starters_come_from_readable_sources_only(self):
        self.assertEqual(chat_starters(self.app, self.user), [])
        add_knowledge(self.user, self.app.pk, "Garden", "# Garden\n\n## Pruning dates\n\nMarch.")
        kept = add_knowledge(self.user, self.app.pk, "Will", "# Will\n\n## Who inherits\n\nNobody.")
        KnowledgeEntry.objects.filter(pk=kept.pk).update(sensitivity="restricted")
        self.assertEqual(
            chat_starters(self.app, self.user), ["What does “Garden” say about Pruning dates?"]
        )

    def test_a_question_naming_a_source_finds_that_source(self):
        """The marks round a title are for reading: they never change what is found."""
        for title, text in (
            ("My travel notes", "# Kyoto\n\n## What to bring\n\nA sketchbook and water."),
            ("Orla's list", "Milk, string and a new lamp."),
            ("boiler.md", "Serviced in May."),
        ):
            add_knowledge(self.user, self.app.pk, title, text)
        offered = chat_starters(self.app, self.user)
        self.assertIn("What does “My travel notes” say about What to bring?", offered)
        self.assertIn("What does “Orla's list” say?", offered)
        self.assertIn("What does “boiler” say?", offered)
        library = self.page("documents", self.app.pk)
        self.assertContains(library, 'value="What does “My travel notes” say?"')
        for question, title in (
            *((asked, next(t for t in ("My travel notes", "Orla's list", "boiler") if t in asked))
              for asked in offered),
            ("What does “My travel notes” say?", "My travel notes"),
        ):
            _, entry, _ = retrieve(self.app, question, self.user)[0]
            self.assertTrue(entry.title.startswith(title), (question, entry.title))
        self.assertFalse(ChatMessage.objects.exists())

    def test_a_long_name_is_left_out_of_a_suggestion_never_cut_short(self):
        add_knowledge(self.user, self.app.pk, "Meeting about the insurance_" + "x" * 80,
                      "# Cover\n\n## Renewal date\n\n3 March.")
        self.assertEqual(
            chat_starters(self.app, self.user), ["What do my notes say about Renewal date?"]
        )

    def test_chat_with_nothing_to_read_says_how_to_add_something(self):
        page = self.page("chat", self.app.pk)
        self.assertContains(page, "There is nothing to search yet")
        self.assertContains(page, reverse("source-add", args=[self.app.pk]))
        self.assertNotContains(page, "Set up AI answers")

    def test_removing_a_note_is_named_confirmed_and_kept_out_of_answers(self):
        entry = add_knowledge(self.user, self.app.pk, "Boiler", "Serviced in May.")
        address = reverse("source-remove", args=[self.app.pk, entry.pk])
        self.assertContains(self.client.get(address), "Boiler")
        entry.refresh_from_db()
        self.assertTrue(entry.active)
        self.client.post(address)
        entry.refresh_from_db()
        self.assertFalse(entry.active)


class StatesTests(PersonalCase):
    """Every standing a source, a conversation and a map can have, in plain words."""

    def setUp(self):
        super().setUp()
        self.app = self.own()

    def file(self, name, status, **fields):
        return Document.objects.create(
            application=self.app, uploaded_by=self.user, name=name, size=9, sha256="0" * 64,
            status=status, origin="upload", **fields,
        )

    def reader_running(self, lane="intake"):
        now = timezone.now()
        LaneHeartbeat.objects.create(lane=lane, owner="test", started_at=now, beat_at=now)

    def test_each_file_has_one_state_and_never_no_content(self):
        self.reader_running()
        scanner = "The virus scanner is not answering, so this file was not opened."
        for name, status, said, fields in (
            ("a.md", "queued", "Waiting to be read", {}),
            ("b.md", "converting", "Reading it now", {}),
            ("c.md", "rejected", "Refused by the virus scanner", {}),
            ("d.md", "failed", "Could not be read", {"conversion_error": scanner}),
            ("e.xyz", "failed", "Saved, not searchable", {"conversion_error": "No reader."}),
        ):
            with self.subTest(name=name):
                document = self.file(name, status, **fields)
                page = self.page("documents", self.app.pk, q=name)
                self.assertContains(page, said, count=1)
                self.assertContains(page, fields.get("conversion_error", said)
                                    if name != "e.xyz" else "cannot read the words")
                for old in ("No content", "document(s)", "0 of 0"):
                    self.assertNotContains(page, old)
                document.delete()

    def test_with_no_reader_running_a_waiting_file_says_so(self):
        self.file("a.md", "queued")
        self.assertContains(self.page("documents", self.app.pk), "nothing is reading files")

    def test_a_file_tried_again_waits_once_however_often_it_is_pressed(self):
        folder = private_folder(self)
        self.enterContext(override_settings(BASE_DIR=Path(folder.name)))
        self.client.post(
            reverse("source-add", args=[self.app.pk]),
            {"action": "upload", "file": SimpleUploadedFile("d.md", b"# Words")},
        )
        document = Document.objects.get(application=self.app)
        Document.objects.filter(pk=document.pk).update(
            status="failed", conversion_error="The scanner is not answering."
        )
        self.assertContains(self.page("documents", self.app.pk), "The scanner is not answering.")
        retry = reverse("document-retry", args=[self.app.pk, document.pk])
        for _ in range(2):
            self.client.post(retry, {"next": "documents"})
        document.refresh_from_db()
        self.assertIn(document.status, Document.IN_FLIGHT)
        self.assertEqual(Document.objects.filter(application=self.app).count(), 1)

    def test_two_sources_with_one_name_are_both_listed(self):
        for text in ("Serviced in May.", "Serviced in June."):
            self.client.post(
                reverse("source-add", args=[self.app.pk]),
                {"action": "note", "title": "Boiler", "text": text},
            )
        page = self.page("documents", self.app.pk)
        self.assertEqual(page.content.decode().count("<strong>Boiler</strong>"), 2)

    def test_home_holds_many_and_leaves_out_what_may_not_be_opened(self):
        for number in range(12):
            add_knowledge(self.user, self.app.pk, f"Note {number}", f"Line {number}.")
        hidden = add_knowledge(self.user, self.app.pk, f"{SENTINEL} plan", f"{SENTINEL} words.")
        KnowledgeEntry.objects.filter(pk=hidden.pk).update(
            access_principals=["somebody-else"], access_checked_at=timezone.now()
        )
        page = self.page("application", self.app.pk)
        self.assertContains(page, "12 searchable sources")
        self.assertNotContains(page, SENTINEL)
        self.assertEqual(len(page.context["recent"]), personal.RECENT)
        self.assertNotContains(self.page("documents", self.app.pk), SENTINEL)

    def test_a_conversation_past_its_time_is_not_offered(self):
        add_knowledge(self.user, self.app.pk, "Boiler", "Serviced in May.")
        ChatConversation.objects.create(application=self.app, user=self.user, title="Kept one")
        old = ChatConversation.objects.create(application=self.app, user=self.user, title="Old one")
        ChatConversation.objects.filter(pk=old.pk).update(
            updated_at=timezone.now() - timedelta(days=400)
        )
        page = self.page("application", self.app.pk)
        self.assertContains(page, "Kept one")
        self.assertNotContains(page, "Old one")

    def test_nothing_found_says_what_to_try_and_invents_nothing(self):
        add_knowledge(self.user, self.app.pk, "Boiler", "Serviced in May.")
        page = self.client.post(
            reverse("chat", args=[self.app.pk]),
            {"mode": "search", "question": "Who won the regatta?",
             "submission": "55555555-5555-4555-8555-555555555555"}, follow=True,
        )
        answer = ChatMessage.objects.get(application=self.app, role="assistant")
        self.assertEqual(answer.citations, [])
        self.assertNotIn("May", answer.body)
        self.assertEqual(page.status_code, 200)

    def test_one_press_sent_twice_is_one_question_and_nobody_elses(self):
        add_knowledge(self.user, self.app.pk, "Boiler", "Serviced in May.")
        for _ in range(2):
            self.client.post(
                reverse("chat", args=[self.app.pk]),
                {"mode": "search", "question": f"When was the {SENTINEL} boiler serviced?",
                 "submission": "66666666-6666-4666-8666-666666666666"},
            )
        self.assertEqual(ChatMessage.objects.filter(role="user").count(), 1)
        ben = self.another()
        OrganizationMember.objects.create(
            organization=self.app.product.portfolio.organization, user=ben
        )
        ApplicationGrant.objects.create(application=self.app, user=ben, role="owner")
        self.client.force_login(ben)
        for name in ("application", "chat"):
            self.assertNotContains(self.page(name, self.app.pk), SENTINEL)
        mine = ChatConversation.objects.get()
        seen = self.page("chat", self.app.pk, conversation=mine.pk)
        self.assertNotIn(SENTINEL, seen.content.decode())

    def test_the_map_says_where_it_stands(self):
        self.assertContains(self.page("graph", self.app.pk), "Nothing to map yet")
        add_knowledge(self.user, self.app.pk, "Policy", "# Policy\n\nHOME-12 renews in March.")
        self.assertContains(self.page("graph", self.app.pk), "Search works without it")
        graph, _ = KnowledgeGraph.objects.get_or_create(application=self.app)
        KnowledgeGraph.objects.filter(pk=graph.pk).update(
            status="queued", stage="Reading sources", started_at=timezone.now()
        )
        waiting = self.page("graph", self.app.pk)
        self.assertContains(waiting, "last activity")
        self.assertContains(waiting, "search your sources")
        self.assertContains(waiting, "Nothing is drawing maps just now")
        KnowledgeGraph.objects.filter(pk=graph.pk).update(
            status="failed", failure_reason="It ran out of time."
        )
        failed = self.page("graph", self.app.pk)
        self.assertContains(failed, "It ran out of time.")
        self.assertContains(failed, "Try again")

    def test_the_map_and_its_list_leave_out_what_may_not_be_opened(self):
        for title in ("Policy", "Letter", f"{SENTINEL} claim"):
            entry = add_knowledge(self.user, self.app.pk, title, f"# {title}\n\nSee HOME-12.")
        rebuild(self.app.pk)
        self.assertContains(self.page("graph", self.app.pk), SENTINEL)
        KnowledgeEntry.objects.filter(pk=entry.pk).update(
            access_principals=["somebody-else"], access_checked_at=timezone.now()
        )
        page = self.page("graph", self.app.pk)
        self.assertContains(page, "Policy")
        self.assertNotContains(page, SENTINEL)


class ShellTests(PersonalCase):
    def test_five_hundred_other_workspaces_cost_this_one_nothing(self):
        app = self.own()
        address = reverse("application", args=[app.pk])
        self.client.get(address)
        with CaptureQueriesContext(connection) as alone:
            self.client.get(address)
        fleet_org = Organization.objects.create(name="Fleet")
        OrganizationMember.objects.create(organization=fleet_org, user=self.user)
        product = Product.objects.create(
            portfolio=Portfolio.objects.create(organization=fleet_org, name="Fleet"), name="Fleet"
        )
        fleet = Application.objects.bulk_create(
            Application(product=product, name=f"Fleet service {n}", slug=f"fleet-{n}",
                        active=n != 7) for n in range(500)
        )
        ApplicationGrant.objects.bulk_create(
            ApplicationGrant(application=each, user=self.user, role="viewer") for each in fleet
        )
        with CaptureQueriesContext(connection) as among:
            page = self.client.get(address)
        self.assertLessEqual(len(among), len(alone))
        self.assertNotContains(page, "Fleet service")
        # The picker asks the same list as everywhere, which leaves out one switched off.
        found = self.page("applications", q="Fleet service 7")
        self.assertNotContains(found, ">Fleet service 7<")
        self.assertContains(found, "Fleet service 70")

    def test_each_person_keeps_their_own_view_of_the_rail(self):
        self.own()
        mine = self.client.get("/", follow=True).content.decode()
        self.assertIn(f'data-sidebar-key="digital-brain.sidebar.{self.user.pk}"', mine)

    def test_the_whole_setup_is_still_there_for_a_team(self):
        app = self.own()
        ApplicationFeature.objects.filter(application=app).update(enabled=True)
        self.client.post(reverse("application-simple", args=[app.pk]), {"simple": "0"})
        page = self.page("onboarding", app.pk)
        for step in ("Connectors chosen", "Tickets imported", "Incidents imported"):
            self.assertContains(page, step)


class _Ways(HTMLParser):
    """Where a page's links go, and what its forms do."""

    def __init__(self, page):
        super().__init__()
        self.links, self.actions = [], []
        self.feed(page)

    def handle_starttag(self, tag, attributes):
        found = dict(attributes)
        if tag == "a" and found.get("href", "").startswith("/"):
            self.links.append(found["href"])
        elif tag == "form" and found.get("action"):
            posts = found.get("method", "").lower() == "post"
            (self.actions if posts else self.links).append(found["action"])


class NothingLostTests(PersonalCase):
    """The simple view leads to every page and every action the full one does."""

    def reached(self, app):
        """{page: presses from Home} and every action offered on the way, by following
        links as somebody would: one address for each kind of page."""
        pages, actions = {}, set()
        ahead = [(reverse("application", args=[app.pk]), 0)]
        while ahead:
            address, presses = ahead.pop(0)
            parts = urlsplit(address)
            name = resolve(parts.path).url_name
            tab = parse_qs(parts.query).get("tab", [""])[0] if name == "graph" else ""
            if (name, tab) in pages or presses > 4:
                continue
            page = self.client.get(address, follow=True)
            if page.status_code != 200 or "html" not in page["Content-Type"]:
                continue
            pages[name, tab] = presses
            ways = _Ways(page.content.decode())
            ahead += [(link, presses + 1) for link in ways.links]
            actions |= {resolve(urlsplit(action).path).url_name for action in ways.actions}
        return pages, actions

    def test_every_page_and_action_of_the_full_workspace_is_in_the_simple_one(self):
        app = self.own()
        ApplicationFeature.objects.filter(application=app).update(enabled=True)
        add_knowledge(self.user, app.pk, "Guide", "# Guide\n\nThe export is checked.")
        add_knowledge(
            self.user, app.pk, "INC0010001",
            "Type: Incident\nNumber: INC0010001\nStatus: New\nCI: api\n\nIt fails.",
        )
        simple, done_simply = self.reached(app)
        personal.set_simple(self.user, app, False)
        full, done_in_full = self.reached(app)
        self.assertGreater(len(full), 50)
        for page in (("plans", ""), ("serviceops", ""), ("code-repositories", ""),
                     ("connectors", ""), ("onboarding", ""), ("graph", "versions")):
            self.assertLessEqual(simple.get(page, 99), 1, page)
        self.assertEqual(sorted(set(full) - set(simple)), [])
        self.assertEqual(sorted(done_in_full - done_simply), [])


class SettingsTests(PersonalCase):
    """What answers are made of, said before anything on the page can spend (V05)."""

    def setUp(self):
        super().setUp()
        self.app = self.own()
        secrets = self.enterContext(TemporaryDirectory())
        self.secrets = Path(secrets)
        self.enterContext(override_settings(SECRET_DIRECTORY=secrets, CLAUDE_USE_HOST_LOGIN=False))

    def answers(self):
        page = self.page("ai-settings", self.app.pk)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Always on")
        text = page.content.decode()
        # Said before the first control that could spend.
        self.assertLess(text.index("ways-to-answer"), text.index('class="ai-all-form"'))
        return page

    def switch_answers_on(self):
        AIConfiguration.objects.update_or_create(
            application=self.app, purpose="chat",
            defaults={"provider": "claude", "model": "claude-sonnet-5-5", "enabled": True,
                      "input_rate": 3, "output_rate": 15},
        )

    def test_with_nothing_set_up_it_says_search_is_free_and_answers_are_off(self):
        page = self.answers()
        self.assertContains(page, '<span class="state state-none">Off</span>', html=True)
        self.assertContains(page, "No AI, no key and no cost.")
        self.assertContains(page, reverse("credentials", args=[self.app.pk]))

    def test_switched_on_without_a_key_it_says_so_and_never_names_the_file(self):
        self.switch_answers_on()
        page = self.answers()
        self.assertContains(page, "No key yet")
        self.assertNotContains(page, str(self.secrets))
        # Asking still works, from the sources themselves.
        add_knowledge(self.user, self.app.pk, "Boiler", "The boiler was serviced in May.")
        asked = self.client.post(
            reverse("chat", args=[self.app.pk]),
            {"question": "When was the boiler serviced?", "mode": "search",
             "submission": "22222222-2222-4222-8222-222222222222"}, follow=True,
        )
        self.assertContains(asked, "serviced in May")

    def test_a_spent_budget_is_said_and_search_still_works(self):
        self.switch_answers_on()
        (self.secrets / f"claude_{self.app.pk}").write_text("sk-ant-made-up-for-this-test")
        AIBudget.objects.create(application=self.app, monthly_limit=Decimal("1.00"))
        AIUsage.objects.create(
            application=self.app, actor=self.user, provider="Anthropic", model="claude-sonnet-5-5",
            request_id="spent", input_tokens=1, output_tokens=1, amount=Decimal("1.50"),
        )
        page = self.answers()
        self.assertContains(page, "Budget used up")
        self.assertContains(page, "Source excerpts still work.")
        self.assertNotContains(page, "made-up-for-this-test")

    def test_one_model_for_every_task_switches_nothing_on(self):
        done = self.client.post(
            reverse("ai-settings", args=[self.app.pk]),
            {"purpose": "all", "all-model_choice": "claude:claude-opus-5"},
        )
        self.assertEqual(done.status_code, 302)
        rows = AIConfiguration.objects.filter(application=self.app)
        self.assertTrue(rows.exists())
        self.assertFalse(rows.filter(enabled=True).exists())
        self.assertFalse(AIUsage.objects.exists())

    def test_a_reader_is_offered_no_settings(self):
        ben = self.another()
        OrganizationMember.objects.create(
            organization=self.app.product.portfolio.organization, user=ben
        )
        ApplicationGrant.objects.create(application=self.app, user=ben, role="viewer")
        self.client.force_login(ben)
        home = self.page("application", self.app.pk)
        self.assertNotContains(home, reverse("ai-settings", args=[self.app.pk]))
        self.assertNotContains(home, "Show the full workspace")
        self.assertIn(self.page("ai-settings", self.app.pk).status_code, (403, 404))

    def test_everything_else_is_under_more_and_the_full_workspace_keeps_it(self):
        ApplicationFeature.objects.filter(application=self.app).update(enabled=True)
        home = self.page("application", self.app.pk)
        for route in ("plans", "serviceops", "connectors", "ai-settings"):
            self.assertContains(home, reverse(route, args=[self.app.pk]), msg_prefix=route)
        overview = self.page("overview")
        for route in ("audit", "portfolio-health"):
            self.assertContains(overview, reverse(route), msg_prefix=route)


class ReturningTests(PersonalCase):
    """Back to where somebody was, and the word that their work was saved."""

    def setUp(self):
        super().setUp()
        self.app = self.own()
        self.library = reverse("documents", args=[self.app.pk])
        self.entry = add_knowledge(self.user, self.app.pk, "Boiler", "Serviced in May.")

    def details(self, came):
        return self.client.get(
            reverse("knowledge-detail", args=[self.app.pk, self.entry.pk]),
            headers={"referer": came},
        )

    def test_details_go_back_to_the_list_as_it_was_searched(self):
        page = self.details(f"http://testserver{self.library}?q=boiler&sort=title")
        self.assertContains(page, f"{self.library}?q=boiler&amp;sort=title")

    def test_only_this_library_on_this_site_is_gone_back_to(self):
        other = reverse("documents", args=["11111111-1111-4111-8111-111111111111"])
        for came in (f"https://elsewhere.example{self.library}?q=x", f"http://testserver{other}?q=x"):
            page = self.details(came)
            self.assertContains(page, f'href="{self.library}"')
            self.assertNotContains(page, "q=x")

    def test_a_popup_reading_where_it_was_sent_leaves_the_message_for_the_page(self):
        form = reverse("source-add", args=[self.app.pk])
        self.client.post(
            form, {"action": "note", "title": "Gate", "text": "Code 4.", "next": "documents"},
            headers={"x-modal-form": form},
        )
        said = "Saved “Gate”"
        self.assertContains(self.client.get(self.library, headers={"x-modal-form": form}), said)
        self.assertContains(self.client.get(self.library), said)
        self.assertNotContains(self.client.get(self.library), said)


class ReadingTests(PersonalCase):
    def setUp(self):
        super().setUp()
        self.app = self.own()
        self.text = "# Boiler\n\nBought in 2019.\n\nThe boiler was serviced in May by Orla.\n"
        self.entry = add_knowledge(self.user, self.app.pk, "Boiler", self.text)
        self.client.post(
            reverse("chat", args=[self.app.pk]),
            {"mode": "search", "question": "Who serviced the boiler?",
             "submission": "44444444-4444-4444-8444-444444444444"},
        )
        self.answer = ChatMessage.objects.get(application=self.app, role="assistant")

    def test_the_answer_opens_the_source_at_the_quoted_passage(self):
        page = self.client.get(
            f"{reverse('chat', args=[self.app.pk])}?conversation={self.answer.conversation_id}"
        )
        source = reverse("source-read", args=[self.app.pk, self.entry.pk])
        address = f"{source}?from={self.answer.pk}"
        self.assertContains(page, address)
        read = self.client.get(f"{address}&cite=1")
        self.assertContains(read, 'id="passage"')
        self.assertContains(read, "serviced in May by Orla")
        self.assertContains(read, "Bought in 2019")
        self.assertContains(read, "Last updated")
        self.assertContains(read, "Manage source")

    def test_somebody_elses_answer_marks_nothing(self):
        cleo = self.another("cleo")
        OrganizationMember.objects.create(
            organization=self.app.product.portfolio.organization, user=cleo
        )
        ApplicationGrant.objects.create(application=self.app, user=cleo, role="viewer")
        self.client.force_login(cleo)
        read = self.client.get(
            f"{reverse('source-read', args=[self.app.pk, self.entry.pk])}"
            f"?from={self.answer.pk}&cite=1"
        )
        self.assertEqual(read.status_code, 200)
        self.assertNotContains(read, 'id="passage"')
        self.assertNotContains(read, "Manage source")
        self.assertNotContains(read, "Who serviced the boiler?")

    def test_a_passage_that_changed_is_said(self):
        KnowledgeEntry.objects.filter(pk=self.entry.pk).update(content="# Boiler\n\nSold.\n")
        read = self.client.get(
            f"{reverse('source-read', args=[self.app.pk, self.entry.pk])}"
            f"?from={self.answer.pk}&cite=1"
        )
        self.assertContains(read, "is not in the source any more")

    def test_access_that_ended_is_a_404_with_nothing_counted(self):
        KnowledgeEntry.objects.filter(pk=self.entry.pk).update(
            access_principals=["somebody-else"], access_checked_at=timezone.now()
        )
        read = self.page("source-read", self.app.pk, self.entry.pk)
        self.assertEqual(read.status_code, 404)
        home = self.page("application", self.app.pk)
        self.assertNotContains(home, "Boiler")
        self.assertContains(home, "Nothing to search yet")

    def test_the_map_names_a_line(self):
        read = self.page("source-read", self.app.pk, self.entry.pk, line=5)
        self.assertContains(read, "The line the map rests on is highlighted")
        for wrong in ("0", "999", "x", "-1"):
            page = self.page("source-read", self.app.pk, self.entry.pk, line=wrong)
            self.assertEqual(page.status_code, 200)
            self.assertNotContains(page, 'id="passage"')


class SampleTests(PersonalCase):
    def test_it_is_made_once_of_real_notes_and_tried_before_it_is_called_ready(self):
        app = self.sample()
        self.assertEqual(self.sample().pk, app.pk)
        self.assertEqual(
            KnowledgeEntry.objects.filter(application=app, active=True).count(), 3
        )
        version = GraphRevision.objects.get(application=app)
        self.assertIsNotNone(version.published_at)
        self.assertTrue(version.release)
        self.assertEqual(personal.standing(app).state, "ready")
        self.assertFalse(AIConfiguration.objects.filter(application=app).exists())
        self.assertFalse(AIUsage.objects.exists())
        self.assertFalse(AIAdmission.objects.exists())

    def test_it_needs_no_network_and_no_model(self):
        with (
            patch("socket.create_connection", side_effect=AssertionError("network")),
            patch("platform_core.ai.invoke_ai", side_effect=AssertionError("model")),
            patch("platform_core.embeddings.embed", side_effect=AssertionError("model")),
        ):
            self.assertEqual(personal.standing(self.sample()).state, "ready")

    def test_a_map_that_fails_leaves_search_and_says_so(self):
        with patch("platform_core.personal._map", side_effect=RuntimeError("no map")):
            app = self.sample()
        standing = personal.standing(app)
        self.assertIn(standing.state, ("search-only", "preparing"))
        self.assertTrue(standing.searchable)
        self.assertTrue(personal._answers(self.user, app))

    def test_notes_that_cannot_be_found_are_not_called_ready(self):
        from django.core.exceptions import ValidationError

        with patch("platform_core.personal._answers", return_value=False):
            with self.assertRaises(ValidationError):
                self.sample()

    def test_a_missing_fixture_is_an_actionable_failure(self):
        app = self.sample()
        KnowledgeEntry.objects.filter(application=app, source="sample://kyoto/packing").update(
            active=False
        )
        standing = personal.standing(app)
        self.assertEqual(standing.state, "incomplete")
        self.assertIn("Restart the sample", standing.detail)

    def test_it_is_never_prepared_for_another_workspace(self):
        with self.assertRaises(PermissionDenied):
            personal.prepare(self.user, self.own())


class PresentingTests(PersonalCase):
    def setUp(self):
        super().setUp()
        self.app = self.own()
        self.secret = add_knowledge(
            self.user, self.app.pk, f"Private {SENTINEL}", f"The {SENTINEL} key is under the mat."
        )
        self.client.post(
            reverse("chat", args=[self.app.pk]),
            {"mode": "search", "question": f"Where is the {SENTINEL} key?",
             "submission": "55555555-5555-4555-8555-555555555555"},
        )
        self.talk = ChatConversation.objects.get(application=self.app)
        ApplicationShortcut.objects.update_or_create(
            user=self.user, application=self.app, defaults={"pinned_at": timezone.now()}
        )
        self.before = self.snapshot()
        self.client.post(reverse("sample-open"))
        self.shown = Application.objects.get(personal_kind="sample")

    def snapshot(self):
        """Everything of theirs a demonstration must leave exactly as it was."""
        rows = {}
        for model in (KnowledgeEntry, ChatConversation, ChatMessage, ApplicationFeature,
                      AIConfiguration, Document, GraphRevision):
            rows[model.__name__] = list(
                model.objects.filter(application=self.app).order_by("pk").values()
            )
        rows["shortcut"] = list(
            ApplicationShortcut.objects.filter(application=self.app).values("pk", "pinned_at")
        )
        rows["application"] = Application.objects.filter(pk=self.app.pk).values().get()
        return rows

    def test_no_page_shows_anything_of_theirs(self):
        sample = self.shown.pk
        pages = [
            ("application", [sample], {}),
            ("documents", [sample], {}),
            ("documents", [sample], {"q": SENTINEL}),
            ("chat", [sample], {}),
            ("chat", [sample], {"new": "1"}),
            ("graph", [sample], {}),
            ("applications", [], {}),
            ("applications", [], {"q": "My"}),
            ("demo-script", [], {}),
            ("demo-restart", [], {}),
            ("source-add", [sample], {}),
        ]
        for name, args, query in pages:
            page = self.client.get(reverse(name, args=args), query)
            self.assertEqual(page.status_code, 200, name)
            # What was typed into the box comes back in it; nothing else may.
            body = page.content.decode()
            if query.get("q") == SENTINEL:
                self.assertContains(page, "No matching sources")
                body = body.replace(SENTINEL, "")
            for theirs in (SENTINEL, "under the mat", "My workspace", str(self.app.pk),
                           "Personal workspace of"):
                self.assertNotIn(theirs, body, name)
            self.assertIn("Sample workspace", body, name)
            self.assertIn("Exit demo", body, name)
            self.assertNotIn("Account</summary>", body, name)

    def test_typed_addresses_are_not_found(self):
        theirs = [
            reverse("application", args=[self.app.pk]),
            reverse("documents", args=[self.app.pk]),
            reverse("chat", args=[self.app.pk]) + f"?conversation={self.talk.pk}",
            reverse("graph", args=[self.app.pk]),
            reverse("source-read", args=[self.app.pk, self.secret.pk]),
            reverse("source-read", args=[self.shown.pk, self.secret.pk]),
            reverse("knowledge-detail", args=[self.app.pk, self.secret.pk]),
            reverse("chat", args=[self.shown.pk]) + f"?conversation={self.talk.pk}",
            reverse("portfolio-search") + f"?q={SENTINEL}",
            reverse("audit"),
            reverse("my-access"),
            reverse("platform-console"),
            reverse("users"),
            reverse("portfolio-health"),
            reverse("password"),
            reverse("ai-settings", args=[self.shown.pk]),
            reverse("credentials", args=[self.shown.pk]),
        ]
        for address in theirs:
            page = self.client.get(address)
            self.assertEqual(page.status_code, 404, address)
            self.assertNotContains(page, SENTINEL, status_code=404)

    def test_home_addresses_go_to_the_sample(self):
        for name in ("dashboard", "overview"):
            self.assertRedirects(self.page(name), reverse("application", args=[self.shown.pk]))

    def test_another_browser_is_not_presenting(self):
        other = self.client_class()
        other.force_login(self.user)
        self.assertContains(other.get(reverse("application", args=[self.app.pk])), SENTINEL)

    def test_exit_brings_everything_back_unchanged(self):
        self.client.post(reverse("demo-exit"))
        self.assertEqual(self.snapshot(), self.before)
        self.assertContains(self.page("application", self.app.pk), SENTINEL)

    def test_restart_asks_removes_only_the_sample_and_stays_in_the_demo(self):
        self.client.post(
            reverse("source-add", args=[self.shown.pk]),
            {"action": "note", "title": "Haru's number", "text": "On the booking card."},
        )
        asked = self.page("demo-restart")
        self.assertContains(asked, "1 note added during the demo")
        self.assertContains(asked, "are not touched")
        # Looking changed nothing.
        self.assertTrue(Application.objects.filter(pk=self.shown.pk).exists())
        for _ in range(2):
            landed = self.client.post(reverse("demo-restart"), follow=True)
            self.assertEqual(landed.status_code, 200)
            self.assertContains(landed, "Exit demo")
        fresh = Application.objects.get(personal_kind="sample")
        self.assertNotEqual(fresh.pk, self.shown.pk)
        self.assertEqual(
            KnowledgeEntry.objects.filter(application=fresh, active=True).count(), 3
        )
        self.assertFalse(ChatConversation.objects.filter(application=fresh).exists())
        self.client.post(reverse("demo-exit"))
        self.assertEqual(self.snapshot(), self.before)

    def test_restart_deletes_nothing_but_a_row_marked_as_their_sample(self):
        others = personal.create(self.another("cleo", admin=True), personal.SAMPLE)[0]
        self.client.post(reverse("demo-restart"))
        self.assertTrue(Application.objects.filter(pk=others.pk).exists())
        self.assertTrue(Application.objects.filter(pk=self.app.pk).exists())
        removed = Application.everything.filter(deleted_at__isnull=False)
        self.assertEqual([app.pk for app in removed], [self.shown.pk])

    def test_the_session_key_changes_on_the_way_in_and_out(self):
        first = self.client.session.session_key
        self.client.post(reverse("demo-exit"))
        self.assertNotEqual(self.client.session.session_key, first)

    def test_pages_are_not_kept_for_the_back_button(self):
        page = self.page("application", self.shown.pk)
        self.assertIn("no-store", page["Cache-Control"])

    def test_the_checklist_ticks_what_happened_and_goes_away(self):
        home = self.page("application", self.shown.pk)
        self.assertContains(home, "Five-minute walk-through")
        self.assertContains(home, 'class="is-done"', count=1)
        self.client.post(
            reverse("chat", args=[self.shown.pk]),
            {"mode": "search", "question": personal.CHECK_QUESTION,
             "submission": "66666666-6666-4666-8666-666666666666"},
        )
        self.page("graph", self.shown.pk)
        self.assertContains(
            self.page("application", self.shown.pk), 'class="is-done"', count=3
        )
        self.client.post(reverse("demo-checklist"))
        self.assertNotContains(
            self.page("application", self.shown.pk), "Five-minute walk-through"
        )
        self.client.post(reverse("demo-checklist"), {"show": "1"})
        self.assertContains(self.page("application", self.shown.pk), "Five-minute walk-through")

    def test_the_presenters_question_is_answered_with_its_passage(self):
        page = self.client.post(
            reverse("chat", args=[self.shown.pk]),
            {"mode": "search", "question": personal.CHECK_QUESTION,
             "submission": "77777777-7777-4777-8777-777777777777"},
            follow=True,
        )
        self.assertContains(page, "sketchbook")
        self.assertContains(page, "bottle of water")
        self.assertContains(page, "Packing note for the studio tour")
        self.assertNotContains(page, "AI answer<")

    def test_the_map_lists_what_shares_the_booking(self):
        page = self.page("graph", self.shown.pk)
        row = next(
            row for row in page.context["map_list"] if row["label"] == personal.SHARED_REFERENCE
        )
        self.assertEqual(len(row["sources"]), 3)
        for source in row["sources"]:
            read = self.page(
                "source-read", self.shown.pk, source["knowledge_id"], line=source["line"]
            )
            self.assertContains(read, "<mark>", msg_prefix=source["label"])
            self.assertContains(read, personal.SHARED_REFERENCE)
