"""Knowledge → Automations: imported automations listed as automations, apart from documents."""

import hashlib

from django.test import TestCase, override_settings
from django.urls import reverse

from platform_core.automation_library import automation_entries
from platform_core.connector_kinds import incident_header
from platform_core.models import ApplicationFeature, KnowledgeEntry
from platform_core.ops_graph import automation_queryset

from . import test_documents
from .test_ticket_quality import SETTINGS


def automation(name, platform, ci, risk, approval, service="CAREPATH_OPS"):
    """An automation as the connectors store one: title, then the header they
    write, which leaves out a field with no value."""
    fields = [("Type", "Automation"), ("Number", f"{platform} {name.lower()}"),
              ("Platform", platform), ("CI", ci), ("Service", service), ("Risk", risk),
              ("Approval", approval)]
    return f"{name}\n\n{incident_header(fields)}\n\nWhat {name.lower()} does."


@override_settings(**SETTINGS)
class AutomationLibraryTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)

    def entry(self, title, content, source, app=None, **fields):
        return KnowledgeEntry.objects.create(
            application=app or self.app, author=self.owner, title=title, content=content,
            source=source, digest=hashlib.sha256(content.encode()).hexdigest(), **fields,
        )

    def rollback(self):
        return self.entry(
            "Roll back carepath-api-green release",
            automation("Roll back carepath-api-green release", "ServiceNow Flow Designer",
                       "carepath-api-green", "high", "change advisory board"),
            "automation-list://carepath/sn-rollback-api",
        )

    def flush(self):
        return self.entry(
            "Flush consent cache",
            automation("Flush consent cache", "Azure Automation", "", "low", "not required"),
            "automation-list://carepath/az-flush-consent",
        )

    def page(self, name, query=""):
        return self.client.get(reverse(name, args=[self.app.pk]) + query)

    def tabs(self, name="documents"):
        body = self.page(name).content.decode()
        return body.split('aria-label="Knowledge views"')[1].split("</nav>")[0]

    def test_an_automation_is_what_the_operations_graph_calls_one(self):
        self.rollback()
        self.entry("Runbook", "Runbook\n\nType: Automation is mentioned here only inline.",
                   "upload://runbook")
        self.assertEqual(
            list(automation_entries(self.app).values_list("title", flat=True)),
            list(automation_queryset(self.app).values_list("title", flat=True)),
        )
        self.assertEqual(automation_entries(self.app).count(), 1)

    def test_automations_leave_documents_for_their_own_tab(self):
        self.rollback()
        self.entry("Restart guide", "Restart guide\n\nType: Knowledge article\n\nSteps.",
                   "https://acme.service-now.com/kb_view.do?sys_kb_id=1")
        documents = self.page("documents")
        self.assertContains(documents, "Restart guide")
        self.assertNotContains(documents, "Roll back carepath-api-green release")
        automations = self.page("knowledge-automations")
        self.assertContains(automations, "Roll back carepath-api-green release")
        self.assertContains(automations, "ServiceNow Flow Designer")
        self.assertContains(automations, "carepath-api-green")
        self.assertContains(automations, "Change advisory board")
        self.assertNotContains(automations, "Restart guide")

    def test_a_search_on_documents_says_where_matching_automations_went(self):
        self.rollback()
        body = self.page("documents", "?q=rollback").content.decode()
        self.assertNotIn("1 automation also matches", body)
        body = self.page("documents", "?q=carepath-api-green").content.decode()
        self.assertIn("1 automation also matches", body)
        self.assertIn(reverse("knowledge-automations", args=[self.app.pk]) + "?q=", body)

    def test_the_tab_shows_only_where_automations_were_imported(self):
        self.assertNotIn("Automations", self.tabs())
        self.rollback()
        tabs = self.tabs()
        labels = ["Documents", "Automations", "Graph", "Versions"]
        self.assertEqual(sorted(labels, key=tabs.index), labels)

    def test_a_viewer_reads_them_and_nothing_on_the_page_runs_one(self):
        self.rollback()
        self.client.force_login(self.viewer, backend="django.contrib.auth.backends.ModelBackend")
        response = self.page("knowledge-automations")
        self.assertContains(response, "Roll back carepath-api-green release")
        # The header's Sign out form is the page's only POST.
        main = response.content.decode().split('<main id="main">')[1]
        self.assertNotIn('method="post"', main)

    def test_no_grant_is_not_found_and_knowledge_off_is_refused(self):
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(self.page("knowledge-automations").status_code, 404)
        self.client.force_login(self.owner, backend="django.contrib.auth.backends.ModelBackend")
        ApplicationFeature.objects.create(application=self.app, key="knowledge", enabled=False)
        self.assertEqual(self.page("knowledge-automations").status_code, 403)

    def test_filters_and_sorting_by_risk(self):
        self.rollback()
        self.flush()
        body = self.page("knowledge-automations", "?risk=low").content.decode()
        self.assertIn("Flush consent cache", body)
        self.assertNotIn("Roll back carepath-api-green release", body)
        body = self.page("knowledge-automations", "?platform=ServiceNow+Flow+Designer")
        self.assertNotContains(body, "Flush consent cache")
        body = self.page("knowledge-automations", "?sort=risk&dir=desc").content.decode()
        self.assertLess(body.index("Roll back carepath-api-green"), body.index("Flush consent"))

    def test_another_applications_automations_are_not_listed(self):
        self.entry("Elsewhere", automation("Elsewhere", "AWX", "other-api", "low", "none"),
                   "automation-list://other/x", app=self.other)
        self.assertNotIn("Automations", self.tabs())
        self.assertNotContains(self.page("knowledge-automations"), "Elsewhere")

    def test_an_automations_page_leads_back_to_the_tab(self):
        entry = self.rollback()
        body = self.client.get(
            reverse("knowledge-detail", args=[self.app.pk, entry.pk])
        ).content.decode()
        self.assertIn("Back to automations", body)
        current = body.split('aria-label="Knowledge views"')[1].split('aria-current="page"')[1]
        self.assertTrue(current.split("</a>")[0].endswith("Automations"))
