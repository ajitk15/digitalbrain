"""PS-02's early warning: when a graph database would start to pay off.

Size, query time and walk depth against their limits, read from rows; the
console shows it to platform administrators only, Overview lists a limit
crossed, and the command fails on one.
"""

from io import StringIO
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from platform_core import graph_scale
from platform_core.graph_scale import OK, REVISIT, WATCH, Trigger
from platform_core.graphs import rebuild
from platform_core.models import BenchmarkQuestion, User
from platform_core.workbench import add_knowledge

from . import test_documents


class TriggerTests(SimpleTestCase):
    def test_states_read_from_half_and_from_the_limit(self):
        self.assertEqual(Trigger("size", "", 499_999, 1_000_000, "").state, OK)
        self.assertEqual(Trigger("size", "", 500_000, 1_000_000, "").state, WATCH)
        self.assertEqual(Trigger("size", "", 1_000_000, 1_000_000, "").state, REVISIT)
        self.assertEqual(Trigger("speed", "", None, 200, "ms").state, OK)

    def test_walking_two_hops_is_within_the_limit_and_three_is_not(self):
        self.assertEqual(Trigger("depth", "", 2, 2, "").state, OK)
        self.assertEqual(Trigger("depth", "", 3, 2, "").state, REVISIT)

    def test_the_percentile_is_nearest_rank(self):
        self.assertEqual(graph_scale.percentile(list(range(1, 13))), 12)
        self.assertEqual(graph_scale.percentile(list(range(1, 101))), 95)
        self.assertIsNone(graph_scale.percentile([]))


class MeasureTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        add_knowledge(self.owner, self.app.pk, "Runbook", "Service Alpha depends on Queue Beta.")
        rebuild(self.app.pk)

    def test_the_largest_graph_is_sized_and_probed_with_its_own_questions(self):
        BenchmarkQuestion.objects.create(
            application=self.app, question="What does Service Alpha depend on?", expected="Runbook"
        )
        found = graph_scale.measure()
        size, speed, vectors, depth = found.triggers
        self.assertEqual((vectors.key, vectors.value, vectors.state), ("vectors", 0, "ok"))
        self.assertEqual(found.graphs, 1)
        self.assertGreater(size.value, 0)
        self.assertIsNotNone(speed.value)
        self.assertIn("over 1 benchmark question", speed.note)
        self.assertEqual(depth.value, 2)
        self.assertEqual(found.state, OK)
        self.assertIn("no graph database is needed", found.verdict)

    def test_no_benchmark_question_means_speed_is_not_measured(self):
        speed = graph_scale.measure().triggers[1]
        self.assertIsNone(speed.value)
        self.assertIn("not measured", speed.note)

    def test_the_command_reports_and_fails_only_past_a_limit(self):
        out = StringIO()
        call_command("graph_scale", "--check", stdout=out)
        self.assertIn("within every limit", out.getvalue())
        with patch.object(graph_scale, "MAX_RELATIONSHIPS", 1):
            with self.assertRaisesMessage(CommandError, "Relationships in the largest graph"):
                call_command("graph_scale", "--check", stdout=StringIO())


class ConsoleTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        self.site = User.objects.create_user("site", is_platform_admin=True)
        graph_scale._cached["report"] = None
        self.addCleanup(graph_scale._cached.update, {"report": None})

    def test_operations_shows_it_to_platform_administrators_only(self):
        url = reverse("platform-operations")
        self.client.force_login(self.owner, backend="django.contrib.auth.backends.ModelBackend")
        self.assertIn(self.client.get(url).status_code, {403, 404})
        self.client.force_login(self.site, backend="django.contrib.auth.backends.ModelBackend")
        page = self.client.get(url)
        self.assertContains(page, 'id="graph-scale"')
        self.assertContains(page, "Within limits")
        self.assertNotContains(page, self.app.name)

    def test_overview_lists_a_limit_crossed(self):
        self.client.force_login(self.site, backend="django.contrib.auth.backends.ModelBackend")
        self.assertNotContains(self.client.get(reverse("platform-console")), "Graph store limits")
        graph_scale._cached["report"] = None
        with patch.object(graph_scale, "MAX_HOPS", 1):
            page = self.client.get(reverse("platform-console"))
        self.assertContains(page, "Graph store limits crossed")
