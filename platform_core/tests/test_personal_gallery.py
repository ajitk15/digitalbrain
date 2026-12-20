"""The 17 screens of PERSONAL_DESKTOP_REVIEW.html, before and after, over the same data.

This file runs unchanged in a checkout from before the personal workspace and in this one:
the same person, notes, questions, incidents and window sizes. Where there is a personal
workspace to open it is used; where there is not, the same person owns an ordinary
application of the same name. That is what makes two pictures a pair.

`REVALIDATION_EVIDENCE` names where they go, under `pairs/<browser>/<PAIR_SIDE>`; without
it the class is skipped. Beside them, figures read from each page: where its work starts
and how many words and controls somebody meets before scrolling.
"""

import json
import os
from pathlib import Path
from unittest import skipUnless

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from platform_core.graphs import rebuild
from platform_core.models import (
    Application,
    ApplicationGrant,
    ApplicationShortcut,
    LaneHeartbeat,
    Organization,
    OrganizationMember,
    Portfolio,
    Product,
    User,
)
from platform_core.workbench import add_knowledge

from .evidence import evidence_folder
from .test_browser import BrowserTestCase
from .test_browser_desktop import LONG_NAME, LONG_TITLE, incident
from .test_documents import private_folder

try:
    from platform_core import personal
except ImportError:  # The checkout from before it.
    personal = None

LAPTOP, SCALED, WIDE = (1280, 720), (1093, 614), (1366, 768)
TRAVEL = "For the Kyoto studio tour, meet at the north gate at 9 AM. Bring a sketchbook and water."
QUESTION = "What should I bring on the Kyoto studio tour?"
#: Three sources that name one reference, as the review's map had.
LINKED = (
    ("Business requirements",
     "# Business requirements\n\n| ID | Requirement |\n|---|---|\n"
     "| BR-05 | Every disclosure is checked against consent |\n"),
    ("Security design", "# Security design\n\nThe export path enforces BR-05.\n"),
    ("CARE-431 Export ignores consent", "Key: CARE-431\nType: Bug\n\nThe export breaks BR-05.\n"),
)
MEASURE = r"""() => {
  const open = document.querySelector('dialog[open]');
  const root = open || document.body;
  const inView = (it) => {
    const box = it.getBoundingClientRect();
    return box.width > 1 && box.height > 1 && box.bottom > 0 && box.right > 0
      && box.top < innerHeight && box.left < innerWidth;
  };
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let words = 0;
  while (walker.nextNode()) {
    const range = document.createRange();
    range.selectNodeContents(walker.currentNode);
    if (!inView(range)) continue;
    words += walker.currentNode.data.trim().split(/\s+/).filter(Boolean).length;
  }
  const top = (selector) => {
    const el = document.querySelector(selector);
    return el ? Math.round(el.getBoundingClientRect().top) : null;
  };
  return {
    words_in_view: words,
    controls_in_view: [...root.querySelectorAll(
      'a[href], button, input, select, summary, textarea')].filter(inView).length,
    heading_top: top('main h1'),
    canvas_top: top('#graph-canvas'),
    first_row_top: top('main tbody tr'),
  };
}"""


