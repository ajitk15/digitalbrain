"""Every desktop screen photographed over one synthetic workspace (Run 11).

`REVALIDATION_EVIDENCE` names where the pictures go; without it there is nothing to
keep and the class is skipped. The same two files run under the release before and the
release after, which is what makes a pair of pictures a comparison: same records, same
role, same window, same clock. Beside each picture its figures: how far down the page
its work starts, how much of it is in the window before anybody scrolls, and for the
Overview and an application's home the queries and time they cost.
"""

import json
import os
import statistics
import time
from datetime import timedelta
from pathlib import Path
from unittest import skipUnless

from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from platform_core.models import ApplicationGrant, KnowledgeEntry, KnowledgeGraph, User

from . import test_documents
from .desktop_fixture import Workspace
from .evidence import evidence_folder
from .test_browser import BrowserTestCase

WINDOWS = {"1920x1080": (1920, 1080), "1366x768": (1366, 768)}
#: A few screens, or one window, while a page is being worked on. Unset is all.
ONLY = {name for name in os.environ.get("GALLERY_ONLY", "").split(",") if name}
#: A 1366x768 laptop at 125% and a 1536x864 one at 150%.
SCALED = {"1366x768-at-125": (1093, 614), "1536x864-at-150": (1024, 576)}

#: Where the work starts and how much of it needs no scroll. `frame` is every bar,
#: menu and heading above the page's own content.
MEASURE = r"""() => {
  const top = (el) => el ? Math.round(el.getBoundingClientRect().top) : null;
  const inView = (el) => {
    const box = el.getBoundingClientRect();
    return box.width && box.height && box.top >= 0 && box.bottom <= window.innerHeight;
  };
  const whole = (selector) => [...document.querySelectorAll(selector)].filter(inView).length;
  // One application may be named twice, as a recent link and as a row of the list
  // below it. So each drawing is counted apart, and the applications by their own
  // id, once each (tracker E27; `applications_whole` used to add the two up).
  const applications = () => {
    const drawn = {
      recent_links_whole: 'main .resume-list a',
      application_rows_whole: 'main .app-row, main tr:has(a[data-switch])',
      application_cards_whole: 'main .app-card',
      application_alone_whole: 'main .only-app h2 a',
    };
    const home = /^\/applications\/([0-9a-f-]{36})\/$/;
    const named = (el) => [el, ...el.querySelectorAll('a[href]')]
      .map((link) => home.exec(link.getAttribute('href') || '')?.[1]).find(Boolean);
    const seen = new Set();
    const found = {};
    for (const [key, selector] of Object.entries(drawn)) {
      const ids = [...document.querySelectorAll(selector)].filter(inView).map(named)
        .filter(Boolean);
      ids.forEach((id) => seen.add(id));
      found[key] = ids.length;
    }
    return {applications_in_view: seen.size, ...found};
  };
  const h1 = document.querySelector('main h1');
  return {
    heading_top: top(h1),
    heading_bottom: h1 ? Math.round(h1.getBoundingClientRect().bottom) : null,
    page_height: document.scrollingElement.scrollHeight,
    incidents_whole: whole('.incident-table tbody tr'),
    attention_whole: whole('.attention-list > li'),
    ...applications(),
    rows_whole: whole('main tbody tr'),
    // The first thing on the page to work with, whatever it is drawn as.
    work_top: top(document.querySelector(
      'main .attention-list > li, main tbody tr, #graph-canvas, main .ask-box, main .next-task')),
    first_application_bottom: (() => {
      const el = document.querySelector('main a[data-switch], main .app-card, main .app-row, '
        + 'main .resume-list a');
      return el ? Math.round(el.getBoundingClientRect().bottom) : null;
    })(),
    main_links_whole: whole('main a[href]'),
    filled_buttons: [...document.querySelectorAll(
      'main .button:not(.secondary):not(.danger)')]
      .filter((el) => el.getBoundingClientRect().height).length,
  };
}"""


