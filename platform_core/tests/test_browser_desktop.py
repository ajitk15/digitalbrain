"""The desktop journeys of the handover, in a real browser.

Finding an application at 500 grants from the keyboard; asking, checking the
evidence and coming back to a draft; an incident past the newest hundred, its
triage, and the list as it was left; setup folded to the stage it is on. Then
every main screen at the sizes a Windows laptop and monitor give - 1920x1080
down to 1093x614, which is 1366x768 at 125% scaling - with names as long as the
form allows: nothing wider than the window, every control named, text readable
against what it stands on.

Edge is the same engine with Microsoft's build: the geometry run repeats there
where it is installed (`EdgeDesktopTests`), and says why where it is not. Installed
and not starting is a failure (`browsers.start`).
"""

import json
import sys
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from platform_core.models import (
    Application,
    ApplicationGrant,
    ApplicationShortcut,
    Document,
    GraphRevision,
    KnowledgeEntry,
    Portfolio,
    Product,
    SourceReview,
)
from platform_core.workbench import add_knowledge

from . import test_derived_audience
from .desktop_fixture import Workspace
from .evidence import evidence_folder
from .test_browser import BrowserTestCase

#: Window sizes, and what each stands for.
SIZES = {
    "monitor-1920x1080": (1920, 1080),
    "laptop-1366x768": (1366, 768),
    "laptop-1280x720": (1280, 720),
    "1366x768-at-125": (1093, 614),
    "1536x864-at-150": (1024, 576),
}
SCREENS = (
    "dashboard", "applications", "application", "onboarding", "chat", "serviceops",
    "documents", "graph", "connectors", "knowledge-health", "portfolio-health", "component-impact",
    # Run 11: every other screen that was redrawn.
    "tickets", "code-repositories", "learned", "plans", "application-features", "ai-settings",
    "application-access", "attention", "audit", "my-access",
)
#: Screens over every application, so with no application in their address.
EVERYWHERE = {"dashboard", "applications", "portfolio-health", "component-impact", "attention",
              "audit", "my-access"}
#: What must be on a screen, or the run proves nothing about a dense one.
POPULATED = {
    "serviceops": ("#peek", ".incident-table"),
    "knowledge-health": (".stale-table", ".handover-list", "#time-saved table"),
    "portfolio-health": (".health-sums", ".health-table"),
    "component-impact": (".impact-group .card",),
}

#: Controls a screen reader would announce as nothing.
UNNAMED = r"""() => [...document.querySelectorAll(
    'a[href], button, input, select, textarea, summary')]
  .filter((el) => {
    if (el.type === 'hidden' || el.closest('[hidden], template, dialog:not([open])')) return false;
    const box = el.getBoundingClientRect();
    if (!box.width || !box.height) return false;
    const named = (el.getAttribute('aria-label') || '').trim() || el.getAttribute('aria-labelledby')
      || (el.title || '').trim() || [...(el.labels || [])].some((l) => l.textContent.trim())
      || el.textContent.trim() || el.querySelector('img[alt]:not([alt=""])');
    return !named;
  }).map((el) => el.outerHTML.slice(0, 120))"""

#: Text against the nearest painted background, by WCAG's ratio: 4.5, or 3 for
#: large text. A gradient or an image behind it cannot be judged, and is skipped.
CONTRAST = r"""() => {
  const parse = (value) => {
    const canvas = document.createElement('canvas'); canvas.width = canvas.height = 1;
    const ctx = canvas.getContext('2d', {willReadFrequently: true});
    ctx.fillStyle = value; ctx.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data; return [r, g, b, a / 255];
  };
  const seen = new Map();
  const colour = (value) => {
    if (!seen.has(value)) seen.set(value, parse(value));
    return seen.get(value);
  };
  const light = ([r, g, b]) => {
    const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
  };
  const found = new Set();
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const el = walker.currentNode.parentElement;
    if (!walker.currentNode.textContent.trim() || !el) continue;
    if (el.closest('svg, [aria-hidden="true"], .sr-only, option, :disabled')) continue;
    const box = el.getBoundingClientRect();
    if (!box.width || !box.height) continue;
    let back = null, faded = false;
    for (let at = el; at; at = at.parentElement) {
      const style = getComputedStyle(at);
      if (parseFloat(style.opacity) < 1) faded = true;
      if (style.backgroundImage !== 'none') { faded = true; break; }
      const c = colour(style.backgroundColor);
      if (c[3] > 0.99) { back = c; break; }
      if (c[3] > 0.01) { faded = true; break; }
    }
    if (faded) continue;
    const style = getComputedStyle(el);
    const a = light(colour(style.color)), b = light(back || [255, 255, 255]);
    const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    const size = parseFloat(style.fontSize);
    const large = size >= 24 || (size >= 18.66 && parseInt(style.fontWeight, 10) >= 700);
    if (ratio < (large ? 3 : 4.5)) {
      found.add(`${ratio.toFixed(2)} ${el.tagName.toLowerCase()}.${el.className}: `
        + walker.currentNode.textContent.trim().slice(0, 30));
    }
  }
  return [...found];
}"""

