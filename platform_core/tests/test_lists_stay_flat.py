"""A list asks the same number of questions for five rows as for thirty (Run 5, G6).

Each list narrows its sources with `only()`. A field its rows draw and it does not
name is loaded one row at a time: the incident queue ran 125 queries for a page
of fifty, and Tickets and Automations one more a row.
"""

from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from platform_core.models import Connector
from platform_core.ops_graph import ensure_current
from platform_core.workbench import add_knowledge

from . import test_documents

JIRA = "https://team.atlassian.net/browse/OPS-{}"
NOW = "https://team.service-now.com/nav_to.do?uri=incident.do%3Fsys_id%3D{}"


@override_settings(
    DOCUMENT_AUTO_CONVERT=False,
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class ListQueryTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        self.client.force_login(
            self.owner, backend="django.contrib.auth.backends.ModelBackend"
        )
        # Tickets lists what a connector of this application imported.
        Connector.objects.create(
            application=self.app, kind="jira", name="Board", created_by=self.owner,
            config={"base_url": "https://team.atlassian.net", "auth": "cloud",
                    "account_email": "board@example.com", "jql": "project = OPS"},
        )
        self.added = 0

    def add(self, rows):
        for number in range(self.added, self.added + rows):
            for title, header, source in (
                (f"Incident {number}", f"Type: Incident\nNumber: INC{number:07}\nState: New", NOW),
                (f"OPS-{number}", f"Type: Bug\nKey: OPS-{number}\nStatus: Open", JIRA),
                (f"Job {number}", "Type: Automation\nPlatform: AWX", "https://awx.test/job/{}"),
            ):
                add_knowledge(
                    self.owner, self.app.pk, title, f"{title}\n\n{header}\n\nRestart it.",
                    source=source.format(number),
                )
        self.added += rows
        ensure_current(self.app)

    def queries(self, name):
        url = reverse(name, args=[self.app.pk])
        self.client.get(url)  # what is cached once is not the list's
        with CaptureQueriesContext(connection) as asked:
            page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        return len(asked), page.content.decode()

    def test_more_rows_ask_nothing_more(self):
        names = ("serviceops", "tickets", "knowledge-automations")
        self.add(5)
        few = {name: self.queries(name)[0] for name in names}
        self.add(25)
        many = {name: self.queries(name) for name in names}
        # The rows are really there: the newest, or the last by title.
        for name, title in zip(names, ("Incident 29", "OPS-29", "Job 9"), strict=True):
            self.assertTrue(title in many[name][1], f"{title} is not on {name}")
        self.assertEqual({name: many[name][0] for name in names}, few)
