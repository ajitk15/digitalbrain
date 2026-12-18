"""The Overview: where to start in each application, and what is waiting on you."""

from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from platform_core.models import (
    Application,
    ApplicationFeature,
    ApplicationGrant,
    ChangePlan,
    Connector,
    FactoryRun,
)

from . import test_documents


@override_settings(
    DOCUMENT_AUTO_CONVERT=False,
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class OverviewTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        # Set up already, so the setup prompt does not crowd what is tested.
        Application.objects.filter(pk=self.app.pk).update(setup_completed_at=timezone.now())
        self.url = reverse("dashboard")

    def page(self):
        return self.client.get(self.url)

    def factory_run(self, status, plan_status=None, requested_by=None, finished=None):
        plan = None
        if plan_status:
            plan = ChangePlan.objects.create(
                application=self.app,
                author=self.viewer,  # somebody else: an author does not review their own
                title="Consent",
                proposal="p",
                validation="v",
                digest="d",
                status=plan_status,
            )
        return FactoryRun.objects.create(
            application=self.app,
            requested_by=requested_by or self.owner,
            ticket_external_id="KAN-4",
            status=status,
            plan=plan,
            number=1,
            finished_at=finished,
        )

    def test_each_application_offers_what_it_is_for(self):
        ApplicationFeature.objects.create(application=self.app, key="service_ops", enabled=False)
        body = self.page().content.decode()
        self.assertIn("Analyze a ticket", body)
        self.assertIn(reverse("plans", args=[self.app.pk]), body)
        self.assertNotIn("Triage an incident", body)
        self.assertIn("Ask a question", body)
        ApplicationFeature.objects.filter(application=self.app, key="service_ops").delete()
        for key in ("code_factory", "code_graph"):
            ApplicationFeature.objects.create(application=self.app, key=key, enabled=False)
        body = self.page().content.decode()
        self.assertIn("Triage an incident", body)
        self.assertNotIn("Analyze a ticket", body)
        self.assertIn('class="pill purpose-operations"', body)
        self.assertIn("Operations</span>", body)

    def test_nothing_waiting_says_so(self):
        self.assertContains(self.page(), "Nothing is waiting on you")

    def test_a_plan_waiting_for_review_is_shown_to_approvers_only(self):
        self.factory_run("awaiting_review", "pending")
        ApplicationGrant.objects.filter(application=self.app, user=self.owner).update(
            can_approve=True
        )
        self.assertContains(self.page(), "a plan is waiting for your review")
        ApplicationGrant.objects.filter(application=self.app, user=self.owner).update(
            can_approve=False
        )
        self.assertNotContains(self.page(), "a plan is waiting for your review")

    @override_settings(ALLOW_SELF_APPROVAL=False)
    def test_an_author_is_not_asked_to_review_their_own_plan(self):
        """The same rule the approval screen enforces, or the prompt sends an
        author to a review the screen then refuses."""
        ApplicationGrant.objects.filter(application=self.app, user=self.owner).update(
            can_approve=True
        )
        run = self.factory_run("awaiting_review", "pending")
        ChangePlan.objects.filter(pk=run.plan_id).update(author=self.owner)
        self.assertNotContains(self.page(), "a plan is waiting for your review")
        with override_settings(ALLOW_SELF_APPROVAL=True):
            self.assertContains(self.page(), "a plan is waiting for your review")

    def test_an_approved_run_and_a_recent_failure_are_both_prompts(self):
        self.factory_run("awaiting_review", "approved")
        response = self.page()
        self.assertContains(response, "approved, waiting for its next step")
        FactoryRun.objects.update(status="failed", finished_at=timezone.now())
        response = self.page()
        self.assertContains(response, "KAN-4: failed")
        self.assertContains(response, "attention-problem")

    def test_an_old_failure_is_history_not_a_prompt(self):
        self.factory_run("failed", finished=timezone.now() - timedelta(days=30))
        self.assertNotContains(self.page(), ": failed")

    def test_a_failed_import_is_shown_to_owners_only(self):
        Connector.objects.create(
            application=self.app,
            kind="jira",
            name="Jira",
            config={},
            created_by=self.owner,
            last_status="failed",
        )
        self.assertContains(self.page(), "Jira import failed")
        self.client.force_login(self.viewer, backend="django.contrib.auth.backends.ModelBackend")
        self.assertNotContains(self.page(), "Jira import failed")

    def test_unfinished_setup_points_at_the_checklist(self):
        Application.objects.filter(pk=self.app.pk).update(setup_completed_at=None)
        response = self.page()
        self.assertContains(response, "Continue setup")
        self.assertContains(response, reverse("onboarding", args=[self.app.pk]))

    def test_unassessed_ideas_are_counted_per_incident_latest_run_only(self):
        from platform_core.models import TriageHypothesis, TriageRun
        from platform_core.workbench import add_knowledge

        def incident(number):
            return add_knowledge(
                self.owner,
                self.app.pk,
                f"Incident {number}",
                f"Incident {number}\n\nType: Incident\nNumber: {number}\n\nDown.",
                source=f"https://acme.service-now.com/nav_to.do?uri=incident.do%3Fsys_id%3D{number}",
            )

        def triage(entry, number, ideas):
            run = TriageRun.objects.create(
                application=self.app,
                incident=entry,
                requested_by=self.owner,
                number=number,
                status="completed",
                incident_digest=entry.digest,
                pack_digest="x",
            )
            for rank in range(1, ideas + 1):
                TriageHypothesis.objects.create(
                    run=run, rank=rank, statement="s", next_step="n", citations=[]
                )
            return run

        first, second = incident("INC1"), incident("INC2")
        triage(first, 1, 3)  # replaced by run 2 below
        triage(first, 2, 3)
        triage(second, 3, 2)
        # Three runs and eight ideas, but two incidents waiting.
        self.assertContains(self.page(), "2 triaged incidents with ideas nobody has assessed")

    def test_a_long_list_says_how_long_it_is(self):
        from platform_core.attention import MAX_ITEMS

        for index in range(MAX_ITEMS + 2):
            Connector.objects.create(
                application=self.app,
                kind="jira",
                name=f"Jira {index}",
                config={},
                created_by=self.owner,
                last_status="failed",
            )
        response = self.page()
        self.assertEqual(len(response.context["attention"]), MAX_ITEMS)
        self.assertContains(response, f'<span class="count">{MAX_ITEMS + 2}</span>', html=True)
        self.assertContains(response, f"View all {MAX_ITEMS + 2}</a>")
        self.assertContains(response, f'href="{reverse("attention")}"')

    def test_the_full_list_holds_everything_and_filters_it(self):
        from platform_core.attention import MAX_ITEMS

        for index in range(MAX_ITEMS + 2):
            Connector.objects.create(
                application=self.app,
                kind="jira",
                name=f"Jira {index}",
                config={},
                created_by=self.owner,
                last_status="failed",
            )
        self.factory_run("awaiting_review", "pending")
        ApplicationGrant.objects.filter(application=self.app, user=self.owner).update(
            can_approve=True
        )
        url = reverse("attention")
        everything = self.client.get(url)
        self.assertEqual(len(everything.context["page"].object_list), MAX_ITEMS + 3)
        failures = self.client.get(url, {"kind": "failure"})
        self.assertEqual(len(failures.context["page"].object_list), MAX_ITEMS + 2)
        self.assertNotContains(failures, "waiting for your review")
        reviews = self.client.get(url, {"kind": "review", "application": str(self.app.pk)})
        self.assertContains(reviews, "waiting for your review")
        self.assertEqual(len(reviews.context["page"].object_list), 1)

    def test_the_full_list_never_shows_another_applications_work(self):
        ApplicationGrant.objects.create(application=self.other, user=self.viewer, role="owner")
        FactoryRun.objects.create(
            application=self.other,
            requested_by=self.viewer,
            ticket_external_id="SECRET-1",
            status="failed",
            number=1,
            finished_at=timezone.now(),
        )
        page = self.client.get(reverse("attention"), {"application": str(self.other.pk)})
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "SECRET-1")
        # The sidebar lists it as "No access" for an org admin; the list and
        # its application filter must not offer it at all.
        self.assertNotContains(page, f'value="{self.other.pk}"')

    def test_history_is_never_loaded_to_be_thrown_away(self):
        """Old failures and superseded triage runs are filtered in the database.

        Counted as rows turned into objects while the page renders - post_init
        fires once for each - so a query that fetched history and dropped it in
        Python fails here even when the number of queries stays the same."""
        from django.db import connection
        from django.db.models.signals import post_init
        from django.test.utils import CaptureQueriesContext

        from platform_core.models import TriageRun
        from platform_core.workbench import add_knowledge

        incident = add_knowledge(
            self.owner,
            self.app.pk,
            "Incident INC9",
            "Incident INC9\n\nType: Incident\nNumber: INC9\n\nDown.",
            source="https://acme.service-now.com/nav_to.do?uri=incident.do%3Fsys_id%3DINC9",
        )

        def history(count):
            for _ in range(count):
                number = FactoryRun.objects.count() + 1
                FactoryRun.objects.create(
                    application=self.app,
                    requested_by=self.owner,
                    ticket_external_id=f"OLD-{number}",
                    status="failed",
                    number=number,
                    finished_at=timezone.now() - timedelta(days=60),
                )
                TriageRun.objects.create(
                    application=self.app,
                    incident=incident,
                    requested_by=self.owner,
                    number=TriageRun.objects.count() + 1,
                    status="failed",
                    incident_digest=incident.digest,
                    pack_digest="x",
                )

        def render():
            loaded = []

            def count(sender, **kwargs):
                if sender in (FactoryRun, TriageRun):
                    loaded.append(sender.__name__)

            post_init.connect(count)
            try:
                with CaptureQueriesContext(connection) as captured:
                    self.assertNotContains(self.page(), "OLD-")
            finally:
                post_init.disconnect(count)
            return len(captured), loaded

        history(1)
        queries, loaded = render()
        self.assertEqual(loaded, [])
        history(40)
        self.assertEqual(render(), (queries, []))

    def test_another_applications_work_never_appears(self):
        ApplicationGrant.objects.create(application=self.other, user=self.viewer, role="owner")
        FactoryRun.objects.create(
            application=self.other,
            requested_by=self.viewer,
            ticket_external_id="SECRET-1",
            status="failed",
            number=1,
            finished_at=timezone.now(),
        )
        self.assertNotContains(self.page(), "SECRET-1")

    def test_the_not_found_page_does_not_claim_access_is_not_the_reason(self):
        """Deny by default answers 404 to someone without a grant, so the page
        must not say that permissions are never why something is missing."""
        response = self.client.get(reverse("application", args=[self.other.pk]))
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "have not been granted", status_code=404)
        self.assertNotContains(response, "that would say 403", status_code=404)


