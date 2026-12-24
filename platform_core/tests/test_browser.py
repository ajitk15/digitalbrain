"""Browser end-to-end tests: real pages, real JavaScript, against a live server.

The rest of the suite checks rendered HTML and server behaviour. That is how a
script error that made every in-place progress update throw for a day went
unnoticed: no test ran the script. These drive the installed Chrome through
Playwright, so the JavaScript is exercised the way a reader's browser runs it.

The provider is never called: the model is replaced at `platform_core.ai`, and
because the live server runs in this process, the request threads and the
streaming worker thread see the same replacement.

Skipped, saying why, where Playwright or Chrome is not installed, or when
DIGITAL_BRAIN_BROWSER_TESTS=0. Run just these with:

    .venv/Scripts/python.exe manage.py test platform_core.tests.test_browser
"""

import json
import os
import time
from types import SimpleNamespace
from unittest import SkipTest
from unittest.mock import patch

from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from platform_core.models import (
    AIConfiguration,
    ApplicationFeature,
    ChatConversation,
    ChatMessage,
    GraphRevision,
    KnowledgeGraph,
    TriageRun,
)
from platform_core.workbench import add_knowledge

from . import browsers, test_documents

#: How long to wait for something the page should do by itself. Live progress
#: refreshes every 2.5 seconds, and one retry after a dropped connection waits 5.
PATIENCE_MS = 15000


def browser_or_skip(channel=None):
    """(playwright, browser), or SkipTest with the reason.

    With DIGITAL_BRAIN_REQUIRE_BROWSER=1 - set it in any CI job that is meant to
    run these - a missing Playwright or browser is a failure, not a skip, so the
    coverage cannot quietly disappear; DIGITAL_BRAIN_REQUIRE_EDGE=1 says it of
    Edge. A browser that is installed and will not start fails either way
    (`browsers.start`).
    """
    # Desktop uses installed Chrome; the demo image ships Chromium.
    channel = channel or os.environ.get("DIGITAL_BRAIN_BROWSER_CHANNEL", "chrome")
    setting = browsers.REQUIRED_BY.get(channel, "DIGITAL_BRAIN_REQUIRE_BROWSER")
    required = os.environ.get(setting) == "1"
    if os.environ.get("DIGITAL_BRAIN_BROWSER_TESTS") == "0" and not required:
        raise SkipTest("Browser tests disabled by DIGITAL_BRAIN_BROWSER_TESTS=0.")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        missing = "Playwright is not installed: uv sync --group dev."
        if required:
            raise browsers.BrowserBroken(f"{setting}=1, but {missing}") from None
        raise SkipTest(missing) from None
    driver = sync_playwright().start()
    try:
        return driver, browsers.start(driver, channel)
    except BaseException:
        driver.stop()
        raise


@override_settings(
    DOCUMENT_AUTO_CONVERT=False,
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    CLAUDE_USE_HOST_LOGIN=False,
)
class BrowserTestCase(StaticLiveServerTestCase):
    """A signed-in owner in a fresh page, with every script error collected."""

    #: The Playwright channel this class needs; None is the run's own choice.
    channel = None

    @classmethod
    def setUpClass(cls):
        # Playwright's sync API runs an event loop on this thread; the ORM calls
        # the tests make here are ordinary synchronous ones.
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
        cls.driver, cls.browser = browser_or_skip(cls.channel)
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls.browser.close()
        cls.driver.stop()

    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        self.context = self.browser.new_context()
        self.addCleanup(self.context.close)
        self.sign_in(self.owner)
        self.page = self.context.new_page()
        self.page.set_default_timeout(PATIENCE_MS)
        self.script_errors = []
        self.page.on("pageerror", lambda error: self.script_errors.append(str(error)))
        self.page.on(
            "console",
            lambda message: (
                self.script_errors.append(message.text)
                if message.type == "error" and "favicon" not in message.text
                else None
            ),
        )

    def sign_in(self, user):
        """The session a sign-in would make, handed to the browser as its cookie."""
        self.client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
        self.context.clear_cookies()
        self.context.add_cookies(
            [
                {
                    "name": settings.SESSION_COOKIE_NAME,
                    "value": self.client.cookies[settings.SESSION_COOKIE_NAME].value,
                    "url": self.live_server_url,
                }
            ]
        )

    def open(self, name, *args, query=""):
        url = f"{self.live_server_url}{reverse(name, args=args)}{query}"
        self.page.goto(url)
        return url

    def assertNoScriptErrors(self):
        self.assertEqual(self.script_errors, [], "the page raised script or CSP errors")

    def mark_page(self):
        """A flag only this page load carries: a reload would lose it."""
        self.page.evaluate("window.__samePage = true")

    def assertSamePage(self):
        self.assertTrue(self.page.evaluate("window.__samePage === true"), "the page reloaded")


class PagesTests(BrowserTestCase):
    def test_every_main_screen_loads_without_script_or_csp_errors(self):
        """A thrown script or a refused inline style shows up here first."""
        for name in (
            "graph",
            "documents",
            "tickets",
            "chat",
            "serviceops",
            "serviceops-runs",
            "onboarding",
            "plans",
            "code-graph",
            "code-repositories",
            "connectors",
            "credentials",
            "application-features",
        ):
            with self.subTest(screen=name):
                self.script_errors.clear()
                self.open(name, self.app.pk)
                self.page.wait_for_load_state("networkidle")
                self.assertNoScriptErrors()


#: Nothing a reader needs is set smaller than this. Measured as rendered, so a
#: rule in the legacy stylesheet that still wins the cascade is caught too.
MIN_TEXT_PX = 11

SMALL_TEXT = """(minimum) => {
  const small = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const text = walker.currentNode.textContent.trim();
    const el = walker.currentNode.parentElement;
    if (!text || !el || el.closest('svg, [aria-hidden="true"], .sr-only')) continue;
    const box = el.getBoundingClientRect();
    if (!box.width || !box.height || getComputedStyle(el).visibility === 'hidden') continue;
    const size = parseFloat(getComputedStyle(el).fontSize);
    if (size >= minimum) continue;
    const tag = el.tagName.toLowerCase();
    small.push(`${size}px <${tag} class="${el.className}">${text.slice(0, 40)}`);
  }
  return [...new Set(small)];
}"""


class SidebarTreeTests(BrowserTestCase):
    def test_a_long_name_wraps_and_its_kind_does_not(self):
        """ "Knowledge Platform" beside its kind broke "Product" across two lines."""
        from platform_core.models import Portfolio, Product

        Product.objects.filter(pk=self.app.product_id).update(name="Knowledge Platform")
        Portfolio.objects.filter(pk=self.app.product.portfolio_id).update(
            name="Integrated Care Coordination Portfolio"
        )
        for width, height in ((1280, 720), (1440, 900)):
            with self.subTest(size=f"{width}x{height}"):
                self.page.set_viewport_size({"width": width, "height": height})
                self.open("application", self.app.pk)
                lines = self.page.locator(".org-tree summary .tree-kind").evaluate_all(
                    """(kinds) => kinds.map((kind) => {
                      const range = document.createRange();
                      range.selectNodeContents(kind);
                      const rects = [...range.getClientRects()];
                      const tops = new Set(rects.map((r) => Math.round(r.top)));
                      return [kind.textContent, tops.size];
                    })"""
                )
                self.assertIn(["Product", 1], lines)
                self.assertTrue(all(count == 1 for _, count in lines), lines)
        self.assertNoScriptErrors()


class ReadabilityTests(BrowserTestCase):
    def test_no_screen_sets_text_smaller_than_the_minimum(self):
        for name in (
            "dashboard",
            "graph",
            "documents",
            "tickets",
            "chat",
            "serviceops",
            "onboarding",
            "plans",
        ):
            with self.subTest(screen=name):
                if name == "dashboard":
                    self.page.goto(f"{self.live_server_url}{reverse('dashboard')}")
                else:
                    self.open(name, self.app.pk)
                self.page.wait_for_load_state("networkidle")
                self.assertEqual(self.page.evaluate(SMALL_TEXT, MIN_TEXT_PX), [])


#: What a screen reader or a keyboard needs from every page, checked as
#: rendered. Not a full WCAG audit - no contrast, no reading order - but the
#: failures here are the ones that make a control unusable rather than awkward.
ACCESSIBILITY = r"""() => {
  const found = [];
  const visible = (el) => {
    if (el.closest('[hidden], template, dialog:not([open])')) return false;
    const style = getComputedStyle(el);
    return style.display !== 'none' && style.visibility !== 'hidden';
  };
  const describe = (el) => `<${el.tagName.toLowerCase()}${el.id ? ' id=' + el.id : ''}` +
    `${el.className && typeof el.className === 'string' ? ' class="' + el.className + '"' : ''}` +
    `${el.name ? ' name=' + el.name : ''}>`;
  const named = (el) => {
    if ((el.getAttribute('aria-label') || '').trim()) return true;
    const by = el.getAttribute('aria-labelledby');
    const text = (id) => (document.getElementById(id)?.textContent || '').trim();
    if (by && by.split(/\s+/).some(text)) {
      return true;
    }
    if ((el.getAttribute('title') || '').trim()) return true;
    return false;
  };
  if (!document.documentElement.lang) found.push('no lang on <html>');
  if (document.querySelectorAll('main').length !== 1) found.push('not exactly one <main>');
  if (!document.querySelector('h1')) found.push('no <h1>');
  const ids = {};
  for (const el of document.querySelectorAll('[id]')) ids[el.id] = (ids[el.id] || 0) + 1;
  for (const [id, count] of Object.entries(ids)) if (count > 1) found.push(`duplicate id ${id}`);
  for (const el of document.querySelectorAll('input, select, textarea')) {
    if (el.type === 'hidden' || !visible(el)) continue;
    const labelled = named(el) || [...(el.labels || [])].some((l) => l.textContent.trim());
    if (!labelled) found.push(`unlabelled ${describe(el)}`);
  }
  for (const el of document.querySelectorAll('button, a[href], [role="button"], summary')) {
    if (!visible(el)) continue;
    const text = (el.innerText || el.textContent || '').trim();
    const img = [...el.querySelectorAll('img[alt]')].some((i) => i.alt.trim());
    if (!text && !named(el) && !img) found.push(`unnamed ${describe(el)}`);
  }
  for (const el of document.querySelectorAll('img')) {
    if (!el.hasAttribute('alt')) found.push(`img without alt ${el.src.slice(-40)}`);
  }
  for (const el of document.querySelectorAll('svg')) {
    if (el.closest('[aria-hidden="true"]') || el.getAttribute('aria-hidden') === 'true') continue;
    if (el.getAttribute('role') === 'img' && named(el)) continue;
    if (el.closest('a, button') && (el.closest('a, button').textContent || '').trim()) continue;
    found.push(`svg neither hidden nor named in ${describe(el.parentElement)}`);
  }
  let last = 0;
  const headings = document.querySelectorAll('main :is(h1, h2, h3, h4, h5, h6)');
  for (const h of headings) {
    if (!visible(h)) continue;
    const level = Number(h.tagName[1]);
    const title = h.textContent.trim().slice(0, 40);
    if (last && level > last + 1) found.push(`heading jumps h${last} to h${level}: ${title}`);
    last = level;
  }
  return [...new Set(found)];
}"""

#: The focused element, described, if nothing marks it: no outline and no
#: box-shadow, on it or - for a visually hidden radio - on its label.
FOCUS_MARK = """() => {
  const el = document.activeElement;
  if (!el || el === document.body) return '';
  const marked = (node) => {
    if (!node) return false;
    const style = getComputedStyle(node);
    return (style.outlineStyle !== 'none' && parseFloat(style.outlineWidth) > 0)
      || style.boxShadow !== 'none';
  };
  const label = el.labels && el.labels[0];
  if (marked(el) || marked(label) || marked(label && label.querySelector('span'))) return '';
  const text = (el.textContent || el.name || '').trim().slice(0, 30);
  return `<${el.tagName.toLowerCase()} class="${el.className}">${text}`;
}"""

