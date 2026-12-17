"""What a real server writes down about a question nobody has sent (tracker E26, E29).

`test_chat_draft` holds one log line of one process. This starts `scripts/serve.py`
itself, under each web server, with tracing and metrics on and a collector here to
receive them, and posts a marked draft every way it can end: shown, refused, too
large, or lost to an error. Then it reads every byte the server left - what it
printed, its event log, its database, what it exported - and the marker is in none.

It is this application alone. A proxy in front of a deployment keeps its own log, and
whoever runs it looks there with a marker of their own (`deploy/README.md`).
"""

import gzip
import http.client
import http.server
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.sessions.backends.db import SessionStore
from django.test import SimpleTestCase

from platform_core.tests.serving import ROOT, Served, free_port, python, until
from platform_core.tests.test_chat_draft import spellings

MARKER = "Synthetic draft 2913 & दीन"
DRAFTS = "applications/<uuid:pk>/chat/draft/"

SEED = """
import json
import django
django.setup()
from django.contrib.auth import get_user_model
from django.test import Client
from platform_core.models import (Application, ApplicationFeature, ApplicationGrant,
    Organization, OrganizationMember, Portfolio, Product)
org = Organization.objects.create(name="Example")
product = Product.objects.create(
    name="Product", portfolio=Portfolio.objects.create(name="P", organization=org))
asked, off = (Application.objects.create(name=name, product=product) for name in ("Asked", "Off"))
ApplicationFeature.objects.update_or_create(
    application=off, key="chat", defaults={"enabled": False})
sessions = {}
for name in ("member", "outsider"):
    user = get_user_model().objects.create_user(name)
    OrganizationMember.objects.create(organization=org, user=user)
    if name == "member":
        for app in (asked, off):
            ApplicationGrant.objects.create(application=app, user=user, role="viewer")
    client = Client()
    client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
    sessions[name] = client.cookies["sessionid"].value
print(json.dumps({"asked": str(asked.pk), "off": str(off.pk), **sessions}))
"""


class Collector(http.server.BaseHTTPRequestHandler):
    """Takes whatever is exported and keeps it as it was sent."""

    def do_POST(self):
        sent = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.received.append((self.path, gzip.decompress(sent)))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


class DraftTraceTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        scratch = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(scratch.cleanup)
        cls.scratch = Path(scratch.name)
        cls.collector = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Collector)
        cls.collector.received = []
        threading.Thread(target=cls.collector.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.collector.server_close)
        cls.addClassCleanup(cls.collector.shutdown)
        cls.base = cls.scratch / "template"
        cls.base.mkdir()
        environ = cls.environ("waitress", cls.base)
        # Its own database, never this checkout's: `drill_settings` moves both
        # the file and the event log under DRILL_ROOT.
        cls.run_python(environ, ROOT / "manage.py", "migrate", "--verbosity", "0")
        cls.ids = json.loads(cls.run_python(environ, "-c", SEED).splitlines()[-1])

    @classmethod
    def environ(cls, server, root):
        config = root / "server.toml"
        config.write_text(
            'mode = "development"\nhosts = ["localhost"]\n'
            f'web_server = "{server}"\n'
            f"secret_directory = {json.dumps(str(settings.SECRET_DIRECTORY))}\n"
            f'[otel]\nendpoint = "http://127.0.0.1:{cls.collector.server_port}"\n'
            "metric_interval_seconds = 10\n",
            encoding="utf-8",
        )
        return {
            "DIGITAL_BRAIN_CONFIG": str(config), "DRILL_ROOT": str(root),
            "DJANGO_SETTINGS_MODULE": "drill_settings", "PYTHONIOENCODING": "utf-8",
            "PYTHONPATH": os.pathsep.join([str(ROOT), str(ROOT / "revalidation/tools")]),
        }

    @staticmethod
    def run_python(environ, *arguments):
        done = subprocess.run(
            python(*arguments), cwd=ROOT, env={**os.environ, **environ},
            capture_output=True, text=True, timeout=600)
        assert done.returncode == 0, done.stderr[-2000:]
        return done.stdout

    def ask(self, method, path, who=None, body=None, cookies="", **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            if who:
                cookies = f"sessionid={self.ids[who]}; {cookies}"
            connection.request(method, path, body=body, headers={
                "Host": "localhost", "Cookie": cookies,
                "Content-Type": "application/x-www-form-urlencoded", **headers})
            answer = connection.getresponse()
            return answer.status, answer.headers, answer.read().decode(errors="replace")
        finally:
            connection.close()

    def post(self, who, app="asked", token=True, **more):
        """One draft, sent as the home's own form sends it."""
        cookies, fields = "", {"draft": MARKER, **more}
        if token:
            _, headers, page = self.ask("GET", "/accounts/login/")
            cookies = headers["Set-Cookie"].split(";")[0]
            fields["csrfmiddlewaretoken"] = re.search(
                r'name="csrfmiddlewaretoken" value="(\w+)"', page)[1]
        return self.ask("POST", f"/applications/{self.ids[app]}/chat/draft/", who,
                        urlencode(fields), cookies)

    def oversized(self):
        """A body over the limit: only its size is read, then the server answers."""
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            connection.putrequest("POST", f"/applications/{self.ids['asked']}/chat/draft/",
                                  skip_host=True)
            for name, value in (("Host", "localhost"), ("Content-Length", str(30 * 2**20)),
                                ("Content-Type", "application/x-www-form-urlencoded")):
                connection.putheader(name, value)
            connection.endheaders(urlencode({"draft": MARKER}).encode())
            return connection.getresponse().status
        finally:
            connection.close()

    def exported(self, *wanted):
        sent = b"".join(body for path, body in self.collector.received if path == "/v1/traces")
        return all(text.encode() in sent for text in wanted)

    def check(self, server):
        root = self.scratch / server
        root.mkdir()
        (root / "db.sqlite3").write_bytes((self.base / "db.sqlite3").read_bytes())
        environ, self.port = self.environ(server, root), free_port()
        self.collector.received.clear()
        with Served(
            python(ROOT / "scripts/serve.py", "--port", self.port, "--instance", "drafts",
                   "--no-worker"), self.port, root, environ=environ,
        ) as served:
            self.assertTrue(served.answers(), served.why())
            status, headers, page = self.post("member")
            self.assertEqual((status, headers["Cache-Control"]), (200, "no-store"))
            self.assertIn("दीन</textarea>", page)
            found = {
                "no token": self.post("member", token=False)[0],
                "no grant": self.post("outsider")[0],
                "chat off": self.post("member", app="off")[0],
                "signed out": self.post(None)[0],
                "too many fields": self.post(
                    "member", **{f"field{n}": MARKER for n in range(1100)})[0],
                "too large": self.oversized(),
            }
            # The table is gone, so drawing Chat fails: an error nobody expected.
            with sqlite3.connect(root / "db.sqlite3") as database:
                database.execute(
                    "ALTER TABLE platform_core_chatconversation RENAME TO moved_away")
            database.close()
            found["an error"] = self.post("member")[0]
            self.assertEqual(found, {
                "no token": 403, "no grant": 404, "chat off": 403, "signed out": 302,
                "too many fields": 400, "too large": 413, "an error": 500})
            self.assertTrue(
                until(lambda: self.exported(DRAFTS, "digitalbrain.request_id")
                      and any(path == "/v1/metrics" for path, _ in self.collector.received), 60),
                "Nothing was exported, so nothing was checked.")
            lines = [json.loads(line) for path in (root / "logs").glob("*.jsonl")
                     for line in path.read_text(encoding="utf-8").splitlines()]
            drafts = [line["status"] for line in lines if line.get("route") == "chat-draft"]
            self.assertEqual(sorted(drafts), [200, 302, 400, 403, 403, 404, 500])
            self.assertIn("OperationalError", served.text())
        kept = {str(path.relative_to(root)): path.read_bytes()
                for path in root.rglob("*") if path.is_file()}
        kept |= {f"exported {number}": body
                 for number, (_, body) in enumerate(self.collector.received)}
        # A session is kept signed and packed, so its bytes would hide the words.
        with sqlite3.connect(root / "db.sqlite3") as database:
            sessions = database.execute("SELECT session_data FROM django_session").fetchall()
        database.close()
        self.assertTrue(sessions)
        kept["the sessions"] = repr([SessionStore().decode(row[0]) for row in sessions]).encode()
        self.assertIn(b"_auth_user_id", kept["the sessions"])
        self.assertTrue({"said.txt", "db.sqlite3", "exported 0"} <= set(kept), list(kept))
        for name, written in kept.items():
            for spelling in spellings(MARKER) | {"Synthetic draft 2913", "Synthetic+draft+2913"}:
                self.assertNotIn(spelling.encode(), written, f"{server} kept the draft in {name}")

    def test_waitress_keeps_no_draft(self):
        self.check("waitress")

    def test_uvicorn_keeps_no_draft(self):
        self.check("uvicorn")
