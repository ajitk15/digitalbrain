"""A restricted source is never read or cited by AI; personal data is only suggested."""

from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from platform_core import sensitivity
from platform_core.agent_runtime.tools import NOT_FOUND, fetch_source, verify_citations
from platform_core.graph_ai import graph_citations
from platform_core.graphs import build_graph, sources_for
from platform_core.models import (
    ApplicationGrant,
    AuditEvent,
    GraphRevision,
    KnowledgeEntry,
    OrganizationMember,
    User,
)
from platform_core.sensitivity import SCAN_VERSION, category, scan, summary
from platform_core.workbench import add_knowledge, retrieve

from . import test_documents


class ScanTests(SimpleTestCase):
    def test_each_kind_is_found(self):
        found = scan(
            "Mail jane.doe@example.com or call +44 20 7946 0958. SSN 123-45-6789. "
            "Card 4111 1111 1111 1111. Date of birth: 12/04/1961."
        )
        self.assertEqual(
            found,
            {
                "email address": 1,
                "telephone number": 1,
                "social security number": 1,
                "payment card number": 1,
                "date of birth": 1,
            },
        )

    def test_versions_dates_and_non_luhn_digits_are_not_personal_data(self):
        self.assertEqual(
            scan("Release 1.0.2 shipped 2026-08-14. Order 1234 5678 9012 3456. Port 8080."), {}
        )

    def test_health_identifiers_are_found_by_their_label(self):
        found = scan(
            "MRN: RGH-0142857. Member ID: XJ4-882193. NHS number 943 476 5919. "
            "Patient name: Amara Okonjo."
        )
        self.assertEqual(
            found,
            {
                "medical record number": 1,
                "health plan member number": 1,
                # Its own kind, not also a telephone number its digits resemble.
                "NHS number": 1,
                "patient name": 1,
            },
        )

    def test_text_about_identifiers_is_not_an_identifier(self):
        self.assertEqual(
            scan("POST /patients returns 409 on a duplicate MRN. The mrn column is "
                 "validated as AAA-1234567. Every patient name is masked."),
            {},
        )

    def test_a_health_identifier_makes_it_phi_and_anything_else_pii(self):
        self.assertEqual(category({"email address": 1}), "PII")
        self.assertEqual(category({"email address": 1, "medical record number": 2}), "PHI")
        self.assertEqual(category({}), "")

    def test_a_persons_mark_raises_the_tag_and_never_lowers_it(self):
        self.assertEqual(category({}, "PII"), "PII")
        self.assertEqual(category({}, "PHI"), "PHI")
        self.assertEqual(category({"email address": 1}, "PHI"), "PHI")
        # A health identifier the scan found is PHI whatever was marked.
        self.assertEqual(category({"medical record number": 1}, "PII"), "PHI")

    def test_summary_reads_as_words(self):
        self.assertEqual(
            summary({"email address": 2, "date of birth": 1}),
            "1 date of birth, 2 email addresses",
        )


