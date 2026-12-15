"""Jira and ServiceNow connectors, and connector management generally.

The security shape that matters here: GitHub's host is hard-coded, but Jira and
ServiceNow take a base URL from the person configuring them. Every outbound call
therefore has to go through the hardened fetcher, or a connector becomes a way to
make the server request whatever it can reach.
"""

import json
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from platform_core.connector_kinds import (
    KINDS,
    JiraForm,
    ServiceNowForm,
    adf_text,
    jira_records,
    servicenow_records,
)
from platform_core.connectors import sync
from platform_core.models import AuditEvent, Connector, KnowledgeEntry
from platform_core.workbench import add_knowledge

from . import test_documents

SETTINGS = dict(
    DOCUMENT_AUTO_CONVERT=False,
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)


class InstanceUrlTests(SimpleTestCase):
    """A base URL is user input, so it is validated like any other link."""

    def test_internal_and_non_https_targets_are_refused(self):
        for value in (
            "http://localhost:8000",
            "https://127.0.0.1",
            "https://169.254.169.254",
            "http://jira.example.com",
            "ftp://jira.example.com",
            "https://localhost",
        ):
            with self.subTest(url=value):
                self.assertFalse(
                    JiraForm({"base_url": value, "auth": "datacenter"}).is_valid(),
                    f"{value} should not be accepted",
                )

    def test_a_real_site_is_accepted_and_normalised(self):
        form = JiraForm(
            {
                "base_url": "https://team.atlassian.net/secure/Dashboard.jspa",
                "auth": "cloud",
                "account_email": "bot@example.com",
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["base_url"], "https://team.atlassian.net")

    def test_jira_cloud_requires_the_email_its_token_belongs_to(self):
        form = JiraForm({"base_url": "https://team.atlassian.net", "auth": "cloud"})
        self.assertFalse(form.is_valid())

    def test_data_centre_needs_no_email(self):
        form = JiraForm({"base_url": "https://jira.example.com", "auth": "datacenter"})
        self.assertTrue(form.is_valid(), form.errors)

    def test_servicenow_table_and_field_names_are_constrained(self):
        base = {
            "base_url": "https://acme.service-now.com",
            "auth": "basic",
            "identity": "svc",
            "title_field": "short_description",
            "body_field": "description",
        }
        self.assertTrue(ServiceNowForm({**base, "table": "incident"}).is_valid())
        for bad in ("incident;drop", "../secret", "Incident", "incident table"):
            with self.subTest(table=bad):
                self.assertFalse(ServiceNowForm({**base, "table": bad}).is_valid())

    def test_servicenow_group_names_are_normalized_and_incident_only(self):
        base = {
            "base_url": "https://acme.service-now.com",
            "auth": "basic",
            "identity": "svc",
            "table": "incident",
            "title_field": "short_description",
            "body_field": "description",
        }
        form = ServiceNowForm(
            {**base, "assignment_groups": "App Support, Database Ops\napp support"}
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["assignment_groups"], "App Support\nDatabase Ops")
        self.assertFalse(
            ServiceNowForm(
                {**base, "table": "problem", "assignment_groups": "App Support"}
            ).is_valid()
        )
        self.assertFalse(
            ServiceNowForm({**base, "assignment_groups": "App Support^NQactive=true"}).is_valid()
        )


class AdapterMappingTests(SimpleTestCase):
    """Records map to knowledge without trusting the shape of what came back."""

    def test_jira_flattens_rich_text_and_builds_a_browse_link(self):
        payload = {
            "issues": [
                {
                    "key": "OPS-12",
                    "fields": {
                        "summary": "Queue backlog",
                        "description": {
                            "type": "doc",
                            "content": [
                                {
                                    "type": "paragraph",
                                    "content": [{"type": "text", "text": "Queue Beta is full."}],
                                }
                            ],
                        },
                    },
                }
            ]
        }
        with patch("platform_core.connector_kinds.api_json", return_value=payload):
            records = jira_records(
                {"base_url": "https://team.atlassian.net", "auth": "datacenter"}, "tok"
            )
        self.assertEqual(records[0].external_id, "OPS-12")
        self.assertEqual(records[0].title, "Queue backlog")
        self.assertIn("Queue Beta is full.", records[0].body)
        self.assertEqual(records[0].url, "https://team.atlassian.net/browse/OPS-12")

    def test_jira_uses_the_search_endpoint_cloud_still_has(self):
        """Jira Cloud removed /rest/api/3/search in 2025 and answers it with 410.
        A live import against Cloud failed outright until this moved."""
        calls = []

        def record(url, headers, *, label):
            calls.append(url)
            return {"issues": []}

        with patch("platform_core.connector_kinds.api_json", side_effect=record):
            jira_records({"base_url": "https://team.atlassian.net", "auth": "datacenter"}, "tok")
        searches = [url for url in calls if "/search" in url]
        self.assertEqual(len(searches), 1)
        self.assertIn("/rest/api/3/search/jql?", searches[0])

    def test_jira_falls_back_when_an_instance_lacks_that_endpoint(self):
        """Data Center serves the old endpoint and has no /search/jql."""
        calls = []

        def record(url, headers, *, label):
            calls.append(url)
            if "/search/jql" in url:
                gone = ValidationError("Jira: gone")
                gone.http_status = 410
                raise gone
            return {"issues": []}

        with patch("platform_core.connector_kinds.api_json", side_effect=record):
            jira_records({"base_url": "https://team.atlassian.net", "auth": "datacenter"}, "tok")
        searches = [url for url in calls if "/search" in url]
        self.assertEqual(len(searches), 2)
        self.assertIn("/rest/api/3/search?", searches[1])

    def test_a_rejected_credential_is_reported_rather_than_retried(self):
        """Only "that endpoint is not here" earns a second request. Retrying a
        401 against the removed endpoint would report 410 and hide the real cause."""
        calls = []

        def record(url, headers, *, label):
            calls.append(url)
            refused = ValidationError("Jira: 401")
            refused.http_status = 401
            raise refused

        with patch("platform_core.connector_kinds.api_json", side_effect=record):
            with self.assertRaises(ValidationError):
                jira_records({"base_url": "https://team.atlassian.net", "auth": "cloud",
                              "account_email": "a@b.com"}, "tok")
        self.assertEqual(len(calls), 1)

    def test_an_empty_search_with_a_rejected_token_fails_instead_of_importing_nothing(self):
        """Jira Cloud runs a search with a revoked token anonymously and answers
        200 with no issues. That used to import nothing and report success."""

        def record(url, headers, *, label):
            if "/myself" in url:
                refused = ValidationError("Jira: 401")
                refused.http_status = 401
                raise refused
            return {"issues": []}

        with patch("platform_core.connector_kinds.api_json", side_effect=record):
            with self.assertRaises(ValidationError) as raised:
                jira_records({"base_url": "https://team.atlassian.net", "auth": "cloud",
                              "account_email": "a@b.com"}, "expired")
        self.assertIn("rejected the credential", " ".join(raised.exception.messages))

    def test_an_empty_search_with_a_working_token_is_an_empty_result(self):
        calls = []

        def record(url, headers, *, label):
            calls.append(url)
            return {"accountId": "x"} if "/myself" in url else {"issues": []}

        with patch("platform_core.connector_kinds.api_json", side_effect=record):
            records = jira_records(
                {"base_url": "https://team.atlassian.net", "auth": "datacenter"}, "tok"
            )
        self.assertEqual(records, [])
        self.assertTrue(any("/rest/api/2/myself" in url for url in calls))

    def test_a_search_that_returns_issues_asks_nothing_more(self):
        calls = []

        def record(url, headers, *, label):
            calls.append(url)
            return {"issues": [{"key": "OPS-1", "fields": {"summary": "One"}}]}

        with patch("platform_core.connector_kinds.api_json", side_effect=record):
            jira_records({"base_url": "https://team.atlassian.net", "auth": "datacenter"}, "tok")
        self.assertEqual(len(calls), 1)


    def test_cloud_follows_next_page_tokens_to_the_last_page(self):
        """An import used to stop at the first hundred issues, whatever matched."""
        calls = []

        def record(url, headers, *, label):
            calls.append(url)
            token = parse_qs(urlsplit(url).query).get("nextPageToken", [""])[0]
            page = int(token or 0)
            issues = [{"key": f"OPS-{page * 2 + n}", "fields": {"summary": "x"}} for n in (1, 2)]
            if page == 2:
                return {"issues": issues, "isLast": True}
            return {"issues": issues, "nextPageToken": str(page + 1), "isLast": False}

        with patch("platform_core.connector_kinds.api_json", side_effect=record):
            records = jira_records({"base_url": "https://team.atlassian.net", "auth": "cloud",
                                    "account_email": "a@b.com"}, "tok")
        self.assertEqual([r.external_id for r in records],
                         ["OPS-1", "OPS-2", "OPS-3", "OPS-4", "OPS-5", "OPS-6"])
        self.assertTrue(records.complete)
        self.assertEqual(len(calls), 3)
        self.assertTrue(all("/rest/api/3/search/jql?" in url for url in calls))
        self.assertIn("jql=", calls[1], "every page repeats the filter")

    def test_data_center_pages_by_offset_against_the_total(self):
        calls = []

        def record(url, headers, *, label):
            calls.append(url)
            if "/search/jql" in url:
                gone = ValidationError("Jira: gone")
                gone.http_status = 404
                raise gone
            start = int(parse_qs(urlsplit(url).query).get("startAt", ["0"])[0])
            keys = [f"OPS-{n}" for n in range(1, 6)][start:start + 2]
            return {"issues": [{"key": k, "fields": {"summary": k}} for k in keys],
                    "startAt": start, "total": 5}

        with patch("platform_core.connector_kinds.api_json", side_effect=record):
            records = jira_records(
                {"base_url": "https://team.atlassian.net", "auth": "datacenter"}, "tok"
            )
        self.assertEqual(len(records), 5)
        self.assertTrue(records.complete)
        searches = [url for url in calls if "/rest/api/3/search?" in url]
        self.assertEqual(len(searches), 3, "the removed endpoint is asked once, not per page")
        self.assertIn("startAt=4", searches[2])

    def test_an_issue_moved_onto_a_later_page_is_taken_once(self):
        """Offset paging shifts when a ticket is updated mid-import."""
        pages = [
            {"issues": [{"key": "OPS-1", "fields": {}}, {"key": "OPS-2", "fields": {}}],
             "nextPageToken": "b"},
            {"issues": [{"key": "OPS-2", "fields": {}}, {"key": "OPS-3", "fields": {}}],
             "isLast": True},
        ]
        with patch("platform_core.connector_kinds.api_json", side_effect=pages):
            records = jira_records({"base_url": "https://team.atlassian.net", "auth": "cloud",
                                    "account_email": "a@b.com"}, "tok")
        self.assertEqual([r.external_id for r in records], ["OPS-1", "OPS-2", "OPS-3"])

    def test_reading_stops_at_the_page_cap_and_says_the_result_is_incomplete(self):
        from platform_core.connector_kinds import MAX_PAGES

        calls = []

        def record(url, headers, *, label):
            calls.append(url)
            n = len(calls)
            return {"issues": [{"key": f"OPS-{n}", "fields": {}}], "nextPageToken": str(n)}

        with patch("platform_core.connector_kinds.api_json", side_effect=record):
            records = jira_records({"base_url": "https://team.atlassian.net", "auth": "cloud",
                                    "account_email": "a@b.com"}, "tok")
        self.assertEqual(len(calls), MAX_PAGES)
        self.assertEqual(len(records), MAX_PAGES)
        self.assertFalse(records.complete)

    def test_a_malformed_later_page_fails_the_whole_import(self):
        pages = [
            {"issues": [{"key": "OPS-1", "fields": {}}], "nextPageToken": "b"},
            {"issues": "nope"},
        ]
        with patch("platform_core.connector_kinds.api_json", side_effect=pages):
            with self.assertRaises(ValidationError):
                jira_records({"base_url": "https://team.atlassian.net", "auth": "cloud",
                              "account_email": "a@b.com"}, "tok")

    def test_deeply_nested_rich_text_terminates(self):
        node = {"type": "text", "text": "deep"}
        for _ in range(40):
            node = {"type": "paragraph", "content": [node]}
        self.assertIsInstance(adf_text(node), str)

    def test_jira_rejects_a_malformed_issue_rather_than_importing_it(self):
        with patch("platform_core.connector_kinds.api_json", return_value={"issues": [{"k": 1}]}):
            with self.assertRaises(ValidationError):
                jira_records({"base_url": "https://team.atlassian.net", "auth": "datacenter"}, "t")

    def test_servicenow_maps_configured_fields(self):
        payload = {
            "result": [
                {
                    "sys_id": "abc123",
                    "number": "INC0001",
                    "short_description": "Node down",
                    "description": "NODE1 is unreachable.",
                }
            ]
        }
        with patch("platform_core.connector_kinds.api_json", return_value=payload):
            records = servicenow_records(
                {
                    "base_url": "https://acme.service-now.com",
                    "auth": "basic",
                    "identity": "svc",
                    "table": "incident",
                    "title_field": "short_description",
                    "body_field": "description",
                },
                "password",
            )
        self.assertEqual(records[0].title, "Node down")
        self.assertIn("NODE1 is unreachable.", records[0].body)
        self.assertIn("abc123", records[0].url)

    def test_servicenow_filters_incidents_by_configured_groups(self):
        config = {
            "base_url": "https://acme.service-now.com",
            "auth": "basic",
            "identity": "svc",
            "table": "incident",
            "query": "active=true^ORDERBYDESCsys_updated_on",
            "assignment_groups": "App Support\nDatabase Ops",
        }
        rows = [
            {"sys_id": "1", "assignment_group": "App Support"},
            {"sys_id": "2", "assignment_group": "Other Team"},
            {"sys_id": "3", "assignment_group": {"display_value": "database ops", "value": "id"}},
            {"sys_id": "4"},
        ]
        with patch("platform_core.connector_kinds.api_json", return_value={"result": rows}) as api:
            records = servicenow_records(config, "password")
        params = parse_qs(urlsplit(api.call_args.args[0]).query)
        self.assertEqual(
            params["sysparm_query"],
            [
                "assignment_group.nameINApp Support,Database Ops"
                "^active=true^ORDERBYDESCsys_updated_on"
            ],
        )
        self.assertIn("assignment_group", params["sysparm_fields"][0])
        self.assertEqual([record.external_id for record in records], ["1", "3"])

    def test_servicenow_oauth_exchanges_the_secret_for_a_token(self):
        exchanged = {}

        def fake_fetch(url, **kwargs):
            exchanged["url"] = url
            exchanged["body"] = kwargs.get("body")
            exchanged["method"] = kwargs.get("method")
            return json.dumps({"access_token": "issued"}).encode(), "application/json", "", url

        config = {
            "base_url": "https://acme.service-now.com",
            "auth": "oauth",
            "identity": "client-id",
            "table": "incident",
            "title_field": "short_description",
            "body_field": "description",
        }
        with patch("platform_core.connector_kinds.fetch", side_effect=fake_fetch):
            with patch(
                "platform_core.connector_kinds.api_json", return_value={"result": []}
            ) as api:
                servicenow_records(config, "client-secret")
        self.assertEqual(exchanged["method"], "POST")
        self.assertIn("oauth_token.do", exchanged["url"])
        self.assertIn(b"grant_type=client_credentials", exchanged["body"])
        # The issued token, not the client secret, is what reaches the table API.
        self.assertEqual(api.call_args.args[1]["Authorization"], "Bearer issued")

    def test_servicenow_refuses_a_sign_in_that_returns_no_token(self):
        with patch(
            "platform_core.connector_kinds.fetch",
            return_value=(b"{}", "application/json", "", "https://x"),
        ):
            with self.assertRaises(ValidationError):
                servicenow_records(
                    {
                        "base_url": "https://acme.service-now.com",
                        "auth": "oauth",
                        "identity": "c",
                        "table": "incident",
                    },
                    "s",
                )


@override_settings(**SETTINGS)
class ConnectorManagementTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        self.url = reverse("connectors", args=[self.app.pk])
        # The Analyse form is what these tests read; whether its model has a
        # credential is test_code_factory.ModelReachableTests'.
        reachable = patch("platform_core.code_factory.model_problem", return_value=None)
        reachable.start()
        self.addCleanup(reachable.stop)

    def make(self, kind="jira", name="Ops board"):
        return Connector.objects.create(
            application=self.app,
            kind=kind,
            name=name,
            config={"base_url": "https://team.atlassian.net", "auth": "datacenter"},
            # Classified: these tests are about importing, not sharing (A3).
            shared_approved_at=timezone.now(),
        )

    def test_several_connectors_can_exist_for_one_application(self):
        """The model used to be one-to-one, which made this impossible."""
        self.make("jira", "Ops board")
        self.make("servicenow", "Incidents")
        self.make("github", "Repo")
        self.assertEqual(Connector.objects.filter(application=self.app).count(), 3)
        response = self.client.get(self.url)
        for name in ("Ops board", "Incidents", "Repo"):
            self.assertContains(response, name)

    def test_the_list_is_owner_only(self):
        self.client.force_login(self.viewer, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_a_connector_can_be_disabled_and_enabled(self):
        connector = self.make()
        self.client.post(self.url, {"action": "disable", "connector": connector.pk})
        connector.refresh_from_db()
        self.assertFalse(connector.enabled)
        self.client.post(self.url, {"action": "enable", "connector": connector.pk})
        connector.refresh_from_db()
        self.assertTrue(connector.enabled)

    def test_removing_a_connector_keeps_the_knowledge_it_imported(self):
        connector = self.make()
        from platform_core.workbench import add_knowledge

        add_knowledge(self.owner, self.app.pk, "Imported", "Body", source="https://x/1")
        self.client.post(self.url, {"action": "delete", "connector": connector.pk})
        self.assertFalse(Connector.objects.filter(pk=connector.pk).exists())
        self.assertTrue(KnowledgeEntry.objects.filter(title="Imported").exists())

    def test_a_disabled_connector_refuses_to_import(self):
        connector = self.make()
        connector.enabled = False
        connector.save(update_fields=["enabled"])
        with self.assertRaises(ValidationError):
            sync(self.owner, connector.pk, self.app.pk)

    def test_a_kind_that_needs_a_credential_says_so_rather_than_calling_out(self):
        connector = self.make()
        with patch("platform_core.connectors.credential", return_value=""):
            with patch("platform_core.connector_kinds.api_json") as api:
                with self.assertRaises(ValidationError) as raised:
                    sync(self.owner, connector.pk, self.app.pk)
        api.assert_not_called()
        self.assertIn(f"jira_{self.app.pk}", " ".join(raised.exception.messages))

    def test_a_failure_is_recorded_on_the_row_for_the_list_to_show(self):
        connector = self.make()
        with patch("platform_core.connectors.credential", return_value="tok"):
            with patch(
                "platform_core.connector_kinds.api_json",
                side_effect=ValidationError("Jira: that host is not reachable."),
            ):
                with self.assertRaises(ValidationError):
                    sync(self.owner, connector.pk, self.app.pk)
        connector.refresh_from_db()
        self.assertEqual(connector.last_status, "failed")
        self.assertIn("not reachable", connector.last_error)

    def test_an_expired_jira_token_marks_the_connector_failed(self):
        """What a revoked token looked like before: status ok, nothing imported."""
        connector = self.make()

        def anonymous(url, headers, *, label):
            if "/myself" in url:
                refused = ValidationError("Jira: 401")
                refused.http_status = 401
                raise refused
            return {"issues": []}

        with patch("platform_core.connectors.credential", return_value="expired"):
            with patch("platform_core.connector_kinds.api_json", side_effect=anonymous):
                with self.assertRaises(ValidationError):
                    sync(self.owner, connector.pk, self.app.pk)
        connector.refresh_from_db()
        self.assertEqual(connector.last_status, "failed")
        self.assertIn("rejected the credential", connector.last_error)

    def test_an_empty_jira_filter_is_shown_as_no_records(self):
        connector = self.make()

        def empty(url, headers, *, label):
            return {"accountId": "x"} if "/myself" in url else {"issues": []}

        with patch("platform_core.connectors.credential", return_value="tok"):
            with patch("platform_core.connector_kinds.api_json", side_effect=empty):
                self.assertEqual(sync(self.owner, connector.pk, self.app.pk), 0)
        connector.refresh_from_db()
        self.assertEqual(connector.last_status, "empty")
        self.assertIn("JQL", connector.last_error)

    def test_a_viewer_cannot_import(self):
        connector = self.make()
        with self.assertRaises(PermissionDenied):
            sync(self.viewer, connector.pk, self.app.pk)

    def test_a_successful_import_records_its_outcome(self):
        connector = self.make()
        payload = {
            "issues": [
                {
                    "key": "OPS-1",
                    "fields": {"summary": "Queue full", "description": "Beta is full."},
                }
            ]
        }
        with patch("platform_core.connectors.credential", return_value="tok"):
            with patch("platform_core.connector_kinds.api_json", return_value=payload):
                self.assertEqual(sync(self.owner, connector.pk, self.app.pk), 1)
        connector.refresh_from_db()
        self.assertEqual(connector.last_status, "ok")
        self.assertEqual(connector.last_count, 1)
        self.assertIsNotNone(connector.last_synced_at)

    def test_empty_servicenow_result_is_visible_and_cannot_prune_knowledge(self):
        connector = Connector.objects.create(
            application=self.app,
            kind="servicenow",
            name="Incidents",
            shared_approved_at=timezone.now(),
            config={
                "base_url": "https://acme.service-now.com",
                "auth": "basic",
                "identity": "svc",
                "table": "incident",
                "assignment_groups": "Database",
            },
            prune_missing=True,
        )
        existing = add_knowledge(
            self.owner,
            self.app.pk,
            "Earlier incident",
            "Body",
            source=(
                "https://acme.service-now.com/nav_to.do?uri=incident.do%3Fsys_id%3Dold"
            ),
        )
        with patch("platform_core.connectors.credential", return_value="password"):
            with patch("platform_core.connector_kinds.api_json", return_value={"result": []}):
                response = self.client.post(
                    self.url, {"action": "sync", "connector": connector.pk}, follow=True
                )
        connector.refresh_from_db()
        self.assertEqual(connector.last_status, "empty")
        self.assertEqual(connector.last_count, 0)
        self.assertIn("no records", connector.last_error)
        self.assertContains(response, "No records")
        self.assertTrue(KnowledgeEntry.objects.get(pk=existing.pk).active)

    def test_the_form_saves_a_connector(self):
        """Every existing test built rows through the ORM, so nothing exercised
        the form - and `full_clean` rejected every one of them, for every kind,
        because `last_synced_at` was null on a connector that had never run."""
        response = self.client.post(
            reverse("connector-new", args=[self.app.pk]) + "?kind=jira",
            {
                "name": "CARE board",
                "base_url": "https://team.atlassian.net",
                "auth": "cloud",
                "account_email": "ops@example.com",
                "jql": "project = CARE ORDER BY updated DESC",
            },
        )
        self.assertRedirects(response, self.url)
        saved = Connector.objects.get(application=self.app, name="CARE board")
        self.assertEqual(saved.kind, "jira")
        self.assertEqual(saved.config["base_url"], "https://team.atlassian.net")
        self.assertEqual(saved.config["account_email"], "ops@example.com")
        self.assertIsNone(saved.last_synced_at)

    def test_servicenow_form_saves_assignment_groups(self):
        response = self.client.post(
            reverse("connector-new", args=[self.app.pk]) + "?kind=servicenow",
            {
                "name": "Care incidents",
                "base_url": "https://acme.service-now.com",
                "auth": "basic",
                "identity": "svc",
                "table": "incident",
                "title_field": "short_description",
                "body_field": "description",
                "assignment_groups": "App Support, Database Ops",
            },
        )
        self.assertRedirects(response, self.url)
        saved = Connector.objects.get(application=self.app, name="Care incidents")
        self.assertEqual(saved.config["assignment_groups"], "App Support\nDatabase Ops")

    def test_the_form_edits_a_connector_in_place(self):
        connector = self.make()
        response = self.client.post(
            reverse("connector-edit", args=[self.app.pk, connector.pk]),
            {
                "name": "Ops board",
                "base_url": "https://team.atlassian.net",
                "auth": "datacenter",
                "jql": "project = OPS",
            },
        )
        self.assertRedirects(response, self.url)
        connector.refresh_from_db()
        self.assertEqual(connector.config["jql"], "project = OPS")
        self.assertEqual(Connector.objects.filter(application=self.app).count(), 1)

    def test_a_duplicate_name_is_reported_rather_than_raised(self):
        """The model's uniqueness check is the one path that reaches the error
        branch, which read `messages` as a dictionary and raised instead."""
        self.make("jira", "Ops board")
        response = self.client.post(
            reverse("connector-new", args=[self.app.pk]) + "?kind=jira",
            {
                "name": "Ops board",
                "base_url": "https://team.atlassian.net",
                "auth": "datacenter",
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Connector.objects.filter(application=self.app).count(), 1)
        self.assertContains(response, "already exists")

    def test_a_status_change_is_imported_as_a_change(self):
        """The defect this closes: status was never fetched, so the stored text
        was identical after a transition and sync imported nothing. A board could
        be synced all day and never show that a ticket had been fixed."""
        connector = self.make()

        def board(status):
            return {
                "issues": [
                    {
                        "key": "OPS-1",
                        "fields": {
                            "summary": "Queue full",
                            "description": "Beta is full.",
                            "status": {"name": status},
                            "issuetype": {"name": "Bug"},
                        },
                    }
                ]
            }

        with patch("platform_core.connectors.credential", return_value="tok"):
            with patch("platform_core.connector_kinds.api_json", return_value=board("To Do")):
                self.assertEqual(sync(self.owner, connector.pk, self.app.pk), 1)
            with patch("platform_core.connector_kinds.api_json", return_value=board("To Do")):
                self.assertEqual(sync(self.owner, connector.pk, self.app.pk), 0)
            with patch("platform_core.connector_kinds.api_json", return_value=board("Done")):
                self.assertEqual(sync(self.owner, connector.pk, self.app.pk), 1)
        current = KnowledgeEntry.objects.get(
            application=self.app, source__endswith="/browse/OPS-1", active=True
        )
        self.assertIn("Status: Done", current.content)
        self.assertIn("Type: Bug", current.content)
        self.assertIn("Beta is full.", current.content)

    def test_a_vanished_record_is_retired_only_when_pruning_is_asked_for(self):
        connector = self.make()
        both = {
            "issues": [
                {"key": "OPS-1", "fields": {"summary": "One", "description": "a"}},
                {"key": "OPS-2", "fields": {"summary": "Two", "description": "b"}},
            ]
        }
        one = {"issues": [{"key": "OPS-1", "fields": {"summary": "One", "description": "a"}}]}
        with patch("platform_core.connectors.credential", return_value="tok"):
            with patch("platform_core.connector_kinds.api_json", return_value=both):
                sync(self.owner, connector.pk, self.app.pk)
            self.assertEqual(self.active_count(), 2)
            # Off by default: absence is not deletion under a narrowing filter.
            with patch("platform_core.connector_kinds.api_json", return_value=one):
                sync(self.owner, connector.pk, self.app.pk)
            self.assertEqual(self.active_count(), 2)
            Connector.objects.filter(pk=connector.pk).update(prune_missing=True)
            with patch("platform_core.connector_kinds.api_json", return_value=one):
                sync(self.owner, connector.pk, self.app.pk)
        self.assertEqual(self.active_count(), 1)
        # Retired, not deleted: the row stays for plan hashes and audit evidence.
        self.assertTrue(
            KnowledgeEntry.objects.filter(source__endswith="/browse/OPS-2", active=False).exists()
        )

    def test_pruning_stands_down_when_a_second_connector_shares_the_site(self):
        """Two connectors onto one Jira with different filters would otherwise
        retire each other's imports, each correctly finding the records absent
        from its own results."""
        first = self.make("jira", "Ops board")
        Connector.objects.filter(pk=first.pk).update(prune_missing=True)
        self.make("jira", "Security board")
        with patch("platform_core.connectors.credential", return_value="tok"):
            with patch(
                "platform_core.connector_kinds.api_json",
                return_value={"issues": [{"key": "OPS-1", "fields": {"summary": "One"}}]},
            ):
                sync(self.owner, first.pk, self.app.pk)
            add_knowledge(
                self.owner, self.app.pk, "Other", "Body",
                source="https://team.atlassian.net/browse/SEC-9",
            )
            with patch(
                "platform_core.connector_kinds.api_json",
                return_value={"issues": [{"key": "OPS-1", "fields": {"summary": "One"}}]},
            ):
                sync(self.owner, Connector.objects.get(pk=first.pk).pk, self.app.pk)
        self.assertTrue(
            KnowledgeEntry.objects.filter(source__endswith="/browse/SEC-9", active=True).exists()
        )

    def test_a_full_page_is_never_treated_as_a_complete_answer(self):
        """At the cap the result is a page, not the whole set, so everything
        past it would look deleted."""
        from platform_core.connector_kinds import KINDS, MAX_RECORDS, Record

        connector = self.make()
        Connector.objects.filter(pk=connector.pk).update(prune_missing=True)
        connector.refresh_from_db()
        add_knowledge(
            self.owner, self.app.pk, "Old", "Body",
            source="https://team.atlassian.net/browse/OPS-999",
        )
        page = [
            Record(str(n), f"Issue {n}", "b", f"https://team.atlassian.net/browse/OPS-{n}")
            for n in range(MAX_RECORDS)
        ]
        from platform_core.connectors import prune

        self.assertEqual(prune(connector, self.app, KINDS["jira"], page), 0)
        self.assertTrue(
            KnowledgeEntry.objects.filter(source__endswith="/browse/OPS-999", active=True).exists()
        )

    def test_a_paged_answer_read_to_the_end_may_prune_past_one_page(self):
        """Paging is what lets a board larger than one page be pruned at all, and
        a page cap that stopped reading must still prune nothing."""
        from platform_core.connector_kinds import KINDS, MAX_RECORDS, Page, Record
        from platform_core.connectors import prune

        connector = self.make()
        Connector.objects.filter(pk=connector.pk).update(prune_missing=True)
        connector.refresh_from_db()
        add_knowledge(
            self.owner, self.app.pk, "Old", "Body",
            source="https://team.atlassian.net/browse/OPS-999",
        )
        records = [
            Record(str(n), f"Issue {n}", "b", f"https://team.atlassian.net/browse/OPS-{n}")
            for n in range(MAX_RECORDS + 20)
        ]
        jira = KINDS["jira"]
        self.assertEqual(prune(connector, self.app, jira, Page(records, complete=False)), 0)
        self.assertEqual(prune(connector, self.app, jira, Page(records, complete=True)), 1)
        self.assertFalse(
            KnowledgeEntry.objects.filter(source__endswith="/browse/OPS-999", active=True).exists()
        )

    def active_count(self):
        return KnowledgeEntry.objects.filter(
            application=self.app, active=True, source__contains="/browse/"
        ).count()

    def test_only_a_connector_whose_interval_has_elapsed_is_due(self):
        from datetime import timedelta

        from django.utils import timezone

        from platform_core.connectors import due_connector

        connector = self.make()
        self.assertIsNone(due_connector(), "manual-only connectors are never due")
        Connector.objects.filter(pk=connector.pk).update(sync_interval_minutes=60)
        self.assertIsNotNone(due_connector(), "never attempted, so due immediately")
        Connector.objects.filter(pk=connector.pk).update(last_attempt_at=timezone.now())
        self.assertIsNone(due_connector())
        Connector.objects.filter(pk=connector.pk).update(
            last_attempt_at=timezone.now() - timedelta(minutes=61)
        )
        self.assertIsNotNone(due_connector())
        Connector.objects.filter(pk=connector.pk).update(enabled=False)
        self.assertIsNone(due_connector(), "a disabled connector never runs by itself")

    def test_a_failed_attempt_waits_its_interval_rather_than_spinning(self):
        """last_attempt_at is written on both paths. Measuring the schedule from
        last_synced_at instead would retry a broken instance on every tick."""
        from platform_core.connectors import due_connector, process_next_connector

        connector = self.make()
        Connector.objects.filter(pk=connector.pk).update(
            sync_interval_minutes=60, created_by=self.owner
        )
        with patch("platform_core.connectors.credential", return_value="tok"):
            with patch(
                "platform_core.connector_kinds.api_json",
                side_effect=ValidationError("Jira: unreachable"),
            ):
                self.assertTrue(process_next_connector())
        connector.refresh_from_db()
        self.assertEqual(connector.last_status, "failed")
        self.assertIsNotNone(connector.last_attempt_at)
        self.assertIsNone(connector.last_synced_at)
        self.assertIsNone(due_connector())

    def test_a_scheduled_run_is_the_creator_run_and_stops_with_their_grant(self):
        """The property that makes unattended imports safe: no privileged
        identity exists for them. Revoking the grant stops the schedule, with no
        code that knows about schedules."""
        from platform_core.connectors import process_next_connector
        from platform_core.models import ApplicationGrant

        connector = self.make()
        Connector.objects.filter(pk=connector.pk).update(
            sync_interval_minutes=60, created_by=self.owner
        )
        payload = {"issues": [{"key": "OPS-1", "fields": {"summary": "One", "description": "a"}}]}
        with patch("platform_core.connectors.credential", return_value="tok"):
            with patch("platform_core.connector_kinds.api_json", return_value=payload):
                self.assertTrue(process_next_connector())
        connector.refresh_from_db()
        self.assertEqual(connector.last_status, "ok")
        self.assertTrue(
            KnowledgeEntry.objects.filter(source__endswith="/browse/OPS-1", active=True).exists()
        )
        # The run is attributed to the creator, not to a background identity.
        event = AuditEvent.objects.filter(action="connector.synced").latest("created_at")
        self.assertEqual(event.actor, self.owner)

        ApplicationGrant.objects.filter(application=self.app, user=self.owner).update(role="viewer")
        Connector.objects.filter(pk=connector.pk).update(last_attempt_at=None)
        with patch("platform_core.connectors.credential", return_value="tok"):
            with patch("platform_core.connector_kinds.api_json", return_value=payload):
                self.assertTrue(process_next_connector())
        connector.refresh_from_db()
        self.assertEqual(connector.last_status, "failed")
        self.assertIn("no longer owns", connector.last_error)

    def test_a_connector_whose_creator_is_gone_says_so_rather_than_escalating(self):
        from platform_core.connectors import process_next_connector

        connector = self.make()
        Connector.objects.filter(pk=connector.pk).update(
            sync_interval_minutes=60, created_by=None
        )
        self.assertTrue(process_next_connector())
        connector.refresh_from_db()
        self.assertEqual(connector.last_status, "failed")
        self.assertIn("created this connector", connector.last_error)

    def test_the_form_saves_a_schedule(self):
        response = self.client.post(
            reverse("connector-new", args=[self.app.pk]) + "?kind=jira",
            {
                "name": "Scheduled board",
                "base_url": "https://team.atlassian.net",
                "auth": "datacenter",
                "interval": "60",
                "prune": "on",
            },
        )
        self.assertRedirects(response, self.url)
        saved = Connector.objects.get(name="Scheduled board")
        self.assertEqual(saved.sync_interval_minutes, 60)
        self.assertTrue(saved.prune_missing)

    def test_an_interval_that_is_not_offered_is_read_as_manual(self):
        """The choices are a closed list; a posted value outside it must not
        become a schedule nobody selected."""
        self.client.post(
            reverse("connector-new", args=[self.app.pk]) + "?kind=jira",
            {
                "name": "Odd board",
                "base_url": "https://team.atlassian.net",
                "auth": "datacenter",
                "interval": "1",
            },
        )
        self.assertEqual(Connector.objects.get(name="Odd board").sync_interval_minutes, 0)

    def publish_a_graph(self):
        """The analyse form is only offered with a published graph behind it."""
        from django.utils import timezone

        from platform_core.models import GraphRevision

        GraphRevision.objects.create(
            application=self.app,
            number=1,
            fingerprint="f",
            published_at=timezone.now(),
            data={"nodes": [], "edges": [], "sources": []},
            quality={},
        )

    def test_the_analysis_queue_defaults_to_a_configured_connector(self):
        """"Any connector" is not a choice when one is configured - it is the
        same choice, written twice, with the wrong one preselected."""
        from platform_core.workbench import add_knowledge

        connector = self.make("jira", "Ops board")
        add_knowledge(
            self.owner, self.app.pk, "OPS-1", "A ticket",
            source="https://team.atlassian.net/browse/OPS-1",
        )
        self.publish_a_graph()
        page = self.client.get(reverse("plans", args=[self.app.pk]))
        self.assertContains(page, f'value="{connector.pk}" selected')
        self.assertNotContains(page, "Any connector")

    def test_a_second_connector_brings_back_the_any_option(self):
        from platform_core.workbench import add_knowledge

        self.make("jira", "Ops board")
        self.make("github", "Repo")
        # The section only renders when there is something to analyse.
        add_knowledge(
            self.owner, self.app.pk, "OPS-1", "A ticket",
            source="https://team.atlassian.net/browse/OPS-1",
        )
        self.publish_a_graph()
        page = self.client.get(reverse("plans", args=[self.app.pk]))
        self.assertContains(page, "Any connector")

    def test_no_ticket_to_analyse_says_why_instead_of_an_empty_page(self):
        """With a graph and no ticket the form vanished and left nothing behind."""
        from django.utils import timezone

        self.publish_a_graph()
        plans = reverse("plans", args=[self.app.pk])
        self.assertContains(self.client.get(plans), "Connect Jira or ServiceNow")
        connector = self.make("jira", "Ops board")
        self.assertContains(self.client.get(plans), "Import tickets from Ops board")
        Connector.objects.filter(pk=connector.pk).update(
            last_status="failed", last_error="Jira refused the token.",
            last_attempt_at=timezone.now(),
        )
        page = self.client.get(plans)
        self.assertContains(page, "The last import from Ops board failed")
        self.assertContains(page, "Jira refused the token.")
        self.assertContains(page, f'href="{self.url}"')
        Connector.objects.filter(pk=connector.pk).update(last_status="empty", last_error="")
        self.assertContains(self.client.get(plans), "Ops board found no tickets")

        add_knowledge(
            self.owner, self.app.pk, "OPS-1", "A ticket",
            source="https://team.atlassian.net/browse/OPS-1",
        )
        entries = KnowledgeEntry.objects.filter(application=self.app, title="OPS-1")
        entries.update(access_principals=[])
        self.assertContains(self.client.get(plans), "hidden from you by Jira")
        # The block names the switch and links the connector that has it on.
        Connector.objects.filter(pk=connector.pk).update(enforce_permissions=True)
        page = self.client.get(plans)
        self.assertContains(page, "turn off Enforce source permissions on Ops board")
        edit = reverse("connector-edit", args=[self.app.pk, connector.pk])
        self.assertContains(page, f'href="{edit}"')
        # Turning it off makes the tickets visible at once, with no import.
        from platform_core.permissions import enforce

        connector.refresh_from_db()
        enforce(connector, self.app, False)
        self.assertNotContains(self.client.get(plans), "hidden from you by Jira")
        entries.update(access_principals=[])
        entries.update(sensitivity="restricted")
        self.assertContains(self.client.get(plans), "Every imported ticket is restricted")
        entries.update(sensitivity="standard", access_principals=None)
        page = self.client.get(plans)
        self.assertContains(page, 'id="run-ticket"')
        self.assertNotContains(page, "Before an imported ticket can be analysed")

    def test_only_an_owner_is_sent_to_the_connectors_screen(self):
        from platform_core.models import ApplicationGrant, OrganizationMember, User

        self.publish_a_graph()
        contributor = User.objects.create_user("contributor")
        OrganizationMember.objects.create(
            organization=self.app.product.portfolio.organization, user=contributor
        )
        ApplicationGrant.objects.create(application=self.app, user=contributor, role="contributor")
        self.client.force_login(contributor, backend="django.contrib.auth.backends.ModelBackend")
        page = self.client.get(reverse("plans", args=[self.app.pk]))
        self.assertContains(page, "Connect Jira or ServiceNow")
        self.assertContains(page, "An owner can do this.")
        self.assertNotContains(page, f'href="{self.url}"')

    def test_one_definition_of_a_connector_url_prefix(self):
        """`code_factory.connector_prefix` and `Kind.namespace` had drifted: the
        first returned a Jira site's base URL where records carry /browse/."""
        from platform_core.code_factory import connector_prefix

        connector = self.make("jira", "Ops board")
        self.assertEqual(
            connector_prefix(connector), KINDS["jira"].namespace(connector.config)
        )
        self.assertTrue(connector_prefix(connector).endswith("/browse/"))

    def test_every_registered_kind_declares_a_usable_icon(self):
        from platform_core.templatetags.icons import ICONS

        for kind in KINDS.values():
            self.assertIn(kind.icon, ICONS, f"{kind.key} names an icon that does not exist")

    def test_each_kind_carries_its_own_mark_rather_than_a_shared_one(self):
        """A generic icon on every row makes the list harder to scan, not easier."""
        marks = [kind.icon for kind in KINDS.values()]
        self.assertEqual(len(marks), len(set(marks)))

    def test_systems_are_named_as_themselves(self):
        """The list already has a column for what was imported; the name is the system.

        A system's own name may have a space in it - Azure Automation is called
        that - so the check is for words describing the import, not for spaces.
        """
        self.assertEqual(
            [k.label for k in KINDS.values()],
            [
                "GitHub",
                "Jira",
                "ServiceNow",
                "Ansible AWX",
                "Rundeck",
                "Azure Automation",
                "Automation list",
            ],
        )
        for kind in KINDS.values():
            for word in ("issues", "tickets", "records", "jobs", "runbooks"):
                self.assertNotIn(word, kind.label.casefold())
            self.assertTrue(kind.summary, f"{kind.key} has no summary for its card")

    def test_the_model_and_the_registry_agree_on_names(self):
        from platform_core.models import CONNECTOR_KINDS

        self.assertEqual(
            dict(CONNECTOR_KINDS), {key: kind.label for key, kind in KINDS.items()}
        )

    def test_a_filled_mark_is_not_rendered_as_an_outline(self):
        from django.template import Context, Template

        from platform_core.templatetags.icons import FILLED

        markup = Template('{% load icons %}{% icon "github" %}').render(Context())
        self.assertIn("github", FILLED)
        self.assertIn('fill="currentColor"', markup)
        self.assertIn('stroke="none"', markup)
        stroked = Template('{% load icons %}{% icon "jira" %}').render(Context())
        self.assertIn('fill="none"', stroked)