#: WCAG 2.2 text contrast, computed as rendered: 4.5:1, or 3:1 for large text
#: (24px, or 18.66px bold). The background is found by walking up to the first
#: opaque colour, blending each translucent layer on the way, and an ancestor's
#: opacity fades the text toward it. Text over an image or a gradient is not
#: judged - there is no single background colour to judge it against - and
#: neither is a disabled control, which WCAG exempts.
CONTRAST = r"""() => {
  const parse = (value) => {
    const m = value.match(/rgba?\(([^)]+)\)/);
    if (!m) return null;
    const p = m[1].split(/[ ,/]+/).filter(Boolean).map(Number);
    return {r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1};
  };
  const over = (top, under) => ({
    r: top.r * top.a + under.r * (1 - top.a),
    g: top.g * top.a + under.g * (1 - top.a),
    b: top.b * top.a + under.b * (1 - top.a), a: 1,
  });
  const lum = (c) => {
    const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
  };
  const background = (el) => {
    const layers = [];
    for (let node = el; node; node = node.parentElement) {
      const style = getComputedStyle(node);
      if (style.backgroundImage !== 'none') return null;
      const colour = parse(style.backgroundColor);
      if (colour && colour.a > 0) { layers.push(colour); if (colour.a >= 1) break; }
    }
    let result = {r: 255, g: 255, b: 255, a: 1};
    for (const layer of layers.reverse()) result = over(layer, result);
    return result;
  };
  const found = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const text = walker.currentNode.textContent.trim();
    const el = walker.currentNode.parentElement;
    const unseen = 'svg, [hidden], template, dialog:not([open]), .sr-only';
    if (!text || !el || el.closest(unseen)) continue;
    if (el.closest(':disabled, [aria-disabled="true"], option')) continue;
    const box = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    if (!box.width || !box.height || style.visibility === 'hidden') continue;
    const bg = background(el);
    if (!bg) continue;
    let opacity = 1;
    for (let node = el; node; node = node.parentElement) {
      opacity *= Number(getComputedStyle(node).opacity);
    }
    const colour = parse(style.color);
    const fg = over({...colour, a: colour.a * opacity}, bg);
    const [hi, lo] = [lum(fg), lum(bg)].sort((a, b) => b - a);
    const ratio = (hi + 0.05) / (lo + 0.05);
    const size = parseFloat(style.fontSize);
    const large = size >= 24 || (size >= 18.66 && Number(style.fontWeight) >= 700);
    if (ratio < (large ? 3 : 4.5)) {
      found.push(`${ratio.toFixed(2)} ${style.color} on rgb(${bg.r|0},${bg.g|0},${bg.b|0}) ` +
        `<${el.tagName.toLowerCase()} class="${el.className}">${text.slice(0, 30)}`);
    }
  }
  return [...new Set(found)];
}"""

#: Every screen a person reaches from the navigation.
AUDITED = (
    "graph",
    "documents",
    "tickets",
    "source-add",
    "source-check",
    "chat",
    "serviceops",
    "serviceops-runs",
    "onboarding",
    "application-identity",
    "plans",
    "code-graph",
    "code-repositories",
    "connectors",
    "credentials",
    "application-features",
    "ai-settings",
    "usage",
    "application-access",
    "api-tokens",
    "chat-settings",
)


class AccessibilityTests(BrowserTestCase):
    def test_every_screen_names_its_controls_and_keeps_its_headings_in_order(self):
        report = {}
        for name in ("dashboard", "attention", *AUDITED):
            if name in ("dashboard", "attention"):
                self.page.goto(f"{self.live_server_url}{reverse(name)}")
            else:
                self.open(name, self.app.pk)
            self.page.wait_for_load_state("networkidle")
            problems = self.page.evaluate(ACCESSIBILITY)
            if problems:
                report[name] = problems
        self.assertEqual(report, {}, json.dumps(report, indent=1))

    def test_text_has_enough_contrast_to_read(self):
        report = {}
        for name in ("dashboard", "attention", *AUDITED):
            if name in ("dashboard", "attention"):
                self.page.goto(f"{self.live_server_url}{reverse(name)}")
            else:
                self.open(name, self.app.pk)
            self.page.wait_for_load_state("networkidle")
            problems = self.page.evaluate(CONTRAST)
            if problems:
                report[name] = problems
        self.assertEqual(report, {}, json.dumps(report, indent=1))

    def test_every_control_reached_by_tab_shows_where_the_focus_is(self):
        unmarked = {}
        for name in ("documents", "source-add", "chat", "serviceops", "onboarding", "ai-settings"):
            self.open(name, self.app.pk)
            self.page.wait_for_load_state("networkidle")
            missing = []
            for _ in range(40):
                self.page.keyboard.press("Tab")
                found = self.page.evaluate(FOCUS_MARK)
                if found:
                    missing.append(found)
            if missing:
                unmarked[name] = sorted(set(missing))
        self.assertEqual(unmarked, {}, json.dumps(unmarked, indent=1))

    def test_a_popup_is_usable_from_the_keyboard_alone(self):
        self.open("documents", self.app.pk)
        opener = self.page.locator("a[data-modal][href$='/documents/add/']").first
        opener.focus()
        self.page.keyboard.press("Enter")
        self.page.wait_for_selector("dialog[open] main, dialog[open] h1")
        inside = self.page.evaluate("!!document.activeElement.closest('dialog[open]')")
        self.assertTrue(inside, "focus stayed behind the popup")
        self.page.keyboard.press("Escape")
        self.assertFalse(self.page.evaluate("!!document.querySelector('dialog[open]')"))
        back = self.page.evaluate("document.activeElement.getAttribute('href') || ''")
        self.assertTrue(back.endswith("/documents/add/"), "focus did not return to its opener")
        self.assertNoScriptErrors()

    def test_the_close_in_a_popups_header_shuts_it(self):
        self.open("documents", self.app.pk)
        opener = self.page.locator("a[data-modal][href$='/documents/add/']").first
        opener.click()
        self.page.wait_for_selector("dialog[open] .modal-dismiss[aria-label='Close']")
        self.page.click("dialog[open] .modal-dismiss")
        self.page.wait_for_selector("dialog[open]", state="detached")
        back = self.page.evaluate("document.activeElement.getAttribute('href') || ''")
        self.assertTrue(back.endswith("/documents/add/"), "focus did not return to its opener")
        self.assertNoScriptErrors()


class ChatLayoutTests(BrowserTestCase):
    """Chat's own task fits a laptop window: at 1280x720 the message area had
    100px and Send was below the fold, and a new chat opened on a disabled
    "AI · setup required" mode with Send enabled."""

    def setUp(self):
        super().setUp()
        from platform_core.models import Application

        Application.objects.filter(pk=self.app.pk).update(setup_completed_at=timezone.now())

    def measure(self):
        return self.page.evaluate(
            """() => {
              const box = (s) => document.querySelector(s).getBoundingClientRect();
              const mode = document.getElementById('chat-mode');
              return {
                send: box('#chat-send').bottom, composer: box('#chat-composer').top,
                messages: box('#chat-messages').height,
                starter: Math.max(...[...document.querySelectorAll('.chat-starters a')]
                  .map((a) => a.getBoundingClientRect().bottom)),
                starters: document.querySelectorAll('.chat-starters a').length,
                messagesBottom: box('#chat-messages').bottom,
                mode: mode.value, modeDisabled: mode.selectedOptions[0].disabled,
                height: innerHeight,
              };
            }"""
        )

    def test_the_conversation_and_send_fit_a_laptop_window(self):
        """Every starter, not just the first, and with setup unfinished too:
        the setup strip takes height, and that is when the composer covered
        the lower suggestions."""
        from platform_core.models import AIConfiguration, Application

        # Starters are about the sources here, so there have to be some: as long
        # as a title may be before a starter leaves it out.
        for name in ("Payment", "Appointment", "Prescription"):
            add_knowledge(
                self.owner, self.app.pk, f"{name} gateway release runbook",
                f"# {name}\n\n## Rolling back a release that failed its checks\n\nStop it first.",
            )
        cases = [(finished, ai) for finished in (True, False) for ai in (False, True)]
        for finished, ai in cases:
            Application.objects.filter(pk=self.app.pk).update(
                setup_completed_at=timezone.now() if finished else None
            )
            AIConfiguration.objects.filter(application=self.app, purpose="chat").delete()
            if ai:
                AIConfiguration.objects.create(
                    application=self.app,
                    purpose="chat",
                    provider="openai",
                    model="gpt-5.6-luna",
                    input_rate=1,
                    output_rate=1,
                    configured_by=self.owner,
                    enabled=True,
                )
            for width, height in ((1280, 720), (1366, 768), (1440, 900)):
                with self.subTest(size=f"{width}x{height}", setup_finished=finished, ai=ai):
                    self.page.set_viewport_size({"width": width, "height": height})
                    self.open("chat", self.app.pk, query="?new=1")
                    found = self.measure()
                    self.assertGreater(found["starters"], 1)
                    self.assertLessEqual(found["send"], found["height"], "Send is below the fold")
                    self.assertGreaterEqual(found["messages"], 140)
                    self.assertLessEqual(found["starter"], found["composer"], "starter covered")
                    # The whole message area, not just the starters: a sticky
                    # composer once covered its bottom, where the latest
                    # answer is scrolled to.
                    self.assertLessEqual(
                        found["messagesBottom"], found["composer"], "composer covers messages"
                    )
        self.assertNoScriptErrors()

    def test_the_latest_answer_is_not_under_the_composer(self):
        """A long conversation opens at its end; that end must be readable."""
        from platform_core.models import Application

        Application.objects.filter(pk=self.app.pk).update(setup_completed_at=None)
        conversation = ChatConversation.objects.create(
            application=self.app, user=self.owner, title="Long", mode="search"
        )
        for number in range(6):
            for offset, role in enumerate(("user", "assistant")):
                ChatMessage.objects.create(
                    conversation=conversation, application=self.app, user=self.owner,
                    role=role, body=f"{role} {number} " * 60, sequence=2 * number + offset,
                    status="complete",
                )
        for width, height in ((1280, 720), (1366, 768), (1440, 900)):
            with self.subTest(size=f"{width}x{height}"):
                self.page.set_viewport_size({"width": width, "height": height})
                self.open("chat", self.app.pk, query=f"?conversation={conversation.pk}")
                composer = self.page.locator("#chat-composer").bounding_box()
                # chat.js scrolls to the end, smoothly, so give it a moment.
                deadline = time.monotonic() + 5
                while True:
                    last = self.page.locator(".chat-message").last.bounding_box()
                    end = last["y"] + last["height"]
                    if end <= composer["y"] + 1 or time.monotonic() > deadline:
                        break
                    time.sleep(0.1)
                self.assertLessEqual(end, composer["y"] + 1, "latest answer under the composer")
                self.assertGreater(end, composer["y"] - 80, "not opened at the latest answer")
                self.assertLessEqual(composer["y"] + composer["height"], height)
        self.assertNoScriptErrors()

    def test_without_ai_a_new_chat_opens_on_a_mode_that_works(self):
        self.open("chat", self.app.pk, query="?new=1")
        found = self.measure()
        self.assertEqual(found["mode"], "search")
        self.assertFalse(found["modeDisabled"])
        self.assertIn("AI answers are not set up here", self.page.inner_text(".chat-setup"))


