"""One variable makes a deployment a demonstration or an enterprise one.

`DIGITAL_BRAIN_MODE` chooses the defaults the entrypoint renders. These tests run
the entrypoint's own lines, with the values the compose files pass, and hand what
it wrote to the application's own loader - reading the script as text would miss
the mistake that matters, a deployment that says enterprise and is a demonstration.
"""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from digitalbrain.configuration import load_config
from platform_core.models import User

ROOT = Path(__file__).resolve().parents[2]
#: Every service that renders a configuration, and the file that defines it.
SERVICES = {
    "app": "docker-compose.yaml",
    "migrate": "docker-compose.scale.yaml",
    "worker": "docker-compose.scale.yaml",
    "sandbox": "docker-compose.scale.yaml",
}
POWERS = ("demonstration", "allow_demo_reset", "code_factory_local_write",
          "code_factory_local_tests", "code_factory_agent_tools", "connector_secret_directory")


def shell():
    """A POSIX shell, or None. On Windows, Git's: `bash` on PATH may be WSL's."""
    if os.name != "nt":
        return shutil.which("sh")
    git = shutil.which("git")
    for folder in Path(git).resolve().parents if git else ():
        if (folder / "bin" / "sh.exe").is_file():
            return str(folder / "bin" / "sh.exe")
    return None


def block(service):
    text = (ROOT / SERVICES[service]).read_text(encoding="utf-8")
    return re.search(rf"^  {service}:\n((?:    .*\n|\s*\n)+)", text, re.M)[1]


def substituted(value, given):
    """Compose's ${NAME:-default} and ${NAME-default}, which is all these files use."""

    def one(match):
        name, operator, default = match.groups()
        held = given.get(name)
        return default if held is None or (operator == ":-" and not held) else held

    return re.sub(r"\$\{(\w+)(:?-)([^}]*)\}", one, value.strip().strip('"'))


def environment(service, given):
    """What compose would hand the service's container, with `given` set beside it."""
    found = re.search(r"^    environment:\n((?:      .*\n|\s*\n)+)", block(service), re.M)
    return {
        name: substituted(value, given)
        for name, value in re.findall(r"^      ([A-Z_]+): (.*)$", found[1], re.M)
    }


class RenderedModeTests(SimpleTestCase):
    def setUp(self):
        self.shell = shell()
        if self.shell is None:
            self.skipTest("no POSIX shell here to run the entrypoint with")
        work = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)

    def start(self, values, mounted=None):
        """Run the entrypoint as far as the configuration it writes."""
        script = (ROOT / "deploy/entrypoint.sh").read_text(encoding="utf-8")
        script = script[: script.index('export DIGITAL_BRAIN_CONFIG="$CONFIG"')]
        for old, new in (
            ("/app/.runtime", "runtime"),
            ("/etc/digitalbrain/production.toml", "mounted.toml"),
            ("python scripts/init_vps_demo.py", "true"),
        ):
            self.assertIn(old, script)
            script = script.replace(old, new)
        (self.work / "entrypoint.sh").write_text(script, encoding="utf-8", newline="\n")
        if mounted is not None:
            (self.work / "mounted.toml").write_text(mounted, encoding="utf-8")
        kept = {name: os.environ[name] for name in ("PATH", "SYSTEMROOT") if name in os.environ}
        if os.name == "nt":
            tools = Path(self.shell).parent.parent / "usr" / "bin"
            kept["PATH"] = f"{tools}{os.pathsep}{kept.get('PATH', '')}"
        return subprocess.run(
            [self.shell, "entrypoint.sh"], cwd=self.work, env={**kept, **values},
            capture_output=True, text=True, timeout=60,
        )

    def loaded(self, values):
        """The configuration as the application reads it, loader's refusals included."""
        done = self.start(values)
        self.assertEqual(done.returncode, 0, done.stderr)
        path = self.work / "runtime" / "production.toml"
        if os.name == "nt":
            # The loader asks for absolute paths, and "/run/secrets" is none here.
            text = re.sub(r'"/(var|run|usr)/', r'"C:/\1/', path.read_text(encoding="utf-8"))
            path.write_text(text, encoding="utf-8")
        with patch.dict(os.environ, {"DIGITAL_BRAIN_CONFIG": str(path)}):
            return load_config()

    def test_a_deployment_that_says_nothing_is_the_demo_it_was(self):
        for service in SERVICES:
            with self.subTest(service=service):
                config = self.loaded(environment(service, {}))
                self.assertEqual(config["mode"], "production")
                for name in POWERS:
                    self.assertTrue(config.get(name), name)
                self.assertIs(config["allow_self_approval"], True)
                self.assertNotIn("permissions", config)
                self.assertEqual(config["hosts"], ["ajitconnect.in", "www.ajitconnect.in"])
                self.assertEqual(config["originals"]["bucket"], "digital-brain-originals-prod")

    def test_enterprise_switches_every_service_and_leaves_no_demo_power_on(self):
        for service in SERVICES:
            with self.subTest(service=service):
                config = self.loaded(environment(service, {"DIGITAL_BRAIN_MODE": "enterprise"}))
                self.assertEqual(config["mode"], "production")
                for name in POWERS:
                    self.assertFalse(config.get(name), name)
                self.assertNotIn("code_graph_local_roots", config)
                self.assertIs(config["allow_self_approval"], False)
                self.assertEqual(config["permissions"], {"recheck_hours": 12, "expires_hours": 24})

    def test_each_setting_can_still_be_decided_on_its_own(self):
        given = {
            "DIGITAL_BRAIN_MODE": "enterprise",
            "DIGITAL_BRAIN_SELF_APPROVAL": "1",
            "DIGITAL_BRAIN_PERMISSION_RECHECK_HOURS": "4",
            "DIGITAL_BRAIN_PERMISSION_EXPIRES_HOURS": "8",
            "DIGITAL_BRAIN_HOSTS": "brain.example.com",
            "DIGITAL_BRAIN_ORIGINALS_BUCKET": "",
        }
        for service in SERVICES:
            with self.subTest(service=service):
                config = self.loaded(environment(service, given))
                self.assertFalse(config.get("demonstration"))
                self.assertIs(config["allow_self_approval"], True)
                self.assertEqual(config["permissions"], {"recheck_hours": 4, "expires_hours": 8})
                self.assertEqual(config["hosts"], ["brain.example.com"])
                self.assertNotIn("originals", config)
        demo = {"DIGITAL_BRAIN_MODE": "demo", "DIGITAL_BRAIN_SELF_APPROVAL": "0"}
        config = self.loaded(environment("app", demo))
        self.assertIs(config["demonstration"], True)
        self.assertIs(config["allow_self_approval"], False)

    def test_no_mode_at_all_keeps_the_defaults_from_before_it(self):
        config = self.loaded({})
        self.assertFalse(config.get("demonstration"))
        self.assertIs(config["allow_self_approval"], True)
        self.assertNotIn("permissions", config)
        self.assertIs(self.loaded({"DIGITAL_BRAIN_DEMONSTRATION": "1"})["demonstration"], True)

    def test_a_mode_that_cannot_be_meant_stops_the_container(self):
        for values, said in (
            ({"DIGITAL_BRAIN_MODE": "Enterprise"}, "must be demo or enterprise"),
            ({"DIGITAL_BRAIN_MODE": "enterprize"}, "must be demo or enterprise"),
            ({"DIGITAL_BRAIN_MODE": "enterprise", "DIGITAL_BRAIN_DEMONSTRATION": "1"},
             "contradict each other"),
            ({"DIGITAL_BRAIN_MODE": "enterprise", "DIGITAL_BRAIN_SELF_APPROVAL": "no"},
             "SELF_APPROVAL must be 0 or 1"),
        ):
            with self.subTest(values=values):
                done = self.start(values)
                self.assertNotEqual(done.returncode, 0)
                self.assertIn(said, done.stderr)
                self.assertFalse((self.work / "runtime" / "production.toml").exists())

    def test_a_mounted_demonstration_is_refused_in_enterprise_mode(self):
        mounted = 'mode = "production"\n  demonstration=true\n'
        done = self.start({"DIGITAL_BRAIN_MODE": "enterprise"}, mounted)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("says demonstration = true", done.stderr)
        self.assertEqual(self.start({"DIGITAL_BRAIN_MODE": "demo"}, mounted).returncode, 0)
        plain = 'mode = "production"\n# demonstration = true\n'
        self.assertEqual(self.start({"DIGITAL_BRAIN_MODE": "enterprise"}, plain).returncode, 0)