SET_FONT = r"""(font) => {
  for (const el of document.querySelectorAll('*')) {
    // A form holding a field named "style" answers with the field.
    if (!el.style?.setProperty) continue;
    el.style.removeProperty('font-family');
    if (font) el.style.setProperty('font-family', font, 'important');
  }
}"""

GEOMETRY = r"""() => {
  const width = window.innerWidth;
  const overflow = document.scrollingElement.scrollWidth - width;
  let widest = '';
  if (overflow > 1) {
    let most = width + 1;
    for (const el of document.body.querySelectorAll('*')) {
      const right = el.getBoundingClientRect().right;
      if (right <= most) continue;
      most = right;
      widest = `${el.tagName}.${el.className} ends at ${Math.round(right)}`;
    }
  }
  return {overflow, widest};
}"""


#: Text its own box cuts off with nothing to say so (an ellipsis says so).
CLIPPED = r"""() => [...document.querySelectorAll('main *')].filter((el) => {
    if (el.closest('.sr-only, svg, [aria-hidden="true"], pre, textarea, select')) return false;
    if (![...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())) return false;
    const style = getComputedStyle(el), box = el.getBoundingClientRect();
    // A label kept for screen readers alone is a pixel wide, on purpose.
    return box.width > 2 && style.overflowX === 'hidden' && style.textOverflow !== 'ellipsis'
      && el.scrollWidth > el.clientWidth + 1;
  }).map((el) => `${el.tagName}.${el.className}: ${el.textContent.trim().slice(0, 30)}`)"""


#: An incident's state that does not fit its cell.
STATES_CUT = r"""() => [...document.querySelectorAll('.incident-table td')]
  .filter((cell) => cell.querySelector('.state') && cell.scrollWidth > cell.clientWidth)
  .map((cell) => cell.textContent.trim())"""

#: How far the page scrolls past the end of what is on it.
NOTHING_BELOW = r"""() => {
  const ends = [...document.querySelectorAll('main, aside')]
    .filter((el) => el.checkVisibility()).map((el) => el.getBoundingClientRect().bottom);
  const page = document.scrollingElement;
  return Math.round(page.scrollHeight - Math.max(innerHeight, ...ends.map((y) => y + scrollY)));
}"""

#: A column past the edge of its own table, with a control in it nobody sees.
OUT_OF_SIGHT = r"""() => [...document.querySelectorAll('main .table-wrap')].flatMap((wrap) => {
    const edge = wrap.getBoundingClientRect().right;
    return [...wrap.querySelectorAll('a[href], button, select, input:not([type=hidden])')]
      .filter((el) => {
        const box = el.getBoundingClientRect();
        // What a closed disclosure holds has a box and is not drawn.
        return el.checkVisibility() && box.width > 2 && box.right > edge + 1;
      }).map((el) => `${el.tagName}.${el.className} ${el.textContent.trim().slice(0, 30)}`);
  })"""

#: A short word split across two lines: a column squeezed past reading.
BROKEN_WORDS = r"""() => {
  const found = [];
  for (const el of document.querySelectorAll('main td, main th, main button, main a, main .pill')) {
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode;
      if (node.parentElement.closest('.sr-only')) continue;
      for (const word of node.textContent.matchAll(/[A-Za-z]{2,14}/g)) {
        const range = document.createRange();
        range.setStart(node, word.index); range.setEnd(node, word.index + word[0].length);
        const tops = new Set([...range.getClientRects()].map((r) => Math.round(r.top)));
        // Part of a longer unbroken token may break anywhere: there is no choice.
        const token = node.textContent.slice(0, word.index).split(/\s/).pop()
          + node.textContent.slice(word.index).split(/\s/)[0];
        if (tops.size > 1 && token.length < 16) found.push(`"${word[0]}" is broken across lines`);
      }
    }
  }
  return [...new Set(found)];
}"""


def incident(number, title=None, opened="2026-01-01T00:00:00Z"):
    title = title or f"Queue {number} timed out"
    return (
        title,
        f"{title}\n\nType: Incident\nNumber: INC{number:07}\nPriority: 3\n"
        f"State: {'In Progress' if number % 3 == 0 else 'New'}\n"
        "Service: Orders\n"
        f"CI: api-1\nOpened: {opened}\n\nQueue {number} workers time out.",
    )


def old_document(user, app, title):
    """A document nobody has confirmed for a year."""
    document = Document.objects.create(
        application=app, uploaded_by=user, name=f"{title}.md", size=1, sha256="0" * 64,
        status="ready",
    )
    entry = add_knowledge(user, app.pk, title, f"# {title}\n\nSteps.", document=document)
    KnowledgeEntry.objects.filter(pk=entry.pk).update(
        created_at=timezone.now() - timedelta(days=365)
    )
    return entry


