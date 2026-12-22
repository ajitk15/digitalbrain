"""What `start-all.cmd` says and opens, without starting the platform (P01).

The launcher's own functions (`scripts/runtime-common.ps1`) are run in Windows
PowerShell against a stand-in server and a stand-in browser that writes down what
it was asked to open. The whole start, in a folder of its own, is
`revalidation/tools/launcher_drill.py`.
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2]
COMMON = ROOT / "scripts" / "runtime-common.ps1"


def serving(status):
    """A server on a free port whose /health/ready says `status`."""

    class Health(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - the name http.server calls
            body = json.dumps({"status": status}).encode()
            self.send_response(200 if status == "ready" else 503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Health)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@skipUnless(sys.platform == "win32" and shutil.which("powershell"), "Windows PowerShell only.")
class LauncherTests(SimpleTestCase):
    def run_in_powershell(self, script, **environ):
        done = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
             f". '{COMMON}'; {script}"],
            capture_output=True, text=True, timeout=120,
            env={**os.environ, "DIGITAL_BRAIN_OPEN_WITH": "", **environ},
        )
        return done.stdout, done.stderr

    def test_ready_is_what_the_site_says_and_nothing_less(self):
        for status, expected in (("ready", "True"), ("starting", "False")):
            with self.subTest(status=status):
                server = serving(status)
                self.addCleanup(server.server_close)
                self.addCleanup(server.shutdown)
                said, _ = self.run_in_powershell(
                    f"Wait-Ready -Port {server.server_port} -Seconds 2"
                )
                self.assertEqual(said.strip(), expected)

    def test_a_redirected_start_opens_no_browser(self):
        said, _ = self.run_in_powershell("Test-BrowserWanted")
        self.assertEqual(said.strip(), "False")

    def test_the_address_is_opened_once_by_the_program_named(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        opened = folder / "opened.txt"
        browser = folder / "browser.cmd"
        browser.write_text(f'@echo %1>>"{opened}"\n', encoding="ascii")
        said, _ = self.run_in_powershell(
            "Test-BrowserWanted; Open-Browser 'http://127.0.0.1:8000'; Start-Sleep -Seconds 2",
            DIGITAL_BRAIN_OPEN_WITH=str(browser),
        )
        self.assertEqual(said.split(), ["True", "True"])
        self.assertEqual(opened.read_text().split(), ["http://127.0.0.1:8000"])

    def test_a_browser_that_will_not_open_leaves_the_address_to_copy(self):
        said, _ = self.run_in_powershell(
            "Open-Browser 'http://127.0.0.1:8000'",
            DIGITAL_BRAIN_OPEN_WITH=r"C:\no\such\browser.exe",
        )
        self.assertIn("Digital Brain is running.", said)
        # On a line of its own, so it can be selected whole.
        self.assertIn("http://127.0.0.1:8000", [line.strip() for line in said.splitlines()])
        self.assertTrue(said.strip().endswith("False"))

    def test_a_taken_port_names_who_has_it_and_the_command_to_use(self):
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen()
            port = taken.getsockname()[1]
            said, _ = self.run_in_powershell(f"Get-PortProblem {port}")
            said = " ".join(said.split())
            self.assertIn(f"Port {port} is already in use by python", said)
            self.assertIn("Nothing was started", said)
            self.assertRegex(said, r"start-all\.cmd -Port \d+")
            # Still there: it is another program's, and is never stopped.
            with socket.create_connection(("127.0.0.1", port), timeout=2):
                pass

    def test_the_browser_is_opened_only_after_the_site_is_ready(self):
        """Each opening in the launcher comes after a wait whose failure stops it."""
        text = (ROOT / "start-all.ps1").read_text(encoding="utf-8")
        body = text[text.index("$localConfig = $null"):]
        for opening in ("exit (Show-Ready ([int]$state.Port))", "exit (Show-Ready $Port -Asked)"):
            before = body[:body.index(opening)]
            wait = before.rindex("if (-not (Wait-Ready")
            self.assertIn("throw", before[wait:])
        self.assertEqual(text.count("Open-Browser"), 1)


#: Stand-ins for what a start runs, each writing down that it ran. `state/` holds what
#: the real ones would find or make: an owner's account, a demonstration that fails.
STAND_INS = {
    "scripts/environment.ps1": "function Initialize-Environment { param([bool]$AllowInstall) }\n",
    "scripts/serve.py": """
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"status": "ready"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args):
        pass
HTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--port") + 1])), Health).serve_forever()
""",
    "scripts/admin_status.py": """
from pathlib import Path
print("present" if Path("state/owner").exists() else "missing")
""",
    "scripts/rebuild_demo.py": """
