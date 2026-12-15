"""Evaluation dataset checks and scoring (tracker F2)."""

import json
import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import CommandError, call_command
from django.test import TestCase
from django.utils import timezone

from platform_core import eval_dataset
from platform_core.graphs import build_graph, sources_for
from platform_core.models import GraphRevision
from platform_core.workbench import add_knowledge

from . import test_documents


def item(
    n, question, expected, *, split="dev", state="reviewed", domain="ops", author="a", reviewer="b"
):
    return {
        "id": f"q{n}",
        "question": question,
        "expected": expected,
        "domain": domain,
        "split": split,
        "author": author,
        "review": {"state": state, "reviewer": reviewer, "reviewed_at": "2026-12-01"},
    }


class CheckTests(TestCase):
    def test_a_clean_dataset_passes_with_its_counts(self):
        report = eval_dataset.check(
            {
                "version": 1,
                "items": [
                    item(1, "How long are audit events kept?", ["Retention"]),
                    item(2, "Who checks exports?", ["Runbook"], split="heldout", state="draft"),
                ],
            }
        )
        self.assertEqual(report.errors, [])
        self.assertEqual(report.counts["by_split"], {"dev": 1, "heldout": 1})
        self.assertEqual(report.counts["reviewed"], 1)

    def test_every_defect_is_named(self):
        report = eval_dataset.check(
            {
                "version": "1",
                "items": [
                    item(1, "How long are audit events kept?", ["Retention"]),
                    item(1, "Another question?", ["X"]),
                    item(3, "how long are AUDIT events kept", ["Retention"], split="heldout"),
                    item(4, "Self reviewed?", ["X"], reviewer="a"),
                    item(5, "No reviewer?", ["X"], reviewer=""),
                    item(6, "Bad state?", ["X"], state="approved"),
                    item(7, "Bad expected?", "X"),
                    {"id": "q8", "question": "Missing fields?"},
                ],
            }
        )
        joined = "\n".join(report.errors)
        for expected in (
            "version must be an integer",
            "id q1 is used 2 times",
            "held-out leak",
            "reviewed by its own author",
            "names its reviewer",
            "review.state must be one of",
            "expected must be a list",
            "missing expected",
        ):
            self.assertIn(expected, joined)

    def test_a_duplicate_inside_one_split_is_a_warning(self):
        report = eval_dataset.check(
            {
                "version": 1,
                "items": [
                    item(1, "Who checks exports?", ["R"]),
                    item(2, "who checks exports", ["R"]),
                ],
            }
        )
        self.assertEqual(report.errors, [])
        self.assertIn("duplicate question", report.warnings[0])

    def test_an_unassigned_split_is_stable(self):
        self.assertEqual(
            {eval_dataset.split_for("carepath-007") for _ in range(5)},
            {eval_dataset.split_for("carepath-007")},
        )
        shares = [eval_dataset.split_for(f"x-{n}") for n in range(2000)]
        self.assertAlmostEqual(
            shares.count("heldout") / 2000, eval_dataset.HELDOUT_SHARE, delta=0.03
        )


class ScoreTests(TestCase):
    """Exact figures on a fixture: two documents, a published version."""

    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        add_knowledge(
            self.owner, self.app.pk, "Retention policy", "Audit events are kept for six years."
        )
        add_knowledge(
            self.owner,
            self.app.pk,
            "Export runbook",
            "Exports run nightly and the on-call engineer checks them.",
        )
        entries = list(sources_for(self.app.pk))
        data, quality = build_graph(entries, len(entries))
        self.revision = GraphRevision.objects.create(
            application=self.app,
            number=1,
            fingerprint="f",
            data=data,
            quality=quality,
            published_at=timezone.now(),
        )

    def test_figures_carry_their_denominators_by_domain(self):
        data = {
            "version": 1,
            "items": [
                item(1, "How long are audit events kept?", ["Retention"], domain="audit"),
                item(2, "Who checks the nightly exports?", ["Export runbook"], domain="ops"),
                item(3, "What colour is the logo?", ["Branding guide"], domain="ops"),
                item(
                    4,
                    "How long are audit events kept for?",
                    ["Nowhere", "Retention"],
                    domain="audit",
                ),
                item(5, "Draft question about exports?", ["Export"], state="draft"),
                item(6, "Rejected question?", ["Export"], state="rejected"),
                item(7, "Held out: who checks exports?", ["Export"], split="heldout"),
            ],
        }
        result = eval_dataset.score(self.app, self.revision, data)
        self.assertEqual(result["overall"]["questions"], 4)
        self.assertEqual(result["overall"]["found"], 3)
        self.assertEqual(
            result["by_domain"]["audit"], {"questions": 2, "found": 2, "top3": 2, "mrr": 1.0}
        )
        self.assertEqual(result["by_domain"]["ops"]["questions"], 2)
        self.assertEqual(result["misses"], ["q3"])
        with_drafts = eval_dataset.score(self.app, self.revision, data, reviewed_only=False)
        self.assertEqual(with_drafts["overall"]["questions"], 5)
        heldout = eval_dataset.score(self.app, self.revision, data, split="heldout")
        self.assertEqual([row["id"] for row in heldout["rows"]], ["q7"])

    def test_the_command_checks_and_scores_and_fails_a_bad_file(self):
        with tempfile.TemporaryDirectory() as folder:
            good = Path(folder, "good.json")
            good.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "items": [item(1, "How long are audit events kept?", ["Retention"])],
                    }
                ),
                encoding="utf-8",
            )
            out = StringIO()
            call_command(
                "eval_dataset", str(good), "--score", str(self.app.pk), "--json", stdout=out
            )
            result = json.loads(out.getvalue())
            self.assertTrue(result["check"]["ok"])
            self.assertEqual(result["score"]["overall"]["found"], 1)
            bad = Path(folder, "bad.json")
            bad.write_text(json.dumps({"version": 1, "items": [{"id": "x"}]}), encoding="utf-8")
            with self.assertRaises(CommandError):
                call_command("eval_dataset", str(bad), stdout=StringIO())
