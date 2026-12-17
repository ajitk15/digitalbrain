"""A question typed on an application's home reaches Chat's composer unsent, and
nowhere else.

The home's box was a GET form, so the words somebody had not yet decided to send
were in the address Chat opened at: in the browser's history, in a copied link and
in any log that keeps addresses (E26). It is a POST to `chat-draft` now, which
draws Chat with the words in the composer and keeps nothing.
"""

import json
from unittest.mock import patch
from urllib.parse import parse_qs, quote, quote_plus

from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from platform_core.models import (
    AIConfiguration,
    AIUsage,
    ApplicationFeature,
    ApplicationGrant,
    AuditEvent,
    ChatConversation,
    ChatMessage,
    UsageCount,
    User,
)

from . import test_browser, test_documents

MARKER = "Synthetic unsent question 1107"
#: Every kind of character that has broken an address, a template or a form field.
AWKWARD = "Who's Åsa & दीन <b>\"x\"</b> 100% + ?q=#frag 𝟘🙂"


def spellings(text):
    """The ways a browser or a server writes `text` in an address or a log."""
    return {text, quote(text), quote_plus(text), json.dumps(text)[1:-1]}


class DraftTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        self.url = reverse("chat-draft", args=[self.app.pk])
        self.chat = reverse("chat", args=[self.app.pk])

    def sign_in(self, user, client=None):
        (client or self.client).force_login(
            user, backend="django.contrib.auth.backends.ModelBackend")

    def draft(self, text, **more):
        return self.client.post(self.url, {"draft": text, **more})

    def written(self):
        return {model.__name__: model.objects.count() for model in
                (ChatConversation, ChatMessage, UsageCount, AIUsage, AuditEvent)}

    def test_the_home_box_posts_and_says_where_the_words_go(self):
        """Opening Chat sends the words to this server; only Send there asks for an answer."""
        for user in (self.owner, self.viewer):
            self.sign_in(user)
            page = self.client.get(reverse("application", args=[self.app.pk])).content.decode()
            box = page.split('class="ask-box"')[1].split("</form>")[0]
            self.assertIn('method="post"', box)
            self.assertIn(f'action="{self.url}"', box)
            self.assertIn("csrfmiddlewaretoken", box)
            self.assertIn("Open in Chat", box)
            note = box.split('id="home-question-note">')[1].split("</small>")[0]
            self.assertIn("sends your draft to Digital Brain", note)
            self.assertIn("Press Send there for an answer", note)
            self.assertNotIn("Nothing is sent", note)
            self.assertIn('aria-describedby="home-question-note"', box)
            self.assertNotIn('name="q"', box)

    def test_the_composer_holds_the_words_and_nothing_is_written(self):
        for user in (self.owner, self.viewer):
            self.sign_in(user)
            before = self.written()
            with (
                patch("platform_core.ai.invoke_ai", side_effect=AssertionError("a model")),
                patch("platform_core.ai.chat_configuration", side_effect=AssertionError("a model")),
                CaptureQueriesContext(connection) as asked,
            ):
                page = self.draft(MARKER)
            self.assertEqual(page.status_code, 200)
            self.assertContains(page, f"{MARKER}</textarea>")
            self.assertEqual(page.content.decode().count(MARKER), 1, "only in the composer")
            self.assertEqual(page["Cache-Control"], "no-store")
            self.assertEqual(self.written(), before)
            for row in asked:
                self.assertNotIn(MARKER, row["sql"])
                self.assertFalse(row["sql"].startswith(("INSERT", "UPDATE", "DELETE")), row["sql"])
            self.assertNotIn(MARKER, json.dumps(dict(self.client.session.items()), default=str))

    def test_send_is_the_chat_screens_own_and_every_link_leaves_the_draft_address(self):
        """Posted to this address, Send would only draw the draft again."""
        ChatConversation.objects.create(application=self.app, user=self.owner, title="Earlier")
        page = self.draft(MARKER).content.decode()
        for part in page.split("<form")[1:]:
            tag = part.split(">")[0]
            if "chat-composer" in tag or "clear-conversations" in tag:
                self.assertIn(f'action="{self.chat}"', tag)
        workspace = page.split('class="chat-workspace"')[1]
        self.assertNotIn('href="?', workspace)
        self.assertIn(f'href="{self.chat}?conversation=', workspace)

    def test_nothing_posted_here_is_a_send_or_a_clear(self):
        kept = ChatConversation.objects.create(
            application=self.app, user=self.owner, title="Earlier")
        before = self.written()
        for more in ({"question": MARKER, "mode": "search"}, {"action": "clear"},
                     {"conversation": str(kept.pk), "question": MARKER}):
            page = self.client.post(self.url, {"draft": "", **more},
                                    headers={"X-Digital-Brain-Stream": "1"})
            self.assertEqual(page.status_code, 200)
            self.assertNotContains(page, MARKER)
        self.assertEqual(self.written(), before)

    def test_length_and_alphabet(self):
        for text in ("x" * 500, "दी" * 250, AWKWARD):
            page = self.draft(text)
            self.assertEqual(page.context["form"].initial["question"], text)
        self.assertNotContains(page, "<b>")
        # The box stops at 500; a longer one was not typed there.
        self.assertEqual(len(self.draft("y" * 501).context["form"].initial["question"]), 500)
        self.assertEqual(self.draft("   ").context["form"].initial["question"], "")

    def test_the_address_opened_by_itself_is_a_new_chat(self):
        for query in ("", f"?q={quote(MARKER)}", f"?draft={quote(MARKER)}"):
            self.assertRedirects(self.client.get(self.url + query), f"{self.chat}?new=1")

    def test_access_is_asked_again_when_the_draft_arrives(self):
        self.sign_in(self.viewer)
        self.assertEqual(self.draft(MARKER).status_code, 200)
        ApplicationGrant.objects.filter(user=self.viewer).delete()
        refused = self.draft(MARKER)
        self.assertEqual(refused.status_code, 404)
        self.assertNotIn(MARKER, refused.content.decode())
        self.sign_in(User.objects.create_user("outsider"))
        self.assertEqual(self.draft(MARKER).status_code, 404)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_chat_switched_off_refuses_the_draft(self):
        ApplicationFeature.objects.update_or_create(
            application=self.app, key="chat", defaults={"enabled": False})
        refused = self.draft(MARKER)
        self.assertEqual(refused.status_code, 403)
        self.assertNotIn(MARKER, refused.content.decode())

    def test_signed_out_the_words_do_not_reach_the_sign_in_address(self):
        self.client.logout()
        sent = self.draft(MARKER)
        self.assertEqual(sent.status_code, 302)
        for spelling in spellings(MARKER):
            self.assertNotIn(spelling, sent["Location"])

    def test_a_post_without_the_token_is_refused_and_not_repeated(self):
        strict = Client(enforce_csrf_checks=True)
        self.sign_in(self.owner, strict)
        with self.assertLogs("django.security.csrf", "WARNING") as said:
            refused = strict.post(self.url, {"draft": MARKER})
        self.assertEqual(refused.status_code, 403)
        self.assertNotIn(MARKER, refused.content.decode())
        self.assertNotIn(MARKER, " ".join(said.output))

    def test_no_log_line_carries_the_words(self):
        with self.assertLogs("digitalbrain.requests", "DEBUG") as said:
            self.draft(MARKER)
        self.assertEqual([record.route for record in said.records], ["chat-draft"])
        self.assertNotIn(MARKER, " ".join(repr(record.__dict__) for record in said.records))

    def test_two_applications_and_two_people_never_share_one(self):
        ApplicationGrant.objects.create(application=self.other, user=self.owner, role="owner")
        self.draft(MARKER)
        there = self.client.post(reverse("chat-draft", args=[self.other.pk]), {"draft": "Second"})
        self.assertContains(there, "Second</textarea>")
        for address in (f"{self.chat}?new=1", reverse("chat", args=[self.other.pk]) + "?new=1"):
            self.assertNotContains(self.client.get(address), MARKER)
        self.sign_in(self.viewer)
        self.assertNotContains(self.client.get(f"{self.chat}?new=1"), MARKER)

    def test_chat_takes_only_its_own_suggestions_from_its_address(self):
        page = self.client.get(self.chat, {"new": "1"})
        for starter in page.context["starters"]:
            self.assertContains(
                self.client.get(self.chat, {"new": "1", "q": starter}), f"{starter}</textarea>",
                html=False)
        self.assertNotContains(self.client.get(self.chat, {"new": "1", "q": MARKER}), MARKER)


