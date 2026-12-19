"""A source built from restricted records keeps their restriction (`audience.py`).

Two people with the same role and different source rights: the owner may open
the incident in Jira, the contributor may not. An incident learning quotes that
incident, so accepting it must not be how the contributor comes to read it. The
handover's case (tracker A12-A14): provenance, visibility, what is retrieved from
it, history, revocation, records that can no longer be found, and the one way a
wider audience is allowed - a reviewed, redacted text a second owner approves.
"""

import importlib
import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.apps import apps as django_apps
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import QuerySet
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from platform_core import audience, learning, permissions
from platform_core.agent_runtime.tools import fetch_source
from platform_core.graph_ai import graph_citations
from platform_core.graphs import build_graph, sources_for
from platform_core.models import (
    ApplicationGrant,
    AudienceRequest,
    AuditEvent,
    BenchmarkQuestion,
    ChatConversation,
    ChatMessage,
    GraphRevision,
    KnowledgeEntry,
    LearningCandidate,
    OrganizationMember,
    SourceOrigin,
    TriageHypothesis,
    TriageRun,
    TriageVerdict,
    User,
)
from platform_core.workbench import add_knowledge, retrieve

from . import test_documents, test_learning

#: Words only the restricted incident says.
MARKER = "Northgate payroll export"
CAUSE = "Consent cache rollout"


class Fixture:
    """One confirmed cause for an incident only `owner` may open."""

    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        self.organization = self.app.product.portfolio.organization
        self.contributor = self.member("contributor", "contributor")
        self.second = self.member("second-owner", "owner")
        self.incident = self.record("INC0042", f"INC0042 {MARKER} failed",
                                    f"{MARKER} failed at 09:00 for clinic Northgate.")
        self.cause = self.record("CHG0007", CAUSE, "The consent cache was rolled out at 08:50.")
        self.restrict(self.incident, self.owner, self.second)

    def member(self, name, role):
        user = User.objects.create_user(name)
        OrganizationMember.objects.create(organization=self.organization, user=user)
        ApplicationGrant.objects.create(application=self.app, user=user, role=role)
        return user

    def record(self, key, title, body):
        return add_knowledge(
            self.owner, self.app.pk, title, body, source=f"https://acme.atlassian.net/browse/{key}"
        )

    def restrict(self, entry, *people, checked=None):
        KnowledgeEntry.objects.filter(pk=entry.pk).update(
            access_principals=[str(person.pk) for person in people],
            access_checked_at=checked or timezone.now(),
        )

    def confirmed(self):
        run = TriageRun.objects.create(
            application=self.app, incident=self.incident, requested_by=self.owner,
            incident_digest=self.incident.digest, pack_digest="p",
            evidence=[
                {"id": str(self.cause.pk), "digest": self.cause.digest, "kind": "change",
                 "title": self.cause.title, "excerpt": self.cause.content, "as_of": ""}
            ],
        )
        hypothesis = TriageHypothesis.objects.create(
            run=run, rank=1, statement=f"The rollout broke the {MARKER}.", next_step="Roll back",
            citations=[{"id": str(self.cause.pk), "quote": self.cause.content}],
        )
        return TriageVerdict.objects.create(
            hypothesis=hypothesis, user=self.owner, verdict="accepted",
            note="Rolled back at 09:40.", actual_cause=self.cause, confirmed_at=timezone.now(),
        )

    def accepted(self):
        """The learning, accepted by the owner, who may open what it was built from."""
        self.confirmed()
        learning.collect(self.app)
        candidate = LearningCandidate.objects.get(kind="incident")
        return learning.accept(self.owner, self.app.pk, candidate.pk).entry

    def publish_graph(self):
        entries = list(sources_for(self.app.pk))
        data, quality = build_graph(entries, len(entries))
        GraphRevision.objects.filter(application=self.app).update(published_at=None)
        number = GraphRevision.objects.filter(application=self.app).count() + 1
        return GraphRevision.objects.create(
            application=self.app, number=number, fingerprint=f"f{number}", data=data,
            quality=quality, published_at=timezone.now(),
        )

    def sees(self, user, entry):
        return KnowledgeEntry.objects.filter(pk=entry.pk).visible_to(user).exists()


