"""The tools that answer gates waiting on people or an environment (review gates A9-H6).

None of these can *pass* such a gate. What is held here is the other half: that
each tool counts what it is shown correctly, and that a gap - nobody watching, a
file missing, a question nobody reviewed - never reads as a pass.
"""

import csv
import importlib.util
import itertools
import json
import random
import re
import sys
import tempfile
import time
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from digitalbrain.configuration import PERMISSION_HOURS, load_config
from platform_core import (
    delegated_access,
    eval_dataset,
    load_mixed,
    measure_agents,
    permission_rate,
    permissions,
)
from platform_core.fetching import FetchError
from platform_core.models import AIConfiguration, AIUsage, KnowledgeEntry

from . import test_documents, test_permissions

ROOT = Path(__file__).resolve().parents[2]


def tool(name):
    folder = ROOT / "revalidation/tools"
    spec = importlib.util.spec_from_file_location(name, folder / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    with patch.object(sys, "path", [str(folder), *sys.path]):  # As when it is run by name.
        spec.loader.exec_module(module)
    return module


class PermissionHoursTests(SimpleTestCase):
    """B9: a deployment may promise a shorter delay than three days, never a longer one."""

    def config(self, table):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.toml"
            path.write_text(
                'mode = "development"\nhosts = ["localhost"]\n'
                f'secret_directory = "{Path(folder).as_posix()}"\n{table}',
                encoding="utf-8",
            )
            with patch.dict("os.environ", {"DIGITAL_BRAIN_CONFIG": str(path)}):
                return load_config()

    def test_only_shorter_windows_are_accepted(self):
        for table, good in (
            ("[permissions]\nrecheck_hours = 4\nexpires_hours = 12\n", True),
            ("[permissions]\nexpires_hours = 72\n", True),
            ("[permissions]\nexpires_hours = 73\n", False),
            ("[permissions]\nrecheck_hours = 25\n", False),
            ("[permissions]\nrecheck_hours = 0\n", False),
            ("[permissions]\nrecheck_hours = true\n", False),
            ("[permissions]\nexpires_hours = 12.5\n", False),
            # One missed import must not close every record.
            ("[permissions]\nrecheck_hours = 12\nexpires_hours = 12\n", False),
            ("[permissions]\nexpires_hours = 24\n", False),  # recheck is still 24
            ("[permissions]\nforever = 1\n", False),
        ):
            with self.subTest(table):
                if good:
                    self.config(table)
                else:
                    with self.assertRaises(ImproperlyConfigured):
                        self.config(table)

    def test_the_defaults_are_what_they_were(self):
        self.assertEqual(PERMISSION_HOURS, {"recheck_hours": 24, "expires_hours": 72})
        self.assertEqual((permissions.RECHECK_HOURS, permissions.EXPIRES_HOURS), (24, 72))


class Board(TestCase):
    """Two members and a Jira board; the viewer may not open KAN-1."""

    setUp = test_permissions.EnforcementTests.setUp
    import_board = test_permissions.EnforcementTests.import_board
    publish = test_permissions.EnforcementTests.publish

    def sign_in(self, user):
        self.client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")


class ReaderSizesTests(Board):
    """A10: how big a version is counts records; a reader is told of theirs."""

    def page(self, user, view):
        self.sign_in(user)
        response = self.client.get(reverse("graph", args=[self.app.pk]), {"view": view})
        self.assertEqual(response.status_code, 200)
        return response.context

    def test_a_reader_with_records_hidden_is_told_the_size_of_their_own_copy(self):
        from platform_core.models import GraphRevision

        self.publish()
        whole = GraphRevision.objects.get(application=self.app).quality
        owner, viewer = self.page(self.owner, "map"), self.page(self.viewer, "map")
        self.assertEqual(owner["source_count"], whole["source_count"])
        self.assertFalse(owner["sizes_hidden"])
        self.assertEqual(viewer["source_count"], whole["source_count"] - 1)
        mine = viewer["graph_quality"]
        self.assertEqual(mine["processed_sources"], whole["processed_sources"] - 1)
        self.assertLess(mine["nodes"], whole["nodes"])
        self.assertEqual(mine["coverage_percent"], 100)
        # What the version itself records is untouched.
        self.assertEqual(GraphRevision.objects.get(application=self.app).quality, whole)

    def test_exported_counts_are_the_readers_too(self):
        self.publish()
        sizes = {}
        for user in (self.owner, self.viewer):
            self.sign_in(user)
            found = json.loads(
                self.client.get(reverse("graph", args=[self.app.pk]), {"format": "json"}).content
            )
            self.assertEqual(found["quality"]["nodes"], len(found["graph"]["nodes"]))
            sizes[user.username] = found["quality"]["source_count"]
        self.assertEqual(sizes[self.viewer.username], sizes[self.owner.username] - 1)

    def test_other_versions_sizes_are_not_shown_to_somebody_with_records_hidden(self):
        self.publish()
        self.assertTrue(self.page(self.viewer, "versions")["sizes_hidden"])
        self.assertFalse(self.page(self.owner, "versions")["sizes_hidden"])

    def test_how_far_a_version_moved_counts_only_what_a_reader_may_open(self):
        from platform_core.graphs import (
            hidden_sources,
            published_revision,
            revision_added,
            revision_drift,
        )

        self.publish()
        version, hidden = published_revision(self.app.pk), {str(self.secret.pk)}
        self.assertEqual({str(pk) for pk in hidden_sources(self.app, self.viewer)}, hidden)
        # The record only the owner may open is retired.
        KnowledgeEntry.objects.filter(pk=self.secret.pk).update(active=False)
        self.assertEqual(revision_drift(version, self.app.pk), (1, 2))
        self.assertEqual(revision_drift(version, self.app.pk, hidden), (0, 1))
        self.assertEqual(revision_added(version, self.app.pk, hidden), 0)


class PermissionRateTests(Board):
    """B10: what a real board's own questions cost, asked read-only and bounded."""

    def measured(self, calls=200, answer=None):
        self.jira.calls.clear()
        with patch("platform_core.connector_kinds.api_json", side_effect=answer or self.jira):
            return permission_rate.measure(self.connector, self.app, "token", calls)

    def access(self):
        fields = ("pk", "access_principals", "access_checked_at")
        return list(KnowledgeEntry.objects.order_by("pk").values_list(*fields))

    def test_it_asks_each_member_about_each_issue_and_writes_nothing(self):
        before = self.access()
        found = self.measured()
        self.assertEqual((found["asked"], found["answered"], found["failed"]), (4, 4, 0))
        self.assertEqual((found["board"]["records"], found["board"]["members"]), (2, 2))
        self.assertTrue(found["board"]["keeps_up"])
        self.assertFalse(found["scheduled"])
        self.assertEqual(before, self.access())

    def test_it_stops_at_the_number_asked_for(self):
        self.assertEqual(self.measured(calls=3)["asked"], 3)
        self.assertEqual(len(self.jira.calls), 3)

    def test_it_stops_at_the_first_slow_down(self):
        def slow(url, headers, *, label):
            if len(self.jira.calls) == 2:
                refused = ValidationError("Jira said to slow down.")
                refused.http_status = 429
                raise refused
            return self.jira(url, headers, label=label)

        found = self.measured(answer=slow)
        self.assertEqual((found["slowed_down_at"], found["answered"]), (3, 2))
        self.assertEqual(len(self.jira.calls), 2)

    def test_what_a_board_of_any_size_needs(self):
        small = permission_rate.project(400, 10, 100)
        self.assertTrue(small["keeps_up"] and small["within_recheck"])
        large = permission_rate.project(100000, 200, 200)
        self.assertFalse(large["keeps_up"])
        self.assertEqual(large["questions"], 20000000)

    def test_only_an_owner_measures(self):
        board, out = str(self.connector.pk), StringIO()
        with self.assertRaisesMessage(CommandError, "Only an owner"):
            call_command("permission_rate", board, "--as", self.viewer.username, stdout=out)
        with (
            patch("platform_core.connectors.credential", return_value="token"),
            patch("platform_core.connector_kinds.api_json", side_effect=self.jira),
        ):
            call_command("permission_rate", board, "--as", self.owner.username, stdout=out)
        self.assertEqual(json.loads(out.getvalue())["answered"], 4)
        self.assertNotIn("KAN-", out.getvalue())


class DelegatedAccessTests(SimpleTestCase):
    """A9: every person's own token against every record, and no benefit of the doubt."""

    scenario = {
        "system": "servicenow",
        "site": "https://acme.service-now.com",
        "people": ["reader-a", "reader-b"],
        "records": [
            {"table": "kb_knowledge", "id": "a1", "may_open": ["reader-a"]},
            {"table": "kb_knowledge", "id": "b2", "may_open": ["reader-a", "reader-b"]},
        ],
    }

    def run_as(self, opens, scenario=None, tokens=None, before=None):
        """`opens(token, record id)` is an HTTP status, or None for no answer."""
        asked = []

        def fetch(url, *, headers):
            token, record = headers["Authorization"].split()[1], re.search(r"/(\w+)\?", url)[1]
            asked.append(url)
            status = opens(token, record)
            if status != 200:
                raise FetchError("refused", status=status)

        with tempfile.TemporaryDirectory() as folder:
            for name in ("reader-a", "reader-b"):
                path = Path(folder) / f"delegated_{name}"
                path.write_text((tokens or {}).get(name, f"token-{name}"), encoding="utf-8")
                path.chmod(0o600)
            with (
                override_settings(SECRET_DIRECTORY=Path(folder)),
                patch("platform_core.delegated_access.fetch", side_effect=fetch),
            ):
                return delegated_access.run(scenario or self.scenario, before), asked

    def test_a_grant_that_behaves_passes(self):
        def opens(token, record):
            return 404 if (token, record) == ("token-reader-b", "a1") else 200

        found, asked = self.run_as(opens)
        self.assertTrue(found["passed"])
        self.assertEqual(len(asked), 4)
        self.assertTrue(asked[0].startswith("https://acme.service-now.com/api/now/table/"))
        self.assertNotIn("token-reader", json.dumps(found))

    def test_a_grant_that_opens_everything_fails(self):
        found, _ = self.run_as(lambda token, record: 200)
        self.assertEqual((found["passed"], found["opened_wrongly"]), (False, 1))

    def test_an_expired_token_or_no_answer_is_not_a_refusal(self):
        for status in (401, 500, None):
            with self.subTest(status):

                def opens(token, record, status=status):
                    return status if (token, record) == ("token-reader-b", "a1") else 200

                found, _ = self.run_as(opens)
                self.assertEqual((found["passed"], found["unclear"]), (False, 1))

    def test_a_scenario_that_could_not_fail_does_not_pass(self):
        everyone = [{**row, "may_open": ["reader-a", "reader-b"]}
                    for row in self.scenario["records"]]
        found, _ = self.run_as(lambda token, record: 200, {**self.scenario, "records": everyone})
        self.assertEqual((found["passed"], found["proves_something"]), (False, False))

    def test_access_taken_away_is_asked_again(self):
        """A grant that opens the right things on one day says nothing of the day after
        somebody is removed, which is the half that leaks."""
        def opens(token, record):
            return 404 if (token, record) == ("token-reader-b", "a1") else 200

        first, _ = self.run_as(opens)
        self.assertIsNone(first["revocation"])
        kb = {"table": "kb_knowledge"}
        later = {**self.scenario, "records": [
            {**kb, "id": "b2", "may_open": ["reader-a"]},
            {**kb, "id": "a1", "may_open": ["reader-a"]},
        ]}
        found, _ = self.run_as(
            lambda token, record: 404 if token == "token-reader-b" else 200, later, before=first)
        self.assertEqual(found["revocation"],
                         {"taken_away": 1, "still_open": 0, "unclear": 0, "proved": True})
        self.assertNotIn("a1", json.dumps(found["rows"]))  # An id is the tenant's.
        found, _ = self.run_as(opens, later, before=first)
        self.assertEqual((found["passed"], found["revocation"]["proved"]), (False, False))
        # Nobody was removed, so nothing about removing them is known.
        found, _ = self.run_as(opens, before=first)
        self.assertEqual((found["passed"], found["revocation"]["proved"]), (True, False))
        with self.assertRaisesMessage(ValidationError, "earlier"):
            self.run_as(opens, before={"system": "sharepoint"})

    def test_two_people_with_one_token_compare_nothing(self):
        same = {"reader-a": "same", "reader-b": "same"}
        with self.assertRaisesMessage(ValidationError, "same token"):
            self.run_as(lambda token, record: 200, tokens=same)

    def test_a_scenario_cannot_name_another_path_or_host(self):
        for change in (
            {"site": "http://acme.service-now.com"},
            {"records": [{"table": "../admin", "id": "a1", "may_open": []}]},
            {"records": [{"table": "kb", "id": "a/b", "may_open": []}]},
            {"records": [{"table": "kb", "id": "a1", "may_open": ["somebody-else"]}]},
            {"people": ["../../etc/passwd", "reader-b"]},
            {"system": "confluence"},
        ):
            with self.subTest(change), self.assertRaises(ValidationError):
                delegated_access.checked({**self.scenario, **change})


class AvailabilityTests(SimpleTestCase):
    """D6: time nobody watched is unknown, and unknown is never up."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tool = tool("availability")

    def log(self, hours, every=60, down=(), missing=()):
        start, rows = datetime(2027, 1, 1, tzinfo=UTC), []
        for number in range(hours * 3600 // every + 1):
            minute = number * every / 60
            if any(a <= minute < b for a, b in missing):
                continue
            rows.append({
                "at": (start + timedelta(minutes=minute)).isoformat(),
                "up": not any(a <= minute < b for a, b in down), "ms": 5, "every": every,
            })
        return rows

    def test_a_day_up_throughout_meets_its_target(self):
        found = self.tool.report(self.log(24), 1, 99.9)
        self.assertTrue(found["met"])
        self.assertEqual((found["up_with_unknown_as_down"], found["outages"]), (100, 0))

    def test_an_outage_is_counted_once_and_by_its_length(self):
        found = self.tool.report(self.log(24, down=[(60, 63), (600, 601)]), 1, 99.9)
        self.assertFalse(found["met"])
        self.assertEqual((found["down_minutes"], found["outages"]), (4, 2))
        self.assertEqual(found["longest_outage_minutes"], 3)

    def test_an_hour_nobody_watched_is_not_up(self):
        found = self.tool.report(self.log(24, missing=[(60, 120)]), 1, 99.9)
        self.assertEqual(found["up_of_time_watched"], 100)
        self.assertLess(found["up_with_unknown_as_down"], 97)
        self.assertFalse(found["met"])

    def test_a_short_watch_meets_nothing(self):
        found = self.tool.report(self.log(24), 30, 99.9)
        self.assertFalse(found["met"])
        self.assertIn("less than 30 days", found["why"])
        self.assertFalse(self.tool.report([], 30, 99.9)["met"])

    def test_maintenance_is_said_so_an_approver_sees_what_was_left_out(self):
        """D6: thirty days, all but an hour of them called maintenance, reads as met."""
        rows = self.log(24)
        start, end = rows[0]["at"], rows[-1]["at"]
        found = self.tool.report(rows, 1, 99.9, [(start, end)])
        self.assertAlmostEqual(found["maintenance_minutes"], 1440, delta=2)
        self.assertEqual(self.tool.report(rows, 1, 99.9)["maintenance_minutes"], 0)

    def test_agreed_maintenance_leaves_the_window(self):
        rows = self.log(24, down=[(60, 120)])
        window = [["2027-01-01T01:00:00+00:00", "2027-01-01T02:00:00+00:00"]]
        self.assertFalse(self.tool.report(rows, 1, 99.9)["met"])
        self.assertTrue(self.tool.report(rows, 1, 99.9, window)["met"])

    def test_a_cut_line_in_the_log_is_not_an_answer(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "up.jsonl"
            path.write_text(json.dumps(self.log(1)[0]) + '\n{"at": "2027-01', encoding="utf-8")
            rows = self.tool.read(path)
            self.assertEqual((len(rows), rows[1]), (2, None))
            self.assertEqual(self.tool.report(rows, 1, 99.9)["ignored_lines"], 1)

    def test_only_this_services_own_answer_is_up(self):
        class Opener:
            """An opener and its own answer: `with opener.open(...) as answer`."""

            status = 200

            def __init__(self, body):
                self.body = body

            def open(self, url, timeout):
                if isinstance(self.body, Exception):
                    raise self.body
                return self

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, most):
                return self.body

        for body, up in (
            (b'{"status": "ready"}', True),
            (b'{"status": "unavailable"}', False),
            (b"<html>Sign in</html>", False),
            (b"[]", False),
            (TimeoutError(), False),
        ):
            with self.subTest(body):
                self.assertEqual(self.tool.probe("https://x.example", Opener(body))["up"], up)


class UsabilityTests(SimpleTestCase):
    """E11: enough people, alone, in time - and nobody's average hides who gave up."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tool = tool("usability")

    def sessions(self, people=12, **changes):
        rows = []
        for number in range(people):
            for task in self.tool.TASKS:
                rows.append({
                    "participant": f"P{number:02}",
                    "role": ("owner", "viewer", "operator")[number % 3],
                    "task": task, "completed": "y", "helped": "n", "seconds": "120", **changes,
                })
            best = {q: "5" if n % 2 else "1" for n, q in enumerate(self.tool.QUESTIONS, 1)}
            rows[-1].update(best)
        return rows

    def test_good_sessions_meet_it(self):
        found = self.tool.score(self.sessions())
        self.assertTrue(found["met"], found["checks"])
        self.assertEqual(found["usability_scale"]["average"], 100)

    def test_too_few_people_never_do(self):
        found = self.tool.score(self.sessions(people=4))
        self.assertEqual((found["met"], found["checks"]["enough_people"]), (False, False))
        self.assertFalse(self.tool.score([])["met"])

    def test_giving_up_quickly_is_not_fast(self):
        rows = self.sessions()
        for row in rows:
            if row["task"] == "first_answer" and row["participant"] < "P08":
                row.update(completed="n", seconds="20")
        found = self.tool.score(rows)
        self.assertIsNone(found["tasks"]["first_answer"]["median_seconds"])
        self.assertFalse(found["checks"]["first_answer_time"] or found["checks"]["unassisted"])

    def test_help_is_not_unassisted(self):
        self.assertEqual(self.tool.score(self.sessions(helped="y"))["unassisted_percent"], 0)

    def test_the_scale_is_scored_as_published(self):
        self.assertEqual(self.tool.sus([3] * 10), 50)
        self.assertEqual(self.tool.sus([4, 2] * 5), 75)

    def test_a_bad_row_is_named_and_fails_the_file(self):
        rows = self.sessions()
        rows[0]["seconds"] = "fast"
        rows.append(dict(rows[1]))
        found = self.tool.score(rows)
        self.assertEqual((found["met"], len(found["wrong"])), (False, 2))

    def test_a_rate_carries_its_interval(self):
        low, high = self.tool.interval(9, 10)
        self.assertLess(low, 60)
        self.assertGreater(high, 97)


class RecoveryWatchTests(SimpleTestCase):
    """What the recovery drill calls an outage, with a server that is made up."""

    def setUp(self):
        self.drill, self.up = tool("recovery_drill"), True
        held = patch.object(self.drill, "ready", lambda port: self.up)
        held.start()
        self.addCleanup(held.stop)

    def test_an_outage_that_ends_before_the_action_returns_is_seen(self):
        # Promoting a standby returns once it serves: the first CI run waited
        # 180 seconds for an outage that had been and gone.
        def fail_over():
            self.up = False
            time.sleep(0.5)
            self.up = True
            time.sleep(0.2)

        took = self.drill.recover_after(0, fail_over, limit=10)
        self.assertGreaterEqual(took, 0.4)
        self.assertLess(took, 5)

    def test_a_server_that_never_noticed_is_not_a_recovery(self):
        with self.assertRaisesMessage(RuntimeError, "never noticed"):
            self.drill.recover_after(0, lambda: None, limit=10, notice=0.5)

    def test_a_server_that_stays_down_is_not_a_recovery(self):
        def lose():
            self.up = False

        with self.assertRaisesMessage(RuntimeError, "did not become ready again"):
            self.drill.recover_after(0, lose, limit=1)


class GatesTests(SimpleTestCase):
    """H5, H6: what is missing is never met."""

    gate = [{
        "id": "X1", "title": "T", "approvers": ["data-owner"],
        "evidence": [{"file": "x.json", "tool": "a tool", "checks": [
            ["ok", "is", True], ["a.minutes", "<=", 60], ["phase:peak.met", "is", True],
        ]}],
    }]
    person = {"by": "Sam", "role": "data-owner", "on": "2027-01-10", "until": "2027-06-30",
              "decision": "approved"}
    good = {"ok": True, "a": {"minutes": 12}, "phases": [{"phase": "peak", "met": True}]}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tool = tool("gates")

    def state(self, evidence, approval):
        with tempfile.TemporaryDirectory() as folder:
            if evidence is not None:
                (Path(folder) / "x.json").write_text(json.dumps(evidence), encoding="utf-8")
            if approval is not None:
                bound = self.tool.binding(self.gate[0], folder)
                (Path(folder) / "approvals.json").write_text(
                    json.dumps({"X1": {**bound, **approval}}), encoding="utf-8")
            found = self.tool.judge(self.gate, folder, date(2027, 2, 1))
        return found["gates"][0]["state"], found["go"]

    def test_everything_there_and_good_is_attested_and_never_a_go(self):
        self.assertEqual(self.state(self.good, self.person), ("attested", False))

    def test_anything_missing_is_no_evidence(self):
        for evidence, approval in (
            (None, self.person),
            (self.good, None),
            (self.good, {**self.person, "by": " "}),
            (self.good, {**self.person, "on": "2027-03-01"}),
            (self.good, {**self.person, "on": "soon"}),
            ({**self.good, "a": {}}, self.person),
            ({**self.good, "a": {"minutes": None}}, self.person),
            ({**self.good, "phases": []}, self.person),
        ):
            with self.subTest(evidence=evidence, approval=approval):
                self.assertEqual(self.state(evidence, approval), ("no evidence", False))

    def test_a_bad_figure_or_a_refusal_is_not_met(self):
        for evidence, approval in (
            ({**self.good, "ok": False}, self.person),
            ({**self.good, "ok": 1}, self.person),  # not the same as true
            ({**self.good, "a": {"minutes": 61}}, self.person),
            (self.good, {"decision": "declined", "by": "Sam"}),
        ):
            with self.subTest(evidence=evidence, approval=approval):
                self.assertEqual(self.state(evidence, approval), ("not met", False))

    def test_recovery_and_delegated_access_ask_for_the_whole_of_what_was_agreed(self):
        """`passed` typed into a file said a restore held the files, keys and records."""
        gates = {gate["id"]: gate for gate in json.loads(
            self.tool.GATES.read_text(encoding="utf-8"))["gates"]}
        drill = {"passed": True, "revision": "a" * 40, "environment": "staging",
                 "restore_minutes": 20, "recovery_point_minutes": 5,
                 "outcome": {"point_in_time": True, "lost_server": True}}
        whole = {"ok": True, "complete": True}
        access = {"passed": True, "revocation": {"proved": True}}
        for gate, files, state in (
            ("D4", {"D4-recovery.json": drill, "D4-restore-check.json": whole}, "attested"),
            ("D4", {"D4-recovery.json": drill}, "no evidence"),
            ("D4", {"D4-recovery.json": drill,
                    "D4-restore-check.json": {"ok": True, "complete": False}}, "not met"),
            ("D4", {"D4-recovery.json": {**drill, "outcome": {"point_in_time": True}},
                    "D4-restore-check.json": whole}, "no evidence"),
            ("A9", {"A9-sharepoint.json": access, "A9-servicenow.json": access}, "attested"),
            ("A9", {"A9-sharepoint.json": access,
                    "A9-servicenow.json": {"passed": True, "revocation": None}}, "no evidence"),
        ):
            with self.subTest(gate=gate, files=files), tempfile.TemporaryDirectory() as folder:
                for name, held in files.items():
                    (Path(folder) / name).write_text(json.dumps(held), encoding="utf-8")
                bound = self.tool.binding(gates[gate], folder)
                (Path(folder) / "approvals.json").write_text(json.dumps({gate: [
                    {**bound, **self.person, "by": f"Person {n}", "role": role}
                    for n, role in enumerate(gates[gate]["approvers"])
                ]}), encoding="utf-8")
                found = self.tool.judge([gates[gate]], folder, date(2027, 2, 1))
                self.assertEqual(found["gates"][0]["state"], state)

    def test_every_open_gate_is_listed_and_nothing_committed_meets_one(self):
        gates = json.loads(self.tool.GATES.read_text(encoding="utf-8"))["gates"]
        self.assertEqual(
            [gate["id"] for gate in gates],
            ["A9", "A10", "B9", "B10", "D4", "D5", "D6", "E11", "F3", "F6", "G2", "G3", "H5",
             "H6"],
        )
        found = self.tool.judge(gates, ROOT / "revalidation/evidence")
        self.assertEqual((found["met"], found["go"]), (0, False))


def put(data, path, held):
    """A copy of evidence with one figure changed, or taken out where `held` is `...`."""
    first, _, rest = path.partition(".")
    made = dict(data)
    if rest:
        made[first] = put(made[first], rest, held)
    elif held is ...:
        del made[first]
    else:
        made[first] = held
    return made


class EvidenceTests(SimpleTestCase):
    """P7: a figure that cannot be one passed, and two files agreed on a digest of nothing."""

    #: What `eval_dataset --progress` says of a dataset that is ready to be approved.
    progress = {
        "dataset": {"sha256": "d" * 64}, "ok": True, "reviewed": 500, "stale": 0, "disputed": 0,
        "ambiguous": 0, "reviewers": 2, "by_split": {"dev": 420, "heldout": 80},
    }
    live = {
        "revision": "a" * 40, "dataset": "d" * 64, "spent": 5, "approved_budget": 10,
        "questions": 500, "top_three": 465, "top_three_share": 0.93,
        "heldout": {"questions": 80, "top_three": 72, "top_three_share": 0.9},
        "claims": 1000, "claims_supported": 960, "claim_support_share": 0.96,
        "disclosures": 0, "agents_not_worse": True, "drift_within_tolerance": True,
    }

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tool = tool("gates")
        cls.gates = json.loads(cls.tool.GATES.read_text(encoding="utf-8"))
        cls.by_id = {gate["id"]: gate for gate in cls.gates["gates"]}

    def folder(self, name, pk, progress=None, live=None):
        """The evidence, and an approval of exactly that from everybody asked."""
        folder, gate, today = Path(name), self.by_id[pk], date.today()
        for file, held in (("F3-progress.json", progress), ("F6-live-evaluation.json", live)):
            if held is not None:
                (folder / file).write_text(
                    held if isinstance(held, str) else json.dumps(held), encoding="utf-8")
        bound = self.tool.binding(gate, folder)
        (folder / "approvals.json").write_text(json.dumps({pk: [
            {**bound, "by": f"Person {n}", "role": role, "on": today.isoformat(),
             "until": (today + timedelta(days=30)).isoformat(), "decision": "approved"}
            for n, role in enumerate(gate["approvers"])
        ]}), encoding="utf-8")
        return folder

    def judged(self, pk, progress=None, live=None):
        """(state, what it says) from the reader and from the command, which must agree."""
        with tempfile.TemporaryDirectory() as name:
            folder = self.folder(name, pk, progress, live)
            row = self.tool.judge([self.by_id[pk]], folder)["gates"][0]
            with patch("sys.stdout", StringIO()) as said:
                self.assertEqual(self.tool.main([str(folder)]), 1)
        line = next(line for line in said.getvalue().splitlines() if f" {pk} " in line)
        self.assertTrue(line.startswith(row["state"]), line)
        self.assertIn("no-go", said.getvalue())
        return row["state"], "\n".join(row["why"])

    def test_good_evidence_is_attested(self):
        self.assertEqual(self.judged("F3", self.progress)[0], "attested")
        self.assertEqual(self.judged("F6", self.progress, self.live)[0], "attested")

    def test_the_evaluations_own_files_are_no_longer_accepted(self):
        for digest in ("", "mistake", 123, True, None):
            with self.subTest(digest):
                state, why = self.judged(
                    "F6", put(self.progress, "dataset.sha256", digest),
                    {**self.live, "dataset": digest, "top_three_share": 90,
                     "claim_support_share": 95, "disclosures": -1})
                self.assertEqual(state, "invalid evidence")
                for path in ("top_three_share", "claim_support_share", "disclosures"):
                    self.assertIn(f"{path} is", why)

    def test_each_impossible_figure_is_said_to_be_one(self):
        shares = (90, 95.0, 1.01, -0.1, "0.93", True, [0.93])
        counts = (-1, 0.5, "500", True, [500], {"all": 500})
        for path, bad in (
            *(("top_three_share", held) for held in shares),
            *(("claim_support_share", held) for held in shares),
            *(("heldout.top_three_share", held) for held in shares),
            *(("disclosures", held) for held in (-1, 0.0, False, "0")),
            *((path, held) for held in counts
              for path in ("questions", "top_three", "claims", "claims_supported",
                           "heldout.questions", "heldout.top_three")),
            *((path, held) for held in (-5, "5", True, float("nan"), float("inf"))
              for path in ("spent", "approved_budget")),
            *(("dataset", held) for held in
              ("", "mistake", "d" * 63, "D" * 64, "g" * 64, "d" * 64 + "\n", 123, False)),
        ):
            with self.subTest(path=path, held=bad):
                state, why = self.judged("F6", self.progress, put(self.live, path, bad))
                self.assertEqual(state, "invalid evidence")
                self.assertIn(path, why)

    def test_the_count_of_questions_is_held_to_the_same(self):
        for path, bad in (
            *((path, held) for held in (-1, 0.5, "2", True, [2])
              for path in ("reviewed", "stale", "disputed", "ambiguous", "reviewers",
                           "by_split.heldout")),
            *(("dataset.sha256", held) for held in ("", "mistake", "d" * 65, 123, False)),
            ("by_split.dev", 421), ("reviewed", 501), ("by_split.dev", "420"),
            ("by_split", [420, 80]),
        ):
            with self.subTest(path=path, held=bad):
                state, why = self.judged("F3", put(self.progress, path, bad))
                # A count below nothing is also under what is asked for, and still impossible.
                self.assertEqual(state, "invalid evidence")
                self.assertIn(path.split(".")[0], why)

    def test_a_figure_that_is_not_there_is_missing_and_not_invalid(self):
        for path in ("dataset", "questions", "top_three", "top_three_share", "claims",
                     "claims_supported", "claim_support_share", "disclosures", "spent",
                     "approved_budget", "heldout", "heldout.top_three_share", "revision"):
            for held in (..., None):
                with self.subTest(path=path, held=held):
                    self.assertEqual(
                        self.judged("F6", self.progress, put(self.live, path, held))[0],
                        "no evidence")
        # `stale` was not written before a decision said which version it was of.
        for path in ("stale", "ambiguous", "dataset", "by_split", "reviewers"):
            with self.subTest(path=path):
                self.assertEqual(
                    self.judged("F3", put(self.progress, path, ...))[0], "no evidence")
        self.assertEqual(self.judged("F6", None, self.live)[0], "no evidence")
        self.assertEqual(self.judged("F3", '{"ok": true')[0], "invalid evidence")

    def test_a_measurement_of_questions_nobody_may_count_is_of_nothing(self):
        """F6 read only F3's digest, so its questions could be stale, disputed or too few."""
        for path, held, state in (
            ("ok", False, "not met"), ("stale", 1, "not met"), ("disputed", 1, "not met"),
            ("ambiguous", 1, "not met"), ("reviewers", 1, "not met"),
            ("reviewed", -1, "invalid evidence"), ("stale", ..., "no evidence"),
            # A good file, of another dataset.
            ("dataset.sha256", "e" * 64, "not met"),
        ):
            with self.subTest(path=path, held=held):
                self.assertEqual(
                    self.judged("F6", put(self.progress, path, held), self.live)[0], state)
        f3, f6 = self.by_id["F3"], self.by_id["F6"]
        self.assertIn(f3["evidence"][0], f6["evidence"])

    def test_counts_that_contradict_each_other_are_not_evidence(self):
        for change in (
            {"questions": 600, "top_three": 558},  # More than were reviewed.
            {"top_three_share": 0.94}, {"top_three": 450}, {"top_three": 501},
            {"claims": 0, "claims_supported": 0}, {"claims_supported": 1001},
            {"claim_support_share": 0.97},
            # Nearer than a share is rounded to, and neither can be.
            {"claims": 10000, "claims_supported": 10001, "claim_support_share": 1.0},
            {"claims": 10000, "claims_supported": 10000, "claim_support_share": 1.0001},
            {"heldout": {"questions": 79, "top_three": 72, "top_three_share": 0.911}},
            {"heldout": {"questions": 80, "top_three": 72, "top_three_share": 0.95}},
        ):
            with self.subTest(change):
                self.assertEqual(
                    self.judged("F6", self.progress, {**self.live, **change})[0],
                    "invalid evidence")

    def test_the_held_out_hits_are_part_of_all_the_hits(self):
        """450 of 500 with none of the 80 held out needs 450 right among the other 420."""
        live = {**self.live, "top_three": 450, "top_three_share": 0.9, "claims": 100,
                "claims_supported": 95, "claim_support_share": 0.95}
        for hits, state in (
            (0, "invalid evidence"), (29, "invalid evidence"), (30, "attested"),
            (72, "attested"), (80, "attested"), (81, "invalid evidence"),
        ):
            with self.subTest(hits=hits):
                held = {"questions": 80, "top_three": hits, "top_three_share": hits / 80}
                found, why = self.judged("F6", self.progress, {**live, "heldout": held})
                self.assertEqual(found, state)
                if state != "attested":
                    self.assertIn("heldout.top_three", why)

    def test_no_impossible_split_is_attested_however_it_is_counted(self):
        """Every way of sharing out the hits of a small set, against working it out by hand."""
        ask = self.by_id["F6"]["evidence"][1]["checks"]
        (path, test, wanted), = [row for row in ask if row[1] == "part"]
        for of, hits, part_of, part in itertools.product(range(7), repeat=4):
            data = {"questions": of, "top_three": hits,
                    "heldout": {"questions": part_of, "top_three": part}}
            can_be = any(
                a + b == hits and a == part
                for a in range(part_of + 1) for b in range(of - part_of + 1)
            ) and part_of <= of
            found, why = self.tool.checked(data, path, test, wanted)
            self.assertIs(found, True if can_be else self.tool.INVALID, (data, why))

    def test_a_part_is_missing_or_impossible_and_says_which(self):
        for path, held, state in (
            ("heldout.top_three", ..., "no evidence"), ("heldout.top_three", None, "no evidence"),
            ("heldout.questions", ..., "no evidence"), ("top_three", ..., "no evidence"),
            ("heldout.top_three", False, "invalid evidence"),
            ("heldout.top_three", -1, "invalid evidence"),
            ("heldout.top_three", 72.5, "invalid evidence"),
        ):
            with self.subTest(path=path, held=held):
                self.assertEqual(
                    self.judged("F6", self.progress, put(self.live, path, held))[0], state)
        # One missing and one impossible: what cannot be is said, not hidden by the other.
        both = put(put(self.live, "heldout.top_three_share", ...), "heldout.top_three", -1)
        state, why = self.judged("F6", self.progress, both)
        self.assertEqual(state, "invalid evidence")
        self.assertIn("heldout.top_three is -1", why)
        # By the check itself too, whichever of its numbers it reads first.
        names = ("heldout.top_three_share", "heldout.top_three")
        for paths in (names, names[::-1]):
            self.assertIs(self.tool.first_wrong(both, paths)[0], self.tool.INVALID)
        self.assertIsNone(self.tool.first_wrong(both, names[:1])[0])

    def test_only_the_halves_a_dataset_has_are_counted(self):
        for split, state in (
            ({"extra": 420, "heldout": 80}, "invalid evidence"),
            ({"dev": 420, "heldout": 80, "extra": 0}, "invalid evidence"),
            ({"Dev": 420, "heldout": 80}, "invalid evidence"),
            ({"heldout": 500}, "attested"),  # A half with nothing in it is not written.
            ({"dev": 420, "heldout": 80}, "attested"),
            ({"dev": 500}, "no evidence"), ({}, "invalid evidence"),
            ({"dev": True, "heldout": 499}, "invalid evidence"),
        ):
            with self.subTest(split):
                self.assertEqual(
                    self.judged("F3", {**self.progress, "by_split": split})[0], state)
                if state == "invalid evidence":
                    self.assertEqual(self.judged(
                        "F6", {**self.progress, "by_split": split}, self.live)[0], state)
        for pk in ("F3", "F6"):
            named = [wanted for path, test, wanted in self.by_id[pk]["evidence"][0]["checks"]
                     if test == "keys"]
            self.assertEqual(named, [list(eval_dataset.SPLITS)])

    def test_an_approval_of_the_criteria_before_this_is_not_one_of_these(self):
        """The rule is in gates.json, so the digest an approval carries says it was asked."""
        for pk, test in (("F3", "keys"), ("F6", "keys"), ("F6", "part")):
            with self.subTest(pk=pk, test=test):
                gate = json.loads(json.dumps(self.by_id[pk]))
                before = self.tool.criteria(gate)
                for row in gate["evidence"]:
                    row["checks"] = [check for check in row["checks"] if check[1] != test]
                self.assertNotEqual(self.tool.criteria(gate), before)
        self.assertGreaterEqual(self.gates["version"], 7)

    def test_the_edge_of_each_threshold(self):
        more = put(put(self.progress, "reviewed", 10000), "by_split.dev", 9920)
        whole = {**self.live, "questions": 10000}
        for change, state in (
            ({"top_three": 9000, "top_three_share": 0.9}, "attested"),
            ({"top_three": 8999, "top_three_share": 0.8999}, "not met"),
            # Rounded to three places it reads as nine in ten, and it is not.
            ({"top_three": 8999, "top_three_share": 0.9}, "not met"),
            ({"top_three": 9300, "claims": 10000, "claims_supported": 9500,
              "claim_support_share": 0.95}, "attested"),
            ({"top_three": 9300, "claims": 10000, "claims_supported": 9499,
              "claim_support_share": 0.9499}, "not met"),
            ({"top_three": 9300, "claims": 10000, "claims_supported": 9499,
              "claim_support_share": 0.95}, "not met"),
            ({"top_three": 9300, "spent": 10}, "attested"),
            ({"top_three": 9300, "spent": 10.01}, "not met"),
            ({"top_three": 9300, "disclosures": 1}, "not met"),
        ):
            with self.subTest(change):
                self.assertEqual(self.judged("F6", more, {**whole, **change})[0], state)
        for dev, heldout, state in (
            (420, 80, "attested"), (419, 80, "not met"), (421, 79, "not met"),
            (420, 81, "attested"),
        ):
            with self.subTest(dev=dev, heldout=heldout):
                self.assertEqual(self.judged("F3", {
                    **self.progress, "reviewed": dev + heldout,
                    "by_split": {"dev": dev, "heldout": heldout}})[0], state)

    def test_every_number_asked_for_says_what_kind_it_is(self):
        """One rule for them all would call 99.9 percent impossible, or 90 a share."""
        units, asked = self.gates["units"], set()
        for gate in self.gates["gates"]:
            for row in gate["evidence"]:
                for path, test, wanted in row["checks"]:
                    path = path.partition(".")[2] if path.startswith("phase:") else path
                    if test in (">=", "<=", "within"):
                        asked |= {path, *([wanted] if isinstance(wanted, str)
                                          and test != "within" else [])}
                    elif test in ("of", "part"):
                        asked |= {path, *(key for key in wanted if isinstance(key, str))}
                    elif test == "equals":
                        asked.add(path)
        self.assertEqual(asked, set(units))
        self.assertLessEqual(set(units.values()), set(self.tool.KINDS))
        for path, good, bad in (
            ("target", 99.9, 100.1), ("expires_hours", 12, -1), ("expires_hours", 12, 0),
            ("restore_minutes", 0, -1), ("times_peak", 4, -4), ("window.days", 30, 0),
            ("open_critical", 0, -1), ("people", 30, 30.5), ("answered", 200, -200),
            ("weeks", 4.5, -4),
        ):
            with self.subTest(path):
                for held, state in ((good, True), (bad, self.tool.INVALID)):
                    data = {path: held}
                    if "." in path:
                        data = {"window": {"days": held}}
                    limit = [">=", 0] if state else ["<=", 1000]
                    self.assertIs(self.tool.checked(data, path, *limit)[0], state)

    def test_an_impossible_figure_is_not_within_anything(self):
        terms = {"terms": {"d": {"value": 24}}}
        for held, state in ((12, True), (25, False), (-1, self.tool.INVALID),
                            ("12", self.tool.INVALID), (None, None)):
            with self.subTest(held):
                self.assertIs(
                    self.tool.within({"expires_hours": held}, "expires_hours", "d", terms)[0],
                    state)

    def test_a_number_too_large_for_the_machine_is_compared_and_not_a_crash(self):
        self.assertEqual(self.judged(
            "F6", self.progress, {**self.live, "spent": 10 ** 400})[0], "not met")

    def test_changed_units_end_an_approval(self):
        f6, b9 = self.by_id["F6"], self.by_id["B9"]
        before = self.tool.criteria(f6), self.tool.criteria(b9)
        with patch.dict(self.tool.units(), {"disclosures": "amount"}):
            self.assertNotEqual(self.tool.criteria(f6), before[0])
            self.assertEqual(self.tool.criteria(b9), before[1])  # It asks for no such number.
        self.assertEqual((self.tool.criteria(f6), self.tool.criteria(b9)), before)

    def test_the_form_to_fill_in_asks_for_everything_and_passes_nothing(self):
        """Four of these files are written by hand, from a paragraph of prose."""
        for gate in self.gates["gates"]:
            with self.subTest(gate["id"]), tempfile.TemporaryDirectory() as name:
                with patch("sys.stdout", StringIO()) as said:
                    self.assertEqual(self.tool.main([name, "--template", gate["id"]]), 0)
                forms = json.loads(said.getvalue())
                self.assertEqual(set(forms), {row["file"] for row in gate["evidence"]})
                for file, form in forms.items():
                    Path(name, file).write_text(json.dumps(form), encoding="utf-8")
                row = self.tool.judge([gate], name)["gates"][0]
                self.assertEqual(row["state"], "no evidence")
                self.assertNotIn("is not here", "\n".join(row["why"]))
        with patch("sys.stderr", StringIO()), self.assertRaises(SystemExit):
            self.tool.main([".", "--template", "Z9"])


class ApprovalTests(SimpleTestCase):
    """P2: an approval counts only from the role a gate needs, for what it was given."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tool = tool("gates")

    def test_a_name_and_an_unrelated_role_approve_nothing(self):
        """The sixth evaluation's own reproduction: B9 read as met from this."""
        gates = json.loads(self.tool.GATES.read_text(encoding="utf-8"))["gates"]
        b9 = next(gate for gate in gates if gate["id"] == "B9")
        fake = {"B9": {"decision": "approved", "by": "Synthetic tester",
                       "role": "Test observer", "on": "2026-01-02"}}
        with patch.object(self.tool, "read", return_value=fake):
            found = self.tool.judge([b9], ".")
        self.assertEqual((found["met"], found["attested"]), (0, 0))

    def gate(self, pk):
        gates = json.loads(self.tool.GATES.read_text(encoding="utf-8"))
        named = {role for gate in gates["gates"] for role in gate["approvers"]}
        self.assertLessEqual(named, set(gates["roles"]))
        return next(gate for gate in gates["gates"] if gate["id"] == pk)

    def asked(self, gate, *changes, folder="."):
        """The gate's state for one approval a role, each changed as given."""
        rows = [
            {**self.tool.binding(gate, folder), "by": f"Person {n}", "role": role,
             "on": "2027-01-10", "until": "2027-06-30", "decision": "approved",
             **(changes[n] if n < len(changes) else {})}
            for n, role in enumerate(gate["approvers"])
        ]
        with patch.object(self.tool, "read", return_value={gate["id"]: rows}):
            return self.tool.judge([gate], folder, date(2027, 2, 1))["gates"][0]["state"]

    def test_an_agreed_delay_is_what_the_deployment_enforces(self):
        """B9: 24 hours agreed while the configuration still believes a check for 72."""
        gate = self.gate("B9")
        scope = gate["terms"][0]["scope"]
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            for enforced, agreed, state in ((24, 24, "attested"), (12, 24, "attested"),
                                            (72, 24, "not met"), (None, 24, "no evidence")):
                with self.subTest(enforced=enforced, agreed=agreed):
                    (folder / "B9-permission-windows.json").write_text(json.dumps(
                        {"mode": "production", "recheck_hours": 4, "expires_hours": enforced}
                    ), encoding="utf-8")
                    row = {**self.tool.binding(gate, folder), "by": "Sam", "role": "data-owner",
                           "on": "2027-01-10", "until": "2027-06-30",
                           "decision": "approved", "terms": {
                               "maximum_revocation_delay": {
                                   "value": agreed, "unit": "hours", "scope": scope}}}
                    (folder / "approvals.json").write_text(
                        json.dumps({"B9": row}), encoding="utf-8")
                    found = self.tool.judge([gate], folder, date(2027, 2, 1))
                    self.assertEqual(found["gates"][0]["state"], state)

    def test_what_is_enforced_is_read_from_the_running_configuration(self):
        out = StringIO()
        with override_settings(PERMISSION_CHECKS={"recheck_hours": 4, "expires_hours": 12}):
            call_command("permission_rate", "--hours", stdout=out)
        self.assertEqual(json.loads(out.getvalue()),
                         {"mode": "development", "recheck_hours": 4, "expires_hours": 12})

    def test_a_delay_is_a_number_with_its_unit_and_scope(self):
        # The number alone; what enforces it is asked for above.
        gate = {**self.gate("B9"), "evidence": []}
        term = {"value": 24, "unit": "hours", "scope": gate["terms"][0]["scope"]}

        def state(**change):
            return self.asked(gate, {"terms": {"maximum_revocation_delay": {**term, **change}}})

        self.assertEqual(state(), "attested")
        for change in ({"value": None}, {"value": "24"}, {"value": True}, {"value": 0},
                       {"value": 73}, {"unit": "days"}, {"scope": "some"}):
            with self.subTest(change):
                self.assertEqual(state(**change), "no evidence")
        self.assertEqual(self.asked(gate), "no evidence")  # No number at all.

    def test_a_policy_is_approved_at_one_version_and_text(self):
        gate = self.gate("A10")
        policy = self.tool.binding(gate, ".")["policy"]
        text = (ROOT / "revalidation" / gate["policy"]["file"]).read_text(encoding="utf-8")
        self.assertIn(f"\nVersion: {policy['version']}\n", text)
        self.assertEqual(self.asked(gate), "attested")
        for change in ({"version": "1"}, {"sha256": "0" * 64}):
            with self.subTest(change):
                self.assertEqual(self.asked(gate, {"policy": {**policy, **change}}), "no evidence")

    def test_two_roles_are_two_people(self):
        gate = {**self.gate("A10"), "approvers": ["security-officer", "privacy-officer"]}
        self.assertEqual(self.asked(gate), "attested")
        self.assertEqual(self.asked(gate, {}, {"by": " person  0"}), "no evidence")
        self.assertEqual(self.asked(gate, {}, {"role": "security-officer"}), "no evidence")
        self.assertEqual(self.asked(gate, {}, {"decision": "declined"}), "not met")

    def test_changed_criteria_or_evidence_ends_an_approval(self):
        gate = {"id": "X2", "title": "T", "approvers": ["data-owner"], "evidence": [
            {"file": "x.json", "tool": "a tool", "checks": [["ok", "is", True]]}]}
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / "x.json").write_text('{"ok": true}', encoding="utf-8")
            row = {**self.tool.binding(gate, folder), "by": "Sam", "role": "data-owner",
                   "on": "2027-01-10", "until": "2027-06-30", "decision": "approved"}
            (folder / "approvals.json").write_text(json.dumps({"X2": row}), encoding="utf-8")

            def state(asked=gate):
                return self.tool.judge([asked], folder, date(2027, 2, 1))["gates"][0]["state"]

            self.assertEqual(state(), "attested")
            self.assertEqual(state({**gate, "title": "Another label"}), "attested")
            self.assertEqual(state({**gate, "approvers": ["data-owner", "budget-owner"]}),
                             "no evidence")
            (folder / "x.json").write_text('{"ok": true, "again": 1}', encoding="utf-8")
            self.assertEqual(state(), "no evidence")

    def held(self, rows, today=date(2027, 2, 1), approvers=("data-owner",), text=None):
        """What the reader says of these rows, read from a real approvals.json."""
        gate = {**self.gate("A10"), "approvers": list(approvers)}
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            bound = self.tool.binding(gate, folder)
            given = [{**bound, "by": "Ann Lee", "role": "data-owner", "on": "2027-01-10",
                      "until": "2027-06-30", "decision": "approved", **row} for row in rows]
            (folder / "approvals.json").write_text(
                text(given) if text else json.dumps({"A10": given}), encoding="utf-8")
            found = self.tool.judge([gate], folder, today)["gates"][0]
        return found["state"]

    def test_what_was_taken_back_does_not_count(self):
        """P5: an approval followed by its own revocation still read as attested."""
        for word in ("revoked", "Revoked", "withdrawn", "declined", "Declined", "rejected"):
            for later in ("2027-01-20", "2027-01-10", None):
                with self.subTest(word=word, later=later):
                    self.assertEqual(
                        self.held([{}, {"decision": word, "on": later}]), "not met")
        # Somebody else's refusal counts as much, and only they can lift it, later.
        other = {"by": "Bo Ray", "role": "security-officer", "decision": "revoked",
                 "on": "2027-01-20"}
        self.assertEqual(self.held([{}, other]), "not met")
        self.assertEqual(
            self.held([{}, other, {"by": "Bo Ray", "on": "2027-01-25"}]), "attested")

    def test_a_decision_it_cannot_read_is_not_passed_over(self):
        for word in ("on hold", "", None, True, ["approved"]):
            with self.subTest(word):
                self.assertEqual(self.held([{}, {"by": "Bo Ray", "decision": word}]),
                                 "no evidence")

    def test_an_approval_ends(self):
        """P5: one given years ago, for as long as anybody liked, still counted."""
        self.assertEqual(self.held([{}], today=date(2027, 6, 30)), "attested")
        self.assertEqual(self.held([{}], today=date(2027, 7, 1)), "no evidence")
        for until in (None, "", "next year", "2027-01-09", "2028-01-12", 20270630):
            with self.subTest(until):
                self.assertEqual(self.held([{"until": until}]), "no evidence")
        self.assertEqual(self.held([{"until": "2028-01-10"}]), "attested")
        # Given again, by the same person, it counts again.
        self.assertEqual(
            self.held([{}, {"on": "2027-07-01", "until": "2027-12-31"}],
                      today=date(2027, 8, 1)), "attested")

    def test_one_person_written_two_ways_is_one_person(self):
        both = ("security-officer", "privacy-officer")
        for other in ("ann lee", " Ann\u00a0 Lee", "Ann\u200b Lee", "\uff21nn Lee"):
            with self.subTest(other.encode("unicode_escape")):
                self.assertEqual(
                    self.held([{"role": both[0]}, {"role": both[1], "by": other}],
                              approvers=both), "no evidence")
        self.assertEqual(
            self.held([{"role": both[0]}, {"role": both[1], "by": "Bo Ray"}], approvers=both),
            "attested")

    def test_a_gate_written_twice_hides_nothing(self):
        """JSON keeps the last of two keys of one name: a refusal above was never read."""
        def twice(given):
            declined = json.dumps([{**given[0], "decision": "declined"}])
            return f'{{"A10": {declined}, "A10": {json.dumps(given)}}}'

        self.assertEqual(self.held([{}]), "attested")
        self.assertEqual(self.held([{}], text=twice), "no evidence")

    def test_a_number_has_to_be_one(self):
        gate = {"id": "X4", "title": "T", "approvers": ["data-owner"], "evidence": [
            {"file": "x.json", "tool": "a tool", "checks": [["reviewed", ">=", 500]]}]}
        with tempfile.TemporaryDirectory() as name:
            for text in ('{"reviewed": Infinity}', '{"reviewed": NaN}', '{"reviewed": 1e999}'):
                with self.subTest(text):
                    (Path(name) / "x.json").write_text(text, encoding="utf-8")
                    found = self.tool.judge([gate], name)["gates"][0]
                    self.assertFalse([why for why in found["why"] if "Infinity" in why])
                    self.assertTrue(found["why"][0].endswith("to compare")
                                    or "not here" in found["why"][0], found["why"])

    def test_the_package_names_what_was_decided_on_and_authorizes_nothing(self):
        gate = self.gate("B9")
        with tempfile.TemporaryDirectory() as name:
            folder, out = Path(name) / "evidence", Path(name) / "package.json"
            folder.mkdir()
            evidence = folder / "B9-permission-windows.json"
            evidence.write_text('{"mode": "production", "expires_hours": 24}', encoding="utf-8")
            row = {**self.tool.binding(gate, folder), "by": "Ann Lee", "role": "data-owner",
                   "on": "2026-12-10", "until": "2027-06-30", "decision": "approved",
                   "terms": {"maximum_revocation_delay": {
                       "value": 24, "unit": "hours", "scope": gate["terms"][0]["scope"]}}}
            (folder / "approvals.json").write_text(json.dumps({"B9": row}), encoding="utf-8")
            with patch("sys.stdout", StringIO()) as said:
                self.assertEqual(self.tool.main([str(folder), "--package", str(out)]), 1)
            package = json.loads(out.read_text(encoding="utf-8"))
            b9 = next(one for one in package["gates"] if one["id"] == "B9")
            self.assertEqual(b9["evidence"], {evidence.name: self.tool.digest(evidence)})
            self.assertEqual(b9["criteria"], self.tool.criteria(gate))
            self.assertEqual([(one["by"], one["role"], one["on"], one["until"])
                              for one in b9["approvals"]],
                             [("Ann Lee", "data-owner", "2026-12-10", "2027-06-30")])
            self.assertEqual(package["authorization"]["decision"], None)
            self.assertIn(self.tool.digest(out), said.getvalue())

            def unchanged():
                with patch("sys.stdout", StringIO()) as told:
                    code = self.tool.main([str(folder), "--verify", str(out)])
                return code, told.getvalue()

            # Unchanged is still not a release: 1, as every answer of this tool is.
            self.assertIn("is what was packaged", unchanged()[1])
            evidence.write_text('{"mode": "production", "expires_hours": 23}', encoding="utf-8")
            code, told = unchanged()
            self.assertEqual(code, 1)
            self.assertIn("B9: B9-permission-windows.json", told)
            evidence.write_text('{"mode": "production", "expires_hours": 24}', encoding="utf-8")
            (folder / "approvals.json").write_text("{}", encoding="utf-8")
            self.assertIn("B9: approvals", unchanged()[1])
            # Even one somebody filled a decision into.
            package["authorization"]["decision"] = "go"
            out.write_text(json.dumps(package), encoding="utf-8")
            code, told = unchanged()
            self.assertEqual(code, 1)
            self.assertIn("This is not an approval: no-go", told)

    def test_a_gate_that_asks_for_nothing_is_never_attested(self):
        gate = {"id": "X3", "title": "T", "approvers": ["data-owner"], "evidence": []}
        self.assertEqual(self.asked(gate), "no evidence")


