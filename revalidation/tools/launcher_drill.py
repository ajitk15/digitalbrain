"""Start, repeat, fail, stop and restart Digital Brain from a folder of its own (P01, U01).

    .venv/Scripts/python.exe revalidation/tools/launcher_drill.py [--out result.json]
    .venv/Scripts/python.exe revalidation/tools/launcher_drill.py --cold [--out cold.json]
    .venv/Scripts/python.exe revalidation/tools/launcher_drill.py --browser [--out tab.json]

Copies this checkout's files (never anything git ignores: no settings, secret, database
or environment) into a new temporary folder, builds its environment from the packages
already on this machine, and runs `start-all.cmd` and `stop-all.cmd` there as a person
does. The browser is a stand-in that writes down each address it is given. Windows only.

It uses a free port, never 8000, touches nothing outside its folder, stops only what it
started and removes the folder at the end (`--keep` leaves it).

Some steps are a script's: output to a file, nobody to ask. The others are a person's, in a
console of their own (`console.py`): a name and a password typed, a typing mistake put
right, setup left for later and picked up again. What was typed is counted and never kept.

`--cold` is the first start on a computer that has nothing: a copy with no environment and
no package cache, and a user profile made for it, so Python and every package are
downloaded. It needs the internet, takes minutes, and times three more starts after it.
Between them Chrome signs in for the first time as a person does, authenticator and all.
`uv`, the installer, is taken from this machine's PATH if it has one.

`--browser` opens this machine's own browser, once, on the copy, and says which program
asked for the page. The tab it leaves is of a site that has stopped: close it.
"""

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))

from console import Console  # noqa: E402 - beside this file

