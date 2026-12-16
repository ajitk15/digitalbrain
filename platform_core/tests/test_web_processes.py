"""Several web processes beside the background lanes (tracker G7, G9).

One Python process runs one thing at a time, so pages, graph rebuilds and
permission checks in one interpreter were asked for more than it could do at
about thirteen requests a second. Held here: what a deployment gets unless it
says otherwise, what it is refused, that the supervisor answers nothing and
runs the lanes once, that the processes share their threads and so their
database connections rather than multiplying them, that none listens before it
has loaded, and - against the real script - that they answer on one port and go
when the supervisor is killed.
"""

import http.client
import io
import json
import os
import runpy
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, TestCase, override_settings

from digitalbrain import servers, warm, web_process
from digitalbrain.configuration import MAX_WEB_PROCESSES, load_config, web_processes
from platform_core import document_worker, load_mixed, load_probe
from platform_core.agent_runtime.streaming import MAX_ACTIVE_STREAMS

ROOT = Path(__file__).resolve().parents[2]
REDIS = '\n[redis]\nhost = "127.0.0.1"\nport = 6379\n'


class ConfigurationTests(SimpleTestCase):
    def load(self, extra):
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "local.toml"
            path.write_text(
                f'mode = "development"\nhosts = ["localhost"]\nsecret_directory = '
                f'{json.dumps(str(Path(scratch) / "secrets"))}\n{extra}',
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"DIGITAL_BRAIN_CONFIG": str(path)}):
                return load_config()

    def test_two_answer_where_redis_lets_them_share_and_one_elsewhere(self):
        self.assertEqual(web_processes(self.load(REDIS)), 2)
        self.assertEqual(web_processes(self.load("")), 1)
        self.assertEqual(web_processes(self.load('web_server = "waitress"' + REDIS)), 1)
        self.assertEqual(web_processes(self.load("web_processes = 1" + REDIS)), 1)
        self.assertEqual(web_processes(self.load("web_processes = 3" + REDIS)), 3)

    def test_it_may_be_several_with_the_database_lease_instead(self):
        config = self.load(
            'web_server = "uvicorn"\nshared_streams = true\nweb_processes = 2\n'
        )
        self.assertEqual(web_processes(config), 2)

    def test_what_could_not_work_is_refused(self):
        for extra in (
            "web_processes = 0" + REDIS,
            f"web_processes = {MAX_WEB_PROCESSES + 1}" + REDIS,
            'web_processes = "2"' + REDIS,
            "web_processes = true" + REDIS,
            # Stop would not reach an answer another process is writing.
            'web_server = "uvicorn"\nweb_processes = 2\n',
            'web_server = "waitress"\nweb_processes = 2' + REDIS,
        ):
            with self.subTest(extra), self.assertRaises(ImproperlyConfigured):
                self.load(extra)

    def test_the_container_renders_it_only_when_named(self):
        entrypoint = (ROOT / "deploy/entrypoint.sh").read_text(encoding="utf-8")
        self.assertIn('if [ -n "$WEB_PROCESSES" ]; then\n            echo "web_processes = '
                      '$WEB_PROCESSES"', entrypoint)
        # A top-level key written after a table would belong to the table.
        self.assertLess(
            entrypoint.index('echo "web_processes'), entrypoint.index("echo '[database]'")
        )
        self.assertIn(f'""|[1-{MAX_WEB_PROCESSES}]) ;;', entrypoint)