class ReviewSheetTests(SimpleTestCase):
    """F3: two people agree on a question before it counts, and neither wrote it."""

    def data(self):
        return {"version": 1, "items": [
            {"id": f"q{n}", "question": f"Question {n}?", "expected": ["Retention"],
             "domain": "ops", "split": "dev", "author": "ana",
             "review": {"state": "draft", "reviewer": "", "reviewed_at": ""}}
            for n in range(1, 4)
        ]}

    def decide(self, data, reviewer, **rows):
        """What `reviewer` writes on a sheet that shows each question as it now reads."""
        dataset = eval_dataset.identity(data)
        shown = {item["id"]: {**eval_dataset.shown(item),
                              "binding": eval_dataset.binding(dataset, item, reviewer)}
                 for item in data["items"]}
        rows = [{"id": key, **shown.get(key, {}), **value} for key, value in rows.items()]
        return eval_dataset.apply_reviews(data, rows, reviewer, "2027-01-10")

    def test_accepting_somebody_elses_question_reviews_it(self):
        data = self.data()
        self.assertEqual(self.decide(data, "ben", q1={"decision": "Accept"}), (1, []))
        self.assertEqual(data["items"][0]["review"]["reviewer"], "ben")
        self.assertTrue(eval_dataset.check(data).ok)
        self.assertEqual(eval_dataset.progress(data)["reviewed"], 1)

    def test_nobody_reviews_their_own(self):
        data = self.data()
        done, refused = self.decide(data, "ana", q1={"decision": "accept"})
        self.assertEqual((done, len(refused)), (0, 1))
        self.assertEqual(eval_dataset.sheet(data, "ana"), [])

    def test_a_change_waits_for_another_person(self):
        data = self.data()
        self.decide(data, "ben", q1={"decision": "change", "new_expected": "Audit | Receipts"})
        item = data["items"][0]
        self.assertEqual((item["expected"], item["author"]), (["Audit", "Receipts"], "ben"))
        self.assertEqual(item["review"]["state"], "draft")
        self.assertEqual(item["superseded"][-1]["was"], ["Retention"])
        self.assertEqual(self.decide(data, "ben", q1={"decision": "accept"})[0], 0)
        self.assertEqual(self.decide(data, "cal", q1={"decision": "accept"})[0], 1)
        self.assertEqual(item["review"]["state"], "reviewed")

    def test_a_disagreement_is_a_draft_again(self):
        data = self.data()
        self.decide(data, "ben", q1={"decision": "accept"}, q2={"decision": "accept"})
        rows = eval_dataset.sheet(data, "cal")
        self.assertEqual([row["id"] for row in rows], ["q3"])  # settled ones are not asked again
        self.decide(data, "cal", q1={"decision": "reject"}, q2={"decision": "accept"})
        self.assertEqual(data["items"][0]["review"]["state"], "draft")
        found = eval_dataset.progress(data)
        self.assertEqual((found["reviewed"], found["disputed"]), (1, 1))
        self.assertEqual((found["judged_twice"], found["agreed"]), (2, 1))

    def test_what_cannot_be_read_is_refused_by_name(self):
        done, refused = self.decide(
            self.data(), "ben",
            q9={"decision": "accept"}, q1={"decision": "maybe"}, q2={"decision": "change"},
            q3={"decision": "accept", "question": "Another?"},
        )
        self.assertEqual((done, len(refused)), (0, 4))

    def test_a_question_cannot_be_a_formula(self):
        data = self.data()
        data["items"][0]["question"] = "=HYPERLINK(1)"
        self.assertEqual(eval_dataset.sheet(data, "ben")[0]["question"], "'=HYPERLINK(1)")

    def test_a_round_trip_through_a_spreadsheet(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / "set.json").write_text(json.dumps(self.data()), encoding="utf-8")
            sheet, new = folder / "review.csv", folder / "new.json"

            def command(*args):
                out = StringIO()
                call_command("eval_dataset", str(folder / "set.json"), *args, stdout=out)
                return out.getvalue()

            self.assertIn("3 question(s)", command("--sheet", str(sheet), "--reviewer", "ben"))
            text = sheet.read_text(encoding="utf-8-sig")
            self.assertNotIn("dev", text)  # A reviewer is not told which half it is in.
            sheet.write_text(text.replace("ops,ana,,", "ops,ana,accept,"), encoding="utf-8")
            back = ("--reviews", str(sheet), "--reviewer", "ben", "--out", str(new))
            self.assertIn("3 decision(s)", command(*back))
            kept = json.loads(new.read_text(encoding="utf-8"))
            self.assertEqual(eval_dataset.progress(kept)["left"], 497)
            with self.assertRaisesMessage(CommandError, "exists"):
                command(*back)


