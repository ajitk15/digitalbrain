"""Ground-truth replays (`replay_pack`, `replay_mine`, `github_history`).

The miner reads GitHub through a mocked transport under `github_write.call`, so
paging, merged-only and key matching run for real with no network. The starter
pack's labels are held to the files they describe: `after` is today's CarePath
file, `before` the file at the fix's parent, and the labels are what `labels`
works out from the two. Both replays run both ways with no provider - one call
patched, the agent the scripted model - and leave nothing behind but receipts,
also when a case fails.
"""

import base64
import json
import subprocess
import tempfile
import unittest
from decimal import Decimal
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.http import Http404
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from platform_core import agent_measurements, github_history, measure_agents, replay_pack
from platform_core.agent_runtime import harness
from platform_core.agent_runtime.scripted import Script
from platform_core.code_review import unified
from platform_core.models import (
    AgentMeasurement,
    AgentStep,
    AIConfiguration,
    CodeFile,
    CodeRepository,
    CodeReview,
    CodeReviewFile,
    CodeSnapshot,
)
from platform_core.scorecard import CAREPATH_CODE, code_snapshot
from platform_core.workbench import add_knowledge

from . import test_code_factory, test_documents
from .test_code_tools import SETTINGS

FHIR = "src/carepath/api/routes_fhir.py"
FIX_SHA = "9300775"


def lf(text):
    return text.replace("\r\n", "\n")


def git(*arguments):
    return subprocess.run(
        ["git", *arguments], cwd=replay_pack.ROOT, capture_output=True, text=True,
        encoding="utf-8", check=True,
    ).stdout


def history_or_skip(case):
    try:
        shallow = git("rev-parse", "--is-shallow-repository").strip() == "true"
        git("cat-file", "-e", f"{case['base_sha']}^{{commit}}")
    except (OSError, subprocess.CalledProcessError):
        raise unittest.SkipTest("git or the fix's history is not available here") from None
    if shallow:
        raise unittest.SkipTest("the clone is shallow: the fix's parent may not be here")


# The miner -------------------------------------------------------------------------


def pull(number, title, merged=True, branch="main-work", body=""):
    return {
        "number": number, "title": title, "body": body,
        "head": {"ref": branch}, "base": {"sha": "a" * 40},
        "merged_at": "2026-10-08T08:00:00Z" if merged else None,
        "merge_commit_sha": f"{number:x}".rjust(40, "b") if merged else None,
    }


BEFORE = "def export(patient):\n    return bundle(patient)\n"
AFTER = (
    "def export(patient):\n    if not consent(patient):  # BR-05\n"
    "        raise Refused()\n    return bundle(patient)\n"
)


class GitHub:
    """A GitHub that answers the four calls the miner makes, and counts them."""

    def __init__(self, pulls, full_first_page=False):
        self.pulls = pulls
        self.full = full_first_page
        self.asked = []

    def __call__(self, url, headers=None, method="GET", body=None):
        self.asked.append(url)
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        path = parsed.path
        if path.endswith("/pulls"):
            page = int(query["page"][0])
            if self.full and page == 1:
                answer = self.pulls + [pull(1000 + n, "filler", merged=False)
                                       for n in range(100 - len(self.pulls))]
            else:
                answer = self.pulls if page == 1 else []
        elif path.endswith("/files"):
            answer = [
                {"filename": "app/export.py", "status": "modified", "patch": "@@"},
                {"filename": "tests/test_export.py", "status": "added", "patch": "@@"},
            ] if query["page"] == ["1"] else []
        elif "/contents/" in path:
            ref = query["ref"][0]
            name = path.split("/contents/", 1)[1]
            text = {"app/export.py": AFTER if ref.startswith("b") else BEFORE,
                    "tests/test_export.py": "def test_refused():\n    pass\n"}[name]
            answer = {"type": "file", "encoding": "base64", "sha": "c" * 40,
                      "content": base64.b64encode(text.encode()).decode()}
        else:
            raise AssertionError(url)
        return json.dumps(answer).encode(), "application/json", "", url


