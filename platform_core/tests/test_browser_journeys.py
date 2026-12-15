"""Role journeys in a real browser at phone, tablet and desktop sizes (tracker E5-E10).

Owners, contributors and viewers, on an empty application and a populated one
(sources, a published version, an incident), each open home, the Overview,
setup, chat, ServiceOps, the graph and Documents at 390x844, 768x1024 and
1280x720. On every page the same measurable checks run:

- the page answers (a role refused a screen is recorded, never counted as fine);
- nothing is wider than the window (page-wide horizontal overflow);
- every section of the application's menu is inside the window, its label
  not cut inside its own cell: reachable without a scroll nobody can see
  (the phone's one sideways-scrolling row hid ServiceOps and Chat past the edge);
- the setup strip's line is not cut off (an ellipsis hid the next step);
- the knowledge cycle's six tiles never leave one alone on a row;
- every image decodes (the logo, default or an organization's own);
- no script or CSP error.

Interaction counts are measured by clicking: the Overview to an application,
and from there to the screen where an investigation starts. With
REVALIDATION_EVIDENCE set, the results are written there as JSON and a
screenshot of each page at each size for the owner is kept.
"""

import json
from pathlib import Path

from django.urls import reverse
from django.utils import timezone

from platform_core.graphs import build_graph, sources_for
from platform_core.models import ApplicationGrant, GraphRevision, OrganizationMember, User
from platform_core.workbench import add_knowledge

from . import test_browser
from .evidence import evidence_folder

SIZES = {"phone": (390, 844), "tablet": (768, 1024), "desktop": (1280, 720)}
PAGES = ("application", "dashboard", "onboarding", "chat", "serviceops", "graph", "documents")

MEASURE = r"""() => {
  const width = window.innerWidth;
  const overflow = document.scrollingElement.scrollWidth - width;
  const menu = [...document.querySelectorAll('.application-menu a')].map((a) => {
    const r = a.getBoundingClientRect();
    return {label: a.textContent.trim(), left: Math.round(r.left), right: Math.round(r.right),
            fits: `${a.scrollWidth}/${a.clientWidth}x${a.scrollHeight}/${a.clientHeight}`,
            visible: r.width > 0 && r.left >= -1 && r.right <= width + 1
              && a.scrollWidth <= a.clientWidth + 1 && a.scrollHeight <= a.clientHeight + 1};
  });
  // What sticks out furthest past the window's right edge, named by tag and class,
  // so a failure in another browser's fonts says what to fix.
  let widest = null;
  if (overflow > 1) {
    let most = width + 1;
    for (const el of document.body.querySelectorAll('*')) {
      const right = el.getBoundingClientRect().right;
      if (right > most) {
        most = right;
        const parent = el.parentElement.className || el.parentElement.tagName;
        const name = [el.tagName.toLowerCase(), ...el.classList].join('.');
        const text = el.textContent.trim().slice(0, 40);
        widest = `${parent} > ${name} "${text}" ends at ${Math.round(right)}px`;
      }
    }
  }
  const strip = document.querySelector('.setup-text');
  const stripCut = strip ? strip.scrollWidth > strip.clientWidth + 1 : null;
  const tiles = [...document.querySelectorAll('.cycle .cycle-stage')];
  const rows = {};
  tiles.forEach((t) => { const top = Math.round(t.getBoundingClientRect().top);
                         rows[top] = (rows[top] || 0) + 1; });
  const perRow = Object.keys(rows).sort((a, b) => a - b).map((k) => rows[k]);
  const lonely = perRow.length > 1 && perRow[perRow.length - 1] === 1;
  const broken = [...document.images].filter((i) => i.complete && i.naturalWidth === 0)
    .map((i) => i.getAttribute('src'));
  return {overflow, widest, menu, broken,
          hidden: menu.filter((m) => !m.visible).map((m) => `${m.label} (${m.fits})`),
          stripCut, cycleRows: perRow, lonelyTile: lonely,
          setupPrompts: document.querySelectorAll('.setup-strip').length
            + [...document.querySelectorAll('.attention-list a')]
                .filter((a) => /Continue setup|See setup progress/.test(a.textContent)).length};
}"""


