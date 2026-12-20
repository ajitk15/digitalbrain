"""First-run setup: configuration repair and AI credential seeding.

These cover the two things that made a moved project look broken - a
config/local.toml still naming the old machine's secret directory, and a new
application with no credential and no AI configuration at all.
"""

import importlib.util
import tempfile
from decimal import Decimal
from pathlib import Path

from django.test import TestCase, override_settings
from django.urls import reverse

from platform_core.ai import (
    DEFAULT_CREDENTIAL_NAMES,
    DEFAULT_MODELS,
    ROUTING_MODELS,
    SEEDED_DISABLED,
    configured_providers,
    seed_application_ai,
)
from platform_core.models import (
    AI_PURPOSES,
    AIConfiguration,
    Application,
    ApplicationGrant,
    Organization,
    OrganizationMember,
    Portfolio,
    Product,
    User,
)

ROOT = Path(__file__).resolve().parent.parent.parent


def load_script(name):
    """Import a scripts/*.py module by path; they are not on the import path."""
    specification = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


class ConfigurationRepairTests(TestCase):
    """scripts/init_local.py rewriting a stale absolute secret_directory."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.config = Path(self.directory.name) / "local.toml"

        self.repair = load_script("init_local").repair_config

    def test_a_stale_absolute_path_is_rewritten_and_other_keys_survive(self):
        self.config.write_text(
            'mode = "development"\n'
            'hosts = ["localhost"]\n'
            'secret_directory = "D:/OldMachine/digitalbrian/.runtime/secrets"\n'
            "# a comment the operator wrote\n"
            "claude_use_host_login = true\n",
            encoding="utf-8",
        )
        expected = "C:/New/.runtime/secrets"
        stale = self.repair(self.config, expected)
        self.assertEqual(stale, "D:/OldMachine/digitalbrian/.runtime/secrets")
        body = self.config.read_text(encoding="utf-8")
        self.assertIn(f'secret_directory = "{expected}"', body)
        self.assertNotIn("OldMachine", body)
        # The point of a line rewrite rather than a TOML round-trip.
        self.assertIn("claude_use_host_login = true", body)
        self.assertIn("# a comment the operator wrote", body)

    def test_a_correct_path_is_left_untouched(self):
        expected = "C:/Right/secrets"
        self.config.write_text(
            f'mode = "development"\nsecret_directory = "{expected}"\n', encoding="utf-8"
        )
        before = self.config.read_text(encoding="utf-8")
        self.assertIsNone(self.repair(self.config, expected))
        self.assertEqual(self.config.read_text(encoding="utf-8"), before)

    def test_a_missing_key_is_added_rather_than_silently_ignored(self):
        self.config.write_text('mode = "development"\nhosts = ["localhost"]\n', encoding="utf-8")
        self.assertIsNone(self.repair(self.config, "C:/Added/secrets"))
        self.assertIn(
            'secret_directory = "C:/Added/secrets"', self.config.read_text(encoding="utf-8")
        )


class DevelopmentDefaultsTests(TestCase):
    """scripts/init_local.py switching development features on, and starting without Docker."""

    SERVICES = (
        'mode = "development"\n'
        'hosts = ["localhost"]\n'
        'secret_directory = "C:/s"\n'
        "allow_demo_reset = false\n"
        'clamd = "127.0.0.1:3310"\n'
        "\n"
        "[originals]\n"
        'store = "s3"\n'
        'bucket = "b"\n'
        "\n"
        "[database]\n"
        'name = "digital_brain"\n'
        "port = 5442\n"
        "\n"
        "[redis]\n"
        'host = "127.0.0.1"\n'
    )

    def setUp(self):
        self.module = load_script("init_local")
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name) / "project"
        self.config = Path(self.directory.name) / "local.toml"

    def read(self, path):
        import tomllib

        return tomllib.loads(path.read_text(encoding="utf-8"))

    def test_absent_keys_are_switched_on_above_the_first_table(self):
        self.config.write_text(self.SERVICES, encoding="utf-8")
        added = self.module.switch_on(self.config, self.root)
        current = self.read(self.config)
        for key in (
            "claude_use_host_login",
            "code_factory_local_write",
            "code_factory_local_tests",
            "code_graph_local_roots",
            "managed_secret_directory",
            "ocr",
        ):
            self.assertIn(key, added)
            self.assertIn(key, current, key)
        self.assertTrue(current["claude_use_host_login"])
        # Top-level keys, not swallowed by the tables after them.
        self.assertEqual(set(current["redis"]), {"host"})
        self.assertEqual(set(current["originals"]), {"store", "bucket"})

    def test_a_key_written_down_stays_as_written(self):
        self.config.write_text(self.SERVICES, encoding="utf-8")
        added = self.module.switch_on(self.config, self.root)
        self.assertNotIn("allow_demo_reset", added)
        self.assertFalse(self.read(self.config)["allow_demo_reset"])
        before = self.config.read_text(encoding="utf-8")
        self.assertEqual(self.module.switch_on(self.config, self.root), [])
        self.assertEqual(self.config.read_text(encoding="utf-8"), before)

    def test_code_graph_never_reads_a_drive_root(self):
        drive = Path(Path.cwd().anchor)
        self.assertEqual(self.module.local_roots(drive / "app"), [(drive / "app").as_posix()])
        self.assertEqual(
            self.module.local_roots(drive / "work" / "app"), [(drive / "work").as_posix()]
        )

    def test_the_file_without_docker_drops_only_the_services(self):
        self.config.write_text(self.SERVICES, encoding="utf-8")
        target = self.module.without_services(self.config)
        current = self.read(target)
        self.assertNotIn("database", current)
        self.assertNotIn("redis", current)
        self.assertNotIn("clamd", current)
        self.assertEqual(current["originals"]["bucket"], "b")
        self.assertFalse(current["allow_demo_reset"])
        # local.toml itself is untouched: Docker is used again when it is back.
        self.assertIn("database", self.read(self.config))

    def test_no_file_when_local_toml_names_no_service(self):
        stale = self.config.with_name("local.nodocker.toml")
        stale.write_text("left from before", encoding="utf-8")
        self.config.write_text('mode = "development"\nsecret_directory = "C:/s"\n',
                               encoding="utf-8")
        self.assertIsNone(self.module.without_services(self.config))
        self.assertFalse(stale.exists())

    def test_development_turns_every_agent_on_and_production_leaves_them_off(self):
        written = {key: value for key, value, _ in self.module.development(self.root)}
        agents = ACCEPTED_IN_PRODUCTION - {"ocr"}
        self.assertEqual({key: written.get(key) for key in agents}, dict.fromkeys(agents, "true"))
        settings_source = (ROOT / "digitalbrain" / "settings.py").read_text(encoding="utf-8")
        for key in agents:
            # A configuration that does not mention it - production's - reads it as off.
            self.assertIn(f'CONFIG.get("{key}", False)', settings_source)

    def test_the_suite_reads_the_agents_as_off_whatever_the_machine_says(self):
        from types import SimpleNamespace

        from digitalbrain.test_runner import hermetic

        developer = SimpleNamespace(
            CONFIG={}, CODE_FACTORY_AGENT_TOOLS=True, SERVICEOPS_TRIAGE_AGENT_TOOLS=True,
            CODE_REVIEW_AGENT_TOOLS=True, CODE_DOCS_AGENT_TOOLS=True,
            DOCUMENT_REVIEW_AGENT_TOOLS=True, CLAUDE_MESSAGES_AGENTS=True,
            GAP_ANALYSIS_AGENT_TOOLS=True,
            CLAUDE_PROMPT_CACHING=True,
        )
        hermetic(developer)
        self.assertEqual(
            (
                developer.CODE_FACTORY_AGENT_TOOLS,
                developer.SERVICEOPS_TRIAGE_AGENT_TOOLS,
                developer.CODE_REVIEW_AGENT_TOOLS,
                developer.CODE_DOCS_AGENT_TOOLS,
                developer.DOCUMENT_REVIEW_AGENT_TOOLS,
                developer.CLAUDE_MESSAGES_AGENTS,
                developer.CLAUDE_PROMPT_CACHING,
                developer.GAP_ANALYSIS_AGENT_TOOLS,
            ),
            (False, False, False, False, False, False, False, False),
        )

    def test_production_still_refuses_what_development_switches_on(self):
        import os
        from unittest import mock

        from django.core.exceptions import ImproperlyConfigured

        from digitalbrain.configuration import load_config

        for key, value, _ in self.module.development(self.root):
            if value != "true":
                continue
            if key in ACCEPTED_IN_PRODUCTION:
                continue
            self.config.write_text(
                f'mode = "production"\nsecret_directory = "C:/s"\n{key} = true\n',
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"DIGITAL_BRAIN_CONFIG": str(self.config)}):
                with self.assertRaisesMessage(ImproperlyConfigured, key):
                    load_config()


#: What development switches on that production accepts too: OCR, and the
#: agents' tools, which spend through the same budget and receipts and are left
#: off there until their paid comparison clears the bar. A personal workspace is
#: offered only to a platform administrator, who may make an application anyway.
ACCEPTED_IN_PRODUCTION = {
    "ocr",
    "personal_workspaces",
    "code_factory_agent_tools",
    "code_factory_revise",
    "serviceops_triage_agent_tools",
    "code_review_agent_tools",
    "code_docs_agent_tools",
    "document_review_agent_tools",
    "gap_analysis_agent_tools",
    "claude_messages_agents",
    "claude_prompt_caching",
}


class LocalModeTests(TestCase):
    """`start-all.cmd -Mode`: init_local.set_mode over a development configuration."""

    OWN = (
        'mode = "development"\n'
        'hosts = ["localhost"]\n'
        'secret_directory = "C:/s"\n'
        "# mine: never on here\n"
        "code_factory_local_tests = false\n"
        'code_graph_local_roots = ["C:/code", "D:/other"]\n'
        'connector_secret_directory = "C:/shared/connectors"\n'
        'clamd = "127.0.0.1:3310"\n'
        "\n"
        "# The development PostgreSQL.\n"
        "[database]\n"
        'name = "digital_brain"\n'
        'user = "digital_brain_app"\n'
        'runtime_user = "digital_brain_runtime"\n'
    )

    def setUp(self):
        self.module = load_script("init_local")
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name) / "project"
        self.config = Path(self.directory.name) / "local.toml"

    def prepare(self, text):
        """As a start leaves it: whatever it does not mention is switched on."""
        self.config.write_text(text, encoding="utf-8")
        self.module.switch_on(self.config, self.root)
        return self.config.read_text(encoding="utf-8")

    def switch(self, mode):
        return self.module.set_mode(self.config, mode, self.root)

    def read(self, path=None):
        import tomllib

        return tomllib.loads((path or self.config).read_text(encoding="utf-8"))

    def test_enterprise_leaves_nothing_of_the_demonstration_on(self):
        for text in (self.OWN, 'mode = "development"\nsecret_directory = "C:/s"\n'):
            with self.subTest(text=text[:60]):
                self.prepare(text)
                self.switch("enterprise")
                current = self.read()
                for key, off in self.module.ENTERPRISE.items():
                    if off is None:
                        self.assertNotIn(key, current)
                    else:
                        self.assertFalse(current[key], key)
                        self.assertIn(key, current)
                self.assertEqual(
                    current["permissions"], {"recheck_hours": 12, "expires_hours": 24}
                )
                # Whose account pays is not a safeguard, so it is not switched.
                self.assertTrue(current["claude_use_host_login"])
                self.assertEqual(current["mode"], "development")

    def test_it_is_what_a_deployments_enterprise_mode_leaves_off(self):
        # Every demonstration line the entrypoint writes is one this switches, so the
        # two meanings of "enterprise" cannot drift apart.
        import re

        script = (ROOT / "deploy/entrypoint.sh").read_text(encoding="utf-8")
        start = script.index('if [ "$DEMONSTRATION" = "1" ]; then\n            echo')
        block = script[start : script.index("\n        fi\n", start)]
        written = set(re.findall(r"echo '(\w+) = ", block)) - {"demonstration"}
        self.assertEqual(written | {"allow_self_approval"}, set(self.module.ENTERPRISE))
        hours = dict(line.split(" = ") for line in self.module.HOURS if " = " in line)
        self.assertIn(f"DEFAULT_RECHECK_HOURS={hours['recheck_hours']}", script)
        self.assertIn(f"DEFAULT_EXPIRES_HOURS={hours['expires_hours']}", script)

    def test_demo_brings_back_exactly_what_was_there(self):
        before = self.prepare(self.OWN)
        self.switch("enterprise")
        once = self.config.read_text(encoding="utf-8")
        self.assertEqual(self.switch("enterprise"), {})
        self.assertEqual(self.config.read_text(encoding="utf-8"), once)
        # An ordinary start in between adds nothing back.
        self.assertEqual(self.module.switch_on(self.config, self.root), [])
        self.switch("demo")
        after = self.read()
        self.assertFalse(after["code_factory_local_tests"])  # It was off before.
        self.assertEqual(after["code_graph_local_roots"], ["C:/code", "D:/other"])
        self.assertEqual(after["connector_secret_directory"], "C:/shared/connectors")
        self.assertNotIn("permissions", after)
        # The one line more is the default that was never written down.
        left = self.config.read_text(encoding="utf-8").splitlines()
        left.remove("allow_self_approval = true")
        self.assertEqual(left, before.splitlines())
        self.assertEqual(self.switch("demo"), {})

    def test_a_change_made_by_hand_in_enterprise_does_not_stop_the_way_back(self):
        self.prepare(self.OWN)
        self.switch("enterprise")
        text = self.config.read_text(encoding="utf-8")
        text = text.replace("allow_self_approval = false", "allow_self_approval = true")
        text = text.replace("expires_hours = 24", "expires_hours = 48")
        text += "\n# Uploads.\n[originals]\nstore = \"disk\"\n"
        self.config.write_text(text, encoding="utf-8")
        self.switch("demo")
        after = self.read()
        self.assertTrue(after["allow_self_approval"])
        self.assertNotIn("permissions", after)
        self.assertEqual(after["originals"], {"store": "disk"})
        self.assertIn("# Uploads.", self.config.read_text(encoding="utf-8"))

    def test_demo_never_switches_on_what_was_turned_off_by_hand_and_says_so(self):
        import contextlib
        import io

        self.prepare(self.OWN)
        changed = self.switch("demo")
        self.assertEqual(changed, {})
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            self.module.say_mode("demo", changed, self.read())
        self.assertIn("by hand: code_factory_local_tests.", said.getvalue())

    def test_a_permission_delay_of_ones_own_is_left_alone(self):
        self.prepare(self.OWN + "\n[permissions]\nrecheck_hours = 4\nexpires_hours = 8\n")
        own = {"recheck_hours": 4, "expires_hours": 8}
        for mode in ("enterprise", "demo"):
            self.switch(mode)
            self.assertEqual(self.read()["permissions"], own, mode)

    def test_a_file_it_cannot_rewrite_is_left_as_it_was(self):
        text = self.OWN.replace('["C:/code", "D:/other"]', '[\n  "C:/code",\n]')
        before = self.prepare(text)
        with self.assertRaises(ValueError):
            self.switch("enterprise")
        self.assertEqual(self.config.read_text(encoding="utf-8"), before)

    def test_what_the_server_reads_carries_the_mode(self):
        self.prepare(self.OWN)
        self.switch("enterprise")
        for path in (self.module.without_services(self.config),
                     self.module.runtime_config(self.config)):
            current = self.read(path)
            self.assertFalse(current["allow_demo_reset"], path.name)
            self.assertFalse(current["allow_self_approval"], path.name)
            self.assertEqual(current["permissions"]["expires_hours"], 24, path.name)

    def test_the_loader_accepts_both(self):
        import os
        from unittest import mock

        from digitalbrain.configuration import load_config

        # A folder absolute where this runs: "C:/code" is a relative path on Linux.
        folder = Path(self.directory.name).as_posix()
        self.prepare(self.OWN.replace('"C:/code", "D:/other"', f'"{folder}"'))
        for mode, allowed in (("enterprise", False), ("demo", True)):
            self.switch(mode)
            target = self.module.without_services(self.config)
            with mock.patch.dict(os.environ, {"DIGITAL_BRAIN_CONFIG": str(target)}):
                self.assertIs(load_config()["allow_demo_reset"], allowed)

    def test_a_misspelt_mode_changes_nothing(self):
        import contextlib
        import io

        for arguments in (["--mode", "enterprize"], ["--mode"]):
            said = io.StringIO()
            with contextlib.redirect_stderr(said):
                self.assertEqual(self.module.main(arguments), 2)
            self.assertIn("Nothing was changed", said.getvalue())


class HostLoginFlagTests(TestCase):
    """scripts/ai_setup.py editing config/local.toml in place."""

    def setUp(self):
        self.module = load_script("ai_setup")
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.config = Path(self.directory.name) / "local.toml"
        self.original = self.module.CONFIG
        self.module.CONFIG = self.config
        self.addCleanup(setattr, self.module, "CONFIG", self.original)

    def test_the_flag_is_added_when_absent(self):
        self.config.write_text('mode = "development"\nhosts = ["localhost"]\n', encoding="utf-8")
        self.module.set_host_login(True)
        self.assertIn("claude_use_host_login = true", self.config.read_text(encoding="utf-8"))

    def test_the_flag_is_replaced_not_duplicated(self):
        self.config.write_text(
            'mode = "development"\nhosts = ["x"]\nclaude_use_host_login = true\n', encoding="utf-8"
        )
        self.module.set_host_login(False)
        body = self.config.read_text(encoding="utf-8")
        self.assertEqual(body.count("claude_use_host_login"), 1)
        self.assertIn("claude_use_host_login = false", body)
        self.assertIn('hosts = ["x"]', body)

    def test_the_flag_is_added_above_the_tables(self):
        self.config.write_text(
            'mode = "development"\n\n# The development PostgreSQL.\n[database]\nport = 5442\n',
            encoding="utf-8",
        )
        self.module.set_host_login(True)
        import tomllib

        current = tomllib.loads(self.config.read_text(encoding="utf-8"))
        self.assertTrue(current["claude_use_host_login"])
        self.assertEqual(current["database"], {"port": 5442})

    def test_every_other_key_survives_the_rewrite(self):
        self.config.write_text(
            'mode = "development"\n'
            'hosts = ["localhost", "127.0.0.1"]\n'
            'secret_directory = "C:/keep/me"\n'
            'fetch_allow_hosts = ["internal.example"]\n',
            encoding="utf-8",
        )
        self.module.set_host_login(True)
        body = self.config.read_text(encoding="utf-8")
        for kept in ('secret_directory = "C:/keep/me"', 'fetch_allow_hosts = ["internal.example"]'):
            self.assertIn(kept, body)


class CredentialSeedingTests(TestCase):
    """An application created after setup should be able to answer immediately."""

    def setUp(self):
        self.secrets = tempfile.TemporaryDirectory()
        self.addCleanup(self.secrets.cleanup)
        self.admin = User.objects.create_user("orgadmin")
        self.owner = User.objects.create_user("appowner")
        self.org = Organization.objects.create(name="Seeding")
        OrganizationMember.objects.create(organization=self.org, user=self.admin, is_admin=True)
        OrganizationMember.objects.create(organization=self.org, user=self.owner)
        portfolio = Portfolio.objects.create(name="Portfolio", organization=self.org)
        self.product = Product.objects.create(name="Product", portfolio=portfolio)

    def write_default(self, provider, value):
        path = Path(self.secrets.name) / DEFAULT_CREDENTIAL_NAMES[provider]
        path.write_text(value, encoding="utf-8")
        return path

    def make_application(self):
        return Application.objects.create(name="Seeded", product=self.product)

    def test_nothing_is_seeded_when_setup_supplied_nothing(self):
        with override_settings(SECRET_DIRECTORY=self.secrets.name, CLAUDE_USE_HOST_LOGIN=False):
            app = self.make_application()
            self.assertIsNone(seed_application_ai(self.admin, app))
            self.assertFalse(AIConfiguration.objects.filter(application=app).exists())

    def test_the_default_credential_is_copied_to_a_per_application_file(self):
        self.write_default("claude", "sk-ant-api-EXAMPLE")
        with override_settings(SECRET_DIRECTORY=self.secrets.name, CLAUDE_USE_HOST_LOGIN=False):
            app = self.make_application()
            self.assertEqual(seed_application_ai(self.admin, app), "claude")
            mounted = Path(self.secrets.name) / f"claude_{app.pk}"
            self.assertTrue(mounted.is_file())
            self.assertEqual(mounted.read_text(encoding="utf-8"), "sk-ant-api-EXAMPLE")

    def test_a_credential_mounted_on_purpose_is_never_overwritten(self):
        self.write_default("claude", "sk-ant-api-DEFAULT")
        with override_settings(SECRET_DIRECTORY=self.secrets.name, CLAUDE_USE_HOST_LOGIN=False):
            app = self.make_application()
            mounted = Path(self.secrets.name) / f"claude_{app.pk}"
            mounted.write_text("sk-ant-api-DELIBERATE", encoding="utf-8")
            seed_application_ai(self.admin, app)
            self.assertEqual(mounted.read_text(encoding="utf-8"), "sk-ant-api-DELIBERATE")

    def test_every_purpose_is_configured_and_graph_generation_stays_off(self):
        self.write_default("claude", "sk-ant-api-EXAMPLE")
        with override_settings(SECRET_DIRECTORY=self.secrets.name, CLAUDE_USE_HOST_LOGIN=False):
            app = self.make_application()
            seed_application_ai(self.admin, app)
        rows = {row.purpose: row for row in AIConfiguration.objects.filter(application=app)}
        self.assertEqual(set(rows), {purpose for purpose, _ in AI_PURPOSES})
        # Search embeddings are OpenAI's whatever setup chose, and off with no
        # OpenAI credential to call them with.
        embeddings = rows.pop("embeddings")
        self.assertEqual((embeddings.provider, embeddings.enabled), ("openai", False))
        # Chat searching and content moderation alone start off, on the
        # provider's small model: routing changes which model reads the
        # evidence, and moderation is a paid call before every question, so an
        # owner chooses each.
        self.assertEqual(SEEDED_DISABLED, {"chat_search", "moderation"})
        for small in ("chat_search", "moderation"):
            search = rows.pop(small)
            self.assertEqual((search.provider, search.model, search.enabled),
                             ("claude", ROUTING_MODELS["claude"], False))
            self.assertEqual(search.input_rate, Decimal("0.10"))
        for purpose, row in rows.items():
            self.assertEqual(row.provider, "claude")
            self.assertEqual(row.model, DEFAULT_MODELS["claude"])
            self.assertEqual(row.enabled, purpose not in SEEDED_DISABLED)
        # Enabled only makes enrichment available; a paid run is still requested.
        self.assertTrue(rows["graph_generation"].enabled)

    def test_an_openai_template_switches_embeddings_on_and_is_copied_not_read(self):
        self.write_default("claude", "sk-ant-api-EXAMPLE")
        self.write_default("openai", "sk-openai-EXAMPLE")
        with override_settings(SECRET_DIRECTORY=self.secrets.name, CLAUDE_USE_HOST_LOGIN=False):
            app = self.make_application()
            seed_application_ai(self.admin, app)
            copied = Path(self.secrets.name) / f"openai_{app.pk}"
            self.assertEqual(copied.read_text(encoding="utf-8"), "sk-openai-EXAMPLE")
        rows = {row.purpose: row for row in AIConfiguration.objects.filter(application=app)}
        self.assertTrue(rows["embeddings"].enabled)
        self.assertTrue(
            all(row.enabled for row in rows.values() if row.purpose not in SEEDED_DISABLED)
        )

    def test_host_login_alone_seeds_a_configuration_with_no_file(self):
        with override_settings(SECRET_DIRECTORY=self.secrets.name, CLAUDE_USE_HOST_LOGIN=True):
            app = self.make_application()
            self.assertEqual(seed_application_ai(self.admin, app), "claude")
            self.assertFalse((Path(self.secrets.name) / f"claude_{app.pk}").exists())
        self.assertTrue(AIConfiguration.objects.filter(application=app, purpose="chat").exists())

    def test_seeding_is_idempotent(self):
        self.write_default("openai", "sk-EXAMPLE")
        with override_settings(SECRET_DIRECTORY=self.secrets.name, CLAUDE_USE_HOST_LOGIN=False):
            app = self.make_application()
            seed_application_ai(self.admin, app)
            seed_application_ai(self.admin, app)
        self.assertEqual(AIConfiguration.objects.filter(application=app).count(), len(AI_PURPOSES))

    def test_configured_providers_reports_only_what_setup_mounted(self):
        with override_settings(SECRET_DIRECTORY=self.secrets.name):
            self.assertEqual(configured_providers(), [])
            self.write_default("openai", "sk-EXAMPLE")
            self.assertEqual(configured_providers(), ["openai"])

    @override_settings(
        STORAGES={
            "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}
        },
        PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    )
    def test_creating_an_application_through_the_view_seeds_it(self):
        self.write_default("claude", "sk-ant-api-EXAMPLE")
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        with override_settings(SECRET_DIRECTORY=self.secrets.name, CLAUDE_USE_HOST_LOGIN=False):
            response = self.client.post(
                reverse("application-new", args=[self.product.pk]),
                {"name": "Through the view", "owner": self.owner.pk},
            )
        self.assertEqual(response.status_code, 302)
        app = Application.objects.get(name="Through the view")
        self.assertTrue(ApplicationGrant.objects.filter(application=app, role="owner").exists())
        self.assertTrue(
            AIConfiguration.objects.filter(application=app, purpose="chat", enabled=True).exists()
        )
        self.assertTrue((Path(self.secrets.name) / f"claude_{app.pk}").is_file())