class SwitcherTests(BrowserTestCase):
    def test_an_application_is_two_actions_away_at_five_hundred_grants(self):
        portfolio = Portfolio.objects.create(
            name="Second", organization=self.app.product.portfolio.organization
        )
        product = Product.objects.create(name="Claims", portfolio=portfolio)
        apps = Application.objects.bulk_create(
            Application(
                name=f"Claims service {number:03}",
                slug=f"claims-{number}",
                product=product,
                setup_completed_at=timezone.now(),
            )
            for number in range(499)
        )
        ApplicationGrant.objects.bulk_create(
            ApplicationGrant(application=app, user=self.owner, role="owner") for app in apps
        )
        target = apps[412]
        home = f"{self.live_server_url}{reverse('application', args=[target.pk])}"

        # Keyboard: open the box and name it; Enter.
        self.open("dashboard")
        self.page.keyboard.press("Control+k")
        self.assertEqual(self.page.evaluate("document.activeElement.id"), "switcher-q")
        self.page.keyboard.type("service 412")
        self.page.wait_for_selector("#switcher-results [role=option]:has-text('service 412')")
        self.assertEqual(self.page.locator("#switcher-results [role=option]").count(), 1)
        self.page.keyboard.press("Enter")
        self.page.wait_for_url(home)

        # Having been there, it is the first thing the box offers, unasked.
        self.open("dashboard")
        self.page.keyboard.press("Control+k")
        self.page.wait_for_selector("#switcher-results [role=option]")
        first = self.page.locator("#switcher-results [role=option]").first
        self.assertIn("service 412", first.inner_text())
        # Mouse: press it.
        first.click()
        self.page.wait_for_url(home)

        # Escape closes it and keeps the box; arrows move through the rows.
        self.open("dashboard")
        self.page.keyboard.press("Control+k")
        self.page.wait_for_selector("#switcher-results [role=option]")
        self.page.keyboard.press("ArrowDown")
        self.page.keyboard.press("ArrowDown")
        self.assertEqual(
            self.page.locator("#switcher-q").get_attribute("aria-activedescendant"),
            "switcher-option-1",
        )
        self.page.keyboard.press("Escape")
        self.assertTrue(self.page.locator("#switcher-results").is_hidden())

        # Revoked: gone from the box at once, recents included.
        ApplicationGrant.objects.filter(application=target, user=self.owner).delete()
        self.page.keyboard.type("service 412")
        self.page.wait_for_selector("#switcher-results p:has-text('No application')")
        self.assertTrue(ApplicationShortcut.objects.filter(application=target).exists())
        self.assertNoScriptErrors()

    def test_without_script_the_box_is_a_form_onto_the_list(self):
        context = self.browser.new_context(java_script_enabled=False)
        self.addCleanup(context.close)
        context.add_cookies(self.context.cookies())
        page = context.new_page()
        page.goto(f"{self.live_server_url}{reverse('dashboard')}")
        page.fill("#switcher-q", self.app.name)
        page.press("#switcher-q", "Enter")
        page.wait_for_url(f"**{reverse('applications')}?q=*")
        self.assertEqual(page.locator("a[data-switch]").count(), 1)


class IncidentQueueTests(BrowserTestCase):
    def setUp(self):
        super().setUp()
        for number in range(1, 131):
            title, body = incident(number, opened=f"2026-01-{1 + number % 28:02}T00:00:00Z")
            add_knowledge(
                self.owner, self.app.pk, title, body,
                source=f"https://acme.service-now.com/nav_to.do?uri=incident.do%3Fsys_id%3D{number}",
            )
        self.page.set_viewport_size({"width": 1366, "height": 768})

    def test_an_older_incident_is_found_read_and_returned_from(self):
        self.open("serviceops", self.app.pk)
        self.assertEqual(self.page.locator(".incident-table tbody tr").count(), 50)
        # Number 3 is far past the newest hundred.
        self.page.fill("#incident-q", "INC0000003")
        self.page.keyboard.press("Enter")
        self.page.wait_for_selector(".incident-number:has-text('INC0000003')")
        self.assertEqual(self.page.locator(".incident-table tbody tr").count(), 1)

        # Preview beside the list, without leaving it.
        self.page.click("a:has-text('Preview')")
        self.page.wait_for_selector("#peek")
        self.assertIn("Queue 3 workers time out.", self.page.inner_text("#peek"))
        table = self.page.locator(".incident-table").bounding_box()
        peek = self.page.locator("#peek").bounding_box()
        self.assertGreaterEqual(peek["x"], table["x"] + table["width"])
        self.assertLess(peek["y"], 768)
        self.page.click("#peek a:has-text('Open incident')")
        self.page.wait_for_selector(":is(h1, h2):has-text('Queue 3 timed out')")
        self.assertGreater(self.page.locator("button:has-text('riage')").count(), 0)

        # Back where it was: same search, and focus on the row just read.
        entry = KnowledgeEntry.objects.get(title="Queue 3 timed out")
        self.page.click("main a[href*='#incident-']")
        self.page.wait_for_selector(".incident-table")
        self.assertEqual(self.page.input_value("#incident-q"), "INC0000003")
        self.assertEqual(
            self.page.evaluate("document.activeElement.id"), f"incident-{entry.pk}"
        )
        self.assertNoScriptErrors()

    def test_an_order_stays_chosen_until_it_is_put_back(self):
        self.open("serviceops", self.app.pk)
        newest = self.page.locator(".incident-table tbody tr").first.inner_text()
        self.page.click(".incident-table th a:has-text('Incident')")
        self.page.wait_for_selector("a:has-text('Newest first')")
        sorted_first = self.page.locator(".incident-table tbody tr").first.inner_text()
        self.open("documents", self.app.pk)
        self.open("serviceops", self.app.pk)
        self.assertEqual(
            self.page.locator(".incident-table tbody tr").first.inner_text(), sorted_first
        )
        self.page.click("a:has-text('Newest first')")
        self.page.wait_for_selector("text=you can open, newest first")
        self.assertEqual(self.page.locator(".incident-table tbody tr").first.inner_text(), newest)


