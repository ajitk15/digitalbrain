"""The rule a performance comparison is judged by (tracker G12), on figures made up here."""

import importlib.util
import random
from pathlib import Path
from unittest.mock import patch

from django.db import connections
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from platform_core import overview_bench
from platform_core.models import User

TOOL = Path(__file__).resolve().parents[2] / "revalidation/tools/bench_compare.py"


def tool():
    spec = importlib.util.spec_from_file_location("bench_compare", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.RESAMPLES = 400  # Enough to tell a quarter from nothing.
    return module


def blocks(head=1.0, again=1.0, drift=0.0, count=9, seed=7):
    """Blocks of a page that takes 100 ms, each arm scaled, the machine drifting."""
    chance = random.Random(seed)

    def arm(scale, number):
        slow = 1 + drift * number
        return {"samples": {"owner/dashboard": [
            {"ms": 100 * scale * slow * chance.uniform(0.95, 1.05),
             "cpu_ms": 90 * scale * chance.uniform(0.95, 1.05), "queries": 40, "status": 200,
             "gc_ms": 0.0, "full_collections": 0}
            for _ in range(10)
        ]}}

    return [{"base": arm(1, n), "again": arm(again, n), "head": arm(head, n)}
            for n in range(count)]


class AsServedTests(TestCase):
    def test_it_asks_for_the_same_page_through_one_handler(self):
        user = User.objects.create_user("person")
        ask, url = tool().served(), reverse("dashboard")
        # A real request ends by closing a connection inside a transaction, as this
        # test's is: PostgreSQL does it, SQLite's in-memory database does not.
        with patch.object(connections["default"], "close") as closed:
            ask(user, url)
            found = ask(user, url)
        expected = overview_bench.request(user, url)
        self.assertEqual((found["status"], found["queries"]),
                         (expected["status"], expected["queries"]))
        self.assertTrue(closed.called)  # Else this no longer asks as a server does.


class VerdictTests(SimpleTestCase):
    def judged(self, **changed):
        return tool().report(blocks(**changed))["owner/dashboard"]

    def test_the_same_code_is_no_regression(self):
        row = self.judged()
        self.assertEqual((row["verdict"], row["head"]["requests"]), ("no regression", 90))

    def test_a_slower_page_is_found_even_while_the_machine_slows_down(self):
        """Both arms slow alike, so what is left is the code."""
        row = self.judged(head=1.25, drift=0.05)
        self.assertEqual(row["verdict"], "slower")
        self.assertAlmostEqual(row["ms_change"]["head_over_base"], 0.25, delta=0.1)
        self.assertEqual(self.judged(head=0.7)["verdict"], "faster")

    def test_identical_code_that_differs_decides_nothing(self):
        """A machine that reads the same code as a quarter slower cannot judge another."""
        self.assertEqual(self.judged(head=1.25, again=1.25)["verdict"], "inconclusive")

    def test_collections_are_reported_beside_the_verdict_and_never_change_it(self):
        """Where a full collection falls moves a median with nothing else changed: said,
        with the mean it does not move, and the rule stays the median's."""
        rows = blocks(head=1.25)
        for block in rows:
            for one in block["head"]["samples"]["owner/dashboard"][:6]:
                one.update(gc_ms=60.0, full_collections=1)
        row = tool().report(rows)["owner/dashboard"]
        self.assertEqual(row["verdict"], "slower")
        self.assertEqual((row["head"]["full_collections"], row["base"]["full_collections"]),
                         (54, 0))
        self.assertAlmostEqual(row["head"]["mean_ms"], 125, delta=3)
        self.assertAlmostEqual(row["head"]["mean_gc_ms"], 36, delta=0.1)

    def test_a_sample_is_taken_at_full_speed(self):
        """By this checkout's code: the revision measured may be older than it."""
        self.assertEqual(tool().full_speed()["throttling"],
                         overview_bench.full_speed()["throttling"])

    def test_as_served_leaves_the_process_to_windows(self):
        """A server is not excused from being slowed, so its figure is not either."""
        self.assertNotEqual(tool().full_speed(ask=False)["throttling"], "opted out")

    def test_each_block_keeps_its_own_tail(self):
        """A tail is made in a few blocks; one figure over them all does not say which."""
        rows = blocks()
        rows[4]["head"]["samples"]["owner/dashboard"][0].update(ms=900.0, full_collections=1)
        row = tool().report(rows)["owner/dashboard"]
        self.assertEqual(len(row["by_block"]), 9)
        self.assertEqual([n for n, block in enumerate(row["by_block"])
                          if block["head"]["p99_ms"] > 500], [4])
        self.assertEqual(row["by_block"][4]["head"]["full_collections"], 1)
        self.assertLess(row["by_block"][4]["head"]["p50_ms"], 110)

    def test_the_memory_a_process_holds_is_read(self):
        held, most = tool().memory()
        self.assertGreater(held, 10 * 2**20)
        self.assertGreaterEqual(most, held * 0.5)

    def test_one_bad_block_is_not_a_regression(self):
        rows = blocks()
        for one in rows[0]["head"]["samples"]["owner/dashboard"]:
            one["ms"] *= 4
        self.assertNotEqual(tool().report(rows)["owner/dashboard"]["verdict"], "slower")
