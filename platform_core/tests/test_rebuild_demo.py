"""The one-click demo build, as a new machine runs it.

The imports from Jira and ServiceNow and the graph build are stubbed, so this
checks what the builder creates, not what those systems hold.
"""

import importlib.util
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from platform_core import ai
from platform_core.models import (
    Application,
    ApplicationGrant,
    CodeRepository,
    KnowledgeSource,
    Organization,
    OrganizationMember,
    User,
)

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "documentation/demo/docs"
RUNBOOKS = ROOT / "documentation/demo/carepathops-runbooks"
#: Where each copy in the runbooks folder comes from, in the lifecycle documents.
RUNBOOK_ORIGINALS = {
    "deployment-runbook.md": "05-release/deployment-runbook.md",
    "operations-runbook.txt": "06-operate/operations-runbook.txt",
    "incident-2026-08-14-postmortem.docx": "06-operate/incident-2026-08-14-postmortem.docx",
    "service-level-objectives.xlsx": "06-operate/service-level-objectives.xlsx",
}
#: (folder name, files) each application's knowledge is loaded from.
KNOWLEDGE = {
    "CarePathDev": ("docs", sum(1 for path in DOCS.rglob("*") if path.is_file())),
    "CarePathOps": ("carepathops-runbooks", len(RUNBOOK_ORIGINALS)),
}


