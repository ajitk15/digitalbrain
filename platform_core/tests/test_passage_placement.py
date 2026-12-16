"""A source is placed by its best passage as well as its best line (Run 5, F7).

A relationship is one line, so a question spread over a paragraph matched none
of it well. These pin what the measurement cannot: who is asking, what the
version read, and that nothing is cited which was not a verified relationship.
"""

from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from platform_core import graph_ai, graph_store
from platform_core.graph_ai import citations_from
from platform_core.graphs import rebuild
from platform_core.models import GraphRevision, KnowledgeChunk, KnowledgeEntry
from platform_core.workbench import add_knowledge

from . import test_documents

QUESTION = "How is a badge request approved, printed and collected?"
#: One of the question's words a line: the whole passage holds all five.
SPREAD = (
    "A badge is asked for on the facilities form.\n"
    "Every request waits a day.\n"
    "Security staff have approved most by noon.\n"
    "Cards are printed overnight.\n"
    "They are collected from reception.\n"
)
#: Two of them in one line, and nothing else about badges: nine such sources take
#: every place there is.
NAMES = ("travel", "laptop", "training", "stationery", "parking", "catering", "cleaning",
         "courier", "software")
PAIR = "The quarterly {0} request was approved by finance.\nUnrelated to access cards.\n"


@override_settings(
    DOCUMENT_AUTO_CONVERT=False,
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class PassagePlacementTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        for name in NAMES:
            add_knowledge(self.owner, self.app.pk, f"Finance {name}", PAIR.format(name))
        self.guide = add_knowledge(self.owner, self.app.pk, "Front desk guide", SPREAD)
        rebuild(self.app.pk)
        self.revision = GraphRevision.objects.get(application=self.app)

    def cited(self, viewer=None, question=QUESTION, **kwargs):
        return [
            citation["title"]
            for citation in citations_from(
                self.app.pk, self.revision.data, self.revision.number, question,
                viewer=viewer or self.owner, **kwargs,
            )
        ]

    def without_passages(self, **kwargs):
        with patch.object(graph_ai, "passage_order", return_value=[]):
            return self.cited(**kwargs)

    def test_a_question_spread_over_a_paragraph_is_shown_its_source(self):
        self.assertNotIn("Front desk guide", self.without_passages())
        self.assertIn("Front desk guide", self.cited())

    def test_everything_cited_is_a_verified_relationship(self):
        self.assertCountEqual(
            set(self.cited(limit=50)), set(self.without_passages(limit=50))
        )
        for citation in citations_from(
            self.app.pk, self.revision.data, self.revision.number, QUESTION, viewer=self.owner
        ):
            entry = KnowledgeEntry.objects.get(pk=citation["id"])
            self.assertIn(citation["quote"], entry.content)
            self.assertEqual(citation["digest"], entry.digest)

    def test_rows_place_sources_exactly_as_memory_does(self):
        self.assertTrue(self.revision.stored)
        self.assertEqual(
            self.cited(), self.cited(graph=graph_store.RowsGraph(self.revision))
        )

    def test_a_source_somebody_may_not_open_moves_nothing_for_them(self):
        """Neither cited, nor able to change the order of what they are shown."""
        KnowledgeEntry.objects.filter(pk=self.guide.pk).update(
            access_principals=[str(self.owner.pk)], access_checked_at=timezone.now()
        )
        hidden = self.cited(viewer=self.viewer)
        self.assertNotIn("Front desk guide", hidden)
        self.assertIn("Front desk guide", self.cited(viewer=self.owner))
        KnowledgeEntry.objects.filter(pk=self.guide.pk).update(active=False)
        self.assertEqual(hidden, self.cited(viewer=self.viewer))

    def test_text_the_version_never_read_says_nothing(self):
        """A source rewritten since the version was built answers for neither text."""
        pair = KnowledgeEntry.objects.get(title="Finance travel")

        def placed():
            live = KnowledgeEntry.objects.filter(application=self.app, active=True)
            return graph_ai.passage_order(
                self.app.pk,
                QUESTION,
                {s["id"]: s["digest"] for s in self.revision.data["sources"]},
                {str(entry.pk): entry for entry in live},
            )

        self.assertIn(str(pair.pk), placed())
        pair.content, pair.digest = SPREAD * 3, "f" * 64
        pair.save()
        self.assertNotIn(str(pair.pk), placed())
        self.assertNotIn("Finance travel", self.cited())

    def placed(self, question):
        """Sources by what `passage_order` found in their text, best first."""
        live = KnowledgeEntry.objects.filter(application=self.app, active=True)
        scores = graph_ai.passage_order(
            self.app.pk, question,
            {str(entry.pk): entry.digest for entry in live}, {str(e.pk): e for e in live},
        )
        names = {str(entry.pk): entry.title for entry in live}
        return [names[key] for key in sorted(scores, key=lambda key: -scores[key])]

    def test_a_document_about_it_comes_before_one_that_mentions_it(self):
        """Run 9: all a source's matching passages count together, not its best alone."""
        fill = "The canteen opens at noon and shuts at three on every working day. "
        add_knowledge(self.owner, self.app.pk, "Minutes", f"Kestrel sensors were praised.\n{fill}")
        add_knowledge(self.owner, self.app.pk, "Handbook", "\n".join(
            f"{said}\n{fill * 40}"
            for said in ("Kestrel units hang by the door.", "Sensors are cleaned weekly.",
                         "Calibration happens each spring.", "Batteries last a year.")
        ))
        asked = "kestrel sensors calibration batteries"
        self.assertEqual(self.placed(asked), ["Handbook", "Minutes"])
        with patch.object(graph_ai, "WHOLE_WEIGHT", 0):
            self.assertEqual(self.placed(asked), ["Minutes", "Handbook"])

    def test_a_title_counts_by_how_much_of_the_question_it_holds(self):
        titles = {1: "Badge register", 2: "Request badge", 3: "Parking request",
                  4: "Canteen", 5: "Visitor request", 6: "Travel request"}
        shares = graph_ai.named("Badge request", titles)
        self.assertEqual(set(shares), {1, 2, 3, 5, 6})
        self.assertEqual(shares[2], 1)
        # The rarer word is worth more, and a word titles share is worth little.
        self.assertGreater(shares[1], 0.5)
        self.assertLess(shares[3], 0.5)
        self.assertEqual(graph_ai.named("Badge request", {}), {})
        self.assertEqual(graph_ai.named("Who?", titles), {})

    def test_the_title_settles_what_the_text_leaves_level(self):
        for title in ("Sparrow notes", "Heron notes"):
            add_knowledge(self.owner, self.app.pk, title, "Binoculars are kept in the hut.\n")
        rebuild(self.app.pk)
        self.revision = GraphRevision.objects.filter(application=self.app).latest("number")
        for name in ("Sparrow", "Heron"):
            with self.subTest(name):
                self.assertEqual(
                    self.cited(question=f"{name} binoculars")[0], f"{name} notes"
                )

    def test_until_every_source_has_passages_the_order_is_the_old_one(self):
        KnowledgeChunk.objects.filter(entry=self.guide).delete()
        KnowledgeEntry.objects.filter(pk=self.guide.pk).update(chunked_digest="")
        self.assertEqual(self.cited(), self.without_passages())

    def test_code_factory_is_handed_what_it_was(self):
        with patch.object(graph_ai, "passage_order") as asked:
            self.cited(references=graph_ai.MAX_REFERENCED, follow=graph_ai.MAX_FOLLOWED)
        asked.assert_not_called()
