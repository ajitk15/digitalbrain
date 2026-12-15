"""Knowledge health and its portfolio: exact figures, explicit unknowns,
counts that follow the reader (tracker H2, H3)."""

from django.test import TestCase
from django.utils import timezone

from platform_core import knowledge_health
from platform_core.models import (
    ApplicationFeature,
    ApplicationGrant,
    BenchmarkRun,
    GraphRevision,
    KnowledgeEntry,
    LearningCandidate,
)
from platform_core.workbench import add_knowledge

from . import test_permissions


class Fixture(TestCase):
    """The enforcement fixture, borrowed rather than inherited so its own
    tests are not collected again: KAN-1 the viewer may not open, KAN-2 both may."""

    setUp = test_permissions.EnforcementTests.setUp
    import_board = test_permissions.EnforcementTests.import_board
    publish = test_permissions.EnforcementTests.publish


def by_key(result):
    return {m["key"]: m for m in result["measures"]}


class KnowledgeHealthTests(Fixture):
    def test_an_empty_application_is_unknown_not_zero(self):
        KnowledgeEntry.objects.filter(application=self.app).update(active=False)
        measures = by_key(knowledge_health.health(self.app, self.owner, "owner"))
        self.assertEqual(measures["sources"]["numerator"], 0)
        for key in ("ready", "answerable", "current", "found"):
            self.assertFalse(measures[key]["known"], key)
            self.assertIsNone(measures[key]["share"], key)
            self.assertTrue(measures[key]["why_unknown"], key)
        self.assertEqual(measures["published"]["numerator"], 0)
        self.assertEqual(measures["published"]["next_step"], "Build and publish a version")

    def test_counts_follow_the_reader(self):
        owner = by_key(knowledge_health.health(self.app, self.owner, "owner"))
        viewer = by_key(knowledge_health.health(self.app, self.viewer, "viewer"))
        self.assertEqual(owner["sources"]["numerator"] - viewer["sources"]["numerator"], 1)
        # Learned is the writers' inbox: a viewer is told why it is unknown.
        LearningCandidate.objects.create(
            application=self.app, kind="gap", title="Q", signal_at=timezone.now()
        )
        owner = by_key(knowledge_health.health(self.app, self.owner, "owner"))
        self.assertEqual(owner["gaps"]["numerator"], 1)
        self.assertFalse(viewer["gaps"]["known"])
        self.assertIn("owners and contributors", viewer["gaps"]["why_unknown"])

    def test_exact_figures_on_a_fixture(self):
        add_knowledge(
            self.owner,
            self.app.pk,
            "Retention policy",
            "# Retention\n\nAudit events are kept for six years.",
        )
        restricted = add_knowledge(self.owner, self.app.pk, "Secret plan", "Hidden text.")
        KnowledgeEntry.objects.filter(pk=restricted.pk).update(sensitivity="restricted")
        self.publish()
        revision = GraphRevision.objects.get(application=self.app)
        BenchmarkRun.objects.create(
            application=self.app,
            revision=revision,
            questions=4,
            found=3,
            top_three=2,
            reciprocal_rank=0.6,
        )
        measures = by_key(knowledge_health.health(self.app, self.owner, "owner"))
        total = KnowledgeEntry.objects.filter(application=self.app, active=True).count()
        self.assertEqual(measures["sources"]["numerator"], total)
        self.assertEqual(
            (measures["answerable"]["numerator"], measures["answerable"]["denominator"]),
            (total - 1, total),
        )
        self.assertEqual(
            (
                measures["found"]["numerator"],
                measures["found"]["denominator"],
                measures["found"]["share"],
            ),
            (3, 4, 0.75),
        )
        self.assertEqual(measures["top_three"]["share"], 0.5)
        self.assertEqual(measures["published"]["numerator"], 1)
        # Built with fingerprint "x", which today's sources do not have.
        self.assertTrue(measures["current"]["known"])
        self.assertEqual(measures["current"]["numerator"], 0)

    def test_ready_reads_the_stored_source_check(self):
        good = {"checks": [{"points": 10, "earned": 9, "state": "good"}]}
        missing = {"checks": [{"points": 10, "earned": 9, "state": "missing"}]}
        low = {"checks": [{"points": 10, "earned": 5, "state": "fair"}]}
        self.assertTrue(knowledge_health.ready(good))
        self.assertFalse(knowledge_health.ready(missing))
        self.assertFalse(knowledge_health.ready(low))
        self.assertIsNone(knowledge_health.ready({}))


class PortfolioTests(Fixture):
    def test_sums_are_exact_and_only_over_what_the_person_may_open(self):
        # A second application the owner holds, with its own benchmark.
        ApplicationGrant.objects.create(application=self.other, user=self.owner, role="owner")
        add_knowledge(self.owner, self.other.pk, "Other runbook", "Restart it.")
        for app, questions, found, top in ((self.app, 4, 3, 2), (self.other, 6, 1, 1)):
            revision = GraphRevision.objects.create(
                application=app,
                number=1,
                fingerprint="f",
                data={},
                quality={},
                published_at=timezone.now(),
            )
            BenchmarkRun.objects.create(
                application=app,
                revision=revision,
                questions=questions,
                found=found,
                top_three=top,
                reciprocal_rank=0.5,
            )
        result = knowledge_health.portfolio(self.owner)
        self.assertEqual(result["applications"], 2)
        found = result["sums"]["found"]
        # 4 of 10 questions: pooled, not the mean of 0.75 and 0.167.
        self.assertEqual((found["numerator"], found["denominator"], found["share"]), (4, 10, 0.4))
        self.assertEqual(result["sums"]["published"], {"applications": 2, "of": 2})
        # The viewer holds only the first; Knowledge off removes it too.
        self.assertEqual(knowledge_health.portfolio(self.viewer)["applications"], 1)
        ApplicationFeature.objects.create(application=self.app, key="knowledge", enabled=False)
        self.assertEqual(knowledge_health.portfolio(self.viewer)["applications"], 0)
        self.assertEqual(knowledge_health.portfolio(self.owner)["applications"], 1)

    def test_an_outsider_has_no_portfolio(self):
        from platform_core.models import User

        stranger = User.objects.create_user("stranger")
        self.assertEqual(
            knowledge_health.portfolio(stranger),
            {"applications": 0, "sums": knowledge_health.portfolio(stranger)["sums"], "rows": []},
        )


class PilotReportTests(Fixture):
    def test_counts_only_with_a_window_and_no_names(self):
        import json

        from platform_core import pilot_report
        from platform_core.models import ChatConversation, ChatMessage

        conversation = ChatConversation.objects.create(
            application=self.app, user=self.owner, title="Secret topic"
        )
        for n, rating in enumerate(("helpful", "", "")):
            ChatMessage.objects.create(
                application=self.app,
                user=self.owner,
                conversation=conversation,
                role="assistant",
                body=f"Answer about KAN-1 {n}",
                sequence=n,
                rating=rating,
            )
        report = pilot_report.collect(days=30)
        self.assertEqual(report["chat"]["answers"], 3)
        self.assertEqual(report["chat"]["helpful"], 1)
        self.assertEqual(report["chat"]["applications"], 1)
        self.assertEqual(report["window"]["days"], 30)
        text = json.dumps(report, default=str)
        for named in ("Primary", "owner", "Secret topic", "KAN-1", str(self.app.pk)):
            self.assertNotIn(named, text)
        self.assertEqual(
            pilot_report.collect(days=30, now=timezone.now() - timezone.timedelta(days=60))["chat"][
                "answers"
            ],
            0,
        )
