"""Answers cite a record only to the members its source system lets open it."""

from datetime import timedelta
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from platform_core import permissions
from platform_core.agent_runtime.tools import NOT_FOUND, fetch_source, verify_citations
from platform_core.benchmark import run as run_benchmark
from platform_core.code_factory import start_run, ticket_choices
from platform_core.connectors import sync
from platform_core.graph_ai import graph_citations
from platform_core.graphs import build_graph, sources_for
from platform_core.models import (
    ApplicationGrant,
    BenchmarkQuestion,
    Connector,
    ExternalIdentity,
    GraphRevision,
    KnowledgeEntry,
)
from platform_core.workbench import retrieve

from . import test_documents

SITE = "https://team.atlassian.net"


class FakeJira:
    """Answers the three Jira calls the platform makes, from a little table."""

    def __init__(self, issues, emails, browse):
        self.issues = issues  # key -> summary
        self.emails = emails  # email -> accountId (or None: address hidden)
        self.browse = browse  # key -> set of accountIds
        self.calls = []

    def __call__(self, url, headers, *, label):
        self.calls.append(url)
        parts = urlsplit(url)
        query = {key: values[0] for key, values in parse_qs(parts.query).items()}
        if parts.path.endswith("/search/jql"):
            return {
                "issues": [
                    {"key": key, "fields": {"summary": summary}}
                    for key, summary in self.issues.items()
                ]
            }
        if parts.path.endswith("/user/search"):
            email = query["query"]
            account = self.emails.get(email)
            if account is None:
                return [{"accountId": "hidden"}] if email in self.emails else []
            return [{"accountId": account, "emailAddress": email}]
        if parts.path.endswith("/user/viewissue/search"):
            account = query["accountId"]
            return (
                [{"accountId": account}]
                if account in self.browse.get(query["issueKey"], set())
                else []
            )
        raise AssertionError(url)


class PermittedTests(SimpleTestCase):
    def test_who_may_see_what(self):
        now = timezone.now()
        anyone = SimpleNamespace(access_principals=None, access_checked_at=None)
        listed = SimpleNamespace(access_principals=["7"], access_checked_at=now)
        closed = SimpleNamespace(access_principals=[], access_checked_at=now)
        seven, eight = SimpleNamespace(pk=7), SimpleNamespace(pk=8)
        self.assertTrue(permissions.permitted(anyone, None))
        self.assertTrue(permissions.permitted(listed, seven))
        self.assertFalse(permissions.permitted(listed, eight))
        self.assertFalse(permissions.permitted(listed, None))
        self.assertFalse(permissions.permitted(closed, seven))
        self.assertTrue(permissions.permitted(closed, permissions.EVERYONE))

    def test_a_check_is_believed_only_until_it_expires(self):
        """A list nobody has checked for EXPIRES_HOURS says nothing about today:
        the person on it may have been removed from the project since."""
        now = timezone.now()
        seven = SimpleNamespace(pk=7)

        def checked(hours_ago):
            return SimpleNamespace(
                access_principals=["7"],
                access_checked_at=None if hours_ago is None else now - timedelta(hours=hours_ago),
            )

        self.assertTrue(permissions.permitted(checked(1), seven, now))
        self.assertTrue(permissions.permitted(checked(permissions.EXPIRES_HOURS - 1), seven, now))
        self.assertFalse(permissions.permitted(checked(permissions.EXPIRES_HOURS), seven, now))
        self.assertFalse(permissions.permitted(checked(None), seven, now))
        # The benchmark answers nobody and measures the whole corpus, as before.
        self.assertTrue(
            permissions.permitted(checked(None), permissions.EVERYONE, now)
        )

    def test_the_issue_key_comes_from_the_browse_address(self):
        self.assertEqual(permissions.issue_key(f"{SITE}/browse/KAN-4"), "KAN-4")
        self.assertEqual(permissions.issue_key("https://x/other/KAN-4"), "")


