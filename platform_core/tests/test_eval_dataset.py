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
        self.assertEqual(report.counts["rows_by_split"], {"dev": 1, "heldout": 1})
        self.assertEqual(report.counts["reviewed"], 1)

    def test_every_defect_is_named(self):
        report = eval_dataset.check(
            {
                "version": "1",
                "items": [
                    item(1, "How long are audit events kept?", ["Retention"]),
                    item(1, "Another question?", ["Runbook"]),
                    item(3, "how long are AUDIT events kept", ["Retention"], split="heldout"),
                    item(4, "Self reviewed?", ["Runbook"], reviewer="a"),
                    item(5, "No reviewer?", ["Runbook"], reviewer=""),
                    item(6, "Bad state?", ["Runbook"], state="approved"),
                    item(7, "Bad expected?", "Runbook"),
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
                    item(1, "Who checks exports?", ["Runbook"]),
                    item(2, "who checks exports", ["Runbook"]),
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
            item(1, "How long are audit events kept?", ["Runbook"], author="Bea Ray",
                 state="draft")]}
        row = {"id": "q1", "decision": "accept"}
        done, refused = eval_dataset.apply_reviews(data, [row], "bea  ray", "2027-01-10")
        self.assertEqual((done, len(refused)), (0, 1))
        self.assertEqual(eval_dataset.sheet(data, "BEA RAY"), [])

    def test_the_same_question_in_other_words_is_pointed_out(self):
        """Tuning on one and confirming on the other confirms nothing."""
        data = {"version": 1, "items": [
            item(1, "For how many years are the audit events kept?", ["Runbook"]),
            item(2, "How many years are audit events kept for?", ["Runbook"], split="heldout"),
            item(3, "Who checks the nightly exports?", ["Runbook"], split="heldout"),
        ]}
        report = eval_dataset.check(data)
        self.assertEqual(report.errors, [])
        self.assertEqual(len(report.warnings), 1)
        self.assertIn("q1 (dev) and q2 (heldout)", report.warnings[0])
        self.assertEqual(eval_dataset.progress(data)["alike_across_splits"], 1)

    def test_a_question_written_down_twice_counts_once(self):
        """Or 250 questions, each twice, would be 500."""
        data = {"version": 1, "items": [
            item(1, "Who checks exports?", ["Runbook"]), item(2, "who checks exports", ["Runbook"]),
            item(3, "Who pages on-call?", ["Runbook"])]}
        found = eval_dataset.progress(data)
        self.assertEqual((found["ok"], found["reviewed"], found["by_split"]),
                         (True, 2, {"dev": 2}))

    def test_questions_in_another_alphabet_are_told_apart(self):
        data = {"version": 1, "items": [
            item(1, "\u0911\u0921\u093f\u091f \u0915\u092c?", ["Runbook"]),
            item(2, "\u0915\u094c\u0928 \u0926\u0947\u0916\u0947?", ["Runbook"], split="heldout")]}
        report = eval_dataset.check(data)
        self.assertEqual((report.errors, report.warnings), ([], []))
        self.assertEqual(eval_dataset.progress(data)["reviewed"], 2)

    def test_progress_names_the_dataset_it_counted(self):
        data = {"name": "set", "version": 4, "items": [item(1, "Who checks exports?", ["Runbook"])]}
        found = eval_dataset.progress(data)["dataset"]
        self.assertEqual((found["name"], found["version"]), ("set", 4))
        data["items"][0]["expected"] = ["Retention"]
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


def question(n, text, *, by=("b",), expected=("billing-v1",), domain="ops", split="dev",
             said="accept", author="a"):
    """One question as several people left it, each deciding on it as it now reads."""
    made = item(n, text, list(expected), split=split, domain=domain, author=author,
                state="reviewed" if said == "accept" else "rejected", reviewer=by[-1])
    made["reviews"] = [{"reviewer": name, "decision": said, "at": "2026-12-01"} for name in by]
    return bound(made)


def dataset(*items):
    return {"name": "set", "version": 1, "items": list(items)}


class OneCountTests(TestCase):
    """F10: the ninth evaluation read 2 from the check and 1 from the progress, of one file."""

    def counted(self, data):
        """The reviewed count everywhere one is given, which is one number."""
        checked, found = eval_dataset.check(data).counts, eval_dataset.progress(data)
        scored = [row["id"] for split in eval_dataset.SPLITS
                  for row in eval_dataset.chosen(data, split)]
        with tempfile.TemporaryDirectory() as folder:
            path, said = Path(folder, "d.json"), {}
            path.write_text(json.dumps(data), encoding="utf-8")
            for flag in ("--json", "--progress"):
                out = StringIO()
                try:
                    call_command("eval_dataset", str(path), flag, stdout=out)
                except CommandError:
                    pass  # A dataset with errors is still counted the same way.
                said[flag] = json.loads(out.getvalue())
        everywhere = [
            checked["reviewed"], found["reviewed"], len(scored),
            *(sum(counts[key].values()) for counts in (checked, found)
              for key in ("by_split", "by_domain")),
            said["--json"]["check"]["counts"]["reviewed"], said["--progress"]["reviewed"],
        ]
        self.assertEqual(len(set(everywhere)), 1, everywhere)
        self.assertEqual(checked["by_split"], found["by_split"])
        self.assertEqual(checked["by_domain"], found["by_domain"])
        return checked["reviewed"]

    def both_ways(self, *items):
        """The count, which does not depend on what the file happens to list first."""
        counts = {json.dumps([self.counted(dataset(*rows)),
                              eval_dataset.progress(dataset(*rows))["by_domain"]])
                  for rows in (items, items[::-1])}
        self.assertEqual(len(counts), 1, counts)
        return json.loads(counts.pop())[0]

    def test_one_question_under_two_ids_is_one_everywhere(self):
        for other in ("Who owns billing?", "who owns BILLING", "Who  owns - billing ?",
                      "Who owns billing"):
            with self.subTest(other):
                self.assertEqual(
                    self.both_ways(question(1, "Who owns billing?"), question(2, other)), 1)

    def test_rows_are_counted_apart_and_say_that_they_are_rows(self):
        counts = eval_dataset.check(dataset(
            question(1, "Who owns billing?"), question(2, "who owns billing"),
            item(3, "Who pages on-call?", ["Runbook"], state="draft", split="heldout"),
        )).counts
        self.assertEqual((counts["rows"], counts["questions"], counts["reviewed"]), (3, 2, 1))
        self.assertEqual(counts["rows_by_split"], {"dev": 2, "heldout": 1})
        self.assertEqual(counts["rows_by_review_state"], {"reviewed": 2, "draft": 1})
        self.assertEqual(counts["by_split"], {"dev": 1})

    def test_two_answers_to_one_question_count_for_neither_until_one_is_settled(self):
        """Whichever the file listed first used to win."""
        first = question(1, "Who owns billing?")
        for other in (question(2, "who owns billing", expected=["billing-v2"]),
                      question(2, "who owns billing", domain="finance"),
                      # One accepted it and another rejected the same answer to it.
                      question(2, "who owns billing", said="reject")):
            with self.subTest(other["expected"]):
                self.assertEqual(self.both_ways(first, other), 0)
                found = eval_dataset.progress(dataset(first, other))
                self.assertEqual((found["ok"], found["ambiguous"]), (False, 1))
                self.assertIn("q1, q2", "\n".join(found["wrong"]))

    def test_rejecting_the_wrong_answer_settles_it(self):
        right, wrong = question(1, "Who owns billing?"), question(
            2, "who owns billing", expected=["billing-v2"], said="reject")
        self.assertEqual(self.both_ways(right, wrong), 1)
        found = eval_dataset.progress(dataset(right, wrong))
        self.assertEqual((found["ok"], found["ambiguous"]), (True, 0))

    def test_the_same_answer_written_another_way_is_not_two_answers(self):
        self.assertEqual(self.both_ways(
            question(1, "Who owns billing?", expected=["Billing guide", "KAN-4"]),
            question(2, "who owns billing", expected=["kan-4", "billing guide "], domain="Ops"),
        ), 1)

    def test_a_question_in_both_halves_belongs_to_neither(self):
        rows = (question(1, "Who owns billing?"),
                question(2, "who owns billing", split="heldout"))
        self.assertEqual(self.both_ways(*rows), 0)
        for data in (dataset(*rows), dataset(*rows[::-1])):
            self.assertIn("held-out leak", "\n".join(eval_dataset.check(data).errors))

    def test_possible_leaks_are_named_for_somebody_to_read(self):
        found = eval_dataset.progress(dataset(
            question(1, "For how many years are the audit events kept?"),
            question(2, "How many years are audit events kept for?", split="heldout")))
        self.assertEqual((found["alike_across_splits"], found["to_compare"]), (1, [["q1", "q2"]]))

    def test_reaching_the_number_approves_nothing(self):
        data = dataset(*(question(n, f"Who owns ledger number {n}?") for n in range(3)))
        found = eval_dataset.progress(data, target=3)
        self.assertNotIn("met", found)
        self.assertTrue(found["count_reached"])
        self.assertIn("approves nothing", found["note"])


class ScriptTests(TestCase):
    """F10: a vowel sign is part of a word, whichever way it is stored."""

    #: Day, and religion: the evaluation's own two words, told apart by one vowel sign.
    day, faith = "दिन", "दीन"

    def test_a_vowel_sign_tells_two_words_apart(self):
        for left, right in (
            (self.day, self.faith),
            ("कल", "काला"),
            (f"Who wrote about {self.day}?", f"Who wrote about {self.faith}?"),
            (f"यह {self.day} कब है?",
             f"यह {self.faith} कब है?"),
            ("กิน", "กิ่น"),  # Thai
            ("كَتَب", "كُتِب"),  # Arabic
        ):
            with self.subTest(ascii(left)):
                self.assertNotEqual(eval_dataset.normalised(left), eval_dataset.normalised(right))
                data = dataset(question(1, left), question(2, right, split="heldout"))
                report, found = eval_dataset.check(data), eval_dataset.progress(data)
                self.assertEqual((report.errors, found["reviewed"]), ([], 2))
                self.assertEqual(
                    [row["id"] for row in eval_dataset.chosen(data, "heldout")], ["q2"])

    def test_one_text_stored_two_ways_is_one_question(self):
        for left, right in (
            ("Which café is open?", "which café is open"),
            ("क़लम कहाँ?",
             "क़लम कहाँ"),
            ("한국어 문서?", "한국어 "
             "문서"),
            ("ガイドは？", "ガイドは"),
            ("Who owns billing?", "Who owns bil​ling️?"),  # Marks nobody sees.
            ("Who owns ﬁnance?", "who owns FINANCE"),
            # As a Japanese keyboard types the same letters and digits.
            ("Who owns \uff29\uff33\uff2f \uff12\uff17?", "who owns ISO 27"),
            # An accent typed for an apostrophe belongs to no letter.
            ("What's the owner's name?", "what´s the owner´s name"),
        ):
            with self.subTest(ascii(left)):
                self.assertEqual(eval_dataset.normalised(left), eval_dataset.normalised(right))
                same = dataset(question(1, left), question(2, right))
                self.assertEqual(eval_dataset.progress(same)["reviewed"], 1)
                self.assertIn("duplicate question", eval_dataset.check(same).warnings[0])
                across = dataset(question(1, left), question(2, right, split="heldout"))
                self.assertIn("held-out leak", eval_dataset.check(across).errors[0])

    def test_people_may_write_them_in_either_order(self):
        rows = [{"question": f"{word} कब है?", "expected": "Calendar",
                 "domain": "ops"} for word in (self.day, self.faith, self.day)]
        for order in (rows, rows[::-1]):
            data = dataset(question(1, "Who owns billing?"))
            done, refused = eval_dataset.add_questions(data, order, "ana")
            self.assertEqual((done, len(refused)), (2, 1), refused)
            self.assertIn("already asked", refused[0])
            self.assertTrue(eval_dataset.check(data).ok)

    def test_nearly_the_same_question_is_pointed_out_in_any_alphabet(self):
        left = "अर्जियाँ " \
               "रखने का समय " \
               "कितना लंबा है"
        data = dataset(question(1, left), question(2, left + " अब", split="heldout"))
        self.assertEqual(eval_dataset.progress(data)["alike_across_splits"], 1)


class LabelTests(TestCase):
    """F3: five hundred accepted questions with no answer passed every figure asked for."""

    def sourceless(self, expected, count=1):
        data = dataset(*(item(n, f"Who owns ledger number {n}?", expected, state="draft")
                         for n in range(count)))
        return data

    def accept(self, data, who="b"):
        return eval_dataset.apply_reviews(
            data, [{**row, "decision": "accept"} for row in eval_dataset.sheet(data, who)],
            who, "2026-12-16")

    def test_a_question_with_no_source_cannot_be_accepted_or_counted(self):
        for expected in (
            [], [""], ["  "], ["?"], ["-", "Runbook"], ["ab"], ["---"], ["Runbook", "(...)"],
        ):
            with self.subTest(expected):
                data = self.sourceless(expected, count=3)
                report = eval_dataset.check(data)
                self.assertEqual(len([e for e in report.errors if "expected" in e]), 3)
                done, refused = self.accept(data)
                self.assertEqual((done, len(refused)), (0, 3))
                self.assertIn("expected", refused[0])
                # Nor where somebody wrote the acceptance into the file.
                data = dataset(question(1, "Who owns billing?", expected=expected))
                found = eval_dataset.progress(data)
                self.assertEqual((found["ok"], found["reviewed"], found["reviewers"]),
                                 (False, 0, 0))
                self.assertEqual(eval_dataset.chosen(data, "dev"), [])

    def test_a_decision_whose_cells_moved_along_is_not_read(self):
        """Nobody quoted a comma, so every cell after it stands under the wrong heading."""
        data = dataset(item(1, "Who owns billing?", ["Runbook"], state="draft"))
        row = {**eval_dataset.sheet(data, "b")[0], "decision": "accept"}
        done, refused = eval_dataset.apply_reviews(data, [{**row, None: ["b1"]}], "b", "d")
        self.assertEqual((done, len(refused)), (0, 1))
        self.assertIn("more cells", refused[0])
        self.assertEqual(data["items"][0]["reviews"], [])
        # A spreadsheet's own empty cells at the end say nothing.
        self.assertEqual(
            eval_dataset.apply_reviews(data, [{**row, None: ["", " "]}], "b", "d"), (1, []))

    def test_the_evaluations_five_hundred_reach_nothing(self):
        data = dataset(
            *(item(n, f"Who owns ledger number {n}?", [], state="draft",
                   split="heldout" if n < 80 else "dev") for n in range(500)),
            item(501, "Who pages on-call?", ["Runbook"], state="draft"))
        self.accept(data)
        row = eval_dataset.sheet(data, "c")[-1]
        eval_dataset.apply_reviews(data, [{**row, "decision": "reject"}], "c", "2026-12-16")
        found = eval_dataset.progress(data)
        # The one that names a source is reviewed. The second person only rejected.
        self.assertEqual((found["ok"], found["reviewed"], found["by_split"]),
                         (False, 1, {"dev": 1}))
        self.assertEqual((found["reviewers"], found["participants"]), (1, 2))

    def test_a_change_gives_it_a_source_and_somebody_else_accepts_that(self):
        data = self.sourceless([])
        row = eval_dataset.sheet(data, "b")[0]
        for bad in ("?", "|", " - "):
            self.assertEqual(eval_dataset.apply_reviews(
                data, [{**row, "decision": "change", "new_expected": bad}], "b", "d")[0], 0)
        self.assertEqual(eval_dataset.apply_reviews(
            data, [{**row, "decision": "change", "new_expected": "Runbook"}], "b", "d"), (1, []))
        self.assertEqual(self.accept(data, "c"), (1, []))
        self.assertEqual(eval_dataset.progress(data)["reviewed"], 1)

    def test_an_acceptance_of_nothing_is_set_aside_as_history(self):
        data = dataset(question(1, "Who owns billing?", expected=[]))
        self.assertEqual(eval_dataset.reopen(data), ["q1"])
        self.assertEqual(data["items"][0]["review"]["state"], "draft")
        self.assertEqual(len(data["items"][0]["superseded"]), 1)
        self.assertEqual(eval_dataset.reopen(data), [])

    def test_each_blank_field_is_named(self):
        for key in ("question", "expected", "domain", "author"):
            with self.subTest(key):
                data = dataset(bound({**question(1, "Who owns billing?"),
                                      key: [] if key == "expected" else " "}))
                report = eval_dataset.check(data)
                self.assertIn(f"item 1 (q1): {key} is blank", "\n".join(report.errors))
                self.assertEqual(eval_dataset.progress(data)["reviewed"], 0)

    def test_a_spreadsheet_row_is_held_to_the_same_rule(self):
        row = {"question": "Who owns billing?", "expected": "Runbook", "domain": "ops"}
        for change, said in (({"expected": " | "}, "expected"), ({"expected": "? | -"}, "expected"),
                             ({"expected": "ab"}, "expected"), ({"domain": " "}, "domain"),
                             ({"question": ""}, "question"), ({"question": "?!"}, "question"),
                             # A comma nobody quoted moves every cell after it along.
                             ({None: ["ops"]}, "more cells")):
            with self.subTest(change):
                data = dataset(question(1, "Who pages on-call?"))
                done, refused = eval_dataset.add_questions(data, [{**row, **change}], "ana")
                self.assertEqual((done, len(refused)), (0, 1))
                self.assertIn("row 2", refused[0])
                self.assertIn(said, refused[0])
                self.assertEqual((len(data["items"]), data["version"]), (1, 1))

    malformed = (
        None, 42, "text", [], {}, True, {"id": "q"},
        {**question(1, "Who owns billing?"), "question": 42},
        {**question(1, "Who owns billing?"), "question": None},
        {**question(1, "Who owns billing?"), "expected": "billing-v1"},
        {**question(1, "Who owns billing?"), "expected": [None]},
        {**question(1, "Who owns billing?"), "domain": {"ops": 1}},
        {**question(1, "Who owns billing?"), "author": ["a"]},
        {**question(1, "Who owns billing?"), "split": ["dev"]},
        {**question(1, "Who owns billing?"), "id": None},
        {**question(1, "Who owns billing?"), "id": {"a": 1}},
        {**question(1, "Who owns billing?"), "review": None},
        {**question(1, "Who owns billing?"), "review": "reviewed"},
        {**question(1, "Who owns billing?"), "review": {"state": ["reviewed"]}},
    )

    def test_a_malformed_record_is_named_and_the_others_still_counted(self):
        for bad in self.malformed:
            with self.subTest(bad):
                data = dataset(question(2, "Who pages on-call?"), bad)
                report, found = eval_dataset.check(data), eval_dataset.progress(data)
                self.assertTrue([e for e in report.errors if e.startswith("item 2 (")], report)
                self.assertEqual((report.counts["reviewed"], found["reviewed"], found["ok"]),
                                 (1, 1, False))

    def test_the_command_says_what_is_wrong_and_writes_nothing(self):
        wholes = [dataset(bad) for bad in self.malformed]
        wholes += [None, 42, [], "text", {}, {"version": 1}, {"version": 1, "items": {}},
                   {"version": True, "items": [question(1, "Who owns billing?")]}]
        with tempfile.TemporaryDirectory() as folder:
            path, sheet, new = (Path(folder, name) for name in ("d.json", "s.csv", "n.json"))
            sheet.write_text("id,question,expected,domain,decision\n"
                             "q1,Who pages on-call?,Runbook,ops,accept\n", encoding="utf-8")
            for whole in wholes:
                path.write_text(json.dumps(whole), encoding="utf-8")
                before = path.read_bytes()
                for asked in (
                    (), ("--json",), ("--progress",), ("--sheet", str(new), "--reviewer", "b"),
                    ("--reviews", str(sheet), "--reviewer", "b", "--out", str(new)),
                    ("--questions", str(sheet), "--reviewer", "b", "--out", str(new)),
                    ("--reopen", "--out", str(new)),
                ):
                    with self.subTest(whole=whole, asked=asked):
                        out = StringIO()
                        with self.assertRaises(CommandError):
                            call_command("eval_dataset", str(path), *asked, stdout=out)
                        self.assertNotIn('"ok": true', out.getvalue())
                        self.assertFalse(new.exists())
                        self.assertEqual(path.read_bytes(), before)

#: One field at a time that is not what it must be, and the field the check must name.
#: The first four are the tenth evaluation's: each is false, or empty, and each crashed.
MALFORMED = (
    ("question", 0), ("question", []), ("domain", False), ("domain", {}),
    ("question", None), ("question", False), ("question", {}), ("question", 3),
    ("domain", 0), ("domain", []), ("domain", None),
    ("author", 0), ("author", False), ("author", []), ("author", {}),
    ("id", None), ("id", False), ("id", True), ("id", []), ("id", ""), ("id", " "), ("id", 1.5),
    ("expected", None), ("expected", 0), ("expected", ""), ("expected", {}),
    ("expected", [0]), ("expected", [None]), ("expected", [["billing-v1"]]),
    ("split", None), ("split", 0), ("split", []), ("split", "test"),
    ("review", None), ("review", 0), ("review", []), ("review", {}),
    ("review", {"state": []}), ("review", {"state": "draft", "reviewer": 0}),
    ("review", {"state": "draft", "reviewer": {}}),
    ("review", {"state": "reviewed", "reviewer": ["B"]}),
    ("review", {"state": "draft", "reviewed_at": False}),
    ("reviews", 0), ("reviews", {}), ("reviews", ""), ("reviews", [None]), ("reviews", ["yes"]),
    ("reviews", [{"reviewer": [], "decision": "accept"}]),
    ("reviews", [{"reviewer": "B", "decision": {}}]),
    ("reviews", [{"reviewer": "B", "decision": ["accept"]}]),
    ("reviews", [{"reviewer": "B", "decision": "accept", "of": 0}]),
    ("superseded", 0), ("superseded", [1]), ("superseded", [{"decision": []}]),
)


class MalformedRecordTests(TestCase):
    """F10: a value that is false was read as an empty one, and crashed what read it next."""

    def record(self, n=1, **fields):
        return {"id": f"q{n}", "question": f"Who owns billing {n}?", "author": "A",
                "expected": ["billing-v1"], "domain": "ops", "split": "dev",
                "review": {"state": "draft"}, **fields}

    def data(self, *items):
        return {"version": 1, "name": "billing", "items": list(items)}

    def command(self, folder, data, *args):
        """(what it printed and said, whether it ended well). Only a CommandError is an answer."""
        path, out = Path(folder, "set.json"), StringIO()
        path.write_text(json.dumps(data), encoding="utf-8")
        try:
            call_command("eval_dataset", str(path), *map(str, args), stdout=out)
        except CommandError as failure:
            return f"{out.getvalue()}\n{failure}", False
        return out.getvalue(), True

    def test_every_malformed_field_is_named_and_nothing_raises(self):
        for key, held in MALFORMED:
            with self.subTest(key=key, held=held):
                data = self.data(self.record(1, **{key: held}), self.record(2))
                report = eval_dataset.check(data)
                self.assertFalse(report.ok)
                fault = report.faults[0]
                self.assertEqual((fault["record"], fault["field"]), (1, key))
                self.assertIn(key, fault["error"])
                self.assertIn(fault["error"], report.errors)
                # The good one beside it is still read, and the bad one is nowhere counted.
                self.assertEqual(report.counts["questions"], 1)
                found = eval_dataset.progress(data)
                self.assertEqual((found["ok"], found["reviewed"], found["waiting"]), (False, 0, 1))
                self.assertEqual([row["id"] for row in eval_dataset.sheet(data, "B")], ["q2"])

    def test_every_command_answers_in_words_and_writes_no_part_of_a_file(self):
        with tempfile.TemporaryDirectory() as folder:
            written = Path(folder, "written.csv")
            written.write_text("question,expected,domain\nWho signs?,handbook,ops\n",
                               encoding="utf-8")
            review = Path(folder, "review.csv")
            review.write_text("id,decision\nq2,accept\n", encoding="utf-8")
            new = Path(folder, "new")
            for key, held in MALFORMED:
                data = self.data(self.record(1, **{key: held}), self.record(2))
                for args in (
                    (), ("--json",), ("--progress",), ("--sheet", new, "--reviewer", "B"),
                    ("--questions", written, "--reviewer", "C", "--out", new),
                    ("--reviews", review, "--reviewer", "B", "--out", new),
                    ("--reopen", "--out", new), ("--score", "Nowhere"),
                ):
                    with self.subTest(key=key, held=held, args=args[:1]):
                        new.unlink(missing_ok=True)  # One that fails is one, not every one.
                        said, good = self.command(folder, data, *args)
                        self.assertFalse(good, said)
                        self.assertIn(key, said)
                        self.assertIn("item 1", said)
                        self.assertFalse(new.exists())

    def test_the_json_names_the_record_and_the_field(self):
        with tempfile.TemporaryDirectory() as folder:
            said, _ = self.command(
                folder, self.data(self.record(1), self.record(2, domain=False)), "--json")
            found = json.loads(said[:said.rindex("}") + 1])
        self.assertEqual(found["check"]["faults"], [
            {"record": 2, "id": "q2", "field": "domain",
             "error": "item 2 (q2): domain must be text"}])

    def test_a_container_that_is_not_one_is_named(self):
        for data in (
            None, 0, [], "", "set", {"version": 1}, {"version": 1, "items": {}},
            {"version": 1, "items": 0}, {"version": 1, "items": []},
            {"version": True, "items": [self.record()]}, {"items": [self.record()]},
            {"version": 1, "items": [self.record()], "name": 0},
            {"version": 1, "items": [self.record()], "dataset_id": []},
            *({"version": 1, "items": [held]} for held in (None, 0, False, "", [], {}, "q")),
        ):
            with self.subTest(data=data):
                report = eval_dataset.check(data)
                self.assertFalse(report.ok)
                self.assertEqual([fault["error"] for fault in report.faults], report.errors)
                self.assertFalse(eval_dataset.progress(data)["ok"])

    def test_what_was_always_allowed_still_is(self):
        """No author, no split, no history and a number for an id: files older than this."""
        record = self.record(7, id=7)
        del record["author"], record["split"]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "old.json")
            path.write_text(json.dumps(self.data(record, self.record(
                2, author=None, reviews=None, superseded=None,
                review={"state": "draft", "reviewer": None, "reviewed_at": None}))),
                encoding="utf-8")
            data = eval_dataset.load(path)
        self.assertEqual(eval_dataset.structure(data), [])
        self.assertEqual({fault["field"] for fault in eval_dataset.check(data).faults}, {"author"})
        self.assertEqual([row["author"] for row in eval_dataset.sheet(data, "B")], ["", ""])

    def test_text_that_no_file_can_hold_leaves_no_part_of_a_sheet(self):
        with tempfile.TemporaryDirectory() as folder:
            new = Path(folder, "new.csv")
            said, good = self.command(
                folder, self.data(self.record(1), self.record(2, question="Who owns \ud800?")),
                "--sheet", new, "--reviewer", "B")
            self.assertFalse(good)
            self.assertIn("Nothing was written", said)
            self.assertFalse(new.exists())

    def test_a_spreadsheet_that_cannot_be_read_is_said_to_be(self):
        with tempfile.TemporaryDirectory() as folder:
            wide, new = Path(folder, "wide.csv"), Path(folder, "new.json")
            wide.write_text("id,decision\nq1," + "a" * 200_000 + "\n", encoding="utf-8")
            said, good = self.command(folder, self.data(self.record()), "--reviews", wide,
                                      "--reviewer", "B", "--out", new)
            self.assertFalse(good)
            self.assertIn("Cannot read", said)
            self.assertFalse(new.exists())


