"""ServiceOps evidence and triage stay verified and application-scoped."""

import hashlib
import json
import uuid
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from platform_core.api_auth import issue
from platform_core.connector_kinds import servicenow_records
from platform_core.models import (
    AIConfiguration,
    ApiToken,
    ApplicationFeature,
    ApplicationGrant,
    KnowledgeEntry,
    TriageHypothesis,
    TriageRun,
    TriageVerdict,
    UsageCount,
)
from platform_core.serviceops import fingerprint, priority_tone
from platform_core.serviceops_triage import _parsed_hypotheses, _score, redact
from platform_core.workbench import add_knowledge

from . import test_documents


class AutomationFitTests(SimpleTestCase):
    def test_fit_adds_each_kind_of_reason_once_and_caps_at_100(self):
        from platform_core.triage_record import automation_fit

        self.assertEqual(automation_fit(["targets api-1"]), (15, "insufficient", "Too weak"))
        self.assertEqual(
            automation_fit(["remediates slowness", "targets api-1"]), (50, "low", "Low")
        )
        self.assertEqual(
            automation_fit(["resolved INC1 before", "targets api-1"]), (65, "medium", "Medium")
        )
        self.assertEqual(
            automation_fit(["resolved INC1 before", "resolved INC2 before",
                            "remediates slowness", "named in KB1"])[0],
            100,
        )

    def test_each_reason_reads_as_a_sentence(self):
        from platform_core.triage_record import automation_reason

        self.assertEqual(automation_reason("resolved INC1 before"),
                         "It resolved INC1, a similar incident, before.")
        self.assertEqual(automation_reason("remediates slowness"),
                         "It remediates slowness, a symptom this incident shows.")
        self.assertEqual(automation_reason("named in KB0001"),
                         "KB0001, an article that applies here, names it.")
        self.assertEqual(
            automation_reason("targets api-1"), "It targets api-1, which this incident is on."
        )


    def test_a_change_that_removes_a_similar_incidents_fix_is_found(self):
        from platform_core.triage_record import undone_fixes

        precedent = {
            "id": "p1", "number": "INC1", "title": "Search exhausted the database",
            "note": "Restarted api-1. Follow-up A-1: clamp limit on GET /patients.",
        }

        def change(text, number="CHG1"):
            return {"id": "c1", "number": number, "title": "Larger pages", "text": text}

        found = undone_fixes(
            [change("Raises the limit. The clamp added for action A-1 is removed for it.")],
            [precedent],
        )
        self.assertEqual(found["c1"]["name"], "A-1")
        # Both sides are quoted from the records as they stand.
        self.assertEqual(
            found["c1"]["removes"], "The clamp added for action A-1 is removed for it."
        )
        self.assertEqual(found["c1"]["fix"], "Follow-up A-1: clamp limit on GET /patients.")
        self.assertEqual(found["c1"]["precedent"]["number"], "INC1")
        # Naming the incident itself counts, a reverted title included.
        self.assertIn("c1", undone_fixes([change("Revert the INC1 workaround.")], [precedent]))

        for text in (
            "Implements A-1: clamp the limit.",  # names the fix and keeps it: the fix itself
            "The clamp is removed.",  # removes something, names nothing of the fix
            "The A-1 clamp is not removed.",  # denies it
            "Removes A-10 from the list.",  # another reference
        ):
            with self.subTest(text=text):
                self.assertEqual(undone_fixes([change(text)], [precedent]), {})
        # A change never undoes a fix by naming itself.
        own = {**precedent, "note": "Rolled back CHG0030001."}
        self.assertEqual(
            undone_fixes([change("CHG0030001 is rolled back.", number="CHG0030001")], [own]), {}
        )
        self.assertIn("c1", undone_fixes([change("CHG0030001 is rolled back.")], [own]))

    def test_the_places_it_targets_are_one_sentence(self):
        from platform_core.triage_record import automation_reasons

        self.assertEqual(
            automation_reasons(["resolved INC1 before", "targets api-1", "targets Records"]),
            ["It resolved INC1, a similar incident, before.",
             "It targets api-1 and Records, which this incident is on."],
        )


class FingerprintTests(SimpleTestCase):
    def test_unsafe_model_step_is_dropped_and_weak_score_abstains(self):
        pack = [
            {
                "id": "source-1",
                "kind": "related_open",
                "excerpt": "Queue is stalled today",
                "reasons": ["shared symptoms"],
                "as_of": "2026-09-25T10:00:00+00:00",
            }
        ]
        answer = json.dumps(
            {
                "hypotheses": [
                    {
                        "statement": "Queue may be stalled",
                        "next_step": "Restart the worker",
                        "citations": [{"id": "source-1", "quote": "Queue is stalled today"}],
                    }
                ]
            }
        )
        self.assertEqual(_parsed_hypotheses(answer, pack), [])
        supported = [{"citations": [{"id": "source-1", "quote": "Queue is stalled today"}]}]
        self.assertEqual(_score(pack, supported)[0], "insufficient")

    def test_model_input_redacts_common_private_values(self):
        clean = redact("a@b.com +1 415 555 0199 password=abc123 token:secret")
        self.assertNotIn("a@b.com", clean)
        self.assertNotIn("abc123", clean)
        self.assertNotIn("token:secret", clean)

    def test_volatile_ids_and_timestamps_do_not_change_signature(self):
        first = fingerprint("Queue timeout 1234", "2026-09-25 10:15 request 999 failed")
        second = fingerprint("Queue timeout 4567", "2026-09-26 11:25 request 888 failed")
        self.assertEqual(first, second)
        self.assertTrue(first)

    def test_priority_colors_accept_only_known_numeric_priorities(self):
        for number in range(1, 6):
            self.assertEqual(priority_tone(f"{number} - Label"), f"p{number}")
        self.assertEqual(priority_tone("unexpected"), "unknown")
        self.assertEqual(priority_tone("1 injected-class"), "unknown")
        self.assertEqual(priority_tone("1evil"), "unknown")