class MinerTests(SimpleTestCase):
    def mined(self, github, pages=github_history.MAX_PAGES):
        with patch("platform_core.github_write.fetch", side_effect=github):
            return github_history.merged_pulls("acme/care", None, pages)

    def test_only_merged_pull_requests_are_kept_and_a_short_page_is_the_last(self):
        github = GitHub([pull(7, "CARE-12 refuse export"), pull(8, "CARE-13", merged=False)])
        found, complete = self.mined(github)
        self.assertEqual([p["number"] for p in found], [7])
        self.assertTrue(complete)
        self.assertEqual(len(github.asked), 1)
        self.assertTrue(github.asked[0].startswith("https://api.github.com/repos/acme/care/pulls?"))

    def test_the_read_is_bounded_by_its_pages(self):
        github = GitHub([pull(7, "CARE-12")], full_first_page=True)
        found, complete = self.mined(github, pages=1)
        self.assertEqual((len(found), complete), (1, False))
        self.assertEqual(len(github.asked), 1)
        found, complete = self.mined(GitHub([pull(7, "CARE-12")], full_first_page=True))
        self.assertTrue(complete)

    def test_a_repository_name_that_is_not_owner_and_name_is_refused(self):
        with self.assertRaises(ValidationError):
            github_history.merged_pulls("../etc", None)

    def test_keys_are_found_in_title_branch_and_body_once_each(self):
        found = github_history.keys_in(
            pull(7, "CARE-12: refuse", branch="fix/CARE-14", body="Also CARE-12 and CARE-15."),
            r"CARE-\d+",
        )
        self.assertEqual(found, ["CARE-12", "CARE-14", "CARE-15"])

    def test_a_case_reads_each_file_at_the_base_and_the_merge_commit(self):
        github = GitHub([])
        with patch("platform_core.github_write.fetch", side_effect=github):
            files, base, merged = github_history.case_files(
                "acme/care", pull(7, "CARE-12"), None
            )
        self.assertEqual(files["app/export.py"], {"before": BEFORE, "after": AFTER})
        self.assertIsNone(files["tests/test_export.py"]["before"])
        self.assertEqual((base, merged), ("a" * 40, pull(7, "x")["merge_commit_sha"]))
        case = replay_pack.make_case("fix", {"key": "CARE-12", "title": "t", "text": "x"},
                                     files, base, merged, "github:acme/care#7")
        self.assertEqual(case["expect"], {
            "paths": ["app/export.py"], "symbols": ["export"],
            "hunks": {"app/export.py": [[2, 3]]}, "identifiers": ["BR-05"],
        })

    def test_a_pull_request_with_no_merge_commit_is_refused(self):
        with self.assertRaises(ValidationError):
            github_history.refs(pull(7, "CARE-12", merged=False))


# The starter pack ------------------------------------------------------------------


class PackLabelTests(SimpleTestCase):
    """Labels come from history; these hold them to the files they describe."""

    def setUp(self):
        self.pack = replay_pack.load_pack()

    def test_it_holds_a_story_and_a_fix_for_care_401_and_says_how_many(self):
        kinds = sorted((case["key"], case["kind"]) for case in self.pack["cases"].values())
        self.assertEqual(kinds, [("CARE-401", "fix"), ("CARE-401", "story")])
        self.assertIn("2 cases: 1 story and 1 fix", self.pack["about"])
        self.assertIn("from history", self.pack["about"])
        for case in self.pack["cases"].values():
            self.assertTrue(case["fix_sha"].startswith(FIX_SHA))
            self.assertTrue(case["ticket"]["title"].startswith("CARE-401 - "))
            self.assertEqual(replay_pack.kind_of(case["ticket"]["text"]), "fix")

    def test_after_is_todays_carepath_file(self):
        for case in self.pack["cases"].values():
            for path, texts in case["files"].items():
                self.assertEqual(
                    texts["after"], lf((CAREPATH_CODE / path).read_text(encoding="utf-8")), path
                )

    def test_before_is_the_file_at_the_fixs_parent(self):
        case = next(iter(self.pack["cases"].values()))
        history_or_skip(case)
        self.assertEqual(git("rev-parse", f"{case['fix_sha']}^").strip(), case["base_sha"])
        for path, texts in case["files"].items():
            old = git("show", f"{case['base_sha']}:demo-artifacts/carepath/{path}")
            self.assertEqual(texts["before"], lf(old), path)

    def test_mining_the_commit_again_gives_the_same_files(self):
        case = next(iter(self.pack["cases"].values()))
        history_or_skip(case)
        files, parent, sha = replay_pack.git_case(FIX_SHA)
        self.assertEqual((parent, sha), (case["base_sha"], case["fix_sha"]))
        self.assertEqual(
            {path: {k: lf(v) for k, v in texts.items()} for path, texts in files.items()},
            case["files"],
        )

    def test_the_labels_are_what_the_change_says(self):
        for case in self.pack["cases"].values():
            self.assertEqual(case["expect"], replay_pack.labels(case["files"], case["key"]))
            self.assertEqual(case["expect"]["paths"], [FHIR])
            self.assertEqual(case["expect"]["symbols"], ["export_everything"])
            self.assertEqual(case["expect"]["identifiers"], ["BR-05"])
            after = case["files"][FHIR]["after"].splitlines()
            for first, last in case["expect"]["hunks"][FHIR]:
                self.assertTrue(1 <= first <= last <= len(after))
            # The consent check the fix wrote is inside a hunk.
            line = next(n for n, text in enumerate(after, 1) if "consent.current(" in text
                        and "if not" in text)
            self.assertTrue(any(a <= line <= b for a, b in case["expect"]["hunks"][FHIR]))
            self.assertNotIn("consent.current(", case["files"][FHIR]["before"])

    def test_a_ticket_reads_its_kind_from_its_type_line(self):
        self.assertEqual(replay_pack.kind_of("Key: KAN-4\nType: Bug\n"), "fix")
        self.assertEqual(replay_pack.kind_of("Key: KAN-5\nType: Story\n"), "story")
        self.assertEqual(replay_pack.kind_of("no type"), "story")

    def test_a_missing_pack_is_refused(self):
        with self.assertRaises(ValidationError):
            replay_pack.load_pack(replay_pack.ROOT / "benchmarks" / "no-such-replay.json")

    def test_mining_needs_a_commit_by_its_sha(self):
        with self.assertRaises(ValidationError):
            replay_pack.git_case("HEAD; rm -rf /")