class SharedThreadTests(SimpleTestCase):
    def test_more_processes_do_not_need_more_database_connections_than_there_are(self):
        # PostgreSQL's hundred, less the three it keeps for a superuser. A page
        # or stream thread keeps a connection, an answer being written holds
        # one, and the lanes take two each at most and one for their lock.
        lanes = 2 * len(document_worker.LANES) + 1
        for processes in range(1, MAX_WEB_PROCESSES + 1):
            with self.subTest(processes=processes):
                each = servers.page_threads(processes) + servers.stream_threads(processes)
                self.assertGreaterEqual(servers.page_threads(processes), 4)
                self.assertLessEqual(processes * each, servers.REQUEST_THREADS + 8)
                if processes <= 2:
                    self.assertLessEqual(
                        processes * (each + MAX_ACTIVE_STREAMS) + lanes, 97
                    )

    def test_one_process_is_served_as_it_was(self):
        self.assertEqual(servers.page_threads(1), servers.REQUEST_THREADS)


class ScriptTests(SimpleTestCase):
    """What `scripts/serve.py` starts, with the servers themselves patched out."""

    def serve(self, *flags, processes=2, server="uvicorn"):
        started = []

        class RecordingThread:
            def __init__(self, target=None, **kwargs):
                started.append(target)

            def start(self):
                pass

        with (
            override_settings(WEB_SERVER=server, WEB_PROCESSES=processes),
            patch("uvicorn.run") as run,
            patch("waitress.serve") as waitress,
            patch("threading.Thread", RecordingThread),
            patch("digitalbrain.warm.warm") as warmed,
            patch.dict(os.environ, {"WEB_CONCURRENCY": "9"}),
            patch("sys.argv", ["serve.py", "--instance", "t", "--trusted-proxy", "10.0.0.1",
                               *flags]),
        ):
            runpy.run_path(str(ROOT / "scripts/serve.py"), run_name="__main__")
            told = os.environ.get(web_process.TRUSTED_PROXY)
        return started, run, waitress, warmed, told

    def test_several_are_supervised_and_the_lanes_run_once_in_the_supervisor(self):
        started, run, _, warmed, told = self.serve()
        self.assertEqual(started.count(document_worker.run_document_worker), 1)
        self.assertEqual(run.call_args.args, ("digitalbrain.web_process:application",))
        options = run.call_args.kwargs
        self.assertEqual((options["factory"], options["workers"]), (True, 2))
        self.assertGreaterEqual(options["timeout_worker_healthcheck"], 60)
        self.assertEqual(told, "10.0.0.1")
        warmed.assert_not_called()

    def test_no_worker_runs_no_lane_anywhere(self):
        self.assertNotIn(
            document_worker.run_document_worker, self.serve("--no-worker")[0]
        )

    def test_one_process_is_loaded_before_it_listens(self):
        _, run, _, warmed, _ = self.serve(processes=1)
        warmed.assert_called_once()
        self.assertEqual((run.call_args.kwargs["factory"], run.call_args.kwargs["workers"]),
                         (False, 1))
        _, run, waitress, warmed, _ = self.serve(processes=1, server="waitress")
        warmed.assert_called_once()
        waitress.assert_called_once()
        run.assert_not_called()

    def test_importing_it_starts_nothing(self):
        """Each web process is a fresh interpreter that imports the script again."""
        with patch("uvicorn.run") as run, patch("waitress.serve") as waitress:
            runpy.run_path(str(ROOT / "scripts/serve.py"), run_name="__mp_main__")
        run.assert_not_called()
        waitress.assert_not_called()


class WebProcessTests(SimpleTestCase):
    def test_it_loads_before_it_serves_and_trusts_the_proxy_it_was_told(self):
        with (
            override_settings(WEB_PROCESSES=2),
            patch("digitalbrain.warm.warm") as warmed,
            patch.dict(os.environ, {web_process.TRUSTED_PROXY: "10.0.0.1"}),
        ):
            router = web_process.application()
        warmed.assert_called_once()
        self.assertEqual(router.trusted, "10.0.0.1")
        self.assertEqual(len(router.streams.lanes), servers.stream_threads(2))

    def test_it_leaves_when_its_supervisor_has_gone(self):
        gone, left = threading.Event(), []

        class Parent:
            def join(self):
                gone.wait(5)

        thread = web_process.follow(Parent(), leave=left.append)
        self.assertEqual(left, [])
        gone.set()
        thread.join(5)
        self.assertEqual(left, [1])


