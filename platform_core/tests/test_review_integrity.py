"""F8: a decision counts only for the question its reviewer was shown.

The eighth evaluation accepted an old sheet onto a question whose expected source
somebody had changed since: the importer compared the question's words and nothing
else. Every case here goes through the command and a CSV file, as people do it,
except the evaluation's own, which is kept as it was written.
"""

import csv
import json
import random
import tempfile
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from platform_core import eval_dataset
from platform_core.graphs import build_graph, sources_for
from platform_core.models import GraphRevision
from platform_core.workbench import add_knowledge

from . import test_documents


def draft(n, expected="billing-v1", **more):
    return {
        "id": f"q{n}", "author": "ana", "question": QUESTIONS[n], "expected": [expected],
        "domain": "ops", "split": "dev",
        "review": {"state": "draft", "reviewer": "", "reviewed_at": ""}, **more,
    }


QUESTIONS = {
    1: "Who owns billing?", 2: "Where do nightly exports land?", 3: "Which port serves metrics?",
}


class SuppliedRegressionTests(SimpleTestCase):
    """The eighth evaluation's own reproduction, word for word."""

    def test_an_old_sheet_cannot_accept_a_replaced_expected_source(self):
        e = eval_dataset
        d = {"version": 1, "name": "synthetic", "items": [{
            "id": "q1", "author": "A", "question": "Who owns billing?",
            "expected": ["billing-v1"], "domain": "ops", "split": "dev",
            "review": {"state": "draft"}
        }]}
        b = e.sheet(d, "B")[0]
        c = e.sheet(d, "C")[0]
        self.assertEqual(
            e.apply_reviews(d, [dict(c, decision="change", new_expected="billing-v2")],
                            "C", "2026-12-15"), (1, []))
        done, refused = e.apply_reviews(d, [dict(b, decision="accept")], "B", "2026-12-16")
        self.assertTrue(done == 0 and refused, (done, refused, d["items"][0]["review"]))
        self.assertEqual(e.progress(d)["reviewed"], 0)


