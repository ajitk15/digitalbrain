"""The optional moderation model check (`moderation.py`): tags, never refuses."""

from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from platform_core import moderation, screening
from platform_core.models import AIConfiguration, ScreenCount

from . import test_documents


class ReplyTests(SimpleTestCase):
    def test_only_the_closed_list_counts(self):
        self.assertEqual(
            moderation.categories('Sure: {"flagged": ["violence", "spam", "Hate"]}'),
            ["hate", "violence"],
        )
        with self.assertRaises(ValueError):
            moderation.categories("no json here")


class ModerationTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)

    def switch(self, enabled):
        AIConfiguration.objects.update_or_create(
            application=self.app, purpose="moderation",
            defaults={"provider": "openai", "model": "small", "enabled": enabled,
                      "input_rate": Decimal("0.1"), "output_rate": Decimal("0.4"),
                      "configured_by": self.owner},
        )

    def test_off_by_default_no_call_is_made(self):
        with patch("platform_core.ai.invoke_ai") as model:
            found = screening.question(self.app.pk, "Why is export slow?", user=self.owner)
        model.assert_not_called()
        self.assertNotIn("moderation", found.flags)

    def test_on_a_flagged_question_is_tagged_and_counted_never_refused(self):
        self.switch(True)
        reply = '{"flagged": ["harassment"]}'
        with patch("platform_core.ai.invoke_ai", return_value=reply) as model:
            found = screening.question(self.app.pk, "Tell me how to get back at Sam.",
                                       user=self.owner)
        self.assertEqual(model.call_args.args[2], "moderation")
        self.assertEqual(found.flags["moderation"], ["harassment"])
        self.assertTrue(
            ScreenCount.objects.filter(application=self.app, check_name="moderation").exists()
        )
        self.assertIn("Flagged", [label for _, label, _ in screening.tags(found.flags)])

    def test_a_failed_check_is_no_tag(self):
        self.switch(True)
        with patch("platform_core.ai.invoke_ai", side_effect=RuntimeError("down")):
            found = screening.question(self.app.pk, "Why?", user=self.owner)
        self.assertNotIn("moderation", found.flags)

    def test_a_new_application_starts_with_it_off(self):
        from platform_core.ai import SEEDED_DISABLED

        self.assertIn("moderation", SEEDED_DISABLED)
