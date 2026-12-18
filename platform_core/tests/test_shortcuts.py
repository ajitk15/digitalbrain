"""The switcher, recents and pins: they order what a person may open, never widen it."""

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from platform_core.models import (
    Application,
    ApplicationGrant,
    ApplicationShortcut,
    Organization,
    OrganizationMember,
    Portfolio,
    Product,
    User,
)
from platform_core.shortcuts import MAX_CARDS, PAGE, featured, find
from platform_core.templatetags.workspace import TREE_APPLICATIONS


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ShortcutTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(name="Acme")
        self.portfolio = Portfolio.objects.create(name="Care", organization=self.organization)
        self.product = Product.objects.create(name="Path", portfolio=self.portfolio)
        self.user = User.objects.create_user("reader")
        OrganizationMember.objects.create(organization=self.organization, user=self.user)
        self.client.force_login(self.user)

    def application(self, name, role="viewer", product=None, grant=True):
        app = Application.objects.create(
            name=name, product=product or self.product, setup_completed_at=timezone.now()
        )
        if grant:
            ApplicationGrant.objects.create(application=app, user=self.user, role=role)
        return app

    def many(self, count, start=0):
        apps = Application.objects.bulk_create(
            Application(
                name=f"Service {number:03}",
                slug=f"service-{number}",
                product=self.product,
                setup_completed_at=timezone.now(),
            )
            for number in range(start, start + count)
        )
        ApplicationGrant.objects.bulk_create(
            ApplicationGrant(application=app, user=self.user, role="viewer") for app in apps
        )
        return apps

    def names(self, **wanted):
        return [app.name for app in find(self.user, **wanted)[0]]

    # ---- recents and pins ----

    def test_opening_an_application_puts_it_first_and_moving_within_it_writes_once(self):
        alpha, beta = self.application("Alpha"), self.application("Beta")
        self.assertEqual(self.names(), ["Alpha", "Beta"])
        self.client.get(reverse("application", args=[beta.pk]))
        self.assertEqual(self.names(), ["Beta", "Alpha"])
        first = ApplicationShortcut.objects.get(application=beta).visited_at
        self.client.get(reverse("chat", args=[beta.pk]))
        self.assertEqual(ApplicationShortcut.objects.get(application=beta).visited_at, first)
        self.client.get(reverse("application", args=[alpha.pk]))
        self.client.get(reverse("application", args=[beta.pk]))
        self.assertGreater(ApplicationShortcut.objects.get(application=beta).visited_at, first)

    def test_a_refused_page_is_not_a_visit(self):
        hidden = self.application("Hidden", grant=False)
        self.assertEqual(
            self.client.get(reverse("application", args=[hidden.pk])).status_code, 404
        )
        self.assertFalse(ApplicationShortcut.objects.exists())

    def test_a_pin_comes_before_a_recent_and_can_be_taken_off(self):
        alpha, beta = self.application("Alpha"), self.application("Beta")
        self.client.get(reverse("application", args=[alpha.pk]))
        url = reverse("application-pin", args=[beta.pk])
        self.assertRedirects(
            self.client.post(url, {"pinned": "1"}), reverse("application", args=[beta.pk])
        )
        self.assertEqual(self.names()[0], "Beta")
        self.assertEqual(self.names(pinned=True), ["Beta"])
        self.client.post(url, {"pinned": "0"})
        self.assertEqual(self.names(pinned=True), [])

    def test_a_pin_needs_a_grant_and_a_post(self):
        hidden = self.application("Hidden", grant=False)
        url = reverse("application-pin", args=[hidden.pk])
        self.assertEqual(self.client.post(url, {"pinned": "1"}).status_code, 404)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertFalse(ApplicationShortcut.objects.exists())

    def test_a_pin_comes_back_to_the_list_as_it_was_filtered(self):
        app = self.application("Alpha")
        response = self.client.post(
            reverse("application-pin", args=[app.pk]),
            {"pinned": "1", "next": "applications", "q": "al & p", "evil": "https://x"},
        )
        self.assertEqual(response.url, reverse("applications") + "?q=al+%26+p")

    def test_one_persons_shortcuts_are_not_anothers(self):
        app = self.application("Alpha")
        self.application("Beta")
        other = User.objects.create_user("other")
        ApplicationShortcut.objects.create(
            user=other, application=app, pinned_at=timezone.now()
        )
        self.assertEqual(self.names(pinned=True), [])

    # ---- search ----

    def test_a_name_that_starts_with_the_search_comes_first(self):
        for name in ("Billing portal", "Portal", "Care portal", "Portal admin"):
            self.application(name)
        self.assertEqual(
            self.names(query="portal"), ["Portal", "Portal admin", "Billing portal", "Care portal"]
        )
        self.assertEqual(self.names(query="portal bill"), ["Billing portal"])
        self.assertEqual(len(self.names(query="acme care")), 4)  # by where it sits
        self.assertEqual(self.names(query="nothing"), [])

    def test_the_page_says_what_was_searched_and_pages(self):
        self.many(PAGE + 5)
        url = reverse("applications")
        page = self.client.get(url)
        self.assertContains(page, "data-switch data-place", count=PAGE)
        self.assertContains(page, "Page 1 of 2")
        self.assertContains(self.client.get(url, {"page": 2}), "data-switch data-place", count=5)
        found = self.client.get(url, {"q": "Service 054"})
        self.assertContains(found, "data-switch data-place", count=1)
        escaped = self.client.get(url, {"q": "<script>x"})
        self.assertNotContains(escaped, "<script>x")
        self.assertContains(escaped, "No application you can open matches")

    def test_revoking_a_grant_updates_results_counts_recents_and_pins(self):
        kept, lost = self.application("Kept"), self.application("Lost")
        self.client.get(reverse("application", args=[lost.pk]))
        self.client.post(reverse("application-pin", args=[lost.pk]), {"pinned": "1"})
        url = reverse("applications")
        self.assertContains(self.client.get(url), "2 applications")
        ApplicationGrant.objects.filter(application=lost, user=self.user).delete()
        for query in ({}, {"q": "Lost"}, {"show": "pinned"}):
            page = self.client.get(url, query)
            self.assertNotContains(page, str(lost.pk))
        self.assertContains(self.client.get(url), "1 application</p>")
        home = self.client.get(reverse("dashboard"))
        self.assertNotContains(home, str(lost.pk))
        self.assertContains(home, kept.name)
        # Disabled above it, the same: the list reads what may be opened now.
        Portfolio.objects.filter(pk=self.portfolio.pk).update(active=False)
        self.assertNotContains(self.client.get(url), kept.name)

    def test_another_organizations_applications_never_appear(self):
        elsewhere = Product.objects.create(
            name="Path",
            portfolio=Portfolio.objects.create(
                name="Care", organization=Organization.objects.create(name="Other")
            ),
        )
        self.application("Alpha")
        foreign = self.application("Alpha", product=elsewhere, grant=False)
        page = self.client.get(reverse("applications"), {"product": str(elsewhere.pk)})
        self.assertNotContains(page, str(foreign.pk))
        self.assertNotContains(page, str(elsewhere.pk))

    # ---- the Overview and the sidebar at scale ----

    def test_the_overview_draws_a_few_and_reaches_the_rest(self):
        apps = self.many(MAX_CARDS + 8)
        last = apps[-1]
        self.client.get(reverse("application", args=[last.pk]))
        page = self.client.get(reverse("dashboard"))
        self.assertContains(page, 'class="app-row"', count=MAX_CARDS)
        self.assertContains(page, f"All {MAX_CARDS + 8} applications")
        shown, more = featured(self.user, apps)
        self.assertTrue(more)
        self.assertEqual(shown[0].pk, last.pk)

    def test_the_sidebar_names_each_product_once_past_the_limit(self):
        apps = self.many(TREE_APPLICATIONS)
        page = self.client.get(reverse("audit")).content.decode()
        self.assertIn(str(apps[0].pk), page)
        extra = self.many(1, TREE_APPLICATIONS)[0]
        page = self.client.get(reverse("audit")).content.decode()
        self.assertNotIn(str(apps[0].pk), page)
        self.assertIn(f"{TREE_APPLICATIONS + 1} applications</a>", page)
        self.assertIn(f"?product={self.product.pk}", page)
        # The one somebody is in is still named, and its branch open.
        page = self.client.get(reverse("application", args=[extra.pk])).content.decode()
        self.assertIn(f'href="{reverse("application", args=[extra.pk])}" aria-current="page"', page)

    # ---- the sidebar reads what it draws (Run 14) ----

    def tree(self, application=None):
        from django.test import RequestFactory

        from platform_core.services import begin_feature_cache, end_feature_cache
        from platform_core.templatetags.workspace import organization_tree

        request = RequestFactory().get("/")
        request.user = self.user
        token = begin_feature_cache()
        try:
            return organization_tree({"request": request, "application": application})["tree"]
        finally:
            end_feature_cache(token)

    def row(self, app, current=False, accessible=True):
        from platform_core.services import purposes

        serving = purposes(app) if accessible else []
        one = serving[0] if len(serving) == 1 else "both" if serving else ""
        return {"id": app.pk, "name": app.name, "current": current, "accessible": accessible,
                "active": app.active, "logo_digest": app.logo_digest if accessible else "",
                "identity_icon": app.identity_icon if accessible else "", "purpose": one,
                "purpose_label": " + ".join(label.title() for label in serving)}

    def test_the_sidebar_says_what_each_application_is_and_whether_it_opens(self):
        from platform_core.models import ApplicationFeature

        OrganizationMember.objects.filter(user=self.user).update(is_admin=True)
        engineering = self.application("Eng")
        ApplicationFeature.objects.create(application=engineering, key="service_ops",
                                          enabled=False)
        operations = self.application("Ops", role="owner")
        for key in ("code_graph", "code_factory"):
            ApplicationFeature.objects.create(application=operations, key=key, enabled=False)
        both = self.application("Both")
        Application.objects.filter(pk=both.pk).update(identity_icon="pulse", logo_digest="a" * 64)
        both.refresh_from_db()
        locked = self.application("Locked", grant=False)
        Application.objects.filter(pk=locked.pk).update(identity_icon="pulse")
        off = self.application("Off", grant=False)
        Application.objects.filter(pk=off.pk).update(active=False)
        off.refresh_from_db()
        other = Product.objects.create(name="Alt", portfolio=self.portfolio)
        alt = self.application("Alt app", product=other)
        empty = Product.objects.create(name="Empty", portfolio=self.portfolio)
        products = [
            {"id": other.pk, "name": "Alt", "open": True, "applications": [self.row(alt)]},
            {"id": empty.pk, "name": "Empty", "open": True, "applications": []},
            {"id": self.product.pk, "name": "Path", "open": True, "applications": [
                self.row(both, current=True), self.row(engineering),
                self.row(locked, accessible=False), self.row(off, accessible=False),
                self.row(operations)]},
        ]
        self.assertEqual(self.tree(both), [{
            "id": self.organization.pk, "name": "Acme", "selected": False, "can_create": True,
            "portfolios": [{"id": self.portfolio.pk, "name": "Care", "open": True,
                            "products": products}]}])
        self.assertEqual({row["purpose"] for row in products[2]["applications"]},
                         {"engineering", "operations", "both", ""})

    def test_a_folded_sidebar_builds_and_judges_only_what_it_draws(self):
        """Past `TREE_APPLICATIONS` the sidebar draws the one application somebody is in, but
        it made every one it listed - an application, its product and portfolio each - and
        read the purposes of all of them: at 500, the same rows again on every page."""
        from unittest.mock import patch

        from platform_core.templatetags import workspace

        apps = self.many(TREE_APPLICATIONS + 5)
        Application.objects.filter(pk=apps[1].pk).update(active=False)
        locked = self.application("Locked", grant=False)
        OrganizationMember.objects.filter(user=self.user).update(is_admin=True)
        current = apps[3]
        made, judged = [], []
        original, judge = Application.from_db.__func__, workspace.purposes_for

        def counted(cls, *args, **kwargs):
            made.append(cls)
            return original(cls, *args, **kwargs)

        def spy(listed):
            listed = list(listed)
            judged.append(len(listed))
            return judge(listed)

        with patch.object(Application, "from_db", classmethod(counted)), \
                patch.object(workspace, "purposes_for", spy):
            inside, outside = self.tree(current), self.tree()
        for tree, drawn in ((inside, [self.row(current, current=True)]), (outside, [])):
            branch = tree[0]["portfolios"][0]
            self.assertEqual(branch["open"], bool(drawn))
            # The disabled one and the locked one are listed, and counted as nothing to open.
            self.assertEqual(branch["products"], [{
                "id": self.product.pk, "name": "Path", "open": bool(drawn),
                "applications": drawn, "more": TREE_APPLICATIONS + 4}])
        self.assertEqual((len(made), judged), (0, []))


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ApplicationHomeTests(TestCase):
    """One next task, how current the answers are, and only what the role may do."""

    def setUp(self):
        from . import test_documents

        test_documents.DocumentTests.setUp(self)
        self.app.grants.filter(user=self.viewer).update(role="viewer")
        self.url = reverse("application", args=[self.app.pk])

    def home(self, user):
        self.client.force_login(user)
        return self.client.get(self.url).content.decode()

    def test_one_next_task_for_each_role(self):
        for user in (self.owner, self.viewer):
            self.assertEqual(self.home(user).count('class="next-task'), 1, user)
        self.assertIn("Continue setup", self.home(self.owner))
        # Setup is the owner's: a viewer is pointed at what they can do.
        self.assertIn('class="next-task"', self.home(self.viewer))
        self.assertNotIn("Continue setup</a></div>", self.home(self.viewer))

    def test_every_action_offered_opens_for_that_role_and_says_what_it_does(self):
        import re

        owner, viewer = self.home(self.owner), self.home(self.viewer)
        for label in ("Analyze a ticket", "Triage an incident"):
            self.assertIn(label, owner)
            self.assertNotIn(label, viewer)
        for label in ("View ticket analyses", "View investigations"):
            self.assertIn(label, viewer)
        links = re.findall(r'<a class="button[^"]*" href="([^"]+)"', viewer)
        links += re.findall(r'<li><a href="([^"]+)">', viewer)
        self.assertTrue(links)
        for link in links:
            self.assertEqual(self.client.get(link.replace("&amp;", "&")).status_code, 200, link)

    def test_it_says_what_answers_and_when_it_last_changed(self):
        from platform_core.models import GraphRevision
        from platform_core.workbench import add_knowledge

        self.assertIn("No knowledge is published yet", self.home(self.owner))
        add_knowledge(self.owner, self.app.pk, "Runbook", "Restart the worker.")
        self.assertIn("a source was added or updated", self.home(self.owner))
        GraphRevision.objects.create(
            application=self.app,
            number=7,
            fingerprint="old",
            data={"sources": [], "nodes": [], "edges": []},
            quality={},
            published_at=timezone.now(),
        )
        page = self.home(self.owner)
        self.assertIn("<strong>Knowledge v7</strong>", page)
        self.assertIn("version 7 was published", page)

    def test_a_change_nobody_may_open_is_not_the_last_change(self):
        from platform_core.models import KnowledgeEntry
        from platform_core.workbench import add_knowledge

        entry = add_knowledge(self.owner, self.app.pk, "Private issue", "Body.")
        KnowledgeEntry.objects.filter(pk=entry.pk).update(
            access_principals=[str(self.owner.pk)], access_checked_at=timezone.now()
        )
        self.assertIn("a source was added or updated", self.home(self.owner))
        self.assertNotIn("a source was added or updated", self.home(self.viewer))

    def test_the_cycle_is_folded_below_the_daily_work(self):
        page = self.home(self.owner)
        self.assertLess(page.index("Where to start"), page.index("The knowledge cycle"))
        self.assertIn('<details class="card section onboard-cycle">', page)