class DeploymentFileTests(SimpleTestCase):
    def test_every_service_builds_the_image_its_mode_names(self):
        stages = re.findall(
            r"^FROM \S+ AS ([\w-]+)$", (ROOT / "Dockerfile").read_text(encoding="utf-8"), re.M
        )
        for service in SERVICES:
            target = re.search(r"^      target: (.*)$", block(service), re.M)[1]
            self.assertEqual(substituted(target, {}), "demo", service)
            for mode in ("demo", "enterprise"):
                self.assertEqual(substituted(target, {"DIGITAL_BRAIN_MODE": mode}), mode, service)
                self.assertIn(mode, stages)
        # A build that names no stage gets the last one, which stays the demo.
        self.assertEqual(stages[-1], "demo")


class DeploymentPanelTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            "admin@example.com", password="synthetic-password-1", is_platform_admin=True
        )
        self.client.force_login(
            self.admin, backend="django.contrib.auth.backends.ModelBackend"
        )

    def test_an_administrator_reads_which_mode_is_on_and_cannot_change_it(self):
        url = reverse("platform-settings")
        with override_settings(
            PRODUCTION=True, DEMONSTRATION=False, ALLOW_SELF_APPROVAL=False, ALLOW_DEMO_RESET=False,
            PERMISSION_CHECKS={"recheck_hours": 12, "expires_hours": 24},
        ):
            page = self.client.get(url)
            self.assertContains(page, "<strong>Enterprise</strong>")
            self.assertContains(page, "Somebody other than its author.")
            self.assertContains(page, "believed for at most 24 hours")
            self.assertEqual(self.client.post(url, {"mode": "demo"}).status_code, 405)
        with override_settings(
            PRODUCTION=True, DEMONSTRATION=True, ALLOW_SELF_APPROVAL=True, ALLOW_DEMO_RESET=True
        ):
            page = self.client.get(url)
            self.assertContains(page, "<strong>Demo</strong>")
            self.assertContains(page, "its author included")
        with override_settings(PRODUCTION=False, ALLOW_DEMO_RESET=True):
            page = self.client.get(url)
            self.assertContains(page, "<strong>Development</strong>.")
            self.assertContains(page, "start-all.cmd -Mode enterprise")
        with override_settings(
            PRODUCTION=False, ALLOW_SELF_APPROVAL=False, ALLOW_DEMO_RESET=False,
            CODE_FACTORY_LOCAL_WRITE=False, CODE_FACTORY_LOCAL_TESTS=False,
        ):
            self.assertContains(
                self.client.get(url), "<strong>Development</strong>, with enterprise settings."
            )
