from django.template import Context, Template
from django.test import SimpleTestCase

from platform_core.source_systems import SYSTEMS, present, system_of


class SystemOfTests(SimpleTestCase):
    """Which system a record came from is read from the record, by rules."""

    def test_each_connector_is_named_from_the_address_it_recorded(self):
        cases = {
            "https://dev1.service-now.com/nav_to.do?uri=incident.do?sys_id=1": "servicenow",
            "https://snow.example.org/change_request.do?sys_id=9": "servicenow",
            "https://acme.atlassian.net/browse/CARE-401": "jira",
            "https://jira.example.org/browse/CARE-401": "jira",
            "https://github.com/acme/app/issues/7": "github",
            "https://contoso.sharepoint.com/sites/Team/spec.docx": "sharepoint",
            "https://example.org/runbook.html": "link",
            "": "manual",
        }
        for address, key in cases.items():
            with self.subTest(address=address):
                self.assertEqual(system_of(address).key, key)

    def test_an_automation_is_named_by_its_platform_line(self):
        for platform, key in (
            ("Rundeck", "rundeck"), ("AWX", "awx"), ("Azure Automation", "azure_automation"),
            ("ServiceNow Flow Designer", "servicenow"), ("Team runbooks", "automation_list"),
        ):
            with self.subTest(platform=platform):
                fields = {"Type": "Automation", "Platform": platform}
                # Its address names the launcher's host, never the platform.
                self.assertEqual(system_of("https://ops.example.org/job/1", "", fields).key, key)

    def test_a_document_is_named_by_its_origin_and_derived_text_by_its_prefix(self):
        self.assertEqual(system_of("", "upload").key, "upload")
        self.assertEqual(system_of("", "folder").key, "folder")
        self.assertEqual(system_of("https://github.com/acme/app", "github").key, "github")
        self.assertEqual(system_of("learned://change/1").key, "learned")
        self.assertEqual(system_of("code-graph://abc").key, "code")

    def test_connectors_are_listed_before_what_was_added_here(self):
        order = present([SYSTEMS["upload"], SYSTEMS["rundeck"], None, SYSTEMS["servicenow"],
                         SYSTEMS["rundeck"]])
        self.assertEqual([system.key for system in order], ["servicenow", "rundeck", "upload"])

    def test_the_logo_names_its_system_and_needs_no_style(self):
        html = Template("{% load source_logos %}{% source_logo system %}").render(
            Context({"system": SYSTEMS["jira"]})
        )
        self.assertIn('class="source-logo source-jira"', html)
        self.assertIn('aria-label="From Jira"', html)
        self.assertNotIn("style=", html)
        for system in SYSTEMS.values():
            rendered = Template("{% load source_logos %}{% source_logo system %}").render(
                Context({"system": system})
            )
            self.assertIn(f"source-{system.key}", rendered)
        self.assertEqual(
            Template("{% load source_logos %}{% source_logo none %}").render(Context({})), ""
        )