class WarmTests(SimpleTestCase):
    def test_what_cannot_be_loaded_is_said_and_stops_nothing(self):
        def broken():
            raise OSError

        with (
            patch("digitalbrain.warm.steps", return_value=[("a", broken), ("b", lambda: None)]),
            self.assertLogs("digitalbrain.warm", "WARNING") as logged,
        ):
            self.assertEqual(warm.warm(), 1)
        self.assertEqual(logged.records[0].what, "a")

    def test_a_fresh_process_then_loads_nothing_for_a_page(self):
        """In a process of its own: this one has loaded everything already."""
        found = subprocess.run(
            [sys.executable, "-c", (
                "import json, sys\n"
                "import digitalbrain.wsgi\n"
                "from digitalbrain.warm import warm\n"
                "failed = warm()\n"
                "from django.template import engines\n"
                "loaders = engines['django'].engine.template_loaders\n"
                "kept = [str(key) for loader in loaders "
                "for key in getattr(loader, 'get_template_cache', {})]\n"
                "print(json.dumps([failed, 'application_home.html' in kept, "
                "'platform_core.lifecycle' in sys.modules, 'platform_core.views' in sys.modules, "
                "'anthropic' in sys.modules]))"
            )],
            cwd=ROOT, capture_output=True, text=True, timeout=120, check=True,
        )
        # Nothing failed; the home's template, what it reads and the views are
        # held; the provider's SDK, which no page needs, is not.
        self.assertEqual(
            json.loads(found.stdout.splitlines()[-1]), [0, True, True, True, False]
        )


