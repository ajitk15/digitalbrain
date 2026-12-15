"""A connector imports only once an owner classified who may see what it brings in.

Tracker A3 (review 7.1): no silent fallback to a broad service account. A
connector either checks each member's access (Jira, `enforce_permissions`) or
carries an owner's audited statement that every member may see everything it
imports. ServiceNow and the other kinds cannot be restricted, and say why.
"""

import importlib
from unittest.mock import patch

from django.apps import apps as django_apps
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from platform_core import permissions
from platform_core.connectors import sync
from platform_core.models import AuditEvent, Connector, KnowledgeEntry

from . import test_documents

SITE = "https://team.atlassian.net"
SNOW = {
    "base_url": "https://acme.service-now.com",
    "auth": "basic",
    "identity": "svc",
    "table": "kb_knowledge",
    "query": "",
}


@override_settings(
    DOCUMENT_AUTO_CONVERT=False,
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
)
class SharingTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)

    def jira(self, **extra):
        return Connector.objects.create(
            application=self.app,
            kind="jira",
            name="Board",
            config={"base_url": SITE, "auth": "cloud", "account_email": "b@example.com"},
            created_by=self.owner,
            **extra,
        )

    def test_modes(self):
        self.assertEqual(permissions.sharing_mode(self.jira()), permissions.UNCLASSIFIED)
        Connector.objects.all().delete()
        self.assertEqual(
            permissions.sharing_mode(self.jira(enforce_permissions=True)), permissions.RESTRICTED
        )
        snow = Connector(kind="servicenow", enforce_permissions=True)
        # A kind that cannot check per member is never "restricted", whatever the flag says.
        self.assertEqual(permissions.sharing_mode(snow), permissions.UNCLASSIFIED)

    def test_an_unclassified_connector_reads_nothing_and_says_why(self):
        connector = self.jira()
        calls = []
        with patch("platform_core.connectors.credential", return_value="tok"), patch(
            "platform_core.connector_kinds.api_json", side_effect=lambda *a, **k: calls.append(a)
        ):
            with self.assertRaises(ValidationError) as refused:
                sync(self.owner, connector.pk, self.app.pk)
        self.assertEqual(calls, [])  # nothing was asked of Jira
        self.assertIn("not classified", " ".join(refused.exception.messages))
        connector.refresh_from_db()
        self.assertEqual(connector.last_status, "failed")
        self.assertIn("Enforce source permissions", connector.last_error)
        self.assertFalse(KnowledgeEntry.objects.filter(application=self.app).exists())
        page = self.client.get(reverse("connectors", args=[self.app.pk]))
        self.assertContains(page, "Not classified: does not import")

    def test_servicenow_cannot_be_restricted_and_explains_it(self):
        form = self.client.get(reverse("connector-new", args=[self.app.pk]) + "?kind=servicenow")
        self.assertNotContains(form, "connector-enforce")
        self.assertContains(form, "connector-shared")
        self.assertContains(form, "access-control scripts run for each user")
        self.assertContains(form, "Restricted data cannot be imported from it.")
        connector = Connector.objects.create(
            application=self.app, kind="servicenow", name="KB", config=SNOW,
            created_by=self.owner,
        )
        with patch("platform_core.connectors.credential", return_value="tok"):
            with self.assertRaises(ValidationError) as refused:
                sync(self.owner, connector.pk, self.app.pk)
        self.assertIn("one integration account", " ".join(refused.exception.messages))

    def test_approval_is_recorded_audited_and_withdrawable(self):
        data = {
            "name": "KB",
            "base_url": SNOW["base_url"],
            "auth": "basic",
            "identity": "svc",
            "table": "kb_knowledge",
            "title_field": "short_description", "body_field": "text",
            "shared": "on",
        }
        url = reverse("connector-new", args=[self.app.pk]) + "?kind=servicenow"
        self.assertEqual(self.client.post(url, data).status_code, 302)
        connector = Connector.objects.get(name="KB")
        self.assertEqual(connector.shared_approved_by, self.owner)
        self.assertEqual(permissions.sharing_mode(connector), permissions.APPLICATION)
        self.assertTrue(AuditEvent.objects.filter(action="connector.sharing_approved").exists())
        first = connector.shared_approved_at
        # Saving again keeps the original approval rather than re-dating it.
        self.client.post(reverse("connector-edit", args=[self.app.pk, connector.pk]), data)
        connector.refresh_from_db()
        self.assertEqual(connector.shared_approved_at, first)
        data.pop("shared")
        self.client.post(reverse("connector-edit", args=[self.app.pk, connector.pk]), data)
        connector.refresh_from_db()
        self.assertIsNone(connector.shared_approved_at)
        self.assertTrue(AuditEvent.objects.filter(action="connector.sharing_withdrawn").exists())

    def test_a_viewer_cannot_approve(self):
        self.client.force_login(self.viewer, backend="django.contrib.auth.backends.ModelBackend")
        response = self.client.post(
            reverse("connector-new", args=[self.app.pk]) + "?kind=servicenow",
            {"name": "KB", "base_url": SNOW["base_url"], "auth": "basic", "identity": "svc",
             "table": "kb_knowledge", "title_field": "short_description",
             "body_field": "text", "shared": "on"},
        )
        self.assertIn(response.status_code, {403, 404})
        self.assertFalse(Connector.objects.exists())

    def test_the_migration_disables_unclassified_connectors_only(self):
        from django.utils import timezone

        legacy = self.jira()
        enforcing = Connector.objects.create(
            application=self.app, kind="jira", name="Checked", config=self.jira_config(),
            enforce_permissions=True,
        )
        approved = Connector.objects.create(
            application=self.app, kind="jira", name="Shared", config=self.jira_config(),
            shared_approved_at=timezone.now(),
        )
        migration = importlib.import_module(
            "platform_core.migrations.0131_unclassified_connectors_stop"
        )
        migration.disable_unclassified(django_apps, None)
        for row, enabled in ((legacy, False), (enforcing, True), (approved, True)):
            row.refresh_from_db()
            self.assertEqual(row.enabled, enabled, row.name)
        self.assertIn("sharing classification", legacy.last_error)

    def jira_config(self):
        return {"base_url": SITE, "auth": "cloud", "account_email": "b@example.com"}