class SettingsTabsTests(BrowserTestCase):
    """Every settings screen is one click away, from a sidebar beside the page."""

    def sidebar(self):
        return self.page.evaluate(
            """() => {
              const nav = document.querySelector('.settings-sidebar');
              const body = document.querySelector('.settings-body');
              return {
                groups: [...nav.querySelectorAll('.settings-group-title')]
                  .map(p => p.textContent.trim()),
                links: [...nav.querySelectorAll('a')].map(a => a.textContent.trim()),
                current: nav.querySelector('[aria-current]')?.textContent.trim(),
                beside: nav.getBoundingClientRect().right <= body.getBoundingClientRect().left,
                pageScrolls: document.documentElement.scrollWidth > window.innerWidth,
              };
            }"""
        )

    def test_every_settings_screen_is_listed_beside_the_page_on_a_laptop(self):
        self.page.set_viewport_size({"width": 1280, "height": 800})
        self.open("ai-settings", self.app.pk)
        found = self.sidebar()
        self.assertEqual(found["groups"], ["Application", "AI", "Integrations", "Access"])
        for label in ("Appearance", "Features", "Chat history", "AI settings", "AI costs"):
            self.assertIn(label, found["links"])
        self.assertEqual(found["current"], "AI settings")
        self.assertTrue(found["beside"], found)
        self.assertFalse(found["pageScrolls"], found)
        self.page.get_by_role("link", name="Appearance", exact=True).click()
        appearance_url = reverse("application-identity", args=[self.app.pk])
        self.page.wait_for_url(f"{self.live_server_url}{appearance_url}*")
        self.assertEqual(self.sidebar()["current"], "Appearance")
        self.assertNoScriptErrors()

    def test_a_narrow_window_stacks_the_sidebar_without_a_scrollbar(self):
        self.page.set_viewport_size({"width": 800, "height": 800})
        self.open("chat-settings", self.app.pk)
        found = self.sidebar()
        self.assertFalse(found["beside"], found)
        self.assertFalse(found["pageScrolls"], found)
        self.assertEqual(found["current"], "Chat history")
        self.assertNoScriptErrors()


class KnowledgeGraphCanvasTests(BrowserTestCase):
    """The knowledge graph is one live canvas: every node drawn, a node reachable
    from the keyboard list, and no script or CSP errors along the way.

    These read the Detail view, every section, row and value; the Map is
    `KnowledgeMapTests`. The choice is the browser's own, kept in storage."""

    def setUp(self):
        super().setUp()
        from platform_core.graphs import rebuild

        self.page.add_init_script(
            "try { localStorage.setItem('digital-brain.knowledge.view', 'detail'); } catch (e) {}"
        )

        add_knowledge(
            self.owner,
            self.app.pk,
            "Configuration",
            "| Node | Queue |\n| --- | --- |\n| NODE1 | Q1 |\n| NODE2 | Q1 |\n| NODE3 | Q2 |",
        )
        rebuild(self.app.pk)

    def test_every_node_is_drawn_and_the_layout_settles(self):
        self.open("graph", self.app.pk)
        self.page.wait_for_selector("#graph-canvas[data-state='settled']")
        found = self.page.evaluate(
            """() => {
              const canvas = document.getElementById('graph-canvas');
              const data = JSON.parse(document.getElementById('knowledge-graph-data').textContent);
              const pixels = canvas.getContext('2d')
                .getImageData(0, 0, canvas.width, canvas.height).data;
              let painted = 0;
              for (let i = 3; i < pixels.length; i += 4) if (pixels[i]) painted += 1;
              return {
                drawn: Number(canvas.dataset.nodes),
                edges: Number(canvas.dataset.edges),
                total: data.nodes.length,
                painted,
                count: document.getElementById('graph-count').textContent,
              };
            }"""
        )
        self.assertGreater(found["total"], 2, found)
        self.assertEqual(found["drawn"], found["total"], found)
        self.assertGreater(found["edges"], 0, found)
        self.assertGreater(found["painted"], 100, found)
        self.assertIn(f"{found['total']} of {found['total']} nodes shown", found["count"])
        self.assertNoScriptErrors()

    def run_at(self, status="building", **progress):
        KnowledgeGraph.objects.filter(application=self.app).update(
            status=status, stage="Extracting relationships with claude-sonnet-5-5",
            started_at=timezone.now(), updated_at=timezone.now(),
            requested_model="claude-sonnet-5-5", progress=progress or None,
        )

    def test_a_runs_card_moves_in_place_and_the_page_loads_once_it_ends(self):
        self.run_at(step="extract", to_read=8, read=2, found=9)
        self.open("graph", self.app.pk)
        self.page.wait_for_selector(".graph-run-bar progress[value='2']")
        self.page.evaluate("() => { window.sameDocument = true; }")
        self.run_at(step="extract", to_read=8, read=5, found=20)
        self.page.wait_for_selector(".graph-run-bar progress[value='5']")
        self.assertTrue(self.page.evaluate("() => window.sameDocument === true"))
        self.run_at(status="ready")
        self.page.wait_for_selector(".graph-run", state="detached")
        self.assertFalse(self.page.evaluate("() => window.sameDocument === true"))
        self.assertNoScriptErrors()

    def test_a_run_that_ends_never_reloads_a_graph_somebody_is_exploring(self):
        self.run_at(step="extract", to_read=8, read=2, found=9)
        self.open("graph", self.app.pk)
        self.page.wait_for_selector("#graph-canvas[data-state='settled']")
        self.page.locator("#graph-canvas").click(position={"x": 60, "y": 200})
        self.page.evaluate("() => { window.sameDocument = true; }")
        self.run_at(status="ready")
        self.page.wait_for_selector(".graph-run-ended:not([hidden])")
        self.assertTrue(self.page.locator(".graph-run-now").is_hidden())
        self.assertTrue(self.page.evaluate("() => window.sameDocument === true"))
        self.page.click(".graph-run-ended a")
        self.page.wait_for_selector(".graph-run", state="detached")
        self.assertNoScriptErrors()

    def test_related_code_opens_file_and_returns_to_the_selected_node(self):
        import hashlib

        from platform_core.graphs import rebuild
        from platform_core.models import CodeFile, CodeRepository, CodeSnapshot

        add_knowledge(self.owner, self.app.pk, "Consent", "FR-09 uses services/consent.py")
        rebuild(self.app.pk)
        revision = GraphRevision.objects.filter(application=self.app).first()
        revision.published_at = timezone.now()
        revision.save(update_fields=["published_at"])
        repository = CodeRepository.objects.create(
            application=self.app, added_by=self.owner, name="CarePath", status="ready",
            external_id="acme/care", source_url="https://github.com/acme/care",
        )
        snapshot = CodeSnapshot.objects.create(repository=repository, number=1, commit_sha="a" * 40)
        content = "# FR-09 consent\n"
        file = CodeFile.objects.create(
            snapshot=snapshot, path="services/consent.py", content=content,
            digest=hashlib.sha256(content.encode()).hexdigest(), language="python",
        )
        node = next(n["id"] for n in revision.data["nodes"]
                    if n["kind"] == "section" and "FR-09" in n["label"])
        self.open("graph", self.app.pk, query=f"?version={revision.number}&node={node}")
        selector = f"#graph-inspector a[href='{reverse('code-file', args=[self.app.pk, file.pk])}']"
        self.page.wait_for_selector(selector)
        # No button to press: the focused node's code is drawn as it arrives.
        self.page.wait_for_selector("#graph-canvas[data-code-nodes='1'][data-code-edges='1']")
        self.assertTrue(self.page.get_by_text("Code reference", exact=True).is_visible())
        # The path match and identifier match share one file node and one edge,
        # and focusing the node again does not draw them twice.
        self.page.select_option("#graph-node", node)
        self.page.wait_for_selector(selector)
        self.page.wait_for_selector("#graph-canvas[data-code-nodes='1'][data-code-edges='1']")
        code_id = f"code:{snapshot.pk}:{file.pk}"
        self.page.select_option("#graph-node", code_id)
        self.page.get_by_role("link", name="Open in Code Graph", exact=True).wait_for()
        self.assertIn("Shared identifier FR-09", self.page.inner_text("#graph-inspector"))
        self.page.get_by_role("button", name="Back to knowledge node", exact=True).click()
        self.page.wait_for_selector(f"#graph-canvas[data-focus='{node}']")
        self.page.locator("#graph-reset").click()
        self.page.wait_for_selector("#graph-canvas[data-code-nodes='0'][data-code-edges='0']")
        self.page.select_option("#graph-node", node)
        self.page.wait_for_selector(selector)
        self.page.locator(selector).first.click()
        self.page.get_by_text("Related knowledge", exact=True).wait_for()
        self.page.locator("#related-knowledge details summary").first.click()
        self.page.get_by_text(
            f"Explore in graph v{revision.number}", exact=True
        ).first.click()
        self.page.wait_for_selector(f"#graph-canvas[data-focus='{node}']")
        self.assertNoScriptErrors()

    def test_typing_shows_the_best_match_and_its_code_in_one_step(self):
        """Find a node used to need a pick from the list and then a button press
        before a requirement and its code were on the canvas together."""
        import hashlib

        from platform_core.graphs import rebuild
        from platform_core.models import CodeFile, CodeRepository, CodeSnapshot

        add_knowledge(self.owner, self.app.pk, "Consent", "FR-09 uses services/consent.py")
        rebuild(self.app.pk)
        revision = GraphRevision.objects.filter(application=self.app).first()
        revision.published_at = timezone.now()
        revision.save(update_fields=["published_at"])
        repository = CodeRepository.objects.create(
            application=self.app, added_by=self.owner, name="CarePath", status="ready",
            external_id="acme/care", source_url="https://github.com/acme/care",
        )
        snapshot = CodeSnapshot.objects.create(repository=repository, number=1, commit_sha="a" * 40)
        content = "# FR-09 consent\n"
        CodeFile.objects.create(
            snapshot=snapshot, path="services/consent.py", content=content,
            digest=hashlib.sha256(content.encode()).hexdigest(), language="python",
        )
        node = next(n["id"] for n in revision.data["nodes"]
                    if n["kind"] == "section" and "FR-09" in n["label"])
        self.open("graph", self.app.pk, query=f"?version={revision.number}")
        self.page.wait_for_selector("#graph-canvas[data-nodes]")
        self.page.locator("#graph-search").press_sequentially("FR-09")
        self.page.wait_for_selector(f"#graph-canvas[data-focus='{node}']")
        self.page.wait_for_selector("#graph-canvas[data-code-nodes='1'][data-code-edges='1']")
        self.assertEqual(self.page.input_value("#graph-node"), node)
        self.assertIn("1 related code file shown", self.page.inner_text("#graph-code-status"))
        # A term that matches nothing says so, rather than leaving a stale list.
        self.page.locator("#graph-search").fill("NODE-THAT-DOES-NOT-EXIST")
        self.assertEqual(
            self.page.locator("#graph-node option").first.inner_text(), "No node matches"
        )
        self.assertNoScriptErrors()

    def test_choosing_a_node_from_the_list_inspects_it(self):
        self.open("graph", self.app.pk)
        self.page.wait_for_selector("#graph-canvas[data-nodes]")
        option = self.page.locator("#graph-node option").nth(1)
        node_id = option.get_attribute("value")
        label = option.inner_text().split(": ", 1)[1]
        self.page.select_option("#graph-node", node_id)
        self.page.wait_for_selector(f"#graph-canvas[data-focus='{node_id}']")
        self.assertEqual(self.page.inner_text("#graph-inspector h2"), label)
        self.assertNoScriptErrors()

    def test_on_a_desktop_the_inspector_sits_beside_the_canvas(self):
        """Below the canvas, a selected node's evidence was a screen's scroll away."""
        self.page.set_viewport_size({"width": 1440, "height": 900})
        self.open("graph", self.app.pk)
        self.page.wait_for_selector("#graph-canvas[data-state='settled']")
        boxes = self.page.evaluate(
            """() => [document.getElementById('graph-canvas'),
                      document.getElementById('graph-inspector')]
              .map((node) => node.getBoundingClientRect().toJSON())"""
        )
        canvas, inspector = boxes
        self.assertGreaterEqual(inspector["left"], canvas["right"], boxes)
        self.assertLess(abs(inspector["top"] - canvas["top"]), 40, boxes)
        self.assertNoScriptErrors()

    def test_the_legend_is_on_the_canvas_and_matches_the_filters(self):
        """The filters are folded away, so the colours need a key that is not."""
        self.open("graph", self.app.pk)
        self.page.wait_for_selector("#graph-legend-nodes .legend-item")
        self.assertTrue(self.page.is_visible("#graph-legend-nodes .legend-item"))
        self.assertFalse(self.page.is_visible("#graph-filters .graph-filter"))
        read = """() => ({
          legend: [...document.querySelectorAll('#graph-legend-nodes .legend-item')].map(
            (item) => [item.textContent, getComputedStyle(item.firstChild).backgroundColor]),
          filters: [...document.querySelectorAll('#graph-filters .graph-filter')].map(
            (item) => [item.textContent,
                       getComputedStyle(item.querySelector('.graph-swatch')).backgroundColor]),
          edges: document.getElementById('graph-legend-edges').textContent,
        })"""
        dark = self.page.evaluate(read)
        self.assertEqual(dark["legend"], dark["filters"])
        self.assertIn("Structure", dark["edges"])
        self.page.click("#graph-theme")
        light = self.page.evaluate(read)
        self.assertEqual(light["legend"], light["filters"])
        self.assertNotEqual(light["legend"], dark["legend"])
        self.assertNoScriptErrors()