# The runs ------------------------------------------------------------------------


def nothing_left(test, base):
    test.assertEqual(list(CodeRepository.objects.values_list("pk", flat=True)),
                     [base.repository_id])
    test.assertEqual(list(CodeSnapshot.objects.values_list("pk", flat=True)), [base.pk])
    test.assertFalse(CodeReview.objects.exists())
    test.assertFalse(CodeReviewFile.objects.exists())
    test.assertFalse(AgentStep.objects.exists())


@override_settings(**SETTINGS)
class FixReplayTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        self.snapshot = code_snapshot(SimpleNamespace(app=self.app, people={"owner": self.owner}))
        AIConfiguration.objects.create(
            application=self.app, purpose="code_review", provider="claude",
            model="claude-sonnet-5", input_rate=Decimal("3"), output_rate=Decimal("15"),
            configured_by=self.owner,
        )
        for patcher in (
            patch("platform_core.ai.provider_credential", return_value="sk-ant-test"),
            patch("platform_core.secrets.application_secret", return_value="sk-ant-test"),
            patch("platform_core.graph_ai.graph_citations", return_value=[]),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        pack = replay_pack.load_pack()
        self.pack = {**pack, "cases": replay_pack.cases_of(pack, "fixes")}
        self.case = next(iter(self.pack["cases"].values()))
        texts = self.case["files"][FHIR]
        # What the review is shown: the fix taken out again.
        self.diff, _, _ = unified(FHIR, texts["after"], texts["before"])

    def finding(self, text, source=f"diff:{FHIR}"):
        return json.dumps({"findings": [{
            "severity": "high", "category": "correctness",
            "title": "The export no longer checks consent", "explanation": "BR-05.",
            "quotes": [{"source": source, "text": text}],
        }]})

    def run_both(self):
        check = "    fetch_patient(connection, patient_id)"
        self.assertIn("-" + check, self.diff)
        docstring = '    """One patient\'s record as a FHIR R4 Bundle. FR-10."""'
        self.assertIn("+" + docstring, self.diff)
        script = Script([("read_diff", {"path": FHIR})], self.finding(check))

        def one_shot(config, question, citations, token, **options):
            return ({"id": "req-1", "usage": {"prompt_tokens": 1000, "completion_tokens": 200}},
                    self.finding(docstring))

        with (
            patch.object(harness, "runtime_for", return_value=script),
            patch("platform_core.claude_agents.completion", side_effect=one_shot),
        ):
            return replay_pack.run(self.owner, self.app, "fixes", pack=self.pack)

    @override_settings(CODE_REVIEW_AGENT_TOOLS=True)
    def test_both_ways_are_scored_against_the_fix_and_nothing_is_left(self):
        record = self.run_both()
        by_mode = {row["mode"]: row for row in record["details"]}
        # One call quoted the old docstring the bug brings back: outside the fix.
        self.assertEqual((by_mode["one_shot"]["found"], by_mode["one_shot"]["noise"]), (False, 1))
        # With tools it quoted the check the fix wrote, inside a fix hunk.
        self.assertEqual((by_mode["tools"]["found"], by_mode["tools"]["noise"]), (True, 0))
        self.assertEqual(by_mode["tools"]["tool_calls"], 1)
        self.assertEqual(Decimal(by_mode["one_shot"]["cost"]), Decimal("0.006"))
        self.assertEqual(record["metrics"]["tools"]["found"], 1)
        self.assertTrue(replay_pack.verdict(record["metrics"]).startswith("Tools clear the bar"))
        self.assertEqual(record["pack"], replay_pack.pack_digest(self.pack["cases"]))
        nothing_left(self, self.snapshot)

    def test_a_quote_naming_the_fixed_definition_is_a_hit(self):
        self.assertTrue(replay_pack.fix_hit(
            self.case, {"quotes": [{"source": "x", "text": "def export_everything("}]}, {}
        ))
        self.assertFalse(replay_pack.fix_hit(
            self.case, {"quotes": [{"source": "x", "text": "def other("}]}, {}
        ))

    def test_a_refused_call_is_a_row_and_the_replay_is_still_removed(self):
        with patch("platform_core.ai.invoke_ai", side_effect=ValidationError("Budget used.")):
            record = replay_pack.run(self.owner, self.app, "fixes", ("one_shot",),
                                     pack=self.pack)
        self.assertEqual(record["details"][0]["failure"], "Budget used.")
        nothing_left(self, self.snapshot)

    def test_an_unexpected_failure_still_removes_the_replay(self):
        with (
            patch("platform_core.code_review.review_answer", side_effect=RuntimeError("boom")),
            self.assertRaises(RuntimeError),
        ):
            replay_pack.run(self.owner, self.app, "fixes", ("one_shot",), pack=self.pack)
        nothing_left(self, self.snapshot)

    def test_the_replay_reads_the_fixed_code_as_its_base(self):
        seen = {}

        def look(review, user, citations, **kwargs):
            seen["base"] = CodeFile.objects.get(snapshot=review.snapshot, path=FHIR).content
            seen["head"] = review.files.get(path=FHIR).head_content
            seen["repository"] = review.snapshot.repository.application_id
            return {"findings": []}

        with patch("platform_core.code_review.review_answer", side_effect=look):
            replay_pack.run(self.owner, self.app, "fixes", ("one_shot",), pack=self.pack)
        self.assertEqual(seen["base"], self.case["files"][FHIR]["after"])
        self.assertEqual(seen["head"], self.case["files"][FHIR]["before"])
        self.assertEqual(seen["repository"], self.app.pk)
        nothing_left(self, self.snapshot)

    # Tenancy ---------------------------------------------------------------------

    def test_another_applications_snapshot_is_never_read(self):
        CodeRepository.objects.filter(pk=self.snapshot.repository_id).update(
            application=self.other
        )
        self.assertIsNone(replay_pack.snapshot_for(self.app, self.case))
        with patch("platform_core.ai.invoke_ai") as call:
            record = replay_pack.run(self.owner, self.app, "fixes", ("one_shot",),
                                     pack=self.pack)
        call.assert_not_called()
        self.assertIn("No code snapshot here", record["details"][0]["failure"])

    def test_someone_without_a_grant_is_not_told_the_application_exists(self):
        with self.assertRaises(Http404):
            replay_pack.run(self.admin, self.app, "fixes", pack=self.pack)
        with self.assertRaises(PermissionDenied):
            replay_pack.run(self.viewer, self.app, "fixes", pack=self.pack)
        nothing_left(self, self.snapshot)

    # Kept beside the pack, never in its place ------------------------------------

    @override_settings(CODE_REVIEW_AGENT_TOOLS=True)
    def test_the_command_records_it_on_the_code_review_agents_page_as_a_replay(self):
        record = self.run_both()
        with tempfile.TemporaryDirectory() as folder:
            with (
                patch.object(replay_pack, "RECORDS", Path(folder) / "replay"),
                patch.object(replay_pack, "run", return_value=record),
            ):
                out = StringIO()
                call_command("replay_pack", str(self.app.pk), "--as", "owner", "--pack",
                             "fixes", "--record", stdout=out)
            [saved] = (Path(folder) / "replay" / "fixes").iterdir()
            row = AgentMeasurement.objects.get()
            self.assertEqual((row.agent, row.pack, row.verdict),
                             ("code-review", "replay-fixes", "clears"))
            self.assertIn("tools: found 1/1, noise 0", out.getvalue())
            # Never read as a run of the pack that decides the switch.
            self.assertEqual(agent_measurements.measurements(self.app, "code-review"), [])
            self.assertNotIn("code-review", agent_measurements.latest_by_agent(self.app))
            # A record made elsewhere loads from its folder, and only there.
            row.delete()
            agent_measurements.load(self.app, saved)
            self.assertEqual(AgentMeasurement.objects.get().pack, "replay-fixes")
        page = self.client.get(reverse("agent", args=[self.app.pk, "code-review"]))
        self.assertContains(page, "Ground-truth replays")
        self.assertContains(page, "Fixes found")
        self.assertContains(page, "1 of 1")
        self.assertContains(page, "Not measured here yet")


@override_settings(GAP_ANALYSIS_AGENT_TOOLS=True, **SETTINGS)
class StoryReplayTests(TestCase):
    setUp_pipeline = test_code_factory.PipelineTests.setUp

    def setUp(self):
        self.setUp_pipeline()
        self.snapshot = code_snapshot(SimpleNamespace(app=self.app, people={"owner": self.owner}))
        pack = replay_pack.load_pack()
        self.pack = {**pack, "cases": replay_pack.cases_of(pack, "stories")}
        self.case = next(iter(self.pack["cases"].values()))
        ticket = self.case["ticket"]
        add_knowledge(self.owner, self.app.pk, ticket["title"], ticket["text"],
                      source="https://team.atlassian.net/browse/KAN-4")
        self.read = {}

    def answer(self, citations, tools):
        """One call cites the code it was handed (consent.py, not the export); with
        tools the ticket, naming the definition the fix changed."""
        self.read["fhir"] = CodeFile.objects.exclude(snapshot=self.snapshot).get(
            path=FHIR
        ).content
        titles = [str(c.get("title")) for c in citations]
        consent = next(str(n) for n, t in enumerate(titles, 1) if "services/consent.py" in t)
        ticket = next(str(n) for n, t in enumerate(titles, 1) if "CARE-401" in t)
        item = {"category": "functional", "rubric": "", "severity": "high"}
        if tools:
            item.update(title="Export ignores consent", evidence=[{"source_id": ticket}],
                        explanation="export_everything never asks the consent service.")
        else:
            item.update(title="Consent is never read", evidence=[{"source_id": consent}],
                        explanation="Nothing reads the consent decision.")
        return json.dumps({"items": [item]})

    def measured(self):
        test = self

        def one_shot(*args, **kwargs):
            citations = next(a for a in args if isinstance(a, list))
            return test.answer(citations, tools=False)

        class Reader:
            def run(self, model, question, citations, *args, tools=None, **kwargs):
                script = Script([("search_knowledge", {"query": "consent export"})],
                                test.answer(citations, tools=True))
                return script.run(model, question, citations, *args, tools=tools, **kwargs)

        with (
            patch("platform_core.ai.invoke_ai", side_effect=one_shot),
            patch("platform_core.ai.provider_credential", return_value="unused"),
            patch.object(harness, "runtime_for", return_value=Reader()),
        ):
            return replay_pack.run(self.owner, self.app, "stories", pack=self.pack)

    def test_both_ways_read_the_code_before_the_change_and_are_scored_on_where_they_point(self):
        record = self.measured()
        # The snapshot it read was the code before the fix.
        self.assertEqual(self.read["fhir"], self.case["files"][FHIR]["before"])
        alone, tools = record["metrics"]["one_shot"], record["metrics"]["tools"]
        # One call cited a file the fix never touched: no recall, no precision.
        self.assertEqual((alone["paths_hit"], alone["paths_cited"], alone["precision"]),
                         (0, 1, 0.0))
        # With tools it cited the ticket and named the definition. BR-05 is in both
        # what was cited: the consent service's own passage names it too.
        self.assertEqual((tools["paths_hit"], tools["paths_cited"]), (0, 0))
        self.assertEqual((alone["symbols_named"], tools["symbols_named"]), (0, 1))
        self.assertEqual((alone["identifiers_cited"], tools["identifiers_cited"]), (1, 1))
        self.assertEqual(tools["paths_expected"], 1)
        self.assertEqual(tools["tool_calls"], 1)
        self.assertTrue(replay_pack.verdict(record["metrics"]).startswith("Tools clear the bar"))
        nothing_left(self, self.snapshot)

    def test_a_cited_file_the_change_touched_is_a_hit(self):
        items = [{"title": "t", "explanation": "", "citations": [
            {"id": "code:1", "title": f"{FHIR} · line 20", "excerpt": "def export_everything("},
            {"id": "code:2", "title": "src/carepath/app.py · line 1", "excerpt": ""},
        ]}]
        found = replay_pack.score_story(self.case, items, {"code:1": FHIR, "code:2": "app.py"})
        self.assertEqual((found["paths_hit"], found["paths_cited"], found["symbols_named"]),
                         (1, 2, 1))

    def test_a_ticket_that_is_not_imported_is_said_and_costs_nothing(self):
        from platform_core.models import KnowledgeEntry

        KnowledgeEntry.objects.filter(title__startswith="CARE-401").delete()
        with patch("platform_core.ai.invoke_ai") as call:
            record = replay_pack.run(self.owner, self.app, "stories", ("one_shot",),
                                     pack=self.pack)
        call.assert_not_called()
        self.assertEqual(record["details"][0]["failure"],
                         "No imported ticket here is titled CARE-401.")
        nothing_left(self, self.snapshot)

    def test_measure_agents_says_both_replays_are_ready(self):
        AIConfiguration.objects.create(
            application=self.app, purpose="code_review", provider="claude",
            model="claude-sonnet-5", input_rate=Decimal("3"), output_rate=Decimal("15"),
            configured_by=self.owner,
        )
        said = {check.pack: (ok, text) for check, ok, text in measure_agents.readiness(self.app)}
        self.assertEqual(said["replay-stories"],
                         (True, "1 of its 1 stories have their ticket and files here"))
        self.assertEqual(said["replay-fixes"], (True, "1 of its 1 fixes have their files here"))
        ran = []
        with patch("platform_core.management.commands.measure_agents.call_command",
                   side_effect=lambda *args, **kwargs: ran.append(args)):
            call_command("measure_agents", str(self.app.pk), "--as", "owner", "--run",
                         stdout=StringIO())
        self.assertIn(("replay_pack", str(self.app.pk), "--as", "owner", "--pack", "fixes",
                       "--record"), ran)


class MineCommandTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)

    def test_merged_pull_requests_naming_an_imported_ticket_become_cases(self):
        add_knowledge(self.owner, self.app.pk, "CARE-12 - Export ignores consent",
                      "CARE-12 - Export ignores consent\n\nKey: KAN-9\nType: Bug\n\nRefuse it.",
                      source="https://team.atlassian.net/browse/KAN-9")
        github = GitHub([
            pull(7, "CARE-12 refuse export"),
            pull(8, "CARE-13 not imported here"),
            pull(9, "CARE-12 never merged", merged=False),
        ])
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "replay-acme.json"
            with (
                patch("platform_core.github_write.fetch", side_effect=github),
                patch("platform_core.link_sources.github_token", return_value=None),
            ):
                call_command("replay_mine", "--repo", "acme/care", "--keys", r"CARE-\d+",
                             "--app", str(self.app.pk), "--out", str(out), stdout=StringIO())
            pack = replay_pack.load_pack(out)
        [(key, case)] = pack["cases"].items()
        self.assertEqual((case["kind"], case["source"]), ("fix", "github:acme/care#7"))
        self.assertTrue(key.startswith("CARE-12-fix-"))
        self.assertEqual(case["ticket"]["title"], "CARE-12 - Export ignores consent")
        self.assertEqual(case["expect"]["paths"], ["app/export.py"])
        self.assertIn("1 case: 0 stories and 1 fix", pack["about"])
        # Read-only: every request was a GET to the GitHub API.
        self.assertTrue(all(url.startswith("https://api.github.com/") for url in github.asked))


class MeasureAgentsReplayTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)

    def test_without_a_snapshot_a_replay_says_what_to_index(self):
        AIConfiguration.objects.create(
            application=self.app, purpose="code_review", provider="claude",
            model="claude-sonnet-5", input_rate=Decimal("3"), output_rate=Decimal("15"),
            configured_by=self.owner,
        )
        said = {check.pack: (ok, text) for check, ok, text in measure_agents.readiness(self.app)}
        self.assertFalse(said["replay-fixes"][0])
        self.assertIn("documentation/demo/carepath", said["replay-fixes"][1])
        self.assertEqual(said["replay-stories"],
                         (False, "Set up Code Factory in AI settings."))