class WholeRunTests(SimpleTestCase):
    """G2, G3: only a whole load run, every repeat of it, at a known revision, counts."""

    whole = {
        "assumption": False, "agreed_by": "Sam Pilot", "database": "postgresql",
        "redis": "real", "complete": True, "revision": "a" * 40,
        "phases": [{"phase": name, "met": True, "times_peak": times,
                    "noisy": name == "noisy-neighbour"}
                   for name, times in load_mixed.MANDATORY.items()],
    }

    def state(self, gate="G2", by="Sam Pilot", also=None, **changed):
        reader = tool("gates")
        wanted = next(row for row in json.loads(reader.GATES.read_text(encoding="utf-8"))["gates"]
                      if row["id"] == gate)
        with tempfile.TemporaryDirectory() as folder:
            run = {key: value for key, value in {**self.whole, **changed}.items()
                   if value is not None}
            (Path(folder) / "G2-mixed-load.json").write_text(json.dumps(run), encoding="utf-8")
            given = {**reader.binding(wanted, folder), "by": by, "role": "pilot-owner",
                     "on": "2027-01-10", "until": "2027-06-30", "decision": "approved"}
            (Path(folder) / "approvals.json").write_text(
                json.dumps({gate: [given, {**given, **also}] if also else given}),
                encoding="utf-8")
            return reader.judge([wanted], folder, date(2027, 2, 1))["gates"][0]["state"]

    def test_a_whole_run_the_approver_agreed_is_attested(self):
        self.assertEqual((self.state("G2"), self.state("G3")), ("attested", "attested"))

    def test_a_trial_cut_short_is_not_evidence(self):
        for gate in ("G2", "G3"):
            with self.subTest(gate):
                self.assertEqual(self.state(gate, complete=False), "not met")
                self.assertEqual(self.state(gate, complete=None), "no evidence")

    def test_every_repeat_of_a_phase_has_to_hold(self):
        for repeats in ([True, False], [False, True], [True, True, False]):
            with self.subTest(repeats):
                phases = [row for row in self.whole["phases"] if row["phase"] != "burst"]
                phases += [{"phase": "burst", "met": met, "times_peak": 4} for met in repeats]
                self.assertEqual(self.state(phases=phases), "not met")

    def test_a_gentler_phase_is_not_the_one_asked_for(self):
        for gate, name, change in (("G2", "burst", {"times_peak": 2}),
                                   ("G2", "noisy-neighbour", {"noisy": False}),
                                   ("G3", "twice-peak", {"times_peak": 1})):
            with self.subTest(name):
                phases = [{**row, **change} if row["phase"] == name else row
                          for row in self.whole["phases"]]
                self.assertEqual(self.state(gate, phases=phases), "not met")

    def test_the_code_measured_has_to_be_a_commit(self):
        for revision in ("", "a" * 40 + "-changed", "main"):
            with self.subTest(revision):
                self.assertEqual(self.state(revision=revision), "not met")

    def test_whoever_agreed_the_profile_is_who_approves_it(self):
        self.assertEqual(self.state(by="Somebody Else"), "not met")

    def test_an_approval_that_does_not_count_agreed_nothing(self):
        """The one who agreed the profile let theirs lapse; somebody else's counts."""
        lapsed = {"by": "Sam Pilot", "role": "pilot-owner", "on": "2025-01-10",
                  "until": "2025-06-30", "decision": "approved"}
        self.assertEqual(self.state(by="Somebody Else", also=lapsed), "not met")