class ServiceNowIncidentMappingTests(SimpleTestCase):
    def test_bounded_history_backfill_deduplicates_pages(self):
        config = {
            "base_url": "https://acme.service-now.com",
            "auth": "basic",
            "identity": "svc",
            "table": "incident",
            "history_pages": 2,
        }
        first = [{"sys_id": f"id-{index}", "number": f"INC{index}"} for index in range(100)]
        second = [{"sys_id": "id-99", "number": "INC99"}, {"sys_id": "id-100", "number": "INC100"}]
        with patch(
            "platform_core.connector_kinds.api_json",
            side_effect=[
                {"result": first},
                {"result": second},
            ],
        ) as api:
            records = servicenow_records(config, "password")
        self.assertEqual(len(records), 101)
        self.assertIn("sysparm_offset=100", api.call_args.args[0])

    def test_incident_fields_enter_the_digested_body(self):
        config = {
            "base_url": "https://acme.service-now.com",
            "auth": "basic",
            "identity": "svc",
            "table": "incident",
            "title_field": "short_description",
            "body_field": "description",
        }
        row = {
            "sys_id": "abc123",
            "number": "INC0001",
            "short_description": "Queue timeout",
            "description": "Requests wait too long.",
            "business_service": "Orders",
            "cmdb_ci": "api-1",
            "state": "Resolved",
            "close_notes": "Restarted worker.\nState: New after checking backlog.",
        }
        with patch("platform_core.connector_kinds.api_json", return_value={"result": [row]}) as api:
            record = servicenow_records(config, "password")[0]
        self.assertIn("business_service", api.call_args.args[0])
        self.assertIn("Type: Incident", record.body)
        self.assertIn("Service: Orders", record.body)
        self.assertIn("CI: api-1", record.body)
        self.assertIn("Close notes: Restarted worker", record.body)
        self.assertNotIn("\nState: New", record.body)
        self.assertIn("Requests wait too long.", record.body)

    def test_reference_fields_arrive_as_display_values_and_are_read(self):
        """The shape a live instance returns under sysparm_display_value=true.

        The test above passes plain strings, which a real instance never sends
        for a reference field - so Service and CI were empty on every import.
        """
        config = {
            "base_url": "https://acme.service-now.com",
            "auth": "basic",
            "identity": "svc",
            "table": "incident",
            "title_field": "short_description",
            "body_field": "description",
        }

        def reference(name, table):
            return {
                "display_value": name,
                "link": f"https://acme.service-now.com/api/now/table/{table}/0123",
            }

        row = {
            "sys_id": "abc123",
            "number": "INC0010009",
            "short_description": "FHIR bulk export returning 504",
            "description": "Large exports time out.",
            "business_service": reference("CAREPATH_OPS", "cmdb_ci_service"),
            "cmdb_ci": reference("carepath-api-green", "cmdb_ci"),
            "assignment_group": reference("CAREOPS", "sys_user_group"),
            "state": "In Progress",
            "priority": "2 - High",
        }
        with patch("platform_core.connector_kinds.api_json", return_value={"result": [row]}):
            record = servicenow_records(config, "password")[0]
        self.assertIn("Service: CAREPATH_OPS", record.body)
        self.assertIn("CI: carepath-api-green", record.body)
        self.assertIn("Assignment group: CAREOPS", record.body)
        self.assertNotIn("api/now/table", record.body)

    def test_non_incident_tables_keep_their_existing_body_shape(self):
        config = {
            "base_url": "https://acme.service-now.com",
            "auth": "basic",
            "identity": "svc",
            "table": "problem",
            "title_field": "short_description",
            "body_field": "description",
        }
        row = {
            "sys_id": "abc123",
            "number": "PRB0001",
            "short_description": "Problem",
            "description": "Original text.",
        }
        with patch("platform_core.connector_kinds.api_json", return_value={"result": [row]}):
            record = servicenow_records(config, "password")[0]
        self.assertEqual(record.body, "Original text.")

    def test_change_request_carries_time_and_ci_in_digested_body(self):
        config = {
            "base_url": "https://acme.service-now.com",
            "auth": "basic",
            "identity": "svc",
            "table": "change_request",
        }
        row = {
            "sys_id": "change-1",
            "number": "CHG001",
            "short_description": "Deploy worker",
            "description": "Updated queue worker configuration",
            "cmdb_ci": "api-1",
            "start_date": "2026-09-25 08:00:00",
        }
        with patch("platform_core.connector_kinds.api_json", return_value={"result": [row]}):
            record = servicenow_records(config, "password")[0]
        self.assertIn("Type: Change", record.body)
        self.assertIn("CI: api-1", record.body)
        # ServiceNow stores UTC; the header says so.
        self.assertIn("Start: 2026-09-25T08:00:00Z", record.body)

    def test_dates_are_read_as_stored_in_utc_never_as_the_accounts_display(self):
        """Under sysparm_display_value=true a date came as display text in the
        account's own time zone, with no offset, and was read as UTC: a Pacific
        instance's incidents opened eight hours early. The live reply under
        `all` - each field both ways - is the shape here."""
        config = {
            "base_url": "https://acme.service-now.com",
            "auth": "basic",
            "identity": "svc",
            "table": "incident",
        }

        def both(display, value):
            return {"display_value": display, "value": value}

        row = {
            "sys_id": both("abc123", "abc123"),
            "number": both("INC0010006", "INC0010006"),
            "short_description": both("Patient records hang", "Patient records hang"),
            "description": both("The browser hangs.", "The browser hangs."),
            "state": both("New", "1"),
            "priority": both("2 - High", "2"),
            "cmdb_ci": {
                "display_value": "carepath-api-blue",
                "value": "0123",
                "link": "https://acme.service-now.com/api/now/table/cmdb_ci/0123",
            },
            # 14:05 UTC, as a Pacific account sees it.
            "opened_at": both("2026-11-20 06:05:00", "2026-11-20 14:05:00"),
            "resolved_at": both("", ""),
        }
        with patch("platform_core.connector_kinds.api_json", return_value={"result": [row]}) as api:
            record = servicenow_records(config, "password")[0]
        self.assertIn("sysparm_display_value=all", api.call_args.args[0])
        self.assertEqual(record.external_id, "abc123")
        self.assertEqual(record.title, "Patient records hang")
        self.assertIn("Opened: 2026-11-20T14:05:00Z", record.body)
        self.assertNotIn("06:05", record.body)
        # Names and labels as a person reads them, never the stored codes.
        self.assertIn("State: New", record.body)
        self.assertIn("Priority: 2 - High", record.body)
        self.assertIn("CI: carepath-api-blue", record.body)
        self.assertNotIn("0123", record.body)
        self.assertNotIn("Resolved:", record.body)

    def test_an_articles_valid_to_is_read_as_stored_whatever_the_date_format(self):
        config = {
            "base_url": "https://acme.service-now.com",
            "auth": "basic",
            "identity": "svc",
            "table": "kb_knowledge",
        }
        row = {
            "sys_id": {"display_value": "kb-1", "value": "kb-1"},
            "number": {"display_value": "KB0010001", "value": "KB0010001"},
            "short_description": {"display_value": "Restart", "value": "Restart"},
            "text": {"display_value": "<p>Restart the worker.</p>", "value": "<p>x</p>"},
            "workflow_state": {"display_value": "Published", "value": "published"},
            "valid_to": {"display_value": "12/31/2026", "value": "2026-12-31"},
            "sys_updated_on": {"display_value": "11-20-2026 06:05:00",
                               "value": "2026-11-20 14:05:00"},
        }
        with patch("platform_core.connector_kinds.api_json", return_value={"result": [row]}):
            record = servicenow_records(config, "password")[0]
        self.assertIn("State: Published", record.body)
        self.assertIn("Valid to: 2026-12-31", record.body)
        self.assertIn("Updated: 2026-11-20T14:05:00Z", record.body)
        self.assertIn("Restart the worker.", record.body)


