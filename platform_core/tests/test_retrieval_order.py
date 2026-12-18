"""One library answers one way, whatever order it was stored in (Run 15).

Two sources a question cannot tell apart used to be cited in the order they were
added, and two added within one tick of the clock in the order of their random ids.
So importing a library again, or moving it to another server, changed which came
first - and on Windows, whose clock ticks slowly, so did nothing at all.
"""

import random
from datetime import UTC, datetime, timedelta

from django.test import TestCase, override_settings

from platform_core import chunks, graph_ai, graph_store, workbench
from platform_core.graphs import build_graph, sources_for
from platform_core.models import GraphRevision, KnowledgeEntry
from platform_core.ranking import standing
from platform_core.workbench import add_knowledge

from . import test_documents

#: Two answers as good as each other, under titles that say nothing of the question;
#: and one better than either, which must stay first.
LEVEL = "A badge request is approved by security.\nBadges are collected from reception.\n"
BEST = "A badge request is approved, printed and collected the same day.\n"
QUESTION = "How is a badge request approved, printed and collected?"


@override_settings(
    DOCUMENT_AUTO_CONVERT=False,
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class StoredInAnyOrderTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        for name in ("Alder", "Birch", "Cedar", "Damson", "Elder", "Fir", "Gorse", "Hazel",
                     "Juniper", "Larch", "Maple"):
            add_knowledge(self.owner, self.app.pk, f"{name} site", LEVEL)
        add_knowledge(self.owner, self.app.pk, "Yew site", BEST)
        chunks.backfill()
        self.number = 0

    def stored(self, moments):
        """The same sources, added at `moments` by title, and a version read from them."""
        for title, moment in moments.items():
            KnowledgeEntry.objects.filter(application=self.app, title=title).update(
                created_at=datetime(2027, 1, 1, tzinfo=UTC) + timedelta(seconds=moment)
            )
        data, quality = build_graph(list(sources_for(self.app.pk)))
        self.number += 1
        revision = GraphRevision.objects.create(
            application=self.app, number=self.number, fingerprint=str(self.number), data=data,
            quality=quality,
        )
        self.assertTrue(graph_store.record(revision))
        return revision

    def answers(self, revision):
        def cited(**kwargs):
            found = graph_ai.citations_from(
                self.app.pk, revision.data, revision.number, QUESTION, viewer=self.owner, **kwargs
            )
            return [(citation["title"], citation["quote"]) for citation in found]

        def read(candidates):
            found = workbench.retrieve(self.app, QUESTION, self.owner, candidates=candidates)
            return [(entry.title, text) for _, entry, text in found]

        return {
            "memory": cited(), "rows": cited(graph=graph_store.RowsGraph(revision)),
            "sources": read("sources"), "chunks": read("chunks"),
        }

    def test_the_order_sources_were_added_in_changes_no_answer(self):
        titles = sorted(KnowledgeEntry.objects.filter(application=self.app)
                        .values_list("title", flat=True))
        orders = [list(titles), titles[::-1]]
        for seed in range(3):
            orders.append(random.Random(seed).sample(titles, len(titles)))
        expected = None
        for order in orders:
            revision = self.stored({title: place for place, title in enumerate(order)})
            found = self.answers(revision)
            expected = expected or found
            for way, answer in found.items():
                with self.subTest(way=way, first_added=order[0]):
                    self.assertEqual(answer, expected[way])

    def test_sources_stored_in_one_tick_are_not_ordered_by_their_random_ids(self):
        titles = list(KnowledgeEntry.objects.filter(application=self.app)
                      .values_list("title", flat=True))
        found = self.answers(self.stored(dict.fromkeys(titles, 0)))
        for way, answer in found.items():
            with self.subTest(way=way):
                named = [title for title, _ in answer]
                self.assertEqual(named[0], "Yew site")  # A tie is settled; a ranking is not.
                level = list(dict.fromkeys(named[1:]))
                self.assertEqual(level, sorted(titles)[: len(level)])
        self.assertEqual(found["memory"], found["rows"])

    def test_one_title_twice_is_told_apart_by_what_it_says(self):
        same = [{"id": pk, "title": "Policy", "digest": digest}
                for pk, digest in (("1", "b"), ("2", "a"), ("3", "a"))]
        for listed in (same, same[::-1]):
            self.assertEqual(graph_ai.reading_order(listed), {"2": 0, "3": 1, "1": 2})
        self.assertLess(standing("Policy", "a", "9"), standing("Policy", "b", "1"))