@override_settings(
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
)
class InheritedAudienceTests(Fixture, TestCase):
    def test_the_person_who_could_not_open_the_incident_cannot_read_what_it_became(self):
        entry = self.accepted()
        self.assertTrue(self.sees(self.owner, entry))
        self.assertFalse(self.sees(self.contributor, entry))
        self.assertFalse(self.sees(self.viewer, entry))
        self.assertFalse(self.sees(None, entry))

    def test_nothing_downstream_hands_it_on(self):
        entry = self.accepted()
        self.publish_graph()
        question = f"Why did the {MARKER} fail?"
        for user, allowed in ((self.owner, True), (self.contributor, False)):
            with self.subTest(user=user.username):
                graph = json.dumps(graph_citations(self.app.pk, question, user=user))
                keyword = {str(found.pk) for _, found, _ in retrieve(self.app, question, user)}
                scope = SimpleNamespace(user_id=user.pk, app_id=self.app.pk)
                fetched = fetch_source(scope, {"source_id": str(entry.pk)}).text
                self.assertEqual(str(entry.pk) in graph, allowed)
                self.assertEqual(str(entry.pk) in keyword, allowed)
                self.assertEqual(MARKER in fetched, allowed)
                self.client.force_login(user)
                for url in (
                    reverse("knowledge-detail", args=[self.app.pk, entry.pk]),
                    reverse("graph", args=[self.app.pk]) + "?format=json",
                ):
                    body = self.client.get(url).content.decode()
                    self.assertEqual(MARKER in body, allowed, url)

    def test_losing_the_incident_loses_the_learning_at_once(self):
        entry = self.accepted()
        permissions.revoke(self.incident.pk, str(self.owner.pk))
        self.assertFalse(self.sees(self.owner, entry))
        self.assertTrue(self.sees(self.second, entry))

    def test_an_answer_that_cited_it_is_withheld_after_revocation(self):
        entry = self.accepted()
        conversation = ChatConversation.objects.create(
            application=self.app, user=self.owner, title="t"
        )
        ChatMessage.objects.create(
            application=self.app, user=self.owner, conversation=conversation, role="user",
            body="What broke?", sequence=1,
        )
        ChatMessage.objects.create(
            application=self.app, user=self.owner, conversation=conversation, role="assistant",
            body=f"The {MARKER} broke [1].", status="complete", sequence=2,
            citations=[{"id": str(entry.pk), "title": entry.title, "digest": entry.digest,
                        "excerpt": f"{MARKER} failed"}],
        )
        self.client.force_login(self.owner)
        url = f"{reverse('chat', args=[self.app.pk])}?conversation={conversation.pk}"
        self.assertIn(f"The {MARKER} broke", self.client.get(url).content.decode())
        permissions.revoke(self.incident.pk, str(self.owner.pk))
        self.assertNotIn(f"The {MARKER} broke", self.client.get(url).content.decode())

    def test_a_record_that_is_gone_closes_it_and_one_everyone_could_open_does_not(self):
        entry = self.accepted()
        # The cause had no list: its going says nothing about who may read this.
        TriageVerdict.objects.all().update(actual_cause=None)
        TriageRun.objects.all().delete()
        self.cause.delete()
        self.assertTrue(self.sees(self.owner, entry))
        self.incident.delete()
        self.assertFalse(self.sees(self.owner, entry))
        self.assertEqual(entry.origins.get(listed=True).origin_id, None)

    def test_a_retired_record_closes_it_when_its_check_expires(self):
        entry = self.accepted()
        KnowledgeEntry.objects.filter(pk=self.incident.pk).update(active=False)
        self.assertTrue(self.sees(self.owner, entry))
        self.restrict(
            self.incident, self.owner,
            checked=timezone.now() - timedelta(hours=permissions.EXPIRES_HOURS, minutes=1),
        )
        self.assertFalse(self.sees(self.owner, entry))

    def test_a_reimported_record_is_followed_to_its_new_row(self):
        entry = self.accepted()
        KnowledgeEntry.objects.filter(pk=self.incident.pk).update(active=False)
        again = self.record("INC0042", f"INC0042 {MARKER} failed", "Edited in the source.")
        KnowledgeEntry.objects.filter(pk=again.pk).update(
            access_principals=[str(self.owner.pk)], access_checked_at=None
        )
        # Unchecked since it changed: closed, as the ticket itself is.
        self.assertFalse(self.sees(self.owner, entry))
        permissions.publish(again.pk, {str(self.second.pk)}, timezone.now())
        self.assertTrue(self.sees(self.second, entry))
        self.assertFalse(self.sees(self.owner, entry))

    def test_switching_enforcement_on_closes_what_was_written_before_it(self):
        KnowledgeEntry.objects.update(access_principals=None, access_checked_at=None)
        entry = self.accepted()
        self.assertTrue(self.sees(self.contributor, entry))
        KnowledgeEntry.objects.filter(pk=self.incident.pk).update(access_principals=[])
        self.assertFalse(self.sees(self.contributor, entry))
        self.assertFalse(self.sees(self.owner, entry))

    def test_a_record_restricted_from_ai_restricts_what_it_became(self):
        entry = self.accepted()
        KnowledgeEntry.objects.filter(pk=self.incident.pk).update(sensitivity="restricted")
        entry.refresh_from_db()
        self.assertEqual(entry.sensitivity, "restricted")
        # Lifting it there while the incident stays restricted would undo it.
        self.client.force_login(self.owner)
        url = reverse("knowledge-detail", args=[self.app.pk, entry.pk])
        self.client.post(url, {"action": "unrestrict"})
        entry.refresh_from_db()
        self.assertEqual(entry.sensitivity, "restricted")
        # And lifting it on the incident does not lift it here by itself.
        KnowledgeEntry.objects.filter(pk=self.incident.pk).update(sensitivity="standard")
        entry.refresh_from_db()
        self.assertEqual(entry.sensitivity, "restricted")
        self.client.post(url, {"action": "unrestrict"})
        entry.refresh_from_db()
        self.assertEqual(entry.sensitivity, "standard")

    def test_access_lost_between_opening_the_inbox_and_accepting_is_refused(self):
        self.confirmed()
        learning.collect(self.app)
        candidate = LearningCandidate.objects.get(kind="incident")
        self.client.force_login(self.owner)
        page = self.client.get(reverse("learned", args=[self.app.pk])).content.decode()
        self.assertIn(MARKER, page)
        self.assertIn("2 of 4 members will be able to read it", " ".join(page.split()))
        permissions.revoke(self.incident.pk, str(self.owner.pk))
        self.assertEqual(
            self.client.post(
                reverse("learned", args=[self.app.pk]),
                {"candidate": candidate.pk, "action": "accept"},
            ).status_code,
            403,
        )
        with self.assertRaises(PermissionDenied):
            learning.accept(self.owner, self.app.pk, candidate.pk)
        candidate.refresh_from_db()
        self.assertEqual(candidate.state, "open")
        self.assertFalse(KnowledgeEntry.objects.filter(source__startswith="learned://").exists())

    def test_a_candidate_naming_hidden_evidence_is_hidden(self):
        # The incident and its cause are open; only what triage cited is not.
        KnowledgeEntry.objects.filter(pk=self.incident.pk).update(access_principals=None)
        private = self.record("SEC-9", "SEC-9 Vault rotation failed", "The vault token expired.")
        self.restrict(private, self.owner)
        verdict = self.confirmed()
        TriageHypothesis.objects.filter(pk=verdict.hypothesis_id).update(
            citations=[{"id": str(private.pk), "quote": "The vault token expired."}]
        )
        learning.collect(self.app)
        candidate = LearningCandidate.objects.get(kind="incident")
        self.assertIn("SEC-9", candidate.body)
        for user, allowed in ((self.owner, True), (self.contributor, False)):
            self.client.force_login(user)
            page = self.client.get(reverse("learned", args=[self.app.pk])).content.decode()
            self.assertEqual("SEC-9" in page, allowed, user.username)

    def test_the_count_on_the_tab_is_the_readers(self):
        self.accepted()
        self.assertEqual(learning.learned_entries(self.app, self.owner), 1)
        self.assertEqual(learning.learned_entries(self.app, self.contributor), 0)
        self.assertEqual(learning.learned_entries(self.app), 0)

    def test_a_test_question_about_a_hidden_record_is_not_shown_to_those_kept_from_it(self):
        BenchmarkQuestion.objects.create(
            application=self.app, question=f"Why did the {MARKER} fail?", expected="INC0042",
            created_by=self.owner,
        )
        url = reverse("graph-benchmark", args=[self.app.pk])
        for user, allowed in ((self.owner, True), (self.contributor, False)):
            self.client.force_login(user)
            self.assertEqual(MARKER in self.client.get(url).content.decode(), allowed)
            self.assertEqual(
                MARKER in self.client.get(url + "?download=json").content.decode(), allowed
            )

    def test_the_maintenance_pass_puts_right_a_write_that_said_nothing(self):
        entry = self.accepted()
        # As a release before this one, or a restore, would write it.
        QuerySet(KnowledgeEntry).filter(pk=entry.pk).update(access_principals=None)
        self.assertEqual(audience.wider_than_records(), [entry.pk])
        with patch.object(audience, "_last_reconcile", None):
            self.assertTrue(audience.recompute_if_due())
            self.assertFalse(audience.recompute_if_due())
        self.assertEqual(audience.wider_than_records(), [])
        self.assertFalse(self.sees(self.contributor, entry))

    def test_a_learning_the_release_before_accepted_is_closed_by_the_migration(self):
        entry = self.accepted()
        SourceOrigin.objects.all().delete()
        KnowledgeEntry.objects.filter(pk=entry.pk).update(access_principals=None)
        module = importlib.import_module(
            "platform_core.migrations.0135_learned_sources_keep_their_audience"
        )
        module.keep(django_apps, None)
        entry.refresh_from_db()
        self.assertEqual(
            set(entry.access_principals), {str(self.owner.pk), str(self.second.pk)}
        )
        self.assertEqual(entry.origins.count(), 2)
        self.assertEqual(audience.wider_than_records(), [])

    def test_a_change_record_keeps_its_tickets_audience(self):
        run = test_learning.LearningTests.delivered(self)
        run.ticket_url = self.incident.source
        run.ticket_external_id, run.ticket_title = "INC0042", MARKER
        run.save()
        learning.collect(self.app)
        candidate = LearningCandidate.objects.get(kind="change")
        entry = learning.accept(self.owner, self.app.pk, candidate.pk).entry
        self.assertTrue(self.sees(self.owner, entry))
        self.assertFalse(self.sees(self.contributor, entry))


