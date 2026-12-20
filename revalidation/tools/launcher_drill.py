"""Start, repeat, fail, stop and restart Digital Brain from a folder of its own (P01).

    .venv/Scripts/python.exe revalidation/tools/launcher_drill.py [--out result.json]

Copies this checkout's files (never anything git ignores: no settings, secret, database
or environment) into a new temporary folder, builds its environment from the packages
already on this machine, and runs `start-all.cmd` and `stop-all.cmd` there as a person
does. The browser is a stand-in that writes down each address it is given. Windows only.

It uses a free port, never 8000, touches nothing outside its folder, stops only what it
started and removes the folder at the end (`--keep` leaves it).
"""

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Drill:
    def __init__(self, folder):
        self.folder = folder
        self.opened_file = folder.parent / "opened.txt"
        self.browser = folder.parent / "browser.cmd"
        self.browser.write_text(f'@echo %1>>"{self.opened_file}"\n', encoding="ascii")
        self.port = free_port()
        self.steps = []

    def prepare(self):
        listed = subprocess.run(
            ["git", "ls-files", "-co", "--exclude-standard", "-z"],
            cwd=ROOT, capture_output=True, check=True,
        ).stdout.decode().split("\0")
        for name in filter(None, listed):
            source = ROOT / name
            if source.is_file():
                target = self.folder / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
        cache = ROOT / ".runtime" / "uv-cache"
        self.cache = self.folder / ".runtime" / "uv-cache"
        self.cache.parent.mkdir(exist_ok=True)
        if cache.is_dir():
            subprocess.run(["cmd", "/c", "mklink", "/J", str(self.cache), str(cache)],
                           check=True, capture_output=True)
        subprocess.run(
            ["uv", "--cache-dir", ".runtime/uv-cache", "sync", "--frozen", "--python", "3.12"],
            cwd=self.folder, check=True, capture_output=True,
        )

    def run(self, command, *arguments, opens=None):
        environ = {**os.environ, "DIGITAL_BRAIN_OPEN_WITH": str(opens or self.browser)}
        for name in ("DIGITAL_BRAIN_CONFIG", "VIRTUAL_ENV"):
            environ.pop(name, None)
        # To a file, not a pipe: the server inherits it, and a pipe would stay open.
        log = self.folder.parent / "said.txt"
        began = time.monotonic()
        with log.open("w", encoding="utf-8", errors="replace") as out:
            done = subprocess.run(
                ["cmd", "/c", str(self.folder / command), *arguments],
                cwd=self.folder, env=environ, stdin=subprocess.DEVNULL, stdout=out,
                stderr=subprocess.STDOUT, timeout=600,
            )
        said = " ".join(log.read_text(encoding="utf-8", errors="replace").split())
        return done.returncode, said, round(time.monotonic() - began, 1)

    def start(self, *arguments, port=None, **kwargs):
        return self.run("start-all.cmd", "-Port", str(port or self.port), *arguments, **kwargs)

    def stop(self):
        return self.run("stop-all.cmd")

    def opened(self):
        time.sleep(1)  # the stand-in is started, not waited for
        return self.opened_file.read_text().split() if self.opened_file.exists() else []

    def ready(self):
        try:
            with urlopen(f"http://127.0.0.1:{self.port}/health/ready", timeout=5) as page:
                return json.load(page)["status"] == "ready"
        except OSError:
            return False

    def manage(self, code):
        done = subprocess.run(
            [str(self.folder / ".venv/Scripts/python.exe"), "manage.py", "shell", "-c", code],
            cwd=self.folder, check=True, capture_output=True, text=True,
            env={k: v for k, v in os.environ.items() if k != "DIGITAL_BRAIN_CONFIG"},
        )
        return done.stdout.split()[-1:]

    def note(self, step, seconds, **checks):
        self.steps.append({"step": step, "seconds": seconds, "checks": checks,
                           "passed": all(checks.values())})
        print(("ok  " if all(checks.values()) else "FAIL"), step, f"({seconds} s)",
              [name for name, held in checks.items() if not held] or "", flush=True)

    def walk(self):
        address = f"http://127.0.0.1:{self.port}"
        code, said, took = self.start()
        self.note("a copy with nothing set up", took, exit_0=code == 0, ready=self.ready(),
                  says_nobody_can_sign_in="Nobody can sign in yet" in said,
                  names_the_command="start-all.cmd -Install" in said,
                  no_browser=self.opened() == [])
        self.manage("from platform_core.models import User;"
                    "User.objects.create_user('drill', is_platform_admin=True)")
        code, said, took = self.start()
        self.note("started again while running", took, exit_0=code == 0,
                  says_running="already running" in said, one_tab=self.opened() == [address])
        code, said, took = self.start("-NoBrowser")
        self.note("-NoBrowser", took, exit_0=code == 0, no_new_tab=self.opened() == [address])
        code, said, took = self.start(opens=r"C:\no\such\browser.exe")
        self.note("the browser will not open", took, exit_0=code == 0,
                  address_to_copy=f"Copy this address into a browser: {address}" in said,
                  still_ready=self.ready())
        code, said, took = self.stop()
        self.note("stopped", took, exit_0=code == 0, gone=not self.ready())
        code, said, took = self.start()
        self.note("started after a stop", took, exit_0=code == 0, ready=self.ready(),
                  one_more_tab=self.opened() == [address] * 2,
                  data_kept=self.manage(
                      "from platform_core.models import User;"
                      "print(User.objects.filter(username='drill').count())") == ["1"])
        self.stop()
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen()
            busy = taken.getsockname()[1]
            code, said, took = self.start(port=busy)
            with socket.create_connection(("127.0.0.1", busy), timeout=2):
                alive = True
        self.note("the port is taken", took, exit_1=code == 1, other_left_running=alive,
                  says_who=f"Port {busy} is already in use by python" in said,
                  says_what_to_run="start-all.cmd -Port" in said,
                  no_new_tab=len(self.opened()) == 2)
        serve = self.folder / "scripts" / "serve.py"
        whole = serve.read_bytes()
        serve.write_bytes(b"raise SystemExit('the drill broke this on purpose')\n")
        code, said, took = self.start()
        serve.write_bytes(whole)
        self.note("the server stops while starting", took, exit_1=code == 1,
                  plain="stopped while it was starting" in said, names_the_log="server-error.log"
                  in said, no_new_tab=len(self.opened()) == 2,
                  nothing_left=not (self.folder / ".runtime/services.json").exists())
        code, said, took = self.start("-NoBrowser")
        self.note("recovers on the next start", took, exit_0=code == 0, ready=self.ready(),
                  no_new_tab=len(self.opened()) == 2)
        self.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path)
    parser.add_argument("--keep", action="store_true")
    options = parser.parse_args()
    if sys.platform != "win32":
        raise SystemExit("start-all.cmd is for Windows.")
    parent = Path(tempfile.mkdtemp(prefix="digitalbrain-launcher-")).resolve()
    folder = parent / "copy"
    folder.mkdir()
    drill = Drill(folder)
    try:
        drill.prepare()
        drill.walk()
    finally:
        if (folder / ".runtime/services.json").exists():
            drill.stop()
        if options.out:
            options.out.parent.mkdir(parents=True, exist_ok=True)
            options.out.write_text(json.dumps(drill.steps, indent=1), encoding="utf-8")
        if options.keep:
            print(f"kept: {parent}")
        else:
            # The link to this checkout's package cache goes first, never what is in it.
            if folder.joinpath(".runtime/uv-cache").exists():
                os.rmdir(folder / ".runtime" / "uv-cache")
            shutil.rmtree(parent, ignore_errors=True)
    return 0 if len(drill.steps) == 9 and all(step["passed"] for step in drill.steps) else 1


if __name__ == "__main__":
    sys.exit(main())