@skipUnless(os.environ.get("REVALIDATION_EVIDENCE"), "REVALIDATION_EVIDENCE names no folder.")
@override_settings(PERSONAL_WORKSPACES=True, DOCUMENT_AUTO_CONVERT=True)
class PersonalGalleryTests(BrowserTestCase):
    channel = "msedge" if os.environ.get("GALLERY_BROWSER") == "edge" else BrowserTestCase.channel

    def setUp(self):
        directory = private_folder(self)
        config = override_settings(BASE_DIR=Path(directory.name))
        config.enable()
        self.addCleanup(config.disable)
        self.owner = User.objects.create_user("ada", is_platform_admin=True)
        self.context = self.browser.new_context()
        self.addCleanup(self.context.close)
        self.sign_in(self.owner)
        self.page = self.context.new_page()
        self.page.set_default_timeout(15000)
        self.script_errors = []
        self.page.on("pageerror", lambda error: self.script_errors.append(str(error)))
        side = os.environ.get("PAIR_SIDE", "after" if personal else "before")
        self.folder = Path(
            evidence_folder(), "pairs", os.environ.get("GALLERY_BROWSER", "chrome"), side
        )
        self.folder.mkdir(parents=True, exist_ok=True)
        self.figures = {}
        # As where it is used: something is there to read the files that are added.
        now = timezone.now()
        LaneHeartbeat.objects.create(lane="intake", owner="gallery", started_at=now, beat_at=now)

    def ordinary(self, name):
        """An application as every release has made them, with its company levels."""
        org = Organization.objects.create(name="Example")
        OrganizationMember.objects.create(organization=org, user=self.owner, is_admin=True)
        product = Product.objects.create(
            portfolio=Portfolio.objects.create(organization=org, name="P"),
            name="Care Coordination Platform",
        )
        app = Application.objects.create(product=product, name=name)
        ApplicationGrant.objects.create(
            application=app, user=self.owner, role="owner", can_approve=True
        )
        return app

    def own(self, name="My workspace"):
        if personal is None:
            return self.ordinary(name)
        app = personal.create(self.owner, personal.OWN)[0]
        Application.objects.filter(pk=app.pk).update(name=name)
        app.refresh_from_db()
        return app

    def at(self, size, route=None, *args, query=""):
        self.page.set_viewport_size({"width": size[0], "height": size[1]})
        path = reverse(route, args=args) if route else "/"
        self.page.goto(f"{self.live_server_url}{path}{query}")
        self.page.wait_for_load_state("networkidle")

    def shot(self, name):
        self.page.wait_for_timeout(250)
        self.figures[name] = self.page.evaluate(MEASURE)
        self.page.screenshot(path=str(self.folder / f"{name}.png"))
        self.assertEqual(self.script_errors, [])

    def keep(self, part):
        (self.folder / f"figures-{part}.json").write_text(
            json.dumps(self.figures, indent=1), encoding="utf-8"
        )

    def test_one_person_from_sign_in_to_coming_back(self):
        self.context.clear_cookies()
        self.at(LAPTOP, "login")
        self.shot("01-sign-in")
        self.sign_in(self.owner)
        self.at(LAPTOP)
        self.shot("02-first-session")
        app = self.own()
        self.at(LAPTOP, "application", app.pk)
        self.shot("03-home-without-sources")
        self.at(LAPTOP, "documents", app.pk)
        self.page.click("a[href*='documents/add']")
        self.page.wait_for_selector("dialog[open] h1")
        self.shot("05-add-a-source")
        # The file control, wherever this release keeps it.
        self.at(LAPTOP, "source-add", app.pk, query="?kind=files")
        self.page.set_input_files(
            "input[type=file]", {"name": "Kyoto.md", "mimeType": "text/markdown",
                                 "buffer": b"# Kyoto\n\nFor the Kyoto studio tour.\n"}
        )
        self.page.click("main form[enctype] button:has-text('pload')")
        self.page.wait_for_selector("main tbody tr")
        self.shot("06-upload-confirmation")
        add_knowledge(self.owner, app.pk, "My travel notes", TRAVEL)
        self.at(LAPTOP, *(("application",) if personal else ("onboarding",)), app.pk)
        self.shot("04-setup")
        self.at(LAPTOP, "chat", app.pk, query="?new=1")
        self.shot("07-ask-a-question")
        self.page.fill("#id_question", QUESTION)
        self.page.click("button:has-text('Send')")
        self.page.wait_for_selector(".chat-assistant .source-chip")
        self.page.wait_for_load_state("networkidle")
        self.shot("08-result-without-ai")
        self.page.locator(".chat-assistant .source-chip").first.click()
        self.page.wait_for_timeout(400)
        if not self.page.locator("dialog[open]").count():
            self.page.click(".chat-assistant a:has-text('Open source')")
        self.page.wait_for_selector("dialog[open] h1")
        self.shot("09-verify-the-passage")
        self.at(LAPTOP)
        self.shot("10-returning-user")
        self.keep("journey")

    def test_long_names_on_a_scaled_laptop(self):
        app = self.own(LONG_NAME)
        ApplicationShortcut.objects.update_or_create(application=app, user=self.owner)
        add_knowledge(self.owner, app.pk, "How consent changes reach the partner export job",
                      "# Consent\n\nThe export job reads consent at 02:00.")
        add_knowledge(self.owner, app.pk, "Disaster_recovery_runbook_" + "y" * 60,
                      "# Recovery\n\nRestore the newest backup.")
        for number in range(8):
            add_knowledge(self.owner, app.pk, f"Retention_policy_{number}_" + "x" * 60,
                          f"Keep record {number} for six years.")
        self.at(SCALED)
        self.shot("11-scaled-laptop")
        self.at(SCALED, "documents", app.pk)
        self.shot("12-library")
        self.at(SCALED, "graph", app.pk)
        self.shot("13-map-waiting")
        self.at(SCALED, "ai-settings", app.pk)
        self.shot("17-ai-settings")
        self.keep("scaled")

    def test_the_map_and_the_incident_queue(self):
        app = self.own()
        for title, text in LINKED:
            add_knowledge(self.owner, app.pk, title, text)
        rebuild(app.pk)
        self.at(WIDE, "graph", app.pk)
        self.page.wait_for_selector("#graph-canvas[data-state='settled']")
        self.shot("14-knowledge-map")
        node = self.page.evaluate(
            "[...document.querySelectorAll('#graph-node option')]"
            ".find((o) => o.textContent.includes('BR-05')).value"
        )
        self.page.select_option("#graph-node", node, force=True)
        self.page.wait_for_selector(f"#graph-canvas[data-focus='{node}']")
        self.shot("15-inspect-relationships")
        # Operations belong to the full workspace, which is the same in both.
        work = self.ordinary(LONG_NAME)
        for number in range(1, 8):
            title, body = incident(number, LONG_TITLE.format(number))
            add_knowledge(
                self.owner, work.pk, title, body,
                source=f"https://acme.service-now.com/nav_to.do?uri=incident.do%3Fsys_id%3D{number}",
            )
        self.at(SCALED, "serviceops", work.pk)
        self.shot("16-incidents")
        self.keep("map")