class OverviewAtScaleTests(TestCase):
    """The Overview reads every application a person holds in a fixed number of
    queries (review §8). Each application here has what the per-application
    readers used to query for: sources, a published version and a newer draft,
    a Learned question, a watch past its threshold."""

    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        self.product = self.app.product
        self.apps = [self.app]
        self.furnish(self.app)

    def furnish(self, app):
        from platform_core.graphs import build_graph, sources_for
        from platform_core.models import (
            ContentFilter,
            GraphRevision,
            LearningCandidate,
            ScreenCount,
        )
        from platform_core.workbench import add_knowledge

        add_knowledge(self.owner, app.pk, f"Runbook {app.name}", "Restart the queue.")
        entries = list(sources_for(app.pk))
        data, quality = build_graph(entries, len(entries))
        GraphRevision.objects.create(
            application=app, number=1, fingerprint="old", data=data, quality=quality,
            published_at=timezone.now(),
        )
        from platform_core.graphs import fingerprint

        GraphRevision.objects.create(
            application=app, number=2, fingerprint=fingerprint(app.pk), data=data,
            quality=quality,
        )
        LearningCandidate.objects.create(
            application=app, kind="gap", title="Unanswered", signal_at=timezone.now()
        )
        ContentFilter.objects.create(
            application=app, name="Falcon", pattern="falcon", points=["question"],
            action="tag", kind="watch", threshold=1,
        )
        ScreenCount.objects.create(
            application=app, day=timezone.localdate(), point="question",
            check_name="watch:Falcon", count=3,
        )
        Application.objects.filter(pk=app.pk).update(setup_completed_at=timezone.now())

    def add(self, count):
        for _ in range(count):
            app = Application.objects.create(name=f"App {len(self.apps)}", product=self.product)
            ApplicationGrant.objects.create(application=app, user=self.owner, role="owner")
            self.furnish(app)
            self.apps.append(app)

    def queries(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as captured:
            page = self.client.get(reverse("dashboard"))
        self.assertEqual(page.status_code, 200)
        return len(captured)

    def test_the_overview_costs_the_same_for_three_applications_or_twelve(self):
        self.add(2)
        few = self.queries()
        self.add(9)
        self.assertEqual(self.queries(), few)

    def test_the_overview_holds_one_product_object_a_product(self):
        """A row each of product, portfolio and organization was three quarters of the
        objects an Overview held: at 500 applications enough for Python's collector to
        stop the page and walk the whole process (Run 14)."""
        from platform_core.models import Portfolio, Product

        self.add(3)
        portfolio = Portfolio.objects.create(
            name="Elsewhere", organization=self.product.portfolio.organization
        )
        other = Product.objects.create(name="Other", portfolio=portfolio)
        app = Application.objects.create(name="Alone", product=other)
        ApplicationGrant.objects.create(application=app, user=self.owner, role="owner")
        listed = self.client.get(reverse("dashboard")).context["applications"]
        self.assertEqual(
            {(one.name, one.product.name, one.product.portfolio.name) for one in listed},
            {(one.name, self.product.name, self.product.portfolio.name) for one in self.apps}
            | {("Alone", "Other", "Elsewhere")},
        )
        self.assertEqual(len({id(one.product) for one in listed}), 2)

    def test_sharing_them_changes_nothing_anybody_sees(self):
        import re

        from platform_core import views

        self.add(3)
        for app in self.apps[:3]:
            ApplicationGrant.objects.get_or_create(
                application=app, user=self.viewer, defaults={"role": "viewer"}
            )

        def drawn():
            page = self.client.get(reverse("dashboard"))
            self.assertEqual(page.status_code, 200)
            return re.sub(r'name="csrfmiddlewaretoken" value="[^"]+"', "", page.content.decode())

        for person, held in ((self.owner, 4), (self.viewer, 3)):
            self.client.force_login(
                person, backend="django.contrib.auth.backends.ModelBackend"
            )
            shared, queries = drawn(), self.queries()
            with patch.object(views, "sharing_parents", list):
                self.assertEqual(drawn(), shared)
                self.assertEqual(self.queries(), queries)
            self.assertEqual(sum(app.name in shared for app in self.apps), held)

    def test_a_viewer_is_not_read_what_only_a_writer_can_act_on(self):
        """The applications' list says where each one's knowledge stands, and a
        viewer reads that too. What moved at an origin is drawn nowhere on it: it
        is the Attention of somebody who can re-read a source (tracker G14)."""
        from platform_core import lifecycle

        self.add(2)
        read = []
        moved_for = lifecycle.moved_for

        def recorded(apps):
            apps = list(apps)
            read.append({app.pk for app in apps})
            return moved_for(apps)

        for app, role in ((self.apps[1], "contributor"), (self.apps[2], "viewer")):
            ApplicationGrant.objects.create(application=app, user=self.viewer, role=role)
        self.client.force_login(
            self.viewer, backend="django.contrib.auth.backends.ModelBackend"
        )
        with patch.object(lifecycle, "moved_for", recorded):
            page = self.client.get(reverse("dashboard"))
            # What the row says is the same for whoever may open the application.
            self.assertContains(page, "Version 1, 2 to publish", count=3)
            self.assertEqual(read, [{self.apps[1].pk}])
            ApplicationGrant.objects.filter(user=self.viewer).update(role="viewer")
            read.clear()
            page = self.client.get(reverse("dashboard"))
            self.assertContains(page, "Version 1, 2 to publish", count=3)
            self.assertEqual(read, [])

    def test_every_application_is_still_judged(self):
        from platform_core import attention

        self.add(2)
        texts = [item.text for item in attention.items(self.owner, self.apps)]
        for marker in ("Version 2", "learned from use", "Watch “Falcon”"):
            self.assertEqual(sum(marker in text for text in texts), 3, marker)

    def test_the_bulk_readers_agree_with_the_one_at_a_time_ones(self):
        from platform_core import lifecycle, screening
        from platform_core.graphs import fingerprint, fingerprints

        self.add(2)
        Application.objects.filter(pk=self.apps[1].pk).update(ontology="healthcare")
        apps = list(Application.objects.filter(pk__in=[a.pk for a in self.apps]))
        grants = {g.application_id: g for g in ApplicationGrant.objects.filter(user=self.owner)}
        bulk = fingerprints(apps)
        states = lifecycle.summaries(apps)
        for app in apps:
            self.assertEqual(bulk[app.pk], fingerprint(app.pk), app.name)
            self.assertEqual(states[app.pk], lifecycle.summary(app), app.name)
        one_at_a_time = [
            item for app in apps for item in lifecycle.attention(app, grants[app.pk])
        ] + [item for app in apps for item in screening.attention(app, grants[app.pk])]
        together = lifecycle.attention_for(apps, grants) + screening.attention_for(apps, grants)
        self.assertEqual(
            sorted((i.application.pk, i.text) for i in one_at_a_time),
            sorted((i.application.pk, i.text) for i in together),
        )


#: What one Home costs, counted on SQLite with everything on it to read. Raised
#: only for something a person gains: at 64 it read its own grant, version and
#: sources two to four times over.
HOME_QUERIES = {"owner": 42, "viewer": 31}


class HomeBudgetTests(OverviewAtScaleTests):
    """An application's home reads each fact once, and each person's own."""

    # The Overview's tests ran above; these are about Home alone.
    test_the_overview_costs_the_same_for_three_applications_or_twelve = None
    test_every_application_is_still_judged = None
    test_the_bulk_readers_agree_with_the_one_at_a_time_ones = None

    def home(self, user, app=None):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        self.client.force_login(user)
        url = reverse("application", args=[(app or self.app).pk])
        self.client.get(url)  # the visit that records it as recent
        with CaptureQueriesContext(connection) as captured:
            page = self.client.get(url)
        return page, [query["sql"] for query in captured]

    def test_home_stays_under_its_budget_whatever_a_person_holds(self):
        counts = {}
        for size in (3, 12):
            self.add(size - len(self.apps))
            for role, user in (("owner", self.owner), ("viewer", self.viewer)):
                page, asked = self.home(user)
                self.assertEqual(page.status_code, 200)
                self.assertLessEqual(len(asked), HOME_QUERIES[role], (role, size))
                counts.setdefault(role, set()).add(len(asked))
        self.assertEqual(len(counts["owner"]), 1, counts)

    def test_an_unfinished_application_reads_each_setup_fact_once(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from platform_core.readiness import Facts, all_steps, operations_steps, steps

        with CaptureQueriesContext(connection) as captured:
            together = all_steps(self.app)
        self.assertEqual(
            sum("platform_core_aiconfiguration" in q["sql"] for q in captured), 1
        )
        self.assertEqual(sum("graphrevision" in q["sql"] for q in captured), 1)
        # Asked for apart, each half says exactly what it said together.
        apart = {step.key: step for step in steps(self.app) + operations_steps(self.app)}
        self.assertEqual(
            {step.key: step for step in together if step.key in apart}, apart
        )
        self.assertEqual(Facts(self.app).sources["imported"], 0)

    def test_what_one_person_may_not_open_is_not_counted_for_them_after_one_who_may(self):
        """Nothing read for the owner's page answers the viewer's."""
        from platform_core.models import KnowledgeEntry
        from platform_core.workbench import add_knowledge

        secret = add_knowledge(
            self.owner, self.app.pk, "Only the owner", "Payroll.", source="https://j/browse/S-1"
        )
        KnowledgeEntry.objects.filter(pk=secret.pk).update(
            access_principals=[str(self.owner.pk)], access_checked_at=timezone.now()
        )
        feeds = {}
        for user in (self.owner, self.viewer, self.owner):
            page, _ = self.home(user)
            stage = next(s for s in page.context["cycle"] if s.key == "feed")
            feeds.setdefault(user.username, set()).add(stage.detail)
            self.assertEqual(page.context["grant"].user_id, user.pk)
        self.assertEqual(feeds["owner"], {"2 other records"})
        self.assertEqual(feeds["viewer"], {"1 other record"})

    def test_hidden_ids_is_the_permission_rule_itself(self):
        from platform_core.models import KnowledgeEntry
        from platform_core.permissions import EVERYONE, EXPIRES_HOURS, permitted
        from platform_core.workbench import add_knowledge

        now = timezone.now()
        for number, (people, checked) in enumerate(
            (
                ([self.owner], now), ([self.viewer], now), ([], now),
                ([self.owner], now - timedelta(hours=EXPIRES_HOURS, minutes=1)),
                ([self.owner], None),
            )
        ):
            entry = add_knowledge(self.owner, self.app.pk, f"Record {number}", f"Text {number}.")
            KnowledgeEntry.objects.filter(pk=entry.pk).update(
                access_principals=[str(user.pk) for user in people], access_checked_at=checked
            )
        everything = KnowledgeEntry.objects.filter(application=self.app)
        for user in (self.owner, self.viewer, None, EVERYONE):
            expected = {str(e.pk) for e in everything if not permitted(e, user)}
            self.assertEqual(everything.hidden_ids(user), expected, user)
            self.assertEqual(
                {str(pk) for pk in everything.visible_to(user).values_list("pk", flat=True)},
                {str(e.pk) for e in everything} - expected,
            )

    def test_a_page_about_somebody_elses_grant_keeps_this_persons_menu(self):
        """`page_grant` takes the page's grant only when it is this person's."""
        from platform_core.templatetags.workspace import page_grant

        theirs = ApplicationGrant.objects.get(application=self.app, user=self.owner)
        with self.assertNumQueries(1):
            found = page_grant({"grant": theirs}, self.app, self.viewer)
        self.assertEqual(found.role, "viewer")
        with self.assertNumQueries(0):
            self.assertIs(page_grant({"grant": theirs}, self.app, self.owner), theirs)
