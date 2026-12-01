"""Use counted by surface (`usage_surface.py`, PS-03).

What this pins: each accepted use counts once, under the surface that accepted
it - so a question asked through the chat API is never also a browser question;
a count that fails never fails the request it counts; the report is numbers
only; the request metric's `surface` label is a registry word chosen by the
route; and the console shows it to platform administrators only.
"""

import json
import uuid
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

from django.db import DatabaseError
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import resolve, reverse
from django.utils import timezone

from platform_core import metrics, telemetry, usage_surface
from platform_core.api_auth import issue, reset_throttle
from platform_core.models import AIConfiguration, ApiToken, ApplicationFeature, UsageCount
from platform_core.workbench import add_knowledge

from . import test_api, test_documents

SETTINGS = dict(
    DOCUMENT_AUTO_CONVERT=False,
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)


def counts():
    return sorted(UsageCount.objects.values_list("surface", "action", "count"))


@override_settings(**SETTINGS)
class CountTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)

    def test_the_first_use_makes_the_row_and_the_next_adds_to_it(self):
        usage_surface.count(self.app.pk, "rest", "search")
        usage_surface.count(self.app.pk, "rest", "search")
        usage_surface.count(self.app.pk, "mcp", "tool_call")
        usage_surface.count(self.other.pk, "rest", "search")
        self.assertEqual(
            UsageCount.objects.get(application=self.app, surface="rest").count, 2
        )
        self.assertEqual(UsageCount.objects.count(), 3)

    def test_each_day_is_its_own_row(self):
        today = date(2026, 12, 1)
        usage_surface.count(self.app.pk, "browser", "question", day=today)
        usage_surface.count(self.app.pk, "browser", "question", day=today - timedelta(days=1))
        self.assertEqual(UsageCount.objects.filter(surface="browser").count(), 2)

    def test_a_word_outside_the_registries_is_not_counted(self):
        with self.assertLogs("platform_core.usage_surface", "WARNING"):
            usage_surface.count(self.app.pk, "telepathy", "question")
            usage_surface.count(self.app.pk, "browser", "whatever")
        self.assertFalse(UsageCount.objects.exists())

    def test_a_row_made_meanwhile_by_another_request_is_added_to(self):
        """The create loses the race; the count still lands, once."""
        UsageCount.objects.create(
            day=date(2026, 12, 1), application=self.app, surface="rest", action="search", count=4
        )
        real = UsageCount.objects.filter
        calls = []

        def first_update_finds_nothing(**key):
            queryset = real(**key)
            calls.append(key)
            return queryset.none() if len(calls) == 1 else queryset

        with patch.object(UsageCount.objects, "filter", side_effect=first_update_finds_nothing):
            usage_surface.count(self.app.pk, "rest", "search", day=date(2026, 12, 1))
        self.assertEqual(UsageCount.objects.get().count, 5)

    def test_a_failure_is_logged_by_class_name_and_never_raised(self):
        with patch.object(UsageCount.objects, "filter", side_effect=DatabaseError("secret text")):
            with self.assertLogs("platform_core.usage_surface", "WARNING") as logged:
                usage_surface.count(self.app.pk, "rest", "search")
        record = logged.records[0]
        self.assertEqual(record.getMessage(), "usage_count_failed")
        self.assertEqual(record.error, "DatabaseError")
        self.assertNotIn("secret text", str(record.__dict__))

    def test_the_report_is_numbers_by_surface_against_the_window_before(self):
        today = date(2026, 12, 1)
        for day, app, surface, number in [
            (today, self.app, "browser", 6),
            (today - timedelta(days=3), self.other, "browser", 2),
            (today, self.app, "mcp", 2),
            (today - timedelta(days=40), self.app, "browser", 4),
            (today - timedelta(days=45), self.app, "rest", 3),
            (today - timedelta(days=90), self.app, "rest", 100),
        ]:
            UsageCount.objects.create(
                day=day, application=app, surface=surface, action="question", count=number
            )
        report = usage_surface.report(days=30, today=today)
        rows = {row["surface"]: row for row in report["rows"]}
        self.assertEqual([row["surface"] for row in report["rows"]], list(usage_surface.SURFACES))
        self.assertEqual(report["total"], 10)
        self.assertEqual(rows["browser"]["count"], 8)
        self.assertEqual(rows["browser"]["share"], 80.0)
        self.assertEqual(rows["browser"]["applications"], 2)
        self.assertEqual(rows["browser"]["previous"], 4)
        self.assertEqual(rows["browser"]["change_percent"], 100.0)
        self.assertEqual(rows["mcp"]["change_percent"], None)
        self.assertEqual(rows["rest"]["change"], -3)
        # Nothing names an application or a person.
        for row in report["rows"]:
            self.assertEqual(
                set(row),
                {"surface", "label", "count", "share", "applications", "previous", "change",
                 "change_percent"},
            )