@override_settings(
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
)
class WiderAudienceTests(Fixture, TestCase):
    """Every member may read it only as a reviewed text a second owner approved."""

    SAFE = ("A consent cache rollout broke an export",
            "A rollout of the consent cache stopped an export. Rolling it back fixed it.")

    def setUp(self):
        super().setUp()
        self.entry = self.accepted()

    def seen(self, entry=None):
        entry = entry or self.entry
        return audience.basis(entry, audience.links_of(entry))

    def ask(self, user=None, text=SAFE, **kwargs):
        return audience.ask(
            user or self.owner, self.app.pk, self.entry.pk, *text, "Everyone rolls these out.",
            kwargs.pop("seen", None) or self.seen(), **kwargs,
        )

    def test_asking_changes_nobodys_access_and_a_second_owner_approves(self):
        request = self.ask()
        self.assertEqual(request.gains, 2)
        self.assertFalse(self.sees(self.contributor, self.entry))
        done = audience.decide(self.second, self.app.pk, request.pk, True, self.seen())
        self.assertEqual(done.state, "approved")
        shown = done.published
        self.assertNotEqual(shown.pk, self.entry.pk)
        self.assertTrue(self.sees(self.contributor, shown))
        self.assertNotIn(MARKER, shown.content)
        # What it replaced keeps its readers, wherever an old version still holds it.
        self.entry.refresh_from_db()
        self.assertFalse(self.entry.active)
        self.assertFalse(self.sees(self.contributor, self.entry))
        self.assertEqual(LearningCandidate.objects.get(kind="incident").entry_id, shown.pk)
        # A record losing a reader later does not close what was approved...
        permissions.revoke(self.incident.pk, str(self.owner.pk))
        self.assertTrue(self.sees(self.contributor, shown))
        self.assertEqual(audience.wider_than_records(), [])
        # ...and Git, which knows no members, still never gets it.
        from platform_core.mirror import shareable

        self.assertEqual(shareable(self.app.pk, [shown.pk])[0], {})

    def test_a_reader_is_never_told_how_many_records_are_hidden(self):
        """A10's rule, version 2: that some are hidden can be told, "not what or how many".
        The page used to say "Written from 2 records" and "1 you cannot open"."""
        request = self.ask()
        shown = audience.decide(
            self.second, self.app.pk, request.pk, True, self.seen()
        ).published
        url = reverse("knowledge-detail", args=[self.app.pk, shown.pk])
        self.client.force_login(self.viewer)
        panel = self.client.get(url).context["audience"]
        self.assertEqual((len(panel["records"]), panel["withheld"]), (1, 1))
        page = self.client.get(url)
        self.assertContains(page, self.cause.title)
        self.assertContains(page, "records you cannot open")
        self.assertNotContains(page, "Written from 2 record")
        self.assertNotContains(page, "1 you cannot open")
        # Who may open every record still reads the whole count.
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(url), "Written from 2 records")

    def test_whoever_asked_cannot_approve_even_where_one_person_may_review_a_change(self):
        request = self.ask()
        with override_settings(ALLOW_SELF_APPROVAL=True), self.assertRaises(ValidationError):
            audience.decide(self.owner, self.app.pk, request.pk, True, self.seen())
        request.refresh_from_db()
        self.assertEqual(request.state, "pending")
        self.assertFalse(self.sees(self.contributor, self.entry))

    def test_only_an_owner_who_may_open_every_record_decides(self):
        request = self.ask()
        kept_out = self.member("third-owner", "owner")
        with self.assertRaises(KnowledgeEntry.DoesNotExist):
            audience.decide(kept_out, self.app.pk, request.pk, True, self.seen())
        reader = self.member("reading-contributor", "contributor")
        permissions.publish(
            self.incident.pk,
            {str(self.owner.pk), str(self.second.pk), str(reader.pk)}, timezone.now(),
        )
        with self.assertRaises(PermissionDenied):
            audience.decide(reader, self.app.pk, request.pk, True, self.seen())

    def test_a_revocation_between_asking_and_approving_makes_it_out_of_date(self):
        request = self.ask()
        seen = self.seen()
        permissions.revoke(self.incident.pk, str(self.owner.pk))
        done = audience.decide(self.second, self.app.pk, request.pk, True, seen)
        self.assertEqual(done.state, "stale")
        self.assertIsNone(done.published_id)
        self.assertFalse(self.sees(self.contributor, self.entry))

    def test_a_revocation_between_opening_the_page_and_asking_is_refused(self):
        seen = self.seen()
        permissions.revoke(self.incident.pk, str(self.second.pk))
        with self.assertRaisesMessage(ValidationError, "has changed since"):
            self.ask(seen=seen)
        self.assertFalse(AudienceRequest.objects.exists())

    def test_what_the_rules_find_must_be_read_and_personal_data_is_refused(self):
        text = (
            "INC0042 again",
            f"{MARKER} failed at 09:00 for clinic Northgate. Ask second-owner.",
        )
        with self.assertRaisesMessage(ValidationError, "still says something"):
            self.ask(text=text)
        request = self.ask(text=text, acknowledged=True)
        self.assertEqual(request.findings, {"key": 1, "phrase": 1, "quotation": 1, "person": 1})
        audience.take_back(self.owner, self.app.pk, request.pk)
        with self.assertRaisesMessage(ValidationError, "personal data"):
            self.ask(text=("Safe title", "Write to pat@example.com about it."), acknowledged=True)

    def test_the_first_draft_takes_out_titles_and_keys(self):
        rows = audience.restricted_rows(self.entry)
        draft = audience.redacted(self.entry.content, rows)
        self.assertNotIn(f"INC0042 {MARKER} failed", draft)
        self.assertIn(audience.REDACTED, draft)
        # Nor what triage wrote from the title: "the Northgate payroll export".
        self.assertNotIn(MARKER, draft)
        self.assertNotIn("INC0042", draft)
        # Two words in common, or joining words, are not the title.
        self.assertEqual(audience.title_runs("The payroll export ran.", rows[0].title), [])
        self.assertEqual(audience.title_runs("it is in the log", "Nothing is in the queue"), [])

    def test_taking_it_back_gives_it_its_records_audience_again(self):
        request = self.ask()
        done = audience.decide(self.second, self.app.pk, request.pk, True, self.seen())
        with self.assertRaises(PermissionDenied):
            audience.take_back(self.contributor, self.app.pk, request.pk)
        audience.take_back(self.second, self.app.pk, request.pk)
        self.assertFalse(self.sees(self.contributor, done.published))
        self.assertTrue(self.sees(self.owner, done.published))

    def test_the_page_works_as_plain_forms_and_every_step_is_audited_without_words(self):
        url = reverse("source-audience", args=[self.app.pk, self.entry.pk])
        self.client.force_login(self.contributor)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.owner)
        page = self.client.get(url)
        self.assertContains(page, "Would gain it")
        self.client.post(url, {
            "action": "ask", "basis": page.context["basis"], "title": self.SAFE[0],
            "text": self.SAFE[1], "reason": "Everyone rolls these out.",
        })
        request = AudienceRequest.objects.get()
        # The one who asked is offered no approval; the second owner is.
        self.assertNotContains(self.client.get(url), 'value="approve"')
        self.client.force_login(self.second)
        self.assertContains(self.client.get(reverse("learned", args=[self.app.pk])), url)
        page = self.client.get(url)
        self.assertContains(page, 'value="approve"')
        answer = self.client.post(url, {
            "action": "approve", "request": request.pk, "basis": page.context["basis"],
        })
        request.refresh_from_db()
        self.assertEqual(request.state, "approved")
        self.assertRedirects(
            answer, reverse("knowledge-detail", args=[self.app.pk, request.published_id])
        )
        self.client.force_login(self.viewer)
        detail = self.client.get(
            reverse("knowledge-detail", args=[self.app.pk, request.published_id])
        )
        self.assertContains(detail, "Every member may read it")
        self.assertNotContains(detail, MARKER)
        events = AuditEvent.objects.filter(action__startswith="learning.audience_")
        self.assertEqual(
            sorted(events.values_list("action", flat=True)),
            ["learning.audience_approved", "learning.audience_asked"],
        )
        self.assertNotIn(MARKER, json.dumps(list(events.values_list("details", flat=True))))

    def test_a_retracted_verdict_retires_what_was_published_and_ends_a_request(self):
        request = self.ask()
        TriageVerdict.objects.all().delete()
        learning.withdraw(self.app)
        request.refresh_from_db()
        self.assertEqual(request.state, "withdrawn")
        self.entry.refresh_from_db()
        self.assertFalse(self.entry.active)