@skipUnless(os.environ.get("REVALIDATION_EVIDENCE"), "REVALIDATION_EVIDENCE names no folder.")
class DesktopGalleryTests(BrowserTestCase):
    #: GALLERY_BROWSER=edge takes them in Edge, in a folder of that name.
    channel = "msedge" if os.environ.get("GALLERY_BROWSER") == "edge" else BrowserTestCase.channel

    def setUp(self):
        super().setUp()
        self.work = Workspace(self).build().fleet()
        self.administrator = User.objects.create_user("administrator", is_platform_admin=True)
        self.folder = Path(evidence_folder(), os.environ.get("GALLERY_BROWSER", "chrome"))
        self.folder.mkdir(parents=True, exist_ok=True)
        self.rows = []

    def shot(self, name, size, route, *args, role="owner", query="", ready=None, act=None,
             status=200):
        if ONLY and not {name, size[0], f"{name}-{size[0]}"} & ONLY:
            return
        user = {"owner": self.owner, "viewer": self.viewer, "nobody": None,
                "contributor": self.work.contributor, "newcomer": self.work.newcomer,
                "administrator": self.administrator}[role]
        if user:
            self.sign_in(user)
        else:
            self.context.clear_cookies()
        self.page.set_viewport_size(dict(zip(("width", "height"), size[1], strict=True)))
        # A path of its own is one no route answers.
        path = route if route.startswith("/") else reverse(route, args=args)
        url = f"{self.live_server_url}{path}{query}"
        response = self.page.goto(url)
        self.page.wait_for_load_state("networkidle")
        if ready:
            self.page.wait_for_selector(ready)
        if act:
            act()
        self.page.screenshot(path=str(self.folder / f"{name}-{size[0]}.png"))
        if status != 200:  # The browser logs the answer that was asked for.
            self.script_errors[:] = [
                said for said in self.script_errors if f"status of {status} " not in said]
        self.rows.append({"screen": name, "window": size[0], "role": role,
                          "path": url.removeprefix(self.live_server_url),
                          "status": response.status, "expected": status,
                          **self.page.evaluate(MEASURE)})

    def dialog(self, link):
        """Open a popup as a person does, and wait until its form is in it."""
        self.page.click(link)
        self.page.wait_for_selector("dialog[open] h1, dialog[open] h2")

    def test_a_graph_run_is_photographed_as_it_moves(self):
        """A queued run, one reading and one saving; and a phone's width."""
        runs = KnowledgeGraph.objects.filter(application=self.work.app)
        read = {"to_read": 25, "found": 143, "reused": 31, "later": 6}
        for name, status, stage, progress in (
            ("run-queued", "queued", "Queued", None),
            ("run-reading", "building", "Extracting relationships with claude-sonnet-5-5",
             {"step": "extract", "read": 11, **read}),
            ("run-saving", "building", "Saving version", {"step": "save", "read": 25, **read}),
        ):
            runs.update(
                status=status, stage=stage, progress=progress, updated_at=timezone.now(),
                requested_model="claude-sonnet-5-5",
                started_at=timezone.now() - timedelta(minutes=4),
            )
            for size in {**WINDOWS, "390x844": (390, 844)}.items():
                self.shot(name, size, "graph", self.work.app.pk, ready=".graph-run")
        self.assertNoScriptErrors()

    def draft(self):
        """Chat as a question typed on the home opens it, before Send."""
        self.page.fill("#home-question", "Who approves a change to the export route?")
        self.page.click(".ask-box button")
        self.page.wait_for_selector("#draft-note:not([hidden])")

    def test_every_screen_is_photographed_at_both_windows(self):
        work, app = self.work, self.work.app.pk
        # The other applications are the owner's alone, so this role holds one.
        self.assertEqual(ApplicationGrant.objects.filter(user=work.contributor).count(), 1)
        others = [other.pk for other in work.others]
        for size in WINDOWS.items():
            self.shot("overview-many", size, "dashboard")
            self.shot("overview-one", size, "dashboard", role="contributor")
            self.shot("overview-none", size, "dashboard", role="newcomer")
            self.shot("home-owner", size, "application", app)
            self.shot("home-viewer", size, "application", app, role="viewer")
            self.shot("home-setup", size, "application", others[7])
            self.shot("chat", size, "chat", app,
                      query=f"?conversation={work.conversation.pk}")
            self.shot("chat-new", size, "chat", app, query="?new=1")
            self.shot("chat-draft", size, "application", app, act=self.draft)
            self.shot("documents", size, "documents", app)
            self.shot("tickets", size, "tickets", app)
            self.shot("code-repositories", size, "code-repositories", app)
            self.shot("graph", size, "graph", app,
                      ready="#graph-canvas[data-mode='map'][data-state='settled']")
            self.shot("serviceops", size, "serviceops", app)
            self.shot("serviceops-preview", size, "serviceops", app,
                      query=f"?peek={work.incident.pk}")
            self.shot("serviceops-incident", size, "serviceops", app,
                      query=f"?incident={work.incident.pk}")
            self.shot("code-factory", size, "plans", app)
            self.shot("code-factory-run", size, "run-detail", app, work.run.pk)
            self.shot("setup", size, "onboarding", others[7])
            self.shot("settings", size, "application-features", app)
            self.shot("ai-settings", size, "ai-settings", app)
            self.shot("connectors", size, "connectors", app)
            self.shot("applications", size, "applications")
            self.shot("knowledge-health", size, "knowledge-health", app)
            self.shot("portfolio-health", size, "portfolio-health")
            self.shot("component-impact", size, "component-impact", query="?q=consent-export")
            self.shot("add-source", size, "documents", app,
                      act=lambda: self.dialog("a[href$='/add/'][data-modal], "
                                              "a[href*='source'][data-modal]"))
            self.shot("learned", size, "learned", app)
            self.shot("quality", size, "graph", app, query="?tab=quality")
            self.shot("versions", size, "graph", app, query="?tab=versions")
            self.shot("access", size, "application-access", app)
            self.shot("audit", size, "audit")
            self.shot("platform", size, "platform-console", role="administrator")
            self.shot("not-found", size, "/no-such-page/", status=404)
            self.shot("sign-in", size, "login", role="nobody")
        for size in SCALED.items():
            self.shot("home-owner", size, "application", app)
            for rows in ("full", "compact"):
                self.shot(f"serviceops-{rows}", size, "serviceops", app, query=f"?rows={rows}")
        self.assertTrue(KnowledgeEntry.objects.filter(application=app).exists())
        bad = [row for row in self.rows if row["status"] != row["expected"]]
        self.folder.joinpath("gallery.json").write_text(
            json.dumps({"rows": self.rows}, indent=1),
            encoding="utf-8", newline="\n",
        )
        self.assertEqual(bad, [])
        self.assertNoScriptErrors()