class ReviewerTests(TestCase):
    """F3: a reviewer is somebody whose acceptance a counted question rests on."""

    def reviewers(self, *items):
        found = eval_dataset.progress(dataset(*items))
        return found["reviewers"], found["participants"]

    def test_taking_part_is_not_reviewing(self):
        good = question(1, "Who owns billing?")
        stale = question(2, "Who pages on-call?", by=("c",))
        stale["expected"] = ["billing-v2"]
        for name, other in (
            ("reject only", question(2, "Who pages on-call?", by=("c",), said="reject")),
            ("stale", stale),
            ("only on a duplicate", question(2, "who owns billing", by=("c",))),
            ("disputed", bound({**question(2, "Who pages on-call?", by=("c", "b")), "reviews": [
                {"reviewer": "c", "decision": "accept"},
                {"reviewer": "b", "decision": "reject"}]})),
            ("no source", question(2, "Who pages on-call?", by=("c",), expected=[])),
        ):
            with self.subTest(name):
                self.assertEqual(self.reviewers(good, other), (1, 2))
                self.assertEqual(self.reviewers(other, good), (1, 2))

    def test_an_author_is_no_reviewer_of_their_own(self):
        own = question(2, "Who pages on-call?", by=("A ",))
        self.assertEqual(self.reviewers(question(1, "Who owns billing?"), own)[0], 1)

    def test_two_people_whose_acceptances_count_are_two(self):
        self.assertEqual(self.reviewers(
            question(1, "Who owns billing?"), question(2, "Who pages on-call?", by=("c",))),
            (2, 2))
        self.assertEqual(self.reviewers(question(1, "Who owns billing?", by=("b", "c"))), (2, 2))

    def test_how_much_each_reviewed_is_shown_without_their_names(self):
        found = eval_dataset.progress(dataset(
            *(question(n, f"Who owns ledger number {n}?") for n in range(4)),
            question(5, "Who pages on-call?", by=("c",))))
        self.assertEqual(found["reviewed_each"], [4, 1])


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

    def test_a_label_that_names_several_sources_is_pointed_out(self):
        """Either of them among the first three would have counted as the right one."""
        data = {"version": 1, "items": [
            item(1, "How long are audit events kept?", ["Retention"]),
            item(2, "Who checks the nightly exports?", ["run"]),
        ]}
        add_knowledge(self.owner, self.app.pk, "Dry run notes", "The release was rehearsed.")
        result = eval_dataset.score(self.app, self.revision, data)
        self.assertEqual(result["several_sources"], ["q2"])

    def test_a_dataset_that_cannot_be_written_whole_leaves_no_file(self):
        """Half an emoji is half a file: it is refused as the text is made, not as it is written."""
        with tempfile.TemporaryDirectory() as folder:
            old, new = Path(folder, "a.json"), Path(folder, "b.json")
            stale = item(1, "Who checks \ud83d exports?", ["Runbook"])
            stale["expected"] = ["Retention"]
            old.write_text(json.dumps({"version": 1, "items": [stale]}), encoding="utf-8")
            with self.assertRaisesMessage(CommandError, "Nothing was written"):
                call_command("eval_dataset", str(old), "--reopen", "--out", str(new),
                             stdout=StringIO())
            self.assertFalse(new.exists())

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
