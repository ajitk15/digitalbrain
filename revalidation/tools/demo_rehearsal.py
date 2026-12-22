"""Walk the five-minute demonstration against a real server with no network (D03).

    .venv/Scripts/python.exe revalidation/tools/demo_rehearsal.py --out <folder> [--runs 3]

Starts this checkout's own server over a new temporary folder - its database, files,
secrets and log are there, never `.runtime/` or `config/local.toml` - with no provider
key. Every connection the server tries to anywhere but this machine is refused and
written down, and the browser can look up no name but localhost.

It signs in as a person does (password, then the authenticator app a platform
administrator must have), makes their own workspace and reads its first passage, then
walks `templates/demo_script.html` `--runs` times running, restarting the sample between.
Each walk is timed two ways and they are never mixed:

  * `machine_seconds`: what the pages took, with the pauses taken out;
  * `paced_seconds`: the walk with pauses for the script's own words at `SPEAKING` words a
    minute, the passage at `READING`, and typing at `TYPING` characters a second.

A paced walk is still a program. It says the script fits in five minutes; it does not say
a person found their way, which only a person can (`human` is always "pending").

A last, unpaced walk runs with no worker at all. Windows, Chrome or Edge.
"""

import argparse
import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

SPEAKING, READING, TYPING = 130, 200, 5
LIMIT = 300
SENTINEL = "Heron-Quill-77"
QUESTION = "What should I bring on the Kyoto studio tour?"
REFERENCE = "KYOTO-24"

#: Runs before the server in its process. Nothing but this machine is reached.
GUARD = '''
import os, runpy, socket, sys
real, look = socket.socket.connect, socket.getaddrinfo
near = {"127.0.0.1", "::1", "localhost", "0.0.0.0", "", None}
def refused(where):
    with open(os.environ["REHEARSAL_REFUSED"], "a") as out:
        out.write(str(where) + "\\n")
    raise OSError("The rehearsal has no network.")
def connect(self, address):
    if isinstance(address, tuple) and address[0] not in near:
        refused(address[0])
    return real(self, address)
def getaddrinfo(host, *rest, **more):
    if (host.decode() if isinstance(host, bytes) else host) not in near:
        refused(host)
    return look(host, *rest, **more)
socket.socket.connect, socket.getaddrinfo = connect, getaddrinfo
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
'''


