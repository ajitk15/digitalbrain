"""The rule a performance comparison is judged by (tracker G12), on figures made up here."""

import importlib.util
import random
from pathlib import Path

from django.test import SimpleTestCase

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
             "cpu_ms": 90 * scale * chance.uniform(0.95, 1.05), "queries": 40, "status": 200}
            for _ in range(10)
        ]}}

    return [{"base": arm(1, n), "again": arm(again, n), "head": arm(head, n)}
            for n in range(count)]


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

    def test_one_bad_block_is_not_a_regression(self):
        rows = blocks()
        for one in rows[0]["head"]["samples"]["owner/dashboard"]:
            one["ms"] *= 4
        self.assertNotEqual(tool().report(rows)["owner/dashboard"]["verdict"], "slower")