@override_settings(
    DOCUMENT_AUTO_CONVERT=False,
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class ServiceOpsViewTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        self.url = reverse("serviceops", args=[self.app.pk])
        # ServiceOps AI on, as a new application starts; the model step skips,
        # and says so, when it is off.
        AIConfiguration.objects.create(
            application=self.app,
            purpose="serviceops_triage",
            provider="claude",
            model="claude-sonnet-5",
            input_rate=3,
            output_rate=15,
        )

    def triage(self, incident):
        """Press Triage, then let the serviceops worker lane do the run, as it would."""
        from platform_core.serviceops_triage import process_next_triage

        response = self.client.post(self.url, {"incident": str(incident.pk)})
        process_next_triage()
        return response

    def incident(
        self,
        title,
        *,
        state="New",
        close_notes="",
        app=None,
        service="Orders",
        number="",
        priority="",
    ):
        content = (
            f"{title}\n\nType: Incident\nNumber: {number}\nPriority: {priority}\n"
            f"State: {state}\nService: {service}\n"
            f"CI: api-1\nClose notes: {close_notes}\n\nQueue workers time out."
        )
        return add_knowledge(
            self.owner,
            (app or self.app).pk,
            title,
            content,
            source="https://acme.service-now.com/nav_to.do?uri=incident.do%3Fsys_id%3D123",
        )

    def test_pressing_triage_is_counted_as_browser_use(self):
        incident = self.incident("Queue timeout")
        with patch("platform_core.graph_ai.graph_citations", return_value=[]):
            self.triage(incident)
        self.assertEqual(
            list(UsageCount.objects.values_list("application", "surface", "action", "count")),
            [(self.app.pk, "browser", "triage", 1)],
        )

    def test_imported_incident_number_appears_in_list_and_detail(self):
        incident = self.incident("Test incident", number="INC0010001", priority="4 - Low")
        response = self.client.get(self.url)
        self.assertContains(
            response,
            '<span class="incident-badge incident-number">INC0010001</span>',
            html=True,
        )
        self.assertContains(response, 'class="incident-badge incident-priority priority-p4"')
        self.assertContains(response, "4 - Low")
        self.assertContains(response, "Test incident")
        self.assertEqual(response.context["incidents"][0]["number"], "INC0010001")
        self.assertEqual(response.context["incidents"][0]["priority_tone"], "p4")
        detail = self.client.get(self.url, {"incident": str(incident.pk)})
        self.assertContains(
            detail,
            '<span class="incident-badge incident-number">INC0010001</span>',
            html=True,
        )

    def test_tab_shows_scoped_precedents_without_a_model_call(self):
        current = self.incident("Queue workers time out")
        prior = self.incident(
            "Queue workers timed out", state="Resolved", close_notes="Restarted the worker."
        )
        self.incident("Unresolved similar incident")
        with patch("platform_core.graph_ai.graph_citations", return_value=[]):
            response = self.client.get(self.url, {"incident": str(current.pk)})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Restarted the worker.")
        self.assertContains(response, reverse("knowledge-detail", args=[self.app.pk, prior.pk]))
        self.assertEqual([row["entry"].pk for row in response.context["precedents"]], [prior.pk])
        self.assertContains(response, "A match is a lead, not a cause")

    def test_only_an_owner_is_sent_to_the_owner_only_connectors_screen(self):
        connectors = reverse("connectors", args=[self.app.pk])
        self.assertContains(self.client.get(self.url), connectors)
        self.client.force_login(self.viewer, backend="django.contrib.auth.backends.ModelBackend")
        page = self.client.get(self.url)
        self.assertNotContains(page, connectors)
        self.assertContains(page, "An application owner imports them from a connector")
        # Nor told to use a button a viewer does not have.
        self.assertNotContains(page, "<em>Add incident</em>")

    def test_the_menu_stays_on_serviceops_on_its_subpages(self):
        page = self.client.get(reverse("serviceops-runs", args=[self.app.pk]))
        # The application menu's ServiceOps entry, not the Incidents tab (which
        # shares its address and is rightly not current on the runs list).
        self.assertContains(page, f'href="{self.url}" aria-current="page"')

    def test_foreign_and_revoked_access_are_not_disclosed(self):
        current = self.incident("Queue timeout")
        ApplicationGrant.objects.create(application=self.other, user=self.owner, role="owner")
        foreign = self.incident("Foreign outage", app=self.other)
        self.assertEqual(self.client.get(self.url, {"incident": str(foreign.pk)}).status_code, 404)
        self.assertEqual(self.client.get(self.url, {"incident": "bad"}).status_code, 404)
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(self.client.get(self.url, {"incident": str(current.pk)}).status_code, 404)

    def test_viewer_can_read_but_flag_and_stale_digest_fail_closed(self):
        current = self.incident("Queue timeout")
        self.client.force_login(self.viewer, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(self.client.get(self.url, {"incident": str(current.pk)}).status_code, 200)
        current.content += " altered"
        current.save(update_fields=["content"])
        self.assertEqual(self.client.get(self.url, {"incident": str(current.pk)}).status_code, 404)
        ApplicationFeature.objects.create(application=self.app, key="service_ops", enabled=False)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_archived_precedent_is_not_returned(self):
        current = self.incident("Queue timeout")
        old = self.incident("Queue timeout", state="Resolved", close_notes="Old fix")
        old.active = False
        old.save(update_fields=["active"])
        with patch("platform_core.graph_ai.graph_citations", return_value=[]):
            response = self.client.get(self.url, {"incident": str(current.pk)})
        self.assertNotContains(response, "Old fix")
        self.assertEqual(KnowledgeEntry.objects.filter(active=True).count(), 1)

    def test_triage_saves_only_verified_hypotheses_and_feedback(self):
        current = self.incident("Queue timeout")
        prior = self.incident(
            "Queue timeout earlier", state="Resolved", close_notes="Restarted worker safely."
        )
        answer = {
            "hypotheses": [
                {
                    "statement": "A worker may be stalled",
                    "next_step": "Inspect queue depth",
                    "citations": [{"id": str(prior.pk), "quote": "Restarted worker safely."}],
                },
                {
                    "statement": "Unsupported claim",
                    "next_step": "Inspect logs",
                    "citations": [{"id": str(prior.pk), "quote": "Made up quote that is absent"}],
                },
            ]
        }
        with (
            patch("platform_core.graph_ai.graph_citations", return_value=[]),
            patch(
                "platform_core.ai.invoke_ai", return_value=__import__("json").dumps(answer)
            ) as ai,
        ):
            response = self.triage(current)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ai.call_count, 1)
        run = TriageRun.objects.get(incident=current)
        self.assertEqual(run.hypotheses.count(), 1)
        self.assertNotEqual(run.band, "high")
        self.assertContains(self.client.get(response["Location"]), "A worker may be stalled")
        hypothesis = TriageHypothesis.objects.get(run=run)
        verdict_url = reverse("serviceops-verdict", args=[self.app.pk, hypothesis.pk])
        self.assertEqual(self.client.post(verdict_url, {"verdict": "accepted"}).status_code, 302)
        self.assertEqual(TriageVerdict.objects.get(hypothesis=hypothesis).verdict, "accepted")
        prior.active = False
        prior.save(update_fields=["active"])
        self.assertNotContains(self.client.get(response["Location"]), "A worker may be stalled")

    def test_viewer_cannot_spend_on_triage_or_save_verdict(self):
        current = self.incident("Queue timeout")
        self.client.force_login(self.viewer, backend="django.contrib.auth.backends.ModelBackend")
        with patch("platform_core.ai.invoke_ai") as ai:
            response = self.triage(current)
        self.assertEqual(response.status_code, 403)
        ai.assert_not_called()

    def test_the_model_gets_room_to_answer(self):
        """A live CareOps triage timed out at 35s and would have been cut at 900 tokens."""
        from platform_core.serviceops_triage import TRIAGE_OUTPUT_LIMIT, TRIAGE_TIMEOUT

        current = self.incident("Queue timeout")
        self.incident(
            "Queue timeout earlier", state="Resolved", close_notes="Restarted worker safely."
        )
        with (
            patch("platform_core.graph_ai.graph_citations", return_value=[]),
            patch("platform_core.ai.invoke_ai", return_value='{"hypotheses": []}') as ai,
        ):
            self.triage(current)
        self.assertEqual(ai.call_args.kwargs["timeout"], TRIAGE_TIMEOUT)
        self.assertEqual(ai.call_args.kwargs["max_tokens"], TRIAGE_OUTPUT_LIMIT)
        self.assertGreaterEqual(TRIAGE_TIMEOUT, 90)
        self.assertGreaterEqual(TRIAGE_OUTPUT_LIMIT, 4096)

    def test_model_outage_preserves_evidence_only_run(self):
        current = self.incident("Queue timeout")
        self.incident(
            "Queue timeout earlier", state="Resolved", close_notes="Restarted worker safely."
        )
        with (
            patch("platform_core.graph_ai.graph_citations", return_value=[]),
            patch(
                "platform_core.ai.invoke_ai", side_effect=ValidationError("Provider unavailable")
            ),
        ):
            response = self.triage(current)
        self.assertEqual(response.status_code, 302)
        run = TriageRun.objects.get(incident=current)
        self.assertEqual(run.status, "evidence")
        self.assertEqual(run.band, "insufficient")
        self.assertContains(self.client.get(response["Location"]), "No likely cause found")
        # The failure is the model step's own row in Run details, in the
        # provider's words, and the run still ends as an evidence-only brief.
        details = self.client.get(reverse("serviceops-run", args=[self.app.pk, run.pk]))
        self.assertContains(details, "Provider unavailable")

    def test_weak_related_open_evidence_abstains_without_hypothesis(self):
        current = self.incident("Queue timeout")
        related = self.incident("Queue timeout")
        answer = json.dumps(
            {
                "hypotheses": [
                    {
                        "statement": "Queue worker may be stalled",
                        "next_step": "Inspect queue depth",
                        "citations": [{"id": str(related.pk), "quote": "Queue timeout"}],
                    }
                ]
            }
        )
        with (
            patch("platform_core.graph_ai.graph_citations", return_value=[]),
            patch("platform_core.ai.invoke_ai", return_value=answer),
        ):
            response = self.triage(current)
        self.assertEqual(response.status_code, 302)
        run = TriageRun.objects.get(incident=current)
        self.assertEqual(run.band, "insufficient")
        self.assertEqual(run.hypotheses.count(), 0)

    def test_manual_incident_requires_knowledge_write_and_keeps_header_bounded(self):
        response = self.client.post(
            self.url,
            {
                "action": "manual",
                "title": "Queue alarm",
                "description": "Worker stalled",
                "number": "INC-MANUAL-1",
                "priority": "2",
                "service": "Orders",
            },
        )
        self.assertEqual(response.status_code, 302)
        entry = KnowledgeEntry.objects.get(title="Queue alarm")
        self.assertIn("Type: Incident", entry.content)
        self.assertIn("Number: INC-MANUAL-1", entry.content)
        self.assertEqual(self.client.get(response["Location"]).status_code, 200)
        self.client.force_login(self.viewer, backend="django.contrib.auth.backends.ModelBackend")
        denied = self.client.post(
            self.url,
            {
                "action": "manual",
                "title": "Forbidden",
                "description": "No access",
            },
        )
        self.assertEqual(denied.status_code, 403)
        self.assertFalse(KnowledgeEntry.objects.filter(title="Forbidden").exists())

    def test_same_ci_change_in_prior_window_is_visible(self):
        incident = add_knowledge(
            self.owner,
            self.app.pk,
            "Queue alarm",
            "Queue alarm\n\nType: Incident\nCI: api-1\n"
            "Opened: 2026-09-25 10:00:00\n\nWorker stalled",
            source="https://acme.service-now.com/nav_to.do?uri=incident.do%3Fsys_id%3D1",
        )
        change = add_knowledge(
            self.owner,
            self.app.pk,
            "Deploy worker",
            "Deploy worker\n\nType: Change\nCI: api-1\n"
            "Start: 2026-09-25 08:00:00\n\nUpdated worker config",
            source="https://acme.service-now.com/nav_to.do?uri=change_request.do%3Fsys_id%3D2",
        )
        with patch("platform_core.graph_ai.graph_citations", return_value=[]):
            response = self.client.get(self.url, {"incident": str(incident.pk)})
        self.assertContains(response, "Same component · started 2 h before")
        self.assertContains(response, reverse("knowledge-detail", args=[self.app.pk, change.pk]))

    def test_api_requires_bearer_and_application_scoped_access(self):
        incident = self.incident("Queue timeout")
        url = reverse("api-triage", args=[self.app.pk])
        self.assertEqual(
            self.client.post(
                url, json.dumps({"incident_id": str(incident.pk)}), content_type="application/json"
            ).status_code,
            401,
        )
        prefix, secret, digest = issue()
        ApiToken.objects.create(
            application=self.app, user=self.owner, name="triage", prefix=prefix, digest=digest
        )
        with patch("platform_core.graph_ai.graph_citations", return_value=[]):
            response = self.client.post(
                url,
                json.dumps({"incident_id": str(incident.pk)}),
                content_type="application/json",
                headers={"Authorization": f"Bearer {secret}"},
            )
        self.assertEqual(response.status_code, 201)
        run_id = response.json()["id"]
        detail = reverse("api-triage-brief", args=[self.app.pk, run_id])
        self.assertEqual(
            self.client.get(detail, headers={"Authorization": f"Bearer {secret}"}).status_code, 200
        )
        mcp = reverse("api-mcp", args=[self.app.pk])
        with patch("platform_core.ai.invoke_ai") as ai:
            tool = self.client.post(
                mcp,
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": "triage_brief", "arguments": {"run_id": run_id}},
                    }
                ),
                content_type="application/json",
                headers={"Authorization": f"Bearer {secret}"},
            )
        self.assertEqual(tool.status_code, 200)
        self.assertEqual(tool.json()["result"]["structuredContent"]["id"], run_id)
        ai.assert_not_called()
        # Counted by surface, once each: the triage API's run and the MCP tool
        # call; reading the brief over REST starts nothing and counts nothing.
        self.assertEqual(
            sorted(UsageCount.objects.values_list("surface", "action", "count")),
            [("mcp", "tool_call", 1), ("triage_api", "triage", 1)],
        )
        foreign = reverse("api-triage-brief", args=[self.other.pk, run_id])
        self.assertEqual(
            self.client.get(foreign, headers={"Authorization": f"Bearer {secret}"}).status_code, 401
        )

    def test_a_saved_brief_is_rechecked_for_whoever_reads_it(self):
        """A brief is saved once and read by many: each read re-checks every
        source it shows against the reader, on every surface, so neither a
        source's access list nor a restriction made after the run is bypassed
        by reading the run instead of asking again."""
        current = self.incident("Queue timeout")
        prior = self.incident(
            "Queue timeout earlier", state="Resolved", close_notes="Restarted worker safely."
        )
        answer = json.dumps(
            {
                "hypotheses": [
                    {
                        "statement": "A worker may be stalled",
                        "next_step": "Inspect queue depth",
                        "citations": [{"id": str(prior.pk), "quote": "Restarted worker safely."}],
                    }
                ]
            }
        )
        with (
            patch("platform_core.graph_ai.graph_citations", return_value=[]),
            patch("platform_core.ai.invoke_ai", return_value=answer),
        ):
            self.triage(current)
        run = TriageRun.objects.get(incident=current)
        self.assertEqual(run.hypotheses.count(), 1)

        def token(user):
            prefix, secret, digest = issue()
            ApiToken.objects.create(
                application=self.app, user=user, name=user.username, prefix=prefix, digest=digest
            )
            return {"Authorization": f"Bearer {secret}"}

        owner, viewer = token(self.owner), token(self.viewer)
        brief = reverse("api-triage-brief", args=[self.app.pk, run.pk])
        mcp = reverse("api-mcp", args=[self.app.pk])
        page = reverse("serviceops-run", args=[self.app.pk, run.pk])
        incident_page = {"incident": str(current.pk)}
        call = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "triage_brief", "arguments": {"run_id": str(run.pk)}},
            }
        )

        def readable(headers=None, user=None):
            """What each surface gives this reader: REST, MCP, run page, incident page."""
            rest = self.client.get(brief, headers=headers)
            tool = self.client.post(mcp, call, content_type="application/json", headers=headers)
            self.client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
            with patch("platform_core.graph_ai.graph_citations", return_value=[]):
                pages = [self.client.get(page), self.client.get(self.url, incident_page)]
            return (
                rest.status_code == 200 and "Restarted worker safely." in rest.content.decode(),
                not tool.json()["result"]["isError"],
                [b"A worker may be stalled" in response.content for response in pages],
            )

        self.assertEqual(readable(viewer, self.viewer), (True, True, [True, True]))

        # The source system lets the owner open the precedent, not the viewer.
        KnowledgeEntry.objects.filter(pk=prior.pk).update(
            access_principals=[str(self.owner.pk)], access_checked_at=timezone.now()
        )
        self.assertEqual(readable(viewer, self.viewer), (False, False, [False, False]))
        refused = self.client.get(brief, headers=viewer)
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(refused.json()["error"]["code"], "stale_evidence")
        self.assertNotIn("Restarted worker safely.", refused.content.decode())
        self.assertEqual(readable(owner, self.owner), (True, True, [True, True]))

        # Restricted after the run: nobody is shown it, its owner included.
        KnowledgeEntry.objects.filter(pk=prior.pk).update(
            access_principals=None, sensitivity="restricted"
        )
        self.assertEqual(readable(owner, self.owner), (False, False, [False, False]))
        self.assertEqual(readable(viewer, self.viewer), (False, False, [False, False]))

    def test_a_restricted_change_is_not_operations_evidence(self):
        """Restricted like an incident is: out of the graph and any triage pack."""
        from platform_core.ops_graph import neighbourhood

        incident = add_knowledge(
            self.owner,
            self.app.pk,
            "Queue alarm",
            "Queue alarm\n\nType: Incident\nCI: api-1\n"
            "Opened: 2026-09-25 10:00:00\n\nWorker stalled",
            source="https://acme.service-now.com/nav_to.do?uri=incident.do%3Fsys_id%3D1",
        )
        change = add_knowledge(
            self.owner,
            self.app.pk,
            "Deploy worker",
            "Deploy worker\n\nType: Change\nCI: api-1\n"
            "Start: 2026-09-25 08:00:00\n\nUpdated worker config",
            source="https://acme.service-now.com/nav_to.do?uri=change_request.do%3Fsys_id%3D2",
        )
        with patch("platform_core.graph_ai.graph_citations", return_value=[]):
            before = [row["entry"].pk for row in neighbourhood(self.app, incident)["changes"]]
            KnowledgeEntry.objects.filter(pk=change.pk).update(sensitivity="restricted")
            after = [row["entry"].pk for row in neighbourhood(self.app, incident)["changes"]]
        self.assertEqual(before, [change.pk])
        self.assertEqual(after, [])

    # ---- the three fixes from the live CareOps walkthrough ----

    def test_english_filler_is_not_a_symptom(self):
        """A live precedent matched on "and, export, for"."""
        from platform_core.serviceops import symptom_terms

        terms = symptom_terms("Export fails for the other clinic", "and it was not working")
        self.assertEqual(terms, {"export", "fail", "clinic"})

    def open_incident(self, title, description, service="CarePath"):
        content = (
            f"{title}\n\nType: Incident\nState: New\nService: {service}\nCI: api-green\n\n"
            f"{description}"
        )
        return add_knowledge(
            self.owner,
            self.app.pk,
            title,
            content,
            source="https://acme.service-now.com/nav_to.do?uri=incident.do%3Fsys_id%3D9",
        )

    def test_a_differently_worded_second_report_is_related(self):
        from platform_core.ops_graph import neighbourhood, rebuild

        current = self.open_incident(
            "FHIR bulk export returning 504 gateway timeout for clinic C",
            "Clinic C export of its patient panel fails with 504 Gateway Timeout.",
        )
        second = self.open_incident(
            "Clinic C export timing out with 504 on large patient panel",
            "Large patient panel export times out with 504 Gateway Timeout.",
        )
        # One shared word is coincidence, another service is another event.
        self.open_incident("Consent refused on export", "Refusals for regranted patients.")
        self.open_incident(
            "Clinic C export gateway timeout", "Patient panel export fails.", service="Billing"
        )
        rebuild(self.app)
        rows = neighbourhood(self.app, current)["related"]
        self.assertEqual([row["entry"] for row in rows], [second])
        self.assertIn("gateway", rows[0]["shared"])

    def test_the_page_and_the_evidence_pack_list_the_same_related_incidents(self):
        from platform_core.serviceops_triage import evidence_pack

        current = self.open_incident(
            "FHIR bulk export 504 gateway timeout", "Clinic C patient panel export fails."
        )
        second = self.open_incident(
            "Clinic C export 504 gateway timeout", "Patient panel export times out."
        )
        with patch("platform_core.graph_ai.graph_citations", return_value=[]):
            pack, _ = evidence_pack(self.app, current)
        self.assertEqual(
            {row["id"] for row in pack if row["kind"] == "related_open"},
            {str(second.pk)},
        )
        page = self.client.get(self.url, {"incident": str(current.pk)})
        self.assertEqual([row["entry"] for row in page.context["related_open"]], [second])
        self.assertContains(page, "Shared symptoms:")

    def test_the_incident_tags_the_triage_its_agent_read_further_for(self):
        from platform_core.models import AgentStep

        current = self.incident("Queue timeout", number="INC0010011")
        run = TriageRun.objects.create(
            application=self.app, incident=current, requested_by=self.owner,
            status="completed", incident_digest=current.digest, pack_digest="p",
            evidence=[], band="medium",
        )
        agent = reverse("agent", args=[self.app.pk, "triage"])
        page = self.client.get(self.url, {"incident": str(current.pk)}).content.decode()
        triage = page[page.index('data-live="triage-run"'):]
        self.assertNotIn(f'<a class="agent-tag" href="{agent}"', triage)
        for sequence, tool in enumerate(("incident_context", "search_knowledge"), 1):
            AgentStep.objects.create(
                application=self.app, triage=run, purpose="serviceops_triage",
                sequence=sequence, tool=tool, outcome="found",
            )
        page = self.client.get(self.url, {"incident": str(current.pk)}).content.decode()
        triage = page[page.index('data-live="triage-run"'):]
        self.assertIn(f'<a class="agent-tag" href="{agent}"', triage)
        self.assertIn("2 steps", triage[: triage.index("</section>")])

    def test_a_citation_is_named_by_its_ticket_not_its_id(self):
        current = self.incident("Queue timeout", number="INC0010009")
        prior = self.incident(
            "Queue timeout earlier",
            number="INC0010002",
            state="Resolved",
            close_notes="Restarted worker safely.",
        )
        run = TriageRun.objects.create(
            application=self.app,
            incident=current,
            requested_by=self.owner,
            status="completed",
            incident_digest=current.digest,
            pack_digest="p",
            evidence=[],
            band="medium",
        )
        TriageHypothesis.objects.create(
            run=run,
            rank=1,
            statement="The worker stalled.",
            next_step="Read the worker log.",
            citations=[{"id": str(prior.pk), "quote": "Queue workers time out."}],
        )
        page = self.client.get(self.url, {"incident": str(current.pk), "run": str(run.pk)})
        # The source's logo comes first inside the link, then its number and title.
        self.assertContains(page, "<strong>INC0010002</strong> · Queue timeout earlier</a>")
        self.assertNotContains(page, f">{prior.pk}</a>")

    # ---- a run in numbered, visible steps ----

    def answer_for(self, prior):
        return json.dumps(
            {
                "hypotheses": [
                    {
                        "statement": "A worker may be stalled",
                        "next_step": "Inspect queue depth",
                        "citations": [{"id": str(prior.pk), "quote": "Restarted worker safely."}],
                    }
                ]
            }
        )

    def test_triage_queues_a_numbered_run_the_page_follows(self):
        from platform_core.serviceops_triage import STEPS

        current = self.incident("Queue timeout")
        response = self.client.post(self.url, {"incident": str(current.pk)})
        run = TriageRun.objects.get(incident=current)
        self.assertEqual((run.number, run.status), (1, "queued"))
        self.assertEqual([step["status"] for step in run.phases], ["pending"] * len(STEPS))
        page = self.client.get(response["Location"])
        self.assertContains(page, "Run #1")
        self.assertContains(page, "data-live-pending")
        self.assertContains(page, "Profile symptoms")

    def test_an_empty_pack_skips_the_model_and_says_nothing_was_charged(self):
        current = self.incident("Queue timeout")
        with (
            patch("platform_core.graph_ai.graph_citations", return_value=[]),
            patch("platform_core.ai.invoke_ai") as ai,
        ):
            response = self.triage(current)
        ai.assert_not_called()
        run = TriageRun.objects.get(incident=current)
        model = next(step for step in run.phases if step["name"] == "model")
        self.assertEqual(model["status"], "skipped")
        self.assertIn("Nothing charged", model["detail"])
        page = self.client.get(response["Location"])
        self.assertNotContains(page, "data-live-pending")
        self.assertContains(page, "No likely cause found")

    def test_a_second_run_on_the_same_evidence_reuses_the_answer(self):
        current = self.incident("Queue timeout")
        prior = self.incident(
            "Queue timeout earlier", state="Resolved", close_notes="Restarted worker safely."
        )
        with (
            patch("platform_core.graph_ai.graph_citations", return_value=[]),
            patch("platform_core.ai.invoke_ai", return_value=self.answer_for(prior)) as ai,
        ):
            self.triage(current)
            response = self.triage(current)
        self.assertEqual(ai.call_count, 1)
        second = TriageRun.objects.get(incident=current, number=2)
        model = next(step for step in second.phases if step["name"] == "model")
        self.assertIn("Same evidence as run #1", model["detail"])
        self.assertEqual(second.hypotheses.count(), 1)
        page = self.client.get(response["Location"])
        self.assertContains(page, 'id="run-2" open')
        self.assertContains(page, 'id="run-1"')
        self.assertNotContains(page, 'id="run-1" open')
        details = self.client.get(reverse("serviceops-run", args=[self.app.pk, second.pk]))
        self.assertContains(details, "How the confidence score was reached")
        self.assertContains(details, "Same evidence as run #1")

    def test_a_run_whose_worker_went_away_is_failed_not_left_spinning(self):
        from datetime import timedelta

        from django.utils import timezone

        from platform_core.serviceops_triage import STALL_AFTER, process_next_triage, queue_run

        run = queue_run(self.owner, self.app.pk, self.incident("Queue timeout"))
        long_ago = (timezone.now() - STALL_AFTER - timedelta(minutes=1)).isoformat()
        run.phases[0].update(status="running", started_at=long_ago)
        TriageRun.objects.filter(pk=run.pk).update(status="running", phases=run.phases)
        self.assertTrue(process_next_triage())
        run.refresh_from_db()
        self.assertEqual(run.status, "failed")
        self.assertEqual(run.phases[0]["status"], "failed")
        self.assertIn("server", run.phases[0]["detail"])

    def test_a_database_that_fails_mid_run_and_on_the_failure_still_ends_the_run(self):
        """Two failures at once: the work raises, and so does writing that it
        failed. The worker's lane survives it, and the run is not left
        "running" forever - the stall sweep ends it once the database is back,
        and the incident can be triaged again."""
        from datetime import timedelta

        from django.db import OperationalError
        from django.utils import timezone

        from platform_core import serviceops_triage
        from platform_core.serviceops_triage import STALL_AFTER, process_next_triage, queue_run

        incident = self.incident("Queue timeout")
        run = queue_run(self.owner, self.app.pk, incident)
        locked = OperationalError("database is locked")
        with (
            patch.object(serviceops_triage, "_execute", side_effect=locked),
            patch.object(serviceops_triage, "_fail", side_effect=locked),
            self.assertRaises(OperationalError),
        ):
            process_next_triage()  # run_lane contains this; here it surfaces
        run.refresh_from_db()
        self.assertEqual(run.status, "running")  # nothing could record otherwise

        # Not yet stalled: a slow run is not a dead one.
        self.assertFalse(process_next_triage())
        run.refresh_from_db()
        self.assertEqual(run.status, "running")

        TriageRun.objects.filter(pk=run.pk).update(
            created_at=timezone.now() - STALL_AFTER - timedelta(minutes=1)
        )
        self.assertTrue(process_next_triage())
        run.refresh_from_db()
        self.assertEqual(run.status, "failed")
        self.assertIn("server", run.error)
        again = queue_run(self.owner, self.app.pk, incident)
        self.assertEqual(again.status, "queued")

    # ---- runs you can find again, and popups ----

    def test_every_run_is_listed_and_opens_on_its_own_page(self):
        from platform_core.serviceops_triage import queue_run

        current = self.incident("Queue timeout", number="INC0010009")
        first = queue_run(self.owner, self.app.pk, current)
        second = queue_run(self.owner, self.app.pk, current)
        listing = self.client.get(reverse("serviceops-runs", args=[self.app.pk]))
        self.assertContains(listing, "#1")
        self.assertContains(listing, "#2")
        self.assertContains(listing, "INC0010009")
        run_url = reverse("serviceops-run", args=[self.app.pk, first.pk])
        self.assertContains(listing, f'href="{run_url}" data-modal')
        self.assertContains(self.client.get(run_url), "Triage run #1")
        # One incident's runs only.
        only = self.client.get(
            reverse("serviceops-runs", args=[self.app.pk]), {"incident": str(current.pk)}
        )
        self.assertContains(only, "Runs for")
        self.assertEqual(second.number, 2)

    def test_a_run_is_not_readable_from_another_application(self):
        from platform_core.serviceops_triage import queue_run

        run = queue_run(self.owner, self.app.pk, self.incident("Queue timeout"))
        ApplicationGrant.objects.create(application=self.other, user=self.owner, role="owner")
        foreign = reverse("serviceops-run", args=[self.other.pk, run.pk])
        self.assertEqual(self.client.get(foreign).status_code, 404)

    def test_an_incident_is_added_in_a_popup_page_of_its_own(self):
        url = reverse("serviceops-incident-new", args=[self.app.pk])
        self.assertContains(self.client.get(url), "Add an incident")
        response = self.client.post(
            url, {"title": "Queue alarm", "description": "Worker stalled", "priority": "2"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("?incident=", response["Location"])
        self.client.force_login(self.viewer, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(self.client.get(url).status_code, 403)

    # ---- a first-time user can follow it ----

    def test_the_list_filters_to_what_needs_attention(self):
        from platform_core.serviceops_triage import queue_run

        waiting = self.incident("Queue timeout", number="INC1", priority="2 - High")
        self.incident("Disk full", number="INC2", priority="4 - Low")
        queue_run(self.owner, self.app.pk, waiting)
        page = self.client.get(self.url, {"show": "untriaged"})
        self.assertContains(page, "INC2")
        self.assertNotContains(page, ">Queue timeout<")
        self.assertContains(page, "Needs triage")
        only_high = self.client.get(self.url, {"priority": "p2", "show": "all"})
        self.assertContains(only_high, "INC1")
        self.assertNotContains(only_high, "Disk full")

    def test_the_list_opens_on_what_needs_triage(self):
        from platform_core.serviceops_triage import queue_run

        waiting = self.incident("Queue timeout", number="INC1")
        self.incident("Disk full", number="INC2")
        queue_run(self.owner, self.app.pk, waiting)
        page = self.client.get(self.url)
        self.assertContains(page, ">Disk full<")
        self.assertNotContains(page, ">Queue timeout<")
        self.assertContains(page, '?show=untriaged" aria-current="page"')
        everything = self.client.get(self.url, {"show": "all"})
        self.assertContains(everything, ">Queue timeout<")
        self.assertContains(everything, '<a href="?show=all" aria-current="page">')

    def test_a_resolved_incident_never_needs_triage(self):
        """It is a precedent for the next incident, not a task."""
        self.incident("Disk full", number="INC2", state="Resolved")
        self.incident("Queue timeout", number="INC3", state="Closed")
        self.incident("Login loop", number="INC4", state="Canceled")
        self.incident("Export 504", number="INC5", state="New")
        page = self.client.get(self.url)
        self.assertContains(page, ">Export 504<")
        for title in ("Disk full", "Queue timeout", "Login loop"):
            self.assertNotContains(page, f">{title}<")
        self.assertContains(page, 'Needs triage <span class="count">1</span>')
        everything = self.client.get(self.url, {"show": "all"})
        self.assertContains(everything, "Not needed", count=3)

    def test_with_nothing_left_to_triage_the_list_shows_everything(self):
        from platform_core.serviceops_triage import queue_run

        queue_run(self.owner, self.app.pk, self.incident("Queue timeout", number="INC1"))
        page = self.client.get(self.url)
        self.assertContains(page, ">Queue timeout<")
        self.assertContains(page, '<a href="?show=all" aria-current="page">')

    def test_a_newcomer_is_pointed_at_the_guide_and_it_explains_the_steps(self):
        page = self.client.get(self.url)
        guide = reverse("serviceops-guide", args=[self.app.pk])
        # One pointer, in the heading: a separate "New to ServiceOps?" note
        # repeated the same guide link directly beneath it.
        self.assertContains(page, "How triage works")
        self.assertNotContains(page, "New to ServiceOps?")
        self.assertContains(page, f'href="{guide}" data-modal')
        text = self.client.get(guide)
        for words in ("The six steps", "Ask the AI", "Evidence strength", "never changes"):
            self.assertContains(text, words)

    def test_an_empty_list_offers_one_first_action_for_each_role(self):
        """Help and adding by hand sat beside the way in as equals; the one
        thing that actually fills the list is now the only primary action."""
        from platform_core.models import ApplicationGrant, Connector

        page = self.client.get(self.url).content.decode()
        self.assertIn(">Connect ServiceNow or Jira</a>", page)
        self.assertIn(">Add one by hand</a>", page)
        self.assertNotIn(">Import incidents</a>", page)
        self.assertNotIn('class="button secondary" href="' + reverse(
            "serviceops-guide", args=[self.app.pk]
        ), page)

        Connector.objects.create(
            application=self.app, kind="servicenow", name="SN", config={}, created_by=self.owner
        )
        page = self.client.get(self.url).content.decode()
        self.assertIn(">Import incidents</a>", page)
        self.assertNotIn("Connect ServiceNow or Jira", page)

        ApplicationGrant.objects.filter(application=self.app, user=self.viewer).update(
            role="contributor"
        )
        self.client.force_login(self.viewer, backend="django.contrib.auth.backends.ModelBackend")
        page = self.client.get(self.url).content.decode()
        self.assertIn('class="button" href="' + reverse(
            "serviceops-incident-new", args=[self.app.pk]
        ), page)
        self.assertNotIn(">Import incidents</a>", page)

        ApplicationGrant.objects.filter(application=self.app, user=self.viewer).update(
            role="viewer"
        )
        page = self.client.get(self.url).content.decode()
        self.assertIn("An application owner imports them", page)
        self.assertNotIn("empty-actions", page)

    def test_the_incident_page_speaks_plainly(self):
        current = self.incident("Queue timeout", number="INC0010009")
        page = self.client.get(self.url, {"incident": str(current.pk)})
        self.assertContains(page, "Open in ServiceNow")
        self.assertContains(page, "about 30 seconds and makes one AI call")
        self.assertContains(page, "Component (CI)")
        self.assertNotContains(page, "Signature")

    def test_the_page_says_what_triage_costs_when_it_reads_with_tools(self):
        current = self.incident("Queue timeout", number="INC0010009")
        with self.settings(SERVICEOPS_TRIAGE_AGENT_TOOLS=True):
            page = self.client.get(self.url, {"incident": str(current.pk)})
            guide = self.client.get(reverse("serviceops-guide", args=[self.app.pk]))
        self.assertContains(page, "may read further records with read-only tools")
        self.assertNotContains(page, "makes one AI call")
        self.assertContains(guide, "may look further with read-only tools")
        self.assertNotContains(guide, "The AI may only use what step 2 found")

    def test_a_later_idea_scoring_higher_is_explained_not_reordered(self):
        from types import SimpleNamespace

        from platform_core.serviceops import triage_outcome

        run = SimpleNamespace(score_components={"raw_score": 0.8}, band="medium")
        first = SimpleNamespace(confidence=41, citations=[{"id": "a"}])
        second = SimpleNamespace(confidence=67, citations=[{"id": "b"}])
        outcome = triage_outcome(run, [first, second])
        self.assertIs(outcome["top"], first)
        self.assertTrue(outcome["order_note"])
        self.assertFalse(triage_outcome(run, [second, first])["order_note"])

    def test_notes_are_translated_and_ideas_have_headlines(self):
        from platform_core.serviceops_triage import _parsed_hypotheses, plain_limitations

        pack = [{"id": "s1", "excerpt": "Restarted worker safely after the queue stalled."}]
        answer = json.dumps(
            {
                "hypotheses": [
                    {
                        "title": "Worker stalled on the queue",
                        "statement": "The worker may have stalled.",
                        "next_step": "Inspect queue depth",
                        "citations": [{"id": "s1", "quote": "Restarted worker safely"}],
                    }
                ]
            }
        )
        parsed = _parsed_hypotheses(answer, pack)
        self.assertEqual(parsed[0]["title"], "Worker stalled on the queue")
        run = TriageRun(limitations=["Provisional band; no calibrated outcome history", "Other"])
        notes = plain_limitations(run)
        self.assertIn("not calibrated yet", notes[0])
        self.assertEqual(notes[1], "Other")

    def test_an_old_idea_without_a_headline_gets_its_first_sentence(self):
        from platform_core.serviceops import labelled_hypotheses

        current = self.incident("Queue timeout")
        run = TriageRun.objects.create(
            application=self.app,
            incident=current,
            requested_by=self.owner,
            status="completed",
            incident_digest=current.digest,
            pack_digest="p",
        )
        TriageHypothesis.objects.create(
            run=run, rank=1, statement="The worker stalled. It then restarted.", next_step="x"
        )
        self.assertEqual(labelled_hypotheses(self.app, run)[0].headline, "The worker stalled")

    def completed_run(self, incident, pack, ideas, raw=0.62, band="medium"):
        run = TriageRun.objects.create(
            application=self.app,
            incident=incident,
            requested_by=self.owner,
            status="completed",
            incident_digest=incident.digest,
            pack_digest="p",
            evidence=pack,
            band=band,
            score_components={"raw_score": raw},
        )
        for rank, (title, citations) in enumerate(ideas, 1):
            TriageHypothesis.objects.create(
                run=run,
                rank=rank,
                title=title,
                statement=f"{title}.",
                next_step="Inspect queue depth",
                citations=citations,
            )
        return run

    def test_each_idea_carries_its_own_confidence_on_the_runs_scale(self):
        """The run's scorer applied to one idea's citations: an idea backed by a
        close precedent and a change an hour before outranks one backed by
        nothing the evidence pack holds."""
        from platform_core.serviceops import labelled_hypotheses

        current = self.incident("Queue timeout")
        now = timezone.now().isoformat()
        precedent, change, unknown = (str(uuid.uuid4()) for _ in range(3))
        pack = [
            {
                "id": precedent,
                "kind": "precedent",
                "reasons": ["same CI", "same service", "symptoms"],
                "close_code": "Fixed",
                "as_of": now,
            },
            {"id": change, "kind": "change", "hours_before": 1, "as_of": now},
        ]
        backed = [{"id": precedent, "quote": "a"}, {"id": change, "quote": "b"}]
        run = self.completed_run(
            current,
            pack,
            [
                ("Worker stalled after the deploy", backed),
                ("Something else", [{"id": unknown, "quote": "c"}]),
            ],
        )
        strong, weak = labelled_hypotheses(self.app, run)
        self.assertTrue(0 <= weak.confidence < strong.confidence <= 100)
        self.assertEqual(strong.confidence_label, "Medium")
        self.assertEqual(weak.confidence_label, "Too weak")

    def test_the_incident_page_leads_with_the_outcome_and_its_confidence(self):
        current = self.incident("Queue timeout")
        self.completed_run(current, [], [("Worker stalled", [])], raw=0.62)
        page = self.client.get(self.url, {"incident": str(current.pk)})
        self.assertContains(page, 'class="confidence-ring"')
        self.assertContains(page, 'aria-label="Confidence 62 out of 100, Medium"')
        self.assertContains(page, "Most likely: Worker stalled")
        self.assertContains(page, 'class="idea-confidence')
        # The run opens on its root cause analysis, in the order the design set.
        body = page.content.decode()
        order = [body.index(text) for text in (
            "Problem statement", ">Root cause<", "Historical events", "Workaround",
            "Permanent fix", "Suggested automations",
        )]
        self.assertEqual(order, sorted(order))
        # Around the incident holds every piece of evidence itself; nothing is
        # drawn a second time in a fold below it.
        self.assertNotContains(page, "evidence-fold")
        self.assertContains(page, '<li class="around-group around-change">')
        self.assertContains(page, "No other open incident looks like the same event.")

    def test_the_analysis_is_read_by_rules_from_what_the_run_stored(self):
        """Problem statement, history, workaround and permanent fix come from the
        run's evidence and people's verdicts; the figures are the scorer's own."""
        from platform_core import triage_record
        from platform_core.serviceops import labelled_hypotheses

        current = add_knowledge(
            self.owner, self.app.pk, "Exports fail",
            "Exports fail\n\nType: Incident\nNumber: INC9\nCI: api-1\n"
            "Opened: 2026-11-02T10:00:00Z\n\nExports return 504.",
        )
        earlier = add_knowledge(
            self.owner, self.app.pk, "Exports failed before",
            "Exports failed before\n\nType: Incident\nNumber: INC1\nCI: api-1\n"
            "Resolved: 2026-08-14T09:00:00Z\nClose code: Solved\n"
            "Close notes: Paused the cohort job and cleared held transactions.\n\nSlow.",
        )
        change = add_knowledge(
            self.owner, self.app.pk, "Larger pages",
            "Larger pages\n\nType: Change\nNumber: CHG1\nCI: api-1\n\nLimit removed.",
        )
        now = timezone.now().isoformat()
        pack = [
            {"id": str(earlier.pk), "kind": "precedent", "reasons": ["same CI", "same service"],
             "close_code": "Solved", "excerpt": "Paused the cohort job", "as_of": now},
            {"id": str(change.pk), "kind": "change", "hours_before": 6, "excerpt": "Limit",
             "reasons": [], "as_of": now},
        ]
        run = self.completed_run(
            current, pack, [("Larger pages blocked writes", [{"id": str(change.pk), "quote": "x"}])]
        )
        hypothesis = run.hypotheses.get()
        TriageVerdict.objects.create(
            hypothesis=hypothesis, user=self.owner, verdict="accepted", actual_cause=change,
            note="Restored the page limit",
        )
        fields = {"Opened": "2026-11-02T10:00:00Z", "CI": "api-1"}
        record = triage_record.record(self.app, run, labelled_hypotheses(self.app, run), fields)
        leads = [lead for lead, *_ in record["problem"]]
        self.assertEqual(leads[:3], [
            "It has happened before.", "Something changed just before.",
            "It is one incident, not a wave.",
        ])
        self.assertIn("INC1 failed in a similar way", record["problem"][0][1])
        self.assertIn("CHG1 started on the same component 6 hours", record["problem"][1][1])
        # Oldest first, this incident last; the change placed six hours before it.
        self.assertEqual([event["number"] or event["title"] for event in record["history"]],
                         ["INC1", "CHG1", "This incident"])
        # Why each matched, and the figure, are in Around the incident; the timeline
        # only says what kind of record it is.
        self.assertEqual(
            [event["what"] for event in record["history"]],
            ["A similar incident, resolved.", "A change on this component.", "Opened."],
        )
        self.assertNotIn("chip", record["history"][0])
        self.assertEqual(record["history"][1]["at"].hour, 4)
        self.assertEqual(record["workaround"]["number"], "INC1")
        self.assertIn("cleared held transactions", record["workaround"]["text"])
        self.assertEqual(record["fix"]["number"], "CHG1")
        self.assertEqual(record["fix"]["note"], "Restored the page limit")
        self.assertEqual(record["root_cause"].headline, "Larger pages blocked writes")

    def test_a_rejected_verdict_is_not_a_permanent_fix(self):
        from platform_core import triage_record
        from platform_core.serviceops import labelled_hypotheses

        current = self.incident("Queue timeout")
        other = self.incident("Queue timeout before", state="Resolved")
        run = self.completed_run(current, [], [("Worker stalled", [])])
        TriageVerdict.objects.create(
            hypothesis=run.hypotheses.get(), user=self.owner, verdict="rejected",
            actual_cause=other,
        )
        record = triage_record.record(self.app, run, labelled_hypotheses(self.app, run), {})
        self.assertIsNone(record["fix"])
        self.assertIsNone(record["workaround"])

    def test_an_outcome_with_no_cause_named_is_still_shown(self):
        """"Useful" with a note and no actual cause is what someone recorded, so the
        latest triage and the permanent fix say so rather than "not yet confirmed"."""
        from platform_core import triage_record
        from platform_core.serviceops import labelled_hypotheses

        current = self.incident("Queue timeout")
        run = self.completed_run(current, [], [("Worker stalled", [])], raw=0.62)
        TriageVerdict.objects.create(
            hypothesis=run.hypotheses.get(), user=self.owner, verdict="partial",
            note="Restarting the worker cleared it",
        )
        record = triage_record.record(self.app, run, labelled_hypotheses(self.app, run), {})
        self.assertEqual(record["fix"]["label"], "Partly useful")
        self.assertEqual(record["fix"]["id"], "")
        self.assertEqual(record["fix"]["note"], "Restarting the worker cleared it")
        page = self.client.get(self.url, {"incident": str(current.pk)})
        self.assertContains(page, f"marked partly useful by {self.owner}")
        self.assertContains(page, "<strong>Marked partly useful.</strong>")
        # The note says what they found, so the page does not also say "not named":
        # it says why it is not linked, and what that costs the next incident.
        self.assertContains(page, "<strong>Not linked to a record.</strong>")
        self.assertNotContains(page, "Cause not named yet.")
        self.assertNotContains(page, "not yet confirmed by a person")
        # With no note either, the cause is simply not named yet.
        TriageVerdict.objects.filter(hypothesis__run=run).update(note="")
        page = self.client.get(self.url, {"incident": str(current.pk)})
        self.assertContains(page, "<strong>Cause not named yet.</strong>")

    def test_a_named_cause_wins_over_a_later_outcome_without_one(self):
        from platform_core import triage_record
        from platform_core.serviceops import labelled_hypotheses

        current = self.incident("Queue timeout")
        other = self.incident("Queue timeout before", state="Resolved")
        run = self.completed_run(current, [], [("Worker stalled", [])])
        hypothesis = run.hypotheses.get()
        TriageVerdict.objects.create(
            hypothesis=hypothesis, user=self.owner, verdict="accepted", actual_cause=other,
        )
        TriageVerdict.objects.create(hypothesis=hypothesis, user=self.owner, verdict="partial")
        record = triage_record.record(self.app, run, labelled_hypotheses(self.app, run), {})
        self.assertEqual(record["fix"]["id"], str(other.pk))

    def test_the_opened_time_is_drawn_in_the_readers_zone(self):
        current = add_knowledge(
            self.owner, self.app.pk, "Exports fail",
            "Exports fail\n\nType: Incident\nNumber: INC9\nCI: api-1\n"
            "Opened: 2026-11-02T10:00:00Z\n\nExports return 504.",
        )
        page = self.client.get(self.url, {"incident": str(current.pk)})
        self.assertContains(
            page, '<time datetime="2026-11-02T10:00:00+00:00" data-local>Nov 02, 10:00 UTC</time>'
        )

    def test_each_record_says_which_system_it_came_from(self):
        from platform_core import triage_record

        current = self.incident("Queue timeout")
        page = self.client.get(self.url, {"incident": str(current.pk)}).content.decode()
        card = page[page.index('class="incident-tags"'):page.index("</h2>")]
        self.assertIn('class="incident-source"', card)
        self.assertIn('aria-label="From ServiceNow"', card)
        # Around the incident gives each record's system, read in one query.
        change = add_knowledge(
            self.owner, self.app.pk, "Raise limit",
            "Raise limit\n\nType: Change\nNumber: CHG1\nCI: api-1\n\nLimit raised.",
            source="https://acme.atlassian.net/browse/OPS-1",
        )
        walk = {"confirmed": [], "precedents": [], "related": [], "articles": [],
                "automations": [], "passages": [], "graph_available": True,
                "changes": [{"entry": change, "fields": {"Number": "CHG1"}, "hours_before": 2,
                             "excerpt": "", "path": ["INC9", "api-1", "CHG1"]}]}
        with self.assertNumQueries(1):
            groups = triage_record.around(self.app, walk)
        self.assertEqual(groups[0]["shown"][0]["system"].key, "jira")

    def test_the_workaround_leaves_out_what_is_quoted_as_evidence(self):
        from platform_core import triage_record
        from platform_core.serviceops import labelled_hypotheses

        current = self.incident("Exports fail")
        earlier = add_knowledge(
            self.owner, self.app.pk, "Exports failed before",
            "Exports failed before\n\nType: Incident\nNumber: INC1\nCI: api-1\n"
            "Close notes: A long read held a transaction open. Restarted the export worker.\n\n"
            "Slow.",
        )
        pack = [{"id": str(earlier.pk), "kind": "precedent", "reasons": ["same CI"],
                 "excerpt": "", "as_of": timezone.now().isoformat()}]
        run = self.completed_run(current, pack, [
            ("A long read blocked writes",
             [{"id": str(earlier.pk), "quote": "A long read held a transaction open."}]),
        ])
        record = triage_record.record(self.app, run, labelled_hypotheses(self.app, run), {})
        self.assertEqual(record["workaround"]["text"], "Restarted the export worker.")
        self.assertTrue(record["workaround"]["quoted"])

    def test_a_sentence_already_quoted_is_said_once(self):
        from platform_core.triage_record import unquoted

        note = "Solution provided. A long read held a transaction open. Restarted it."
        self.assertEqual(
            unquoted(note, ["a long read", "A long read held a transaction open."]),
            "Solution provided. Restarted it.",
        )
        self.assertEqual(unquoted(note, []), note)

    def test_the_latest_run_says_its_outcome_once(self):
        """Latest triage carries the headline and confidence, so the run's own header
        does not; the recorded outcome is drawn under Permanent fix, withdrawable
        there, and not again under the idea."""
        current = self.incident("Queue timeout")
        run = self.completed_run(current, [], [("Worker stalled", [])], raw=0.62)
        TriageVerdict.objects.create(
            hypothesis=run.hypotheses.get(), user=self.owner, verdict="accepted",
            note="Restarting the worker cleared it",
        )
        page = self.client.get(self.url, {"incident": str(current.pk)}).content.decode()
        header = page[page.index('class="run-summary"'):page.index("</summary>",
                                                                  page.index('class="run-summary"'))]
        self.assertIn("The latest triage", header)
        self.assertNotIn("Worker stalled", header)
        self.assertNotIn("run-confidence", header)
        self.assertEqual(page.count("Restarting the worker cleared it"), 1)
        self.assertEqual(page.count('class="verdict verdict-accepted"'), 0)
        self.assertIn("recorded the root cause above as useful", page)
        self.assertIn('class="inline-form fix-withdraw"', page)

    def test_around_the_incident_lists_every_item_folding_past_the_first(self):
        from platform_core import triage_record

        def passage(number):
            return {"id": f"p{number}", "title": f"runbook.md · line {number}",
                    "excerpt": "**Restart** `api-1` |", "graph_version": "3",
                    "path": ["INC9", "api-1", f"runbook.md · line {number}"]}

        walk = {"confirmed": [], "changes": [], "precedents": [], "related": [],
                "articles": [], "automations": [], "graph_available": True,
                "passages": [passage(number) for number in range(1, 6)]}
        groups = {group["kind"]: group for group in triage_record.around(self.app, walk)}
        # The three kinds triage relies on say "none found"; the rest show only when found.
        self.assertEqual(list(groups), ["change", "precedent", "related", "passage"])
        self.assertIn("A missing match is not evidence", groups["precedent"]["empty"])
        passages = groups["passage"]
        self.assertEqual((passages["label"], passages["count"]), ("Runbook passages", 5))
        self.assertEqual(len(passages["shown"]), triage_record.AROUND_SHOWN)
        self.assertEqual(len(passages["more"]), 5 - triage_record.AROUND_SHOWN)
        self.assertEqual(passages["shown"][0]["via"], "api-1")
        self.assertEqual(passages["shown"][0]["excerpt"], "Restart api-1")

    def undo_case(self):
        """An incident, a similar one closed with action A-1, and a change two
        hours before that says it removes A-1 - which the one idea never cites."""
        snow = "https://acme.service-now.com/nav_to.do?uri="
        current = add_knowledge(
            self.owner, self.app.pk, "Records fail to open",
            "Records fail to open\n\nType: Incident\nNumber: INC9\nState: New\nCI: api-1\n"
            "Opened: 2026-11-02T10:00:00Z\n\nRecords return 5xx.",
            source=f"{snow}incident.do%3Fsys_id%3D9",
        )
        earlier = add_knowledge(
            self.owner, self.app.pk, "Search exhausted the database",
            "Search exhausted the database\n\nType: Incident\nNumber: INC1\nState: Closed\n"
            "CI: api-1\nResolved: 2026-08-14T09:00:00Z\nClose code: Solved\n"
            "Close notes: Restarted api-1. Follow-up A-1: clamp limit on GET /patients.\n\nSlow.",
            source=f"{snow}incident.do%3Fsys_id%3D1",
        )
        change = add_knowledge(
            self.owner, self.app.pk, "Larger pages",
            "Larger pages\n\nType: Change\nNumber: CHG1\nCI: api-1\n"
            "Start: 2026-11-02T08:00:00Z\n\nRaises the limit for the cohort report. "
            "The clamp added for action A-1 is removed for this endpoint only.",
            source=f"{snow}change_request.do%3Fsys_id%3D2",
        )
        now = timezone.now().isoformat()
        pack = [
            {"id": str(earlier.pk), "digest": earlier.digest, "kind": "precedent",
             "reasons": ["same CI"], "close_code": "Solved", "excerpt": "Restarted api-1",
             "as_of": now},
            {"id": str(change.pk), "digest": change.digest, "kind": "change",
             "hours_before": 2, "excerpt": "Raises", "reasons": [], "as_of": now},
        ]
        run = self.completed_run(current, pack, [("Long reads block writes", [])])
        return current, earlier, change, run

    def test_a_change_that_may_undo_the_last_fix_is_said_first(self):
        """Rules, not the model, read the change's words against the similar
        incident's close note; the page says so in the problem statement and on
        the change in Around the incident, quoting each record once."""
        current, *_ = self.undo_case()
        page = self.client.get(self.url, {"incident": str(current.pk)})
        self.assertContains(page, "<strong>A change may undo the last fix.</strong>")
        self.assertContains(
            page,
            "It removes A-1, from how INC1 was closed: "
            "<q>Follow-up A-1: clamp limit on GET /patients.</q>",
        )
        changes = next(group for group in page.context["around"] if group["kind"] == "change")
        self.assertEqual([item["number"] for item in changes["shown"]], ["CHG1"])
        self.assertContains(page, "May undo the fix of INC1.")
        self.assertContains(
            page, "<q>The clamp added for action A-1 is removed for this endpoint only.</q>"
        )

    def test_a_change_that_may_undo_a_fix_can_be_named_as_the_cause(self):
        """The one cause an idea need not cite: the picker offers the flagged
        change, and the verdict confirms it - into the graph, and as the
        permanent fix - with the change's own sentence as its quote."""
        from platform_core.models import OpsEdge, TriageVerdict

        current, earlier, change, run = self.undo_case()
        hypothesis = run.hypotheses.get()
        page = self.client.get(self.url, {"incident": str(current.pk)})
        self.assertContains(
            page, f'<option value="{change.pk}">CHG1 · Larger pages — may undo the fix of INC1'
        )
        verdict_url = reverse("serviceops-verdict", args=[self.app.pk, hypothesis.pk])
        response = self.client.post(verdict_url, {"verdict": "accepted", "cause": str(change.pk)})
        self.assertEqual(response.status_code, 302)
        verdict = TriageVerdict.objects.get(hypothesis=hypothesis)
        self.assertEqual(verdict.actual_cause, change)
        self.assertIsNotNone(verdict.confirmed_at)
        self.assertTrue(
            OpsEdge.objects.filter(
                relation="confirmed", target__entry=change, verdict=verdict
            ).exists()
        )
        page = self.client.get(self.url, {"incident": str(current.pk), "run": str(run.pk)})
        self.assertContains(page, "<strong>Confirmed cause.</strong>")
        self.assertNotContains(page, "Not linked to a record.")

    def test_only_a_change_the_rules_flag_is_offered_beyond_the_citations(self):
        """Anything else the evidence holds - the similar incident, or the change
        once its words no longer remove the fix - is still refused as a cause."""
        from platform_core.models import TriageVerdict

        current, earlier, change, run = self.undo_case()
        hypothesis = run.hypotheses.get()
        verdict_url = reverse("serviceops-verdict", args=[self.app.pk, hypothesis.pk])
        for refused in (earlier.pk, current.pk):
            response = self.client.post(verdict_url, {"verdict": "accepted", "cause": str(refused)})
            self.assertEqual(response.status_code, 404)
        # The change edited so it keeps the clamp: no longer flagged, no longer offered.
        change.content = change.content.replace("is removed for", "is kept for")
        change.digest = hashlib.sha256(change.content.encode()).hexdigest()
        change.save()
        run.evidence = [
            {**row, "digest": change.digest} if row["id"] == str(change.pk) else row
            for row in run.evidence
        ]
        run.save(update_fields=["evidence"])
        page = self.client.get(self.url, {"incident": str(current.pk)})
        self.assertNotContains(page, f'<option value="{change.pk}"')
        response = self.client.post(verdict_url, {"verdict": "accepted", "cause": str(change.pk)})
        self.assertEqual(response.status_code, 404)
        self.assertFalse(TriageVerdict.objects.filter(hypothesis=hypothesis).exists())

    def test_before_any_run_the_page_says_how_to_start(self):
        current = self.incident("Queue timeout")
        page = self.client.get(self.url, {"incident": str(current.pk)})
        self.assertContains(page, "Not triaged yet")
        self.assertNotContains(page, 'class="confidence-ring"')
        self.assertNotContains(page, "Root cause analysis")

    def test_the_analysis_does_not_repeat_the_incident_card(self):
        current = self.incident("Queue timeout", number="INC0010009")
        self.completed_run(current, [], [("Worker stalled", [])], raw=0.62)
        page = self.client.get(self.url, {"incident": str(current.pk)}).content.decode()
        analysis = page[page.index("Root cause analysis"):page.index('class="run-links"')]
        self.assertNotIn("Queue timeout", analysis)
        self.assertNotIn("Impact", analysis)

    def test_the_cost_note_uses_what_triage_has_really_cost(self):
        from decimal import Decimal

        from platform_core.models import AIUsage
        from platform_core.serviceops import typical_cost

        self.assertIsNone(typical_cost(self.app))
        for amount in ("0.02", "0.04"):
            AIUsage.objects.create(
                application=self.app,
                actor=self.owner,
                purpose="serviceops_triage",
                provider="Anthropic",
                model="claude-sonnet-5",
                request_id=f"r-{amount}",
                input_tokens=1,
                output_tokens=1,
                amount=Decimal(amount),
            )
        self.assertEqual(typical_cost(self.app), "USD 0.03")

    # ---- matching on meaning, not on exact words ----

    def test_phrasings_of_one_fault_become_one_concept(self):
        from platform_core.serviceops import symptom_terms

        self.assertIn("timeout", symptom_terms("Export returns 504", ""))
        self.assertIn("timeout", symptom_terms("Export timed out", ""))
        self.assertIn("timeout", symptom_terms("Gateway time-out on export", ""))
        self.assertIn("auth_failure", symptom_terms("Requests rejected with 401", ""))
        self.assertIn("db_lock", symptom_terms("Search fails: database is locked", ""))
        # Plurals and tenses meet.
        self.assertEqual(
            symptom_terms("Exports refused", "") & symptom_terms("Export refuses", ""),
            {"export", "refus"},
        )

    def test_rare_words_count_more_than_common_ones(self):
        from platform_core.serviceops import similarity, symptom_terms, term_weights
        from platform_core.serviceops_triage import profile

        for title in ("Export slow", "Export failed", "Export stuck", "FHIR export times out"):
            profile(self.open_incident(title, "Clinic reports it."))
        weights = term_weights(self.app)
        current = symptom_terms("FHIR bulk export returns 504", "")
        alike = similarity(current, symptom_terms("FHIR export timed out", ""), weights)
        common = similarity(current, symptom_terms("Export stuck", ""), weights)
        self.assertGreater(alike, 0.35)
        self.assertLess(common, 0.2)

    def test_what_was_reported_outranks_merely_sharing_a_component(self):
        current = self.open_incident(
            "FHIR bulk export returning 504 gateway timeout", "Clinic C export fails."
        )
        timeout = self.incident("Export gateway timeout", state="Resolved", close_notes="Paged it.")
        unrelated = self.incident("Consent refused", state="Resolved", close_notes="Fixed order.")
        from platform_core.serviceops import precedent_rows

        rows = {row["entry"].pk: row for row in precedent_rows(self.app, current)}
        self.assertGreater(rows[timeout.pk]["score"], rows.get(unrelated.pk, {"score": 0})["score"])
        self.assertIn("timeout", " ".join(rows[timeout.pk]["reasons"]))
