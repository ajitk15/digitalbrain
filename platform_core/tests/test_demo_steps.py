"""A step of the demonstration is ticked by what happened, never by a page that was near it (U09).

On the release before, a first question that found nothing ticked "Ask what to bring",
and a note nobody had searched for ticked "Add a note and find it".
"""

import uuid

from django.test import TestCase, override_settings
from django.urls import reverse

from platform_core import personal, presenting
from platform_core.models import Application, ChatConversation, ChatMessage, User


@override_settings(PERSONAL_WORKSPACES=True)
class DemoStepTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("ada", password="x", is_platform_admin=True)
        self.client.force_login(self.user)
        self.client.post(reverse("sample-open"))
        self.app = Application.objects.get(personal_kind="sample")

    def steps(self):
        """{step: ticked} as the sample's home draws it now."""
        page = self.client.get(reverse("application", args=[self.sample.pk]))
        self.assertEqual(page.status_code, 200)
        self.drawn = page
        return {step["key"]: step["done"] for step in page.context["checklist"]}

    @property
    def sample(self):
        return Application.objects.get(personal_kind="sample")

    def ask(self, question, conversation=None):
        return self.client.post(
            reverse("chat", args=[self.sample.pk]),
            {"mode": "search", "question": question, "submission": str(uuid.uuid4()),
             **({"conversation": str(conversation.pk)} if conversation else {})},
        )

    def add(self, title="Call with Haru", text="Haru will carry a yellow umbrella."):
        return self.client.post(
            reverse("source-add", args=[self.sample.pk]),
            {"action": "note", "title": title, "text": text},
        )

    def test_an_unrelated_first_question_is_not_the_suggested_one(self):
        self.ask("Where do we meet, and at what time?")
        self.assertFalse(self.steps()["ask"])
        self.ask(personal.CHECK_QUESTION)
        self.assertTrue(self.steps()["ask"])

    def test_the_suggested_question_counts_only_once_it_is_answered(self):
        self.ask(personal.CHECK_QUESTION)
        answer = ChatMessage.objects.get(role="assistant")
        kept = answer.citations
        for status, citations in (("failed", []), ("streaming", []), ("complete", [])):
            ChatMessage.objects.filter(pk=answer.pk).update(status=status, citations=citations)
            self.assertFalse(self.steps()["ask"], status)
        ChatMessage.objects.filter(pk=answer.pk).update(status="complete", citations=kept)
        self.assertTrue(self.steps()["ask"])

    def test_saving_a_note_is_not_finding_it(self):
        self.add()
        self.assertFalse(self.steps()["add"])
        # Another question, answered from the notes that were here already.
        self.ask("Which studio has no photography of the pattern books?")
        cited = {c["title"] for c in ChatMessage.objects.get(role="assistant").citations}
        self.assertNotIn("Call with Haru", cited)
        self.assertFalse(self.steps()["add"])
        # And one that finds nothing at all.
        self.ask("zirconium")
        self.assertFalse(self.steps()["add"])
        self.ask("Who will carry a yellow umbrella?")
        self.assertTrue(self.steps()["add"])

    def test_a_saved_note_says_what_is_left_to_do(self):
        self.add()
        self.steps()
        step = next(s for s in self.drawn.context["checklist"] if s["key"] == "add")
        self.assertEqual(step["label"], "Ask about your note")
        self.assertIn("The note is saved.", step["about"])
        self.assertContains(self.drawn, "Ask about your note")

    def test_reading_a_source_is_checking_an_answer_only_from_the_answer(self):
        entry = personal.KnowledgeEntry.objects.get(
            application=self.sample, title__startswith="Packing"
        )
        read = reverse("source-read", args=[self.sample.pk, entry.pk])
        self.client.get(read)
        self.assertFalse(self.steps()["source"])
        self.ask(personal.CHECK_QUESTION)
        answer = ChatMessage.objects.get(role="assistant")
        cite = next(n for n, c in enumerate(answer.citations, 1) if c["id"] == str(entry.pk))
        self.client.get(f"{read}?from={answer.pk}&cite={cite}")
        self.assertTrue(self.steps()["source"])

    def test_a_map_that_is_not_drawn_is_not_seen(self):
        from platform_core.models import GraphRevision, KnowledgeGraph

        GraphRevision.objects.filter(application=self.sample).update(published_at=None)
        KnowledgeGraph.objects.filter(application=self.sample).update(
            status="building", fingerprint=""
        )
        GraphRevision.objects.filter(application=self.sample).delete()
        self.client.get(reverse("graph", args=[self.sample.pk]))
        self.assertFalse(self.steps()["map"])

    def test_resuming_is_not_restarting_and_is_the_first_question(self):
        self.ask(personal.CHECK_QUESTION)
        first = ChatConversation.objects.get()
        chat = reverse("chat", args=[self.sample.pk])
        self.client.get(reverse("graph", args=[self.sample.pk]))
        self.ask("Where do we meet, and at what time?")
        other = ChatConversation.objects.exclude(pk=first.pk).get()
        self.client.get(f"{chat}?conversation={other.pk}")
        self.assertFalse(self.steps()["resume"])
        self.client.get(f"{chat}?conversation={first.pk}")
        steps = self.steps()
        self.assertTrue(steps["resume"])
        self.assertFalse(steps["restart"])

    def test_a_cancelled_restart_changes_nothing_and_a_confirmed_one_starts_over(self):
        self.ask(personal.CHECK_QUESTION)
        before = self.steps()
        self.client.get(reverse("demo-restart"))  # the question, then Cancel
        self.assertEqual(self.steps(), before)
        for _ in range(2):
            self.client.post(reverse("demo-restart"))
            steps = self.steps()
            self.assertEqual([key for key, done in steps.items() if done], ["open"])

    def test_one_next_step_is_shown_and_it_is_the_first_undone(self):
        self.steps()
        self.assertContains(self.drawn, "demo-next", count=1)
        self.assertEqual(self.drawn.context["next_demo_step"]["key"], "ask")
        self.ask(personal.CHECK_QUESTION)
        self.steps()
        self.assertEqual(self.drawn.context["next_demo_step"]["key"], "source")

    def test_the_sample_is_said_to_start_with_three_notes_and_exit_is_explained(self):
        self.add()
        self.steps()
        self.assertContains(self.drawn, "starts with three short, made-up notes")
        self.assertContains(self.drawn, "Stop sharing your screen before Exit demo")

    def test_nothing_is_followed_outside_the_sample_and_no_words_are_kept(self):
        self.client.get(reverse("graph", args=[self.sample.pk]))
        self.ask(personal.CHECK_QUESTION)
        kept = str(dict(self.client.session.items()))
        self.assertNotIn("sketchbook", kept)
        self.assertNotIn("bring", kept)
        self.client.post(reverse("demo-exit"))
        own, _ = personal.create(self.user, personal.OWN)
        self.client.get(reverse("graph", args=[own.pk]))
        self.client.get(reverse("chat", args=[own.pk]))
        self.assertNotIn(presenting.SEEN, self.client.session)

    def test_an_interrupted_tour_goes_on_from_its_records(self):
        self.ask(personal.CHECK_QUESTION)
        self.client.post(reverse("demo-exit"))
        self.client.post(reverse("sample-open"))
        steps = self.steps()
        self.assertTrue(steps["ask"])
        self.assertFalse(steps["source"])
