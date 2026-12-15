"""pgvector's index for search embeddings (`vector_index.py`).

Everywhere: with no index the search falls back to memory, unchanged. Where the
database is PostgreSQL with pgvector installed, the index is made, filled and
asked, and must choose what the exact in-memory search chooses.
"""

import uuid
from unittest.mock import patch

import numpy as np
from django.db import connection
from django.test import TestCase

from platform_core import embeddings, graph_scale, vector_index
from platform_core.models import Embedding

from . import test_documents

MODEL = "text-embedding-3-small"


def pgvector_installed():
    if connection.vendor != "postgresql":
        return False
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")
        return cursor.fetchone() is not None


def unit(rng, size=512):
    vector = rng.standard_normal(size).astype(np.float32)
    return vector / np.linalg.norm(vector)


class Base(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        vector_index.forget()
        self.addCleanup(vector_index.forget)

    def store(self, vectors, kind="passage", model=MODEL, prefix="d"):
        rows = Embedding.objects.bulk_create(
            [
                Embedding(
                    application=self.app, model=model, dimensions=len(vector),
                    digest=f"{prefix}{number:04d}", kind=kind,
                    vector=vector.astype("<f4").tobytes(),
                    entry=None, offset=number,
                )
                for number, vector in enumerate(vectors)
            ]
        )
        return rows


class WithoutAnIndexTests(Base):
    def test_no_index_means_memory_and_nothing_changes(self):
        if pgvector_installed():
            self.skipTest("pgvector is installed here; IndexTests cover it")
        rng = np.random.default_rng(1)
        self.store([unit(rng) for _ in range(5)])
        self.assertIsNone(vector_index.nearest(self.app.pk, MODEL, "passage", unit(rng), 5, 0))
        self.assertEqual(vector_index.fill([uuid.uuid4()]), 0)
        self.assertFalse(vector_index.indexed())
        self.assertIn("in memory", " ".join(vector_index.ensure()))
        trigger = next(t for t in graph_scale.measure().triggers if t.key == "vectors")
        self.assertEqual(trigger.limit, graph_scale.MAX_VECTORS)

    def test_memory_can_be_chosen_whatever_is_installed(self):
        with self.settings(VECTOR_SEARCH="memory"):
            self.assertIn("memory", " ".join(vector_index.ensure()))
            self.assertIsNone(
                vector_index.nearest(self.app.pk, MODEL, "passage", np.ones(512), 5, 0)
            )


class IndexTests(Base):
    def setUp(self):
        super().setUp()
        if not pgvector_installed():
            self.skipTest("needs PostgreSQL with the pgvector extension available")
        # DDL first, as a deploy runs it: PostgreSQL will not alter a table
        # whose rows this transaction just wrote, with their checks pending.
        self.lines = vector_index.ensure()
        self.rng = np.random.default_rng(7)
        self.vectors = [unit(self.rng) for _ in range(300)]
        self.rows = self.store(self.vectors)
        self.assertEqual(vector_index.fill([row.pk for row in self.rows]), 300)

    def test_the_index_chooses_what_memory_chooses(self):
        self.assertTrue(vector_index.indexed(), self.lines)
        matrix = np.vstack(self.vectors)
        for _ in range(10):
            question = unit(self.rng)
            # Random vectors this wide are nearly orthogonal, so compare the
            # top ten with no similarity floor on either side.
            with patch.object(embeddings, "MIN_SIMILARITY", -1.0):
                exact = [f"d{row:04d}" for row in embeddings.nearest(matrix, question, limit=10)]
            hits = vector_index.nearest(self.app.pk, MODEL, "passage", question, 10, -1.0)
            self.assertEqual([row[0] for row in hits], exact)

    def test_an_uncopied_row_sends_the_search_back_to_memory_until_filled(self):
        late = self.store([unit(self.rng)], prefix="late")
        self.assertIsNone(vector_index.nearest(self.app.pk, MODEL, "passage", unit(self.rng),
                                               5, -1.0))
        self.assertEqual(vector_index.fill([row.pk for row in late]), 1)
        self.assertIsNotNone(vector_index.nearest(self.app.pk, MODEL, "passage",
                                                  unit(self.rng), 5, -1.0))

    def test_only_this_model_and_kind_are_searched(self):
        other = self.store([self.vectors[0]], kind="relation", prefix="rel")
        vector_index.fill([row.pk for row in other])
        hits = vector_index.nearest(self.app.pk, "another-model", "passage",
                                    self.vectors[0], 5, -1.0)
        self.assertEqual(hits, [])
        hits = vector_index.nearest(self.app.pk, MODEL, "passage", self.vectors[0], 1, -1.0)
        self.assertEqual(hits[0][0], "d0000")
        self.assertGreater(hits[0][3], 0.99)

    def test_the_maintenance_step_copies_what_was_stored_before(self):
        with connection.cursor() as cursor:
            cursor.execute("UPDATE platform_core_embedding SET embedding = NULL")
        self.assertTrue(vector_index.fill_step())
        self.assertFalse(vector_index.fill_step())

    def test_the_scale_trigger_reads_the_indexed_limit(self):
        trigger = next(t for t in graph_scale.measure().triggers if t.key == "vectors")
        self.assertEqual(trigger.limit, graph_scale.MAX_INDEXED_VECTORS)
        self.assertIn("pgvector", trigger.note)


class Scripted:
    """A PostgreSQL connection whose catalogue answers as a server would."""

    vendor = "postgresql"
    in_atomic_block = True
    alias = "default"

    def __init__(self, installed, may_create):
        self.installed = installed
        self.may_create = may_create
        self.sent = []

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.sent.append(sql)
        if sql.startswith("CREATE EXTENSION") and not self.may_create:
            raise AssertionError("tried CREATE EXTENSION without the right to")
        if "rolsuper" in sql:
            self.row = (self.may_create,)
        elif sql.startswith("SELECT 1 FROM pg_extension"):
            self.row = (1,) if self.installed else None
        elif sql.startswith("SELECT 1 FROM pg_available_extensions"):
            self.row = (1,)
        else:
            self.row = None

    def fetchall(self):
        return []

    def fetchone(self):
        return self.row


class OwnerTests(TestCase):
    """`ensure` as an owner that is not a superuser, where the extension is missing."""

    def test_an_owner_that_cannot_create_it_makes_nothing_and_says_why(self):
        conn = Scripted(installed=False, may_create=False)
        lines = vector_index.ensure(using=conn)
        self.assertIn("cannot create it", " ".join(lines))
        self.assertIn("CREATE EXTENSION vector", " ".join(lines))
        self.assertFalse(any(sql.startswith(("CREATE", "ALTER")) for sql in conn.sent))

    def test_an_owner_that_may_create_it_does(self):
        conn = Scripted(installed=False, may_create=True)
        with patch.object(vector_index, "fill_all", return_value=0), patch.object(
            vector_index, "status", return_value=(True, "0.8.0", frozenset())
        ):
            vector_index.ensure(using=conn)
        self.assertIn("CREATE EXTENSION IF NOT EXISTS vector", conn.sent)

    def test_an_extension_already_made_is_never_created_again(self):
        conn = Scripted(installed=True, may_create=False)
        with patch.object(vector_index, "fill_all", return_value=0), patch.object(
            vector_index, "status", return_value=(True, "0.8.0", frozenset())
        ):
            vector_index.ensure(using=conn)
        self.assertFalse(any(sql.startswith("CREATE EXTENSION") for sql in conn.sent))
        self.assertTrue(any(sql.startswith("ALTER TABLE") for sql in conn.sent))

    def test_what_it_made_inside_a_transaction_is_not_remembered(self):
        # A rollback takes the column away; a remembered "present" sent every
        # later search in the process to a column that no longer existed.
        def read(using=None):
            vector_index._state["default"] = (True, "0.8.0", frozenset({512}))
            return vector_index._state["default"]

        self.addCleanup(vector_index.forget)
        conn = Scripted(installed=True, may_create=False)
        with patch.object(vector_index, "fill_all", return_value=0), patch.object(
            vector_index, "status", side_effect=read
        ):
            vector_index.ensure(using=conn)
        self.assertNotIn("default", vector_index._state)
