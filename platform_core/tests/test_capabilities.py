"""Business capabilities: the hierarchy, the mapping, the rules, ranking and search.

What must hold: an application mapped to no capability reads exactly as it did
(prompt, rubric, fingerprint, ranking); only an organization's administrators
change its hierarchy and only an owner maps an application; a source is tagged
by its own words or a person, never by a model; ranking by capability moves
nothing unless switched on and named; and searching across applications reaches
only applications the person could already open.
"""

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from platform_core import capabilities, hierarchy, ontology
from platform_core.graph_ai import rubric
from platform_core.graphs import fingerprint, rebuild
from platform_core.models import (
    Application,
    ApplicationCapability,
    ApplicationFeature,
    ApplicationGrant,
    AuditEvent,
    Capability,
    GraphRevision,
    Job,
    KnowledgeEntry,
    KnowledgeGraph,
    Organization,
    OrganizationMember,
    Portfolio,
    Product,
    User,
)
from platform_core.ontology import CORE, HEALTHCARE
from platform_core.workbench import add_knowledge

from . import test_documents


class OntologyTests(SimpleTestCase):
    def test_no_capability_is_the_registry_itself(self):
        self.assertIs(ontology.with_capabilities(CORE, ""), CORE)
        self.assertIs(ontology.with_capabilities(HEALTHCARE, "  \n"), HEALTHCARE)
        self.assertEqual(rubric(CORE), "ontology-1")
        self.assertTrue(CORE.plain)

    def test_a_capability_list_adds_a_type_two_relations_and_its_names(self):
        derived = ontology.with_capabilities(CORE, "Scheduling (CD.SCH)")
        self.assertEqual(derived.check(), [])
        self.assertFalse(derived.plain)
        self.assertEqual(derived.key, "")
        self.assertIn("Capability", derived.types)
        self.assertEqual(
            derived.typed("Component", "enables", "Capability"),
            ("Component", "realizes", "Capability"),
        )
        self.assertEqual(
            derived.typed("Runbook", "supports", "Capability"),
            ("Runbook", "supports", "Capability"),
        )
        self.assertIn("Scheduling (CD.SCH)", derived.prompt())
        self.assertNotIn("Capability", CORE.prompt())
        self.assertTrue(rubric(derived).startswith("ontology-1-cap-"))
        self.assertIs(ontology.with_capabilities(CORE, "Scheduling (CD.SCH)"), derived)

    def test_another_list_is_another_rubric_and_a_pack_keeps_its_own(self):
        one = ontology.with_capabilities(HEALTHCARE, "A (A)")
        two = ontology.with_capabilities(HEALTHCARE, "B (B)")
        self.assertEqual(one.check(), [])
        self.assertNotEqual(rubric(one), rubric(two))
        self.assertTrue(rubric(one).startswith("ontology-1-healthcare-1-cap-"))

    def test_boost_is_stable_and_moves_nothing_when_nothing_is_preferred(self):
        items = [("a", 1), ("b", 2), ("c", 1), ("d", 3)]
        self.assertIs(capabilities.boost(items, frozenset(), lambda i: i[1]), items)
        self.assertEqual(
            capabilities.boost(items, frozenset({"1"}), lambda i: i[1]),
            [("a", 1), ("c", 1), ("b", 2), ("d", 3)],
        )
        self.assertEqual(
            capabilities.boost(items, frozenset({"1", "2", "3"}), lambda i: i[1]), items
        )