@override_settings(
    DOCUMENT_AUTO_CONVERT=False,
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class RestrictionTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        self.contributor = User.objects.create_user("contributor")
        OrganizationMember.objects.create(
            organization=self.app.product.portfolio.organization, user=self.contributor
        )
        ApplicationGrant.objects.create(
            application=self.app, user=self.contributor, role="contributor"
        )
        self.secret = add_knowledge(
            self.owner,
            self.app.pk,
            "Patient roster",
            "Consent export roster.\nJane Doe consents to export, jane.doe@example.com.",
            source="https://jira.example/browse/CARE-1",
        )
        self.public = add_knowledge(
            self.owner, self.app.pk, "Export design", "Consent export is checked first."
        )

    def restrict(self, entry=None, user=None, action="restrict"):
        self.client.force_login(
            user or self.owner, backend="django.contrib.auth.backends.ModelBackend"
        )
        return self.client.post(
            reverse("knowledge-detail", args=[self.app.pk, (entry or self.secret).pk]),
            {"action": action},
        )

    def publish(self):
        entries = list(sources_for(self.app.pk))
        data, quality = build_graph(entries, len(entries))
        GraphRevision.objects.create(
            application=self.app,
            number=1,
            fingerprint="x",
            data=data,
            quality=quality,
            published_at=timezone.now(),
        )

    def test_personal_data_is_recorded_when_added_and_shown(self):
        self.assertEqual(self.secret.personal_data, {"email address": 1})
        self.assertEqual(self.secret.sensitivity, "standard")
        response = self.client.get(reverse("knowledge-detail", args=[self.app.pk, self.secret.pk]))
        self.assertContains(response, "1 email address")
        self.assertContains(response, "personally identifiable information")

    def test_the_sources_list_tags_phi_and_pii_and_says_which(self):
        phi = add_knowledge(self.owner, self.app.pk, "Referral", "MRN: RGH-0142857 referred.")
        self.client.force_login(self.owner, backend="django.contrib.auth.backends.ModelBackend")
        response = self.client.get(reverse("documents", args=[self.app.pk]))
        self.assertContains(response, 'class="data-tag tag-pii"')
        self.assertContains(response, "<strong>PII</strong> 1 email address")
        self.assertContains(response, 'class="data-tag tag-phi"')
        self.assertContains(response, "<strong>PHI</strong> 1 medical record number")
        page = self.client.get(reverse("knowledge-detail", args=[self.app.pk, phi.pk]))
        self.assertContains(page, "protected health information")

    def test_a_restricted_source_is_out_of_search_graph_and_tools(self):
        self.publish()
        cited = {c["id"] for c in graph_citations(self.app.pk, "consent export roster")}
        self.assertIn(str(self.secret.pk), cited)
        self.assertEqual(self.restrict().status_code, 302)
        # Already-published versions stop citing it at once: no rebuild needed.
        cited = {c["id"] for c in graph_citations(self.app.pk, "consent export roster")}
        self.assertNotIn(str(self.secret.pk), cited)
        self.assertIn(str(self.public.pk), cited)
        self.assertNotIn(self.secret.pk, [e.pk for _, e, _ in retrieve(self.app, "roster")])
        self.assertNotIn(self.secret.pk, [e.pk for e in sources_for(self.app.pk)])
        scope = SimpleNamespace(user_id=self.owner.pk, app_id=self.app.pk)
        self.assertEqual(fetch_source(scope, {"source_id": str(self.secret.pk)}).text, NOT_FOUND)
        self.assertEqual(
            verify_citations(
                self.app.pk,
                [{"id": str(self.secret.pk), "quote": "Jane Doe consents to export"}],
            ),
            [],
        )
        self.assertTrue(AuditEvent.objects.filter(action="knowledge.restricted").exists())

    def test_people_can_still_read_it(self):
        self.restrict()
        response = self.client.get(reverse("knowledge-detail", args=[self.app.pk, self.secret.pk]))
        self.assertContains(response, "Restricted - never used by AI")
        self.assertContains(response, "Jane Doe")

    def test_a_contributor_restricts_but_only_an_owner_lifts_it(self):
        self.assertEqual(self.restrict(user=self.contributor).status_code, 302)
        self.assertEqual(self.restrict(user=self.contributor, action="unrestrict").status_code, 403)
        self.assertEqual(self.restrict(user=self.viewer).status_code, 403)
        self.assertEqual(self.restrict(action="unrestrict").status_code, 302)
        self.secret.refresh_from_db()
        self.assertEqual(self.secret.sensitivity, "standard")

    def test_the_next_import_of_the_same_record_stays_restricted(self):
        self.restrict()
        again = add_knowledge(
            self.owner,
            self.app.pk,
            "Patient roster",
            "Updated roster.",
            source="https://jira.example/browse/CARE-1",
        )
        self.assertEqual(again.sensitivity, "restricted")

    def test_code_factory_will_not_analyse_a_restricted_ticket(self):
        from platform_core.code_factory import start_run, ticket_choices

        self.restrict()
        self.assertNotIn(self.secret.pk, [e.pk for e in ticket_choices(self.app)])
        self.secret.refresh_from_db()
        with self.assertRaises(ValidationError):
            start_run(self.owner, self.app.pk, self.secret)

    def test_an_unknown_action_is_refused_and_archive_still_works(self):
        url = reverse("knowledge-detail", args=[self.app.pk, self.public.pk])
        self.assertEqual(self.client.post(url, {"action": "delete"}).status_code, 400)
        self.assertEqual(self.client.post(url).status_code, 302)
        self.assertFalse(KnowledgeEntry.objects.get(pk=self.public.pk).active)

    def test_the_backfill_command_only_records(self):
        KnowledgeEntry.objects.update(personal_data={})
        out = StringIO()
        call_command("scan_personal_data", stdout=out)
        self.assertIn("1 look like", out.getvalue())
        self.secret.refresh_from_db()
        self.assertEqual(self.secret.personal_data, {"email address": 1})
        self.assertEqual(self.secret.sensitivity, "standard")

    # The three gaps: incidents, older sources, what the patterns cannot see ---

    def test_a_new_source_records_which_rules_scanned_it(self):
        self.assertEqual(self.secret.personal_scanned, SCAN_VERSION)

    def test_older_sources_are_scanned_by_the_maintenance_lane(self):
        """A source stored before the scan read as holding nothing until someone
        ran a command; the maintenance lane now catches it up."""
        from platform_core.document_worker import maintenance_steps

        self.assertIn(sensitivity.rescan_step, maintenance_steps())
        KnowledgeEntry.objects.update(personal_data={}, personal_scanned=None)
        retired = add_knowledge(self.owner, self.app.pk, "Old", "Call 020 7946 0958 today.")
        KnowledgeEntry.objects.filter(pk=retired.pk).update(active=False, personal_scanned=None)
        self.assertEqual(sensitivity.rescan(), 2)
        self.secret.refresh_from_db()
        self.assertEqual(self.secret.personal_data, {"email address": 1})
        self.assertEqual(self.secret.personal_scanned, SCAN_VERSION)
        self.assertEqual(self.secret.sensitivity, "standard")
        # Retired sources are not read again, and nothing is scanned twice.
        self.assertIsNone(KnowledgeEntry.objects.get(pk=retired.pk).personal_scanned)
        self.assertEqual(sensitivity.rescan(), 0)

    def test_new_rules_scan_every_source_again(self):
        KnowledgeEntry.objects.update(personal_data={})
        with patch.object(sensitivity, "SCAN_VERSION", SCAN_VERSION + 1):
            self.assertEqual(sensitivity.rescan(), 2)
            self.assertEqual(sensitivity.rescan(), 0)
        self.secret.refresh_from_db()
        self.assertEqual(self.secret.personal_data, {"email address": 1})

    def test_the_lane_rests_when_there_is_nothing_to_scan(self):
        with patch.object(sensitivity, "_rescan_idle_until", 0.0), patch.object(
            sensitivity, "rescan", return_value=0
        ) as rescan:
            self.assertFalse(sensitivity.rescan_step())
            self.assertFalse(sensitivity.rescan_step())
        self.assertEqual(rescan.call_count, 1)

    def mark(self, action, entry=None, user=None):
        self.client.force_login(
            user or self.owner, backend="django.contrib.auth.backends.ModelBackend"
        )
        return self.client.post(
            reverse("knowledge-detail", args=[self.app.pk, (entry or self.public).pk]),
            {"action": action},
        )

    def test_a_person_marks_what_the_scan_cannot_see(self):
        """A name with no label passes the scan; a person can say what it holds."""
        self.assertEqual(self.public.personal_data, {})
        self.assertEqual(self.mark("mark_phi", user=self.contributor).status_code, 302)
        self.public.refresh_from_db()
        self.assertEqual(self.public.personal_marked, "PHI")
        self.assertEqual(self.public.personal_marked_by, self.contributor)
        event = AuditEvent.objects.get(action="knowledge.personal_marked")
        self.assertEqual(event.details, {"as": "PHI"})
        listed = self.client.get(reverse("documents", args=[self.app.pk]))
        self.assertContains(listed, "<strong>PHI</strong> marked PHI by a person")
        page = self.client.get(reverse("knowledge-detail", args=[self.app.pk, self.public.pk]))
        self.assertContains(page, "Marked as holding PHI by contributor")
        # It marks; it does not restrict. That stays its own step.
        self.assertEqual(self.public.sensitivity, "standard")

    def test_anyone_who_writes_raises_a_mark_and_only_an_owner_lowers_it(self):
        self.assertEqual(self.mark("mark_pii", user=self.viewer).status_code, 403)
        self.assertEqual(self.mark("mark_pii", user=self.contributor).status_code, 302)
        self.assertEqual(self.mark("mark_phi", user=self.contributor).status_code, 302)
        self.assertEqual(self.mark("mark_pii", user=self.contributor).status_code, 403)
        self.assertEqual(self.mark("unmark", user=self.contributor).status_code, 403)
        self.assertEqual(self.mark("unmark").status_code, 302)
        self.public.refresh_from_db()
        self.assertEqual(
            (self.public.personal_marked, self.public.personal_marked_by), ("", None)
        )
        self.assertTrue(AuditEvent.objects.filter(action="knowledge.personal_unmarked").exists())

    def test_only_a_mark_that_would_raise_the_tag_is_offered(self):
        """A source the scan already calls PHI was offered "Mark as PHI" and "Mark
        as PII", neither of which changed anything."""
        phi = add_knowledge(self.owner, self.app.pk, "Referral", "MRN: RGH-0142857 referred.")
        self.client.force_login(self.owner, backend="django.contrib.auth.backends.ModelBackend")
        cases = ((self.public, True, True), (self.secret, True, False), (phi, False, False))
        for entry, phi_offered, pii_offered in cases:
            with self.subTest(source=entry.title):
                page = self.client.get(reverse("knowledge-detail", args=[self.app.pk, entry.pk]))
                body = page.content.decode()
                self.assertEqual("Mark as PHI" in body, phi_offered)
                self.assertEqual("Mark as PII" in body, pii_offered)
        # A person's PHI mark leaves an owner only the way to remove it.
        self.mark("mark_phi")
        page = self.client.get(reverse("knowledge-detail", args=[self.app.pk, self.public.pk]))
        self.assertNotContains(page, "Mark as P")
        self.assertContains(page, "Remove the mark")

    def test_a_mark_never_hides_what_the_scan_found(self):
        self.mark("mark_pii", entry=self.secret)
        self.mark("unmark", entry=self.secret)
        page = self.client.get(reverse("knowledge-detail", args=[self.app.pk, self.secret.pk]))
        self.assertContains(page, "1 email address")
        self.assertContains(page, 'class="data-tag tag-pii"')

    def test_the_next_import_of_the_same_record_keeps_the_mark(self):
        self.mark("mark_phi", entry=self.secret)
        again = add_knowledge(
            self.owner, self.app.pk, "Patient roster", "Updated roster.",
            source="https://jira.example/browse/CARE-1",
        )
        self.assertEqual(again.personal_marked, "PHI")
        self.assertEqual(again.personal_marked_by, self.owner)

    def test_serviceops_incidents_carry_the_tag(self):
        """Incidents were scanned like every source, but their list and page never
        said so; you had to find the same record under Tickets."""
        incident = add_knowledge(
            self.owner, self.app.pk, "Ward pager down",
            "Ward pager down\n\nType: Incident\nNumber: INC0010001\nState: New\n"
            "Service: Paging\n\nPatient name: Amara Okonjo could not be paged.",
            source="https://acme.service-now.com/nav_to.do?uri=incident.do%3Fsys_id%3D1",
        )
        quiet = add_knowledge(
            self.owner, self.app.pk, "Queue alarm",
            "Queue alarm\n\nType: Incident\nNumber: INC0010002\nState: New\n\n"
            "Workers time out.",
            source="https://acme.service-now.com/nav_to.do?uri=incident.do%3Fsys_id%3D2",
        )
        self.client.force_login(self.owner, backend="django.contrib.auth.backends.ModelBackend")
        url = reverse("serviceops", args=[self.app.pk])
        listed = self.client.get(url, {"show": "all"}).content.decode()
        row = listed[listed.index("Ward pager down"):]
        row = row[: row.index("</tr>")]
        self.assertIn('class="data-tag tag-phi"', row)
        self.assertIn("<strong>PHI</strong> 1 patient name", row)
        other = listed[listed.index("Queue alarm"):]
        self.assertNotIn("data-tag", other[: other.index("</tr>")])
        page = self.client.get(url, {"incident": str(incident.pk)})
        self.assertContains(page, 'class="data-tag tag-phi"')
        self.assertContains(
            page, f'href="{reverse("knowledge-detail", args=[self.app.pk, incident.pk])}#ai-use"'
        )
        quiet_page = self.client.get(url, {"incident": str(quiet.pk)})
        self.assertNotContains(quiet_page, "data-tag tag-")