class JourneyTests(test_browser.BrowserTestCase):
    # Every problem, not the first: a font another platform draws wider has
    # failed more than one page at once.
    maxDiff = None

    def setUp(self):
        super().setUp()
        self.contributor = User.objects.create_user("contributor")
        OrganizationMember.objects.create(
            organization=self.app.product.portfolio.organization, user=self.contributor
        )
        ApplicationGrant.objects.create(
            application=self.app, user=self.contributor, role="contributor"
        )
        self.people = {"owner": self.owner, "contributor": self.contributor, "viewer": self.viewer}
        self.evidence = evidence_folder()

    def populate(self):
        for title, text in (
            ("Retention policy", "Audit events are kept for six years."),
            ("Consent export runbook", "Exports run nightly; the on-call engineer checks them."),
        ):
            add_knowledge(self.owner, self.app.pk, title, text)
        add_knowledge(
            self.owner, self.app.pk, "Queue timeout",
            "Queue timeout\n\nType: Incident\nNumber: INC0010001\nPriority: 2\nState: New\n"
            "Service: Orders\nCI: api-1\nClose notes: \n\nQueue workers time out.",
            source="https://acme.service-now.com/nav_to.do?uri=incident.do%3Fsys_id%3D1",
        )
        entries = list(sources_for(self.app.pk))
        data, quality = build_graph(entries, len(entries))
        GraphRevision.objects.create(
            application=self.app, number=1, fingerprint="journey", data=data,
            quality=quality, published_at=timezone.now(),
        )

    def url(self, name):
        if name == "dashboard":
            return f"{self.live_server_url}{reverse(name)}"
        return f"{self.live_server_url}{reverse(name, args=[self.app.pk])}"

    def walk(self, state):
        rows = []
        for role, user in self.people.items():
            self.sign_in(user)
            for size, (width, height) in SIZES.items():
                self.page.set_viewport_size({"width": width, "height": height})
                for name in PAGES:
                    response = self.page.goto(self.url(name))
                    self.page.wait_for_load_state("networkidle")
                    found = self.page.evaluate(MEASURE)
                    rows.append({"state": state, "role": role, "size": size, "page": name,
                                 "status": response.status, **found})
                    if self.evidence and role == "owner" or (
                        self.evidence and role == "viewer" and name == "application"
                    ):
                        folder = Path(self.evidence, "screens")
                        folder.mkdir(exist_ok=True)
                        self.page.screenshot(path=str(folder / f"{state}-{role}-{name}-{size}.png"))
        return rows

    def problems(self, rows):
        found = []
        for row in rows:
            where = f"{row['state']}/{row['role']}/{row['size']}/{row['page']}"
            if row["status"] >= 500:
                found.append(f"{where}: HTTP {row['status']}")
            if row["overflow"] > 1:
                found.append(
                    f"{where}: page {row['overflow']}px wider than the window ({row['widest']})"
                )
            if row["hidden"]:
                found.append(f"{where}: menu items off screen {row['hidden']}")
            if row["stripCut"]:
                found.append(f"{where}: setup strip text cut off")
            if row["lonelyTile"]:
                found.append(f"{where}: a cycle tile alone on its row {row['cycleRows']}")
            if row["broken"]:
                found.append(f"{where}: images that did not load {row['broken']}")
            if row["page"] == "application" and row["setupPrompts"] > 1:
                found.append(f"{where}: {row['setupPrompts']} setup prompts")
        return found

    def test_every_role_page_and_size_on_an_empty_and_a_populated_application(self):
        rows = self.walk("empty")
        self.populate()
        rows += self.walk("populated")
        if self.evidence:
            Path(self.evidence, "E-browser-journeys.json").write_text(
                json.dumps({"rows": rows, "problems": self.problems(rows)}, indent=1),
                encoding="utf-8",
            )
        self.assertEqual(self.problems(rows), [])
        # Every role reached home, setup and Documents at every size.
        for role in self.people:
            for size in SIZES:
                for page in ("application", "onboarding", "documents"):
                    statuses = {r["status"] for r in rows
                                if (r["role"], r["size"], r["page"]) == (role, size, page)}
                    self.assertEqual(statuses, {200}, (role, size, page))
        self.assertNoScriptErrors()

    def test_an_application_is_two_clicks_away_and_an_investigation_three(self):
        self.populate()
        counts = {}
        for size, (width, height) in SIZES.items():
            self.page.set_viewport_size({"width": width, "height": height})
            self.page.goto(f"{self.live_server_url}{reverse('dashboard')}")
            clicks = 0
            home = reverse("application", args=[self.app.pk])
            link = self.page.locator(f"main a[href='{home}']").first
            if not link.is_visible():
                link = self.page.locator(f"a[href='{home}']:visible").first
            link.click()
            clicks += 1
            self.page.wait_for_selector("h1")
            reached_app = clicks
            self.page.locator(
                f".app-actions a[href='{reverse('serviceops', args=[self.app.pk])}']"
            ).click()
            clicks += 1
            self.page.wait_for_selector("h1")
            # The investigation starts with the next press: a triage control is on screen.
            triage = self.page.locator("form button:has-text('Triage'), a:has-text('Triage')")
            self.assertGreater(triage.count(), 0, f"no triage control at {size}")
            counts[size] = {"overview_to_application": reached_app,
                            "application_to_investigation_start": clicks + 1}
            self.assertLessEqual(reached_app, 2)
            self.assertLessEqual(clicks + 1, 3)
        if self.evidence:
            Path(self.evidence, "E-interaction-counts.json").write_text(
                json.dumps(counts, indent=1), encoding="utf-8"
            )
        self.assertNoScriptErrors()

    def test_setup_is_reachable_from_the_keyboard_on_a_phone(self):
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.page.goto(self.url("application"))
        target = reverse("onboarding", args=[self.app.pk])
        presses = 0
        for _ in range(60):
            presses += 1
            self.page.keyboard.press("Tab")
            if self.page.evaluate("document.activeElement.getAttribute('href') || ''") == target:
                break
        else:
            self.fail("setup was not reached by Tab within 60 presses")
        self.page.keyboard.press("Enter")
        self.page.wait_for_selector("#stage-select")
        self.assertIn(target, self.page.url)
        if self.evidence:
            Path(self.evidence, "E-keyboard.json").write_text(
                json.dumps({"tab_presses_to_setup_on_phone": presses}), encoding="utf-8"
            )
        self.assertNoScriptErrors()