LONG_NAME = "Integrated Member Eligibility, Enrolment and Consent Reconciliation Service"
LONG_TITLE = (
    "EligibilityReconciliationBatchProcessor {0} does not finish before the overnight window "
    "closes and blocks the enrolment feed for every region until somebody restarts it"
)
#: Rows drawn whole in the window, before anybody scrolls.
ROWS_IN_VIEW = """() => [...document.querySelectorAll('.incident-table tbody tr')]
  .filter((row) => row.getBoundingClientRect().bottom <= window.innerHeight).length"""

#: The fewest rows a person must see without scrolling, in full and compact rows. On
#: a scaled laptop it is the evaluation's own minimum (Run 9); above it, what the
#: queue shows in the widest font it is drawn in, or a row or two fewer.
LEAST_ROWS = {
    "monitor-1920x1080": (9, 18),
    "laptop-1366x768": (3, 9),
    "laptop-1280x720": (2, 7),
    "1366x768-at-125": (2, 7),
    "1536x864-at-150": (1, 6),
}


class CompactQueueTests(BrowserTestCase):
    """A long queue of long titles, one line each when somebody asks for it (E12)."""

    def setUp(self):
        super().setUp()
        for number in range(1, 121):
            title, body = incident(
                number,
                title=LONG_TITLE.format(number),
                opened=f"2026-01-{1 + number % 28:02}T00:00:00Z",
            )
            add_knowledge(
                self.owner, self.app.pk, title, body,
                source=f"https://acme.service-now.com/nav_to.do?uri=incident.do%3Fsys_id%3D{number}",
            )

    def test_compact_rows_show_more_and_lose_nothing(self):
        seen = {}
        for size, (width, height) in SIZES.items():
            self.page.set_viewport_size({"width": width, "height": height})
            self.open("serviceops", self.app.pk, query="?rows=full")
            full = self.page.evaluate(ROWS_IN_VIEW)
            self.open("serviceops", self.app.pk, query="?rows=compact")
            rows = self.page.evaluate(ROWS_IN_VIEW)
            seen[size] = {"full": full, "compact": rows}
            self.assertGreater(rows, full, size)
            self.assertLessEqual(self.page.evaluate(GEOMETRY)["overflow"], 1, size)
            self.assertEqual(self.page.evaluate(UNNAMED), [], size)
            self.assertEqual(self.page.evaluate(CONTRAST), [], size)
            # The title is cut on screen only: the link still says all of it.
            first = self.page.locator(".incident-table tbody tr").first
            self.assertIn("until somebody restarts it", first.locator("a").first.text_content())
            self.assertTrue(first.locator(".incident-priority").is_visible(), size)
            # One line, and a state is short enough to be whole in it.
            self.assertEqual(self.page.evaluate(STATES_CUT), [], size)
            # Nor where the font is wider, as Linux's is in Segoe UI's place.
            self.page.evaluate(SET_FONT, "Verdana, 'DejaVu Sans', sans-serif")
            self.assertEqual(self.page.evaluate(STATES_CUT), [], f"{size}, wide font")
            self.page.evaluate(SET_FONT, "")
            self.assertTrue(first.locator("a:has-text('Preview')").is_visible(), size)
        if evidence_folder():
            Path(evidence_folder(), f"E20-rows-in-view-{self.channel or 'chrome'}.json").write_text(
                json.dumps(seen, indent=1), encoding="utf-8", newline="\n"
            )
        for size, (full, compact) in LEAST_ROWS.items():
            with self.subTest(size):
                self.assertGreaterEqual(seen[size]["full"], full)
                self.assertGreaterEqual(seen[size]["compact"], compact)

        # Kept for the session, beside the filters, until it is put back.
        self.keeps_its_place()

    def test_a_scaled_laptop_shows_incidents_under_a_long_name_and_setup(self):
        """Run 9: 1024x576 showed no incident whole, under headings saying one name twice."""
        Application.objects.filter(pk=self.app.pk).update(name=LONG_NAME)
        for size in ("1366x768-at-125", "1536x864-at-150"):
            width, height = SIZES[size]
            self.page.set_viewport_size({"width": width, "height": height})
            for rows, least in zip(("full", "compact"), LEAST_ROWS[size], strict=True):
                with self.subTest(size=size, rows=rows):
                    self.open("serviceops", self.app.pk, query=f"?rows={rows}")
                    if evidence_folder():
                        shots = Path(evidence_folder(), "queue")
                        shots.mkdir(exist_ok=True)
                        name = f"{self.channel or 'chrome'}-{size}-{rows}.png"
                        self.page.screenshot(path=str(shots / name))
                    self.assertGreaterEqual(self.page.evaluate(ROWS_IN_VIEW), least)
                    self.assertLessEqual(self.page.evaluate(GEOMETRY)["overflow"], 1)
                    self.assertEqual(self.page.evaluate(UNNAMED), [])
                    self.assertEqual(self.page.evaluate(CONTRAST), [])
                    # Nothing somebody works with was taken away to make the room.
                    for wanted in (
                        ".app-trail", "h1:text-is('Incident triage')", ".setup-strip .setup-link",
                        "a:has-text('How triage works')", "a:has-text('Add incident')",
                        ".knowledge-tabs a:has-text('Triage runs')", "#incident-q",
                        ".filter-chips a:has-text('Needs triage')", "th a:has-text('Priority')",
                        ".incident-table tbody tr:first-child .incident-priority",
                        ".incident-table tbody tr:first-child a:has-text('Preview')",
                        f"a:has-text('{'Compact' if rows == 'full' else 'Full'} rows')",
                    ):
                        box = self.page.locator(wanted).first.bounding_box()
                        self.assertIsNotNone(box, wanted)
                        self.assertLessEqual(box["y"] + box["height"], height, wanted)
                        self.assertGreaterEqual(box["height"], 16, wanted)
                    self.assertIn(LONG_NAME, self.page.inner_text(".app-trail"))
                    # Nor only in Segoe UI: Verdana is as wide as Linux's own font.
                    self.page.evaluate(SET_FONT, "Verdana, 'DejaVu Sans', sans-serif")
                    self.assertGreaterEqual(self.page.evaluate(ROWS_IN_VIEW), least, "wide font")
            # The keyboard reaches a row, its focus shows, and Preview gives it back.
            link = self.page.locator(".incident-table tbody tr a:has-text('Preview')").first
            link.focus()
            self.page.keyboard.press("Enter")
            self.page.wait_for_selector("#peek")
            self.page.locator("#peek a:has-text('Close preview')").focus()
            self.page.keyboard.press("Enter")
            self.page.wait_for_selector(".incident-table:not(:has(.is-peeked))")
            self.assertTrue(
                self.page.evaluate("document.activeElement.id").startswith("incident-"))
            self.assertNotIn(self.page.evaluate(
                "getComputedStyle(document.activeElement).outlineStyle"), {"none"})
        self.assertNoScriptErrors()

    def keeps_its_place(self):
        self.page.set_viewport_size({"width": 1366, "height": 768})
        self.open("documents", self.app.pk)
        self.open("serviceops", self.app.pk, query="?show=all&q=processor+7")
        self.assertEqual(self.page.locator(".incident-table.is-compact").count(), 1)

        # By keyboard alone: the row's own link, then its Preview, whole, and back.
        entry = KnowledgeEntry.objects.get(title=LONG_TITLE.format(7))
        row = self.page.locator(f"tr:has(#incident-{entry.pk})")
        row.locator("a").first.focus()
        outline = self.page.evaluate(
            "getComputedStyle(document.activeElement).outlineStyle + ' '"
            " + getComputedStyle(document.activeElement).outlineWidth"
        )
        self.assertNotIn(outline, {"none 0px", "none 3px"})
        while "Preview" not in self.page.evaluate("document.activeElement.textContent"):
            self.page.keyboard.press("Tab")
        self.page.keyboard.press("Enter")
        self.page.wait_for_selector("#peek")
        self.assertIn(LONG_TITLE.format(7), self.page.inner_text("#peek h2"))
        if evidence_folder():
            shots = Path(evidence_folder(), "desktop")
            shots.mkdir(exist_ok=True)
            self.page.screenshot(path=str(shots / "serviceops-compact-1366x768.png"))
        self.page.locator("#peek a:has-text('Close preview')").focus()
        self.page.keyboard.press("Enter")
        self.page.wait_for_selector(".incident-table:not(:has(.is-peeked))")
        self.assertEqual(
            self.page.evaluate("document.activeElement.id"), f"incident-{entry.pk}"
        )
        self.assertEqual(self.page.input_value("#incident-q"), "processor 7")

        self.page.click("a:has-text('Full rows')")
        self.page.wait_for_selector(".incident-table:not(.is-compact)")
        self.assertEqual(self.page.input_value("#incident-q"), "processor 7")
        self.assertNoScriptErrors()