class KnowledgeMapTests(BrowserTestCase):
    """The Map: one node a source, joined through the references they define and
    cite, a selected node lit two steps out, and the path between two nodes."""

    def setUp(self):
        super().setUp()
        from platform_core.graphs import rebuild

        add_knowledge(
            self.owner, self.app.pk, "Business requirements",
            "# Business requirements\n\n| ID | Requirement |\n| --- | --- |\n"
            "| BR-05 | Every disclosure is checked against consent |\n",
        )
        add_knowledge(
            self.owner, self.app.pk, "Security design",
            "# Security design\n\nThe consent check enforces BR-05 before any export.\n",
        )
        add_knowledge(
            self.owner, self.app.pk, "CARE-431 - An auditor receives the full record",
            "CARE-431 - An auditor receives the full record\n\nKey: KAN-8\n\n"
            "BR-05 requires the consent check.\n",
        )
        rebuild(self.app.pk)

    def map_nodes(self):
        return self.page.evaluate(
            "() => JSON.parse(document.getElementById('knowledge-graph-map').textContent).nodes"
        )

    def test_the_map_opens_by_default_and_switches_to_detail_and_back(self):
        self.open("graph", self.app.pk)
        self.page.wait_for_selector("#graph-canvas[data-mode='map'][data-state='settled']")
        nodes = self.map_nodes()
        drawn = int(self.page.get_attribute("#graph-canvas", "data-nodes"))
        # Table values, AI entities and references one source alone names wait
        # to be asked for.
        self.assertEqual(drawn, len([
            n for n in nodes
            if n["kind"] not in {"value", "entity"}
            and not (n["kind"] == "reference" and n["sources"] < 2)
        ]))
        self.assertEqual(self.page.get_attribute("#graph-mode-map", "aria-pressed"), "true")
        self.assertIn("Defines", self.page.inner_text("#graph-legend-edges"))
        self.page.click("#graph-mode-detail")
        self.page.wait_for_selector("#graph-canvas[data-mode='detail']")
        self.assertEqual(self.page.get_attribute("#graph-mode-detail", "aria-pressed"), "true")
        self.assertGreater(int(self.page.get_attribute("#graph-canvas", "data-nodes")), drawn)
        self.page.click("#graph-mode-map")
        self.page.wait_for_selector("#graph-canvas[data-mode='map']")
        self.assertNoScriptErrors()

    def test_a_reference_says_who_defines_and_who_cites_it(self):
        self.open("graph", self.app.pk)
        self.page.wait_for_selector("#graph-canvas[data-mode='map']")
        br05 = next(n["id"] for n in self.map_nodes() if n["label"] == "BR-05")
        self.page.select_option("#graph-node", br05)
        self.page.wait_for_selector(f"#graph-canvas[data-focus='{br05}']")
        text = self.page.inner_text("#graph-inspector")
        self.assertIn("Defined in (1)", text)
        self.assertIn("Cited by (2)", text)
        self.page.get_by_role("button", name="Business requirements", exact=True).click()
        self.page.wait_for_selector("#graph-canvas[data-focus]:not([data-focus=''])")
        self.assertNotEqual(self.page.get_attribute("#graph-canvas", "data-focus"), br05)
        self.assertNoScriptErrors()

    def test_the_path_between_a_ticket_and_the_requirement_it_breaks(self):
        self.open("graph", self.app.pk)
        self.page.wait_for_selector("#graph-canvas[data-mode='map']")
        ticket = next(n["id"] for n in self.map_nodes() if n["kind"] == "ticket")
        self.page.select_option("#graph-node", ticket)
        self.page.wait_for_selector(f"#graph-canvas[data-focus='{ticket}']")
        self.page.fill("#graph-path-to", "Business requirements")
        self.page.click("#graph-path-go")
        self.page.wait_for_selector("#graph-canvas[data-path='3']")
        steps = self.page.inner_text("#graph-path-result")
        self.assertIn("BR-05", steps)
        self.assertIn("2 steps", steps)
        self.page.locator("#graph-canvas").press("Escape")
        self.page.wait_for_selector("#graph-canvas[data-path='']")
        self.assertNoScriptErrors()

    def test_open_in_detail_keeps_the_selected_node(self):
        self.open("graph", self.app.pk)
        self.page.wait_for_selector("#graph-canvas[data-mode='map']")
        br05 = next(n["id"] for n in self.map_nodes() if n["label"] == "BR-05")
        self.page.select_option("#graph-node", br05)
        self.page.get_by_role("button", name="Open in Detail", exact=True).click()
        self.page.wait_for_selector(f"#graph-canvas[data-mode='detail'][data-focus='{br05}']")
        self.assertNoScriptErrors()


class OperationsOnTheMapTests(BrowserTestCase):
    """One graph screen: the live operations graph drawn on the Map, dotted, one
    filter to hide it, and an incident's "Show on the graph" landing on it."""

    def setUp(self):
        super().setUp()
        from platform_core.graphs import rebuild

        def incident(number, title):
            header = (
                f"Type: Incident\nNumber: {number}\nState: New\nService: CarePath\n"
                f"CI: api-green\nOpened: 2026-09-20T10:00:00Z"
            )
            return add_knowledge(
                self.owner, self.app.pk, title,
                f"{title}\n\n{header}\n\nBulk export 504 gateway timeout.",
                source=f"https://example.service-now.com/incident.do?sys_id={number}",
            )

        self.incidents = [
            incident("INC9", "Export times out"), incident("INC2", "Export timed out")
        ]
        rebuild(self.app.pk)

    def map_nodes(self):
        return self.page.evaluate(
            "() => JSON.parse(document.getElementById('knowledge-graph-map').textContent).nodes"
        )

    def test_the_live_layer_is_drawn_and_hides_as_one(self):
        self.open("graph", self.app.pk, query="?view=map")
        self.page.wait_for_selector("#graph-canvas[data-mode='map'][data-state='settled']")
        self.assertIn("Live operations link", self.page.inner_text("#graph-legend-edges"))
        drawn = int(self.page.get_attribute("#graph-canvas", "data-nodes"))
        live_only = [n for n in self.map_nodes() if n.get("operations") and n["kind"] != "service"]
        self.assertTrue(live_only, "the operations graph added nothing to the Map")
        self.page.click(".graph-more summary")
        self.page.uncheck("input[data-kind='operations']")
        self.page.wait_for_selector(f"#graph-canvas[data-nodes='{drawn - len(live_only)}']")
        self.page.check("input[data-kind='operations']")
        self.page.wait_for_selector(f"#graph-canvas[data-nodes='{drawn}']")
        self.assertNoScriptErrors()

    def test_the_filter_panel_opens_inside_the_pane_where_the_toolbar_wraps(self):
        # The pane clips (rounded corners, its own scrolling). At 1100px the
        # toolbar wraps, "Filter and colour" starts a line, and a panel opened
        # leftward was cut off under the sidebar - checkboxes included - while
        # on a wider screen it fits. CI's fonts wrap it at the default size.
        inside = """() => {
          const panel = document.querySelector('.graph-more-panel').getBoundingClientRect();
          const pane = document.querySelector('.kb-pane.kb-graph').getBoundingClientRect();
          return panel.left >= pane.left && panel.right <= pane.right;
        }"""
        for width in (1100, 1440):
            with self.subTest(width=width):
                self.page.set_viewport_size({"width": width, "height": 800})
                self.open("graph", self.app.pk, query="?view=map")
                self.page.wait_for_selector("#graph-canvas[data-mode='map'][data-state='settled']")
                self.page.click(".graph-more summary")
                self.page.wait_for_selector(".graph-more[open][data-placed]")
                self.assertTrue(self.page.evaluate(inside), "the filter panel is cut off")
                self.page.uncheck("input[data-kind='operations']", timeout=5000)
                self.page.click(".graph-more summary")
                self.page.wait_for_selector(".graph-more:not([open]):not([data-placed])")
        self.assertNoScriptErrors()

    def test_an_incident_lands_on_its_own_node(self):
        incident = self.incidents[0]
        self.open("graph", self.app.pk, query=f"?record={incident.pk}")
        self.page.wait_for_selector("#graph-canvas[data-mode='map']")
        node = next(n["id"] for n in self.map_nodes() if n.get("knowledge_id") == str(incident.pk))
        self.page.wait_for_selector(f"#graph-canvas[data-focus='{node}']")
        self.assertIn("live operations link", self.page.inner_text("#graph-inspector"))
        self.assertNoScriptErrors()