ROOT = Path(__file__).resolve().parents[2]
#: Made up for a folder that is deleted at the end. Never printed, and in no result.
NAME, PASSWORD = "drill", "Only-for-a-drill-9471!"
STEPS = 15


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def code_now(key):
    """What an authenticator app shows now for this key (RFC 6238)."""
    seed = base64.b32decode(key + "=" * (-len(key) % 8))
    digest = hmac.new(seed, struct.pack(">Q", int(time.time() // 30)), hashlib.sha1).digest()
    at = digest[-1] & 15
    return str((struct.unpack(">I", digest[at:at + 4])[0] & 0x7FFFFFFF) % 10**6).zfill(6)


class Drill:
    def __init__(self, folder):
        self.folder = folder
        self.opened_file = folder.parent / "opened.txt"
        self.browser = folder.parent / "browser.cmd"
        self.browser.write_text(f'@echo %1>>"{self.opened_file}"\n', encoding="ascii")
        self.port = free_port()
        self.steps = []

    def copy(self):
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

    def prepare(self):
        self.copy()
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

    def environ(self, opens=None, **more):
        environ = {**os.environ, "DIGITAL_BRAIN_OPEN_WITH": str(opens or self.browser), **more}
        for name in ("DIGITAL_BRAIN_CONFIG", "VIRTUAL_ENV", "SITE_ADMIN_USER_ID"):
            environ.pop(name, None)
        return environ

    def window(self, *arguments, env=None):
        """`start-all.cmd` in a console of its own, as a double-click opens it."""
        return Console(
            ["cmd", "/c", str(self.folder / "start-all.cmd"), "-Port", str(self.port),
             *arguments],
            cwd=self.folder, env=env or self.environ(),
        )

    def run(self, command, *arguments, opens=None):
        environ = self.environ(opens)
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
                  names_the_command="double-click start-all.cmd" in said,
                  asks_nothing="Name to sign in with" not in said,
                  says_search_needs_no_key="needs no AI and no key" in said,
                  names_each_step=all(f"Step {n} of 4" in said for n in (1, 2, 3, 4)),
                  no_browser=self.opened() == [])
        self.a_person_finishes_setup(address)
        code, said, took = self.start()
        self.note("started again while running", took, exit_0=code == 0,
                  says_running="already running" in said,
                  one_more_tab=self.opened() == [address] * 2)
        code, said, took = self.start("-NoBrowser")
        self.note("-NoBrowser", took, exit_0=code == 0,
                  no_new_tab=self.opened() == [address] * 2)
        code, said, took = self.start(opens=r"C:\no\such\browser.exe")
        self.note("the browser will not open", took, exit_0=code == 0,
                  address_to_copy=f"Copy this address into a browser: {address}" in said,
                  still_ready=self.ready())
        code, said, took = self.stop()
        self.note("stopped", took, exit_0=code == 0, gone=not self.ready())
        code, said, took = self.start()
        self.note("started after a stop", took, exit_0=code == 0, ready=self.ready(),
                  one_more_tab=self.opened() == [address] * 3,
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
                  no_new_tab=len(self.opened()) == 3)
        serve = self.folder / "scripts" / "serve.py"
        whole = serve.read_bytes()
        serve.write_bytes(b"raise SystemExit('the drill broke this on purpose')\n")
        code, said, took = self.start()
        serve.write_bytes(whole)
        self.note("the server stops while starting", took, exit_1=code == 1,
                  plain="stopped while it was starting" in said, names_the_log="server-error.log"
                  in said, names_the_step="stopped at step 3 of 4" in said,
                  no_new_tab=len(self.opened()) == 3,
                  nothing_left=not (self.folder / ".runtime/services.json").exists())
        code, said, took = self.start("-NoBrowser")
        self.note("recovers on the next start", took, exit_0=code == 0, ready=self.ready(),
                  no_new_tab=len(self.opened()) == 3)
        self.stop()
        self.a_person_meets_a_failure()
        self.nothing_to_install_with()

    def a_person_finishes_setup(self, address):
        """It is running and nobody can sign in. No command is typed from here on."""
        began = time.monotonic()
        with self.window() as window:
            window.expect("Finish setup")
            window.expect("or type LATER")
            window.type("later")
            window.expect("Nobody can sign in yet")
            window.expect("Press any key")
            window.type()
            code = window.wait()
        self.note("setup left for later", round(time.monotonic() - began, 1), exit_0=code == 0,
                  no_browser=self.opened() == [], still_ready=self.ready())
        began = time.monotonic()
        with self.window() as window:
            window.expect("or type LATER")
            window.type(NAME)
            window.expect("New administrator password")
            # And the window is closed here.
        kept = self.manage("from platform_core.models import User; print(User.objects.count())")
        self.note("the window is closed half way", round(time.monotonic() - began, 1),
                  no_account=kept == ["0"], still_ready=self.ready())
        began, typed = time.monotonic(), 0
        with self.window() as window:
            window.expect(f"Press Enter for {NAME}")  # where they got to is remembered
            for prompt, words in (
                ("or type LATER", ""), ("New administrator password", PASSWORD),
                ("Confirm password", PASSWORD + "x"), ("New administrator password", "short"),
                ("Confirm password", "short"), ("New administrator password", PASSWORD),
                ("Confirm password", PASSWORD),
            ):
                window.expect(prompt)
                window.type(words)
                typed += 1
            code, heard = window.wait(), window.heard
        self.note("setup finished, after two slips", round(time.monotonic() - began, 1),
                  exit_0=code == 0, one_tab=self.opened() == [address],
                  says_they_differ=heard("do not match"), says_too_short=heard("too short"),
                  password_not_shown=not heard(PASSWORD), seven_answers=typed == 7,
                  one_account=self.manage(
                      "from platform_core.models import User;"
                      "print(User.objects.filter(is_platform_admin=True).count())") == ["1"])
        before = self.manage("from platform_core.models import User;"
                             "print(User.objects.get().password[-12:])")
        with self.window("-Install", "-NoBrowser") as window:
            code, heard = window.wait(), window.heard
        self.note("-Install with an account there", 0, exit_0=code == 0,
                  asks_nothing=not heard("Name to sign in with"),
                  same_account=before == self.manage(
                      "from platform_core.models import User;"
                      "print(User.objects.get().password[-12:])"))

    def a_person_meets_a_failure(self):
        """The server cannot start: try again, put it right, try again."""
        serve = self.folder / "scripts" / "serve.py"
        whole = serve.read_bytes()
        serve.write_bytes(b"raise SystemExit('the drill broke this on purpose')\n")
        began = time.monotonic()
        tabs = len(self.opened())
        with self.window() as window:
            window.expect("stopped at step 3 of 4")
            window.expect("Press Enter to try again")
            serve.write_bytes(whole)
            window.type()
            window.expect("Digital Brain is ready")
            code = window.wait()
        self.note("tried again from the same window", round(time.monotonic() - began, 1),
                  exit_0=code == 0, ready=self.ready(), one_more_tab=len(self.opened()) == tabs + 1)
        self.stop()

    def nothing_to_install_with(self):
        """No Python, no installer and no way to fetch one."""
        bare = self.folder.parent / "bare"
        bare.mkdir()
        profile = self.folder.parent / "profile"
        for part in ("Local", "Roaming", "Temp"):
            (profile / part).mkdir(parents=True)
        other = Drill(bare)
        other.opened_file, other.browser = self.opened_file, self.browser
        other.copy()
        windows = os.environ["SystemRoot"]
        env = self.environ(
            PATH=rf"{windows}\System32;{windows};{windows}\System32\WindowsPowerShell\v1.0",
            USERPROFILE=str(profile), LOCALAPPDATA=str(profile / "Local"),
            APPDATA=str(profile / "Roaming"), TEMP=str(profile / "Temp"),
            TMP=str(profile / "Temp"),
            # The vendor's installer is asked for the program at an address nothing answers.
            UV_DOWNLOAD_URL="http://127.0.0.1:9", INSTALLER_DOWNLOAD_URL="http://127.0.0.1:9",
            UV_NO_MODIFY_PATH="1", INSTALLER_NO_MODIFY_PATH="1",
        )
        tabs, began = len(self.opened()), time.monotonic()
        with other.window(env=env) as window:
            window.expect("stopped at step 1 of 4", seconds=300)
            window.expect("Press Enter to try again")
            window.type("q")
            code, heard = window.wait(), window.heard
        self.note("nothing to install with", round(time.monotonic() - began, 1),
                  exit_1=code == 1, says_what_is_missing=heard("No usable Python"),
                  says_what_to_install=heard("winget install"),
                  says_the_internet=heard("If this computer is offline"),
                  no_new_tab=len(self.opened()) == tabs,
                  nothing_left=not (bare / ".runtime/services.json").exists())

    def first_visit(self):
        """Signing in for the first time, adding the authenticator, and the first note."""
        from playwright.sync_api import sync_playwright

        began, presses = time.monotonic(), 0
        with sync_playwright() as play:
            browser = play.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 1366, "height": 768})

            def press(selector):
                nonlocal presses
                page.click(selector)
                presses += 1

            page.goto(f"http://localhost:{self.port}/")
            page.fill("input[name=username]", NAME)
            page.fill("input[name=password]", PASSWORD)
            press("main button[type=submit], main form button")
            press("button:has-text('Add an authenticator app')")
            page.fill("input[name=code]", code_now(page.inner_text("ol code").strip()))
            press("button:has-text('Turn it on')")
            press("text=I have saved them, continue")
            page.wait_for_selector("text=Find answers in your own notes and files.")
            signed_in, enrolled = round(time.monotonic() - began, 1), presses
            press("text=Start with my notes")
            page.fill("input[name=title]", "Spare key")
            page.fill("textarea[name=text]", "The spare key is under the blue pot.")
            press("text=Save note")
            page.fill("#home-question", "Where is the key?")
            press(".home-ask .button")
            page.wait_for_selector(".chat-assistant >> text=blue pot")
            press(".chat-assistant .source-chip >> nth=0")
            page.wait_for_selector("dialog[open] #passage >> text=blue pot")
            browser.close()
        self.note("first signed-in visit", round(time.monotonic() - began, 1),
                  signed_in=True, found=True)
        self.steps[-1].update(
            seconds_to_sign_in_and_enrol=signed_in,
            presses_to_sign_in_and_enrol=enrolled, presses=presses,
        )

    def a_real_browser(self):
        """The default browser of this machine, not the stand-in, and how many tabs of it."""
        self.start()
        self.stop()
        self.manage(
            "from platform_core.models import User;"
            f"User.objects.create_user('{NAME}', password='{PASSWORD}', is_platform_admin=True)"
        )
        env = self.environ()
        env.pop("DIGITAL_BRAIN_OPEN_WITH")
        asked, until = {}, None
        with self.window(env=env) as window:
            while until is None or time.monotonic() < until:
                listed = subprocess.run(
                    ["powershell", "-NoProfile", "-Command",
                     f"Get-NetTCPConnection -RemotePort {self.port} -State Established"
                     " -ErrorAction SilentlyContinue | ForEach-Object"
                     " { (Get-Process -Id $_.OwningProcess).ProcessName }"],
                    capture_output=True, text=True,
                ).stdout.split()
                for name in listed:
                    asked[name] = max(asked.get(name, 0), listed.count(name))
                if until is None and window.code is not None:
                    until = time.monotonic() + 15
            code = window.code
        browsers = [name for name in asked if name.casefold() in
                    {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi"}]
        self.note("a real browser", 0, exit_0=code == 0, one_browser_asked=len(browsers) == 1,
                  the_stand_in_was_not_used=self.opened() == [])
        self.steps[-1]["programs_that_connected"] = sorted(asked)
        self.stop()

    def first_start(self):
        """`--cold`: from a double-click on a computer with nothing to a page in a browser."""
        self.copy()
        profile = self.folder.parent / "profile"
        for part in ("Local", "Roaming", "Temp"):
            (profile / part).mkdir(parents=True)
        env = self.environ(
            USERPROFILE=str(profile), LOCALAPPDATA=str(profile / "Local"),
            APPDATA=str(profile / "Roaming"), UV_NO_MODIFY_PATH="1", INSTALLER_NO_MODIFY_PATH="1",
        )
        env.pop("UV_CACHE_DIR", None)
        address, began, typed, waited = f"http://127.0.0.1:{self.port}", time.monotonic(), 0, 0
        with self.window(env=env) as window:
            for prompt, words in (("or type LATER", NAME), ("New administrator password", PASSWORD),
                                  ("Confirm password", PASSWORD)):
                window.expect(prompt, seconds=1800)
                waited = waited or round(time.monotonic() - began, 1)
                window.type(words)
                typed += 1
            window.expect("Digital Brain is ready", seconds=300)
            code, said, heard = window.wait(), window.said, window.heard
        took = round(time.monotonic() - began, 1)
        (self.folder.parent / "cold.txt").write_text(said, encoding="utf-8")
        self.note("first start on a computer with nothing", took, exit_0=code == 0,
                  one_tab=self.opened() == [address], ready=self.ready(),
                  three_answers=typed == 3, asks_no_key=not heard("AI provider"),
                  says_search_needs_no_key=heard("needs no AI and no key"),
                  password_not_shown=not heard(PASSWORD),
                  own_python=(profile / "Roaming/uv/python").is_dir())
        self.steps[-1].update(seconds_before_the_first_question=waited, answers_typed=typed,
                              said=re.findall(r"Step \d of 4.*|Done in .*", said))
        self.first_visit()
        self.stop()
        for number in range(1, 4):
            code, said, took = self.start()
            self.note(f"warm start {number} of 3", took, exit_0=code == 0, ready=self.ready(),
                      one_more_tab=self.opened() == [address] * (number + 1))
            self.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path)
    parser.add_argument("--cold", action="store_true",
                        help="download everything, as a computer with nothing on it does")
    parser.add_argument("--browser", action="store_true",
                        help="open this machine's own browser once, and say which it was")
    parser.add_argument("--keep", action="store_true")
    options = parser.parse_args()
    if sys.platform != "win32":
        raise SystemExit("start-all.cmd is for Windows.")
    parent = Path(tempfile.mkdtemp(prefix="digitalbrain-launcher-")).resolve()
    folder = parent / "copy"
    folder.mkdir()
    drill = Drill(folder)
    try:
        if options.cold:
            drill.first_start()
        elif options.browser:
            drill.prepare()
            drill.a_real_browser()
        else:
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
    expected = 5 if options.cold else 1 if options.browser else STEPS
    return 0 if len(drill.steps) == expected and all(step["passed"] for step in drill.steps) else 1


if __name__ == "__main__":
    sys.exit(main())