def builder():
    spec = importlib.util.spec_from_file_location("rebuild_demo", ROOT / "scripts/rebuild_demo.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@override_settings(
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    DOCUMENT_AUTO_CONVERT=False,
    # A new machine: nothing configured for local folders. Step 0 has to
    # enable them for step 10 to register the code folder in the same run.
    CODE_GRAPH_LOCAL_ROOTS=[],
    CODE_FACTORY_LOCAL_WRITE=False,
    CODE_FACTORY_LOCAL_TESTS=False,
)
class RebuildDemoTests(TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        storage = override_settings(BASE_DIR=Path(scratch.name))
        storage.enable()
        self.addCleanup(storage.disable)
        config = Path(scratch.name) / "local.toml"
        config.write_text(
            'mode = "development"\nhosts = ["localhost"]\n'
            f'secret_directory = "{Path(scratch.name).as_posix()}/secrets"\n'
            "# keep me\nallow_demo_reset = false\n",
            encoding="utf-8",
        )
        self.config = config
        environment = patch.dict("os.environ", {"DIGITAL_BRAIN_CONFIG": str(config)})
        environment.start()
        self.addCleanup(environment.stop)
        self.demo = builder()
        for stub in (
            # .env is written beside ROOT; never into the real checkout.
            patch.object(self.demo, "ROOT", Path(scratch.name)),
            patch.object(self.demo, "build_graphs"),
            patch.object(self.demo, "compare_models"),
            patch("platform_core.connectors.sync", return_value=0),
        ):
            stub.start()
            self.addCleanup(stub.stop)

    def build(self):
        self.assertEqual(self.demo.main(), 0)

    def test_a_new_machine_gets_acmeadmin_acme_and_both_applications(self):
        self.build()
        owner = User.objects.get(username="acmeadmin")
        self.assertTrue(owner.check_password("demo123456789"))
        self.assertFalse(owner.is_platform_admin)
        org = Organization.objects.get(name="ACME")
        self.assertTrue(OrganizationMember.objects.get(organization=org, user=owner).is_admin)
        for name in ("CarePathDev", "CarePathOps"):
            grant = ApplicationGrant.objects.get(application__name=name, user=owner)
            self.assertEqual((grant.role, grant.can_approve), ("owner", True))
            source = KnowledgeSource.objects.get(application__name=name)
            folder, files = KNOWLEDGE[name]
            self.assertEqual((source.provider, source.name), ("folder", folder))
            # Every file in the folder, the quality samples' scans included: a scan
            # OCR cannot read yet is a failed document, still listed.
            self.assertEqual(source.documents.exclude(status="deleted").count(), files)
        repository = CodeRepository.objects.get(application__name="CarePathDev")
        self.assertEqual((repository.provider, repository.name), ("local", "carepath"))
        self.assertEqual(
            sorted(Application.objects.values_list("product__portfolio__name", "product__name")),
            [("Integrated Care", "Care Coordination")] * 2,
        )

    def test_each_application_uses_its_purposes_connectors_and_ops_its_automations(self):
        from platform_core.readiness import chosen_connectors
        from platform_core.services import DEFAULT_CONNECTORS

        self.build()
        extra = {"CarePathDev": (), "CarePathOps": ("automation_list",)}
        for name, purpose in (("CarePathDev", "engineering"), ("CarePathOps", "operations")):
            app = Application.objects.get(name=name)
            self.assertEqual(
                sorted(chosen_connectors(app)), sorted((*DEFAULT_CONNECTORS[purpose], *extra[name]))
            )

    def test_carepathops_imports_its_automations_without_the_servicenow_credential(self):
        from platform_core.connector_kinds import automation_list_records
        from platform_core.models import Connector

        # An empty folder, not the demo's own C:/DigitalBrain/secrets: on a machine
        # that has run the demo for real, that one holds working credentials.
        empty = tempfile.TemporaryDirectory()
        self.addCleanup(empty.cleanup)
        with (
            patch.object(self.demo, "CONNECTOR_FOLDER", Path(empty.name).as_posix()),
            patch("platform_core.connectors.sync", return_value=4) as sync,
        ):
            self.build()
        listed = Connector.objects.get(application__name="CarePathOps", kind="automation_list")
        self.assertEqual(listed.name, "carepath-automations")
        records = automation_list_records(listed.config, None)
        self.assertEqual(len(records), 4)
        self.assertEqual(sum("carepath-api-green" in r.body for r in records), 3)
        # No credential file exists here: ServiceNow and Jira are skipped, the list is not.
        synced = {call.args[1] for call in sync.call_args_list}
        self.assertEqual(synced, {listed.pk})
        # A second run finds the connector rather than making another.
        self.build()
        lists = Connector.objects.filter(application__name="CarePathOps", kind="automation_list")
        self.assertEqual(lists.count(), 1)

    def test_step_zero_writes_every_demo_setting_and_the_config_still_loads(self):
        from digitalbrain.configuration import load_config

        self.build()
        lines = self.config.read_text(encoding="utf-8").splitlines()
        demo_root = (ROOT / "documentation" / "demo").resolve().as_posix()
        self.assertIn(f'code_graph_local_roots = ["{demo_root}"]', lines)
        self.assertIn("code_factory_local_write = true", lines)
        self.assertIn("code_factory_local_tests = true", lines)
        self.assertIn('connector_secret_directory = "C:/DigitalBrain/secrets"', lines)
        with patch.dict("os.environ", {"DIGITAL_BRAIN_CONFIG": str(self.config)}):
            loaded = load_config()
        self.assertEqual(loaded["code_graph_local_roots"], [demo_root])

    def test_self_approval_and_demo_reset_are_switched_on_in_the_config(self):
        self.build()
        lines = self.config.read_text(encoding="utf-8").splitlines()
        self.assertIn("allow_self_approval = true", lines)
        self.assertIn("allow_demo_reset = true", lines)
        self.assertNotIn("allow_demo_reset = false", lines)
        self.assertIn("# keep me", lines)
        self.build()
        self.assertEqual(self.config.read_text(encoding="utf-8").count("allow_demo_reset"), 1)

    def test_siteadmin_is_the_platform_administrator_with_the_demo_password(self):
        self.build()
        admin = User.objects.get(username="siteadmin@db.com")
        self.assertTrue(admin.is_platform_admin)
        self.assertTrue(admin.check_password("demo123456789"))
        env = (self.config.parent / ".env").read_text(encoding="utf-8")
        self.assertEqual(env, "SITE_ADMIN_USER_ID=siteadmin@db.com\n")

    def test_an_existing_siteadmin_is_never_elevated_or_reset(self):
        User.objects.create_user("siteadmin@db.com", password="their-own-password")
        self.build()
        admin = User.objects.get(username="siteadmin@db.com")
        self.assertFalse(admin.is_platform_admin)
        self.assertTrue(admin.check_password("their-own-password"))

    def test_running_it_again_creates_nothing_and_keeps_the_password(self):
        self.build()
        owner = User.objects.get(username="acmeadmin")
        owner.set_password("changed-by-the-owner")
        owner.save()
        self.build()
        self.assertEqual(Application.objects.count(), 2)
        self.assertEqual(Organization.objects.count(), 1)
        self.assertEqual(KnowledgeSource.objects.count(), 2)
        self.assertEqual(CodeRepository.objects.count(), 1)
        owner.refresh_from_db()
        self.assertTrue(owner.check_password("changed-by-the-owner"))

    def built(self):
        self.build()
        return {app.name: app for app in Application.objects.all()}

    def test_the_knowledge_graph_is_requested_with_the_configured_model(self):
        from platform_core.models import Document, KnowledgeGraph

        built = self.built()
        Document.objects.filter(application=built["CarePathDev"]).update(status="ready")
        owner = User.objects.get(username="acmeadmin")
        # A credential is said to be mounted: the claim refuses a model it cannot reach.
        with patch("platform_core.ai.credential_problem", return_value=None):
            requested = self.demo.request_ai_graphs(owner, built)
        self.assertEqual([app.name for app in requested], ["CarePathDev"])
        graph = KnowledgeGraph.objects.get(application=built["CarePathDev"])
        self.assertEqual(
            (graph.status, graph.requested_provider, graph.requested_model, graph.requested_by),
            ("queued", "claude", ai.DEFAULT_MODELS["claude"], owner),
        )

    def test_an_enriched_graph_is_never_paid_for_twice(self):
        from platform_core.models import Document, GraphRevision

        built = self.built()
        app = built["CarePathDev"]
        Document.objects.filter(application=app).update(status="ready")
        GraphRevision.objects.create(
            application=app, number=1, fingerprint="f", provider="claude", model="claude-sonnet-5"
        )
        owner = User.objects.get(username="acmeadmin")
        self.assertEqual(self.demo.request_ai_graphs(owner, {app.name: app}), [])

    def test_no_model_is_asked_for_when_graph_generation_is_off(self):
        from platform_core.models import AIConfiguration, Document

        built = self.built()
        app = built["CarePathDev"]
        Document.objects.filter(application=app).update(status="ready")
        AIConfiguration.objects.filter(application=app, purpose="graph_generation").update(
            enabled=False
        )
        owner = User.objects.get(username="acmeadmin")
        self.assertEqual(self.demo.request_ai_graphs(owner, {app.name: app}), [])

    def published_by_the_saved_model(self, app):
        from platform_core.models import GraphRevision

        return GraphRevision.objects.create(
            application=app,
            number=1,
            fingerprint="f",
            provider="claude",
            model=ai.DEFAULT_MODELS["claude"],
            published_at=timezone.now(),
        )

    def test_step_13_reads_every_passage_again_with_the_second_model(self):
        from platform_core.models import AuditEvent, KnowledgeGraph

        built = self.built()
        app = built["CarePathDev"]
        self.published_by_the_saved_model(app)
        owner = User.objects.get(username="acmeadmin")
        with patch("platform_core.ai.credential_problem", return_value=None):
            requested = self.demo.request_comparisons(owner, {app.name: app})
        self.assertEqual(requested, [app])
        graph = KnowledgeGraph.objects.get(application=app)
        self.assertEqual(
            (graph.status, graph.requested_model, graph.read_again_model, graph.requested_by),
            ("queued", self.demo.COMPARE_MODEL, self.demo.COMPARE_MODEL, owner),
        )
        # Switched off as an owner switches it, so nothing lands between the two.
        self.assertTrue(graph.auto_refresh_declined)
        self.assertTrue(AuditEvent.objects.filter(action="graph.auto_refresh_off").exists())

    def test_step_13_is_never_paid_for_twice(self):
        from platform_core.models import GraphRevision

        built = self.built()
        app = built["CarePathDev"]
        self.published_by_the_saved_model(app)
        GraphRevision.objects.create(
            application=app,
            number=2,
            fingerprint="g",
            provider="claude",
            model=self.demo.COMPARE_MODEL,
            quality={"read_again": {"model": self.demo.COMPARE_MODEL, "passages": 4, "left": 0}},
        )
        owner = User.objects.get(username="acmeadmin")
        self.assertEqual(self.demo.request_comparisons(owner, {app.name: app}), [])

    def test_step_13_needs_a_published_version_built_with_a_model(self):
        built = self.built()
        owner = User.objects.get(username="acmeadmin")
        self.assertEqual(self.demo.request_comparisons(owner, built), [])

    def test_step_13_runs_with_ai_and_not_without_it_or_with_no_compare(self):
        unattended = patch("sys.stdin.isatty", return_value=False)
        with override_settings(CLAUDE_USE_HOST_LOGIN=True), unattended:
            self.build()
            self.demo.compare_models.assert_not_called()
            self.assertEqual(self.demo.main(["--ai", "--no-compare"]), 0)
            self.demo.compare_models.assert_not_called()
            self.assertEqual(self.demo.main(["--ai"]), 0)
        self.demo.compare_models.assert_called_once()

    def test_the_question_names_the_second_model(self):
        with (
            override_settings(CLAUDE_USE_HOST_LOGIN=True),
            patch("sys.stdin.isatty", return_value=True),
            patch("builtins.input", return_value="n"),
            patch("builtins.print") as said,
        ):
            self.build()
        printed = " ".join(str(call.args[0]) for call in said.call_args_list if call.args)
        self.assertIn(f"Then {self.demo.COMPARE_MODEL} reads every passage again", printed)

    def test_an_unattended_build_does_not_spend_on_the_host_login(self):
        """No console and no flag is no: a build nobody agreed to must not charge anyone."""
        from platform_core.models import AIConfiguration

        unattended = patch("sys.stdin.isatty", return_value=False)
        with override_settings(CLAUDE_USE_HOST_LOGIN=True), unattended:
            self.build()
        self.assertFalse(AIConfiguration.objects.filter(enabled=True).exists())
        self.demo.build_graphs.assert_called_once()
        self.assertEqual(self.demo.build_graphs.call_args.kwargs, {"ai": False})

    def test_at_a_console_it_asks_and_a_no_builds_without_ai(self):
        from platform_core.models import AIConfiguration

        with (
            override_settings(CLAUDE_USE_HOST_LOGIN=True),
            patch("sys.stdin.isatty", return_value=True),
            patch("builtins.input", return_value="n") as asked,
        ):
            self.build()
        self.assertIn("Build with AI?", asked.call_args.args[0])
        self.assertFalse(AIConfiguration.objects.filter(enabled=True).exists())

    def test_ai_flag_builds_with_the_model_and_switches_tasks_back_on(self):
        from platform_core.models import AIConfiguration

        unattended = patch("sys.stdin.isatty", return_value=False)
        with override_settings(CLAUDE_USE_HOST_LOGIN=True), unattended:
            self.build()
            self.assertEqual(self.demo.main(["--ai"]), 0)
        self.assertEqual(self.demo.build_graphs.call_args.kwargs, {"ai": True})
        self.assertTrue(
            AIConfiguration.objects.filter(purpose="graph_generation", enabled=True).exists()
        )

    def test_with_nothing_to_charge_nobody_is_asked(self):
        with patch("sys.stdin.isatty", return_value=True), patch("builtins.input") as asked:
            self.build()
        asked.assert_not_called()

    def test_production_never_gets_a_known_password(self):
        with override_settings(PRODUCTION=True):
            self.assertEqual(self.demo.main(), 1)
        self.assertFalse(User.objects.filter(username="acmeadmin").exists())

    @override_settings(PRODUCTION=True, DEMONSTRATION=True, ALLOW_DEMO_RESET=True,
                       CODE_FACTORY_LOCAL_WRITE=True, CODE_FACTORY_LOCAL_TESTS=True,
                       SERVICEOPS_TEST_AUTOMATION=True)
    def test_hosted_demo_prompts_without_rewriting_deployed_config(self):
        original = self.config.read_bytes()
        password = "HostedDemo!ChooseYourOwn2026"
        with patch("getpass.getpass", return_value=password):
            self.build()
        self.assertEqual(self.config.read_bytes(), original)
        self.assertFalse((self.config.parent / ".env").exists())
        for username in ("acmeadmin", "siteadmin@db.com"):
            self.assertTrue(User.objects.get(username=username).check_password(password))

    @override_settings(PRODUCTION=True, DEMONSTRATION=True, ALLOW_DEMO_RESET=True,
                       CODE_FACTORY_LOCAL_WRITE=True, CODE_FACTORY_LOCAL_TESTS=True,
                       SERVICEOPS_TEST_AUTOMATION=True)
    def test_mismatched_hosted_password_creates_no_demo_data(self):
        with patch("getpass.getpass", side_effect=["HostedDemo!ChooseYourOwn2026", "different"]):
            with self.assertRaisesMessage(ValueError, "did not match"):
                self.demo.main()
        self.assertFalse(Organization.objects.exists())
        self.assertFalse(User.objects.filter(username="acmeadmin").exists())


class RunbookFolderTests(TestCase):
    """CarePathOps loads its own folder; the scorecard and packs read docs/."""

    def test_each_runbook_is_a_byte_for_byte_copy_of_its_lifecycle_document(self):
        names = sorted(path.name for path in RUNBOOKS.iterdir())
        self.assertEqual(names, sorted(RUNBOOK_ORIGINALS))
        for name, original in RUNBOOK_ORIGINALS.items():
            with self.subTest(name):
                self.assertEqual((RUNBOOKS / name).read_bytes(), (DOCS / original).read_bytes())


class SideBySideTests(SimpleTestCase):
    """The demo build converts and builds its applications at the same time."""

    def test_each_application_gets_a_worker_on_postgresql(self):
        demo = builder()
        with patch("django.db.connection", Mock(vendor="postgresql")):
            self.assertEqual(demo.side_by_side(2), 2)
            self.assertEqual(demo.side_by_side(0), 1)
        with patch("django.db.connection", Mock(vendor="sqlite")):
            self.assertEqual(demo.side_by_side(2), 1, "SQLite has one writer")

    def test_workers_run_the_steps_at_the_same_time(self):
        demo = builder()
        waiting = ["CarePathDev", "CarePathOps"]
        lock = threading.Lock()
        # Both workers are inside a step at once only if they run side by side.
        together = threading.Barrier(2, timeout=5)
        met = []

        def convert_one():
            with lock:
                if not waiting:
                    return False
                waiting.pop()
            together.wait()
            met.append(threading.current_thread().name)
            return True

        with patch("django.db.connections") as connections:
            finished = demo.drive((convert_one,), lambda: not waiting, time.monotonic() + 10, 2)
        self.assertTrue(finished)
        self.assertEqual(sorted(met), ["demo-1", "demo-2"])
        self.assertEqual(connections.close_all.call_count, 2, "each worker closes its own")

    def test_one_worker_is_the_loop_it_always_was(self):
        demo = builder()
        calls = []

        def step():
            calls.append(threading.current_thread().name)
            return len(calls) < 3

        self.assertTrue(demo.drive((step,), lambda: True, time.monotonic() + 10))
        self.assertEqual(set(calls), {threading.current_thread().name})
