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
        for opening in ("exit (Show-Ready ([int]$state.Port))", "exit (Show-Ready $Port)"):
            before = body[:body.index(opening)]
            wait = before.rindex("if (-not (Wait-Ready")
            self.assertIn("throw", before[wait:])
        self.assertEqual(text.count("Open-Browser"), 1)