class DraftBrowserTests(test_browser.ChatCase):
    """The same box as a browser runs it: what is asked for, kept and sent."""

    def setUp(self):
        super().setUp()
        started = []
        for item in self.provider():
            started.append(item.start())
            self.addCleanup(item.stop)
        self.model = started[1]  # What streams an answer: one call is one paid answer.
        self.asked_for = []
        self.context.on("request", lambda request: self.asked_for.append(
            (request.method, request.url, request.headers.get("referer", ""))))

    def open_draft(self, text, page=None):
        page = page or self.page
        page.goto(f"{self.live_server_url}{reverse('application', args=[self.app.pk])}")
        page.locator("#home-question").fill(text)
        with page.expect_navigation() as opened:
            page.locator(".ask-box button").click()
        page.locator("#id_question").wait_for()
        # As the browser sent it: one POST, the words in its body exactly, kept by nobody.
        sent = opened.value.request
        self.assertEqual(sent.method, "POST")
        self.assertEqual(parse_qs(sent.post_data)["draft"], [text])
        self.assertEqual(opened.value.headers["cache-control"], "no-store")
        return page

    def assertNowhereButTheComposer(self, text, page=None):
        page = page or self.page
        addresses = [part for _, url, referer in self.asked_for for part in (url, referer)]
        addresses.append(page.url)
        for spelling in spellings(text):
            for address in addresses:
                self.assertNotIn(spelling, address, "the words are in an address")
        # How a screen was left (a folded list, a chosen view) is kept; words are not.
        self.assertNotIn(json.dumps(text)[1:-1], page.evaluate(
            "JSON.stringify([{...localStorage}, {...sessionStorage}, history.state])"))
        self.assertNotIn(text, json.dumps(self.context.cookies()))

    def test_a_draft_reaches_the_composer_and_no_address(self):
        for user in (self.owner, self.viewer):
            for text in (MARKER, AWKWARD, "z" * 500):
                with self.subTest(role=user.username, text=text[:20]):
                    self.sign_in(user)
                    self.open_draft(text)
                    self.assertEqual(self.page.locator("#id_question").input_value(), text)
                    self.assertNowhereButTheComposer(text)
        self.assertEqual((ChatMessage.objects.count(), self.model.call_count), (0, 0))
        self.assertNoScriptErrors()

    def test_send_asks_once_and_a_refresh_does_not_bring_it_back(self):
        self.open_draft(MARKER)
        self.page.locator("#chat-send").click()
        self.page.locator('.chat-assistant[data-status="complete"]').wait_for()
        self.assertEqual(
            list(ChatMessage.objects.filter(role="user").values_list("body", flat=True)),
            [MARKER])
        self.assertEqual(self.model.call_count, 1)
        self.assertNowhereButTheComposer(MARKER)
        self.page.reload()
        self.page.wait_for_load_state("networkidle")
        self.assertEqual(ChatMessage.objects.filter(role="user").count(), 1)
        self.assertNotIn(MARKER, self.page.locator("#id_question").input_value())
        self.assertNoScriptErrors()

    def test_refresh_back_and_forward_send_nothing(self):
        self.open_draft(MARKER)
        self.page.reload()
        self.page.locator("#id_question").wait_for()
        self.assertEqual(self.page.locator("#id_question").input_value(), "")
        self.page.go_back()
        self.page.locator("#home-question").wait_for()
        self.page.go_forward()
        self.page.locator("#id_question").wait_for()
        self.assertNowhereButTheComposer(MARKER)
        self.assertEqual((ChatMessage.objects.count(), self.model.call_count), (0, 0))
        self.assertNoScriptErrors()

    def test_the_composer_says_a_refresh_clears_the_draft(self):
        note, box = self.page.locator("#draft-note"), self.page.locator("#id_question")
        self.open_draft(MARKER)
        self.assertTrue(note.is_visible())
        self.assertIn("refreshing this page clears your draft", note.inner_text())
        self.assertEqual(box.get_attribute("aria-describedby"), "draft-note")
        self.page.locator("#chat-send").click()
        self.page.locator('.chat-assistant[data-status="complete"]').wait_for()
        self.assertFalse(note.is_visible())
        self.assertIsNone(box.get_attribute("aria-describedby"))
        # A chat opened by itself holds no draft, so it says nothing of one.
        self.page.goto(f"{self.live_server_url}{reverse('chat', args=[self.app.pk])}?new=1")
        box.wait_for()
        self.assertFalse(note.is_visible())
        self.assertNoScriptErrors()

    def test_two_tabs_keep_their_own(self):
        second = self.context.new_page()
        self.open_draft(MARKER)
        self.open_draft("The other tab's question", second)
        self.assertEqual(self.page.locator("#id_question").input_value(), MARKER)
        self.assertEqual(second.locator("#id_question").input_value(), "The other tab's question")
        second.locator("#chat-send").click()
        second.locator('.chat-assistant[data-status="complete"]').wait_for()
        self.assertEqual(self.page.locator("#id_question").input_value(), MARKER)
        self.assertEqual(
            list(ChatMessage.objects.filter(role="user").values_list("body", flat=True)),
            ["The other tab's question"])
        self.assertEqual(self.model.call_count, 1)

    def test_without_script(self):
        AIConfiguration.objects.all().delete()  # Source search: the synchronous answer.
        cookies = self.context.cookies()
        self.context = self.browser.new_context(java_script_enabled=False)
        self.addCleanup(self.context.close)
        self.context.add_cookies(cookies)
        self.context.on("request", lambda request: self.asked_for.append(
            (request.method, request.url, request.headers.get("referer", ""))))
        page = self.open_draft(MARKER, self.context.new_page())
        self.assertEqual(page.locator("#id_question").input_value(), MARKER)
        # A refresh here asks to post the words again, so nothing says it drops them.
        self.assertFalse(page.locator("#draft-note").is_visible())
        self.assertFalse(ChatMessage.objects.exists())
        with page.expect_navigation():
            page.locator("#chat-send").click()
        page.locator(".chat-user").wait_for()
        self.assertEqual(ChatMessage.objects.filter(role="user").count(), 1)
        for spelling in spellings(MARKER):
            for _, url, referer in self.asked_for:
                self.assertNotIn(spelling, url + referer)


class EdgeDraftTests(DraftBrowserTests):
    channel = "msedge"
