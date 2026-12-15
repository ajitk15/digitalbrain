"""Stale sources as assigned work, what rests on one, handover, and time saved.

Each figure is checked against fixtures counted by hand, for a reader whose
source system hides a record, with duplicates, and with nothing to judge by.
"""

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.http import Http404
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from platform_core import stewardship, value
from platform_core.graphs import build_graph, sources_for
from platform_core.models import (
    Application,
    ApplicationFeature,
    ApplicationGrant,
    AuditEvent,
    BenchmarkQuestion,
    ChangePlan,
    ChatConversation,
    ChatMessage,
    Document,
    FactoryRun,
    GraphRevision,
    KnowledgeEntry,
    OrganizationMember,
    SourceReview,
    TaskBaseline,
    TriageHypothesis,
    TriageRun,
    TriageVerdict,
    User,
)
from platform_core.workbench import add_knowledge

from . import test_documents


def main(response):
    """The page without its navigation: an organization's administrator sees the
    names of applications they cannot open in the tree, marked "No access"."""
    return response.content.decode().split("<main", 1)[1]


OLD = timedelta(days=stewardship.REVIEW_DAYS + 20)


@override_settings(
    DOCUMENT_AUTO_CONVERT=False,
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class Base(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        self.now = timezone.now()
        self.writer = self.person("writer", "contributor")
        self.url = reverse("knowledge-health", args=[self.app.pk])
        self.client.force_login(self.owner)

    def person(self, name, role, app=None):
        user, created = User.objects.get_or_create(username=name)
        app = app or self.app
        if created:
            OrganizationMember.objects.create(
                organization=app.product.portfolio.organization, user=user
            )
        ApplicationGrant.objects.create(application=app, user=user, role=role)
        return user

    def document(self, title, text="Some text.", age=OLD, author=None):
        document = Document.objects.create(
            application=self.app, uploaded_by=author or self.owner, name=f"{title}.md", size=1,
            sha256="0" * 64, status="ready",
        )
        entry = add_knowledge(author or self.owner, self.app.pk, title, text, document=document)
        KnowledgeEntry.objects.filter(pk=entry.pk).update(created_at=self.now - age)
        return entry

    def hide(self, entry, *allowed):
        KnowledgeEntry.objects.filter(pk=entry.pk).update(
            access_principals=[str(user.pk) for user in allowed], access_checked_at=self.now
        )

    def publish(self):
        entries = list(sources_for(self.app.pk))
        data, quality = build_graph(entries, len(entries))
        return GraphRevision.objects.create(
            application=self.app, number=1, fingerprint="f", data=data, quality=quality,
            published_at=self.now,
        )

    def second_application(self, name="Second", role="owner"):
        app = Application.objects.create(name=name, slug=name.lower(), product=self.app.product)
        ApplicationGrant.objects.create(application=app, user=self.owner, role=role)
        return app


class StaleSourceTests(Base):
    def due_on(self, days=7):
        return timezone.localdate() + timedelta(days=days)

    def titles(self, user):
        return [row["entry"].title for row in stewardship.stale(self.app, user)]

    def test_only_old_unconfirmed_documents_are_due_oldest_first(self):
        self.document("Old")
        self.document("Older", age=OLD * 2)
        self.document("New", age=timedelta(days=3))
        ticket = add_knowledge(self.owner, self.app.pk, "OPS-1", "A ticket",
                               source="https://team.atlassian.net/browse/OPS-1")
        KnowledgeEntry.objects.filter(pk=ticket.pk).update(created_at=self.now - OLD)
        self.assertEqual(self.titles(self.owner), ["Older", "Old"])

    def test_it_is_assigned_shown_to_them_and_ended_by_their_word(self):
        entry = self.document("Old")
        due = self.due_on()
        response = self.client.post(self.url, {
            "action": "assign", "entry": entry.pk, "assigned_to": "writer", "due_on": due,
        })
        self.assertRedirects(response, self.url + "#stale", fetch_redirect_response=False)
        row = stewardship.stale(self.app, self.writer)[0]
        self.assertTrue(row["mine"])
        self.assertEqual(row["due_on"], due)

        self.client.force_login(self.writer)
        home = self.client.get(reverse("application", args=[self.app.pk]))
        self.assertContains(home, f"1 source to check, due {due:%d %b}")
        self.assertContains(self.client.get(reverse("dashboard")), "1 source to check")
        self.client.post(self.url, {"action": "confirm", "entry": entry.pk})
        self.assertEqual(self.titles(self.writer), [])
        self.assertNotContains(
            self.client.get(reverse("application", args=[self.app.pk])), "source to check"
        )
        review = SourceReview.objects.get(entry=entry)
        self.assertEqual(review.confirmed_by, self.writer)
        self.assertEqual(
            list(AuditEvent.objects.filter(action__startswith="knowledge.review_")
                 .order_by("created_at").values_list("action", "actor__username")),
            [("knowledge.review_assigned", "owner"), ("knowledge.review_confirmed", "writer")],
        )

    def test_a_confirmation_ages_like_the_source_did(self):
        entry = self.document("Old")
        stewardship.confirm(self.owner, self.app.pk, entry.pk)
        self.assertEqual(self.titles(self.owner), [])
        SourceReview.objects.update(confirmed_at=self.now - OLD)
        self.assertEqual(self.titles(self.owner), ["Old"])

    def test_assigning_again_moves_it_and_a_replacement_ends_it(self):
        entry = self.document("Old")
        stewardship.assign(self.owner, self.app.pk, entry.pk, "writer", self.due_on())
        stewardship.assign(self.owner, self.app.pk, entry.pk, "owner", self.due_on(3))
        self.assertEqual(SourceReview.objects.filter(entry=entry).count(), 1)
        self.assertEqual(stewardship.stale(self.app, self.owner)[0]["assigned_to"], self.owner)
        KnowledgeEntry.objects.filter(pk=entry.pk).update(active=False)
        self.assertEqual(self.titles(self.owner), [])
        home = self.client.get(reverse("application", args=[self.app.pk]))
        self.assertNotContains(home, "source to check")

    def test_it_is_given_only_to_somebody_who_can_act_on_it(self):
        entry = self.document("Old")
        stranger = User.objects.create_user("stranger")
        for name in (self.viewer.username, stranger.username, "nobody", ""):
            with self.subTest(name=name), self.assertRaises(ValidationError):
                stewardship.assign(self.owner, self.app.pk, entry.pk, name, self.due_on())
        for due in (None, self.due_on(-1), self.due_on(400)):
            with self.subTest(due=due), self.assertRaises(ValidationError):
                stewardship.assign(self.owner, self.app.pk, entry.pk, "writer", due)
        fresh = self.document("New", age=timedelta(days=1))
        with self.assertRaises(ValidationError):  # Its list would never show it.
            stewardship.assign(self.owner, self.app.pk, fresh.pk, "writer", self.due_on())
        self.hide(entry, self.owner)
        with self.assertRaises(ValidationError):
            stewardship.assign(self.owner, self.app.pk, entry.pk, "writer", self.due_on())
        with self.assertRaises(Http404):
            stewardship.confirm(self.writer, self.app.pk, entry.pk)
        self.assertFalse(SourceReview.objects.exists())

    def test_access_lost_since_leaves_it_with_nobody(self):
        entry = self.document("Old")
        stewardship.assign(self.owner, self.app.pk, entry.pk, "writer", self.due_on())
        ApplicationGrant.objects.filter(user=self.writer).update(role="viewer")
        row = stewardship.stale(self.app, self.owner)[0]
        self.assertIsNone(row["assigned_to"])
        self.assertTrue(row["lapsed"])
        self.assertContains(self.client.get(self.url), "can no longer change it")

    def test_a_hidden_source_is_nobodys_row_count_or_task(self):
        entry = self.document("Private runbook")
        stewardship.assign(self.owner, self.app.pk, entry.pk, "writer", self.due_on())
        self.hide(entry, self.owner)
        self.client.force_login(self.writer)
        page = self.client.get(self.url)
        self.assertNotContains(page, "Private runbook")
        self.assertContains(page, "No document is due a check.")
        self.assertNotContains(
            self.client.get(reverse("application", args=[self.app.pk])), "source to check"
        )
        self.assertEqual(
            self.client.get(reverse("source-impact", args=[self.app.pk, entry.pk])).status_code,
            404,
        )

    def test_a_viewer_reads_and_changes_nothing(self):
        entry = self.document("Old")
        self.app.grants.filter(user=self.viewer).update(role="viewer")
        self.client.force_login(self.viewer)
        page = self.client.get(self.url)
        self.assertContains(page, "Old")
        for hidden in ("Still correct", "Assign</summary>", "Ready to hand over", "Record timing"):
            self.assertNotContains(page, hidden)
        for action in ("assign", "confirm"):
            response = self.client.post(self.url, {
                "action": action, "entry": entry.pk, "assigned_to": "writer",
                "due_on": self.due_on(),
            })
            self.assertEqual(response.status_code, 403, action)
        self.assertEqual(
            self.client.post(self.url, {"action": "baseline", "task": "question"}).status_code, 403
        )

    def test_another_applications_source_is_not_found(self):
        other = self.second_application()
        entry = self.document("Old")
        for action in ("assign", "confirm"):
            response = self.client.post(
                reverse("knowledge-health", args=[other.pk]),
                {"action": action, "entry": entry.pk, "assigned_to": "owner",
                 "due_on": self.due_on()},
            )
            self.assertEqual(response.status_code, 404)
        self.assertEqual(
            self.client.get(reverse("source-impact", args=[other.pk, entry.pk])).status_code, 404
        )
        self.assertEqual(
            self.client.post(self.url, {"action": "confirm", "entry": "x"}).status_code, 404
        )

    def test_offboarding_hands_the_work_on(self):
        from platform_core.offboarding import offboard

        entry = self.document("Old")
        leaver = self.person("leaver", "owner")
        stewardship.assign(self.owner, self.app.pk, entry.pk, "leaver", self.due_on())
        admin = User.objects.create_user("admin", is_platform_admin=True)
        offboard(admin, leaver.pk, "writer")
        self.assertEqual(SourceReview.objects.get(entry=entry).assigned_to, self.writer)


class ImpactTests(Base):
    def test_what_rests_on_a_source(self):
        rules = self.document("Business rules", "# Rules\n\n## BR-05 Consent\n\nBR-05: ask first.")
        citing = self.document("Runbook", "# Steps\n\nFollow BR-05 before exporting.")
        self.document("Other", "# Other\n\nNothing about it.")
        secret = self.document("Secret", "# Secret\n\nBR-05 is ignored here.")
        self.hide(secret, self.owner)
        BenchmarkQuestion.objects.create(application=self.app, question="Who consents?",
                                         expected="business rules")
        BenchmarkQuestion.objects.create(application=self.app, question="Else?", expected="runbook")
        self.publish()
        found = stewardship.source_impact(self.app, rules, self.owner)
        self.assertEqual(found.version, 1)
        self.assertGreater(found.quoted, 0)
        self.assertEqual(found.defines, ["BR-05"])
        self.assertEqual([r["entry"].title for r in found.cited_by], ["Runbook", "Secret"])
        self.assertEqual([q.question for q in found.questions], ["Who consents?"])
        # For somebody the source system hides one from, it is not named or counted.
        mine = stewardship.source_impact(self.app, rules, self.writer)
        self.assertEqual([r["entry"].title for r in mine.cited_by], ["Runbook"])
        # Retired since the version was published: no longer rests on it.
        KnowledgeEntry.objects.filter(pk=citing.pk).update(active=False)
        self.assertEqual(stewardship.source_impact(self.app, rules, self.writer).cited_by, [])
        page = self.client.get(reverse("source-impact", args=[self.app.pk, rules.pk]))
        self.assertContains(page, "It defines BR-05.")

    def incident(self, app, number, component):
        title = f"Incident {number}"
        return add_knowledge(
            self.owner, app.pk, title,
            f"{title}\n\nType: Incident\nNumber: INC{number:07}\nState: New\nService: Orders\n"
            f"CI: {component}\n\nIt stopped.",
            source=f"https://acme.service-now.com/nav_to.do?uri=incident.do%3Fsys_id%3D{number}",
        )

    def test_a_component_is_read_across_only_the_applications_a_person_may_open(self):
        second, third = self.second_application("Second"), self.second_application("Third")
        self.incident(self.app, 1, "carepath-api")
        hidden = self.incident(self.app, 2, "carepath-api")
        self.incident(second, 3, "carepath_api")
        self.incident(second, 4, "carepath-api-green")
        self.incident(third, 5, "carepath-api")

        def named(user):
            rows, more = stewardship.component_impact(user, "CarePath API")
            self.assertEqual(more, 0)
            return {row["application"].name: {label: [n.entry.title for n in nodes]
                                              for label, nodes, _ in row["kinds"]}
                    for row in rows}

        self.assertEqual(named(self.owner), {
            self.app.name: {"Incidents": ["Incident 1", "Incident 2"]},
            "Second": {"Incidents": ["Incident 3"]},
            "Third": {"Incidents": ["Incident 5"]},
        })
        # Withdrawn access, a feature switched off and a hidden record each narrow it.
        ApplicationGrant.objects.filter(application=third, user=self.owner).delete()
        ApplicationFeature.objects.create(application=second, key="service_ops", enabled=False)
        self.hide(hidden, self.writer)
        self.assertEqual(named(self.owner), {self.app.name: {"Incidents": ["Incident 1"]}})
        self.assertEqual(named(User.objects.create_user("outsider")), {})
        page = self.client.get(reverse("component-impact"), {"q": "carepath-api"})
        self.assertContains(page, "Incident 1")
        self.assertNotContains(page, "Incident 2")
        self.assertNotIn("Third", main(page))

    def test_a_component_only_hidden_records_name_is_not_said_to_be_there(self):
        self.hide(self.incident(self.app, 1, "secret-db"), self.writer)
        page = self.client.get(reverse("component-impact"), {"q": "secret-db"})
        self.assertContains(page, "No application you can open names")


class HandoverTests(Base):
    def checks(self):
        return {c.key: c for c in stewardship.handover(self.app, self.owner)}

    def test_nothing_to_judge_is_unknown_never_passed(self):
        found = self.checks()
        for key in ("current", "authors", "orphans", "stale", "runbook", "design"):
            self.assertIsNone(found[key].ok, key)
        self.assertFalse(found["owners"].ok)
        self.assertNotIn("schedules", found)

    def test_each_check_is_what_the_records_say(self):
        for number in range(3):
            self.document(f"Note {number}", age=timedelta(days=1))
        found = self.checks()
        self.assertFalse(found["authors"].ok)
        self.assertEqual(found["authors"].detail, "3 of 3 were added by one person")
        self.assertTrue(found["orphans"].ok)
        self.assertTrue(found["stale"].ok)
        self.assertFalse(found["runbook"].ok)

        self.document("Written by another", author=self.writer)
        self.person("second", "owner")
        KnowledgeEntry.objects.filter(title="Note 0").update(document_type="runbook")
        found = self.checks()
        self.assertTrue(found["owners"].ok)
        self.assertTrue(found["authors"].ok)  # 3 of 4 is under four fifths
        self.assertFalse(found["stale"].ok)
        self.assertTrue(found["runbook"].ok)
        ApplicationGrant.objects.filter(user=self.writer).delete()
        self.assertFalse(self.checks()["orphans"].ok)

    def test_only_an_owner_sees_it(self):
        self.assertContains(self.client.get(self.url), "Ready to hand over")
        self.client.force_login(self.writer)
        self.assertNotContains(self.client.get(self.url), "Ready to hand over")


class TimeSavedTests(Base):
    def ask(self, question, rating="helpful", user=None, age=timedelta(days=1), status="complete"):
        user = user or self.owner
        talk = ChatConversation.objects.create(application=self.app, user=user, title="t")
        common = {"conversation": talk, "application": self.app, "user": user}
        ChatMessage.objects.create(**common, role="user", body=question, sequence=1,
                                   status="complete")
        answer = ChatMessage.objects.create(**common, role="assistant", body="An answer",
                                            sequence=2, status=status, rating=rating)
        ChatMessage.objects.filter(pk=answer.pk).update(created_at=self.now - age)
        return answer

    def triage(self, entry, number, verdict="accepted"):
        run = TriageRun.objects.create(
            application=self.app, incident=entry, requested_by=self.owner, number=number,
            status="completed", incident_digest=entry.digest, pack_digest=str(number) * 8,
        )
        idea = TriageHypothesis.objects.create(run=run, rank=1, statement="Because",
                                               next_step="Look")
        TriageVerdict.objects.create(hypothesis=idea, user=self.owner, verdict=verdict)
        return run

    def counts(self, user=None):
        return {row.task: row.count for row in value.report(self.app, user or self.owner)}

    def test_without_a_timing_it_is_unknown_not_zero(self):
        self.ask("How long are events kept?")
        rows = value.report(self.app, self.owner)
        self.assertEqual({row.minutes for row in rows}, {None})
        self.assertIsNone(value.total(rows)["minutes"])
        self.assertContains(self.client.get(self.url), "Unknown: nobody has timed this work yet.")

    def test_only_accepted_outcomes_count_once_each(self):
        self.ask("How long are events kept?")
        self.ask("how long are events kept")  # the same, asked again by the same person
        self.ask("How long are events kept?", user=self.writer)
        self.ask("Who approves?", rating="")
        self.ask("Old one?", age=timedelta(days=value.DAYS + 1))
        self.ask("Cut short?", status="stopped")
        first = add_knowledge(self.owner, self.app.pk, "Outage", "Outage text", source="s://1")
        self.triage(first, 1)
        self.triage(first, 2, "partial")
        # Imported again with new text: another row, the same incident.
        again = add_knowledge(self.owner, self.app.pk, "Outage", "Outage text, closed",
                              source="s://1")
        self.triage(again, 3)
        self.triage(add_knowledge(self.owner, self.app.pk, "Other", "Other text", source="s://2"),
                    4, "rejected")
        for number, status in ((1, "approved"), (2, "approved"), (3, "pending")):
            plan = ChangePlan.objects.create(
                application=self.app, author=self.owner, title="Plan", proposal="p",
                validation="v", digest="0" * 64, status=status, reviewed_at=self.now,
            )
            FactoryRun.objects.create(
                application=self.app, requested_by=self.owner, acting_user=self.owner,
                number=number, plan=plan, ticket_external_id="OPS-1", ticket_title="Fix",
                ticket_url="https://team.atlassian.net/browse/OPS-1",
            )
        self.assertEqual(self.counts(), {"question": 2, "triage": 1, "analysis": 1})

        value.set_baseline(self.owner, self.app.pk, "question", 30, 5, 12, "Timed twelve questions")
        value.set_baseline(self.owner, self.app.pk, "analysis", 20, 35, 3, "Timed three tickets")
        rows = value.report(self.app, self.owner)
        self.assertEqual({row.task: row.minutes for row in rows},
                         {"question": 50, "triage": None, "analysis": -15})
        self.assertEqual(
            value.total(rows),
            {"minutes": 35, "known": 2, "of": 3, "missing": ["Investigating an incident"],
             "out_of_date": 0},
        )
        # Beside what there was to accept, counted once the same way.
        self.assertEqual({row.task: row.of for row in rows},
                         {"question": 3, "triage": 2, "analysis": 1})
        page = self.client.get(self.url)
        self.assertContains(page, "over 2 of 3 kinds of work that were timed")
        self.assertContains(page, "Not timed, so not in it: investigating an incident.")
        self.assertContains(page, "<summary>2 of 3</summary>")
        self.assertContains(page, "Timed twelve questions")
        self.assertContains(page, "OPS-1 Fix")
        # What somebody asked stays theirs, even beside a count of it.
        self.assertNotContains(page, "How long are events kept")

        TriageVerdict.objects.all().delete()
        ChatMessage.objects.filter(user=self.writer).update(rating="")
        self.assertEqual(self.counts(), {"question": 1, "triage": 0, "analysis": 1})

    def test_a_hidden_incident_and_ticket_are_not_counted(self):
        entry = add_knowledge(self.owner, self.app.pk, "Hidden outage", "Text", source="s://1")
        self.triage(entry, 1)
        self.hide(entry, self.owner)
        self.assertEqual(self.counts()["triage"], 1)
        self.assertEqual(self.counts(self.writer)["triage"], 0)
        self.client.force_login(self.writer)
        self.assertNotContains(self.client.get(self.url), "Hidden outage")

    def test_a_timing_needs_an_owner_numbers_and_how_it_was_measured(self):
        good = ("question", 30, 5, 12, "Timed twelve questions")
        for change in ({0: "lunch"}, {1: 0}, {1: "x"}, {2: -1}, {3: 0}, {4: "guess"}):
            row = [change.get(at, given) for at, given in enumerate(good)]
            with self.subTest(change=change), self.assertRaises(ValidationError):
                value.set_baseline(self.owner, self.app.pk, *row)
        response = self.client.post(self.url, {
            "action": "baseline", "task": "question", "minutes_before": "30",
            "minutes_after": "5", "sample": "12", "basis": "Timed twelve questions",
        })
        self.assertRedirects(response, self.url + "#time-saved", fetch_redirect_response=False)
        self.assertEqual(AuditEvent.objects.filter(action="value.baseline_set").count(), 1)

    def test_an_old_timing_still_counts_and_says_it_is_old(self):
        self.ask("How long are events kept?")
        value.set_baseline(self.owner, self.app.pk, "question", 30, 5, 12, "Timed twelve questions")
        TaskBaseline.objects.update(set_at=self.now - timedelta(days=value.BASELINE_DAYS))
        row = next(r for r in value.report(self.app, self.owner) if r.task == "question")
        self.assertFalse(row.out_of_date)
        TaskBaseline.objects.update(set_at=self.now - timedelta(days=value.BASELINE_DAYS + 2))
        rows = value.report(self.app, self.owner)
        row = next(r for r in rows if r.task == "question")
        self.assertTrue(row.out_of_date)
        self.assertEqual((row.minutes, value.total(rows)["out_of_date"]), (25, 1))
        page = self.client.get(self.url)
        self.assertContains(page, "Out of date: time it again")
        self.assertContains(page, "1 timing over 180 days old.")

    def test_the_portfolio_sums_only_what_was_timed_and_can_be_opened(self):
        second, third = self.second_application("Second"), self.second_application("Third")
        self.ask("How long are events kept?")
        value.set_baseline(self.owner, self.app.pk, "question", 30, 45, 4, "Timed four questions")
        value.set_baseline(self.owner, second.pk, "question", 30, 5, 12, "Timed twelve questions")
        found = value.portfolio(self.owner, [self.app, second, third])
        # Work that takes longer now is taken off, and the untimed one is not a zero.
        self.assertEqual((found["minutes"], found["applications"], found["of"]), (-15, 2, 3))
        page = self.client.get(reverse("portfolio-health"))
        self.assertContains(page, "<strong>-15 min</strong>")
        self.assertContains(page, "from the 2 of 3 applications that timed the work")
        ApplicationGrant.objects.filter(application=self.app, user=self.owner).delete()
        page = self.client.get(reverse("portfolio-health"))
        self.assertContains(page, "from the 1 of 2 applications that timed the work")
        ApplicationGrant.objects.filter(application=second, user=self.owner).delete()
        page = self.client.get(reverse("portfolio-health"))
        self.assertContains(page, "nobody has timed the work in any of these")

    def test_hours_are_written_as_hours(self):
        from platform_core.templatetags.workspace import hours

        self.assertEqual([hours(n) for n in (0, 45, 120, 95, -95)],
                         ["0 min", "45 min", "2 h", "1 h 35 min", "-1 h 35 min"])


class PortfolioPageTests(Base):
    def test_neither_page_costs_more_past_its_limit(self):
        """What is left out is counted, never opened: the cost stops at the limit."""
        from unittest.mock import patch

        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        def cost(name, query=""):
            with CaptureQueriesContext(connection) as ran:
                self.assertEqual(self.client.get(reverse(name) + query).status_code, 200)
            return len(ran)

        pages = (("portfolio-health", ""), ("component-impact", "?q=api"))
        with (
            patch("platform_core.knowledge_health.MAX_APPLICATIONS", 3),
            patch.object(stewardship, "MAX_APPLICATIONS", 3),
        ):
            for number in range(4):
                self.second_application(f"App{number}")
            # The first reading builds an operations graph it has not read before.
            [cost(*page) for page in pages]
            few = [cost(*page) for page in pages]
            for number in range(4, 30):
                self.second_application(f"App{number}")
            [cost(*page) for page in pages]
            self.assertEqual([cost(*page) for page in pages], few)

    def test_sums_are_over_what_the_person_may_open_and_drill_down(self):
        second = self.second_application("Second")
        self.document("One")
        page = self.client.get(reverse("portfolio-health"))
        self.assertContains(page, "<strong>0 of 2</strong>")
        self.assertContains(page, reverse("knowledge-health", args=[second.pk]))
        self.assertContains(page, "Unknown")
        ApplicationGrant.objects.filter(application=second, user=self.owner).delete()
        page = self.client.get(reverse("portfolio-health"))
        self.assertContains(page, "<strong>0 of 1</strong>")
        self.assertNotIn("Second", main(page))

    def test_a_long_portfolio_says_what_it_left_out(self):
        from platform_core.knowledge_health import portfolio

        for number in range(3):
            self.second_application(f"App{number}")
        found = portfolio(self.owner, limit=2)
        self.assertEqual((found["applications"], found["left_out"]), (2, 2))
        self.assertEqual(portfolio(self.owner)["applications"], 4)
