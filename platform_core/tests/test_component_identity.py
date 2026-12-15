"""One name in two applications is a possible link until people say otherwise (H10)."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.test import override_settings
from django.urls import reverse

from platform_core import identity, stewardship
from platform_core.models import (
    ApplicationGrant,
    AuditEvent,
    ComponentIdentity,
    KnowledgeEntry,
    OperationsGraph,
)

from . import test_stewardship
from .test_stewardship import main

REPO, OTHER = "acme/patient-api", "acme/patient-api-legacy"


@override_settings(
    DOCUMENT_AUTO_CONVERT=False,
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class ComponentIdentityTests(test_stewardship.Base):
    incident = test_stewardship.ImpactTests.incident

    def setUp(self):
        super().setUp()
        self.second = self.second_application("Second")
        self.third = self.second_application("Third")
        self.first = self.incident(self.app, 1, "patient-api")
        self.incident(self.second, 2, "patient_api")
        self.incident(self.third, 3, "Patient API")

    def groups(self, user=None, name="patient-api"):
        rows, _ = stewardship.component_impact(user or self.owner, name)
        found, systems = identity.grouped(rows)
        return [(g.state, [r["application"].name for r in g.rows]) for g in found], systems

    def say(self, app, value, kind="repository", name="patient-api", user=None):
        stewardship.component_impact(self.owner, name)  # as the page does, before the form is sent
        return identity.record(user or self.owner, app.pk, name, kind, value)

    def test_a_shared_name_alone_is_only_possible(self):
        self.assertEqual(
            self.groups(), ([("possible", [self.app.name, "Second", "Third"])], 0)
        )
        page = self.client.get(reverse("component-impact"), {"q": "patient-api"})
        self.assertContains(page, "Matched by name only")
        self.assertContains(page, "nothing says whether these are one system")
        self.assertNotContains(page, "Confirmed</span>")
        # And why each record is listed at all.
        self.assertContains(page, "CI: patient-api")

    def test_the_same_identifier_confirms_and_another_separates(self):
        self.say(self.app, REPO)
        self.assertEqual(
            self.groups(), ([("identified", [self.app.name]), ("possible", ["Second", "Third"])], 1)
        )
        self.say(self.second, REPO.upper())
        self.say(self.third, OTHER)
        self.assertEqual(
            self.groups(),
            ([("confirmed", [self.app.name, "Second"]), ("identified", ["Third"])], 2),
        )
        page = self.client.get(reverse("component-impact"), {"q": "patient-api"})
        self.assertContains(page, "This name is used for 2 different systems.")
        self.assertContains(page, "Same system in 2 applications")

    def test_two_kinds_of_identifier_cannot_be_compared(self):
        self.say(self.app, REPO)
        self.say(self.second, "svc-4471", kind="catalogue")
        groups, systems = self.groups()
        self.assertEqual([state for state, _ in groups], ["identified", "identified", "possible"])
        self.assertEqual(systems, 1)
        # One application recording both joins them.
        self.say(self.third, REPO)
        self.say(self.third, "svc-4471", kind="catalogue")
        self.assertEqual(self.groups()[0], [("confirmed", [self.app.name, "Second", "Third"])])

    def test_identifiers_that_contradict_are_said_to(self):
        for app, repository in ((self.app, REPO), (self.second, OTHER)):
            self.say(app, repository)
            self.say(app, "svc-4471", kind="catalogue")
        groups, systems = self.groups()
        self.assertEqual(groups[0], ("disputed", [self.app.name, "Second"]))
        self.assertEqual(systems, 2)

    def test_the_same_system_is_found_under_its_other_name(self):
        self.incident(self.second, 5, "member-service")
        self.say(self.app, REPO)
        self.say(self.second, REPO, name="member-service")
        rows, _ = stewardship.component_impact(self.owner, "patient-api")
        self.assertIn(("Second", "member-service"),
                      [(row["application"].name, row["name"]) for row in rows])
        self.assertEqual(self.groups()[0][0], ("confirmed", [self.app.name, "Second"]))

    def test_an_identifier_never_says_what_a_person_may_not_open(self):
        """Not through a link from a name only a hidden record uses."""
        self.incident(self.second, 5, "member-service")
        self.say(self.app, REPO)
        self.say(self.second, REPO, name="member-service")
        reader = self.person("reader", "viewer")
        ApplicationGrant.objects.create(application=self.second, user=reader, role="viewer")
        self.hide(self.first, self.owner)
        rows, _ = stewardship.component_impact(reader, "patient-api")
        self.assertEqual([(r["application"].name, r["name"]) for r in rows],
                         [("Second", "patient_api")])
        # An application they cannot open gives neither its rows nor its identifier.
        ApplicationGrant.objects.filter(application=self.second, user=reader).delete()
        self.assertEqual(self.groups(reader), ([], 0))
        self.client.force_login(reader)
        page = self.client.get(reverse("component-impact"), {"q": "patient-api"})
        self.assertNotIn(REPO, main(page))

    def test_who_may_record_one_and_what_it_may_say(self):
        viewer = self.person("looker", "viewer")
        with self.assertRaises(PermissionDenied):
            self.say(self.app, REPO, user=viewer)
        with self.assertRaises(Http404):
            self.say(self.second, REPO, user=self.writer)  # no grant there
        for kind, value in (("repository", "patient-api"), ("catalogue", "a b"), ("url", "x")):
            with self.subTest(kind=kind), self.assertRaises(ValidationError):
                self.say(self.app, value, kind=kind)
        with self.assertRaises(Http404):
            self.say(self.app, REPO, name="never-named")
        self.hide(self.first, self.owner)
        with self.assertRaises(Http404):
            self.say(self.app, REPO, user=self.writer)  # the only record naming it is hidden
        self.assertEqual(ComponentIdentity.objects.count(), 0)

    def test_it_is_recorded_taken_back_and_audited_from_the_page(self):
        url = reverse("component-identity", args=[self.app.pk])
        self.client.get(reverse("component-impact"), {"q": "patient-api"})
        form = {"q": "patient-api", "name": "patient-api", "kind": "repository"}
        response = self.client.post(url, {**form, "identifier": REPO})
        self.assertRedirects(response, reverse("component-impact") + "?q=patient-api")
        self.assertEqual(ComponentIdentity.objects.get().identifier, REPO)
        self.assertContains(self.client.post(url, {**form, "identifier": "nope"}, follow=True),
                            "A repository is written owner/name.")
        self.client.post(url, {**form, "identifier": ""})
        self.assertFalse(ComponentIdentity.objects.exists())
        self.assertEqual(
            list(AuditEvent.objects.filter(action__startswith="component.")
                 .order_by("created_at").values_list("action", flat=True)),
            ["component.identified", "component.identity_removed"],
        )

    def test_it_outlives_a_rebuild_and_goes_when_nothing_names_it(self):
        self.say(self.app, REPO)
        OperationsGraph.objects.filter(application=self.app).delete()
        self.assertEqual(self.groups()[0][0], ("identified", [self.app.name]))
        KnowledgeEntry.objects.filter(pk=self.first.pk).update(active=False)
        self.assertEqual(self.groups()[0], [("possible", ["Second", "Third"])])
