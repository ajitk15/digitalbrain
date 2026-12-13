"""Answer style and tone measures (`tone.py`)."""

from decimal import Decimal

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from platform_core import tone
from platform_core.models import AIConfiguration, AuditEvent, ChatConversation, ChatMessage

from . import test_documents


class MeasureTests(SimpleTestCase):
    def test_no_style_asks_nothing_new(self):
        self.assertEqual(tone.framed("", "Why?"), "Why?")
        self.assertIn("formally", tone.framed("formal", "Why?"))

    def test_figures_are_numbers_and_markers_are_not_prose(self):
        found = tone.measure("The window is thirty days [1]. It may change.")
        self.assertEqual(found["sentences"], 2)
        self.assertEqual(found["hedges"], 1)
        self.assertNotIn("fits", found)

    def test_each_style_says_why_an_answer_departs(self):
        self.assertEqual(tone.measure("It's fine!", "formal")["departs"],
                         ["contractions", "exclamation marks"])
        self.assertFalse(tone.measure("word " * 120 + ".", "brief")["fits"])
        self.assertTrue(tone.measure("Refunds take thirty days.", "plain")["fits"])
        self.assertIsNone(tone.measure("`code` [2]"))


@override_settings(
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
)
class StyleTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        AIConfiguration.objects.update_or_create(
            application=self.app, purpose="chat",
            defaults={"provider": "openai", "model": "gpt", "input_rate": Decimal("1"),
                      "output_rate": Decimal("1"), "configured_by": self.owner},
        )

    def test_an_owner_sets_the_style_and_answers_are_judged_against_it(self):
        from platform_core.chat_views import finish_answer, start_answer

        self.client.post(reverse("ai-settings", args=[self.app.pk]),
                         {"purpose": "style", "style": "formal"})
        self.assertEqual(tone.style_for(self.app.pk), "formal")
        self.assertTrue(AuditEvent.objects.filter(action="ai.style_set").exists())
        _, placeholder = start_answer(self.app, self.owner, None, "Why?", "ai")
        finish_answer(placeholder.pk, "complete", "It's thirty days!", [])
        measured = ChatMessage.objects.get(pk=placeholder.pk).tone
        self.assertFalse(measured["fits"])
        page = self.client.get(reverse("ai-settings", args=[self.app.pk]))
        self.assertContains(page, "Fit the chosen style")
        self.assertNotContains(page, "thirty days!")
        chat = self.client.get(reverse("agent", args=[self.app.pk, "chat"]))
        self.assertContains(chat, "How answers read")

    def test_an_unknown_style_is_refused(self):
        self.client.post(reverse("ai-settings", args=[self.app.pk]),
                         {"purpose": "style", "style": "shouty"})
        self.assertEqual(tone.style_for(self.app.pk), "")
        self.assertFalse(ChatConversation.objects.exists())