class KnowledgeQualityTests(BrowserTestCase):
    """Quality opens on one verdict over five checks, then the steps that move
    them; the benchmark is a popup over it rather than a tab of its own."""

    def setUp(self):
        super().setUp()
        from platform_core.benchmark import run
        from platform_core.graphs import rebuild
        from platform_core.models import BenchmarkQuestion, GraphRevision

        add_knowledge(
            self.owner,
            self.app.pk,
            "Configuration",
            "| Node | Queue |\n| --- | --- |\n| NODE1 | Q1 |\n| NODE2 | Q1 |\n| NODE3 | Q2 |",
        )
        rebuild(self.app.pk)
        BenchmarkQuestion.objects.create(
            application=self.app, question="Which queue is NODE1 on?", expected="Configuration"
        )
        run(self.app, GraphRevision.objects.filter(application=self.app).first())

    def test_five_checks_in_a_row_with_nothing_spilling(self):
        self.page.set_viewport_size({"width": 1366, "height": 900})
        self.open("graph", self.app.pk, query="?tab=quality")
        checks = self.page.locator(".quality-check")
        checks.first.wait_for()
        self.assertEqual(checks.count(), 5)
        tops = {round(checks.nth(i).bounding_box()["y"]) for i in range(5)}
        self.assertEqual(len(tops), 1, "the five checks did not sit in one row")
        spills = self.page.evaluate(
            """() => [...document.querySelectorAll(
                 '.quality-check, .quality-step, .quality-panel, .tile, .bar-list td')]
              .filter((el) => el.scrollWidth > el.clientWidth + 1).map((el) => el.className)"""
        )
        self.assertEqual(spills, [])
        self.assertEqual(self.page.evaluate(SMALL_TEXT, MIN_TEXT_PX), [])
        self.assertEqual(self.page.evaluate(CONTRAST), [])
        self.assertNoScriptErrors()

    def test_a_narrow_window_stacks_the_checks_and_scrolls_only_the_source_map(self):
        self.page.set_viewport_size({"width": 800, "height": 900})
        self.open("graph", self.app.pk, query="?tab=quality")
        self.page.locator(".quality-check").first.wait_for()
        wider = self.page.evaluate(
            "() => document.documentElement.scrollWidth > document.documentElement.clientWidth"
        )
        self.assertFalse(wider, "the page scrolled sideways")
        self.assertEqual(self.page.evaluate(SMALL_TEXT, MIN_TEXT_PX), [])
        self.assertNoScriptErrors()

    def test_it_is_drawn_with_the_portals_own_boxes_and_bars(self):
        """The tab once grew 14px corners, shadows and ring gauges no other page had."""
        self.page.set_viewport_size({"width": 1366, "height": 900})
        self.open("graph", self.app.pk, query="?tab=quality")
        self.page.locator(".quality-check").first.wait_for()
        boxes = self.page.evaluate(
            """() => [...document.querySelectorAll(
                 '.quality-verdict, .quality-step, .quality-panel, .quality-metrics')]
              .map((el) => { const s = getComputedStyle(el);
                return [el.className, parseFloat(s.borderTopLeftRadius), s.boxShadow]; })"""
        )
        self.assertGreaterEqual(len(boxes), 4)
        self.assertEqual({radius for _, radius, _ in boxes}, {7.0}, boxes)
        self.assertEqual({shadow for _, _, shadow in boxes}, {"none"}, boxes)
        # No ring gauge: the only circles in a check are its status icon's own.
        self.assertEqual(
            self.page.locator(".quality-check svg:not(.quality-status svg) circle").count(), 0
        )
        measured = self.page.locator(".quality-check:not(.quality-check-none)")
        self.assertEqual(
            self.page.locator(
                ".quality-check:not(.quality-check-none) progress.quality-check-bar"
            ).count(),
            measured.count(),
        )
        # Every status says itself in words beside an icon, never by colour alone.
        for status in self.page.locator(".quality-check .quality-status").all():
            self.assertTrue(status.inner_text().strip())
            self.assertEqual(status.locator("svg").count(), 1)
        title = self.page.locator(".view-title").evaluate("(el) => getComputedStyle(el).fontSize")
        headline = self.page.locator("#quality-verdict-title").evaluate(
            "(el) => getComputedStyle(el).fontSize"
        )
        self.assertLess(float(headline[:-2]), float(title[:-2]), "a headline above the page title")
        self.assertNoScriptErrors()

    def test_the_verdict_comes_first_then_steps_and_details_on_demand(self):
        from platform_core.models import BenchmarkRun

        BenchmarkRun.objects.filter(application=self.app).update(found=0)
        self.open("graph", self.app.pk, query="?tab=quality")
        self.page.get_by_role("heading", name="Answers miss their sources").wait_for()
        verdict = self.page.locator(".quality-verdict").bounding_box()
        steps = self.page.locator(".quality-steps").bounding_box()
        self.assertLess(verdict["y"], steps["y"])
        first = self.page.locator(".quality-step").first
        self.assertIn("Answers find the right source", first.inner_text())
        self.assertFalse(self.page.locator(".tile").first.is_visible())
        self.page.locator(".quality-metrics > summary").click()
        self.assertTrue(self.page.locator(".tile").first.is_visible())
        self.assertNoScriptErrors()

    def test_the_questions_open_over_quality_and_a_new_one_stays_in_the_popup(self):
        self.open("graph", self.app.pk, query="?tab=quality")
        self.mark_page()
        self.page.locator(".quality-check-link").click()
        dialog = self.page.locator("dialog[open]")
        dialog.get_by_role("heading", name="Test questions").wait_for()
        dialog.get_by_text("Cited #").first.wait_for()
        self.assertEqual(dialog.locator(".bench-bar").count(), 3)
        dialog.get_by_role("textbox", name="Question:").fill("Which queue is NODE3 on?")
        dialog.get_by_role("textbox", name="Should cite:").fill("Configuration")
        dialog.get_by_role("button", name="Add question").click()
        dialog.get_by_text("Which queue is NODE3 on?").first.wait_for()
        dialog.get_by_text("Not scored yet").wait_for()
        self.assertSamePage()
        self.assertNoScriptErrors()

    def test_a_question_file_imported_from_the_popup_lands_on_the_questions(self):
        """A file needs a multipart post, which modal.js leaves to the browser."""
        self.open("graph", self.app.pk, query="?tab=quality")
        self.page.locator(".quality-check-link").click()
        dialog = self.page.locator("dialog[open]")
        dialog.get_by_role("heading", name="Import questions from a file").wait_for()
        dialog.locator("input[type=file][name=file]").set_input_files(
            {
                "name": "questions.csv",
                "mimeType": "text/csv",
                "buffer": b"Question,Should cite\nWhich queue is NODE3 on?,Configuration\n",
            }
        )
        dialog.get_by_role("button", name="Import").click()
        self.page.get_by_text("Added 1 question(s)").wait_for()
        self.page.get_by_text("Which queue is NODE3 on?").first.wait_for()
        self.assertNoScriptErrors()


class ReleaseCheckTests(BrowserTestCase):
    """Publishing opens the release check over Versions; a warning keeps the popup
    open until a reason is given, and publishing lands back on Versions."""

    def setUp(self):
        super().setUp()
        from platform_core.graphs import rebuild
        from platform_core.models import GraphRevision, KnowledgeEntry
        from platform_core.release import publish

        add_knowledge(self.owner, self.app.pk, "Runbook", "Restart the worker when it stalls.")
        add_knowledge(self.owner, self.app.pk, "Design", "The service reads consent first.")
        rebuild(self.app.pk)
        publish(self.owner, self.app, GraphRevision.objects.get(application=self.app).number)
        KnowledgeEntry.objects.filter(application=self.app, title="Design").update(active=False)
        rebuild(self.app.pk)
        self.draft = GraphRevision.objects.filter(application=self.app).first()

    def test_a_warning_needs_a_reason_in_the_popup_and_publishing_returns_to_versions(self):
        self.open("graph", self.app.pk, query="?tab=versions")
        self.mark_page()
        self.page.get_by_role("link", name="Check and publish").first.click()
        dialog = self.page.locator("dialog[open]")
        heading = f"Release check · version {self.draft.number}"
        dialog.get_by_role("heading", name=heading).wait_for()
        dialog.get_by_text("Keeps every source the published version read").wait_for()
        reason = dialog.get_by_role("textbox", name="Why should version")
        reason.fill("Design was retired on purpose")
        dialog.get_by_role("button", name="Publish anyway").click()
        # The popup follows the redirect and the page reloads on Versions,
        # where the version now reads as published over its warning.
        self.page.get_by_text("Published over a warning").wait_for()
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.publish_reason, "Design was retired on purpose")
        self.assertNoScriptErrors()


class ReportAnswerTests(BrowserTestCase):
    """"Wrong answer?" opens the report form over chat; sending it closes the popup,
    lands back on the conversation and puts the question in Knowledge → Learned."""

    def test_a_report_is_sent_from_the_popup_and_waits_in_learned(self):
        from platform_core.models import ChatConversation, ChatMessage, LearningCandidate

        conversation = ChatConversation.objects.create(
            application=self.app, user=self.owner, title="Refunds", mode="search"
        )
        ChatMessage.objects.create(
            application=self.app, user=self.owner, conversation=conversation, role="user",
            body="How long do refunds take?", sequence=1, mode="search",
        )
        answer = ChatMessage.objects.create(
            application=self.app, user=self.owner, conversation=conversation,
            role="assistant", body="Nothing matched.", sequence=2, mode="search",
        )
        self.open("chat", self.app.pk, query=f"?conversation={conversation.pk}")
        self.page.get_by_role("link", name="Wrong answer?").click()
        dialog = self.page.locator("dialog[open]")
        dialog.get_by_role("heading", name="Report this answer").wait_for()
        dialog.get_by_role("textbox", name="What was wrong?").fill("It missed the refund policy")
        dialog.get_by_role("textbox", name="Should cite").fill("refund-policy")
        dialog.get_by_role("button", name="Send for review").click()
        # The popup follows the redirect, which consumes its message, and the
        # page reloads on the conversation with the popup gone.
        self.page.locator("dialog[open]").wait_for(state="hidden")
        self.page.get_by_role("link", name="Wrong answer?").wait_for()
        candidate = LearningCandidate.objects.get(message=answer)
        self.assertEqual((candidate.kind, candidate.expected), ("wrong", "refund-policy"))
        self.open("learned", self.app.pk)
        self.page.get_by_role("heading", name="“How long do refunds take?”").wait_for()
        self.page.get_by_text("Answer marked wrong").first.wait_for()
        self.assertNoScriptErrors()


class ChatCase(BrowserTestCase):
    """Chat with AI answers and two published versions, the model replaced."""

    def setUp(self):
        super().setUp()
        add_knowledge(
            self.owner, self.app.pk, "Deploy runbook", "Traffic is served by carepath-api-green."
        )
        for purpose in ("chat", "graph_retrieval"):
            AIConfiguration.objects.create(
                application=self.app,
                purpose=purpose,
                provider="openai",
                model="gpt-5.6-luna",
                enabled=True,
                input_rate=1,
                output_rate=2,
                configured_by=self.owner,
            )
        for number in (1, 2):
            GraphRevision.objects.create(
                application=self.app,
                number=number,
                fingerprint=f"f{number}",
                published_at=timezone.now(),
                data={"nodes": [], "edges": [], "sources": []},
                quality={},
            )
        self.asked = []

    def provider(self):
        """The model, replaced: records what it was asked and streams a reply."""
        config = SimpleNamespace(provider="openai", model="gpt-5.6-luna")
        asked = self.asked

        def citations(app_id, question, version=None, user=None):
            asked.append({"version": version})
            return []

        def stream(user, app, config, token, question, seed, history, session):
            for piece in ("carepath-api-", "green serves traffic."):
                session.emit("delta", {"t": piece})
                time.sleep(0.05)
            return "carepath-api-green serves traffic.", []

        return (
            patch("platform_core.ai.chat_configuration", return_value=(self.app, config, "k")),
            patch("platform_core.ai.stream_chat_answer", side_effect=stream),
            patch("platform_core.ai.generate_title", return_value=None),
            patch("platform_core.graph_ai.graph_citations", side_effect=citations),
        )

    def ask(self, question):
        composer = self.page.locator("#chat-composer textarea")
        composer.fill(question)
        # Enter sends, as the composer says; the keyboard path is the one tested.
        composer.press("Enter")