class EdgeCompactQueueTests(CompactQueueTests):
    """The same queue in Edge, as `EdgeDesktopTests` is of every screen."""

    channel = "msedge"


class ChatEvidenceTests(BrowserTestCase):
    def settled(self):
        """Where the conversation is scrolled to, once its smooth scroll has ended."""
        at, held = None, 0
        for _ in range(80):
            now = self.page.evaluate("document.getElementById('chat-messages').scrollTop")
            # A scroll just asked for may not have begun, so one equal reading says nothing.
            held = held + 1 if now == at else 0
            if held == 4:
                return now
            at = now
            self.page.wait_for_timeout(100)
        self.fail("the conversation never stopped scrolling")

    def test_ask_verify_and_return_from_the_keyboard_keeps_the_draft_and_the_place(self):
        for number in range(6):
            add_knowledge(
                self.owner, self.app.pk, f"Retention policy {number}",
                f"Audit events are kept for six years under policy {number}.\n\n" + "Detail. " * 80,
            )
        self.page.set_viewport_size({"width": 1280, "height": 720})
        self.open("chat", self.app.pk)
        # Said once, at the top; the composer does not say it again.
        self.assertEqual(self.page.locator("text=AI answers are not set up here").count(), 1)
        self.assertNotIn("Source search is available", self.page.inner_text("main"))
        self.page.focus("#id_question")
        self.page.keyboard.type("How long are audit events kept?")
        self.page.keyboard.press("Enter")
        self.page.wait_for_selector(".chat-assistant .source-chip")
        box = self.page.locator("#id_question").bounding_box()
        self.assertLessEqual(box["y"] + box["height"], 720, "the composer left the window")
        # Only the conversation scrolls: the page itself went on for another 646px of nothing.
        self.assertLessEqual(self.page.evaluate("document.scrollingElement.scrollHeight"), 720)

        self.page.focus("#id_question")
        self.page.keyboard.type("A follow-up not sent yet")
        chip = self.page.locator(".chat-assistant .source-chip").first
        chip.locator("summary").focus()
        self.page.keyboard.press("Enter")
        self.assertIn("ago", chip.inner_text())
        link = chip.locator("a:has-text('Open source')")
        link.focus()
        # Measured with the link in view: reaching it may scroll, reading it must not.
        place = self.settled()
        self.page.keyboard.press("Enter")
        self.page.wait_for_selector("dialog[open] :text('Audit events are kept')")
        self.page.keyboard.press("Escape")
        self.page.wait_for_selector("dialog[open]", state="detached")
        self.assertEqual(self.page.input_value("#id_question"), "A follow-up not sent yet")
        self.assertEqual(self.settled(), place)
        self.assertEqual(self.page.evaluate("document.activeElement.textContent"), "Open source")

        # The source is replaced: the kept answer says so, and offers no link to it.
        KnowledgeEntry.objects.filter(application=self.app).update(active=False)
        self.page.reload()
        stale = self.page.locator(".chat-assistant .source-chip").first
        self.assertIn("replaced or retired since", stale.inner_text())
        stale.locator("summary").click()
        self.assertIn("Ask again", stale.inner_text())
        self.assertEqual(stale.locator("a:has-text('Open source')").count(), 0)
        self.assertNoScriptErrors()


