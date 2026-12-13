"""Owner agent profiles (`profiles.py`): narrow chat's agent, never widen it."""

from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from platform_core import profiles
from platform_core.agent_runtime.registry import for_scope
from platform_core.agent_runtime.tools import ToolScope
from platform_core.models import AgentProfile, AuditEvent, ChatConversation

from . import test_documents


@override_settings(
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
)
class ProfileTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)

    def test_a_profile_only_narrows_chat_tools(self):
        profile = profiles.add(self.owner, self.app, "Searcher", "Be brief.", ["search_knowledge"])
        scope = ToolScope(user_id=self.owner.pk, app_id=self.app.pk, purpose="chat",
                          allowed=profiles.allowed(profile))
        self.assertEqual([spec.name for spec in for_scope(scope)], ["search_knowledge"])
        with self.assertRaises(ValidationError):
            profiles.add(self.owner, self.app, "Coder", "", ["read_file"])
        self.assertTrue(AuditEvent.objects.filter(action="agent_profile.added").exists())

    def test_instructions_frame_the_question_and_none_leaves_it(self):
        profile = profiles.add(self.owner, self.app, "Terse", "Answer in one line.", [])
        self.assertEqual(profiles.framed(None, "Why?"), "Why?")
        framed = profiles.framed(profile, "Why?")
        self.assertIn("Answer in one line.", framed)
        self.assertTrue(framed.endswith("Question: Why?"))

    def test_only_an_owner_manages_profiles_and_a_chosen_one_is_kept(self):
        url = reverse("ai-settings", args=[self.app.pk])
        self.client.post(url, {"purpose": "profile", "profile_name": "Ops",
                               "profile_instructions": "Prefer runbooks.",
                               "profile_tools": ["search_knowledge", "fetch_source"]})
        profile = AgentProfile.objects.get(application=self.app)
        page = self.client.get(reverse("chat", args=[self.app.pk]))
        self.assertContains(page, "Ops")
        self.client.force_login(self.viewer, backend="django.contrib.auth.backends.ModelBackend")
        refused = self.client.post(url, {"purpose": "profile_remove", "profile": str(profile.pk)})
        self.assertIn(refused.status_code, {403, 404})
        self.assertTrue(AgentProfile.objects.filter(pk=profile.pk).exists())

    def test_a_conversation_started_under_a_profile_keeps_it(self):
        from platform_core.chat_views import start_answer

        profile = profiles.add(self.owner, self.app, "Ops", "", ["search_knowledge"])
        conversation, _ = start_answer(self.app, self.owner, None, "Why?", "ai", profile=profile)
        self.assertEqual(ChatConversation.objects.get(pk=conversation.pk).profile, profile)

    def test_another_applications_profile_is_never_chosen(self):
        profile = profiles.add(self.owner, self.app, "Ops", "", [])
        self.assertIsNone(profiles.chosen(self.other, profile.pk))