class MixedLoadTests(SimpleTestCase):
    """G2, G3: the arithmetic over a run; the run itself is `manage.py load_mixed`."""

    def found(self, slow=0, failed=0, not_sent=0):
        results = [
            [kind, 1, 200, 100.0 + (slow if kind == "home" else 0)]
            for kind in load_mixed.PEOPLE
            for _ in range(20)
        ] + [["home", 1, 503, None]] * failed
        return {
            "offered": len(results) + not_sent, "not_sent": not_sent, "unfinished": 0,
            "sent_late_ms": 1, "results": results,
        }

    def judged(self, found, wait=5, broken=0, noisy=False):
        work = {
            "done": dict.fromkeys(load_mixed.WORK, 3),
            "failed": {**dict.fromkeys(load_mixed.WORK, 0), "import": broken},
        }
        limits = {
            **dict.fromkeys(load_mixed.PEOPLE, 1000),
            "failures_percent": 0.5, "graph_wait_seconds": 60,
        }
        return load_mixed.judged(found, work, wait, limits, noisy)

    def test_each_objective_can_be_missed(self):
        self.assertTrue(self.judged(self.found())["met"])
        for check, found, more in (
            ("pages_and_answers", self.found(slow=2000), {}),
            ("failures", self.found(failed=2), {}),
            ("failures", self.found(not_sent=2), {}),
            ("graph_keeps_up", self.found(), {"wait": 61}),
            ("work_done", self.found(), {"broken": 1}),
        ):
            with self.subTest(check):
                result = self.judged(found, **more)
                self.assertFalse(result["met"] or result["checks"][check])

    def test_beside_a_noisy_application_the_others_are_judged(self):
        found = self.found()
        found["results"] += [["home", 0, 200, 9000.0]] * 50
        self.assertTrue(self.judged(found, noisy=True)["met"])
        self.assertFalse(self.judged(found)["met"])

    def test_a_kind_nobody_was_answered_for_is_missed(self):
        found = self.found()
        found["results"] = [row for row in found["results"] if row[0] != "chat"]
        self.assertFalse(self.judged(found)["kinds"]["chat"]["met"])

    def test_the_timetable_offers_the_rates_it_was_given(self):
        rates, offered = dict.fromkeys((*load_mixed.PEOPLE, *load_mixed.WORK), 30), {}
        for kind, _tenant, every, _offset in load_mixed.timetable(rates, 5, 2):
            offered[kind] = offered.get(kind, 0) + 60 / every
        self.assertEqual(
            {kind: round(rate) for kind, rate in offered.items()},
            dict.fromkeys(load_mixed.PEOPLE, 60),
        )
        noisy = {
            tenant: every
            for kind, tenant, every, _ in load_mixed.timetable(rates, 5, 1, noisy=True)
            if kind == "home"
        }
        self.assertAlmostEqual(noisy[1] / noisy[0], load_mixed.NOISY)

    def test_the_committed_profile_is_usable_and_says_it_is_assumed(self):
        profile = load_mixed.load_profile()
        self.assertEqual(profile["agreed_by"], "")
        self.assertEqual(
            {phase["name"] for phase in profile["phases"]},
            {"peak", "twice-peak", "burst", "after-burst", "noisy-neighbour"},
        )

    def test_a_profile_that_leaves_something_out_is_refused(self):
        good = json.loads(load_mixed.PROFILE.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "p.json"
            for change in (
                {"per_minute": {"home": 1}}, {"objectives": {}}, {"phases": []},
                {"applications": 1}, {"phases": [{"name": "x", "seconds": 0}]},
            ):
                path.write_text(json.dumps({**good, **change}), encoding="utf-8")
                with self.subTest(change), self.assertRaises(ValueError):
                    load_mixed.load_profile(path)

    def test_an_agreed_profile_leaves_no_phase_out(self):
        good = {**json.loads(load_mixed.PROFILE.read_text(encoding="utf-8")),
                "agreed_by": "Somebody"}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "p.json"
            path.write_text(json.dumps(good), encoding="utf-8")
            self.assertEqual(load_mixed.load_profile(path)["agreed_by"], "Somebody")
            for name in load_mixed.MANDATORY:
                for phases in (
                    [row for row in good["phases"] if row["name"] != name],
                    [{**row, "times": 0.5} if row["name"] == name else row
                     for row in good["phases"]],
                ):
                    path.write_text(json.dumps({**good, "phases": phases}), encoding="utf-8")
                    with self.subTest(name), self.assertRaises(ValueError):
                        load_mixed.load_profile(path)

    def test_recovery_is_measured_straight_after_the_burst_or_not_at_all(self):
        """G2: an hour later everything has recovered, and nobody learned how it did."""
        good = {**json.loads(load_mixed.PROFILE.read_text(encoding="utf-8")),
                "agreed_by": "Somebody"}
        after = next(row for row in good["phases"] if row["name"] == "after-burst")
        others = [row for row in good["phases"] if row is not after]
        burst = next(row for row in others if row["name"] == "burst")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "p.json"
            for phases in ([after, *others], [*others, after], [*others, burst]):
                path.write_text(json.dumps({**good, "phases": phases}), encoding="utf-8")
                with self.subTest([row["name"] for row in phases]), self.assertRaises(ValueError):
                    load_mixed.load_profile(path)

    def test_a_burst_the_service_did_not_come_back_from_is_not_met(self):
        whole = WholeRunTests()
        phases = [{**row, "met": row["phase"] != "after-burst"}
                  for row in WholeRunTests.whole["phases"]]
        self.assertEqual(whole.state(phases=phases), "not met")
        self.assertEqual(whole.state(phases=[
            row for row in phases if row["phase"] != "after-burst"]), "no evidence")

    def report(self, met=True, agreed="", **more):
        row = {"phase": "burst", "times_peak": 4, "seconds": 30, "offered": 1, "noisy": False,
               "failures_percent": 0.0, "longest_graph_wait_seconds": 1,
               "work": {"ai_wait_p95_ms": 1, "first_failures": []}, "first_errors": [],
               "inside": {"processes": {"web-9": {
                   "cores_mean": 0.4, "cores_p95": 0.7, "memory_mb_max": 301,
                   "thread_waited_p95_ms": 1, "requests_running_max": 1,
                   "requests_waiting_max": 0}}},
               "met": met,
               "checks": {"pages_and_answers": met, "graph_keeps_up": True},
               "kinds": {"home": {"asked": 9, "p50_ms": 1.0, "p95_ms": 2202.0, "p99_ms": 3.0,
                                  "limit_ms": 1000, "met": met, "statuses": {}}}}
        return {"met": met, "assumption": not agreed, "agreed_by": agreed, "complete": True,
                "processes": 2, "database": "postgresql", "redis": "real",
                "machine": {"cores": 4}, "revision": "a" * 40, "phases": [row], **more}

    def test_the_summary_leads_with_a_missed_objective_and_names_it(self):
        """G8: CI's load job is green while its profile is only an assumption."""
        said = load_mixed.summary(self.report(met=False))
        self.assertIn("AN OBJECTIVE WAS MISSED", said.splitlines()[0])
        self.assertIn("| burst (4x) | home | 9 | 1.0 | 2202.0 | 3.0 | 1000 | **missed** |", said)
        self.assertIn("missed: pages and answers |", said)
        self.assertIn("| burst (4x) | web-9 | 0.7 | 301 |", said)
        self.assertIn("nobody has agreed", said)
        self.assertNotIn("files changed", said)
        self.assertIn("with files changed since it", load_mixed.summary(
            self.report(revision="a" * 40 + "-changed")))
        held = load_mixed.summary(self.report(agreed="Sam"))
        self.assertIn("every objective held", held.splitlines()[0])
        self.assertNotIn("missed", held.lower())
        stopped = load_mixed.broken({"name": "burst", "times": 4, "seconds": 30}, KeyError("x"))
        said = load_mixed.summary(self.report(met=False, complete=False, phases=[stopped]))
        self.assertIn("stopped: KeyError", said)
        self.assertIn("A trial", said)

    def command(self, found, *flags):
        def run(profile, redis, server, report, processes, keep):
            for row in found["phases"]:
                report(row)
            keep(found)
            return found

        with patch.object(load_mixed, "run", run):
            call_command("load_mixed", *flags, stdout=StringIO())

    def test_a_missed_objective_fails_an_agreed_profile_and_is_written_either_way(self):
        with tempfile.TemporaryDirectory() as folder:
            kept, page = Path(folder) / "k.json", Path(folder) / "s.md"
            page.write_text("before\n", encoding="utf-8")
            flags = ("--json", str(kept), "--summary", str(page))
            self.command(self.report(met=False), *flags)
            self.assertFalse(json.loads(kept.read_text(encoding="utf-8"))["met"])
            self.assertTrue(page.read_text(encoding="utf-8").startswith("before\n## Mixed load"))
            kept.unlink()
            with self.assertRaises(CommandError):
                self.command(self.report(met=False, agreed="Sam"), *flags)
            self.assertTrue(kept.is_file())
            with self.assertRaises(CommandError):
                self.command(self.report(met=False), "--check")
            self.command(self.report(agreed="Sam"), "--check")

    def test_repeats_keep_the_order_the_phases_are_in(self):
        asked = []

        def run(profile, *given):
            asked.extend(phase["name"] for phase in profile["phases"])
            return self.report()

        with patch.object(load_mixed, "run", run):
            call_command("load_mixed", "--repeat", "2", stdout=StringIO())
        self.assertEqual(asked, [*load_mixed.MANDATORY] * 2)

    def test_a_phase_that_breaks_is_missed_and_the_rest_is_kept(self):
        from contextlib import nullcontext

        kept, said = [], []

        def one(port, people, profile, spec, folder):
            if spec["name"] == "burst":
                raise RuntimeError("The load clients failed")
            return {"phase": spec["name"], "met": True}

        with (
            patch.object(load_mixed, "throwaway_database", nullcontext),
            patch.object(load_mixed, "redis_for", lambda *a: nullcontext({})),
            patch.object(load_mixed, "stand_ins", lambda seconds: []),
            patch.object(load_mixed, "workspace", lambda profile: []),
            patch.object(load_mixed, "running", lambda *a: nullcontext(1)),
            patch.object(load_mixed, "phase", one),
            patch("platform_core.document_worker.start_lanes", lambda *a: []),
            patch("digitalbrain.warm.warm"),
            self.assertLogs("platform_core.load_mixed", "ERROR"),
        ):
            found = load_mixed.run(load_mixed.load_profile(), report=said.append,
                                   keep=lambda found: kept.append(len(found["phases"])))
        self.assertEqual([row["met"] for row in found["phases"]], [True, True, False, True, True])
        self.assertEqual(found["phases"][2]["stopped_by"], "RuntimeError")
        self.assertEqual((found["met"], found["complete"]), (False, False))
        self.assertEqual(kept, [1, 2, 3, 4, 5])


class LiveEvaluationEstimateTests(TestCase):
    """F6: what to approve before a paid run, worked out without one."""

    def setUp(self):
        test_documents.DocumentTests.setUp(self)

    def configure(self, *purposes, model="claude-sonnet-5", rates=(3, 15)):
        for purpose in purposes:
            AIConfiguration.objects.create(
                application=self.app, purpose=purpose, provider="claude", model=model,
                input_rate=Decimal(rates[0]), output_rate=Decimal(rates[1]),
                configured_by=self.owner,
            )
        measure_agents.load_questions(self.app, self.owner)

    def said(self):
        out = StringIO()
        call_command("measure_agents", str(self.app.pk), "--as", self.owner.username,
                     "--estimate", stdout=out)
        return out.getvalue()

    def test_every_pack_is_priced_and_nothing_is_spent(self):
        self.configure("chat", "plan_drafting", "code_review", "document_review", "code_docs",
                       "serviceops_triage")
        rows = {row["pack"]: row for row in measure_agents.estimate(self.app)}
        self.assertEqual(rows["chat_pack"]["cases"], 16)
        self.assertEqual(rows["review_pack"]["cases"], 10)
        self.assertTrue(all(row["cost_at_most"] > 0 for row in rows.values()))
        thrice = {row["pack"]: row["cost_at_most"] for row in measure_agents.estimate(self.app, 3)}
        self.assertEqual(thrice["chat_pack"], 3 * rows["chat_pack"]["cost_at_most"])
        self.assertIn("Nothing was spent", self.said())
        self.assertFalse(AIUsage.objects.exists())

    def test_a_model_with_no_price_is_said(self):
        self.configure("chat", model="unpriced-model", rates=(0, 0))
        self.assertIn("Not priced, so counted as $0: unpriced-model", self.said())


#: A thirty-day window with one sample a minute, ending at `END`.
END = datetime(2027, 1, 31, tzinfo=UTC)
MONTH = 30 * 86400


def watched(down_seconds=0, every=60, start_late=0, end=END, up=None):
    """A month's log, down for its first `down_seconds` and up after, with one more answer
    at the exact moment it came back: Run 13's own replay of the D6 edge."""
    start = end - timedelta(seconds=MONTH)
    back = start + timedelta(seconds=down_seconds)
    times = {start + timedelta(seconds=every * n) for n in range(MONTH // every + 1)}
    times = sorted(t for t in times | {back} if t >= start + timedelta(seconds=start_late))
    return [{"at": t.isoformat(), "up": t >= back if up is None else up, "ms": 5,
             "every": every} for t in times]


def sessions(tool, count=10, roles=None, seconds=(120, 60), answers=None, fail=0, helped=0):
    """Each person sets up and asks a first question; `fail` of them give up on the first
    question and `helped` more are helped with it; everybody answers the scale once, on
    their last row. `roles` is one a person: by default all but six are owners."""
    roles = roles or ["owner"] * (count - 6) + ["viewer"] * 3 + ["operator"] * 3
    answers = answers or [5, 1] * 5
    rows = []
    for number in range(count):
        for task, took in zip(("setup", "first_answer"), seconds, strict=True):
            asked = task == "first_answer"
            rows.append({"participant": f"P{number:02}", "role": roles[number], "task": task,
                         "completed": "n" if asked and number < fail else "y",
                         "helped": "y" if asked and fail <= number < fail + helped else "n",
                         "seconds": str(took)})
        rows[-1].update({q: str(answer) for q, answer in zip(tool.QUESTIONS, answers,
                                                               strict=True)})
    return rows


def approved(gates, gate, folder):
    """A matching approval of each role a gate needs, by a different made-up person."""
    today = date.today()
    return [{**gates.binding(gate, folder), "by": f"Test person {n}", "role": role,
             "on": today.isoformat(), "until": (today + timedelta(days=30)).isoformat(),
             "decision": "approved"} for n, role in enumerate(gate["approvers"])]


def one_gate(gates, pk, file, found):
    """The reader's state for one report of one gate, with a matching approval."""
    gate = next(gate for gate in json.loads(gates.GATES.read_text(encoding="utf-8"))["gates"]
                if gate["id"] == pk)
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / file).write_text(json.dumps(found), "utf-8")
        (Path(folder) / "approvals.json").write_text(
            json.dumps({pk: approved(gates, gate, folder)}), encoding="utf-8")
        row = gates.judge([gate], folder)["gates"][0]
    return row["state"], "\n".join(row["why"])


class AvailabilityEdgeTests(SimpleTestCase):
    """D6, Run 13: "false" read as up, and 99.89996% read as 99.9."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tool, cls.gates = tool("availability"), tool("gates")

    def command(self, rows, *more, lines=None):
        """(exit status, what it printed) of `report` on these rows, as the command reads them."""
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "up.jsonl"
            log.write_text("\n".join(lines or [json.dumps(row) for row in rows]) + "\n",
                           encoding="utf-8")
            with patch("sys.stdout", StringIO()) as out:
                status = self.tool.main(["report", str(log), "--days", "30", *more])
        return status, json.loads(out.getvalue())

    def gate(self, found):
        return one_gate(self.gates, "D6", "D6-availability.json", found)

    def test_a_string_is_never_up(self):
        """The evaluation's own replay: 43,201 lines saying "false" read as 100%, met, exit 0."""
        status, found = self.command(watched(up="false"))
        self.assertEqual((status, found["met"], found["ignored_lines"]), (1, False, 43201))
        self.assertEqual(self.gate(found)[0], "not met")

    def test_only_an_answer_as_watch_writes_it_counts(self):
        good = watched()
        for change in ({"up": "true"}, {"up": 1}, {"up": None}, {"every": 0}, {"every": -60},
                       {"every": "60"}, {"every": True}, {"every": float("inf")},
                       {"every": float("nan")}, {"every": 0.5}, {"at": None}, {"at": 5},
                       {"at": "soon"}, {"at": "2027-13-40T00:00:00"}):
            with self.subTest(change):
                rows = [dict(row) for row in good]
                for row in rows[1000:1100]:  # 100 minutes: more than the month allows down.
                    row.update(change)
                found = self.tool.report(rows, 30, 99.9)
                self.assertEqual(found["ignored_lines"], 100)
                self.assertFalse(found["met"])
                # The answer before them speaks for its own minute and no more (Run 14:
                # it used to speak for two, over the first line it could not read).
                self.assertEqual(found["seconds"]["up"], MONTH - 100 * 60)
                self.assertEqual(found["seconds"]["down"], 0)
                self.assertEqual(found["seconds"]["unknown"], 100 * 60)
        with self.subTest("a line that is not an answer"):
            rows = [*good[:5], [], "up", 3, *good[5:]]
            self.assertEqual(self.tool.report(rows, 30, 99.9)["ignored_lines"], 3)

    def test_the_target_is_compared_exactly(self):
        """2,593 seconds down in thirty days is 99.8999614%, shown as 99.9, and is under it."""
        for down, met, state in ((2591, True, "attested"), (2592, True, "attested"),
                                 (2593, False, "not met"), (2594, False, "not met")):
            with self.subTest(down=down):
                status, found = self.command(watched(down))
                self.assertEqual((found["met"], status), (met, 0 if met else 1))
                self.assertEqual(found["seconds"], {
                    "maintenance": 0, "counted": MONTH, "up": MONTH - down, "down": down,
                    "unknown": 0})
                self.assertEqual(found["up_with_unknown_as_down"],
                                 round(100 * (MONTH - down) / MONTH, 4))
                state_now, why = self.gate(found)
                self.assertEqual(state_now, state, why)
        # Rounded, the two sides of the line read the same: the decision is not taken from them.
        self.assertEqual(round(100 * (MONTH - 2593) / MONTH, 3), 99.9)

    def test_two_answers_at_one_moment_are_the_worse(self):
        for first in (True, False):
            with self.subTest(first_written_up=first):
                rows = watched()
                twin = dict(rows[500])
                rows[500]["up"], twin["up"] = first, not first
                rows.insert(501, twin)
                found = self.tool.report(rows, 30, 99.9)
                self.assertEqual((found["seconds"]["down"], found["same_moment_answers"]),
                                 (60, 1))

    def test_answers_are_ordered_by_when_they_were_not_how_they_are_written(self):
        rows = watched()
        moved = dict(rows[10])
        at = datetime.fromisoformat(moved["at"])
        moved["at"] = at.astimezone(timezone(timedelta(hours=5))).isoformat()
        rows[10] = moved
        self.assertEqual(self.tool.report(rows, 30, 99.9)["seconds"]["up"], MONTH)
        self.assertEqual(self.tool.report(rows[::-1], 30, 99.9)["seconds"]["up"], MONTH)

    def test_overlapping_maintenance_is_taken_out_once(self):
        start = END - timedelta(seconds=MONTH)
        hour = timedelta(hours=1)
        windows = [[(start + hour).isoformat(), (start + 3 * hour).isoformat()],
                   [(start + 2 * hour).isoformat(), (start + 4 * hour).isoformat()]]
        found = self.tool.report(watched(), 30, 99.9, windows)
        self.assertEqual(found["seconds"]["maintenance"], 3 * 3600)
        self.assertEqual(found["seconds"]["counted"], MONTH - 3 * 3600)
        self.assertEqual(self.gate(found)[0], "attested")
        for bad in ([[windows[0][1], windows[0][0]]], [["soon", windows[0][1]]], [[1, 2]],
                    [[windows[0][0]]]):
            with self.subTest(bad), self.assertRaises(ValueError):
                self.tool.report(watched(), 30, 99.9, bad)

    def test_a_short_watch_and_a_missing_time_meet_nothing(self):
        status, found = self.command(watched(start_late=20 * 86400))
        self.assertEqual((status, found["met"]), (1, False))
        self.assertIn("less than 30 days", found["why"])
        self.assertEqual(self.gate(found)[0], "not met")
        # An hour of answers that name no time is an hour nobody watched.
        rows = watched()
        lines = [json.dumps({k: v for k, v in row.items() if k != "at"}) if 600 <= n < 660
                 else json.dumps(row) for n, row in enumerate(rows)]
        status, found = self.command(rows, lines=[*lines, '{"at": "2027-01-3'])
        self.assertEqual((status, found["ignored_lines"], found["met"]), (1, 61, False))
        self.assertEqual(found["seconds"]["unknown"], 60 * 60)

    def test_the_command_refuses_what_it_cannot_judge(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "up.jsonl"
            log.write_text(json.dumps(watched()[0]) + "\n", encoding="utf-8")
            windows = Path(folder) / "windows.json"
            windows.write_text('[["2027-01-02T00:00:00", "2027-01-01T00:00:00"]]', "utf-8")
            for argv in (["--days", "0"], ["--days", "-30"], ["--target", "101"],
                         ["--target", "nan"], ["--maintenance", str(windows)]):
                with self.subTest(argv), patch("sys.stderr", StringIO()), \
                        self.assertRaises(SystemExit) as stopped:
                    self.tool.main(["report", str(log), *argv])
                self.assertEqual(stopped.exception.code, 2)

    def test_an_answer_that_cannot_be_read_is_never_spoken_over(self):
        """Run 14: every other answer the string "false" read 100% up, met, exit 0 - the
        good answer before each spoke for two intervals, over the one it could not read."""
        rows = watched()
        for row in rows[1::2]:
            row["up"] = "false"
        status, found = self.command(rows)
        self.assertEqual((status, found["met"], found["ignored_lines"]), (1, False, MONTH // 120))
        self.assertEqual(found["seconds"], {"maintenance": 0, "counted": MONTH,
                                            "up": MONTH // 2, "down": 0, "unknown": MONTH // 2})
        self.assertEqual(self.gate(found)[0], "not met")
        # One such line at the very moment of an answer leaves that answer's minute unknown.
        rows = watched()
        rows.insert(501, {**rows[500], "up": "false"})
        self.assertEqual(self.tool.report(rows, 30, 99.9)["seconds"]["unknown"], 60)

    def test_a_missing_observation_is_unknown_and_a_late_one_is_not(self):
        """Run 14: one answer missing, or every other one, was still all up."""
        rows = watched()
        found = self.tool.report([row for n, row in enumerate(rows) if n != 5000], 30, 99.9)
        self.assertEqual((found["seconds"]["up"], found["seconds"]["unknown"]), (MONTH - 60, 60))
        status, found = self.command(rows[::2])
        self.assertEqual((status, found["met"]), (1, False))
        self.assertEqual(found["seconds"]["unknown"], MONTH // 2)
        self.assertEqual(self.gate(found)[0], "not met")
        # Drift is not a missing answer: up to half an interval late still follows on.
        for late, unknown in ((1, 0), (29, 0), (30, 0), (31, 31)):
            with self.subTest(late=late):
                moved = [dict(row) for row in rows]
                at = datetime.fromisoformat(moved[5000]["at"]) + timedelta(seconds=late)
                moved[5000]["at"] = at.isoformat()
                found = self.tool.report(moved, 30, 99.9)
                self.assertEqual(found["seconds"]["unknown"], unknown)
                self.assertEqual(found["met"], True)
        # A watch whose every answer comes a second late, as `watch` sleeping between
        # answers does, is watched throughout.
        drifting = [{"at": (END - timedelta(seconds=61 * n)).isoformat(), "up": True,
                     "ms": 900, "every": 60} for n in range(MONTH // 61 + 2)]
        found = self.tool.report(drifting, 30, 99.9)
        self.assertEqual((found["seconds"]["unknown"], found["met"]), (0, True))
        status, found = self.command(watched(2592))
        self.assertEqual((status, self.gate(found)[0]), (0, "attested"))


class UsabilityOrderTests(SimpleTestCase):
    """E11, Run 13: the same sessions scored 100 one way round and 0 the other."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tool, cls.gates = tool("usability"), tool("gates")

    def people(self, *args, **kwargs):
        return sessions(self.tool, *args, **kwargs)

    def gate(self, found):
        return one_gate(self.gates, "E11", "E11-usability.json", found)

    def test_the_evaluations_own_sessions_fail_either_way_round(self):
        def rows(first):
            made = {"setup": [], "first_answer": []}
            for number in range(10):
                for task, scale in (("setup", [1, 5] * 5), ("first_answer", [5, 1] * 5)):
                    made[task].append({
                        "participant": f"P{number:02}", "role": "owner", "task": task,
                        "completed": "y", "helped": "n", "seconds": "50",
                        **{f"q{n}": str(a) for n, a in enumerate(scale, 1)}})
            return [*made[first], *made["first_answer" if first == "setup" else "setup"]]

        one, other = self.tool.score(rows("setup")), self.tool.score(rows("first_answer"))
        for found in (one, other):
            self.assertFalse(found["met"])
            self.assertEqual(
                found["wrong"], ["somebody answered the scale 2 times: once a person"] * 10)
            self.assertEqual(self.gate(found)[0], "not met")
        self.assertEqual(one, other)

    def test_one_survey_each_scores_the_same_in_any_order(self):
        rows = self.people()
        first = self.tool.score(rows)
        self.assertTrue(first["met"], first["checks"])
        self.assertEqual(self.gate(first)[0], "attested")
        shuffle = random.Random(13)
        for _ in range(25):
            shuffle.shuffle(rows)
            self.assertEqual(self.tool.score(rows), first)

    def test_a_second_role_or_a_second_attempt_is_a_fault_whichever_comes_first(self):
        for change, said in (("role", "one role a person"),
                             ("attempt", "one attempt a person a task")):
            results = []
            for flip in (False, True):
                rows = self.people()
                extra = dict(rows[0])  # P00's setup, which holds no scale.
                if change == "role":
                    extra.update(task="find_source", role="viewer")
                else:
                    extra.update(completed="n", seconds="30")
                rows = [extra, *rows] if flip else [*rows, extra]
                results.append(self.tool.score(rows))
            with self.subTest(change):
                for found in results:
                    self.assertFalse(found["met"])
                    self.assertFalse(found["checks"]["file_is_clean"])
                    self.assertEqual(self.gate(found)[0], "not met")
                    self.assertIn(said, " ".join(found["wrong"]))
                self.assertEqual(results[0], results[1])
        # The worse attempt is the one kept, so a fault never improves a figure.
        rows = self.people()
        rows.append({**rows[0], "completed": "n"})
        self.assertEqual(self.tool.score(rows)["tasks"]["setup"]["unassisted"], 9)

    def test_partial_and_impossible_input_is_named(self):
        for change, said in (
            ({"seconds": "inf"}, "seconds must be a number over 0"),
            ({"seconds": "1e400"}, "seconds must be a number over 0"),
            ({"seconds": "nan"}, "seconds must be a number over 0"),
            ({"seconds": "-5"}, "seconds must be a number over 0"),
            ({"seconds": "0"}, "seconds must be a number over 0"),
            ({"q3": ""}, "all ten of them"),
            ({"q3": "6"}, "all ten of them"),
            ({"completed": "yes"}, "y or n"),
        ):
            with self.subTest(change):
                rows = self.people()
                rows[1].update(change)  # P00's last row, which holds the scale.
                found = self.tool.score(rows)
                self.assertFalse(found["met"])
                self.assertIn(said, " ".join(found["wrong"]))
        rows = self.people()
        rows.append({"participant": "P99", "role": "owner", "task": "nothing", "completed": "y",
                     "helped": "n", "seconds": "5", **{q: "3" for q in self.tool.QUESTIONS}})
        said = " ".join(self.tool.score(rows)["wrong"])
        self.assertIn("somebody answered the scale and did no task that could be read", said)

    def test_the_edge_of_each_limit(self):
        eighty = [5, 1, 5, 1, 5, 1, 5, 5, 5, 5]
        self.assertEqual(self.tool.sus(eighty), 80)
        for name, rows, met in (
            ("nine people", self.people(9), False),
            ("ten people", self.people(10), True),
            ("two in a role", self.people(10, roles=["owner"] * 5 + ["viewer"] * 3
                                          + ["operator"] * 2), False),
            ("three in a role", self.people(10, roles=["owner"] * 4 + ["viewer"] * 3
                                            + ["operator"] * 3), True),
            # 20 attempts, 2 not done: exactly 90% is not over 90.
            ("exactly 90% unassisted", self.people(10, fail=2), False),
            ("over 90% unassisted", self.people(10, fail=1), True),
            ("helped is not alone", self.people(10, fail=1, helped=1), False),
            ("an average of exactly 80", self.people(10, answers=eighty), False),
            ("an average over 80", [*self.people(10, answers=eighty)[:-1], {
                **self.people(10)[-1]}], True),
            ("first answer at 300 s", self.people(10, seconds=(120, 300)), False),
            ("first answer at 299 s", self.people(10, seconds=(120, 299)), True),
            ("setup at 900 s", self.people(10, seconds=(900, 60)), False),
            ("setup at 899 s", self.people(10, seconds=(899, 60)), True),
        ):
            with self.subTest(name):
                found = self.tool.score(rows)
                self.assertEqual(found["met"], met, found["checks"])
                state, why = self.gate(found)
                self.assertEqual(state, "attested" if met else "not met", why)
        given_up = self.tool.score(self.people(10, fail=6))["tasks"]["first_answer"]
        self.assertEqual((given_up["tried"], given_up["unassisted"], given_up["median_seconds"]),
                         (10, 4, None))


def fewest(pk, report):
    """Of a tool's report, only the figures its gate reads."""
    gates, made = tool("gates"), {}
    gate = next(gate for gate in json.loads(gates.GATES.read_text(encoding="utf-8"))["gates"]
                if gate["id"] == pk)
    for path in gates.figures(gate):
        held, at = value_at(report, path), made
        *above, last = path.split(".")
        if isinstance(held, dict):  # Its figures are read one at a time.
            held = {} if path in ("seconds", "tasks") else held
        for part in above:
            at = at.setdefault(part, {})
        at.setdefault(last, held)
    return made


def at_the_edge(pk):
    """What each tool writes of a window and of sessions that only just meet their limits."""
    if pk == "D6":  # 120 seconds nobody watched, then down: 2,592 in all.
        return tool("availability").report(watched(2592, start_late=120), 30, 99.9)
    usability = tool("usability")
    rows = sessions(usability, fail=1, seconds=(899, 299.5),
                    answers=[5, 1, 5, 1, 5, 1, 5, 5, 5, 5])  # 80 each
    rows[-1]["q8"] = "4"  # and the last 82.5
    return usability.score(rows)


def value_at(data, path):
    for part in path.split("."):
        data = data[part]
    return data


#: The fewest figures each gate reads, all good: dropping any one must attest nothing.
REVISION = "b" * 40
GOOD = {
    "A9": {"A9-sharepoint.json": {"passed": True, "revocation": {"proved": True}},
           "A9-servicenow.json": {"passed": True, "revocation": {"proved": True}}},
    "A10": {},
    "B9": {"B9-permission-windows.json": {"mode": "production", "expires_hours": 24}},
    "B10": {"B10-permission-rate.json": {"answered": 200, "failed": 0, "scheduled": True,
                                          "board": {"keeps_up": True, "within_recheck": True}}},
    "D4": {"D4-recovery.json": {"passed": True, "revision": REVISION, "environment": "staging",
                                "restore_minutes": 60, "recovery_point_minutes": 15,
                                "outcome": {"point_in_time": True, "lost_server": True}},
           "D4-restore-check.json": {"ok": True, "complete": True}},
    "D5": {"D4-recovery.json": {"revision": REVISION, "environment": "staging", "outcome": {
        "failover": True, "restart": True, "rollback": True}}},
    "D6": {"D6-availability.json": fewest("D6", at_the_edge("D6"))},
    "E11": {"E11-usability.json": fewest("E11", at_the_edge("E11"))},
    "F3": {"F3-progress.json": EvidenceTests.progress},
    "F6": {"F3-progress.json": EvidenceTests.progress,
           "F6-live-evaluation.json": EvidenceTests.live},
    "G2": {"G2-mixed-load.json": {
        "assumption": False, "agreed_by": "Person 0", "complete": True, "revision": REVISION,
        "database": "postgresql", "redis": "real", "phases": [
            {"phase": "peak", "met": True}, {"phase": "burst", "times_peak": 4, "met": True},
            {"phase": "after-burst", "met": True},
            {"phase": "noisy-neighbour", "noisy": True, "met": True}]}},
    "G3": {"G2-mixed-load.json": {
        "assumption": False, "agreed_by": "Person 0", "complete": True, "revision": REVISION,
        "database": "postgresql", "redis": "real",
        "phases": [{"phase": "twice-peak", "times_peak": 2, "met": True}]}},
    "H5": {"H5-pilot.json": {"applications": 3, "people": 30, "weeks": 4,
                             "tasks_timed_before_and_after": 3, "disclosures": 0}},
    "H6": {"H6-assurance.json": {"open_critical": 0, "open_high": 0,
                                 "privacy_review_complete": True}},
}
#: The criteria D6 and E11 had in version 7, which a report's own `met` satisfied.
VERSION_7 = {
    "D6": {"id": "D6", "title": "99.9% available over the agreed window", "evidence": [{
        "file": "D6-availability.json", "tool": "revalidation/tools/availability.py report",
        "checks": [["met", "is", True], ["target", ">=", 99.9], ["window.days", ">=", 30]]}],
        "approvers": ["operations-lead"]},
    "E11": {"id": "E11", "title": "People do the work unassisted and rate it usable",
            "evidence": [{"file": "E11-usability.json",
                          "tool": "revalidation/tools/usability.py score",
                          "checks": [["met", "is", True]]}], "approvers": ["product-owner"]},
}
FILES = {"D6": "D6-availability.json", "E11": "E11-usability.json"}


def leaves(data, at=()):
    """Every place in a report that holds a figure: keys, and keys of dicts in lists."""
    if isinstance(data, dict) and data:
        for key, held in data.items():
            yield from leaves(held, (*at, key))
    elif isinstance(data, list) and data and all(isinstance(row, dict) for row in data):
        for number, row in enumerate(data):
            yield from leaves(row, (*at, number))
    else:
        yield at


def without(data, at):
    made = json.loads(json.dumps(data))
    held = made
    for part in at[:-1]:
        held = held[part]
    del held[at[-1]]
    return made


class RunFifteenTests(SimpleTestCase):
    """P1 and D12: a missed second read as up, and figures that only agreed with each other."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.availability, cls.usability = tool("availability"), tool("usability")
        cls.gates = tool("gates")

    def state(self, pk, found):
        return one_gate(self.gates, pk, FILES[pk], found)

    def month(self, *stretches, maintenance=()):
        """A thirty-day report of (from, to, interval, step) stretches of good answers."""
        start = END - timedelta(seconds=MONTH)
        rows = [{"at": (start + timedelta(seconds=at)).isoformat(), "up": True, "ms": 5,
                 "every": every} for since, until, every, step in stretches
                for at in range(since, until, step)]
        return self.availability.report(rows, 30, 99.9, maintenance)

    def test_no_interval_lets_an_answer_speak_for_the_one_after_it(self):
        """Every other answer missing is half a window nobody watched, whatever the interval:
        at one second a gap of two was within the jitter, and all of it read as up."""
        for every in (1, 2, 3, 30, 60, 300):
            with self.subTest(every=every):
                span = every * 1200
                tail = (span, MONTH + 1, 60, 60)
                found = self.month((0, span, every, 2 * every), tail)
                self.assertEqual(found["seconds"]["unknown"], span // 2)
                self.assertEqual(found["seconds"]["up"], MONTH - span // 2)
                whole = self.month((0, span, every, every), tail)
                self.assertEqual((whole["seconds"]["unknown"], whole["met"]), (0, True))
                self.assertEqual(self.state("D6", whole)[0], "attested")
                # And the longest gap an answer does speak over is never two intervals.
                self.assertLess(self.availability.follows(every), 2 * every * timedelta(seconds=1))

    def test_the_independent_replay_at_one_second(self):
        """3,000 missed seconds: up 2,589,000 of 2,592,000 is 99.88426%, under the target."""
        missing = self.month((0, 6000, 1, 2), (6000, MONTH + 1, 60, 60))
        start = END - timedelta(seconds=MONTH)
        told = [{"at": (start + timedelta(seconds=n)).isoformat(),
                 "up": True if n % 2 == 0 else "false", "every": 1} for n in range(6000)]
        told += [{"at": (start + timedelta(seconds=n)).isoformat(), "up": True, "every": 60}
                 for n in range(6000, MONTH + 1, 60)]
        for name, found in (("missing", missing),
                            ("malformed", self.availability.report(told, 30, 99.9))):
            with self.subTest(name):
                self.assertEqual(found["seconds"], {"maintenance": 0, "counted": MONTH,
                                                    "up": 2589000, "down": 0, "unknown": 3000})
                self.assertEqual((found["up_with_unknown_as_down"], found["met"]),
                                 (99.8843, False))
                self.assertEqual(self.state("D6", found)[0], "not met")

    def test_an_answer_does_not_speak_for_longer_than_anybody_would_wait(self):
        """One answer that says it comes every thirty days read as thirty days up, then as
        five minutes. `watch` writes no such line, so it is not an answer (Run 16)."""
        at = (END - timedelta(seconds=MONTH)).isoformat()
        rows = [{"at": at, "up": True, "ms": 5, "every": MONTH},
                {"at": END.isoformat(), "up": True, "ms": 5, "every": MONTH}]
        found = self.availability.report(rows, 30, 99.9)
        self.assertEqual((found["met"], found["ignored_lines"], found["why"]),
                         (False, 2, "nothing was watched"))
        with patch("sys.stderr", StringIO()), self.assertRaises(SystemExit):
            self.availability.main(["watch", "http://localhost", "--log", "x", "--every", "301"])

    def test_a_cadence_may_change_and_a_gap_between_two_is_unknown(self):
        for first, then in ((60, 1), (1, 60), (2, 30), (30, 2)):
            with self.subTest(first=first, then=then):
                whole = self.month((0, 7200, first, first), (7200, 10800, then, then),
                                   (10800, MONTH + 1, 60, 60))
                self.assertEqual(whole["seconds"]["unknown"], 0)
                cut = self.month((0, 7200, first, first), (7200 + 5 * first, 10800, then, then),
                                 (10800, MONTH + 1, 60, 60))
                self.assertEqual(cut["seconds"]["unknown"], 5 * first)

    def test_a_truncated_a_missing_and_a_late_log_are_unknown(self):
        late = self.month((3600, MONTH + 1, 60, 60))
        self.assertEqual((late["seconds"]["unknown"], late["met"]), (3600, False))
        block = self.month((0, 86400, 60, 60), (2 * 86400, MONTH + 1, 60, 60))
        self.assertEqual(block["seconds"]["unknown"], 86400)
        # The window ends at the last answer, so a log cut short opens it a day earlier.
        short = self.month((0, MONTH - 86400 + 1, 60, 60))
        self.assertEqual((short["seconds"]["unknown"], short["met"]), (86400, False))
        for found in (late, block, short):
            self.assertEqual(self.state("D6", found)[0], "not met")

    def test_how_an_outage_is_counted(self):
        """A run of answers that were down with none up between, as long as its down seconds
        that count: inside the window, outside maintenance, and watched."""
        start = END - timedelta(seconds=MONTH)

        def month(down, maintenance=(), gone=(), before=0):
            rows = [{"at": (start + timedelta(minutes=n)).isoformat(), "every": 60,
                     "up": not any(a <= n < b for a, b in down)}
                    for n in range(-before, MONTH // 60 + 1)
                    if not any(a <= n < b for a, b in gone)]
            windows = [[(start + timedelta(minutes=a)).isoformat(),
                        (start + timedelta(minutes=b)).isoformat()] for a, b in maintenance]
            found = self.availability.report(rows, 30, 99.9, windows)
            return found["outages"], found["longest_outage_minutes"], found["down_minutes"], found

        for name, args, kwargs, wanted in (
            ("two", [[(10, 13), (600, 601)]], {}, (2, 3, 4)),
            ("open when the window opens", [[(-30, 5)]], {"before": 60}, (1, 5, 5)),
            ("open when it ends", [[(MONTH // 60 - 4, MONTH // 60 + 1)]], {}, (1, 4, 4)),
            ("partly maintenance", [[(10, 40)]], {"maintenance": [(20, 50)]}, (1, 10, 10)),
            ("maintenance in the middle", [[(10, 40)]], {"maintenance": [(20, 30)]}, (1, 20, 20)),
            ("all maintenance", [[(10, 20)]], {"maintenance": [(5, 25)]}, (0, 0, 0)),
            ("a gap nobody watched", [[(10, 40)]], {"gone": [(20, 30)]}, (1, 20, 20)),
        ):
            with self.subTest(name):
                outages, longest, down, found = month(*args, **kwargs)
                self.assertEqual((outages, longest, down), wanted)
                state, why = self.state("D6", found)
                self.assertEqual(state, "attested" if found["met"] else "not met", why)

    def test_a_summary_its_observations_do_not_make_is_invalid(self):
        """Each was attested: thirty days watched with one answer, all of them at one moment,
        and more outages than answers with not a second down."""
        found = self.month((0, MONTH + 1, 60, 60))
        self.assertEqual(self.state("D6", found)[0], "attested")
        for change in (
            {"answers": 1}, {"answers": 43201, "same_moment_answers": 43200},
            {"outages": 43202, "longest_outage_minutes": 100}, {"outages": 1},
            {"longest_outage_minutes": 0.1}, {"ignored_lines": 1}, {"answers": 43202},
            {"first_answer": {"at": found["first_answer"]["at"], "every": 30}},
        ):
            with self.subTest(change):
                state, why = self.state("D6", {**found, **change})
                self.assertEqual(state, "invalid evidence", why)
                self.assertIn(list(change)[0], why)

    def test_attempts_that_cannot_be_everybodys_are_invalid(self):
        """Ten people and ten surveys from two attempts were attested."""
        ten = self.usability.score(sessions(self.usability))
        one = self.usability.score(sessions(self.usability, 1, roles=["owner"]))
        for key in ("people", "roles", "usability_scale", "met", "checks"):
            one[key] = ten[key]
        self.assertEqual(self.state("E11", ten)[0], "attested")
        state, why = self.state("E11", one)
        self.assertEqual(state, "invalid evidence", why)

    def test_people_may_try_different_tasks(self):
        """Everybody tries at least one; nobody has to try them all."""
        rows = [row for n, row in enumerate(sessions(self.usability, 12)) if n not in (1, 4)]
        best = {q: str(a) for q, a in zip(self.usability.QUESTIONS, [5, 1] * 5, strict=True)}
        for row in rows:
            if row["participant"] in ("P00", "P02"):
                row.update(best)
        rows.append({**rows[0], "task": "investigate", "seconds": "700.5",
                     **dict.fromkeys(self.usability.QUESTIONS, "")})
        found = self.usability.score(rows)
        self.assertEqual((found["people"], found["attempts"], found["met"]), (12, 23, True),
                         found["wrong"])
        self.assertEqual(self.state("E11", found)[0], "attested")

    def test_the_report_is_what_a_second_by_second_count_makes_it(self):
        """The arithmetic is by stretches; here each second is asked on its own."""
        pick = random.Random(15)
        day = 86400
        start = END - timedelta(seconds=day)
        for number in range(6):
            rows, at = [], -400
            while at < day:
                every = pick.choice((1, 2, 3, 30, 60, 300, 600))
                for _ in range(pick.randrange(1, 60)):
                    rows.append((at, pick.choice((True, True, True, False, "false")), every))
                    at += pick.choice((every, every, every, 2 * every, every + every // 2, 0))
            rows = [row for row in rows if row[0] < day] + [(day, True, 60)]
            away = [(since := pick.randrange(day), since + pick.randrange(1, 9000))
                    for _ in range(3)]
            worst = {}
            for at, up, every in rows:
                if isinstance(up, bool) and every <= 300:
                    one = (not up, -every)
                    worst[at] = max(worst.get(at, one), one)
            unread = {at for at, up, every in rows if up == "false" or every > 300}
            count = dict.fromkeys(("maintenance", "counted", "up", "down", "unknown"), 0)
            heard = sorted(worst)
            following = dict(itertools.pairwise(heard))
            speaker = None
            for second in range(-400, day):
                if second in worst:
                    down, less = worst[second]
                    after = following.get(second, day * 2)
                    lasts = after - second if after - second <= -less + -less // 2 else -less
                    speaker = (second + min(lasts, 300), "down" if down else "up")
                if second in unread:
                    speaker = None
                if second < 0:
                    continue
                if any(a <= second < b for a, b in away):
                    count["maintenance"] += 1
                    continue
                count["counted"] += 1
                count[speaker[1] if speaker and second < speaker[0] else "unknown"] += 1
            written = [{"at": (start + timedelta(seconds=at)).isoformat(), "up": up,
                        "every": every} for at, up, every in rows]
            pick.shuffle(written)
            windows = [[(start + timedelta(seconds=n)).isoformat() for n in pair]
                       for pair in away]
            with self.subTest(number):
                found = self.availability.report(written, 1, 99.9, windows)
                self.assertEqual(found["seconds"], count)
                self.assertEqual(found, self.availability.report(
                    sorted(written, key=str), 1, 99.9, windows))  # In any order.

    def test_observations_that_could_not_have_been_written_are_invalid(self):
        found = self.month((0, MONTH + 1, 60, 60), maintenance=[
            ["2027-01-05T00:00:00+00:00", "2027-01-05T01:00:00+00:00"]])
        self.assertEqual(found["observations"]["runs"],
                         ["1 up every 60 after 0", "43200 up every 60 after 60"])
        self.assertEqual(self.state("D6", found)[0], "attested")
        first, rest = found["observations"]["runs"]
        for runs in ([], [first], [rest], [first, 43200], [first, rest, rest],
                     [first, "43199 up every 60 after 60"], [first, "43200 up every 60 after 61"],
                     [first, "43200 down every 60 after 60"],
                     [first, "43200 unread every 0 after 60"], [first, "43200 up every 0 after 60"],
                     [first, "0 up every 60 after 60", rest], [first, "-1 up every 60 after 60"],
                     [first, "1 up every 60 after 60", "43199 up every 60 after 60"],
                     [first, "99999999999999999999 up every 60 after 60"],
                     [first, "9" * 5000 + " up every 60 after 60"], [first, rest + " "],
                     [f"1 up every {MONTH} after 0"]):
            with self.subTest(runs=[str(run)[:40] for run in runs]):
                told = {**found["observations"], "runs": runs}
                state, why = self.state("D6", {**found, "observations": told})
                self.assertEqual(state, "invalid evidence", why)
                self.assertIn("observations", why)
        ages = {**found["window"], "days": 10**12, "seconds": 86400 * 10**12}
        for path, held in (
            ("window", ages), ("observations.from", "2027-01-01T00:01:00+00:00"),
            ("observations.elsewhere", 1), ("observations.elsewhere", -1), ("maintenance", []),
            ("observations", []), ("maintenance", [["2027-01-05T00:00:00+00:00"]]),
            ("maintenance", [["2027-01-01T00:00:00+00:00", "2027-01-31T00:00:00+00:00"]]),
            ("target", 0), ("target", 101), ("window.seconds", 0),
        ):
            with self.subTest(path=path, held=held):
                state, why = self.state("D6", put(found, path, held))
                self.assertIn(state, ("invalid evidence", "no evidence", "not met"), why)
                self.assertNotEqual(state, "attested")

    def test_who_tried_what_is_held_to_every_count(self):
        ten = self.usability.score(sessions(self.usability))
        self.assertEqual(ten["tried"]["viewer"], [["setup", "first_answer"]] * 3)
        for name, path, held in (
            ("somebody who tried nothing", "tried.viewer", [["setup", "first_answer"]] * 2 + [[]]),
            ("one fewer", "tried.viewer", [["setup", "first_answer"]] * 2),
            ("one task fewer", "tried.viewer", [["setup", "first_answer"]] * 2 + [["setup"]]),
            ("a task twice", "tried.viewer", [["setup", "setup"]] * 3),
            ("a task there is not", "tried.viewer", [["juggle"]] * 3),
            ("another role", "tried.analyst", [["setup"]]),
            ("nobody", "tried", {}), ("a list", "tried", []),
            ("a ninth survey fewer", "usability_scale.scores", [100.0] * 9),
            ("a survey more", "usability_scale.scores", [100.0] * 11),
            ("a score there is not", "usability_scale.scores", [100.0] * 9 + [99]),
            ("a score over it", "usability_scale.scores", [100.0] * 9 + [102.5]),
            ("a faster time", "tasks.first_answer.unassisted_seconds", [60.0] * 9 + [59.0]),
            ("more times than tries", "tasks.setup.unassisted_seconds", [120.0] * 11),
            ("a task nobody tried", "tasks.restrict",
             {"tried": 1, "unassisted": 1, "unassisted_seconds": [5.0], "median_seconds": 5.0}),
            ("a check there is not", "checks.secret", False),
        ):
            with self.subTest(name):
                state, why = self.state("E11", put(ten, path, held))
                self.assertEqual(state, "invalid evidence", why)

    def test_the_command_writes_the_observations_and_prints_the_rest(self):
        with tempfile.TemporaryDirectory() as folder:
            log, out = Path(folder) / "up.jsonl", Path(folder) / "out.json"
            log.write_text("".join(json.dumps(row) + "\n" for row in watched(30)), "utf-8")
            with patch("sys.stdout", StringIO()) as said:
                self.assertEqual(self.availability.main(
                    ["report", str(log), "--json", str(out)]), 0)
            written, printed = json.loads(out.read_text("utf-8")), json.loads(said.getvalue())
        self.assertNotIn("observations", printed)
        self.assertEqual({**printed, "observations": written["observations"]}, written)
        self.assertEqual(self.state("D6", written)[0], "attested")


class RunSixteenTests(SimpleTestCase):
    """P1, D12 and E31: an answer spoke for 450 seconds, and two columns of one name were one."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.availability, cls.usability = tool("availability"), tool("usability")
        cls.gates = tool("gates")
        cls.start = END - timedelta(seconds=MONTH)

    def state(self, pk, found):
        return one_gate(self.gates, pk, FILES[pk], found)

    def rows(self, moments, every=300, up=True):
        return [{"at": (self.start + timedelta(seconds=at)).isoformat(), "up": up, "ms": 5,
                 "every": every} for at in moments]

    def every(self, gap, interval=300):
        """Thirty days of good answers `gap` apart, the last at their very end."""
        return self.rows([*range(0, MONTH, gap), MONTH], interval)

    # The five minutes (D12).

    def test_no_answer_speaks_past_five_minutes_whenever_the_next_one_comes(self):
        """Counted by hand: of each gap, the first 300 seconds are known and no more."""
        for gap, known in ((299, 299), (300, 300), (301, 300), (449, 300), (450, 300),
                           (451, 300)):
            whole, rest = divmod(MONTH, gap)
            up = whole * known + min(rest, 300)
            with self.subTest(gap=gap):
                found = self.availability.report(self.every(gap), 30, 99.9)
                self.assertEqual(found["seconds"], {"maintenance": 0, "counted": MONTH, "up": up,
                                                    "down": 0, "unknown": MONTH - up})
                self.assertEqual(found["met"], gap <= 300)
                self.assertEqual(self.state("D6", found)[0],
                                 "attested" if gap <= 300 else "not met")
        found = self.availability.report(self.every(450), 30, 99.9)
        self.assertEqual((found["seconds"]["up"], found["seconds"]["unknown"],
                          found["up_with_unknown_as_down"]), (1728000, 864000, 66.6667))

    def test_every_interval_watch_allows_and_one_late_answer(self):
        """Up to half an interval late is still watched, as before, and never past 300."""
        day = 86400
        for interval in (1, 2, 3, 30, 60, 200, 201, 299, 300):
            half, at = interval + interval // 2, interval * 100
            for gap in sorted({interval, interval + 1, half, half + 1, 2 * interval}):
                known = min(gap, 300) if gap <= half else interval
                with self.subTest(interval=interval, gap=gap):
                    moments = [*range(0, at + 1, interval), *range(at + gap, day, interval), day]
                    found = self.availability.report(self.rows(moments, interval), 1, 99.9)
                    self.assertEqual((found["seconds"]["up"], found["seconds"]["unknown"]),
                                     (day - gap + known, gap - known))

    def test_an_interval_watch_refuses_is_not_an_answer(self):
        for interval in (301, 400, MONTH):
            with self.subTest(interval=interval):
                rows = self.every(min(interval, 400), interval)
                status, found, _ = self.command(rows)
                self.assertEqual((status, found["met"], found["ignored_lines"]),
                                 (1, False, len(rows)))
                self.assertNotEqual(self.state("D6", found)[0], "attested")
                # A few among good ones are time nobody watched, up or not.
                good = self.every(60, 60)
                for row in good[1000:1010]:
                    row["every"] = interval
                found = self.availability.report(good, 30, 99.9)
                self.assertEqual((found["seconds"]["unknown"], found["ignored_lines"]),
                                 (600, 10))
        # And written into a report whose every figure agrees with it, it is refused by name.
        with patch.object(self.availability, "LONGEST", 400):
            found = self.availability.report(self.every(400, 400), 30, 99.9)
        self.assertEqual((found["met"], found["seconds"]["up"]), (True, MONTH))
        state, why = self.state("D6", found)
        self.assertEqual(state, "invalid evidence", why)
        self.assertIn("names an interval that line cannot have", why)

    def test_lines_nobody_can_read_at_the_end_do_not_shorten_the_window(self):
        """Thirty good days and then one of "false": the window closed at the last good
        answer, met, with the day after it left out of every figure."""
        good = self.every(60, 60)
        for change in ({"up": "false"}, {"every": 400}):
            with self.subTest(change):
                after = [{**row, **change} for row in self.rows(
                    range(MONTH + 60, MONTH + 86401, 60), 60)]
                found = self.availability.report([*good, *after], 30, 99.9)
                self.assertEqual((found["met"], found["seconds"]["unknown"]), (False, 86340))
                self.assertEqual(self.state("D6", found)[0], "not met")

    def test_maintenance_takes_its_own_seconds_and_no_others(self):
        """One gap of 450 in a watch of 300: its last 150 seconds are unknown unless agreed."""
        rows = self.rows([*range(0, 3001, 300), *range(3450, MONTH, 300), MONTH])
        for away, unknown, taken in (
            ([], 150, 0), ([(3300, 3450)], 0, 150), ([(3000, 3300)], 150, 300),
            ([(3200, 3400)], 50, 200), ([(3200, 3350), (3340, 3400)], 50, 200),
            ([(0, 3000)], 150, 3000), ([(-900, 300), (MONTH - 60, MONTH + 900)], 150, 360),
        ):
            with self.subTest(away=away):
                windows = [[(self.start + timedelta(seconds=n)).isoformat() for n in pair]
                           for pair in away]
                found = self.availability.report(rows, 30, 99.9, windows)
                self.assertEqual((found["seconds"]["unknown"], found["seconds"]["maintenance"]),
                                 (unknown, taken))
                self.assertEqual(self.state("D6", found)[0], "attested")

    def test_a_cadence_that_changes_and_a_log_cut_short(self):
        # From a minute to five and back; the last minute before the change is heard in time.
        moments = [*self.rows(range(0, 6000, 60), 60), *self.rows(range(6000, 12000, 300), 300),
                   *self.rows([*range(12000, MONTH, 30), MONTH], 30)]
        found = self.availability.report(moments, 30, 99.9)
        self.assertEqual((found["seconds"]["unknown"], found["met"]), (0, True))
        # Four minutes late after one that said a minute: that minute, and three unknown.
        cut = [row for row in moments if not 5760 < self.second(row) < 6000]
        self.assertEqual(self.availability.report(cut, 30, 99.9)["seconds"]["unknown"], 180)
        # A line the machine died in the middle of says nothing, not even when.
        status, found, _ = self.command(self.every(300)[:8000], '{"at": "2027-01-29T00:0')
        self.assertEqual((status, found["met"], found["ignored_lines"]), (1, False, 1))
        self.assertIn("less than 30 days", found["why"])

    def second(self, row):
        return (datetime.fromisoformat(row["at"]) - self.start) // timedelta(seconds=1)

    def test_every_second_is_what_a_count_that_shares_nothing_makes_it(self):
        """Each second on its own: who spoke last, for how long at most, and whether anything
        unreadable or agreed came since. Its limits are written here, not read from the tool."""
        pick = random.Random(16)
        day = 86400
        for number in range(12):
            events, at = {}, -500
            while at < day:
                interval = pick.choice((1, 2, 3, 30, 60, 200, 299, 300, 301, 400))
                for _ in range(pick.randrange(1, 40)):
                    events.setdefault(at, []).append(
                        (pick.choice((True,) * 6 + (False, "true")), interval))
                    at += pick.choice((interval, interval, interval + 1, 299, 300, 301, 449, 450,
                                       451, 2 * interval, interval + interval // 2, 0))
            events = {at: held for at, held in events.items() if at < day}
            events[day] = [(True, 60)]
            away = [(since := pick.randrange(-300, day), since + pick.randrange(1, 5000))
                    for _ in range(4)]
            heard, broken = {}, set()
            for at, held in events.items():
                answers = [(up, every) for up, every in held if up != "true" and every <= 300]
                if answers:
                    heard[at] = min(answers)  # The worse, then the shorter.
                if len(answers) < len(held):
                    broken.add(at)
            count = dict.fromkeys(("maintenance", "counted", "up", "down", "unknown"), 0)
            reach, last, quiet = 0, None, False
            following = dict(itertools.pairwise(sorted(heard)))
            for second in range(-500, day):
                if second in heard:
                    last, later, quiet = second, following.get(second), False
                if second in broken:
                    quiet = True
                if second < 0:
                    continue
                if any(a <= second < b for a, b in away):
                    count["maintenance"] += 1
                    continue
                count["counted"] += 1
                known = False
                if last is not None:
                    up, every = heard[last]
                    ago = second - last
                    in_time = later is not None and 2 * (later - last) <= 3 * every
                    known = not quiet and ago < 300 and (in_time or ago < every)
                    reach += ago < 300
                count[("up" if heard[last][0] else "down") if known else "unknown"] += 1
            start = END - timedelta(seconds=day)
            rows = [{"at": (start + timedelta(seconds=at)).isoformat(), "up": up, "every": every}
                    for at, held in events.items() for up, every in held]
            pick.shuffle(rows)
            windows = [[(start + timedelta(seconds=n)).isoformat() for n in pair]
                       for pair in away]
            with self.subTest(number):
                found = self.availability.report(rows, 1, 99.9, windows)
                self.assertEqual(found["seconds"], count)
                # The reader's own bound, and that it is one.
                told, second = found["observations"], self.availability.epoch
                lines = self.availability.lines_of(
                    second(datetime.fromisoformat(told["from"])), told["runs"], 10**6)
                agreed = [tuple(second(datetime.fromisoformat(n)) for n in pair)
                          for pair in found["maintenance"]]
                most = self.gates.coverable(lines, second(start), second(END), agreed, 300)
                self.assertEqual(most, reach)
                self.assertLessEqual(count["up"] + count["down"], most)

    def test_a_fault_the_tool_and_the_reader_share_is_still_found(self):
        """Run 15's own: both let 300 become 450, so they agreed, and it was attested."""
        rows = self.every(450)
        for module in (self.availability, self.gates.AVAILABILITY):
            holder = patch.object(module, "LONGEST", 450)
            holder.start()
            self.addCleanup(holder.stop)
        found = self.availability.report(rows, 30, 99.9)
        self.assertEqual((found["met"], found["seconds"]["up"]), (True, MONTH))
        state, why = self.state("D6", found)
        self.assertEqual(state, "invalid evidence", why)
        self.assertIn("speak for 300 seconds at most cover 1728000", why)
        # Two answers at one moment cover it once, and maintenance is not covered at all.
        second = self.availability.epoch(self.start)
        for lines, windows, most in (
            ([(0, "up", 300)] * 5, [], 300), ([(0, "up", 300), (100, "down", 300)], [], 400),
            ([(-200, "up", 300)], [], 100), ([(0, "unread", 0)], [], 0),
            ([(0, "up", 300)], [(50, 100), (250, 900)], 200), ([(950, "up", 300)], [], 50),
        ):
            with self.subTest(lines=lines, windows=windows):
                self.assertEqual(self.gates.coverable(
                    [(second + at, kind, every) for at, kind, every in lines], second,
                    second + 1000, [(second + a, second + b) for a, b in windows], 300), most)

    def test_a_sheet_scored_again_makes_the_same_file(self):
        """How a reviewer confirms a score: on any machine, whatever order the sheet is in."""
        rows = [[f"P{person:02d}", "owner", task, "y", "n", 50 + person,
                 *(("5", "1") * 5 if task == "first_answer" else [""] * 10)]
                for person in range(10) for task in ("setup", "first_answer")]
        columns, made = list(self.usability.COLUMNS), set()
        with tempfile.TemporaryDirectory() as folder:
            sheet, out = Path(folder) / "sessions.csv", Path(folder) / "score.json"
            for seed in range(5):
                order = list(range(len(columns)))
                if seed:
                    random.Random(seed).shuffle(order)
                    random.Random(seed).shuffle(rows)
                with sheet.open("w", encoding="utf-8", newline="") as kept:
                    csv.writer(kept).writerows(
                        [[row[at] for at in order] for row in (columns, *rows)])
                with patch("sys.stdout", StringIO()):
                    self.assertEqual(
                        self.usability.main(["score", str(sheet), "--json", str(out)]), 0)
                made.add(out.read_bytes())
        self.assertEqual(len(made), 1)
        self.assertNotIn(b"\r", made.pop())

    def test_a_line_that_says_two_things_is_not_an_answer(self):
        rows = [json.dumps(row) for row in self.every(300)]
        for name, first in (("up", "false"), ("every", "1"), ("at", '"2020-01-01T00:00:00Z"')):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                log = Path(folder) / "up.jsonl"
                log.write_text("\n".join(
                    [*rows[:100], f'{{"{name}": {first}, {rows[100][1:]}', *rows[101:]]), "utf-8")
                read = self.availability.read(log)
                self.assertEqual((len(read), read.count(None), read[100]), (len(rows), 1, None))
                found = self.availability.report(read, 30, 99.9)
                self.assertEqual((found["seconds"]["unknown"], found["ignored_lines"]), (300, 1))

    def test_the_criteria_decide_how_long_an_answer_may_speak_for(self):
        """Not the collector: criteria that ask for less than it allows are kept to."""
        found = self.availability.report(
            [{**row, "every": 300} for row in self.every(200)], 30, 99.9)
        for longest, right in ((300, True), (299, None), (200, None)):
            with self.subTest(longest=longest):
                right_, why = self.gates.availability(
                    found, {"target": 99.9, "longest_seconds": longest})
                self.assertEqual(right_, self.gates.INVALID if right is None else right, why)
                if right is None:
                    self.assertIn(f"names 300 seconds, and {longest} is the most", why)

    def command(self, rows, *lines, out=None, flags=()):
        """(exit status, what `report` printed, what it wrote) of the command on a log."""
        with tempfile.TemporaryDirectory() as folder:
            log, out = Path(folder) / "up.jsonl", out or Path(folder) / "out.json"
            log.write_text("\n".join([*map(json.dumps, rows), *lines]) + "\n", "utf-8")
            with patch("sys.stdout", StringIO()) as said, patch("sys.stderr", StringIO()):
                try:
                    status = self.availability.main(
                        ["report", str(log), "--json", str(out), *flags])
                except SystemExit as stopped:
                    status = stopped.code
            return (status, json.loads(said.getvalue() or "null"),
                    json.loads(out.read_text("utf-8")))

    def test_the_command_the_reader_and_the_package_say_the_same(self):
        for gap, status, state in ((300, 0, "attested"), (450, 1, "not met")):
            with self.subTest(gap=gap), tempfile.TemporaryDirectory() as folder:
                folder = Path(folder)
                left, printed, written = self.command(
                    self.every(gap), out=folder / FILES["D6"])
                self.assertEqual((left, printed["met"], written["met"]),
                                 (status, not status, not status))
                gate = next(gate for gate in json.loads(self.gates.GATES.read_text("utf-8"))[
                    "gates"] if gate["id"] == "D6")
                (folder / "approvals.json").write_text(json.dumps(
                    {"D6": approved(self.gates, gate, folder)}), encoding="utf-8")
                kept = self.gates.packaged([gate], folder)["gates"][0]
                self.assertEqual(kept["state"], state)
        # A log no report can be made of does not leave the last good one in its place.
        with tempfile.TemporaryDirectory() as folder:
            out, bad = Path(folder) / FILES["D6"], Path(folder) / "windows.json"
            self.assertEqual(self.command(self.every(300), out=out)[0], 0)
            bad.write_text('[["soon", "later"]]', "utf-8")
            status, _, written = self.command(
                self.every(300), out=out, flags=("--maintenance", str(bad)))
            self.assertEqual((status, written["met"]), (2, False))
            self.assertNotEqual(self.state("D6", written)[0], "attested")

    # The sessions sheet (E31).

    def scored(self, data, before=None):
        """(exit status, the report, what only the observer is told) of `score --json`."""
        with tempfile.TemporaryDirectory() as folder:
            sheet, out = Path(folder) / "sessions.csv", Path(folder) / "out.json"
            sheet.write_bytes(data if isinstance(data, bytes) else data.encode())
            if before:
                out.write_text(json.dumps(before), encoding="utf-8")
            with patch("sys.stdout", StringIO()) as said, patch("sys.stderr", StringIO()) as told:
                status = self.usability.main(["score", str(sheet), "--json", str(out)])
            written = out.read_text("utf-8")
        self.assertEqual(json.loads(said.getvalue()), json.loads(written))
        return status, json.loads(written), told.getvalue()

    def sheet(self, columns=None, change=(), **kwargs):
        """The text of a sheet of good sessions; `change` edits its rows of cells."""
        columns = columns or self.usability.COLUMNS
        rows = [list(columns), *([row.get(name, "") for name in columns]
                                 for row in sessions(self.usability, **kwargs))]
        for edit in change:
            edit(rows)
        out = StringIO(newline="")
        csv.writer(out).writerows(rows)
        return out.getvalue()

    def refused(self, data, said):
        """Refused whole: exit 2, nobody named, nothing met, and no older report left."""
        good = self.usability.score(sessions(self.usability))
        status, found, told = self.scored(data, before=good)
        self.assertEqual((status, found["met"], found["people"]), (2, False, 0))
        self.assertIn(said, " ".join(found["wrong"]))
        self.assertIn(said, told)
        self.assertNotIn("P0", json.dumps(found))
        state, why = self.state("E11", found)
        self.assertEqual(state, "not met", why)

    def test_a_column_named_twice_is_refused_whichever_way_round(self):
        """Ten people, all helped: with a second `helped` of "n" after it, 100% unassisted."""
        self.assertEqual(self.scored(self.sheet())[0], 0)
        other = {"participant": "P99", "role": "viewer", "task": "setup", "completed": "n",
                 "helped": "y", "seconds": "9999"}
        for name in self.usability.COLUMNS:
            at = self.usability.COLUMNS.index(name)
            for where, spelt in ((at, name), (None, name), (None, f" {name.upper()} "),
                                 (None, f"\ufeff{name}"), (None, f"{name}\u200b")):
                def twice(rows, where=where, spelt=spelt, name=name):
                    for number, row in enumerate(rows):
                        cell = other.get(name, "3") if number else spelt
                        row.insert(len(row) if where is None else where, cell)

                with self.subTest(name=name, where=where, spelt=spelt):
                    self.refused(self.sheet(change=[twice]), f"{name} is named twice")

    def test_the_first_row_names_each_column_and_nothing_else(self):
        def named(at, text):
            return lambda rows: rows[0].__setitem__(at, text)

        asks = "the first row must name each of these once: participant, role, task"
        good = self.sheet()
        for name, data in (
            ("missing", self.sheet(self.usability.COLUMNS[:-1])),
            ("unknown", self.sheet([*self.usability.COLUMNS, "notes"])),
            ("misspelt", self.sheet(change=[named(4, "help")])),
            ("unnamed", self.sheet(change=[named(4, "")])),
            ("blank", self.sheet(change=[named(4, "  ")])),
            ("an unnamed one more", self.sheet([*self.usability.COLUMNS, ""])),
            ("no first row", good.split("\n", 1)[1]),
            ("semicolons", good.replace(",", ";")), ("tabs", good.replace(",", "\t")),
            ("a blank line first", "\n" + good), ("empty", ""), ("only a mark", "\ufeff"),
        ):
            with self.subTest(name):
                self.refused(data, asks)
        self.refused(self.sheet([*self.usability.COLUMNS, "", ""]), "a column is named twice")

    def test_every_row_holds_one_cell_for_each_column(self):
        for name, edit, said in (
            ("one more", lambda rows: rows[3].append("n"), "row 4: not one cell"),
            ("one blank more", lambda rows: rows[3].append(""), "row 4: not one cell"),
            ("one fewer", lambda rows: rows[3].pop(), "row 4: not one cell"),
            ("cells moved along", lambda rows: rows[3].insert(4, "n"), "row 4: not one cell"),
            ("two rows", lambda rows: (rows[3].pop(), rows[6].pop()), "row 4, 7: not one cell"),
        ):
            with self.subTest(name):
                self.refused(self.sheet(change=[edit]), said)

    def test_what_is_not_a_sheet_is_refused(self):
        good = self.sheet()
        for name, data, said in (
            ("a quote never closed", good.replace("P05", '"P05', 1), "not comma-separated"),
            ("text after a quote", good.replace("P05", '"P"05', 1), "not comma-separated"),
            ("another encoding", good.encode("utf-16"), "not UTF-8"),
            ("bytes that are no text", good.encode() + b"\xff\xfe", "not UTF-8"),
        ):
            with self.subTest(name):
                self.refused(data, said)
        good = self.usability.score(sessions(self.usability))
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "out.json"
            out.write_text(json.dumps(good), "utf-8")
            with patch("sys.stdout", StringIO()), patch("sys.stderr", StringIO()):
                self.assertEqual(self.usability.main(
                    ["score", str(Path(folder) / "gone.csv"), "--json", str(out)]), 2)
            self.assertFalse(json.loads(out.read_text("utf-8"))["met"])

    def test_a_sheet_written_another_way_is_the_same_sessions(self):
        good = self.sheet()
        status, first, told = self.scored(good)
        self.assertEqual((status, first["met"], told), (0, True, ""))
        self.assertEqual(self.state("E11", first)[0], "attested")
        quoted = "\n".join(",".join(f'"{cell}"' for cell in line.split(","))
                           for line in good.split())
        for name, data in (
            ("again", good), ("with a mark", "\ufeff" + good), ("quoted", quoted),
            ("other line ends", good.replace("\r\n", "\n")),
            ("columns the other way round", self.sheet(self.usability.COLUMNS[::-1])),
            ("columns shuffled", self.sheet(random.Random(16).sample(
                self.usability.COLUMNS, len(self.usability.COLUMNS)))),
            ("names with space and case", good.replace("helped", " Helped ", 1)),
            ("rows left blank", good.replace("\r\n", "\r\n\r\n" + "," * 15 + "\r\n", 3)),
        ):
            with self.subTest(name):
                self.assertEqual(self.scored(data), (0, first, ""))

    def test_a_form_that_is_filled_in_is_read(self):
        with tempfile.TemporaryDirectory() as folder:
            form = Path(folder) / "sessions.csv"
            with patch("sys.stdout", StringIO()):
                self.assertEqual(self.usability.main(["template", str(form)]), 0)
            head = form.read_text("utf-8")
        self.assertEqual(self.scored(head + self.sheet().split("\n", 1)[1])[0], 0)

    def test_one_person_written_two_ways_is_one(self):
        """Five people, each a second time in another case, were ten."""
        rows = sessions(self.usability, 5, roles=["owner"] * 5)
        twins = [{**row, "participant": row["participant"].replace("P", " p")} for row in rows]
        found = self.usability.score([*rows, *twins])
        self.assertEqual((found["people"], found["met"]), (5, False))
        self.assertIn("somebody did setup 2 times: one attempt a person a task", found["wrong"])
        # One person's rows spelt both ways are still that person's.
        rows = sessions(self.usability)
        rows[0].update(participant="p00 ", role="Owner")
        self.assertEqual(self.usability.score(rows), self.usability.score(
            sessions(self.usability)))

    def test_who_is_at_fault_is_told_to_the_observer_and_to_nobody_else(self):
        def again(rows):
            rows += [[*rows[1][:3], "n", *rows[1][4:]], ["P77", "owner", "setup", "y", "n", "5",
                                                         *["3"] * 9, "9"]]

        status, found, told = self.scored(self.sheet(change=[again]))
        self.assertEqual((status, found["met"]), (1, False))
        self.assertIn("p00 did setup 2 times", told)
        self.assertIn("somebody did setup 2 times: one attempt a person a task", found["wrong"])
        self.assertNotRegex(json.dumps(found), "(?i)p[0-9]{2}")
        self.assertEqual(self.state("E11", found)[0], "not met")


class EveryGateTests(SimpleTestCase):
    """Run 13, step 1: a valid control for each of the fourteen, then one figure gone at a time."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tool = tool("gates")
        cls.gates = {gate["id"]: gate for gate in json.loads(
            cls.tool.GATES.read_text(encoding="utf-8"))["gates"]}

    def approvals(self, gate, folder, today, **change):
        scope = gate.get("terms", [{}])[0].get("scope")
        return [{**self.tool.binding(gate, folder), "by": f"Person {n}", "role": role,
                 "on": (today - timedelta(days=1)).isoformat(),
                 "until": (today + timedelta(days=30)).isoformat(), "decision": "approved",
                 **({"terms": {"maximum_revocation_delay": {
                     "value": 24, "unit": "hours", "scope": scope}}} if scope else {}),
                 **change} for n, role in enumerate(gate["approvers"])]

    def judged(self, pk, files, approvals=None, change_after=None):
        gate, today = self.gates[pk], date.today()
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            for file, held in files.items():
                (folder / file).write_text(json.dumps(held), encoding="utf-8")
            rows = (approvals or self.approvals)(gate, folder, today)
            (folder / "approvals.json").write_text(json.dumps({pk: rows}), encoding="utf-8")
            for file, held in (change_after or {}).items():
                (folder / file).write_text(json.dumps(held), encoding="utf-8")
            found = self.tool.judge([gate], folder)
        self.assertEqual((found["met"], found["go"]), (0, False))  # Never a release.
        row = found["gates"][0]
        return row["state"], "\n".join(row["why"])

    def test_every_gate_has_a_valid_control(self):
        self.assertEqual(set(GOOD), set(self.gates))
        for pk, files in GOOD.items():
            with self.subTest(pk):
                self.assertEqual(self.judged(pk, files)[0], "attested")

    def test_no_figure_any_gate_reads_can_be_left_out(self):
        for pk, files in GOOD.items():
            for file, held in files.items():
                for at in leaves(held):
                    with self.subTest(pk=pk, file=file, at=at):
                        state, why = self.judged(pk, {**files, file: without(held, at)})
                        self.assertNotEqual(state, "attested")
                        named = [part for part in at if isinstance(part, str)]
                        self.assertTrue(any(part in why for part in named), why)

    def test_no_part_of_an_approval_can_be_left_out(self):
        for pk, files in GOOD.items():
            gate = self.gates[pk]
            asked = ["by", "role", "on", "until", "decision", "criteria"]
            asked += ["evidence"] * bool(gate["evidence"]) + ["policy"] * ("policy" in gate)
            asked += ["terms"] * ("terms" in gate)
            for key in asked:
                with self.subTest(pk=pk, key=key):
                    def less(gate, folder, today, key=key):
                        rows = self.approvals(gate, folder, today)
                        del rows[0][key]
                        return rows

                    state, why = self.judged(pk, files, approvals=less)
                    self.assertNotEqual(state, "attested")
                    self.assertTrue(why)

    def test_the_reports_run_13_attested_are_not_any_more(self):
        for pk, held, state, said in (
            ("E11", {"met": True}, "no evidence", "schema is not recorded"),
            ("E11", {"met": True, "people": 1, "unassisted_percent": 20,
                     "usability_scale": {"average": 10}}, "not met", "people is 1, needs >= 10"),
            ("D6", {"met": True, "target": 99.9, "window": {"days": 30}}, "no evidence",
             "window.seconds is not recorded"),
            ("D6", {"met": True, "target": 99.9, "window": {"days": 30},
                    "up_with_unknown_as_down": 20}, "no evidence",
             "window.seconds is not recorded"),
        ):
            with self.subTest(pk=pk, held=held):
                found, why = self.judged(pk, {FILES[pk]: held})
                self.assertEqual(found, state, why)
                self.assertIn(said, why)

    def test_figures_that_do_not_add_up_are_invalid_and_limits_missed_are_not_met(self):
        d6, e11 = GOOD["D6"][FILES["D6"]], GOOD["E11"][FILES["E11"]]
        self.assertEqual(d6["seconds"], {"maintenance": 0, "counted": MONTH, "up": MONTH - 2592,
                                         "down": 2472, "unknown": 120})
        # Adds up, and is under 99.9% by one second.
        under = tool("availability").report(watched(2593), 30, 99.9)
        faulty = sessions(tool("usability"))
        faulty[0]["seconds"] = "fast"
        for pk, data, state in (
            ("D6", put(d6, "window.seconds", MONTH - 1), "invalid evidence"),
            ("D6", put(d6, "window.to", "2027-01-31T00:00:01+00:00"), "invalid evidence"),
            ("D6", put(d6, "window.from", "2027-01-01T00:00:00"), "invalid evidence"),
            ("D6", put(d6, "seconds.counted", MONTH - 1), "invalid evidence"),
            ("D6", put(d6, "seconds.unknown", 0), "invalid evidence"),
            ("D6", put(d6, "seconds.up", float("nan")), "invalid evidence"),
            ("D6", put(d6, "seconds.up", -1), "invalid evidence"),
            ("D6", put(d6, "seconds.up", True), "invalid evidence"),
            ("D6", put(d6, "seconds.up", "2589408"), "invalid evidence"),
            ("D6", put(d6, "seconds.down", 2001), "invalid evidence"),
            ("D6", put(d6, "seconds.maintenance", 10), "invalid evidence"),
            ("D6", {**d6, "up_with_unknown_as_down": 100}, "invalid evidence"),
            ("D6", put(d6, "first_answer.at", "2027-01-01T00:02:01+00:00"), "invalid evidence"),
            ("D6", under, "not met"),
            # It adds up too, and says it met a target its own answers do not reach.
            ("D6", {**put(put(d6, "seconds.down", 2473), "seconds.unknown", 119)},
             "invalid evidence"),
            ("D6", put(d6, "met", False), "not met"),
            # Written by a collector that spoke for a missed answer.
            ("D6", put(d6, "schema", "availability/2"), "not met"),
            ("D6", put(d6, "schema", "availability/3"), "not met"),
            # And by one that spoke for seven and a half minutes.
            ("D6", put(d6, "schema", "availability/4"), "not met"),
            ("E11", put(e11, "roles.owner", 5), "invalid evidence"),
            ("E11", put(put(e11, "roles.owner", 0), "roles.analyst", 4), "invalid evidence"),
            ("E11", put(e11, "attempts", 21), "invalid evidence"),
            ("E11", put(e11, "unassisted", 20), "invalid evidence"),
            ("E11", put(e11, "tasks.setup.tried", 11), "invalid evidence"),
            ("E11", put(e11, "tasks.setup.unassisted", 11), "invalid evidence"),
            ("E11", put(e11, "tasks.setup.unassisted_seconds", [899] * 9), "invalid evidence"),
            ("E11", put(e11, "tasks.setup.unassisted_seconds", [899] * 9 + [float("inf")]),
             "invalid evidence"),
            ("E11", put(e11, "tasks.first_answer.median_seconds", 299), "invalid evidence"),
            ("E11", put(e11, "tasks.first_answer.median_seconds", 300), "invalid evidence"),
            ("E11", put(e11, "usability_scale.total", 802), "invalid evidence"),
            ("E11", put(e11, "usability_scale.total", 1002.5), "invalid evidence"),
            ("E11", put(e11, "usability_scale.average", 10), "invalid evidence"),
            ("E11", put(e11, "usability_scale.total", 800), "invalid evidence"),
            ("E11", put(e11, "usability_scale.people", 9), "invalid evidence"),
            ("E11", put(e11, "wrong", ["row 3: seconds must be a number over 0"]),
             "invalid evidence"),  # Nothing with a fault in it meets anything.
            ("E11", put(e11, "wrong", [3]), "invalid evidence"),
            ("E11", tool("usability").score(faulty), "not met"),
            ("E11", put(e11, "wrong", "none"), "invalid evidence"),
            ("E11", put(e11, "met", False), "not met"),
            ("E11", put(e11, "schema", "usability/1"), "not met"),
            ("E11", put(e11, "schema", "usability/2"), "not met"),
            ("E11", put(e11, "schema", "usability/3"), "not met"),
        ):
            with self.subTest(pk=pk, data=data):
                found, why = self.judged(pk, {FILES[pk]: data})
                self.assertEqual(found, state, why)
        # A limit is the criteria's: a report cannot write its own, and one that met the
        # tool's is still judged by these.
        own = put(at_the_edge("E11"), "tasks.first_answer.limit_seconds", 500)
        self.assertEqual(self.judged("E11", {FILES["E11"]: own})[0], "invalid evidence")
        asked = next(wanted for _, test, wanted in self.gates["E11"]["evidence"][0]["checks"]
                     if test == "usability")
        self.assertIs(self.tool.usability(e11, asked)[0], True)
        for stricter in ({"median_seconds": {"setup": 900, "first_answer": 299}},
                         {"unassisted_percent": 95}, {"usability_scale": 80.25},
                         {"in_a_role": 4}):
            with self.subTest(stricter):
                self.assertIs(self.tool.usability(e11, {**asked, **stricter})[0], False)
        asked = next(wanted for _, test, wanted in self.gates["D6"]["evidence"][0]["checks"]
                     if test == "availability")
        self.assertIs(self.tool.availability(d6, asked)[0], True)
        self.assertIs(self.tool.availability(d6, {**asked, "target": 99.91})[0], False)
        # The most an answer speaks for is the criteria's too: this one's came every minute.
        self.assertEqual(self.tool.availability(d6, {**asked, "longest_seconds": 59})[0],
                         self.tool.INVALID)

    def test_what_the_tools_write_is_what_the_reader_reads(self):
        written = tool("availability").report(watched(2000), 30, 99.9)
        self.assertEqual(self.judged("D6", {FILES["D6"]: written})[0], "attested")
        usability = tool("usability")
        found = usability.score(sessions(usability, fail=1))
        self.assertNotIn("P00", json.dumps(found))  # It names nobody.
        self.assertEqual(self.judged("E11", {FILES["E11"]: found})[0], "attested")

    def test_what_a_tool_writes_beside_its_counts_is_held_to_them_where_it_is_there(self):
        """Run 14: a report's minutes, shares, line counts, a task's and a check's own verdict
        and the limits it was scored against decide nothing, so the reader never looked at
        them, and `outages: -1`, `down_minutes: "43.2"` or a task the report itself says
        failed were attested. There, each must be of its kind and what the report's own
        figures make it, to its rounding. Left out or null, it claims nothing."""
        usability = tool("usability")
        written = {"D6": tool("availability").report(watched(2000), 30, 99.9),
                   "E11": usability.score(sessions(usability, fail=1))}
        beside = {"D6": ["maintenance_minutes", "answers", "ignored_lines",
                         "same_moment_answers", "watched_percent", "up_of_time_watched",
                         "up_with_unknown_as_down", "down_minutes", "allowed_down_minutes",
                         "outages", "longest_outage_minutes", "why"],
                  "E11": ["unassisted_percent", "unassisted_interval", "usability_scale.average",
                          *(f"tasks.{task}.{key}" for task in ("setup", "first_answer")
                            for key in ("limit_seconds", "met")),
                          *(f"limits.{key}" for key in ("people", "in_a_role",
                                                        "unassisted_percent", "usability_scale",
                                                        "seconds.setup", "seconds.first_answer")),
                          *(f"checks.{key}" for key in written["E11"]["checks"])]}
        for pk, report in written.items():
            read = self.tool.figures(self.gates[pk])
            # Every figure the tool writes is either read to decide or listed here.
            for at in leaves(report):
                path = ".".join(map(str, at))
                if path not in beside[pk] and not path.startswith(("roles.", "tried.",
                                                                    "wrong")):
                    self.assertIn(path, read, f"{pk} writes {path}: is it read or beside?")
            self.assertEqual(self.judged(pk, {FILES[pk]: report})[0], "attested")
            for path in beside[pk]:
                held = value_at(report, path)
                with self.subTest(pk=pk, path=path):
                    self.assertEqual(self.judged(pk, {FILES[pk]: put(report, path, ...)})[0],
                                     "attested")  # Left out, it says nothing.
                    self.assertEqual(self.judged(pk, {FILES[pk]: put(report, path, None)})[0],
                                     "attested")
                    for bad in ([str(held), 1, ""] if isinstance(held, bool | str)
                                else [str(held), True, -1, float("nan"), float("inf"), [held]]
                                if not isinstance(held, list)
                                else [str(held), [held[0]], [held[1], held[0] - 1], 1]):
                        if isinstance(held, str) and bad == held:
                            continue
                        state, why = self.judged(pk, {FILES[pk]: put(report, path, bad)})
                        self.assertEqual(state, "invalid evidence", (bad, why))
                        self.assertIn(path, why)
        d6 = written["D6"]
        for pk, path, bad in (
            ("D6", "maintenance_minutes", 1.0),
            ("D6", "down_minutes", d6["down_minutes"] + 0.1),
            ("D6", "allowed_down_minutes", 0.0),
            ("D6", "watched_percent", 90.0),
            ("D6", "up_of_time_watched", 100.0),
            ("D6", "outages", 0),
            ("D6", "longest_outage_minutes", 30 * 1440 + 1),
            ("D6", "answers", 0),
            ("D6", "same_moment_answers", d6["answers"] + 1),
            ("D6", "why", "up for less than the target, counting time nobody watched as down"),
            ("E11", "unassisted_percent", 90.0),
            ("E11", "unassisted_interval", [0.0, 100.0]),
            ("E11", "usability_scale.average", 80.0),
            ("E11", "tasks.setup.met", False),
            ("E11", "tasks.first_answer.met", False),
            ("E11", "tasks.setup.limit_seconds", 100),  # Its own median is 120: met is false.
            ("E11", "checks.enough_people", False),
            ("E11", "checks.unassisted", False),
            ("E11", "checks.setup_time", False),
            ("E11", "checks.usability_scale", False),
            ("E11", "checks.file_is_clean", False),
            ("E11", "limits.people", 11),  # Ten people are not enough by its own limit.
            ("E11", "limits.in_a_role", 0),
            ("E11", "limits.unassisted_percent", 101),
        ):
            with self.subTest(pk=pk, path=path, bad=bad):
                state, why = self.judged(pk, {FILES[pk]: put(written[pk], path, bad)})
                self.assertEqual(state, "invalid evidence", why)
                self.assertIn(path.split(".")[-1], why)

    def test_an_approval_of_the_criteria_before_this_counts_for_nothing(self):
        self.assertGreaterEqual(json.loads(self.tool.GATES.read_text("utf-8"))["version"], 11)
        version_10 = {pk: json.loads(json.dumps(self.gates[pk]).replace(now, then))
                      for pk, now, then in (("D6", "availability/5", "availability/4"),
                                            ("E11", "usability/4", "usability/3"))}
        del version_10["D6"]["evidence"][0]["checks"][-1][-1]["longest_seconds"]
        for pk, before in itertools.product(("D6", "E11"), (VERSION_7, version_10)):
            with self.subTest(pk):
                old = self.tool.criteria(before[pk])
                self.assertNotEqual(old, self.tool.criteria(self.gates[pk]))

                def then(gate, folder, today, old=old):
                    return self.approvals(gate, folder, today, criteria=old)

                state, why = self.judged(pk, GOOD[pk], approvals=then)
                self.assertEqual(state, "no evidence")
                self.assertIn("does not name these criteria", why)
                # A new evidence schema is a new criterion too.
                schema = next(wanted for path, _, wanted in self.gates[pk]["evidence"][0]["checks"]
                              if path == "schema")
                gate = json.loads(json.dumps(self.gates[pk]).replace(schema, f"{schema}.1"))
                self.assertNotEqual(self.tool.criteria(gate), self.tool.criteria(self.gates[pk]))

    def test_tampered_expired_and_mismatched_evidence_still_fails(self):
        # As good, and not what was approved.
        tampered = tool("availability").report(watched(), 30, 99.9)
        state, why = self.judged("D6", GOOD["D6"], change_after={FILES["D6"]: tampered})
        self.assertEqual(state, "no evidence")
        self.assertIn("not given for this evidence as it is now", why)

        def ended(gate, folder, today):
            return self.approvals(gate, folder, today,
                                  on=(today - timedelta(days=40)).isoformat(),
                                  until=(today - timedelta(days=1)).isoformat())

        state, why = self.judged("E11", GOOD["E11"], approvals=ended)
        self.assertEqual(state, "no evidence")
        self.assertIn("the approval ended", why)
        files = {**GOOD["D4"], "D4-restore-check.json": {
            **GOOD["D4"]["D4-restore-check.json"], "revision": "c" * 40}}
        state, why = self.judged("D4", files)
        self.assertEqual(state, "invalid evidence")
        self.assertIn("names 2 revisions", why)
        moved = put(GOOD["G3"]["G2-mixed-load.json"], "revision", "c" * 40)
        state, why = self.judged("G3", GOOD["G3"], change_after={"G2-mixed-load.json": moved})
        self.assertEqual(state, "no evidence")
        self.assertIn("not given for this evidence as it is now", why)
