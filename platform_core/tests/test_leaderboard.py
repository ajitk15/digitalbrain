"""Feedback and the leaderboard: Helpful marks and per-model numbers."""

from decimal import Decimal

from django.test import TestCase, override_settings
from django.urls import reverse

from platform_core.leaderboard import rows
from platform_core.models import (
    AIUsage,
    AuditEvent,
    ChatConversation,
    ChatMessage,
    LearningCandidate,
)

from . import test_documents


@override_settings(
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
)
class LeaderboardTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        self.conversation = ChatConversation.objects.create(
            application=self.app, user=self.owner, title="Q", mode="ai"
        )
        self.sequence = 0

    def answer(self, model, rating=""):
        ask = ChatMessage.objects.create(
            application=self.app, user=self.owner, conversation=self.conversation, role="user",
            body="What is the refund window?", sequence=self.sequence,
        )
        reply = ChatMessage.objects.create(
            application=self.app, user=self.owner, conversation=self.conversation,
            role="assistant", body="Thirty days.", provider="openai", model=model,
            sequence=self.sequence + 1, rating=rating,
        )
        self.sequence += 2
        return ask, reply

    def test_helpful_is_a_plain_post_that_toggles_and_is_audited(self):
        _, reply = self.answer("gpt-a")
        url = reverse("chat-helpful", args=[self.app.pk, reply.pk])
        self.assertEqual(self.client.post(url).status_code, 302)
        reply.refresh_from_db()
        self.assertEqual(reply.rating, "helpful")
        chat = reverse("chat", args=[self.app.pk])
        page = self.client.get(f"{chat}?conversation={self.conversation.pk}")
        self.assertContains(page, "Marked helpful")
        self.client.post(url)
        reply.refresh_from_db()
        self.assertEqual(reply.rating, "")
        self.assertEqual(AuditEvent.objects.filter(action="chat.answer_rated").count(), 2)

    def test_only_the_asker_may_mark_an_answer(self):
        _, reply = self.answer("gpt-a")
        self.client.force_login(self.viewer, backend="django.contrib.auth.backends.ModelBackend")
        response = self.client.post(reverse("chat-helpful", args=[self.app.pk, reply.pk]))
        self.assertEqual(response.status_code, 404)

    def test_models_are_ranked_by_what_people_said_and_what_an_answer_cost(self):
        self.answer("gpt-a", "helpful")
        self.answer("gpt-a", "helpful")
        _, wrong = self.answer("gpt-b")
        self.answer("gpt-b", "helpful")
        LearningCandidate.objects.create(
            application=self.app, kind="wrong", title="Marked wrong", message=wrong,
            signal_at=wrong.created_at,
        )
        AIUsage.objects.create(
            application=self.app, actor=self.owner, provider="openai", model="gpt-a",
            request_id="r1", input_tokens=10, output_tokens=10, amount=Decimal("0.02"),
            purpose="chat",
        )
        found = rows(self.app)
        self.assertEqual([row["model"] for row in found], ["gpt-a", "gpt-b"])
        self.assertEqual(found[0]["helpful_share"], 100.0)
        self.assertEqual(found[0]["cost_per_answer"], Decimal("0.01"))
        self.assertEqual(found[1]["wrong"], 1)
        page = self.client.get(reverse("ai-settings", args=[self.app.pk]))
        self.assertContains(page, "Models compared")
        self.assertNotContains(page, "refund window")