class ChatTests(ChatCase):
    def test_a_new_conversation_answers_from_the_version_chosen(self):
        """The version picker sits outside the composer and joins it with
        form=. The streaming request once left it out, and every answer came
        from the published graph instead of the version chosen."""
        patches = self.provider()
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        self.open("chat", self.app.pk, query="?new=1")
        # Folded behind its summary line; a reader opens it to choose.
        self.page.locator(".answer-settings > summary").click()
        self.page.select_option("#chat-mode", "graph")
        self.page.select_option("#graph-version", "1")
        self.mark_page()
        self.ask("Which deployment serves traffic?")
        answer = self.page.locator(".chat-assistant").last
        answer.get_by_text("carepath-api-green serves traffic.").wait_for()
        # The finished message, rendered by the server once the worker has
        # written it - not just the streamed text, which arrives first.
        self.page.locator('.chat-assistant[data-status="complete"]').last.wait_for()
        self.assertSamePage()
        conversation = ChatConversation.objects.get()
        self.assertEqual(conversation.graph_version, 1)
        self.assertEqual(self.asked, [{"version": 1}])
        self.assertEqual(ChatMessage.objects.get(role="assistant").status, "complete")
        self.assertNoScriptErrors()

    def test_a_lost_response_is_not_asked_twice_and_still_answered(self):
        """The first request reaches the server, which saves it, but the browser
        never hears back. The fallback post carries the same key, and the server
        shows the saved conversation rather than asking - and paying - again.

        Not asking twice is half of it: the saved answer was a placeholder nobody
        was streaming, and it once stayed empty for good. It must resume."""
        patches = self.provider()
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        dropped = []

        def lose_the_response(route):
            if route.request.method == "POST" and not dropped:
                route.fetch()  # the server saves the question...
                dropped.append(route.request.url)
                route.abort("connectionreset")  # ...and the browser never learns it
            else:
                route.continue_()

        chat_url = f"{self.live_server_url}{reverse('chat', args=[self.app.pk])}"
        # The chat page only - not the answer's stream or fragment beneath it,
        # which interception would buffer rather than stream.
        self.page.route(
            lambda url: url.split("?")[0] == chat_url,
            lose_the_response,
        )
        self.open("chat", self.app.pk, query="?new=1")
        self.ask("Which deployment serves traffic?")
        self.page.wait_for_url("**conversation=**")
        self.assertEqual(len(dropped), 1)
        self.assertEqual(ChatMessage.objects.filter(role="user").count(), 1)
        conversation = ChatConversation.objects.get()
        self.assertIn(str(conversation.pk), self.page.url)
        self.assertEqual(ChatMessage.objects.filter(role="user").first().conversation, conversation)
        # And the answer arrives: the stranded placeholder resumes on this page.
        self.page.locator(".chat-assistant").last.get_by_text(
            "carepath-api-green serves traffic."
        ).wait_for()
        # The finished message, rendered by the server once the worker has
        # written it - not just the streamed text, which arrives first.
        self.page.locator('.chat-assistant[data-status="complete"]').last.wait_for()
        answer = ChatMessage.objects.get(role="assistant")
        self.assertEqual(answer.status, "complete")
        self.assertEqual(answer.body, "carepath-api-green serves traffic.")
        self.assertEqual(ChatMessage.objects.filter(role="user").count(), 1)
        # The fallback's own navigation aborted the first fetch; that is the
        # scenario, not an error in the page's scripts.
        self.script_errors = [e for e in self.script_errors if "net::ERR" not in e]
        self.assertNoScriptErrors()

    def test_a_dropped_stream_is_not_reopened_and_shows_what_was_saved(self):
        """A dropped connection used to run the server-error path: the stream
        was finished on the spot and the composer reset as if the answer were
        done, with no word of what happened. Reconnecting is no better here:
        opening the stream again starts the answer again, a second paid call.
        So the page says the connection was lost, opens nothing, and shows the
        row once the server's worker has saved it."""
        config = SimpleNamespace(provider="openai", model="gpt-5.6-luna")
        started = []

        def slow(user, app, config, token, question, seed, history, session):
            started.append(question)
            deadline = time.monotonic() + 20
            while not session.stopped and time.monotonic() < deadline:
                session.emit("delta", {"t": "still answering "})
                time.sleep(0.2)
            return "still answering", []

        for item in (
            patch("platform_core.ai.chat_configuration", return_value=(self.app, config, "k")),
            patch("platform_core.ai.stream_chat_answer", side_effect=slow),
            patch("platform_core.ai.generate_title", return_value=None),
        ):
            item.start()
            self.addCleanup(item.stop)
        # Every EventSource the page opens, so the test can drop one the way a
        # network does: an "error" event with no data. An init script runs
        # before the page's own and is not subject to its CSP.
        self.page.add_init_script(
            """(() => {
              const Real = window.EventSource;
              window.__streams = [];
              window.EventSource = function (url, options) {
                const source = new Real(url, options);
                window.__streams.push(source);
                return source;
              };
              window.EventSource.prototype = Real.prototype;
              Object.assign(window.EventSource, {
                CONNECTING: Real.CONNECTING, OPEN: Real.OPEN, CLOSED: Real.CLOSED,
              });
            })()"""
        )
        self.open("chat", self.app.pk, query="?new=1")
        self.mark_page()
        self.ask("Which deployment serves traffic?")
        self.page.locator(".chat-assistant").last.get_by_text("still answering").first.wait_for()
        self.page.evaluate("window.__streams[0].dispatchEvent(new Event('error'))")
        status = self.page.locator("#chat-status")
        self.page.get_by_text("Connection lost").wait_for()
        self.assertEqual(self.page.locator("#chat-send").inner_text(), "Send")
        self.assertTrue(self.page.locator("#chat-send").is_disabled())
        # The worker stops when its reader is gone, and the saved row is shown.
        self.page.locator('.chat-assistant[data-status="stopped"]').wait_for(timeout=45000)
        self.assertSamePage()
        self.assertTrue(status.is_hidden())
        self.assertFalse(self.page.locator("#chat-send").is_disabled())
        self.assertEqual(ChatMessage.objects.get(role="assistant").status, "stopped")
        self.assertEqual(len(started), 1, "the stream was opened again: a second paid call")
        self.assertEqual(self.page.evaluate("window.__streams.length"), 1)
        self.assertNoScriptErrors()

    def test_with_redis_a_dropped_stream_reconnects_and_the_answer_carries_on(self):
        """With Redis the answer outlives its connection. The server ends the
        first response after two events, as a proxy timing out would; the
        browser's own EventSource reconnects with the last event it saw, and the
        answer carries on from there - no word twice, and no second paid call."""
        import fakeredis

        from platform_core import broker
        from platform_core.agent_runtime import streaming

        redis_on = override_settings(REDIS={"host": "redis"})
        redis_on.enable()
        self.addCleanup(redis_on.disable)
        broker.use(fakeredis.FakeRedis(decode_responses=True))
        self.addCleanup(broker.use, None)
        config = SimpleNamespace(provider="openai", model="gpt-5.6-luna")
        started = []

        def answer(user, app, config, token, question, seed, history, session):
            started.append(question)
            for piece in ("one ", "two ", "three ", "four"):
                session.emit("delta", {"t": piece})
                time.sleep(0.4)
            return "one two three four", []

        real_follow, cut = streaming.follow, []

        def follow(client, message_id, cursor):
            frames = real_follow(client, message_id, cursor)
            if cut:
                yield from frames
                return
            cut.append(cursor)
            for _ in range(2):
                yield next(frames)
            frames.close()

        for item in (
            patch("platform_core.ai.chat_configuration", return_value=(self.app, config, "k")),
            patch("platform_core.ai.stream_chat_answer", side_effect=answer),
            patch("platform_core.ai.generate_title", return_value=None),
            patch.object(streaming, "follow", side_effect=follow),
        ):
            item.start()
            self.addCleanup(item.stop)
        self.open("chat", self.app.pk, query="?new=1")
        self.mark_page()
        self.ask("Count to four?")
        self.page.locator('.chat-assistant[data-status="complete"]').last.wait_for(timeout=30000)
        self.assertSamePage()
        self.assertEqual(len(cut), 1, "the first response was never cut")
        self.assertEqual(len(started), 1, "the reconnect asked the model again")
        answer_row = ChatMessage.objects.get(role="assistant")
        self.assertEqual((answer_row.status, answer_row.body), ("complete", "one two three four"))
        self.assertIn("one two three four", self.page.locator(".chat-assistant").last.inner_text())
        self.assertTrue(self.page.locator("#chat-status").is_hidden())
        self.assertNoScriptErrors()


class LiveProgressTests(BrowserTestCase):
    """A run page follows the run by itself, and says so when it cannot."""

    def setUp(self):
        super().setUp()
        from platform_core.serviceops_triage import queue_run

        self.incident = add_knowledge(
            self.owner,
            self.app.pk,
            "Export times out",
            "Export times out\n\nType: Incident\nNumber: INC1\nState: New\n\n504 gateway timeout.",
            source="https://acme.service-now.com/nav_to.do?uri=incident.do%3Fsys_id%3D1",
        )
        # No triage model is configured, so the run skips the model step and
        # nothing is ever charged.
        self.run = queue_run(self.owner, self.app.pk, self.incident)

    def open_run(self):
        self.open("serviceops", self.app.pk, query=f"?incident={self.incident.pk}")
        self.section = self.page.locator('[data-live="triage-run"]')
        self.assertEqual(self.section.get_attribute("data-live-pending"), "")
        self.mark_page()

    def finished(self):
        # A selector, not wait_for_function: that evaluates a string, which the
        # page's CSP refuses, as it should.
        self.page.locator('[data-live="triage-run"]:not([data-live-pending])').wait_for()

    def finish_run(self):
        from platform_core.serviceops_triage import execute_run

        execute_run(TriageRun.objects.get(pk=self.run.pk))

    def test_the_page_updates_in_place_when_the_run_finishes(self):
        self.open_run()
        self.finish_run()
        self.finished()
        self.assertSamePage()
        self.assertIn("Run #1", self.section.inner_text())
        self.assertNoScriptErrors()

    def test_the_finished_run_opens_on_its_analysis_and_the_summary_follows(self):
        """Both live parts are swapped: the run card, open on its root cause
        analysis, and the latest-triage panel beside the incident. The card is a
        native fold, so it closes with no script of its own."""
        self.open_run()
        latest = self.page.locator('[data-live="triage-latest"]')
        self.assertIn("Working", latest.inner_text())
        self.finish_run()
        self.finished()
        self.page.locator('[data-live="triage-latest"] .confidence-ring').wait_for()
        self.assertSamePage()
        card = self.page.locator("details.run-card#run-1")
        self.assertIsNotNone(card.get_attribute("open"))
        self.assertIn("Root cause analysis", card.inner_text())
        self.assertIn("Historical events", card.inner_text())
        card.locator("summary.run-summary").click()
        self.page.locator("details.run-card#run-1:not([open])").wait_for()
        self.assertNoScriptErrors()

    def test_a_dropped_connection_is_said_and_then_recovered_from(self):
        page_url = f"{self.live_server_url}{reverse('serviceops', args=[self.app.pk])}**"
        failures = []

        def drop_one_refresh(route):
            if route.request.resource_type == "fetch" and not failures:
                failures.append(route.request.url)
                route.abort("connectionreset")
            else:
                route.continue_()

        self.open_run()
        self.page.route(page_url, drop_one_refresh)
        status = self.page.locator("#live-status")
        status.wait_for()
        self.assertIn("Connection interrupted", status.inner_text())
        self.finish_run()
        self.finished()
        self.assertEqual(status.count(), 0, "the interruption notice outlived the recovery")
        self.assertSamePage()
        self.script_errors = [e for e in self.script_errors if "net::ERR" not in e]
        self.assertNoScriptErrors()


class FactoryReviewArrivesTests(BrowserTestCase):
    """A run page open while the analysis works shows the review when it lands.

    Stage 3 is rendered only once there are gaps, so the live refresh had no
    element to swap: the header said "Awaiting review", its button pointed at
    #stage-3, there was no stage 3, and polling stopped because nothing was
    pending any more. Only a reload showed the controls.
    """

    def setUp(self):
        from platform_core.models import ApplicationGrant, FactoryRun

        super().setUp()
        ApplicationGrant.objects.filter(application=self.app, user=self.owner).update(
            can_approve=True
        )
        self.run = FactoryRun.objects.create(
            application=self.app,
            requested_by=self.owner,
            ticket_external_id="CARE-1",
            ticket_title="Export times out",
            status="running",
        )

    def finish_analysis(self):
        """What the worker does when the analysis returns: a plan with gaps."""
        from platform_core.models import ChangePlan, FactoryRun, PlanItem

        plan = ChangePlan.objects.create(
            application=self.app, author=self.owner, title="Fix", proposal="p",
            validation="v", digest="d", status="pending",
        )
        for number in (1, 2):
            PlanItem.objects.create(
                plan=plan, sequence=number, category="stated", title=f"Gap {number}",
                explanation="e", change_summary="c",
            )
        FactoryRun.objects.filter(pk=self.run.pk).update(plan=plan, status="awaiting_review")

    def test_the_review_stage_appears_in_place_and_its_pickers_work(self):
        self.open("run-detail", self.app.pk, self.run.pk)
        self.page.locator('[data-live="run-hero"][data-live-pending]').wait_for()
        self.assertEqual(self.page.locator("#stage-3").count(), 0)
        self.mark_page()
        self.finish_analysis()
        stage = self.page.locator('[data-live="stage-3"]')
        stage.wait_for()
        self.assertSamePage()
        # In order: after the analysis, not wherever it happened to land.
        self.assertEqual(
            self.page.locator("details.stage").evaluate_all("(all) => all.map((d) => d.id)")[:3],
            ["stage-1", "stage-2", "stage-3"],
        )
        boxes = stage.locator("input.gap-pick")
        self.assertEqual(boxes.count(), 2)
        # Select all / Clear all is bound on the document, so markup that
        # arrived after load is enhanced like markup that was there.
        stage.get_by_role("button", name="Clear all").click()
        self.assertEqual([boxes.nth(i).is_checked() for i in range(2)], [False, False])
        stage.get_by_role("button", name="Select all").click()
        self.assertEqual([boxes.nth(i).is_checked() for i in range(2)], [True, True])
        self.assertTrue(stage.get_by_role("button", name="Approve").first.is_visible())
        self.assertNoScriptErrors()

    def test_several_stages_arriving_at_once_keep_their_order(self):
        """Each new stage was placed after the last one the page already had,
        so stages arriving in one refresh landed in reverse: 3, 4, 7, 6, 5."""
        from platform_core.models import FactoryRun, ProposedChange

        self.open("run-detail", self.app.pk, self.run.pk)
        self.page.locator('[data-live="run-hero"][data-live-pending]').wait_for()
        self.mark_page()
        # Analysis, approval and preparation all land before the next refresh,
        # so stages 3, 4 and 5 arrive together.
        self.finish_analysis()
        run = FactoryRun.objects.get(pk=self.run.pk)
        run.plan.status = "approved"
        run.plan.save(update_fields=["status"])
        ProposedChange.objects.create(run=run, path="app/util.py", content="X = 2\n")
        FactoryRun.objects.filter(pk=run.pk).update(status="prepared")
        self.page.locator('[data-live="run-hero"]:not([data-live-pending])').wait_for()
        self.page.locator('[data-live="stage-5"]').wait_for()
        self.assertSamePage()
        order = "(all) => all.map((node) => node.dataset.live)"
        live = self.page.locator("main > [data-live]").evaluate_all(order)
        self.page.reload()
        rendered = self.page.locator("main > [data-live]").evaluate_all(order)
        self.assertIn("stage-4", rendered)
        self.assertEqual(live, rendered)
        self.assertNoScriptErrors()