class SetupStagesTests(BrowserTestCase):
    def test_only_the_stage_in_progress_is_open_and_the_rest_are_a_press_away(self):
        self.open("onboarding", self.app.pk)
        self.page.wait_for_selector(".onboard-stage")
        opened = self.page.locator("details.onboard-stage[open]")
        self.assertEqual(opened.count(), 1)
        current = opened.get_attribute("id")
        self.assertFalse(self.page.locator("details.onboard-cycle").evaluate("(d) => d.open"))
        self.page.click(".onboard-stages a[href='#stage-use']")
        self.assertTrue(self.page.locator("#stage-use").evaluate("(d) => d.open"))
        self.assertTrue(self.page.locator(f"#{current}").evaluate("(d) => d.open"))
        # And from a link elsewhere.
        self.page.goto("about:blank")
        self.open("onboarding", self.app.pk, query="#stage-process")
        self.page.wait_for_selector("#stage-process[open]")
        self.assertNoScriptErrors()


class SourceUpkeepTests(BrowserTestCase):
    def test_a_stale_document_is_weighed_assigned_and_confirmed(self):
        entry = old_document(self.owner, self.app, "Consent runbook")
        self.open("knowledge-health", self.app.pk)
        row = self.page.locator(".stale-table tbody tr")
        self.assertEqual(row.count(), 1)
        self.page.click(".stale-table a[data-modal]")
        self.page.wait_for_selector("dialog[open] >> text=What rests on this source")
        self.page.keyboard.press("Escape")
        self.page.wait_for_selector("dialog[open]", state="detached")
        row.locator("summary").click()
        row.locator("select[name='assigned_to']").select_option("owner")
        row.locator("form button:has-text('Assign')").click()
        self.page.wait_for_selector(".stale-table .is-mine")
        # On their home until they say it is right, then gone from both.
        self.open("application", self.app.pk)
        self.page.click("main a[href$='/health/#stale']")
        self.page.wait_for_selector(".stale-table .is-mine")
        self.page.click("button:has-text('Still correct')")
        self.page.wait_for_selector("text=No document is due a check.")
        self.assertEqual(SourceReview.objects.get(entry=entry).confirmed_by, self.owner)
        self.assertNoScriptErrors()


#: A draft's actions on Versions: which line each is on, and how tall its button is.
DRAFT_ACTIONS = r"""() => {
  const table = document.querySelector('.versions-table');
  const row = table.querySelector('.row-actions:has(.button)');
  const line = (el) => { const b = el.getBoundingClientRect(); return (b.top + b.bottom) / 2; };
  const button = row.querySelector('.button');
  const links = [...row.querySelectorAll('a:not(.button)')];
  return {
    button: line(button), state: line(row.querySelector('.pill')), links: links.map(line),
    beyond: table.offsetWidth - table.parentElement.clientWidth,
    // As tall as one line of its own text, and no taller.
    lines: Math.round((button.clientHeight - parseFloat(getComputedStyle(button).paddingTop) * 2)
      / parseFloat(getComputedStyle(button).lineHeight)),
  };
}"""


