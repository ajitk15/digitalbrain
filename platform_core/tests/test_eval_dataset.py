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
    return bound({
        "id": f"q{n}",
        "question": question,
        "expected": expected,
        "domain": domain,
        "split": split,
        "author": author,
        "review": {"state": state, "reviewer": reviewer, "reviewed_at": "2026-12-01"},
        "reviews": [{"reviewer": reviewer, "at": "2026-12-01",
                     "decision": "accept" if state == "reviewed" else "reject"}]
        if state in ("reviewed", "rejected") else [],
    })


def bound(item):
    """An item whose decisions are about it as it now reads, as `apply_reviews` writes them."""
    for row in item["reviews"]:
        row["of"] = eval_dataset.revision(item)
    return item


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

    def test_only_a_kept_decision_by_somebody_else_makes_a_question_reviewed(self):
        """F8: a file edited by hand, or its own author under another spelling, counted."""
        good = item(1, "How long are audit events kept?", ["Retention"])
        self.assertTrue(eval_dataset.check({"version": 1, "items": [good]}).ok)
        for change, said in (
            ({"reviews": []}, "nobody's decision is kept"),
            ({"author": "Bea", "review": {**good["review"], "reviewer": " bea"},
              "reviews": [{"reviewer": " bea", "decision": "accept"}]}, "by its own author"),
            ({"reviews": [{"reviewer": "A", "decision": "accept"}]}, "nobody's decision is kept"),
            ({"reviews": [*good["reviews"], {"reviewer": "c", "decision": "reject"}]},
             "disagree"),
        ):
            with self.subTest(said=said, change=change):
                data = {"version": 1, "items": [bound({**good, **change})]}
                self.assertIn(said, "\n".join(eval_dataset.check(data).errors))
                found = eval_dataset.progress(data)
                self.assertEqual((found["ok"], found["reviewed"]), (False, 0))

    def test_an_author_cannot_review_under_another_spelling(self):
        data = {"version": 1, "items": [
            item(1, "How long are audit events kept?", ["R"], author="Bea Ray", state="draft")]}
        row = {"id": "q1", "decision": "accept"}
        done, refused = eval_dataset.apply_reviews(data, [row], "bea  ray", "2027-01-10")
        self.assertEqual((done, len(refused)), (0, 1))
        self.assertEqual(eval_dataset.sheet(data, "BEA RAY"), [])

    def test_the_same_question_in_other_words_is_pointed_out(self):
        """Tuning on one and confirming on the other confirms nothing."""
        data = {"version": 1, "items": [
            item(1, "For how many years are the audit events kept?", ["R"]),
            item(2, "How many years are audit events kept for?", ["R"], split="heldout"),
            item(3, "Who checks the nightly exports?", ["R"], split="heldout"),
        ]}
        report = eval_dataset.check(data)
        self.assertEqual(report.errors, [])
        self.assertEqual(len(report.warnings), 1)
        self.assertIn("q1 (dev) and q2 (heldout)", report.warnings[0])
        self.assertEqual(eval_dataset.progress(data)["alike_across_splits"], 1)

    def test_a_question_written_down_twice_counts_once(self):
        """Or 250 questions, each twice, would be 500."""
        data = {"version": 1, "items": [
            item(1, "Who checks exports?", ["R"]), item(2, "who checks exports", ["R"]),
            item(3, "Who pages on-call?", ["R"])]}
        found = eval_dataset.progress(data)
        self.assertEqual((found["ok"], found["reviewed"], found["by_split"]),
                         (True, 2, {"dev": 2}))

    def test_questions_in_another_alphabet_are_told_apart(self):
        data = {"version": 1, "items": [
            item(1, "\u0911\u0921\u093f\u091f \u0915\u092c?", ["R"]),
            item(2, "\u0915\u094c\u0928 \u0926\u0947\u0916\u0947?", ["R"], split="heldout")]}
        report = eval_dataset.check(data)
        self.assertEqual((report.errors, report.warnings), ([], []))
        self.assertEqual(eval_dataset.progress(data)["reviewed"], 2)

    def test_progress_names_the_dataset_it_counted(self):
        data = {"name": "set", "version": 4, "items": [item(1, "Who checks exports?", ["R"])]}
        found = eval_dataset.progress(data)["dataset"]
        self.assertEqual((found["name"], found["version"]), ("set", 4))
        data["items"][0]["expected"] = ["S"]
        self.assertNotEqual(eval_dataset.progress(data)["dataset"]["sha256"], found["sha256"])

    def test_people_write_questions_in_a_spreadsheet_too(self):
        """484 of the 500 do not exist yet, and the only way to add one was to edit JSON."""
        data = {"name": "set", "version": 2, "items": [
            item(1, "How long are audit events kept?", ["Retention"])]}
        row = {"question": "Who checks the nightly exports?", "expected": "Runbook | KAN-4",
               "domain": "ops"}
        done, refused = eval_dataset.add_questions(data, [
            row,
            {},
            {**row, "question": "how long are AUDIT events kept"},
            {**row, "question": "Who is it that checks the nightly exports?"},
            {**row, "question": "Where is the risk register?", "expected": " | "},
            {**row, "question": "Who pages on-call?", "domain": ""},
        ], " Bea Ray ")
        self.assertEqual((done, len(refused)), (1, 4))
        self.assertIn("already asked as q1", refused[0])
        self.assertIn("may ask the same as set-001", refused[1])
        made = data["items"][-1]
        self.assertEqual((made["id"], made["author"], made["expected"], made["review"]["state"]),
                         ("set-001", "Bea Ray", ["Runbook", "KAN-4"], "draft"))
        self.assertEqual(made["split"], eval_dataset.split_for("set-001"))
        self.assertEqual(data["version"], 3)
        self.assertTrue(eval_dataset.check(data).ok)
        self.assertEqual(eval_dataset.sheet(data, "bea ray"), [])  # Somebody else's to review.
        self.assertEqual(eval_dataset.add_questions(
            data, [{**row, "question": "Which port does the API use?"}], "cal")[0], 1)
        self.assertEqual(data["items"][-1]["id"], "set-002")
        with self.assertRaises(ValueError):
            eval_dataset.add_questions(data, [row], " ")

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
        audit = result["by_domain"]["audit"]
        self.assertEqual(
            (audit["questions"], audit["found"], audit["top3"], audit["mrr"]), (2, 2, 2, 1.0)
        )
        self.assertEqual(result["by_domain"]["ops"]["questions"], 2)
        self.assertEqual(result["misses"], ["q3"])
        with_drafts = eval_dataset.score(self.app, self.revision, data, reviewed_only=False)
        self.assertEqual(with_drafts["overall"]["questions"], 5)
        heldout = eval_dataset.score(self.app, self.revision, data, split="heldout")
        self.assertEqual([row["id"] for row in heldout["rows"]], ["q7"])

    def test_a_label_no_source_answers_to_is_not_a_ranking_miss(self):
        data = {"version": 1, "items": [
            item(1, "How long are audit events kept?", ["Retention"]),
            item(2, "What colour is the logo?", ["Branding guide"]),
        ]}
        result = eval_dataset.score(self.app, self.revision, data)
        self.assertEqual((result["misses"], result["no_such_source"]), (["q2"], ["q2"]))

    def test_the_command_adds_questions_to_a_new_file(self):
        with tempfile.TemporaryDirectory() as folder:
            old, sheet, new = (Path(folder, name) for name in ("a.json", "w.csv", "b.json"))
            old.write_text(json.dumps({"name": "set", "version": 1, "items": [
                item(1, "How long are audit events kept?", ["Retention"])]}), encoding="utf-8")
            sheet.write_text("question,expected,domain\nWho checks exports?,Runbook,ops\n",
                             encoding="utf-8")
            out = StringIO()
            call_command("eval_dataset", str(old), "--questions", str(sheet), "--reviewer", "ana",
                         "--out", str(new), stdout=out)
            self.assertIn("1 question(s) by ana", out.getvalue())
            self.assertEqual(len(json.loads(new.read_text(encoding="utf-8"))["items"]), 2)

    def test_a_share_carries_its_interval_and_whether_it_decides_anything(self):
        """12 of 16 is under nine in ten, and sixteen questions cannot say so for certain."""
        self.assertEqual(eval_dataset.share(12, 16),
                         {"share": 0.75, "interval": [0.505, 0.898], "against_target": "below"})
        self.assertEqual(eval_dataset.share(15, 16)["against_target"], "too few to say")
        self.assertEqual(eval_dataset.share(480, 500)["against_target"], "reached")
        self.assertEqual(eval_dataset.share(455, 500)["against_target"], "too few to say")
        # 0.8997 is not 0.9, however it is printed.
        self.assertEqual(eval_dataset.share(463, 500)["against_target"], "too few to say")
        self.assertEqual(eval_dataset.share(464, 500)["against_target"], "reached")
        self.assertEqual(eval_dataset.share(0, 0)["share"], None)

    def test_the_command_prints_a_score_too(self):
        """F9: without --json it ended in a traceback, whatever the dataset."""
        with tempfile.TemporaryDirectory() as folder:
            good, out = Path(folder, "good.json"), StringIO()
            good.write_text(json.dumps({"version": 1, "items": [
                item(1, "How long are audit events kept?", ["Retention"]),
                item(2, "how long are AUDIT events kept", ["Retention"])]}), encoding="utf-8")
            call_command("eval_dataset", str(good), "--score", str(self.app.pk), stdout=out)
            self.assertIn("warning: duplicate question (q1, q2)", out.getvalue())
            # One question written twice is one question.
            self.assertIn("dev (v1, reviewed only): found 1/1, top three 1/1", out.getvalue())
            self.assertIn("  ops: found 1/1", out.getvalue())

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
            self.assertEqual(result["score"]["dataset"]["version"], 1)
            self.assertIn("revision", result["score"])
            selfish = Path(folder, "selfish.json")
            selfish.write_text(json.dumps({"version": 1, "items": [
                item(1, "How long are audit events kept?", ["Retention"], reviewer="a")]}),
                encoding="utf-8")
            with self.assertRaises(CommandError):
                call_command("eval_dataset", str(selfish), "--progress", stdout=StringIO())
            bad = Path(folder, "bad.json")
            bad.write_text(json.dumps({"version": 1, "items": [{"id": "x"}]}), encoding="utf-8")
            with self.assertRaises(CommandError):
                call_command("eval_dataset", str(bad), stdout=StringIO())