import sys
from pathlib import Path
Path("state/ran").open("a").write("demo\\n")
if Path("state/demo-fails").exists():
    sys.exit(1)
Path("state/owner").touch()
""",
    "scripts/ai_setup.py": """
from pathlib import Path
Path("state/ran").open("a").write("ai\\n")
""",
    "scripts/init_local.py": "",
    "scripts/assert_development.py": "",
    "manage.py": "",
}


@skipUnless(sys.platform == "win32" and shutil.which("powershell"), "Windows PowerShell only.")
class WholeStartTests(SimpleTestCase):
    """The real start-all.ps1 and stop-all.ps1, over stand-ins for what they run."""

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        for name in ("start-all.ps1", "stop-all.ps1", "scripts/runtime-common.ps1"):
            (self.folder / name).parent.mkdir(exist_ok=True)
            shutil.copy(ROOT / name, self.folder / name)
        for name, text in STAND_INS.items():
            (self.folder / name).write_text(text, encoding="utf-8")
        self.state = self.folder / "state"
        self.state.mkdir()
        subprocess.run(
            [sys.executable, "-m", "venv", "--without-pip", str(self.folder / ".venv")],
            check=True, timeout=60,
        )
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        self.opened = self.folder / "opened.txt"
        self.browser = self.folder / "browser.cmd"
        self.browser.write_text(f'@echo %1>>"{self.opened}"\n', encoding="ascii")
        self.addCleanup(self.run_script, "stop-all.ps1")

    def run_script(self, name, *arguments):
        # Into a file: the server it starts would hold a pipe open after it ended.
        said = self.folder / "said.txt"
        with said.open("w") as out:
            done = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                 str(self.folder / name), *arguments],
                stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=120,
                env={
                    **{k: v for k, v in os.environ.items() if k != "DIGITAL_BRAIN_CONFIG"},
                    "DIGITAL_BRAIN_OPEN_WITH": str(self.browser),
                },
            )
        return done.returncode, said.read_text(errors="replace")

    def start(self, *arguments):
        return self.run_script(
            "start-all.ps1", "-NoDocker", "-Port", str(self.port), *arguments
        )

    def ran(self):
        path = self.state / "ran"
        return path.read_text().split() if path.exists() else []

    def instance(self):
        text = (self.folder / ".runtime/services.json").read_text(encoding="utf-8-sig")
        return json.loads(text)["Instance"]

    def test_a_demonstration_that_made_no_account_opens_nothing(self):
        (self.state / "demo-fails").touch()
        code, said = self.start("-Demo")
        self.assertIn("The demo did not finish", said)
        self.assertIn("Nobody can sign in yet", said)
        self.assertEqual(code, 3, said)
        self.assertFalse(self.opened.exists())

    def test_a_demonstration_that_made_one_is_opened(self):
        code, said = self.start("-Demo")
        self.assertEqual((code, self.ran()), (0, ["demo"]), said)
        self.assertNotIn("Nobody can sign in yet", said)

    def test_what_is_asked_of_a_running_site_is_done(self):
        """Each was dropped without a word when the site was already up."""
        (self.state / "owner").touch()
        code, said = self.start()
        self.assertEqual(code, 0, said)
        first = self.instance()
        self.assertIn("already running", self.start()[1])
        self.assertEqual((self.instance(), self.ran()), (first, []))
        for switch, done in (("-ConfigureAI", "ai"), ("-Demo", "demo")):
            before = self.instance()
            code, said = self.run_script("start-all.ps1", "-NoDocker", switch)
            self.assertEqual(code, 0, said)
            self.assertIn("Restarting Digital Brain", said)
            self.assertEqual(self.ran()[-1], done)
            # Started again where it was, so its address did not move.
            self.assertNotEqual(self.instance(), before)
            self.assertIn(f"http://127.0.0.1:{self.port}", said)

    def test_the_window_that_asks_to_try_again_does_not_hold_the_lock(self):
        """It says to run stop-all.cmd, which was refused for as long as it waited."""
        with (self.folder / "scripts/environment.ps1").open("a") as script:
            script.write(
                "function Initialize-Environment { throw 'Run stop-all.cmd.' }\n"
                "function Show-Failure { param([string]$Reason)\n"
                "  Write-Host \"asked: $Reason\"\n"
                "  & powershell -NoProfile -ExecutionPolicy Bypass"
                " -File (Join-Path $ProjectRoot 'stop-all.ps1') | Out-Host\n"
                "  return 5 }\n"
            )
        code, said = self.start()
        self.assertEqual(code, 5, said)
        self.assertIn("asked: Run stop-all.cmd.", said)
        self.assertNotIn("Another start/stop operation is in progress", said)
        self.assertIn("No project-managed services are running", said)