def code_now(key):
    """What an authenticator app shows now for this key (RFC 6238)."""
    seed = base64.b32decode(key + "=" * (-len(key) % 8))
    digest = hmac.new(seed, struct.pack(">Q", int(time.time() // 30)), hashlib.sha1).digest()
    at = digest[-1] & 15
    return str((struct.unpack(">I", digest[at:at + 4])[0] & 0x7FFFFFFF) % 10**6).zfill(6)


class Walk:
    """One pass through the script: its clock, its pauses and what it pressed."""

    def __init__(self, page, paced, folder, name):
        self.page, self.paced, self.folder, self.name = page, paced, folder, name
        self.began, self.paused, self.clicks, self.keys = time.monotonic(), 0.0, 0, 0
        self.marks = []

    def pause(self, seconds):
        if self.paced:
            time.sleep(seconds)
            self.paused += seconds

    def say(self, words):
        self.pause(len(words.split()) * 60 / SPEAKING)

    def read(self, selector):
        self.pause(len(self.page.inner_text(selector).split()) * 60 / READING)

    def click(self, selector):
        self.page.click(selector)
        self.clicks += 1

    def type(self, selector, words):
        self.page.fill(selector, words)
        self.keys += len(words)
        self.pause(len(words) / TYPING)

    def press(self, key):
        self.page.keyboard.press(key)
        self.keys += 1

    def see(self, selector, words=()):
        found = self.page.wait_for_selector(selector)
        text = self.page.inner_text(selector)
        for word in [words] if isinstance(words, str) else words:
            assert word in text, f"{word!r} is not in {selector}: {text[:300]!r}"
        return found

    def mark(self, name):
        self.marks.append({"step": name, "at": round(time.monotonic() - self.began, 1)})
        self.page.screenshot(path=str(self.folder / f"{self.name}-{len(self.marks)}.png"))

    def result(self):
        whole = time.monotonic() - self.began
        return {
            "name": self.name, "paced_seconds": round(whole, 1) if self.paced else None,
            "machine_seconds": round(whole - self.paused, 1), "clicks": self.clicks,
            "keys": self.keys, "marks": self.marks,
            "under_five_minutes": whole < LIMIT,
        }


class Rehearsal:
    who = "ada"

    def __init__(self, folder, out, browser):
        self.folder, self.out, self.browser_name = folder, out, browser
        self.refused = folder / "refused.txt"
        self.outside, self.private = [], []
        self.presenting = False
        (folder / "guard.py").write_text(GUARD, encoding="utf-8")
        (folder / "secrets").mkdir()
        (folder / "secrets/django_secret_key").write_text(secrets.token_urlsafe(60))
        config = folder / "server.toml"
        config.write_text(
            'mode = "development"\nhosts = ["localhost", "127.0.0.1"]\n'
            f"secret_directory = {json.dumps(str(folder / 'secrets'))}\n"
            "personal_workspaces = true\n", encoding="utf-8",
        )
        kept = {
            name: value for name, value in os.environ.items()
            if not name.startswith(("DIGITAL_BRAIN", "ANTHROPIC", "OPENAI", "CLAUDE", "DJANGO"))
        }
        self.environ = {
            **kept, "DIGITAL_BRAIN_CONFIG": str(config), "DRILL_ROOT": str(folder),
            "DJANGO_SETTINGS_MODULE": "drill_settings", "PYTHONIOENCODING": "utf-8",
            "REHEARSAL_REFUSED": str(self.refused),
            "PYTHONPATH": os.pathsep.join([str(ROOT), str(ROOT / "revalidation/tools")]),
        }
        self.password = secrets.token_urlsafe(18)
        self.manage("migrate", "--verbosity", "0")
        self.python(
            "-c",
            "import django; django.setup(); import os\n"
            "from platform_core.models import User\n"
            "User.objects.create_user('ada', password=os.environ['ADA'], is_platform_admin=True)",
            ADA=self.password,
        )

    def guard_works(self):
        """That the server's guard does refuse and write down a name elsewhere."""
        probe = self.folder / "probe.py"
        probe.write_text(
            "import socket\n"
            "for ask in (lambda: socket.create_connection(('example.com', 80), 2),\n"
            "            lambda: socket.socket().connect(('203.0.113.9', 80))):\n"
            "    try: ask()\n"
            "    except OSError as refusal: assert 'no network' in str(refusal)\n"
            "    else: raise SystemExit('reached')\n", encoding="utf-8",
        )
        self.python(str(self.folder / "guard.py"), str(probe))
        seen = self.refused.read_text().split()
        self.refused.unlink()
        return seen == ["example.com", "203.0.113.9"]

    def python(self, *arguments, **more):
        done = subprocess.run(
            [sys.executable, *arguments], cwd=ROOT, env={**self.environ, **more},
            capture_output=True, text=True, timeout=600,
        )
        assert done.returncode == 0, done.stderr[-2000:]
        return done.stdout

    def manage(self, *arguments):
        return self.python("manage.py", *arguments)

    def serve(self, worker=True):
        from platform_core.tests.serving import Served, free_port

        self.port = free_port()
        command = [
            sys.executable, str(self.folder / "guard.py"), "scripts/serve.py",
            "--port", str(self.port), "--instance", "rehearsal",
        ] + ([] if worker else ["--no-worker"])
        served = Served(command, self.port, self.folder, environ=self.environ)
        assert served.answers(), served.text()[-2000:]
        return served

    def watch(self, page):
        """Every address asked for, and whether anything private came back while presenting."""
        def asked(request):
            if not request.url.startswith(
                (f"http://localhost:{self.port}", "data:", "blob:", "about:")
            ):
                self.outside.append(request.url)

        def answered(response):
            if self.presenting and "html" in response.headers.get("content-type", ""):
                try:
                    if SENTINEL in response.text():
                        self.private.append(response.url)
                except Exception:  # A redirect has no body to read.
                    pass

        page.on("request", asked)
        page.on("response", answered)
        page.on("pageerror", lambda error: self.outside.append(f"script error: {error}"))

    def sign_in(self, page, walk):
        """Password, then the app an administrator must have, then the two choices."""
        page.goto(f"http://localhost:{self.port}/")
        walk.type("input[name=username]", self.who)
        page.fill("input[name=password]", self.password)
        walk.click("main button[type=submit], main form button")
        walk.click("button:has-text('Add an authenticator app')")
        walk.type("input[name=code]", code_now(page.inner_text("ol code").strip()))
        walk.click("button:has-text('Turn it on')")
        walk.click("text=I have saved them, continue")
        walk.see("main", "Find answers in your own notes and files.")
        walk.mark("signed in")

    def first_use(self, page, walk):
        """From the two choices to a passage of their own, checked in its source."""
        began = time.monotonic()
        walk.click("text=Start with my notes")
        walk.type("input[name=title]", "Spare key")
        walk.type("textarea[name=text]", f"The {SENTINEL} key is under the blue pot.")
        walk.click("text=Save note")
        walk.type("#home-question", "Where is the key?")
        walk.click(".home-ask .button")
        walk.see(".chat-assistant", "blue pot")
        walk.click(".chat-assistant .source-chip >> nth=0")
        walk.see("dialog[open] #passage", "blue pot")
        walk.mark("own passage checked")
        walk.press("Escape")
        page.wait_for_selector("dialog[open]", state="hidden")
        return round(time.monotonic() - began, 1)

    def demonstrate(self, page, name, paced):
        page.goto(f"http://localhost:{self.port}/")
        page.click(".workspace-picker > summary")
        page.wait_for_selector("text=Explore the sample")
        self.presenting = True
        walk = Walk(page, paced, self.out, name)
        walk.click("text=Explore the sample")
        walk.see(".demo-badge", "Sample workspace")
        walk.say("These are three notes about a day trip. Everything here is made up.")
        walk.read("main")
        walk.mark("open the sample")
        walk.click(f".home-starters >> text={QUESTION}")
        walk.see(".chat-assistant", ("sketchbook", "water"))
        page.wait_for_selector(".chat-assistant .source-chip")
        walk.read(".chat-assistant")
        walk.mark("a real excerpt")
        walk.type("#id_question", "Where do we meet")
        walk.click(".chat-assistant .source-chip >> nth=0")
        walk.see("dialog[open] #passage", "sketchbook")
        walk.read("dialog .read-text")
        walk.say("I don't have to trust it. I can read it.")
        walk.mark("the passage in its source")
        walk.press("Escape")
        page.wait_for_selector("dialog[open]", state="hidden")
        assert page.input_value("#id_question") == "Where do we meet", "The draft was lost."
        walk.click(".application-menu >> text=Map")
        page.wait_for_selector("#graph-canvas")
        walk.type("#graph-search", REFERENCE)
        page.wait_for_selector(f"#graph-inspector h2:has-text('{REFERENCE}')")
        walk.see("#graph-inspector", "Joins 3 of your sources")
        walk.say("Three notes name the same booking, and here is the line in each that does.")
        walk.read("#graph-inspector")
        walk.mark("the shared reference")
        walk.click(".application-menu >> text=Library")
        walk.click("text=Add note or file")
        page.wait_for_selector("dialog[open] textarea[name=text]")
        walk.type("dialog input[name=title]", "Call with Haru")
        walk.type("dialog textarea[name=text]", "Haru will carry a yellow umbrella.")
        walk.press("Control+Enter")
        walk.see("tr:has-text('Call with Haru')", "Ready to search")
        walk.click(".application-menu >> text=Home")
        walk.type("#home-question", "What will Haru carry?")
        walk.click(".home-ask .button")
        walk.see(".chat-assistant", "yellow umbrella")
        walk.read(".chat-assistant")
        walk.mark("a new note found")
        walk.click(".application-menu >> text=Home")
        walk.click(".home-lists a:has-text('What should I bring')")
        walk.see(".chat-assistant", "sketchbook")
        walk.say("It is where I left it.")
        walk.click(".application-menu >> text=Home")
        walk.click("text=Restart sample")
        walk.click("dialog button:has-text('Restart the sample')")
        page.wait_for_selector(".notice-success")
        assert "Call with Haru" not in page.content(), "The sample was not cleaned."
        walk.mark("restarted")
        self.presenting = False
        walk.click("#demo-exit")
        page.wait_for_selector(".home-ask")
        assert SENTINEL in page.content() or "Spare key" in page.content()
        walk.mark("out again")
        return walk.result()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--browser", choices=["chrome", "msedge"], default="chrome")
    parser.add_argument("--quick", action="store_true", help="No pauses; for checking the tool.")
    options = parser.parse_args()
    options.out.mkdir(parents=True, exist_ok=True)
    from playwright.sync_api import sync_playwright

    scratch = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    with scratch, sync_playwright() as play:
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "digitalbrain.settings")
        rehearsal = Rehearsal(Path(scratch.name), options.out, options.browser)
        browser = play.chromium.launch(
            channel=options.browser,
            args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost"],
        )
        context = browser.new_context(viewport={"width": 1366, "height": 768})
        page = context.new_page()
        page.set_default_timeout(30000)
        rehearsal.watch(page)
        paced = not options.quick
        guarded = rehearsal.guard_works()
        with rehearsal.serve():
            first = Walk(page, paced, options.out, "first-use")
            rehearsal.sign_in(page, first)
            own = rehearsal.first_use(page, first)
            started = {**first.result(), "from_choice_to_passage_seconds": own}
            runs = [rehearsal.demonstrate(page, f"run-{n + 1}", paced) for n in range(options.runs)]
        with rehearsal.serve(worker=False):
            # The same session on another port: cookies are the host's, not the port's.
            runs.append(rehearsal.demonstrate(page, "no-worker", False))
        browser.close()
        refused = rehearsal.refused.read_text().split() if rehearsal.refused.exists() else []
    report = {
        "browser": options.browser,
        "first_use": started,
        "runs": runs,
        "server_guard_refuses_other_machines": guarded,
        "server_connections_refused": refused,
        "browser_requests_elsewhere": rehearsal.outside,
        "pages_with_private_words_while_presenting": rehearsal.private,
        "human": "pending: no person has been timed, nor their wrong turns or help counted",
    }
    (options.out / "rehearsal.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(report, indent=1))
    failed = not guarded or refused or rehearsal.outside or rehearsal.private or not all(
        run["under_five_minutes"] for run in runs
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