@override_settings(
    DOCUMENT_AUTO_CONVERT=False,
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class EnforcementTests(TestCase):
    """Two members; the viewer may not open KAN-1 in Jira."""

    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        self.owner.email, self.viewer.email = "owner@example.com", "viewer@example.com"
        self.owner.save()
        self.viewer.save()
        self.connector = Connector.objects.create(
            application=self.app,
            kind="jira",
            name="Board",
            config={"base_url": SITE, "auth": "cloud", "account_email": "bot@example.com"},
            enforce_permissions=True,
        )
        self.jira = FakeJira(
            issues={"KAN-1": "Consent export audit", "KAN-2": "Consent export design"},
            emails={"owner@example.com": "acc-owner", "viewer@example.com": "acc-viewer"},
            browse={"KAN-1": {"acc-owner"}, "KAN-2": {"acc-owner", "acc-viewer"}},
        )
        self.import_board()
        self.secret = KnowledgeEntry.objects.get(source=f"{SITE}/browse/KAN-1", active=True)
        self.open = KnowledgeEntry.objects.get(source=f"{SITE}/browse/KAN-2", active=True)

    def import_board(self):
        with patch("platform_core.connectors.credential", return_value="token"):
            with patch("platform_core.connector_kinds.api_json", side_effect=self.jira):
                return sync(self.owner, self.connector.pk, self.app.pk)

    def publish(self):
        entries = list(sources_for(self.app.pk))
        data, quality = build_graph(entries, len(entries))
        GraphRevision.objects.create(
            application=self.app,
            number=1,
            fingerprint="x",
            data=data,
            quality=quality,
            published_at=timezone.now(),
        )

    def test_an_import_records_who_may_open_each_issue(self):
        self.assertEqual(self.secret.access_principals, [str(self.owner.pk)])
        self.assertEqual(
            sorted(self.open.access_principals), sorted([str(self.owner.pk), str(self.viewer.pk)])
        )
        self.assertIsNotNone(self.secret.access_checked_at)
        self.assertEqual(ExternalIdentity.objects.get(user=self.viewer).account, "acc-viewer")

    def test_graph_answers_follow_the_asker(self):
        self.publish()
        question = "consent export audit"

        def cited(user):
            return {c["id"] for c in graph_citations(self.app.pk, question, user=user)}

        self.assertIn(str(self.secret.pk), cited(self.owner))
        self.assertNotIn(str(self.secret.pk), cited(self.viewer))
        self.assertIn(str(self.open.pk), cited(self.viewer))
        # Nobody asking: only what no system restricts.
        self.assertNotIn(str(self.secret.pk), cited(None))

    def test_keyword_search_and_tools_follow_the_asker(self):
        def found(user):
            return [e.pk for _, e, _ in retrieve(self.app, "consent export", user)]

        self.assertIn(self.secret.pk, found(self.owner))
        self.assertNotIn(self.secret.pk, found(self.viewer))
        scope = SimpleNamespace(user_id=self.viewer.pk, app_id=self.app.pk)
        self.assertEqual(fetch_source(scope, {"source_id": str(self.secret.pk)}).text, NOT_FOUND)
        citation = {
            "id": str(self.secret.pk),
            "digest": self.secret.digest,
            "excerpt": self.secret.content[:20],
        }
        self.assertEqual(verify_citations(self.app.pk, [citation], self.viewer), [])
        self.assertEqual(len(verify_citations(self.app.pk, [citation], self.owner)), 1)

    def test_code_factory_will_not_take_a_ticket_its_requester_cannot_open(self):
        self.assertNotIn(
            self.secret.pk, [e.pk for e in ticket_choices(self.app, viewer=self.viewer)]
        )
        self.assertIn(self.secret.pk, [e.pk for e in ticket_choices(self.app, viewer=self.owner)])
        # A contributor, so the refusal is the source system's, not the role's.
        ApplicationGrant.objects.filter(application=self.app, user=self.viewer).update(
            role="contributor"
        )
        with self.assertRaises(ValidationError) as refused:
            start_run(self.viewer, self.app.pk, self.secret)
        self.assertIn("not available", " ".join(refused.exception.messages))

    def test_the_benchmark_measures_the_whole_corpus(self):
        self.publish()
        BenchmarkQuestion.objects.create(
            application=self.app, question="consent export audit", expected="audit"
        )
        self.assertEqual(run_benchmark(self.app, GraphRevision.objects.get()).found, 1)

    def test_a_member_with_no_account_is_left_out_and_the_connector_says_so(self):
        KnowledgeEntry.objects.update(access_checked_at=None)
        ExternalIdentity.objects.all().delete()
        self.jira.emails["viewer@example.com"] = None  # address hidden by Jira
        self.import_board()
        self.open.refresh_from_db()
        self.assertEqual(self.open.access_principals, [str(self.owner.pk)])
        self.connector.refresh_from_db()
        self.assertIn("viewer", self.connector.last_error)

    def test_an_operator_can_link_an_account_by_hand(self):
        KnowledgeEntry.objects.update(access_checked_at=None)
        ExternalIdentity.objects.all().delete()
        self.jira.emails["viewer@example.com"] = None
        call_command(
            "link_identity", "viewer", "--site", SITE, "--account", "acc-viewer", stdout=StringIO()
        )
        self.import_board()
        self.open.refresh_from_db()
        self.assertIn(str(self.viewer.pk), self.open.access_principals)

    def test_a_changed_issue_keeps_its_list_until_checked_again(self):
        self.jira.issues["KAN-1"] = "Consent export audit, revised"
        self.jira.browse["KAN-1"] = {"acc-owner", "acc-viewer"}
        self.import_board()
        revised = KnowledgeEntry.objects.get(source=f"{SITE}/browse/KAN-1", active=True)
        self.assertNotEqual(revised.pk, self.secret.pk)
        self.assertIn(str(self.viewer.pk), revised.access_principals)

    def test_a_failed_check_leaves_new_issues_closed(self):
        self.jira.issues["KAN-3"] = "Consent export runbook"

        def failing(url, headers, *, label):
            if "/user/" in url:
                raise ValidationError("Jira: that host is not reachable.")
            return self.jira(url, headers, label=label)

        ExternalIdentity.objects.all().delete()
        with patch("platform_core.connectors.credential", return_value="token"):
            with patch("platform_core.connector_kinds.api_json", side_effect=failing):
                sync(self.owner, self.connector.pk, self.app.pk)
        new = KnowledgeEntry.objects.get(source=f"{SITE}/browse/KAN-3", active=True)
        self.assertEqual(new.access_principals, [])
        self.connector.refresh_from_db()
        self.assertIn("Permission check failed", self.connector.last_error)

    def test_the_check_stops_at_its_cap(self):
        KnowledgeEntry.objects.update(access_checked_at=None, access_principals=[])
        with patch.object(permissions, "MAX_CHECKS", 2):
            self.import_board()
        checked = KnowledgeEntry.objects.filter(active=True, access_checked_at__isnull=False)
        self.assertEqual(checked.count(), 1)

    def expire(self, entry):
        KnowledgeEntry.objects.filter(pk=entry.pk).update(
            access_checked_at=timezone.now()
            - timedelta(hours=permissions.EXPIRES_HOURS + 1)
        )

    def test_a_check_nobody_renewed_closes_the_record_to_everyone(self):
        """Jira stops answering for days: the last list is not believed past
        EXPIRES_HOURS, owner included, and the next check that succeeds opens it."""
        self.expire(self.open)

        def found(user):
            return [e.pk for _, e, _ in retrieve(self.app, "consent export", user)]

        self.assertNotIn(self.open.pk, found(self.owner))
        self.assertNotIn(self.open.pk, found(self.viewer))
        scope = SimpleNamespace(user_id=self.owner.pk, app_id=self.app.pk)
        self.assertEqual(fetch_source(scope, {"source_id": str(self.open.pk)}).text, NOT_FOUND)

        def failing(url, headers, *, label):
            if "/user/" in url:
                raise ValidationError("Jira: that host is not reachable.")
            return self.jira(url, headers, label=label)

        ExternalIdentity.objects.all().delete()
        with patch("platform_core.connectors.credential", return_value="token"):
            with patch("platform_core.connector_kinds.api_json", side_effect=failing):
                sync(self.owner, self.connector.pk, self.app.pk)
        self.assertNotIn(self.open.pk, found(self.owner))

        self.import_board()
        self.assertIn(self.open.pk, found(self.owner))
        self.assertIn(self.open.pk, found(self.viewer))

    def test_more_members_than_the_cap_still_move(self):
        """Two matched members and a cap of one: the cap alone used to refuse
        every issue, so nothing was ever checked; then one whole issue a sync
        was allowed past the cap. Now no sync asks more than the cap, and an
        issue cut short carries on from its checkpoint at the next one."""
        KnowledgeEntry.objects.update(access_checked_at=None, access_principals=[])
        checked = KnowledgeEntry.objects.filter(active=True, access_checked_at__isnull=False)
        with patch.object(permissions, "MAX_CHECKS", 1):
            results = []
            for _ in range(4):
                self.import_board()
                self.connector.refresh_from_db()
                results.append(self.connector.permission_run["asked"])
            self.assertEqual(checked.count(), 2)
        self.assertEqual(results, [1, 1, 1, 1])
        self.assertFalse(KnowledgeEntry.objects.filter(access_progress__isnull=False).exists())

    def test_a_never_checked_issue_is_checked_before_an_old_check(self):
        """Stated in the query, because PostgreSQL sorts NULL last and SQLite first."""
        KnowledgeEntry.objects.filter(pk=self.secret.pk).update(access_checked_at=None)
        self.expire(self.open)
        with patch.object(permissions, "MAX_CHECKS", 2):
            self.import_board()
        self.secret.refresh_from_db()
        self.open.refresh_from_db()
        self.assertIsNotNone(self.secret.access_checked_at)
        self.assertTrue(permissions.expired(self.open.access_checked_at))

    def test_the_backlog_is_counted_and_shown_to_the_owner(self):
        self.expire(self.secret)
        ExternalIdentity.objects.filter(user=self.viewer).update(account="")
        figures = permissions.backlog(self.connector, self.app)
        self.assertEqual(figures["records"], 2)
        self.assertEqual((figures["hidden"], figures["overdue"], figures["due"]), (1, 1, 1))
        self.assertEqual(figures["unmatched"], 1)
        page = self.client.get(reverse("connectors", args=[self.app.pk]))
        self.assertContains(page, "1 hidden from every answer")
        self.assertContains(page, "1 member with no Jira account found is shown none of them")
        # Counts only: no title of what is hidden.
        self.assertNotContains(page, "Consent export audit")
        overview = self.client.get(reverse("dashboard"))
        self.assertContains(overview, "permission check overdue")

    def test_a_record_just_imported_is_closed_but_not_overdue(self):
        KnowledgeEntry.objects.filter(pk=self.secret.pk).update(access_checked_at=None)
        figures = permissions.backlog(self.connector, self.app)
        self.assertEqual((figures["hidden"], figures["overdue"]), (1, 0))
        self.assertNotContains(self.client.get(reverse("dashboard")), "permission check overdue")

    def test_queue_status_reports_the_permission_backlog(self):
        self.expire(self.secret)
        out = StringIO()
        call_command("queue_status", stdout=out)
        self.assertIn("Source permissions: 1 hidden until checked, 1 overdue", out.getvalue())

    def test_switching_enforcement_off_and_on(self):
        self.client.post(
            reverse("connector-edit", args=[self.app.pk, self.connector.pk]),
            {
                "name": "Board",
                "base_url": SITE,
                "auth": "cloud",
                "account_email": "bot@example.com",
            },
        )
        self.secret.refresh_from_db()
        self.assertIsNone(self.secret.access_principals)
        self.client.post(
            reverse("connector-edit", args=[self.app.pk, self.connector.pk]),
            {
                "name": "Board",
                "base_url": SITE,
                "auth": "cloud",
                "account_email": "bot@example.com",
                "enforce": "on",
            },
        )
        self.secret.refresh_from_db()
        # Closed at once, not visible until the next import notices.
        self.assertEqual(self.secret.access_principals, [])

    def test_the_option_says_where_it_hides_and_what_it_does_not(self):
        form = self.client.get(reverse("connector-edit", args=[self.app.pk, self.connector.pk]))
        self.assertContains(form, "connector-enforce")
        self.assertContains(form, "under Tickets, on its own page, on the graph")
        self.assertContains(form, "Counts follow the reader:")
        self.assertNotContains(form, "read it in full")

    def test_unsupported_kinds_cannot_enforce(self):
        self.assertNotIn("servicenow", permissions.SUPPORTED)
        add = self.client.get(reverse("connector-new", args=[self.app.pk]) + "?kind=servicenow")
        self.assertNotContains(add, "connector-enforce")


class EveryScreenTests(EnforcementTests):
    """The same two members, on the screens a person reads rather than asks.

    `documentation/engineering/source-permissions-matrix.md` names a test here
    for each surface: the owner may open KAN-1, the viewer may not.
    """

    SECRET_TITLE = "Consent export audit"

    def as_viewer(self):
        self.client.force_login(self.viewer, backend="django.contrib.auth.backends.ModelBackend")

    def test_counts_follow_the_reader(self):
        """Tracker A2: a member is told how many records they may open, never
        how many exist - the Feed stage and the Tickets count were totals."""
        from platform_core.lifecycle import knowledge_count, stages
        from platform_core.source_kinds import fed
        from platform_core.ticket_library import tab_count

        def feed(viewer):
            app = type(self.app).objects.get(pk=self.app.pk)  # no per-request cache
            return next(stage for stage in stages(app, viewer=viewer) if stage.key == "feed")

        app = type(self.app).objects.get(pk=self.app.pk)
        self.assertEqual(tab_count(app, self.owner), 2)
        self.assertEqual(tab_count(app, self.viewer), 1)
        self.assertEqual(tab_count(app, None), 0)
        self.assertEqual(knowledge_count(app, self.viewer), knowledge_count(app, self.owner) - 1)
        self.assertEqual(dict((k.key, c) for k, c in fed(app, self.viewer))["tickets"], 1)
        self.assertIn("2 tickets", feed(self.owner).detail)
        self.assertIn("1 ticket", feed(self.viewer).detail)
        self.assertNotIn("2 tickets", feed(self.viewer).detail)
        self.as_viewer()
        home = self.client.get(reverse("application", args=[self.app.pk]))
        self.assertEqual(home.status_code, 200)
        self.assertNotContains(home, "2 tickets")
        self.assertNotContains(home, self.SECRET_TITLE)

    def test_a_past_answer_is_withheld_once_its_source_is_closed(self):
        """Tracker A4: the owner was shown an answer quoting KAN-1; Jira then
        says no. The answer's text and chips are withheld on the page and in the
        fragment - not only the chip - and come back if access returns."""
        from platform_core.models import ChatConversation, ChatMessage

        conversation = ChatConversation.objects.create(
            application=self.app, user=self.owner, title="Consent"
        )
        ChatMessage.objects.create(
            application=self.app, user=self.owner, conversation=conversation,
            role="user", body="what does the audit say", sequence=1,
        )
        answer = ChatMessage.objects.create(
            application=self.app, user=self.owner, conversation=conversation,
            role="assistant", body="The audit found GHOST-QUOTE in the export [1].",
            citations=[{"id": str(self.secret.pk), "title": self.SECRET_TITLE,
                        "excerpt": "GHOST-QUOTE"}],
            sequence=2,
        )
        page = reverse("chat", args=[self.app.pk]) + f"?conversation={conversation.pk}"
        fragment = reverse("chat-message", args=[self.app.pk, answer.pk])
        self.assertContains(self.client.get(page), "GHOST-QUOTE")
        KnowledgeEntry.objects.filter(pk=self.secret.pk).update(access_principals=[])
        for url in (page, fragment):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, "GHOST-QUOTE")
            self.assertNotContains(response, self.SECRET_TITLE)
            self.assertContains(response, "cited a source you can no longer open")
        answer.refresh_from_db()
        self.assertIn("GHOST-QUOTE", answer.body)  # nothing destroyed
        KnowledgeEntry.objects.filter(pk=self.secret.pk).update(
            access_principals=[str(self.owner.pk)]
        )
        self.assertContains(self.client.get(page), "GHOST-QUOTE")

    def test_visible_to_is_the_same_rule_as_permitted(self):
        entries = KnowledgeEntry.objects.filter(application=self.app, active=True)
        self.assertIn(self.secret, entries.visible_to(self.owner))
        self.assertNotIn(self.secret, entries.visible_to(self.viewer))
        self.assertIn(self.open, entries.visible_to(self.viewer))
        self.assertNotIn(self.open, entries.visible_to(None))
        self.assertIn(self.secret, entries.visible_to(permissions.EVERYONE))
        self.assertEqual(entries.hidden_ids(self.viewer), {str(self.secret.pk)})
        # An expired check closes it to the owner too, as `permitted` does.
        later = timezone.now() + timedelta(hours=permissions.EXPIRES_HOURS + 1)
        self.assertNotIn(self.secret, entries.visible_to(self.owner, now=later))
        for entry in entries:
            self.assertEqual(
                entry in entries.visible_to(self.viewer),
                permissions.permitted(entry, self.viewer),
            )

    def test_the_tickets_list_and_a_source_page(self):
        page = reverse("knowledge-detail", args=[self.app.pk, self.secret.pk])
        self.assertContains(self.client.get(reverse("tickets", args=[self.app.pk])), "KAN-1")
        self.assertEqual(self.client.get(page).status_code, 200)
        self.as_viewer()
        listed = self.client.get(reverse("tickets", args=[self.app.pk]))
        self.assertContains(listed, "KAN-2")
        self.assertNotContains(listed, self.SECRET_TITLE)
        # Not found, exactly as a record that does not exist.
        self.assertEqual(self.client.get(page).status_code, 404)
        missing = reverse("knowledge-detail", args=[self.app.pk, self.connector.pk])
        self.assertEqual(self.client.get(missing).status_code, 404)

    def test_the_graph_drawn_and_exported(self):
        self.publish()
        export = reverse("graph", args=[self.app.pk]) + "?format=json"
        self.assertContains(self.client.get(export), self.SECRET_TITLE)
        self.as_viewer()
        for url in (export, reverse("graph", args=[self.app.pk])):
            shown = self.client.get(url)
            self.assertEqual(shown.status_code, 200)
            self.assertNotContains(shown, self.SECRET_TITLE)
            self.assertNotContains(shown, str(self.secret.pk))
        # The version itself is untouched: it is shared by every reader.
        revision = GraphRevision.objects.get(application=self.app)
        self.assertIn(str(self.secret.pk), {s["id"] for s in revision.data["sources"]})

    def test_for_viewer_never_changes_what_it_is_given(self):
        from copy import deepcopy

        from platform_core.graphs import for_viewer

        entries = list(sources_for(self.app.pk))
        data, _ = build_graph(entries, len(entries))
        before = deepcopy(data)
        shown = for_viewer(data, {str(self.secret.pk)})
        self.assertEqual(data, before)
        self.assertNotIn(str(self.secret.pk), {s["id"] for s in shown["sources"]})
        self.assertFalse(
            [n for n in shown["nodes"] if n.get("knowledge_id") == str(self.secret.pk)]
        )
        self.assertFalse(
            [e for e in shown["edges"] if e.get("knowledge_id") == str(self.secret.pk)]
        )
        self.assertIs(for_viewer(data, set()), data)

    def test_check_sources(self):
        url = reverse("source-check", args=[self.app.pk])
        self.assertContains(self.client.get(url), self.SECRET_TITLE)
        self.as_viewer()
        shown = self.client.get(url)
        self.assertEqual(shown.status_code, 200)
        self.assertNotContains(shown, self.SECRET_TITLE)

    def run_about_the_secret(self):
        from platform_core.models import FactoryRun

        return FactoryRun.objects.create(
            application=self.app,
            requested_by=self.owner,
            ticket_external_id="KAN-1",
            ticket_title=self.SECRET_TITLE,
            ticket_url=self.secret.source,
            status="failed",
            finished_at=timezone.now(),
        )

    def test_a_code_factory_run_about_a_hidden_ticket(self):
        run = self.run_about_the_secret()
        page = reverse("run-detail", args=[self.app.pk, run.pk])
        self.assertEqual(self.client.get(page).status_code, 200)
        self.assertContains(self.client.get(reverse("runs", args=[self.app.pk])), "KAN-1")
        self.as_viewer()
        self.assertEqual(self.client.get(page).status_code, 404)
        self.assertNotContains(self.client.get(reverse("runs", args=[self.app.pk])), "KAN-1")

    def test_attention_leaves_out_a_run_about_a_hidden_ticket(self):
        from platform_core.attention import items

        self.run_about_the_secret()
        ApplicationGrant.objects.filter(application=self.app, user=self.viewer).update(
            role="contributor"
        )
        from platform_core.models import FactoryRun

        FactoryRun.objects.update(requested_by=self.viewer)
        named = [item.text for item in items(self.viewer, [self.app])]
        self.assertFalse([text for text in named if "KAN-1" in text])
        FactoryRun.objects.update(requested_by=self.owner)
        self.assertTrue([i.text for i in items(self.owner, [self.app]) if "KAN-1" in i.text])

    def test_the_learned_inbox(self):
        from platform_core.models import LearningCandidate

        run = self.run_about_the_secret()
        LearningCandidate.objects.create(
            application=self.app, kind="change", title=f"KAN-1: {self.SECRET_TITLE}", run=run,
            signal_at=timezone.now(),
        )
        with patch("platform_core.learning.collect"):
            self.assertContains(self.client.get(reverse("learned", args=[self.app.pk])), "KAN-1")
            ApplicationGrant.objects.filter(application=self.app, user=self.viewer).update(
                role="contributor"
            )
            self.as_viewer()
            self.assertNotContains(
                self.client.get(reverse("learned", args=[self.app.pk])), "KAN-1"
            )

    def test_requirement_links_follow_the_reader(self):
        from platform_core.code_knowledge import references

        self.publish()
        revision = GraphRevision.objects.get(application=self.app)
        read = {entry.pk for _, entry, _, _ in references(revision, self.owner)}
        self.assertIn(self.secret.pk, read)
        self.assertNotIn(self.secret.pk, {e.pk for _, e, _, _ in references(revision, self.viewer)})
        # A page everyone shares reads as nobody.
        self.assertNotIn(self.open.pk, {e.pk for _, e, _, _ in references(revision)})

    def test_a_stored_benchmark_never_names_a_listed_record(self):
        from platform_core.benchmark import RESTRICTED_TITLE

        self.publish()
        BenchmarkQuestion.objects.create(
            application=self.app, question="consent export audit", expected="KAN-1"
        )
        run = run_benchmark(self.app, GraphRevision.objects.get(application=self.app))
        cited = [title for result in run.results for title in result["cited"]]
        self.assertTrue(cited)
        self.assertNotIn(self.SECRET_TITLE, cited)
        self.assertIn(RESTRICTED_TITLE, cited)

    def test_the_mcp_fetch_tool(self):
        from platform_core.mcp_tools import ToolError
        from platform_core.mcp_tools import fetch_source as mcp_fetch

        found = mcp_fetch(self.owner, self.app, {"source_id": str(self.secret.pk)})
        self.assertEqual(found["title"], self.SECRET_TITLE)
        with self.assertRaisesMessage(ToolError, "No such source."):
            mcp_fetch(self.viewer, self.app, {"source_id": str(self.secret.pk)})