class CapabilityFixture(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        self.org = self.app.product.portfolio.organization
        self.contributor = User.objects.create_user("contributor")
        OrganizationMember.objects.create(organization=self.org, user=self.contributor)
        ApplicationGrant.objects.create(
            application=self.app, user=self.contributor, role="contributor"
        )
        self.care = Capability.objects.create(
            organization=self.org, code="CD", name="Care delivery"
        )
        self.access = Capability.objects.create(
            organization=self.org, code="CD.PA", name="Patient access", parent=self.care
        )
        self.schedule = Capability.objects.create(
            organization=self.org,
            code="CD.PA.SCH",
            name="Appointment scheduling",
            parent=self.access,
            keywords="booking, appointments",
        )
        self.consent = Capability.objects.create(
            organization=self.org,
            code="CD.CON",
            name="Consent management",
            parent=self.care,
            keywords="consent",
        )

    def map(self, *caps):
        capabilities.set_mapping(self.owner, self.app, [c.pk for c in caps])
        self.app.refresh_from_db()


class HierarchyScreenTests(CapabilityFixture):
    def url(self):
        return reverse("organization-capabilities", args=[self.org.pk])

    def test_only_an_organization_administrator_opens_it(self):
        self.client.force_login(self.viewer, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        self.assertEqual(
            self.client.post(self.url(), {"action": "add", "code": "X", "name": "X"}).status_code,
            404,
        )
        self.assertFalse(Capability.objects.filter(code="X").exists())
        self.client.force_login(self.owner, backend="django.contrib.auth.backends.ModelBackend")
        page = self.client.get(self.url())
        self.assertContains(page, "Care delivery › Patient access › Appointment scheduling")
        self.assertContains(page, "L3")

    def test_add_change_retire_and_restore_are_audited(self):
        response = self.client.post(
            self.url(),
            {"action": "add", "code": "CD.PA.REG", "name": "Registration", "parent": "CD.PA"},
        )
        self.assertEqual(response.status_code, 302)
        added = Capability.objects.get(code="CD.PA.REG")
        self.assertEqual(added.parent, self.access)
        self.client.post(
            self.url(),
            {
                "action": "change",
                "capability": added.pk,
                "code": "CD.PA.REG",
                "name": "Patient registration",
                "parent": str(self.access.pk),
                "keywords": "intake",
            },
        )
        self.client.post(self.url(), {"action": "retire", "capability": added.pk})
        added.refresh_from_db()
        self.assertEqual(
            (added.name, added.keywords, added.active), ("Patient registration", "intake", False)
        )
        self.client.post(self.url(), {"action": "restore", "capability": added.pk})
        self.assertEqual(
            list(
                AuditEvent.objects.filter(action__startswith="capability.")
                .order_by("created_at")
                .values_list("action", flat=True)
            ),
            [
                "capability.created",
                "capability.changed",
                "capability.retired",
                "capability.restored",
            ],
        )

    def test_a_duplicate_code_or_a_loop_is_refused(self):
        page = self.client.post(self.url(), {"action": "add", "code": "CD", "name": "Again"})
        self.assertContains(page, "already a capability")
        page = self.client.post(
            self.url(),
            {"action": "change", "capability": self.care.pk, "code": "CD", "name": "Care",
             "parent": "CD.PA.SCH"},
        )
        self.assertContains(page, "cannot sit under itself")
        self.care.refresh_from_db()
        self.assertIsNone(self.care.parent_id)

    def test_import_adds_updates_and_refuses_the_whole_file_on_one_bad_row(self):
        bad = "code,name,parent_code,keywords\nOPS,Operations,,\nOPS.INC,Incidents,NOPE,\n"
        page = self.client.post(self.url(), {"action": "import", "rows": bad})
        self.assertContains(page, "Row 2: no capability NOPE")
        self.assertFalse(Capability.objects.filter(code="OPS").exists())
        good = 'OPS.INC,Incident handling,OPS,"outage, incident"\nOPS,Operations,,\nCD,Care,,\n'
        self.client.post(self.url(), {"action": "import", "rows": good})
        self.assertEqual(Capability.objects.get(code="OPS.INC").parent.code, "OPS")
        self.assertEqual(Capability.objects.get(code="CD").name, "Care")
        event = AuditEvent.objects.get(action="capability.imported")
        self.assertEqual(event.details, {"added": 2, "updated": 1})

    def test_deleting_the_organization_removes_its_capabilities(self):
        self.map(self.access)
        hierarchy.set_active(self.admin, self.org, False)
        hierarchy.delete(self.admin, self.org, self.org.name)
        self.assertFalse(Capability.objects.filter(organization=self.org).exists())
        self.assertFalse(ApplicationCapability.objects.exists())


class MappingTests(CapabilityFixture):
    def test_mapping_writes_what_extraction_reads_and_asks_for_a_refresh(self):
        before = fingerprint(self.app.pk)
        self.assertIs(ontology.for_application(self.app.pk), CORE)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(
                reverse("application-capabilities", args=[self.app.pk]),
                {"action": "map", "capability": [str(self.access.pk)]},
            )
        self.app.refresh_from_db()
        self.assertEqual(
            self.app.capability_names.splitlines(),
            ["Appointment scheduling (CD.PA.SCH)", "Patient access (CD.PA)"],
        )
        domain = ontology.for_application(self.app.pk)
        self.assertIn("Appointment scheduling (CD.PA.SCH)", domain.capabilities)
        self.assertNotEqual(fingerprint(self.app.pk), before)
        # The status strip reads the same fingerprint without a query of its own.
        self.assertEqual(
            fingerprint(self.app.pk), fingerprint(self.app.pk, ontology.for_app(self.app))
        )
        self.assertTrue(Job.objects.filter(kind="graph_refresh", subject=str(self.app.pk)).exists())
        self.assertTrue(AuditEvent.objects.filter(action="application.capabilities_set").exists())

    def test_unmapping_returns_to_exactly_the_core(self):
        before = fingerprint(self.app.pk)
        self.map(self.access)
        self.map()
        self.assertEqual(self.app.capability_names, "")
        self.assertIs(ontology.for_application(self.app.pk), CORE)
        self.assertEqual(fingerprint(self.app.pk), before)

    def test_renaming_a_mapped_capability_changes_the_list(self):
        self.map(self.access)
        capabilities.change(
            self.owner, self.org, self.schedule,
            {"code": "CD.PA.SCH", "name": "Scheduling", "parent": "CD.PA"},
        )
        self.app.refresh_from_db()
        self.assertIn("Scheduling (CD.PA.SCH)", self.app.capability_names)
        capabilities.set_active(self.owner, self.org, self.schedule, False)
        self.app.refresh_from_db()
        self.assertNotIn("CD.PA.SCH", self.app.capability_names)

    def test_only_an_owner_maps_and_another_organizations_capability_is_ignored(self):
        url = reverse("application-capabilities", args=[self.app.pk])
        self.client.force_login(
            self.contributor, backend="django.contrib.auth.backends.ModelBackend"
        )
        self.assertIn(self.client.get(url).status_code, {403, 404})
        self.client.post(url, {"action": "map", "capability": [str(self.access.pk)]})
        self.assertFalse(ApplicationCapability.objects.exists())
        elsewhere = Organization.objects.create(name="Elsewhere")
        foreign = Capability.objects.create(organization=elsewhere, code="F", name="Foreign")
        capabilities.set_mapping(self.owner, self.app, [foreign.pk])
        self.assertFalse(ApplicationCapability.objects.exists())


class TaggingTests(CapabilityFixture):
    def entry(self, title, content, source=""):
        return add_knowledge(self.owner, self.app.pk, title, content, source=source)

    def test_a_title_naming_one_capability_tags_it_by_rule(self):
        self.map(self.care)
        entry = self.entry("Appointment scheduling runbook", "# Steps\nRestart the service.")
        answer = capabilities.of(entry, self.app)
        self.assertEqual((answer.capability.code, answer.source), ("CD.PA.SCH", "rule"))
        self.assertIn("Appointment scheduling runbook", answer.lines)

    def test_a_parent_beside_its_child_is_the_child_and_two_rivals_are_neither(self):
        self.map(self.care)
        child = self.entry("Patient access: booking", "# Appointment scheduling\nText.")
        self.assertEqual(capabilities.of(child, self.app).capability.code, "CD.PA.SCH")
        both = self.entry("Consent and booking", "Text only.")
        # Two rivals: the rules name neither, and the one mapped capability is lent.
        self.assertEqual(capabilities.of(both, self.app).source, "application")
        self.map(self.access, self.consent)
        self.assertIsNone(capabilities.of(both, self.app).capability)

    def test_one_mapped_capability_is_lent_and_a_person_always_wins(self):
        self.map(self.consent)
        entry = self.entry("Release notes", "Nothing about anything.")
        answer = capabilities.of(entry, self.app)
        self.assertEqual((answer.capability.code, answer.source), ("CD.CON", "application"))
        self.map(self.care)
        page = self.client.post(
            reverse("knowledge-detail", args=[self.app.pk, entry.pk]),
            {"action": "set_capability", "capability": str(self.schedule.pk)},
        )
        self.assertEqual(page.status_code, 302)
        entry.refresh_from_db()
        answer = capabilities.of(entry, self.app)
        self.assertEqual((answer.capability.code, answer.source), ("CD.PA.SCH", "person"))
        self.assertTrue(AuditEvent.objects.filter(action="knowledge.capability_set").exists())
        detail = self.client.get(reverse("knowledge-detail", args=[self.app.pk, entry.pk]))
        self.assertContains(detail, "Business capability")
        self.assertContains(detail, "Set by a person")

    def test_a_viewer_cannot_set_it_and_an_unserved_capability_is_refused(self):
        self.map(self.access)
        entry = self.entry("Notes", "Text.")
        self.client.force_login(self.viewer, backend="django.contrib.auth.backends.ModelBackend")
        self.client.post(
            reverse("knowledge-detail", args=[self.app.pk, entry.pk]),
            {"action": "set_capability", "capability": str(self.schedule.pk)},
        )
        self.client.force_login(self.owner, backend="django.contrib.auth.backends.ModelBackend")
        self.client.post(
            reverse("knowledge-detail", args=[self.app.pk, entry.pk]),
            {"action": "set_capability", "capability": str(self.consent.pk)},
        )
        entry.refresh_from_db()
        self.assertIsNone(entry.capability_id)

    def test_a_person_s_choice_follows_the_record_into_its_next_import(self):
        self.map(self.care)
        first = self.entry("CARE-1", "Text", source="https://jira.example/browse/CARE-1")
        capabilities.set_source(self.owner, self.app, first, self.consent.pk)
        again = self.entry("CARE-1", "Text changed", source="https://jira.example/browse/CARE-1")
        self.assertEqual(again.capability_id, self.consent.pk)

    def test_tags_are_read_once_and_follow_a_text_change(self):
        self.map(self.care)
        entry = self.entry("Consent management", "Text.")
        self.assertEqual(capabilities.tags(self.app), {str(entry.pk): str(self.consent.pk)})
        KnowledgeEntry.objects.filter(pk=entry.pk).update(title="Booking", digest="changed")
        self.assertEqual(capabilities.tags(self.app), {str(entry.pk): str(self.schedule.pk)})

    def test_the_quality_tab_shows_coverage_only_for_a_mapped_application(self):
        url = reverse("graph", args=[self.app.pk]) + "?tab=quality"
        self.assertNotContains(self.client.get(url), "Knowledge by business capability")
        self.map(self.care)
        self.entry("Consent management", "Text.")
        rebuild(self.app.pk)
        self.assertContains(self.client.get(url), "Knowledge by business capability")


class RankingTests(CapabilityFixture):
    def setUp(self):
        super().setUp()
        self.map(self.care)
        self.general = add_knowledge(
            self.owner, self.app.pk, "Platform overview",
            "Every patient record is exported nightly.",
        )
        self.consent_doc = add_knowledge(
            self.owner, self.app.pk, "Consent management",
            "A patient record is exported only with consent.",
        )

    def test_nothing_moves_until_an_owner_switches_it_on(self):
        question = "When is a patient record exported under consent?"
        self.assertEqual(capabilities.preferred(self.app.pk, question), frozenset())
        capabilities.set_ranking(self.owner, self.app, True)
        self.assertEqual(
            capabilities.preferred(self.app.pk, question), frozenset({str(self.consent_doc.pk)})
        )
        self.assertEqual(capabilities.preferred(self.app.pk, "Who exports records?"), frozenset())
        self.assertTrue(
            AuditEvent.objects.filter(action="knowledge.capability_ranking_on").exists()
        )

    def test_keyword_answers_put_the_capability_first_when_on(self):
        from platform_core.workbench import retrieve

        question = "patient record exported nightly consent"
        before = [entry.pk for _, entry, _ in retrieve(self.app, question)]
        capabilities.set_ranking(self.owner, self.app, True)
        after = [entry.pk for _, entry, _ in retrieve(self.app, question)]
        self.assertEqual(sorted(before), sorted(after))
        self.assertEqual(after[0], self.consent_doc.pk)

    def test_graph_answers_keep_every_citation_and_reorder_only(self):
        from platform_core.graph_ai import citations_from

        rebuild(self.app.pk)
        data = GraphRevision.objects.filter(application=self.app).latest("number").data
        question = "patient record exported nightly consent"
        before = [c["id"] for c in citations_from(self.app.pk, data, 1, question)]
        capabilities.set_ranking(self.owner, self.app, True)
        after = [c["id"] for c in citations_from(self.app.pk, data, 1, question)]
        self.assertEqual(sorted(before), sorted(after))
        if before:
            self.assertEqual(after[0], str(self.consent_doc.pk))

    def test_the_owner_switch_is_on_the_settings_page(self):
        url = reverse("application-capabilities", args=[self.app.pk])
        self.client.post(url, {"action": "ranking_on"})
        self.assertTrue(KnowledgeGraph.objects.get(application=self.app).capability_ranking)
        self.assertContains(self.client.get(url), "Switch off")


class PortfolioSearchTests(CapabilityFixture):
    def publish(self, app, text, author=None):
        add_knowledge(author or self.owner, app.pk, "Consent rule", text)
        rebuild(app.pk)
        GraphRevision.objects.filter(application=app).update(published_at="2026-01-01T00:00Z")

    def setUp(self):
        super().setUp()
        self.publish(self.app, "Exports need patient consent.")
        product = self.app.product
        self.second = Application.objects.create(name="Second", product=product)
        ApplicationGrant.objects.create(
            application=self.second, user=self.contributor, role="contributor"
        )
        ApplicationGrant.objects.create(application=self.second, user=self.owner, role="viewer")
        self.publish(self.second, "Consent is recorded at intake.", self.contributor)
        # Granted to someone else only: never searched, never named.
        self.hidden = Application.objects.create(name="Hidden", product=product)
        stranger = User.objects.create_user("stranger")
        OrganizationMember.objects.create(organization=self.org, user=stranger)
        ApplicationGrant.objects.create(application=self.hidden, user=stranger, role="owner")
        self.publish(self.hidden, "Consent secrets nobody here may read.", stranger)

    def search(self, **params):
        return self.client.get(reverse("portfolio-search"), {"q": "consent", **params})

    def test_it_searches_only_what_the_person_may_open(self):
        page = self.search()
        self.assertContains(page, "Primary · Knowledge v1")
        self.assertContains(page, "Second · Knowledge v1")
        # The sidebar names every application to an organization administrator;
        # the results never name or quote one the person cannot open.
        results = page.content.decode().split('id="search-results"', 1)[1]
        self.assertNotIn("Hidden", results)
        self.assertNotIn("secrets", results)
        event = AuditEvent.objects.get(action="search.portfolio")
        self.assertEqual(event.details["applications"], 2)

    def test_a_feature_switched_off_is_skipped_and_filters_narrow_it(self):
        ApplicationFeature.objects.create(
            application=self.second, key="knowledge", enabled=False
        )
        page = self.search()
        self.assertNotContains(page, "Second · Knowledge")
        ApplicationFeature.objects.filter(application=self.second).delete()
        ApplicationCapability.objects.create(application=self.second, capability=self.consent)
        page = self.search(capability=str(self.consent.pk))
        self.assertContains(page, "Second · Knowledge v1")
        self.assertNotContains(page, "Primary · Knowledge")

    def test_a_filter_from_outside_the_person_s_choices_is_ignored(self):
        theirs = Organization.objects.create(name="O")
        other = Portfolio.objects.create(name="Theirs", organization=theirs)
        product = Product.objects.create(name="X", portfolio=other)
        page = self.search(portfolio=str(other.pk), product=str(product.pk))
        self.assertContains(page, "Primary · Knowledge v1")

    def test_an_application_with_nothing_published_says_so(self):
        GraphRevision.objects.filter(application=self.second).update(published_at=None)
        page = self.search()
        self.assertContains(page, "Second:")