class VersionActionsTests(BrowserTestCase):
    """What a draft's release check said belongs to the button that opens it: at
    1366x768 "Warnings" had fallen to a line of its own (tracker E28)."""

    def test_a_drafts_check_stays_beside_the_button_that_opens_it(self):
        work = Workspace(self).build()
        draft = GraphRevision.objects.get(application=work.app, published_at__isnull=True)
        for size, (width, height) in SIZES.items():
            self.page.set_viewport_size({"width": width, "height": height})
            for model in ("", "claude-sonnet-5-5"):
                GraphRevision.objects.filter(pk=draft.pk).update(model=model)
                self.open("graph", work.app.pk, query="?tab=versions")
                for font in ("", "Verdana, 'DejaVu Sans', sans-serif"):
                    with self.subTest(size=size, model=model, font=font or "its own"):
                        self.page.evaluate(SET_FONT, font)
                        drawn = self.page.evaluate(DRAFT_ACTIONS)
                        self.assertAlmostEqual(drawn["button"], drawn["state"], delta=4)
                        self.assertEqual(drawn["lines"], 1)
                        self.assertLessEqual(drawn["beyond"], 1)
                        self.assertLessEqual(self.page.evaluate(GEOMETRY)["overflow"], 1)
                        for check in (BROKEN_WORDS, CLIPPED, OUT_OF_SIGHT):
                            self.assertEqual(self.page.evaluate(check), [])
                        # Segoe UI is Windows' own; elsewhere the font is wider.
                        if not font and width >= 1366 and sys.platform == "win32":
                            for link in drawn["links"]:
                                self.assertAlmostEqual(link, drawn["button"], delta=4)
        self.assertNoScriptErrors()


class WiderAudienceTests(test_derived_audience.Fixture, BrowserTestCase):
    """A learning only two people may read, shown to everyone by both of them."""

    def setUp(self):
        BrowserTestCase.setUp(self)
        # BrowserTestCase made the application; the fixture's people and records
        # go into it.
        with patch.object(test_derived_audience.test_documents.DocumentTests, "setUp"):
            test_derived_audience.Fixture.setUp(self)
        self.entry = self.accepted()
        self.page.set_viewport_size({"width": 1366, "height": 768})

    def shot(self, name):
        if evidence_folder():
            shots = Path(evidence_folder(), "desktop")
            shots.mkdir(exist_ok=True)
            self.page.screenshot(path=str(shots / f"audience-{name}.png"))

    def test_one_owner_asks_and_another_approves(self):
        marker = test_derived_audience.MARKER
        self.open("knowledge-detail", self.app.pk, self.entry.pk)
        self.page.click("#audience a[data-modal]")
        self.page.wait_for_selector("dialog[open] .audience-now")
        self.assertIn("2 of 4", self.page.inner_text("dialog[open] .audience-now"))
        # The first draft already has the titles and keys out.
        self.assertNotIn(marker, self.page.input_value("dialog[open] textarea[name=text]"))
        self.page.fill("dialog[open] [name=title]", "A cache rollout stopped an export")
        self.page.fill("dialog[open] textarea[name=text]", "Rolling the cache back fixed it.")
        self.page.fill("dialog[open] [name=reason]", "Everyone rolls these out.")
        self.shot("ask")
        self.page.click("dialog[open] button:has-text('Ask for approval')")
        self.page.wait_for_selector("#audience a:has-text('Waiting for a second person')")
        # Nobody's access has changed, and the one who asked is offered no approval.
        self.assertFalse(self.sees(self.contributor, self.entry))
        self.page.click("#audience a[data-modal]")
        self.page.wait_for_selector("dialog[open] >> text=Whoever asked cannot approve it")
        self.assertEqual(self.page.locator("dialog[open] [value=approve]").count(), 0)
        # The second owner finds it on their home, and reads it before deciding.
        self.sign_in(self.second)
        self.open("application", self.app.pk)
        self.page.click("main a[href$='#learned-asked']")
        self.page.click("section[aria-labelledby=learned-asked] a")
        self.page.wait_for_selector("button[value=approve]")
        self.shot("approve")
        self.page.click("button[value=approve]")
        self.page.wait_for_selector("text=Every member may read it")
        self.sign_in(self.contributor)
        self.page.reload()
        self.page.wait_for_selector("h1:has-text('A cache rollout stopped an export')")
        self.assertNotIn(marker, self.page.content())
        self.assertNoScriptErrors()


