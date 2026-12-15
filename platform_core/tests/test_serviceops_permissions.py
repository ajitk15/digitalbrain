"""An incident its source system hides from someone is hidden in ServiceOps too.

Jira calls an issue type "Incident", so an enforcing Jira connector fills the
ServiceOps list, the operations graph and triage's evidence with records that
some members may not open. Every other screen asked `visible_to`; ServiceOps did
not. One incident here (its title is the marker, its number the second one) is
open to the owner alone, and every ServiceOps surface is read by both people.
"""

import json
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.http import Http404
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from platform_core import permissions
from platform_core.api_auth import issue, reset_throttle
from platform_core.models import (
    AIConfiguration,
    ApiToken,
    AutomationRun,
    KnowledgeEntry,
    TriageHypothesis,
    TriageRun,
)
from platform_core.ops_graph import explorer_data, neighbourhood
from platform_core.serviceops_triage import evidence_pack, execute_run, queue_run

from .test_ops_graph import Fixtures

MARKER = "Payroll export timed out"
NUMBER = "INC777"


@override_settings(
    DOCUMENT_AUTO_CONVERT=False,
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class ServiceOpsPermissionTests(Fixtures, TestCase):
    def setUp(self):
        super().setUp()
        reset_throttle()
        AIConfiguration.objects.filter(application=self.app).update(enabled=False)
        # The viewer is made a contributor: every refusal below is the source
        # system's, never the role's.
        self.app.grants.filter(user=self.viewer).update(role="contributor")
        self.open = self.incident("INC9", "Export times out for clinic C", "504 Gateway Timeout.")
        self.secret = self.incident(
            NUMBER, MARKER, "Bulk export 504 gateway timeout.", resolved=True
        )
        self.restrict(self.owner)

    def restrict(self, *people):
        KnowledgeEntry.objects.filter(pk=self.secret.pk).update(
            access_principals=[str(person.pk) for person in people],
            access_checked_at=timezone.now(),
        )
        self.secret.refresh_from_db()

    def read(self, user, url, status=200):
        self.client.force_login(user)
        response = self.client.get(url)
        self.assertEqual(response.status_code, status, url)
        return response.content.decode()

    def assertHidden(self, body, where):
        for word in (MARKER, NUMBER, str(self.secret.pk)):
            self.assertNotIn(word, body, where)

    def page(self, incident, run=None):
        url = reverse("serviceops", args=[self.app.pk]) + f"?incident={incident.pk}"
        return url + (f"&run={run.pk}" if run else "")

    def test_the_list_holds_only_incidents_the_reader_may_open(self):
        url = reverse("serviceops", args=[self.app.pk]) + "?show=all"
        self.assertIn(MARKER, self.read(self.owner, url))
        body = self.read(self.viewer, url)
        self.assertHidden(body, "incident list")
        # The count is the reader's own too: one incident, never two.
        self.assertIn('All <span class="count">1</span>', body)

    def test_a_hidden_incident_is_not_found(self):
        self.read(self.owner, self.page(self.secret))
        self.read(self.viewer, self.page(self.secret), 404)
        self.client.force_login(self.viewer)
        response = self.client.post(
            reverse("serviceops", args=[self.app.pk]), {"incident": self.secret.pk}
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(TriageRun.objects.exists())

    def test_the_neighbourhood_of_an_open_incident_names_no_hidden_one(self):
        self.assertIn(MARKER, self.read(self.owner, self.page(self.open)))
        self.assertHidden(self.read(self.viewer, self.page(self.open)), "incident page")
        walked = neighbourhood(self.app, self.open, self.owner)
        shown = {row["entry"].pk for row in walked["precedents"]}
        self.assertIn(self.secret.pk, shown)
        # Nobody named is nobody allowed: the walk fails closed.
        for viewer in (self.viewer, None):
            walk = neighbourhood(self.app, self.open, viewer)
            self.assertNotIn(self.secret.pk, {row["entry"].pk for row in walk["precedents"]})

    def test_triage_hands_the_model_only_what_the_asker_may_open(self):
        self.assertIn(
            str(self.secret.pk),
            {row["id"] for row in evidence_pack(self.app, self.open, viewer=self.owner)[0]},
        )
        pack = json.dumps(evidence_pack(self.app, self.open, viewer=self.viewer)[0], default=str)
        self.assertHidden(pack, "evidence pack")
        run = execute_run(queue_run(self.viewer, self.app.pk, self.open))
        self.assertHidden(json.dumps([run.evidence, run.phases], default=str), "run evidence")
        with self.assertRaises(ValidationError):
            queue_run(self.viewer, self.app.pk, self.secret)

    def test_a_run_about_a_hidden_incident_is_not_found_or_listed(self):
        run = execute_run(queue_run(self.owner, self.app.pk, self.secret))
        runs = reverse("serviceops-runs", args=[self.app.pk])
        one = reverse("serviceops-run", args=[self.app.pk, run.pk])
        self.assertIn(MARKER, self.read(self.owner, runs))
        self.read(self.owner, one)
        self.assertHidden(self.read(self.viewer, runs), "runs list")
        self.read(self.viewer, one, 404)
        self.read(self.viewer, f"{runs}?incident={self.secret.pk}", 404)

    def test_a_hidden_incidents_ideas_are_not_waiting_on_the_reader(self):
        run = execute_run(queue_run(self.owner, self.app.pk, self.secret))
        TriageRun.objects.filter(pk=run.pk).update(status="completed")
        TriageHypothesis.objects.create(run=run, rank=1, statement="An idea", citations=[])
        home = reverse("application", args=[self.app.pk])
        said = "with ideas nobody has assessed"
        self.assertIn(said, self.read(self.owner, home))
        self.assertNotIn(said, self.read(self.viewer, home))

    def test_the_map_draws_no_hidden_incident(self):
        self.assertIn(MARKER, json.dumps(explorer_data(self.app, self.owner)))
        for viewer in (self.viewer, None):
            self.assertHidden(json.dumps(explorer_data(self.app, viewer)), "operations layer")

    def test_automations_offer_and_take_no_hidden_incident(self):
        """Owner-only screens; the second owner is not on the issue's list."""
        self.app.grants.filter(user=self.viewer).update(role="owner")
        url = reverse("serviceops-automations", args=[self.app.pk])
        self.assertHidden(self.read(self.viewer, url), "run automation")
        automation = self.record(
            "Restart export",
            {"Type": "Automation", "State": "Active", "Platform": "AWX", "Automation ID": "7"},
            "Restarts the export worker.",
            "https://awx.example/7",
        )
        response = self.client.post(
            reverse("serviceops-automation-simulate", args=[self.app.pk, automation.pk]),
            {"incident": self.secret.pk},
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(AutomationRun.objects.exists())
        # One recorded while they could open it names it in its receipt no longer.
        AutomationRun.objects.create(
            application=self.app,
            automation=automation,
            incident=self.secret,
            requested_by=self.owner,
            mode="real",
            platform="AWX",
            status="succeeded",
            request={"job": "7", "inputs": {"incident": NUMBER}},
            outcome="Done.",
        )
        self.assertHidden(self.read(self.viewer, url), "automation receipts")

    def test_a_verdict_cannot_name_or_judge_a_hidden_incident(self):
        run = execute_run(queue_run(self.owner, self.app.pk, self.secret))
        idea = TriageHypothesis.objects.create(run=run, rank=1, statement="An idea", citations=[])
        self.client.force_login(self.viewer)
        response = self.client.post(
            reverse("serviceops-verdict", args=[self.app.pk, idea.pk]), {"verdict": "accepted"}
        )
        self.assertEqual(response.status_code, 404)

    def test_the_triage_api_says_there_is_no_such_incident(self):
        prefix, secret, digest = issue()
        ApiToken.objects.create(
            application=self.app, user=self.viewer, name="t", prefix=prefix, digest=digest
        )
        response = self.client.post(
            reverse("api-triage", args=[self.app.pk]),
            json.dumps({"incident_id": str(self.secret.pk)}),
            content_type="application/json",
            headers={"Authorization": f"Bearer {secret}"},
        )
        self.assertEqual(response.status_code, 404)
        self.assertHidden(response.content.decode(), "triage API")
        self.assertFalse(TriageRun.objects.exists())

    def test_access_withdrawn_or_expired_closes_it_and_access_restored_opens_it(self):
        url = reverse("serviceops", args=[self.app.pk]) + "?show=all"
        self.restrict(self.owner, self.viewer)
        self.assertIn(MARKER, self.read(self.viewer, url))
        self.restrict(self.owner)
        self.assertHidden(self.read(self.viewer, url), "after withdrawal")
        self.restrict(self.owner, self.viewer)
        self.assertIn(MARKER, self.read(self.viewer, url))
        KnowledgeEntry.objects.filter(pk=self.secret.pk).update(
            access_checked_at=timezone.now() - timedelta(hours=permissions.EXPIRES_HOURS + 1)
        )
        for user in (self.owner, self.viewer):
            self.assertHidden(self.read(user, url), "check expired")

    def test_refusals_are_raised_before_anything_is_written(self):
        from platform_core.automation_execution import readable_incident

        with self.assertRaises(Http404):
            readable_incident(self.app, self.viewer, self.secret.pk)
        self.assertEqual(readable_incident(self.app, self.owner, self.secret.pk), self.secret)