@skipUnless((ROOT / "config/local.toml").is_file(), "needs config/local.toml")
class ServedTests(SimpleTestCase):
    """The real script with two web processes, then its supervisor killed."""

    def ask(self, port):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            connection.request("GET", "/health/live", headers={"Host": "localhost"})
            return connection.getresponse().status
        except OSError:
            return None
        finally:
            connection.close()

    def until(self, wanted, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if wanted():
                return True
            time.sleep(0.2)
        return False

    def test_they_answer_on_one_port_and_end_with_their_supervisor(self):
        from django.conf import settings

        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
            config = Path(scratch) / "two.toml"
            config.write_text(
                'mode = "development"\nhosts = ["localhost"]\nweb_server = "uvicorn"\n'
                "shared_streams = true\nweb_processes = 2\n"
                f"secret_directory = {json.dumps(str(settings.SECRET_DIRECTORY))}\n",
                encoding="utf-8",
            )
            process = subprocess.Popen(
                [sys.executable, str(ROOT / "scripts/serve.py"), "--port", str(port),
                 "--instance", "two-processes", "--no-worker"],
                cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env={**os.environ, "DIGITAL_BRAIN_CONFIG": str(config)},
            )
            try:
                self.assertTrue(
                    self.until(lambda: self.ask(port) == 200, 60), "It never answered."
                )
                for _ in range(20):
                    self.assertEqual(self.ask(port), 200)
            finally:
                process.kill()
                process.wait(10)
            self.assertTrue(
                self.until(lambda: self.ask(port) is None, 15),
                "A web process went on serving after its supervisor was killed.",
            )


class ProbeTests(SimpleTestCase):
    """Where a request's time went, from a request whose parts are known."""

    def test_the_parts_of_a_request_are_told_apart(self):
        import asyncio

        with tempfile.TemporaryDirectory() as folder:
            probe = load_probe.Probe(folder)

            def page(environ, start_response):
                self.assertNotIn("HTTP_X_LOAD_REQUEST", environ)
                probe.query(lambda *a: time.sleep(0.03), "SELECT", (), False, {})
                probe.add("render", 0.02)
                yield b"x"

            async def pages(scope, receive, send):
                await asyncio.sleep(0.05)
                header = dict(scope["headers"])[load_probe.ARRIVED].decode()
                list(probe.wsgi(page)({"PATH_INFO": "/search/",
                                       "HTTP_X_LOAD_REQUEST": header}, None))
                await asyncio.sleep(0.04)

            began = time.time()
            asyncio.run(probe.asgi(pages)({"headers": []}, None, None))
            probe.rows.append({"at": time.time(), "cores": 0.9, "late": 0.2, "running": 3,
                               "waiting": 7})
            probe.write()
            told = load_probe.told(folder, began, time.time())
            self.assertEqual(
                load_probe.told(folder, began - 20, began - 10),
                {"requests": {}, "processes": {}},
            )
        row = told["requests"]["search"]
        self.assertEqual((row["requests"], row["queries_p50"]), (1, 1))
        for part, least in (("queue", 45), ("database", 28), ("send", 35), ("total", 110)):
            with self.subTest(part):
                self.assertGreaterEqual(row[f"{part}_ms"]["p50"], least)
        self.assertEqual(row["render_ms"]["p50"], 20)
        process = next(iter(told["processes"].values()))
        self.assertEqual(
            (process["cores_mean"], process["requests_waiting_max"],
             process["thread_waited_p95_ms"]), (0.9, 7, 200),
        )

    def test_each_page_is_the_kind_the_profile_names(self):
        for path, query, kind in (
            ("/applications/x/", "", "home"), ("/search/", "q=a", "search"),
            ("/applications/x/serviceops/", "q=a", "incidents"),
            ("/applications/x/serviceops/", "incident=1", "incident"),
            ("/applications/x/chat/", "", "chat"),
        ):
            self.assertEqual(load_probe.kind_of(path, query), kind)


class LoadReportTests(SimpleTestCase):
    def test_a_slow_start_reads_apart_from_a_server_that_falls_behind(self):
        rows = [["home", 1, 200, 5000.0, 1.0], ["home", 1, 200, 90.0, 6.0],
                ["home", 1, 0, None, 7.5], ["home", 1, 200, 110.0, 9.9]]
        self.assertEqual(load_mixed.timeline(rows), [
            {"from_second": 0, "asked": 1, "p50_ms": 5000.0, "p95_ms": 5000.0},
            {"from_second": 5, "asked": 3, "p50_ms": 90.0, "p95_ms": 110.0},
        ])

    def test_processes_and_repeats_out_of_range_are_refused(self):
        from django.core.management import CommandError, call_command

        for flags in (["--processes", "0"], ["--processes", str(MAX_WEB_PROCESSES + 1)],
                      ["--repeat", "0"], ["--processes", "2", "--server", "waitress"]):
            with self.subTest(flags), self.assertRaises(CommandError):
                call_command("load_mixed", *flags, stdout=io.StringIO())


class ConnectionTests(SimpleTestCase):
    """Development on PostgreSQL keeps a connection between requests, as production does."""

    def test_a_served_connection_is_kept_and_a_tested_one_is_not(self):
        from django.db import connection

        from digitalbrain.test_runner import unpooled

        with tempfile.TemporaryDirectory() as scratch:
            secrets = Path(scratch) / "secrets"
            secrets.mkdir(mode=0o700)
            for name in ("django_secret_key", "database_password"):
                (secrets / name).write_text("k" * 60, encoding="utf-8")
                (secrets / name).chmod(0o600)
            config = Path(scratch) / "pg.toml"
            config.write_text(
                f'mode = "development"\nhosts = ["localhost"]\nsecret_directory = '
                f'{json.dumps(str(secrets))}\n[database]\nname = "x"\nuser = "x"\n'
                'host = "127.0.0.1"\n', encoding="utf-8",
            )
            found = subprocess.run(
                [sys.executable, "-c",
                 "import json; from digitalbrain import settings as s; "
                 "d = s.DATABASES['default']; "
                 "print(json.dumps([d['CONN_MAX_AGE'], d['CONN_HEALTH_CHECKS']]))"],
                cwd=ROOT, capture_output=True, text=True, timeout=60, check=True,
                env={**os.environ, "DIGITAL_BRAIN_CONFIG": str(config)},
            )
        self.assertEqual(json.loads(found.stdout), [60, True])
        databases = {"default": {"CONN_MAX_AGE": 60, "CONN_HEALTH_CHECKS": True}}
        unpooled(databases)
        self.assertEqual(databases["default"],
                         {"CONN_MAX_AGE": 0, "CONN_HEALTH_CHECKS": False})
        self.assertEqual(connection.settings_dict["CONN_MAX_AGE"], 0)


class OneAccessCheckTests(TestCase):
    """A page that needs two features reads the grant once, and refuses as it did."""

    def setUp(self):
        from . import test_documents

        test_documents.DocumentTests.setUp(self)

    def test_both_features_are_checked_on_one_read_of_the_grant(self):
        from django.db import connection
        from django.http import Http404
        from django.test.utils import CaptureQueriesContext

        from platform_core.models import ApplicationFeature, ApplicationGrant
        from platform_core.services import FeatureOff
        from platform_core.workbench import access

        def grant_reads(**more):
            with CaptureQueriesContext(connection) as seen:
                access(self.owner, self.app.pk, "chat", **more)
            return sum("platform_core_applicationgrant" in row["sql"] for row in seen)

        self.assertGreater(grant_reads(), 0)
        self.assertEqual(grant_reads(also=("knowledge",)), grant_reads())
        for off in ("chat", "knowledge"):
            row, _ = ApplicationFeature.objects.update_or_create(
                application=self.app, key=off, defaults={"enabled": False})
            with self.subTest(off), self.assertRaises(FeatureOff) as refused:
                access(self.owner, self.app.pk, "chat", also=("knowledge",))
            self.assertEqual(refused.exception.key, off)
            row.delete()
        ApplicationGrant.objects.filter(user=self.owner).delete()
        with self.assertRaises(Http404):
            access(self.owner, self.app.pk, "chat", also=("knowledge",))


class RecordsFingerprintTests(TestCase):
    """Every incident page reads it first: one read of the records, not one a kind."""

    def test_it_reads_once_exactly_what_the_four_kinds_hold(self):
        from platform_core import ops_graph
        from platform_core.models import KnowledgeEntry
        from platform_core.serviceops import incident_queryset

        from . import test_documents

        test_documents.DocumentTests.setUp(self)
        for number, (header, source) in enumerate((
            ("Type: Incident", ""), ("", "https://x/incident.do?sys_id=1"),
            ("Type: Incident", "https://x/incident.do?sys_id=2"),
            ("", "https://x/change_request.do?sys_id=3"), ("Type: Knowledge article", ""),
            ("Type: Automation", ""), ("Type: Story", ""), ("", ""),
        )):
            KnowledgeEntry.objects.create(
                application=self.app, title=f"R{number}", digest=f"d{number}", source=source,
                content=f"R{number}\n\n{header}\nState: New\n",
                author=self.owner,
            )
        kinds = {
            (str(pk), digest)
            for queryset in (incident_queryset, ops_graph.change_queryset,
                             ops_graph.article_queryset, ops_graph.automation_queryset)
            for pk, digest in queryset(self.app).values_list("pk", "digest")
        }
        self.assertEqual(len(kinds), 6)
        seen = []

        def noted(rows):
            seen.append(list(rows))
            return ""

        with patch.object(ops_graph, "repr", noted, create=True), self.assertNumQueries(2):
            ops_graph.records_fingerprint(self.app)
        records = {row for row in seen[0] if row[0] not in {"published", "rules", "today"}}
        self.assertEqual(records, kinds)