class DesktopGeometryTests(BrowserTestCase):
    """Every main screen at every size, with names as long as they come."""

    browser_name = "chrome"
    maxDiff = None

    def setUp(self):
        super().setUp()
        Application.objects.filter(pk=self.app.pk).update(name=LONG_NAME)
        Product.objects.filter(pk=self.app.product_id).update(name="Care Coordination Platform")
        for number in range(1, 8):
            title, body = incident(
                number,
                title=f"EligibilityReconciliationBatchProcessor_{number} does not finish before "
                "the overnight window closes and blocks the enrolment feed for every region",
            )
            add_knowledge(self.owner, self.app.pk, title, body, source=f"servicenow://{number}")
        add_knowledge(self.owner, self.app.pk, "Retention_policy_" + "x" * 60, "Kept six years.")
        old_document(self.owner, self.app, "Disaster_recovery_runbook_" + "y" * 60)
        old_document(self.owner, self.app, "How consent changes reach the partner export job")

    def send_out_of_view(self, where, height):
        """Send is in the window, in this machine's font and in a wide one:
        Verdana is as wide as what Linux puts in Segoe UI's place."""
        found = []
        for font in ("Verdana, 'DejaVu Sans', sans-serif", ""):
            self.page.evaluate(SET_FONT, font)
            send = self.page.locator("#chat-send").bounding_box()
            if send["y"] + send["height"] > height:
                found.append(f"{where}: Send ends at {send['y'] + send['height']:.0f}"
                             f" in {font or 'its own font'}")
        return found

    def in_a_wide_font(self):
        """What no longer fits where Segoe UI is not: Linux puts one this wide in its place."""
        self.page.evaluate(SET_FONT, "Verdana, 'DejaVu Sans', sans-serif")
        found = self.page.evaluate(BROKEN_WORDS)
        found += [f"out of sight in its table, {text}" for text in self.page.evaluate(OUT_OF_SIGHT)]
        over = self.page.evaluate(GEOMETRY)
        if over["overflow"] > 1:
            found.append(f"{over['overflow']}px too wide, {over['widest']}")
        return found

    def test_every_screen_fits_is_named_and_is_readable(self):
        problems, rows = [], []
        for size, (width, height) in SIZES.items():
            self.page.set_viewport_size({"width": width, "height": height})
            for name in SCREENS:
                args = () if name in EVERYWHERE else (self.app.pk,)
                query = "?peek=" + str(
                    KnowledgeEntry.objects.filter(title__startswith="Eligibility").first().pk
                ) if name == "serviceops" else "?q=api-1" if name == "component-impact" else ""
                self.open(name, *args, query=query)
                self.page.wait_for_load_state("networkidle")
                where = f"{self.browser_name}/{size}/{name}"
                for wanted in POPULATED.get(name, ()):
                    self.assertEqual(self.page.locator(wanted).count(), 1, (where, wanted))
                geometry = self.page.evaluate(GEOMETRY)
                unnamed = self.page.evaluate(UNNAMED)
                contrast = self.page.evaluate(CONTRAST)
                problems += [f"{where}: {text}" for text in self.page.evaluate(BROKEN_WORDS)]
                clipped = self.page.evaluate(CLIPPED)
                problems += [f"{where}: cut off {text}" for text in clipped]
                problems += [f"{where}: out of sight in its table, {text}"
                             for text in self.page.evaluate(OUT_OF_SIGHT)]
                rows.append({"where": where, **geometry, "unnamed": unnamed,
                             "contrast": contrast, "clipped": clipped})
                if geometry["overflow"] > 1:
                    problems.append(
                        f"{where}: {geometry['overflow']}px too wide, {geometry['widest']}"
                    )
                problems += [f"{where}: no name for {html}" for html in unnamed]
                problems += [f"{where}: contrast {text}" for text in contrast]
                if name == "chat":
                    problems += self.send_out_of_view(where, height)
                folder = evidence_folder()
                if folder and size in {"laptop-1366x768", "1366x768-at-125"}:
                    shots = Path(folder, "desktop")
                    shots.mkdir(exist_ok=True)
                    self.page.screenshot(path=str(shots / f"{self.browser_name}-{size}-{name}.png"))
                if (spare := self.page.evaluate(NOTHING_BELOW)) > 24:
                    problems.append(f"{where}: {spare}px of nothing under the page")
                problems += [f"{where}, wide font: {text}" for text in self.in_a_wide_font()]
        if evidence_folder():
            Path(evidence_folder(), f"E-desktop-{self.browser_name}.json").write_text(
                json.dumps({"screens": len(rows), "problems": problems, "rows": rows}, indent=1),
                encoding="utf-8",
            )
        self.assertEqual(sorted(set(problems)), [])
        self.assertNoScriptErrors()


    def test_the_pages_before_and_outside_any_screen_are_readable(self):
        """Signing in, and an address that leads nowhere: both draw the frame alone."""
        self.page.goto(f"{self.live_server_url}/no-such-page/")
        self.script_errors[:] = [
            said for said in self.script_errors if "status of 404 " not in said]
        for name in ("not-found", "login"):
            if name == "login":
                self.context.clear_cookies()
                self.open("login")
            for size, (width, height) in SIZES.items():
                with self.subTest(name=name, size=size):
                    self.page.set_viewport_size({"width": width, "height": height})
                    self.assertTrue(self.page.locator("main h1, main h2").first.is_visible())
                    self.assertLessEqual(self.page.evaluate(GEOMETRY)["overflow"], 1)
                    for check in (UNNAMED, CONTRAST, CLIPPED, BROKEN_WORDS):
                        self.assertEqual(self.page.evaluate(check), [])
        self.assertNoScriptErrors()


class EdgeDesktopTests(DesktopGeometryTests):
    """Skips only where Edge is not installed; DIGITAL_BRAIN_REQUIRE_EDGE=1 makes
    that a failure too, which is how the Windows job runs it."""

    browser_name = "edge"
    channel = "msedge"
