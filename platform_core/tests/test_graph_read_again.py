"""Reading every passage again with another model, so two models can be compared.

Extraction answers are cached by what was read, not by who read it - that is
what makes a rebuild free. The cost of that: a version generated with a second
model reused every answer the first model gave, called nothing, and was labelled
with the second model. A demonstration comparing Sonnet with Opus on Quality
would have compared Sonnet with itself.
"""

from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from platform_core import graph_ai
from platform_core.graphs import claim_generation, stop_generation
from platform_core.models import AuditEvent, DocumentAIResult, GraphRevision, KnowledgeGraph

from . import test_incremental

OPUS = "claude-opus-5-5"


class ReadAgainTests(TestCase):
    def setUp(self):
        test_incremental.AutoRefreshTests.setUp(self)
        # The first version, by the saved model, as the demonstration builds it.
        self.assertEqual(self.settle().call_count, 2)
        self.assertEqual(self.latest().model, "claude-sonnet-5")

    settle = test_incremental.AutoRefreshTests.settle
    latest = test_incremental.AutoRefreshTests.latest

    def answered_by(self):
        return sorted(
            result["model"]
            for result in DocumentAIResult.objects.filter(
                application=self.app, task=graph_ai.EXTRACTION_TASK
            ).values_list("result", flat=True)
        )

    def test_without_it_a_second_model_calls_nothing(self):
        """Why the option exists: the cache answers for whichever model is asked."""
        self.assertEqual(claim_generation(self.owner, self.app, "claude", OPUS), (True, ""))
        self.assertEqual(self.settle().call_count, 0)
        self.assertEqual(self.answered_by(), ["claude-sonnet-5", "claude-sonnet-5"])

    def test_the_model_reads_every_passage_again_and_its_answers_replace_the_old(self):
        claimed = claim_generation(self.owner, self.app, "claude", OPUS, read_again=True)
        self.assertEqual(claimed, (True, ""))
        graph = KnowledgeGraph.objects.get(application=self.app)
        self.assertEqual((graph.read_again_provider, graph.read_again_model), ("claude", OPUS))
        self.assertEqual(self.settle().call_count, 2)
        second = self.latest()
        self.assertEqual((second.number, second.model), (2, OPUS))
        self.assertEqual(second.quality["read_again"], {"model": OPUS, "passages": 2, "left": 0})
        self.assertEqual(second.quality["semantic_relationships"], 2)
        self.assertEqual(second.quality["reused_sources"], 0)
        self.assertTrue(
            any(f"Every passage was read again by {OPUS}" in w for w in second.quality["warnings"])
        )
        self.assertEqual(self.answered_by(), [OPUS, OPUS])
        # Done: the request is cleared, and the first model's version is untouched.
        graph.refresh_from_db()
        self.assertEqual((graph.read_again_provider, graph.read_again_model), ("", ""))
        self.assertEqual(GraphRevision.objects.get(application=self.app, number=1).model,
                         "claude-sonnet-5")
        self.assertTrue(
            AuditEvent.objects.filter(
                action="graph.generation_requested", details__read_again=True
            ).exists()
        )
        # Nothing changed since: a rebuild carries the new answers and pays nothing.
        self.assertEqual(self.settle().call_count, 0)

    def test_past_one_run_it_is_continued_with_its_own_model(self):
        """The continuation is an automatic run, which asks the saved model; a
        read-again must finish with the model it was asked for, or it would read
        the rest with the model it is being compared against."""
        claim_generation(self.owner, self.app, "claude", OPUS, read_again=True)
        with patch.object(graph_ai, "READ_AGAIN_CALLS", 1):
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(self.settle().call_count, 1)
            part = self.latest()
            self.assertEqual(part.quality["read_again"]["left"], 1)
            self.assertTrue(part.quality["capped"])
            # Part-way is never thinner: the passage not reached keeps its answer.
            self.assertEqual(part.quality["semantic_relationships"], 2)
            self.assertTrue(
                any(f"1 of 2 passages are read again by {OPUS}" in w
                    for w in part.quality["warnings"])
            )
            graph = KnowledgeGraph.objects.get(application=self.app)
            self.assertEqual((graph.status, graph.requested_model), ("queued", OPUS))
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(self.settle().call_count, 1)
        done = self.latest()
        self.assertEqual((done.model, done.quality["read_again"]["left"]), (OPUS, 0))
        self.assertEqual(self.answered_by(), [OPUS, OPUS])
        self.assertEqual(KnowledgeGraph.objects.get(application=self.app).read_again_model, "")

    def test_stop_ends_it(self):
        claim_generation(self.owner, self.app, "claude", OPUS, read_again=True)
        self.assertTrue(stop_generation(self.owner, self.app))
        graph = KnowledgeGraph.objects.get(application=self.app)
        self.assertEqual((graph.read_again_provider, graph.read_again_model), ("", ""))

    def test_the_generate_form_offers_it_and_says_who_answered_so_far(self):
        self.client.force_login(self.owner, backend="django.contrib.auth.backends.ModelBackend")
        page = self.client.get(reverse("graph-generate", args=[self.app.pk]))
        self.assertContains(page, 'name="read_again"')
        self.assertContains(page, "2 from claude-sonnet-5")
        self.assertContains(page, "all 2 passages again")
        # Structural only cannot read anything again.
        self.client.post(
            reverse("graph-generate", args=[self.app.pk]),
            {"action": "generate", "model_choice": "structural", "read_again": "on"},
        )
        self.assertEqual(KnowledgeGraph.objects.get(application=self.app).read_again_model, "")
        stop_generation(self.owner, self.app)
        self.client.post(
            reverse("graph-generate", args=[self.app.pk]),
            {"action": "generate", "model_choice": f"claude:{OPUS}", "read_again": "on"},
        )
        graph = KnowledgeGraph.objects.get(application=self.app)
        self.assertEqual((graph.requested_model, graph.read_again_model), (OPUS, OPUS))
