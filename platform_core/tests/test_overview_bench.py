"""The dashboard benchmark itself is tested (tracker G1)."""

from io import StringIO
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase

from platform_core import overview_bench


class PercentileTests(SimpleTestCase):
    def test_nearest_rank_returns_a_measured_value(self):
        values = list(range(1, 101))
        self.assertEqual(overview_bench.percentile(values, 0.50), 50)
        self.assertEqual(overview_bench.percentile(values, 0.95), 95)
        self.assertEqual(overview_bench.percentile(values, 0.99), 99)
        self.assertEqual(overview_bench.percentile([7], 0.99), 7)


class MeasureTests(TestCase):
    def test_every_role_and_page_is_measured_and_queries_stay_flat(self):
        from platform_core.attention import SETUP_DETAIL

        # Past the unfinished applications whose setup is read in full.
        workspace = overview_bench.Workspace()
        workspace.grow(2 * SETUP_DETAIL + 2)
        few = overview_bench.measure(workspace, repetitions=3, concurrency=1)
        workspace.grow(2 * SETUP_DETAIL + 12)
        many = overview_bench.measure(workspace, repetitions=3, concurrency=1)
        self.assertEqual(set(many), {"owner/dashboard", "owner/application",
                                     "viewer/dashboard", "viewer/application"})
        for key, row in many.items():
            self.assertEqual(row["statuses"], [200], key)
            self.assertEqual(row["requests"], 3)
            self.assertLessEqual(row["p50_ms"], row["p95_ms"])
            self.assertLessEqual(row["p95_ms"], row["p99_ms"])
        # The Overview's cost does not grow with the applications it lists.
        for role in ("owner", "viewer"):
            key = f"{role}/dashboard"
            self.assertEqual(many[key]["queries_max"], few[key]["queries_max"], key)


class UnfinishedSetupAtScaleTests(TestCase):
    """The benchmark found the Overview reading every unfinished application's
    whole setup - about fourteen queries each, 1.4 s at 500 applications - to
    draw at most MAX_ITEMS items. Every unfinished application still gets its
    item; only the first ones carry the stage detail."""

    def unfinished(self, workspace, count):
        from platform_core.models import Application, ApplicationGrant

        for index in range(count):
            app = Application.objects.create(name=f"New {index:02}", product=workspace.product)
            ApplicationGrant.objects.create(application=app, user=workspace.owner, role="owner")
            workspace.apps.append(app)

    def overview(self, user):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from django.urls import reverse

        from platform_core import attention
        from platform_core.models import Application

        self.client.force_login(user)
        with CaptureQueriesContext(connection) as captured:
            self.assertEqual(self.client.get(reverse("dashboard")).status_code, 200)
        items = attention.items(user, Application.objects.all())
        return len(captured), [item for item in items if item.kind == "setup"]

    def test_the_overview_costs_the_same_for_ten_unfinished_applications_or_twenty(self):
        from platform_core import attention

        workspace = overview_bench.Workspace()
        self.unfinished(workspace, attention.SETUP_DETAIL + 2)
        few, items = self.overview(workspace.owner)
        self.assertEqual(len(items), attention.SETUP_DETAIL + 2)
        self.unfinished(workspace, 10)
        many, items = self.overview(workspace.owner)
        self.assertEqual(many, few)
        # Every unfinished application is still listed, the first with their stage.
        self.assertEqual(len(items), attention.SETUP_DETAIL + 12)
        detailed = [item for item in items if "Stage " in item.text]
        self.assertEqual(len(detailed), attention.SETUP_DETAIL)
        self.assertTrue(all(item.text.startswith("Setup") for item in items))


class FullSpeedTests(SimpleTestCase):
    """Windows slows a process with no window on battery: the same code read four times
    slower, and no share of other work or sleep said so (Run 14)."""

    def test_a_benchmark_asks_not_to_be_slowed_and_says_what_it_ran_on(self):
        import ctypes
        import os

        told = overview_bench.full_speed()
        if os.name != "nt":
            self.assertEqual(told, {"power": None, "throttling": None})
            return
        self.assertIn(told["power"], {"mains", "battery", None})
        self.assertEqual(told["throttling"], "opted out")
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        state = (ctypes.c_ulong * 3)(1, 1, 1)
        self.assertTrue(kernel.GetProcessInformation(
            ctypes.c_void_p(kernel.GetCurrentProcess()), 4, state, ctypes.sizeof(state)))
        self.assertEqual((state[1] & 1, state[2] & 1), (1, 0))

    def test_the_report_carries_it(self):
        with patch.object(overview_bench, "Workspace"), \
                patch.object(overview_bench, "measure", return_value={}), \
                patch("platform_core.scorecard.throwaway_database"), \
                patch.object(overview_bench, "full_speed",
                             return_value={"power": "battery", "throttling": "opted out"}):
            told = overview_bench.run(sizes=[1], repetitions=1)["environment"]
        self.assertEqual((told["power"], told["throttling"]), ("battery", "opted out"))


class CommandTests(SimpleTestCase):
    def test_the_command_fails_a_page_over_its_limit(self):
        fake = {"sizes": {"1": {"results": {"owner/dashboard": {
            "p50_ms": 5.0, "p95_ms": 9.0, "p99_ms": 9.5, "queries_min": 30,
            "queries_max": 30, "statuses": [200]}}}}}
        with patch.object(overview_bench, "run", return_value=fake):
            call_command("bench_overview", "--sizes", "1", stdout=StringIO(), stderr=StringIO())
            with self.assertRaises(CommandError):
                call_command("bench_overview", "--sizes", "1", "--max-p95-ms", "5",
                             stdout=StringIO(), stderr=StringIO())
        with self.assertRaises(CommandError):
            call_command("bench_overview", "--sizes", "0", stdout=StringIO(), stderr=StringIO())

    def test_concurrency_is_refused_on_sqlite_rather_than_crashing(self):
        from django.db import connection

        if connection.vendor != "sqlite":
            self.skipTest("SQLite only")
        with patch.object(overview_bench, "run") as run, self.assertRaises(CommandError) as raised:
            call_command("bench_overview", "--concurrency", "2", stdout=StringIO(),
                         stderr=StringIO())
        run.assert_not_called()
        self.assertIn("PostgreSQL", str(raised.exception))