@override_settings(**SETTINGS)
class ApiSurfaceTests(TestCase):
    # The graph API's own fixture, borrowed rather than inherited so its tests
    # do not run twice.
    publish = test_api.GraphApiTests.publish
    mint = test_api.GraphApiTests.mint
    rpc = test_api.GraphApiTests.rpc

    def setUp(self):
        test_api.GraphApiTests.setUp(self)

    def test_rest_search_counts_as_rest(self):
        response = self.client.get(
            self.url, {"q": "Service Alpha"}, headers={"Authorization": f"Bearer {self.secret}"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(counts(), [("rest", "search", 1)])

    def test_an_mcp_tool_call_counts_as_mcp_and_the_handshake_does_not(self):
        self.rpc("initialize")
        self.rpc("tools/list")
        self.rpc("tools/call", name="search_knowledge_graph",
                 arguments={"question": "Service Alpha"})
        self.assertEqual(counts(), [("mcp", "tool_call", 1)])

    def test_a_refused_call_counts_nothing(self):
        self.client.get(self.url, {"q": "x"})
        self.rpc("tools/call", name="search_knowledge_graph", arguments={"question": ""})
        self.assertEqual(counts(), [])

    def test_a_count_that_fails_never_fails_the_request(self):
        with patch.object(UsageCount.objects, "filter", side_effect=DatabaseError("down")):
            with self.assertLogs("platform_core.usage_surface", "WARNING"):
                response = self.client.get(
                    self.url, {"q": "Service Alpha"},
                    headers={"Authorization": f"Bearer {self.secret}"},
                )
                tool = self.rpc("tools/call", name="search_knowledge_graph",
                                arguments={"question": "Service Alpha"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 1)
        self.assertFalse(tool.json()["result"]["isError"])


@override_settings(**SETTINGS)
class ChatSurfaceTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        reset_throttle()
        # The streamed tests do not run the answer worker, but keep its
        # connection handling out of the TestCase's transaction regardless.
        quiet = patch("django.db.close_old_connections")
        quiet.start()
        self.addCleanup(quiet.stop)
        AIConfiguration.objects.create(
            application=self.app, purpose="chat", provider="openai", model="gpt-5.6-luna",
            enabled=True, input_rate=1, output_rate=1, configured_by=self.owner,
        )
        ApplicationFeature.objects.update_or_create(
            application=self.app, key="chat_api", defaults={"enabled": True}
        )
        add_knowledge(self.owner, self.app.pk, "Refund policy",
                      "Refund requests expire after thirty days.")
        prefix, self.secret, digest = issue()
        ApiToken.objects.create(
            application=self.app, user=self.owner, name="test", prefix=prefix, digest=digest
        )

    def api(self, **body):
        return self.client.post(
            reverse("api-chat", args=[self.app.pk]), json.dumps(body),
            content_type="application/json", headers={"Authorization": f"Bearer {self.secret}"},
        )

    def test_an_api_question_answered_at_once_is_one_chat_api_question(self):
        """It runs `answer_question`, the browser's own path - and is still not
        counted as a browser question."""
        with patch("platform_core.ai.invoke_ai", return_value="Thirty days."), patch(
            "platform_core.ai.answer_with_ai", return_value="Thirty days."
        ):
            response = self.api(question="Refund deadline?", mode="ai")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(counts(), [("chat_api", "question", 1)])

    def test_a_streamed_api_question_is_one_chat_api_question(self):
        self.assertEqual(self.api(question="Refund deadline?", stream=True).status_code, 202)
        self.assertEqual(counts(), [("chat_api", "question", 1)])

    def test_a_browser_question_counts_as_browser_streamed_or_not(self):
        url = reverse("chat", args=[self.app.pk])
        self.assertEqual(
            self.client.post(url, {"question": "Refund deadline?", "mode": "search"}).status_code,
            302,
        )
        streamed = self.client.post(
            url, {"question": "And after?", "mode": "ai"},
            headers={"X-Digital-Brain-Stream": "1"},
        )
        self.assertEqual(streamed.status_code, 201)
        self.assertEqual(counts(), [("browser", "question", 2)])


@override_settings(**SETTINGS)
class FactorySurfaceTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)

    def test_a_code_factory_run_started_in_the_browser_counts_once(self):
        run = MagicMock(pk=uuid.uuid4(), ticket_title="Fix it")
        with patch("platform_core.code_factory.start_run", return_value=run), patch(
            "platform_core.factory_views.published_graph_version", return_value=1
        ):
            response = self.client.post(
                reverse("ticket-new", args=[self.app.pk]),
                {"title": "Fix it", "description": "It is broken."},
            )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(counts(), [("browser", "factory_run", 1)])


class RouteSurfaceTests(SimpleTestCase):
    def test_every_route_name_maps_to_a_registry_word(self):
        cases = {
            ("api-graph-search", ("app",)): "rest",
            ("api-mcp", ("app",)): "mcp",
            ("api-chat", ("app",)): "chat_api",
            ("api-chat-stream", ("app", uuid.uuid4())): "chat_api",
            ("api-triage", ("app",)): "triage_api",
            ("api-triage-brief", ("app", uuid.uuid4())): "triage_api",
            ("api-automation-invoke", ("app",)): "automation_api",
            ("api-automation-catalog", ("app",)): "automation_api",
            ("scim-users", ()): "provisioning",
            ("chat", (uuid.uuid4(),)): "browser",
            ("platform-operations", ()): "browser",
        }
        for (name, args), surface in cases.items():
            with self.subTest(route=name):
                match = resolve(reverse(name, args=args))
                self.assertEqual(usage_surface.surface_of(match.url_name), surface)
        self.assertEqual(usage_surface.surface_of(None), "browser")

    def test_surface_is_a_registered_attribute_and_label(self):
        self.assertIn("digitalbrain.surface", telemetry.ATTRIBUTES)
        self.assertIn(
            "digitalbrain.surface", metrics.INSTRUMENTS["http.server.request.duration"].attributes
        )
        # A small closed set, so a fixed label rather than a value per call.
        self.assertLessEqual(len(usage_surface.ROUTE_SURFACES), 8)

    def test_the_request_metric_carries_the_routes_surface(self):
        recorded = []
        middleware = telemetry.TelemetryMiddleware(lambda request: MagicMock(
            status_code=200, streaming=False))
        request = MagicMock(method="POST", request_id="r")
        request.resolver_match = resolve(reverse("api-mcp", args=["app"]))
        with patch.object(telemetry, "enabled", return_value=True), patch.object(
            metrics, "record", side_effect=lambda name, value, **labels: recorded.append(labels)
        ):
            middleware(request)
        self.assertEqual(recorded[0]["surface"], "mcp")


@override_settings(**SETTINGS)
class ConsoleTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)

    def test_platform_administrators_see_use_by_surface(self):
        UsageCount.objects.create(
            day=timezone.localdate(),
            application=self.app,
            surface="mcp",
            action="tool_call",
            count=7,
        )
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        page = self.client.get(reverse("platform-operations"))
        self.assertContains(page, "Use by surface, last 30 days")
        self.assertContains(page, "<strong>MCP (IDE and agents)</strong>", html=True)
        self.assertContains(page, "<td>7</td>", html=True)
        # Counts only: the console opens no application and names none here.
        self.assertNotContains(page, self.app.name)

    def test_nobody_else_sees_it(self):
        UsageCount.objects.create(
            day=timezone.localdate(),
            application=self.app,
            surface="mcp",
            action="tool_call",
            count=7,
        )
        for user in (self.owner, self.viewer):
            with self.subTest(user=user.username):
                self.client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
                response = self.client.get(reverse("platform-operations"))
                self.assertIn(response.status_code, {403, 404})
                self.assertNotContains(response, "Use by surface", status_code=response.status_code)