@skipUnless(os.environ.get("REVALIDATION_EVIDENCE"), "REVALIDATION_EVIDENCE names no folder.")
@override_settings(
    DOCUMENT_AUTO_CONVERT=False,
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
)
class DesktopCostTests(TestCase):
    """Queries and milliseconds for the pages everybody opens first, same records."""

    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        self.work = Workspace(self).build().fleet()

    def test_what_the_first_pages_cost(self):
        app = self.work.app.pk
        figures = {}
        for name, route, args in (
            ("overview", "dashboard", ()), ("home", "application", (app,)),
            ("serviceops", "serviceops", (app,)), ("chat", "chat", (app,)),
            ("code-factory", "plans", (app,)),
        ):
            url = reverse(route, args=args)
            for role, user in (("owner", self.owner), ("viewer", self.viewer)):
                self.client.force_login(
                    user, backend="django.contrib.auth.backends.ModelBackend")
                self.client.get(url)
                with CaptureQueriesContext(connection) as counted:
                    response = self.client.get(url)
                # Read now: the next request empties the connection's log.
                queries = len(counted)
                spent = []
                for _ in range(25):
                    started = time.perf_counter()
                    self.client.get(url)
                    spent.append((time.perf_counter() - started) * 1000)
                figures[f"{name}-{role}"] = {
                    "status": response.status_code, "queries": queries,
                    "median_ms": round(statistics.median(spent), 1),
                    "kilobytes": round(len(response.content) / 1024, 1),
                }
        Path(evidence_folder(), "cost.json").write_text(
            json.dumps(figures, indent=1), encoding="utf-8", newline="\n")
        self.assertTrue(all(row["queries"] for row in figures.values()), figures)