class SourceCheckTests(BrowserTestCase):
    """Check sources opens over Sources as a popup, and reads as it does alone."""

    def setUp(self):
        super().setUp()
        import hashlib

        from platform_core import source_map
        from platform_core.models import Document

        from .test_source_map import REQUIREMENTS, TESTS
        from .test_source_quality import FLAWED

        source_map._cache.clear()
        for name, content in (("requirements.docx", REQUIREMENTS),
                              ("test-plan.docx", TESTS), ("release-plan.docx", FLAWED)):
            document = Document.objects.create(
                application=self.app, uploaded_by=self.owner, name=name, size=len(content),
                sha256=hashlib.sha256(content.encode()).hexdigest(), status="ready",
                origin="upload",
            )
            add_knowledge(self.owner, self.app.pk, name, content, document=document)

    def test_check_sources_opens_over_sources_and_links_each_source(self):
        self.open("documents", self.app.pk)
        self.mark_page()
        self.page.get_by_role("link", name="Check sources").click()
        dialog = self.page.locator("dialog[open]")
        dialog.get_by_role("heading", name="Check sources").wait_for()
        self.assertEqual(dialog.locator(".bench-bar").count(), 3)
        self.assertEqual(dialog.locator(".source-map-table tbody tr").count(), 3)
        dialog.get_by_text("Not referenced by any other source").wait_for()
        # Format and Content, each a verdict in words and a score out of 100.
        self.assertEqual(dialog.locator(".source-map-table .check-line").count(), 6)
        self.assertIn("/100", dialog.locator(".source-map-table .check-score").first.inner_text())
        self.assertSamePage()
        self.assertEqual(self.page.evaluate(SMALL_TEXT, MIN_TEXT_PX), [])
        self.assertEqual(self.page.evaluate(CONTRAST), [])
        self.assertNoScriptErrors()
        # A source's name leads to its own page and its check.
        dialog.get_by_role("link", name="release-plan.docx").click()
        self.page.locator("#source-check").wait_for()
        self.assertNoScriptErrors()


class TicketsTests(BrowserTestCase):
    """Knowledge → Tickets with tickets on it: filters are a form, and it reads."""

    def setUp(self):
        super().setUp()
        import hashlib

        from platform_core.models import Connector, KnowledgeEntry

        from .test_ticket_quality import READY

        Connector.objects.create(
            application=self.app, kind="jira", name="Platform board",
            config={"base_url": "https://team.atlassian.net", "auth": "cloud"},
        )
        for key, status in (("KAN-4", "To Do"), ("KAN-5", "Done")):
            content = READY.replace("KAN-4", key).replace("Status: To Do", f"Status: {status}")
            KnowledgeEntry.objects.create(
                application=self.app, author=self.owner, title=f"{key} - Consent export",
                content=content, source=f"https://team.atlassian.net/browse/{key}",
                digest=hashlib.sha256(content.encode()).hexdigest(),
            )

    def test_a_status_filter_narrows_the_list_and_the_page_reads(self):
        self.open("tickets", self.app.pk)
        self.assertEqual(self.page.locator(".tickets-table tbody tr").count(), 2)
        self.assertEqual(self.page.evaluate(SMALL_TEXT, MIN_TEXT_PX), [])
        self.assertEqual(self.page.evaluate(CONTRAST), [])
        self.assertEqual(self.page.evaluate(ACCESSIBILITY), [])
        self.page.get_by_label("Status").select_option("Done")
        self.page.get_by_role("button", name="Show").click()
        self.page.get_by_role("link", name="Clear filters").wait_for()
        self.assertIn("status=Done", self.page.url)
        rows = self.page.locator(".tickets-table tbody tr")
        self.assertEqual(rows.count(), 1)
        self.assertIn("KAN-5", rows.first.inner_text())
        self.assertNoScriptErrors()

    def test_a_heading_sorts_the_table_and_a_second_click_turns_it_round(self):
        self.open("tickets", self.app.pk)
        self.page.get_by_role("link", name="Key", exact=True).click()
        self.page.locator("th[aria-sort='ascending'] .sort-link").wait_for()
        keys = self.page.locator(".tickets-table td.ticket-key strong").all_inner_texts()
        self.assertEqual(keys, ["KAN-4", "KAN-5"])
        self.page.get_by_role("link", name="Key", exact=True).click()
        self.page.locator("th[aria-sort='descending'] .sort-link").wait_for()
        keys = self.page.locator(".tickets-table td.ticket-key strong").all_inner_texts()
        self.assertEqual(keys, ["KAN-5", "KAN-4"])
        self.assertEqual(self.page.evaluate(CONTRAST), [])
        self.assertNoScriptErrors()


class OnboardingTests(BrowserTestCase):
    def test_the_connector_question_opens_as_a_dialog_and_saves(self):
        """modal.js lifts the form into a <dialog>; saving lands back on the list."""
        self.open("onboarding", self.app.pk)
        self.page.locator(
            f'a[href="{reverse("onboarding-connectors", args=[self.app.pk])}"]'
        ).first.click()
        dialog = self.page.locator("dialog[open]")
        dialog.get_by_text("Which systems does this application import from?").wait_for()
        dialog.locator('input[name="connector_github"]').uncheck()
        dialog.locator('input[name="connector_jira"]').check()
        dialog.get_by_role("button", name="Save").click()
        self.page.get_by_text("Using Jira").first.wait_for()
        rows = dict(
            ApplicationFeature.objects.filter(
                application=self.app, key__startswith="connector_"
            ).values_list("key", "enabled")
        )
        self.assertEqual(
            rows,
            {
                "connector_github": False,
                "connector_jira": True,
                "connector_servicenow": True,
                # Every kind starts ticked; only GitHub was unticked.
                "connector_awx": True,
                "connector_rundeck": True,
                "connector_azure_automation": True,
                "connector_automation_list": True,
            },
        )
        self.assertNoScriptErrors()

    def test_choosing_operations_hides_the_approval_box_without_script(self):
        """Hidden by CSS :has() alone - and the server still records the grant."""
        self.open("application-create", self.app.organization_id)
        approval = self.page.locator(".engineering-only")
        self.page.locator('input[name="purpose"][value="engineering"]').check()
        self.assertTrue(approval.is_visible())
        self.page.locator('input[name="purpose"][value="operations"]').check()
        self.assertFalse(approval.is_visible())
        self.page.locator('input[name="purpose"][value="both"]').check()
        self.assertTrue(approval.is_visible())
        self.assertNoScriptErrors()


class BrowseButtonTests(BrowserTestCase):
    """Browse beside a path or file field, opening the right kind of picker."""

    def setUp(self):
        import tempfile
        from pathlib import Path

        super().setUp()
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        (self.root / "service" / "app").mkdir(parents=True)
        (self.root / "service" / "app" / "main.py").write_text("x = 1\n", encoding="utf-8")
        roots = override_settings(CODE_GRAPH_LOCAL_ROOTS=[str(self.root)])
        roots.enable()
        self.addCleanup(roots.disable)

    def test_a_server_folder_is_chosen_by_browsing_inside_the_popup(self):
        from platform_core.models import CodeRepository

        self.open("code-repositories", self.app.pk)
        self.page.locator(
            f'a[data-modal][href="{reverse("code-graph-add", args=[self.app.pk])}"]'
        ).first.click()
        dialog = self.page.locator("dialog[open]")
        dialog.get_by_role("link", name="Browse").click()
        dialog.get_by_role("heading", name="Choose a folder").wait_for()
        dialog.get_by_role("link", name="service").click()
        dialog.get_by_role("link", name="app").wait_for()
        dialog.get_by_role("button", name="Index this folder").click()
        # Accepted, so the popup follows the redirect to Code Repos and the new
        # repository is a row there.
        self.page.locator("td strong", has_text="service").first.wait_for()
        repository = CodeRepository.objects.get()
        self.assertEqual((repository.provider, repository.name), ("local", "service"))
        self.assertIn(reverse("code-repositories", args=[self.app.pk]), self.page.url)
        self.assertNoScriptErrors()

    def test_a_refused_repository_stays_in_the_popup_with_its_error(self):
        from platform_core.models import CodeRepository

        self.open("code-repositories", self.app.pk)
        self.page.locator(
            f'a[data-modal][href="{reverse("code-graph-add", args=[self.app.pk])}"]'
        ).first.click()
        dialog = self.page.locator("dialog[open]")
        dialog.locator("input[name='repository']").fill("not a name")
        dialog.get_by_role("button", name="Index repository").click()
        dialog.locator(".errorlist").wait_for()
        self.assertFalse(CodeRepository.objects.exists())
        self.assertNoScriptErrors()

    def test_knowledge_file_fields_have_browse_on_the_right(self):
        self.open("source-add", self.app.pk)
        field = self.page.locator("#id_file")
        browse = self.page.locator('label[for="id_file"].button')
        self.assertGreater(browse.bounding_box()["x"], field.bounding_box()["x"])
        with self.page.expect_file_chooser() as chooser:
            browse.click()
        self.assertTrue(chooser.value.is_multiple())
        self.assertNoScriptErrors()


class BeforeAfterTests(BrowserTestCase):
    """A run's Refresh stage fills in its before-and-after once the re-index lands."""

    def setUp(self):
        import tempfile
        from pathlib import Path

        from platform_core.code_factory_build import refresh_after
        from platform_core.code_factory_local import apply_local
        from platform_core.code_graph_ingest import index_repository, register_local
        from platform_core.models import ApplicationGrant, ChangePlan, FactoryRun, ProposedChange

        super().setUp()
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name).resolve()
        (root / "service" / "app").mkdir(parents=True)
        (root / "service" / "app" / "util.py").write_text("X = 1\n", encoding="utf-8")
        settings_override = override_settings(
            CODE_GRAPH_LOCAL_ROOTS=[str(root)], CODE_FACTORY_LOCAL_WRITE=True
        )
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        ApplicationGrant.objects.filter(application=self.app, user=self.owner).update(
            can_approve=True
        )
        self.repository = register_local(self.owner, self.app.pk, str(root / "service"))
        index_repository(self.repository)
        plan = ChangePlan.objects.create(
            application=self.app, author=self.owner, title="Fix", proposal="p",
            validation="v", digest="d", status="approved",
        )
        self.run = FactoryRun.objects.create(
            application=self.app, requested_by=self.owner, plan=plan,
            ticket_external_id="CARE-1", proposed_repository="service",
            code_snapshot=self.repository.snapshots.get(), status="prepared",
        )
        ProposedChange.objects.create(run=self.run, path="app/util.py", content="X = 2\n")
        apply_local(self.owner, self.app.pk, self.run.pk)
        refresh_after(self.owner, self.app.pk, self.run.pk, ["code"])

    def test_the_comparison_appears_in_place_when_the_snapshot_is_ready(self):
        from platform_core.code_graph_ingest import index_repository

        self.open("run-detail", self.app.pk, self.run.pk)
        self.page.locator('[data-live="stage-7"] [data-live-pending]').wait_for()
        self.mark_page()
        self.repository.refresh_from_db()
        index_repository(self.repository)
        stage = self.page.locator('[data-live="stage-7"]:not(:has([data-live-pending]))')
        stage.wait_for()
        self.assertSamePage()
        text = stage.inner_text()
        self.assertIn("snapshot v2", text)
        self.assertIn("app/util.py", text)
        self.assertNoScriptErrors()


