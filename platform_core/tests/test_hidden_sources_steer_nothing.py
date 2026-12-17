"""A source somebody may not open takes no part in their answer (Run 5, A16-A17).

Leaving its passages out of the citations was not enough. The walk started from
its relationships and said so - "Reached by: CARE-425 affects Referrals API" is a
sentence from the hidden ticket - and its passages took places among the
candidates before permissions were read, so the more was hidden from somebody the
fewer of the sources they could open were ranked at all.
"""

from unittest.mock import patch

import numpy as np
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from platform_core import chunks, graph_ai, graph_store, workbench
from platform_core.agent_runtime.tools import verify_citations
from platform_core.graph_ai import citations_from
from platform_core.learning import origin_sets
from platform_core.models import (
    ChatConversation,
    ChatMessage,
    GraphRevision,
    KnowledgeEntry,
    LearningCandidate,
)
from platform_core.permissions import withheld
from platform_core.workbench import add_knowledge, conversation_context, retrieve

from . import test_documents, test_ontology

QUESTION = "What does CARE-425 affect?"


def hide(entry, *allowed):
    KnowledgeEntry.objects.filter(pk=entry.pk).update(
        access_principals=[str(user.pk) for user in allowed], access_checked_at=timezone.now()
    )


@override_settings(
    DOCUMENT_AUTO_CONVERT=False,
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class WalkTests(TestCase):
    """CARE-425 -> Referrals API -> referrals.py <- NFR-03, a source a step."""

    respond = test_ontology.TypedGraphTests.respond
    enrich = test_ontology.TypedGraphTests.enrich

    def setUp(self):
        test_ontology.TypedGraphTests.setUp(self)
        self.data, _ = self.enrich()
        self.revision = GraphRevision.objects.create(
            application=self.app, number=1, fingerprint="walk", data=self.data, quality={},
            published_at=timezone.now(), published_by=self.owner,
        )
        graph_store.record(self.revision)

    def said(self, viewer, question=QUESTION):
        """Every word an answer would be shown, from memory and from rows alike."""
        memory = citations_from(self.app.pk, self.data, 1, question, viewer=viewer)
        rows = citations_from(
            self.app.pk, self.data, 1, question, viewer=viewer,
            graph=graph_store.RowsGraph(self.revision),
        )
        self.assertEqual(memory, rows)
        return "\n".join(citation["excerpt"] for citation in memory)

    def test_everyone_allowed_still_walks(self):
        self.assertIn("Reached by: CARE-425 affects Referrals API", self.said(self.viewer))

    def test_a_path_never_quotes_the_ticket_it_started_from(self):
        hide(self.ticket, self.owner)
        self.assertNotIn("CARE-425", self.said(self.viewer))
        self.assertIn("Reached by: CARE-425 affects Referrals API", self.said(self.owner))

    def test_nor_a_step_in_the_middle(self):
        hide(self.design, self.owner)
        said = self.said(self.viewer)
        self.assertNotIn("Referrals API implemented in referrals.py", said)
        self.assertNotIn("NFR-03", said)
        self.assertIn("Referrals API implemented in referrals.py", self.said(self.owner))

    def test_a_source_kept_from_ai_is_in_nobodys_path(self):
        KnowledgeEntry.objects.filter(pk=self.ticket.pk).update(sensitivity="restricted")
        self.assertNotIn("CARE-425", self.said(self.owner))

    def test_a_source_changed_since_the_version_is_in_nobodys_path(self):
        KnowledgeEntry.objects.filter(pk=self.ticket.pk).update(
            content="Rewritten since.", digest="f" * 64
        )
        self.assertNotIn("CARE-425", self.said(self.owner))

    # ── the same words, read again later ─────────────────────────────────────

    def walked(self):
        """The citation an answer kept, whose path quotes the ticket and the design."""
        found = citations_from(self.app.pk, self.data, 1, QUESTION, viewer=self.viewer)
        return next(c for c in found if c["id"] == str(self.requirements.pk))

    def answered(self, citation):
        conversation = ChatConversation.objects.create(
            application=self.app, user=self.viewer, title="t", mode="graph"
        )
        ChatMessage.objects.create(
            application=self.app, user=self.viewer,
            conversation=conversation, role="user", status="complete", sequence=1, body=QUESTION
        )
        return conversation, ChatMessage.objects.create(
            application=self.app, user=self.viewer,
            conversation=conversation, role="assistant", status="complete", sequence=2,
            mode="graph", body="It reaches NFR-03 [1].", citations=[citation],
        )

    def test_a_citation_says_whose_words_its_path_quotes(self):
        citation = self.walked()
        self.assertEqual(citation["via"], [str(self.ticket.pk), str(self.design.pk)])
        kept = verify_citations(self.app.pk, [citation], self.viewer)
        self.assertEqual(kept[0]["via"], citation["via"])

    def test_a_kept_answer_is_held_back_once_its_path_is(self):
        conversation, message = self.answered(self.walked())
        self.assertEqual(len(conversation_context(conversation, self.app, self.viewer)), 1)
        self.client.force_login(
            self.viewer, backend="django.contrib.auth.backends.ModelBackend"
        )
        page = reverse("chat", args=[self.app.pk]) + f"?conversation={conversation.pk}"
        self.assertContains(self.client.get(page), "It reaches NFR-03")
        hide(self.ticket, self.owner)
        response = self.client.get(page)
        self.assertNotContains(response, "It reaches NFR-03")
        self.assertNotContains(response, "CARE-425 affects")
        self.assertEqual(conversation_context(conversation, self.app, self.viewer), [])
        self.assertEqual(verify_citations(self.app.pk, message.citations, self.viewer), [])

    def test_a_path_from_before_its_sources_were_kept_is_held_back_too(self):
        citation = self.walked()
        del citation["via"]
        conversation, _ = self.answered(citation)
        self.assertEqual(len(conversation_context(conversation, self.app, self.viewer)), 1)
        self.assertFalse(withheld(citation, set()))
        hide(self.ticket, self.owner)
        self.assertEqual(conversation_context(conversation, self.app, self.viewer), [])
        self.assertTrue(withheld(citation, {str(self.ticket.pk)}))
        self.assertFalse(withheld({"id": "x", "excerpt": "Graph v1: a\nReached by: names C-09"},
                                  {str(self.ticket.pk)}))

    def test_a_question_learned_from_it_keeps_the_paths_audience(self):
        for recorded in (True, False):
            with self.subTest(recorded=recorded):
                citation = self.walked()
                if not recorded:
                    del citation["via"]
                    hide(self.ticket, self.owner)
                _, message = self.answered(citation)
                candidate = LearningCandidate(application=self.app, kind="gap", message=message)
                ids, missing = origin_sets(self.app, [candidate])[candidate.pk]
                self.assertIn(str(self.ticket.pk), ids)
                self.assertEqual(missing, 0)


@override_settings(
    DOCUMENT_AUTO_CONVERT=False,
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class CandidateTests(TestCase):
    """Twelve hidden records that answer better, and one open one."""

    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        for number in range(12):
            entry = add_knowledge(
                self.owner, self.app.pk, f"Badge record {number}",
                f"Badge request {number}: badge printed, badge collected, badge approved.",
            )
            hide(entry, self.owner)
        self.open = add_knowledge(
            self.owner, self.app.pk, "Front desk", "Ask reception for a badge at the front desk."
        )

    def titles(self, user, **kwargs):
        return [entry.title for _, entry, _ in retrieve(self.app, "badge", user=user, **kwargs)]

    def test_hidden_passages_take_no_place(self):
        with (
            patch.object(chunks, "CANDIDATE_PASSAGES", 5),
            patch.object(chunks, "SCAN_LIMIT", 5),
            patch.object(workbench, "CANDIDATE_SOURCES", 5),
        ):
            for path in ("chunks", "sources"):
                with self.subTest(path=path):
                    self.assertEqual(self.titles(self.viewer, candidates=path), ["Front desk"])
                    self.assertEqual(self.titles(None, candidates=path), ["Front desk"])

    def test_nor_hidden_passages_nearest_by_meaning(self):
        entries = list(KnowledgeEntry.objects.filter(application=self.app))
        from platform_core import embeddings

        rows = [
            (entry.pk, 0, embeddings.digest(embeddings.passage_text(entry, 0))) for entry in entries
        ]
        # Every hidden one is nearer the question than the open one.
        near = np.array([[0.5, 0.0] if e.pk == self.open.pk else [1.0, 0.0] for e in entries])
        with (
            patch.object(embeddings, "NEAREST", 3),
            patch.object(embeddings, "question_vector", return_value=(np.array([1.0, 0.0]), "m")),
            patch.object(embeddings, "passage_matrix", return_value=(rows, near)),
        ):
            for user, expected in ((self.viewer, True), (None, True)):
                found = [
                    entry.title for _, entry, _ in retrieve(self.app, "zzz nothing", user=user)
                ]
                self.assertEqual("Front desk" in found, expected)

    def test_equal_passages_come_in_one_order_whatever_was_written_since(self):
        """PostgreSQL returns equal ranks in storage order, which any write moves."""
        for name in ("a", "b", "c", "d"):
            add_knowledge(self.owner, self.app.pk, f"Note {name}", "The kettle is in the kitchen.")
        first = [c.entry_id for c in chunks.candidates(self.app, "kettle")]
        moved = KnowledgeEntry.objects.get(title="Note a")
        chunks.write(moved)
        self.assertEqual(
            first, [c.entry_id for c in chunks.candidates(self.app, "kettle")]
        )

    def test_what_a_hidden_source_says_places_nothing(self):
        """Twelve records full of the word would make it common, and count against the rest."""
        def placed(*names):
            live = {str(e.pk): e for e in KnowledgeEntry.objects.filter(
                application=self.app, title__in=names)}
            read = {str(e.pk): e.digest
                    for e in KnowledgeEntry.objects.filter(application=self.app)}
            # Every record that matched, in an order the hidden ones lead.
            matched = [str(e.pk) for e in KnowledgeEntry.objects.filter(
                application=self.app).order_by("created_at")]
            return graph_ai.passage_order("badge reception", read, live, matched)

        alone = placed("Front desk")
        self.assertEqual(set(alone), {str(self.open.pk)})
        KnowledgeEntry.objects.exclude(pk=self.open.pk).update(active=False)
        self.assertEqual(placed("Front desk"), alone)