class Desk:
    """People passing one dataset and their own spreadsheets about, through the command."""

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.files = Path(folder.name), 0

    def path(self, kind):
        self.files += 1
        return self.folder / f"{self.files:02d}.{kind}"

    def dataset(self, *items, **more):
        path = self.path("json")
        path.write_text(json.dumps(
            {"name": "set", "version": 1, "items": list(items) or [draft(1), draft(2), draft(3)],
             **more}), encoding="utf-8")
        return path

    def command(self, *args):
        """(what it printed, whether it ended well)."""
        out = StringIO()
        try:
            call_command("eval_dataset", *map(str, args), stdout=out)
        except CommandError as failure:
            return f"{out.getvalue()}\n{failure}", False
        return out.getvalue(), True

    def sheet(self, dataset, reviewer):
        path = self.path("csv")
        said, good = self.command(dataset, "--sheet", path, "--reviewer", reviewer)
        self.assertTrue(path.exists(), said)
        return path

    def rows(self, sheet):
        with sheet.open(encoding="utf-8-sig", newline="") as found:
            return list(csv.DictReader(found))

    def fill(self, sheet, **decisions):
        """`q1="accept"`, or a dict of cells, written into a copy of the sheet."""
        rows = self.rows(sheet)
        for row in rows:
            said = decisions.get(row["id"], "")
            row.update(said if isinstance(said, dict) else {"decision": said})
        return self.write(rows)

    def write(self, rows, columns=None):
        path = self.path("csv")
        with path.open("w", encoding="utf-8-sig", newline="") as out:
            writer = csv.DictWriter(out, columns or list(rows[0]), extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        return path

    def read_back(self, dataset, sheet, reviewer):
        """(the dataset as it then is, what the command said). Refused whole, it is the old one."""
        new = self.path("json")
        said, _ = self.command(dataset, "--reviews", sheet, "--reviewer", reviewer, "--out", new)
        return (new if new.exists() else dataset), said

    def decided(self, dataset, reviewer, **decisions):
        """Export, decide and read back, with nobody else in between."""
        new, said = self.read_back(
            dataset, self.fill(self.sheet(dataset, reviewer), **decisions), reviewer)
        self.assertNotEqual(new, dataset, said)
        return new

    def edit(self, dataset, n, **cells):
        """Somebody edits the JSON itself."""
        data = json.loads(dataset.read_text(encoding="utf-8"))
        next(item for item in data["items"] if item["id"] == f"q{n}").update(cells)
        path = self.path("json")
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def item(self, dataset, n=1):
        data = json.loads(dataset.read_text(encoding="utf-8"))
        return next(item for item in data["items"] if item["id"] == f"q{n}")

    def progress(self, dataset):
        return eval_dataset.progress(eval_dataset.load(dataset))

    def assertRefused(self, dataset, sheet, reviewer, saying):
        """Nothing is written, and the refusal says what to do."""
        before = dataset.read_bytes()
        new, said = self.read_back(dataset, sheet, reviewer)
        self.assertEqual(new, dataset, said)
        self.assertIn(saying, said)
        self.assertIn("--sheet", said)
        self.assertEqual(dataset.read_bytes(), before)


class StaleSheetTests(Desk, SimpleTestCase):
    """What changed between a sheet going out and coming back."""

    def test_every_decision_on_a_changed_question_is_refused(self):
        """Its source or its domain, changed by another reviewer."""
        for change in ({"new_expected": "billing-v2"}, {"new_domain": "finance"}):
            for decision in ("accept", "reject", {"decision": "change", "new_expected": "wiki"}):
                with self.subTest(change=change, decision=decision):
                    first = self.dataset()
                    old = self.fill(self.sheet(first, "ben"), q1=decision)
                    now = self.decided(first, "cal", q1={"decision": "change", **change})
                    self.assertRefused(now, old, "ben", "changed since")
                    item = self.item(now)
                    self.assertEqual((item["author"], item["review"]["state"]), ("cal", "draft"))
                    found = self.progress(now)
                    self.assertEqual((found["reviewed"], found["rejected"]), (0, 0))

    def test_an_edit_to_the_dataset_itself_makes_a_sheet_old_too(self):
        for cells in ({"question": "Who pays for billing?"}, {"expected": ["billing-v2"]},
                      {"domain": "finance"}, {"author": "dee"}, {"split": "heldout"}):
            with self.subTest(cells):
                first = self.dataset(dataset_id="one")
                old = self.fill(self.sheet(first, "ben"), q1="accept")
                self.assertRefused(self.edit(first, 1, **cells), old, "ben", "changed since")

    def test_a_question_changed_back_is_still_not_the_one_on_an_old_sheet(self):
        """Two people argued over it in between, and the old sheet says nothing of that."""
        first = self.dataset()
        old = self.fill(self.sheet(first, "ben"), q1="accept")
        now = self.decided(first, "cal", q1={"decision": "change", "new_expected": "billing-v2"})
        now = self.decided(now, "ana", q1={"decision": "change", "new_expected": "billing-v1"})
        self.assertEqual((self.item(now)["expected"], self.item(now)["author"]),
                         (["billing-v1"], "ana"))
        self.assertRefused(now, old, "ben", "changed since")

    def test_a_fresh_sheet_shows_the_change_and_is_accepted(self):
        first = self.dataset()
        old = self.fill(self.sheet(first, "ben"), q1="accept")
        now = self.decided(first, "cal", q1={"decision": "change", "new_expected": "billing-v2"})
        self.assertRefused(now, old, "ben", "changed since")
        fresh = self.sheet(now, "ben")
        self.assertEqual(self.rows(fresh)[0]["expected"], "billing-v2")
        now, _ = self.read_back(now, self.fill(fresh, q1="accept"), "ben")
        self.assertEqual(self.item(now)["review"]["state"], "reviewed")
        found = self.progress(now)
        self.assertEqual((found["ok"], found["reviewed"], found["stale"]), (True, 1, 0))

    def test_a_change_elsewhere_leaves_the_other_rows_good(self):
        first = self.dataset()
        old = self.fill(self.sheet(first, "ben"), q1="accept", q2="accept", q3="reject")
        now = self.decided(first, "cal", q1={"decision": "change", "new_expected": "billing-v2"})
        now, said = self.read_back(now, old, "ben")
        self.assertIn("2 decision(s) by ben", said)
        self.assertEqual(said.count("refused:"), 1)
        self.assertIn("refused: q1", said)
        self.assertEqual([self.item(now, n)["review"]["state"] for n in (1, 2, 3)],
                         ["draft", "reviewed", "rejected"])

    def test_new_questions_do_not_make_a_sheet_old(self):
        first = self.dataset()
        old = self.fill(self.sheet(first, "ben"), q1="accept")
        written, now = self.path("csv"), self.path("json")
        written.write_text("question,expected,domain\nWho rotates the signing key?,Runbook,ops\n",
                           encoding="utf-8")
        self.command(first, "--questions", written, "--reviewer", "dee", "--out", now)
        now, _ = self.read_back(now, old, "ben")
        self.assertEqual(self.progress(now)["reviewed"], 1)


class UnboundSheetTests(Desk, SimpleTestCase):
    """What a sheet's cells say of where it came from is never taken as true."""

    def test_a_sheet_from_before_this_is_refused(self):
        first = self.dataset()
        rows = self.rows(self.fill(self.sheet(first, "ben"), q1="accept"))
        old = self.write(rows, ["id", "question", "expected", "domain", "author", "decision",
                                "new_expected", "new_domain", "note"])
        self.assertRefused(first, old, "ben", "does not say which version")

    def test_another_datasets_sheet_is_refused_though_the_question_is_the_same(self):
        one = self.dataset(draft(1), dataset_id="one")
        other = self.dataset(draft(1), dataset_id="other")
        self.assertRefused(other, self.fill(self.sheet(one, "ben"), q1="accept"), "ben",
                           "another dataset")
        # Nor where neither was ever given an id: they are told apart by what they began as.
        one, other = self.dataset(draft(1)), self.dataset(draft(1), draft(2))
        self.assertRefused(other, self.fill(self.sheet(one, "ben"), q1="accept"), "ben",
                           "another dataset")

    def test_one_persons_sheet_is_not_two_peoples_decisions(self):
        first = self.dataset()
        bens = self.fill(self.sheet(first, "ben"), q1="accept")
        self.assertRefused(first, bens, "cal", "somebody else")
        now, _ = self.read_back(first, bens, " BEN ")  # The same person, typed otherwise.
        self.assertEqual(self.progress(now)["reviewers"], 1)

    def test_a_cell_edited_to_look_right_is_refused(self):
        first = self.dataset()
        old = self.sheet(first, "ben")
        now = self.decided(first, "cal", q1={"decision": "change", "new_expected": "billing-v2"})
        # The old row made to read like the new one.
        self.assertRefused(now, self.fill(old, q1={
            "decision": "accept", "expected": "billing-v2", "author": "cal"}), "ben",
            "changed since")
        # And the new row's binding carried onto what the reviewer really read.
        bound = self.rows(self.sheet(now, "ben"))[0]["binding"]
        self.assertRefused(now, self.fill(old, q1={"decision": "accept", "binding": bound}), "ben",
                           "edited in the sheet (expected, author)")

    def test_every_cell_a_decision_rests_on_is_compared(self):
        first = self.dataset()
        for key in ("question", "expected", "domain", "author"):
            for text in ("Something else", ""):
                with self.subTest(key=key, text=text):
                    self.assertRefused(
                        first, self.fill(self.sheet(first, "ben"),
                                         q1={"decision": "accept", key: text}),
                        "ben", f"edited in the sheet ({key})")

    def test_what_a_spreadsheet_does_to_a_cell_is_not_an_edit(self):
        """It may take the quote off a formula, or change how a line ends."""
        first = self.dataset(
            draft(1, question="=SUM of which two ledgers?"),
            draft(2, question="'Retention' means what,\nand for whom?"))
        sheet = self.sheet(first, "ben")
        self.assertEqual(self.rows(sheet)[0]["question"], "'=SUM of which two ledgers?")
        now, said = self.read_back(first, self.fill(
            sheet, q1={"decision": "accept", "question": "=SUM of which two ledgers?"},
            q2={"decision": "accept", "question": "'Retention' means what,\r\nand for whom? "},
        ), "ben")
        self.assertEqual(self.progress(now)["reviewed"], 2, said)


    def test_two_columns_of_one_name_are_refused_whichever_comes_last(self):
        """Run 16: a sheet that said reject, then accept in a second `decision`, accepted."""
        first = self.dataset()
        for name, cells in (("decision", ("reject", "accept")), ("decision", ("accept", "reject")),
                            ("id", ("q1", "q2")), ("binding", ("", "b1")),
                            (" Decision ", ("reject", "accept"))):
            with self.subTest(name=name, cells=cells):
                rows = self.rows(self.fill(self.sheet(first, "ben"), q1=cells[0]
                                           if name.strip().casefold() == "decision" else "accept"))
                sheet = self.path("csv")
                with sheet.open("w", encoding="utf-8-sig", newline="") as out:
                    writer = csv.writer(out)
                    writer.writerow([*rows[0], name])
                    writer.writerows([*row.values(), cells[1]] for row in rows)
                self.assertRefused(
                    first, sheet, "ben", f"more than one {name.strip().casefold()} column")
        written = self.path("csv")
        written.write_text("question,expected,domain,expected\nWho?,Policy,audit,Ledger\n", "utf-8")
        out = self.path("json")
        said, good = self.command(first, "--questions", written, "--reviewer", "ana", "--out", out)
        self.assertFalse(good or out.exists())
        self.assertIn("more than one expected column", said)

    def test_a_record_that_decides_twice_is_not_read(self):
        """The file kept the last of two keys, as the sheet kept the last of two columns."""
        path = self.dataset()
        text = path.read_text("utf-8")
        for name in ("state", "question", "id"):
            with self.subTest(name=name):
                at = text.index(f'"{name}"')
                path.write_text(f'{text[:at]}"{name}": "other", {text[at:]}', "utf-8")
                said, good = self.command(path, "--progress")
                self.assertFalse(good)
                self.assertIn(f"names {name} twice", said)

    def test_a_file_saved_another_way_says_so(self):
        """A spreadsheet in much of Europe separates its cells with semicolons."""
        first, sheet = self.dataset(), self.path("csv")
        sheet.write_text("id;decision\nq1;accept\n", encoding="utf-8")
        new, said = self.read_back(first, sheet, "ben")
        self.assertEqual(new, first)
        self.assertIn("no decision or id column: save it as comma-separated values", said)


class ConcurrentReviewerTests(Desk, SimpleTestCase):
    def test_two_sheets_out_at_once_are_both_kept_in_either_order(self):
        for order in (("ben", "cal"), ("cal", "ben")):
            with self.subTest(order):
                now = self.dataset()
                sheets = {name: self.fill(self.sheet(now, name), q1="accept") for name in order}
                for name in order:
                    now, _ = self.read_back(now, sheets[name], name)
                self.assertEqual([row["reviewer"] for row in self.item(now)["reviews"]],
                                 list(order))
                found = self.progress(now)
                self.assertEqual((found["reviewed"], found["judged_twice"], found["agreed"]),
                                 (1, 1, 1))

    def test_a_disagreement_counts_for_nobody_until_it_is_settled(self):
        first = self.dataset()
        bens, cals = (self.sheet(first, name) for name in ("ben", "cal"))
        now, _ = self.read_back(first, self.fill(bens, q1="accept"), "ben")
        now, _ = self.read_back(now, self.fill(cals, q1="reject"), "cal")
        found = self.progress(now)
        self.assertEqual((found["reviewed"], found["rejected"], found["disputed"]), (0, 0, 1))
        # Cal reads it again and agrees. What was said first is still on the record.
        now, _ = self.read_back(now, self.fill(cals, q1="accept"), "cal")
        self.assertEqual(self.progress(now)["reviewed"], 1)
        self.assertEqual([(row["reviewer"], row["decision"])
                          for row in self.item(now)["superseded"]], [("cal", "reject")])

    def test_one_question_decided_twice_in_a_sheet_is_decided_by_neither(self):
        first = self.dataset()
        row = self.rows(self.sheet(first, "ben"))[0]
        for second in ("reject", "accept"):
            with self.subTest(second):
                twice = self.write([{**row, "decision": "accept"}, {**row, "decision": second}])
                new, said = self.read_back(first, twice, "ben")
                self.assertEqual(new, first)
                self.assertIn("q1: decided more than once", said)

    def test_the_same_sheet_read_twice_changes_nothing_the_second_time(self):
        first = self.dataset()
        sheet = self.fill(self.sheet(first, "ben"), q1="accept")
        now, _ = self.read_back(first, sheet, "ben")
        new, said = self.read_back(now, sheet, "ben")
        self.assertEqual(new, now)
        self.assertIn("already", said)
        # The rest of the sheet, filled in later, is still read.
        now, said = self.read_back(now, self.fill(sheet, q1="accept", q2="accept"), "ben")
        self.assertEqual(self.progress(now)["reviewed"], 2, said)

    def test_two_people_cannot_write_one_file(self):
        first, taken = self.dataset(), self.path("json")
        taken.write_text("somebody else's", encoding="utf-8")
        said, good = self.command(first, "--reviews", self.fill(self.sheet(first, "ben"),
                                  q1="accept"), "--reviewer", "ben", "--out", taken)
        self.assertFalse(good)
        self.assertEqual(taken.read_text(encoding="utf-8"), "somebody else's")
        # Nor where the other's appeared after this one looked.
        with patch.object(Path, "exists", return_value=False):
            said, good = self.command(first, "--sheet", taken, "--reviewer", "ben")
        self.assertFalse(good)
        self.assertIn("exists. Name a new file.", said)
        self.assertEqual(taken.read_text(encoding="utf-8"), "somebody else's")


class KeptDecisionTests(Desk, SimpleTestCase):
    """A decision already in the file is held to the same rule as one in a sheet."""

    def reviewed(self):
        return self.decided(self.dataset(), "ben", q1="accept", q2="reject")

    def test_a_question_edited_after_its_review_no_longer_counts(self):
        good = self.reviewed()
        self.assertEqual(self.progress(good)["reviewed"], 1)
        for cells in ({"question": "Who pays for billing?"}, {"expected": ["billing-v2"]},
                      {"domain": "finance"}, {"author": "dee"}, {"split": "heldout"}):
            with self.subTest(cells):
                edited = self.edit(good, 1, **cells)
                found = self.progress(edited)
                self.assertEqual((found["ok"], found["reviewed"], found["stale"]), (False, 0, 1))
                self.assertIn("q1", " ".join(found["wrong"]))
                # And it is asked again, of the person who accepted the old one too.
                self.assertIn("q1", [row["id"] for row in self.rows(self.sheet(edited, "ben"))])

    def test_a_rejection_is_as_current_as_an_acceptance(self):
        """Or a hard question could be left out of the score by a decision about another."""
        edited = self.edit(self.reviewed(), 2, expected=["exports-v2"])
        found = self.progress(edited)
        self.assertEqual((found["ok"], found["rejected"], found["waiting"]), (False, 0, 2))
        unsaid = self.edit(self.dataset(), 1, review={"state": "rejected", "reviewer": "ben"})
        self.assertFalse(self.progress(unsaid)["ok"])

    def test_decisions_from_before_this_are_asked_again_and_kept_as_history(self):
        """They do not say what they were about, so nobody can say they still hold."""
        old = draft(1, review={"state": "reviewed", "reviewer": "ben",
                               "reviewed_at": "2026-12-01"},
                    reviews=[{"reviewer": "ben", "decision": "accept", "at": "2026-12-01"}])
        first = self.dataset(old, draft(2))
        found = self.progress(first)
        self.assertEqual((found["ok"], found["reviewed"], found["stale"]), (False, 0, 1))
        new = self.path("json")
        said, good = self.command(first, "--reopen", "--out", new)
        self.assertTrue(good, said)
        self.assertIn("1 question(s)", said)
        item = self.item(new)
        self.assertEqual((item["review"]["state"], item["reviews"]), ("draft", []))
        self.assertEqual(item["superseded"], old["reviews"])
        now = self.decided(new, "ben", q1="accept")
        self.assertEqual(self.progress(now)["reviewed"], 1)
        self.assertEqual(self.item(now)["superseded"], old["reviews"])

    def test_reopening_leaves_what_still_holds_alone(self):
        good, new = self.reviewed(), self.path("json")
        said, ended_well = self.command(good, "--reopen", "--out", new)
        self.assertFalse(ended_well)
        self.assertIn("Nothing to reopen", said)
        self.assertFalse(new.exists())

    def test_history_says_who_wrote_and_who_decided_what(self):
        now = self.reviewed()
        now = self.decided(now, "cal", q3={"decision": "change", "new_domain": "security",
                                           "note": "It is a control."})
        now = self.decided(now, "ana", q3="accept")
        item = self.item(now, 3)
        change = item["superseded"][-1]
        self.assertEqual(
            (change["reviewer"], change["decision"], change["was"], change["was_domain"],
             change["was_author"], change["note"]),
            ("cal", "change", ["billing-v1"], "ops", "ana", "It is a control."))
        self.assertEqual([(row["reviewer"], row["decision"]) for row in item["reviews"]],
                         [("ana", "accept")])

    def test_a_change_that_changes_nothing_is_refused(self):
        """It made the reviewer the author, and let the author approve their own question."""
        first = self.dataset()
        for cells in ({"new_expected": "billing-v1"}, {"new_domain": "ops"}):
            new, said = self.read_back(first, self.fill(
                self.sheet(first, "ben"), q1={"decision": "change", **cells}), "ben")
            self.assertEqual(new, first)
            self.assertIn("already says", said)

    def test_one_person_is_one_person_however_their_name_is_stored(self):
        """One keyboard writes an accent as a letter, another as two."""
        first = self.dataset(draft(1, author="José Ruiz"))
        self.assertEqual(self.rows(self.sheet(first, "José Ruiz")), [])
        self.assertEqual(self.rows(self.sheet(first, "José​ Ruiz")), [])


class AnyOrderTests(SimpleTestCase):
    """Five people, sheets going out and coming back late, in four hundred orders.

    What each row showed is written down here as it goes out, by this test and not by
    the code it tests, and compared with the question when the decision is taken.
    """

    people = ("ana", "ben", "cal", "dee", "eve")
    sources = ("Runbook", "Retention", "KAN-4", "Export guide", "Risk register")

    def says(self, item):
        return (item["question"], tuple(item["expected"]), item["domain"], item["author"],
                item["split"])

    def play(self, chance):
        data = {"name": "set", "version": 1,
                "items": [draft(n, author=chance.choice(self.people)) for n in (1, 2, 3)]}
        out, taken, accepted = [], 0, {}
        for step in range(40):
            if not out or chance.random() < 0.4:
                person = chance.choice(self.people)
                for row in eval_dataset.sheet(data, person):
                    item = next(item for item in data["items"] if item["id"] == row["id"])
                    out.append((person, row, self.says(item)))
            elif chance.random() < 0.1:  # Somebody edits the file itself.
                chance.choice(data["items"])["expected"] = [chance.choice(self.sources)]
                data.setdefault("dataset_id", "set")
            else:
                person, row, showed = chance.choice(out)
                item = next(item for item in data["items"] if item["id"] == row["id"])
                now = self.says(item)
                decision = chance.choice(("accept", "accept", "reject", "change"))
                done, refused = eval_dataset.apply_reviews(data, [
                    {**row, "decision": decision, "new_expected": chance.choice(self.sources)}],
                    person, f"day {step}")
                self.assertEqual(done + len(refused), 1)
                if done:
                    taken += 1
                    self.assertEqual(showed, now)  # They were shown what it said.
                    self.assertNotEqual(person, now[3])
                    if decision == "accept":
                        accepted.setdefault(row["id"], set()).add((person, now))
            counted = 0
            for item in data["items"]:
                if eval_dataset.standing(item) == "reviewed":
                    counted += 1
                    self.assertTrue(any(
                        seen == self.says(item) for _, seen in accepted.get(item["id"], ())))
            self.assertEqual(eval_dataset.progress(data)["reviewed"], counted)
            # Every decision anybody ever took is still in the file, and once.
            self.assertEqual(taken, sum(
                len(item.get("reviews", [])) + len(item.get("superseded", []))
                for item in data["items"]))
        return counted, taken

    def test_nothing_counts_that_its_reviewer_was_not_shown(self):
        played = [self.play(random.Random(seed)) for seed in range(400)]
        # It is worth nothing if nothing was ever decided, or ever counted.
        self.assertGreater(sum(taken for _, taken in played), 2000)
        self.assertGreater(sum(counted for counted, _ in played), 200)


class HeldOutScoreTests(Desk, TestCase):
    """A decision that does not hold reaches no figure anybody would approve on."""

    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        super().setUp()
        add_knowledge(self.owner, self.app.pk, "Retention policy",
                      "Audit events are kept for six years.")
        add_knowledge(self.owner, self.app.pk, "Export runbook",
                      "Exports run nightly and the on-call engineer checks them.")
        entries = list(sources_for(self.app.pk))
        data, quality = build_graph(entries, len(entries))
        self.revision = GraphRevision.objects.create(
            application=self.app, number=1, fingerprint="f", data=data, quality=quality,
            published_at=timezone.now())

    def test_only_a_current_review_is_scored(self):
        first = self.dataset(
            draft(1, "Retention", question="How long are audit events kept?", split="heldout"),
            draft(2, "Export runbook", question="Who checks the nightly exports?",
                  split="heldout"))
        stale = self.fill(self.sheet(first, "ben"), q1="accept", q2="accept")
        now = self.decided(first, "cal", q1={"decision": "change", "new_expected": "Wiki"})
        now, _ = self.read_back(now, stale, "ben")

        def scored(path):
            found = eval_dataset.score(
                self.app, self.revision, eval_dataset.load(path), split="heldout")
            return [row["id"] for row in found["rows"]]

        self.assertEqual(scored(now), ["q2"])
        edited = self.edit(now, 2, expected=["Retention"])
        self.assertEqual(scored(edited), [])
        said, good = self.command(edited, "--score", self.app.pk, "--split", "heldout")
        self.assertFalse(good, said)
        self.assertNotIn("heldout (v1", said)
        # Re-read as it now is, it counts again.
        now = self.decided(now, "ben", q1="accept")
        self.assertEqual(scored(now), ["q1", "q2"])
        said, good = self.command(now, "--score", self.app.pk, "--split", "heldout")
        self.assertTrue(good, said)
