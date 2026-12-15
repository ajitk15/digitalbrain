"""A CI job that provides PostgreSQL cannot go green while its PostgreSQL tests skip.

Tracker C2. Every reason a test in this suite gives for a PostgreSQL, pgvector,
row-security, role or superuser skip is matched by exactly the category a job
would forbid, and an unknown category is an error rather than a silent pass.
"""

import re
from pathlib import Path

from django.test import SimpleTestCase

from digitalbrain.test_runner import SKIP_CATEGORIES, forbidden_skips

TESTS = Path(__file__).parent
SKIP_CALL = re.compile(r"skip(?:Test|Unless|If)\((?:[^\"']*?)([\"'])(.+?)\1")
ENVIRONMENTS = ["postgres", "pgvector", "rowsecurity", "roles"]


class ForbiddenSkipTests(SimpleTestCase):
    def test_each_environment_skip_reason_falls_in_its_category(self):
        cases = {
            "Only PostgreSQL partitions the audit table; SQLite keeps one.": "postgres",
            "Advisory locks exist only on PostgreSQL; SQLite just migrates.": "postgres",
            "needs PostgreSQL with the pgvector extension available": "pgvector",
            "Row security is PostgreSQL's; SQLite has none.": "rowsecurity",
            "Roles are PostgreSQL's; SQLite has none.": "roles",
            "Making the runtime role needs the superuser the migrate step uses.": "superuser",
            "Set DIGITAL_BRAIN_TEST_REDIS=host:port to run these against a real Redis.": "redis",
        }
        for reason, category in cases.items():
            with self.subTest(reason=reason):
                found = forbidden_skips([("t", reason)], list(SKIP_CATEGORIES))
                self.assertEqual([name for _, _, name in found], [category])

    def test_the_fallback_test_skipped_because_pgvector_exists_is_not_refused(self):
        reason = "pgvector is installed here; IndexTests cover it"
        self.assertEqual(forbidden_skips([("t", reason)], ["pgvector"]), [])

    def test_an_unknown_category_is_an_error(self):
        with self.assertRaises(ValueError):
            forbidden_skips([("t", "x")], ["postgress"])

    def test_every_postgres_skip_in_the_suite_is_covered(self):
        """A new PostgreSQL-only test must say so in words a category matches."""
        reasons = set()
        for path in TESTS.glob("test_*.py"):
            text = path.read_text(encoding="utf-8")
            for match in SKIP_CALL.finditer(text):
                reasons.add(match.group(2))
        postgres_reasons = {
            reason for reason in reasons if "PostgreSQL" in reason or "pgvector" in reason
        }
        self.assertTrue(postgres_reasons)
        uncovered = [
            reason for reason in postgres_reasons
            if not forbidden_skips([("t", reason)], ENVIRONMENTS)
            and "installed here" not in reason
        ]
        self.assertEqual(uncovered, [])


class NamedSkipTests(SimpleTestCase):
    def test_each_skip_is_named_with_its_reason(self):
        from digitalbrain.test_runner import named_skips

        self.assertEqual(
            named_skips([(self, "No Edge here."), ("setUpClass (x.Edge)", "Absent.")]),
            [f"SKIPPED {self.id()}: No Edge here.", "SKIPPED setUpClass (x.Edge): Absent."],
        )