class AISettingsTests(BrowserTestCase):
    """A task's model is changed in a popup, and its switch posts like a form."""

    def setUp(self):
        from decimal import Decimal

        from platform_core.models import AIConfiguration

        super().setUp()
        self.config = AIConfiguration.objects.create(
            application=self.app,
            purpose="chat",
            provider="claude",
            model="claude-haiku-4-5-20251001",
            input_rate=Decimal("1"),
            output_rate=Decimal("5"),
            configured_by=self.owner,
        )

    def test_a_tasks_model_is_changed_in_a_popup(self):
        self.open("ai-settings", self.app.pk)
        self.page.locator("#task-chat a.ai-task-model[data-modal]").click()
        dialog = self.page.locator("dialog[open]")
        choice = dialog.locator("select[name='chat-model_choice']")
        choice.wait_for()
        # The custom fields show only for Custom, inside the popup too.
        custom = dialog.locator("input[name='chat-model']")
        self.assertFalse(custom.is_visible())
        choice.select_option("custom")
        custom.wait_for(state="visible")
        choice.select_option("claude:claude-opus-5")
        custom.wait_for(state="hidden")
        dialog.get_by_role("button", name="Save").click()
        self.page.locator(
            "#task-chat a.ai-task-model[data-modal]", has_text="Claude Opus 5"
        ).wait_for()
        self.config.refresh_from_db()
        self.assertEqual(self.config.model, "claude-opus-5")
        self.assertNoScriptErrors()

    def test_the_switch_turns_a_task_off(self):
        self.open("ai-settings", self.app.pk)
        self.page.locator("#task-chat button[role=switch][aria-checked=true]").click()
        self.page.locator("#task-chat button[role=switch][aria-checked=false]").wait_for()
        self.config.refresh_from_db()
        self.assertFalse(self.config.enabled)
        self.assertNoScriptErrors()


class PlatformAdministrationTests(BrowserTestCase):
    """The platform administrator's screens, and the questions they ask in popups."""

    def setUp(self):
        super().setUp()
        self.sign_in(self.admin)

    def test_every_administration_screen_loads_without_script_or_csp_errors(self):
        organization = self.app.product.portfolio.organization
        for name, args in (
            ("platform-console", ()),
            ("users", ()),
            ("person", (self.owner.pk,)),
            ("person-offboard", (self.owner.pk,)),
            ("platform-organizations", ()),
            ("platform-security", ()),
            ("platform-operations", ()),
            ("platform-settings", ()),
            ("organization-structure", (organization.pk,)),
            ("audit", ()),
            ("my-access", ()),
        ):
            with self.subTest(screen=name):
                self.script_errors.clear()
                self.open(name, *args)
                self.page.wait_for_load_state("networkidle")
                self.assertNoScriptErrors()

    def test_disabling_an_organization_asks_in_a_popup_and_cancel_changes_nothing(self):
        organization = self.app.product.portfolio.organization
        self.open("platform-organizations")
        self.page.locator(
            f"a[data-modal][href='{reverse('organization-status', args=[organization.pk])}']"
        ).click()
        # The dialog says "Loading" until the page arrives; its button means it has.
        self.page.wait_for_selector("dialog[open] button[value='disable']")
        self.assertIn("Disable Example?", self.page.locator("dialog[open] h1").inner_text())
        self.page.locator("dialog[open] [data-modal-close]").click()
        self.page.wait_for_selector("dialog[open]", state="detached")
        organization.refresh_from_db()
        self.assertTrue(organization.active)
        self.assertNoScriptErrors()

    def test_disabling_from_the_popup_disables(self):
        organization = self.app.product.portfolio.organization
        self.open("platform-organizations")
        self.page.locator(
            f"a[data-modal][href='{reverse('organization-status', args=[organization.pk])}']"
        ).click()
        self.page.locator("dialog[open] button[value='disable']").click()
        self.page.wait_for_selector("form button[value='enable']")
        organization.refresh_from_db()
        self.assertFalse(organization.active)
        self.assertNoScriptErrors()


class FailedGenerationTests(BrowserTestCase):
    """A failed first run says why where the person is looking.

    Centred in a pane stretched to a long source list, the reason and its Retry
    button were drawn below the fold, and the page read as a blank white box.
    """

    def test_the_reason_and_retry_are_on_screen_beside_a_long_source_list(self):
        from platform_core.models import Document, KnowledgeGraph

        add_knowledge(self.owner, self.app.pk, "Runbook", "Step one restarts the queue.")
        # Twelve failed files, each with its reason: the rail the walkthrough had.
        for number in range(12):
            Document.objects.create(
                application=self.app,
                uploaded_by=self.owner,
                name=f"08-quality-samples/scanned-page-{number}.png",
                size=100,
                sha256=f"{number:064d}",
                status="failed",
                conversion_error="This file is an image, and images need OCR, which is not "
                "on in this deployment. An administrator can install Tesseract and set "
                "ocr = true in the deployment's configuration; then Retry reads it.",
            )
        KnowledgeGraph.objects.update_or_create(
            application=self.app,
            defaults={
                "status": "failed",
                "stage": "Generation failed",
                "failure_reason": "This application has no Claude credential, so the model "
                "cannot be reached. An owner can set one on Credentials.",
            },
        )
        self.page.set_viewport_size({"width": 1440, "height": 900})
        self.open("graph", self.app.pk)
        reason = self.page.locator(".kb-empty .failure-reason")
        reason.wait_for()
        box = reason.bounding_box()
        self.assertLess(box["y"] + box["height"], 900, "the reason is below the fold")
        retry = self.page.get_by_role("button", name="Retry failed / interrupted generation")
        self.assertLess(retry.bounding_box()["y"], 900, "Retry is below the fold")
        self.assertNoScriptErrors()


class PhoneHeaderTests(BrowserTestCase):
    """On a phone the page's own work starts on the first screen.

    The application bar, the setup strip and the tabs wrapped to two and three
    rows each, and Documents' tabs started 543px down a 664px screen.
    """

    def test_the_bar_and_tabs_are_one_row_each_and_the_tabs_are_in_view(self):
        self.page.set_viewport_size({"width": 390, "height": 664})
        self.open("documents", self.app.pk)
        found = self.page.evaluate(
            """() => {
              const box = (selector) => document.querySelector(selector).getBoundingClientRect();
              return {
                menu: box('.application-bar .application-menu').height,
                tabs: box('.knowledge-tabs').height,
                tabsTop: box('.knowledge-tabs').top,
                focus: getComputedStyle(document.querySelector('#focus-toggle')).display,
                pageScrolls: document.documentElement.scrollWidth > window.innerWidth,
              };
            }"""
        )
        self.assertLess(found["menu"], 60, found)
        self.assertLess(found["tabs"], 60, found)
        self.assertLess(found["tabsTop"], 400, found)
        self.assertEqual(found["focus"], "none", found)
        self.assertFalse(found["pageScrolls"], found)
        self.assertNoScriptErrors()


class AgentBadgeTests(BrowserTestCase):
    """The agent badge opens what that agent does as a popup, from the screen it runs on."""

    def test_an_ai_settings_task_name_stands_clear_of_its_badge(self):
        """"Chat conversation" ran straight into its Agent badge, with no gap."""
        self.open("ai-settings", self.app.pk)
        gap = self.page.locator("#task-chat .ai-task-name").evaluate(
            """(name) => name.querySelector('.agent-badge').getBoundingClientRect().left
                 - name.querySelector('strong').getBoundingClientRect().right"""
        )
        self.assertGreaterEqual(gap, 6)
        self.assertNoScriptErrors()

    def test_the_agents_table_takes_the_page_width(self):
        """It sat in half the screen: the guide's 720px reading width held a table."""
        self.page.set_viewport_size({"width": 1440, "height": 900})
        self.open("agents", self.app.pk)
        found = self.page.locator(".agents-page").evaluate(
            """(page) => ({
                 table: page.querySelector('.agents-table').getBoundingClientRect().width,
                 room: page.parentElement.getBoundingClientRect().width,
                 lead: page.querySelector('.guide-lead').getBoundingClientRect().width,
               })"""
        )
        self.assertGreater(found["table"], found["room"] * 0.95, found)
        # The lead is prose, still kept to a reading line.
        self.assertLess(found["lead"], found["table"], found)
        self.assertNoScriptErrors()

    def test_code_factorys_one_badge_opens_both_of_its_agents(self):
        """It drew two identical "Agent · On" chips; one now opens the two agents."""
        self.open("plans", self.app.pk)
        badges = self.page.locator("h1 a.agent-badge[data-modal]")
        self.assertEqual(badges.count(), 1)
        badges.click()
        dialog = self.page.locator("dialog[open]")
        dialog.get_by_role("link", name="Gap analysis").wait_for()
        dialog.get_by_role("link", name="Code Factory").first.wait_for()
        self.assertEqual(dialog.locator("a.agents-table-name").count(), 2)
        # The two agents alone, without the Settings menu the index page carries.
        self.assertEqual(dialog.locator(".settings-sidebar").count(), 0)
        dialog.locator("[data-modal-close]").click()
        dialog.wait_for(state="detached")
        self.assertNoScriptErrors()

    def test_the_chat_badge_opens_the_agent_in_a_popup(self):
        self.open("chat", self.app.pk)
        self.page.locator("a.agent-badge[data-modal]").click()
        dialog = self.page.locator("dialog[open]")
        dialog.get_by_role("heading", name="Chat agent").wait_for()
        dialog.locator("code", has_text="search_knowledge").first.wait_for()
        dialog.locator("[data-modal-close]").click()
        dialog.wait_for(state="detached")
        self.assertNoScriptErrors()

    def test_an_agent_named_in_the_agents_list_opens_in_a_popup(self):
        self.open("agents", self.app.pk)
        self.page.locator("table.agents-table").wait_for()
        self.page.locator("a.agents-table-name", has_text="Gap analysis agent").click()
        dialog = self.page.locator("dialog[open]")
        dialog.get_by_role("heading", name="Gap analysis agent").wait_for()
        dialog.locator("code", has_text="search_knowledge").first.wait_for()
        dialog.locator("[data-modal-close]").click()
        dialog.wait_for(state="detached")
        self.assertNoScriptErrors()


    def test_a_measured_agents_popup_draws_its_comparison(self):
        from datetime import UTC, datetime

        from platform_core import agent_measurements

        totals = {"tickets": 4, "answered": 4, "needs_seen": 50.0, "cost": "0.1",
                  "turns": 4, "tool_calls": 0, "seconds": 10.0}
        agent_measurements.record(self.app, "factory_pack", {
            "generated_at": datetime(2026, 11, 1, tzinfo=UTC).isoformat(),
            "model": "claude-sonnet-5",
            # The tools way called tools: one that called none compared nothing.
            "metrics": {"one_shot": {**totals, "fixed": 1, "checks_met": 50.0},
                        "tools": {**totals, "fixed": 2, "checks_met": 60.0,
                                  "tool_calls": 6}},
        })
        self.open("agents", self.app.pk)
        self.page.locator('a.agents-table-name[data-modal][href*="/code-factory/"]').click()
        dialog = self.page.locator("dialog[open]")
        dialog.get_by_role("heading", name="Code Factory agent").wait_for()
        dialog.locator("svg rect.measure-bar.measure-agent").first.wait_for()
        dialog.get_by_text("Clears the bar.").wait_for()
        dialog.locator("[data-modal-close]").click()
        dialog.wait_for(state="detached")
        self.assertNoScriptErrors()
