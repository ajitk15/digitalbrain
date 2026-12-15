"""One application never reads another's rows, at either layer (review §7.3).

`test_tenancy` holds the policy list and the bindings. These are the
regressions the review asked for, around one awkward fixture: two
organizations with **the same names all the way down** - organization,
portfolio, product, application - holding **the same text**, so the same
digest, and a second application beside the first in one organization.

- On both databases, the code's own layer: retrieval, graph answers, vectors,
  per-process caches, portfolio search and the pages keep each application's
  rows its own, however alike they are.
- On PostgreSQL, the database's layer: bound to one application, every secured
  table reads only that application's rows - as a probe role inside the test's
  transaction, and as **the real runtime role** `database_roles.ensure` makes,
  signed in through the ORM with committed rows, where a reconnect inside a
  bound block keeps its binding and a failed step leaves nothing bound.
"""

import secrets
import uuid
from contextlib import contextmanager

from django.contrib.auth import get_user_model
from django.db import DatabaseError, connection, transaction
from django.db.backends.signals import connection_created
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from platform_core import database_roles, tenancy
from platform_core.graphs import build_graph, sources_for
from platform_core.models import (
    Application,
    ApplicationGrant,
    Embedding,
    GraphRevision,
    Job,
    KnowledgeChunk,
    KnowledgeEntry,
    Organization,
    OrganizationMember,
    Portfolio,
    Product,
)
from platform_core.workbench import add_knowledge, retrieve

from . import test_tenancy

TITLE = "Refund window"
TEXT = "Refunds are accepted for thirty days after delivery, with the receipt."


def tree(name):
    """An organization, portfolio, product and application, all named alike."""
    org = Organization.objects.create(name="Northstar")
    portfolio = Portfolio.objects.create(name="Commerce", organization=org)
    product = Product.objects.create(name="Payments", portfolio=portfolio)
    return org, Application.objects.create(name=name, product=product)


class Twins(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.alice = users.create_user("alice", password="not-a-real-password")
        cls.bob = users.create_user("bob", password="not-a-real-password")
        cls.org, cls.app = tree("Refunds")
        cls.org_b, cls.app_b = tree("Refunds")
        cls.sibling = Application.objects.create(name="Refunds", product=cls.app.product)
        OrganizationMember.objects.create(organization=cls.org, user=cls.alice, is_admin=True)
        OrganizationMember.objects.create(organization=cls.org_b, user=cls.bob, is_admin=True)
        for app, user in ((cls.app, cls.alice), (cls.sibling, cls.alice), (cls.app_b, cls.bob)):
            ApplicationGrant.objects.create(application=app, user=user, role="owner")
        cls.entry = add_knowledge(cls.alice, cls.app.pk, TITLE, TEXT)
        cls.entry_sibling = add_knowledge(cls.alice, cls.sibling.pk, TITLE, TEXT)
        cls.entry_b = add_knowledge(cls.bob, cls.app_b.pk, TITLE, TEXT)

    def publish(self, app):
        entries = list(sources_for(app.pk))
        data, quality = build_graph(entries, len(entries))
        return GraphRevision.objects.create(
            application=app, number=1, fingerprint="twin", data=data, quality=quality,
            published_at=timezone.now(),
        )


class CodeLayerTests(Twins):
    """Both databases: what the code itself keeps apart."""

    def test_the_fixture_is_as_alike_as_it_can_be(self):
        self.assertEqual(self.entry.digest, self.entry_b.digest)
        self.assertEqual(self.entry.digest, self.entry_sibling.digest)
        self.assertEqual(
            [self.app.name, self.app.product.name, self.app.product.portfolio.name, self.org.name],
            [self.app_b.name, self.app_b.product.name, self.app_b.product.portfolio.name,
             self.org_b.name],
        )

    def test_retrieval_answers_from_its_own_application_only(self):
        for app, entry in ((self.app, self.entry), (self.sibling, self.entry_sibling),
                           (self.app_b, self.entry_b)):
            found = {e.pk for _, e, _ in retrieve(app, "refund window thirty days", None)}
            self.assertEqual(found, {entry.pk}, app.pk)

    def test_graph_answers_and_built_graphs_name_their_own_sources(self):
        from platform_core.graph_ai import graph_citations

        for app, entry in ((self.app, self.entry), (self.app_b, self.entry_b)):
            # The second build reads the first's per-process fragment cache, keyed
            # by application: identical text must not bring the other's id.
            revision = self.publish(app)
            self.assertEqual({s["id"] for s in revision.data["sources"]}, {str(entry.pk)})
            cited = {c["id"] for c in graph_citations(app.pk, "refund window", user=None)}
            self.assertEqual(cited, {str(entry.pk)}, app.pk)

    def test_the_source_check_cache_is_keyed_by_application(self):
        from platform_core.source_map import for_application

        for app, entry in ((self.app, self.entry), (self.app_b, self.entry_b)):
            found = for_application(app.pk)
            self.assertEqual([row["entry"].pk for row in found["sources"]], [entry.pk])

    def test_a_vector_with_the_same_digest_stays_with_its_application(self):
        import numpy as np

        from platform_core.embeddings import DIMENSIONS, passage_matrix, stored_vectors

        model = "text-embedding-3-small"
        for app, entry, value in ((self.app, self.entry, 1.0), (self.app_b, self.entry_b, -1.0)):
            vector = np.zeros(DIMENSIONS, dtype="<f4")
            vector[0] = value
            Embedding.objects.create(
                application=app, model=model, dimensions=DIMENSIONS, digest="same", kind="passage",
                vector=vector.tobytes(), entry=entry, offset=0,
            )
        for app, entry, value in ((self.app, self.entry, 1.0), (self.app_b, self.entry_b, -1.0)):
            rows, matrix = passage_matrix(app.pk, model)
            self.assertEqual([row[0] for row in rows], [entry.pk])
            self.assertEqual(float(matrix[0][0]), value)
            self.assertEqual(float(stored_vectors(app.pk, model, ["same"])["same"][0]), value)

    def test_portfolio_search_never_reaches_another_organization(self):
        from platform_core.portfolio_search import candidates

        allowed, _ = candidates(self.alice)
        self.assertEqual({app.pk for app in allowed}, {self.app.pk, self.sibling.pk})
        # Naming the other organization's portfolio narrows to nothing, not to it.
        allowed, _ = candidates(self.alice, portfolio=str(self.app_b.product.portfolio_id))
        self.assertEqual(allowed, [])

    def test_another_organizations_rows_read_as_not_found(self):
        self.client.force_login(self.alice, backend="django.contrib.auth.backends.ModelBackend")
        self.publish(self.app_b)
        for url in (
            reverse("knowledge-detail", args=[self.app_b.pk, self.entry_b.pk]),
            # Its own application in the address, the other's record in the id.
            reverse("knowledge-detail", args=[self.app.pk, self.entry_b.pk]),
            reverse("graph", args=[self.app_b.pk]) + "?format=json",
            reverse("tickets", args=[self.app_b.pk]),
        ):
            self.assertEqual(self.client.get(url).status_code, 404, url)

    def test_a_reconnect_is_given_its_binding_back(self):
        """`rebind` on every new session; `connection_created` calls it."""
        from unittest.mock import patch

        with patch("platform_core.tenancy.rebind") as rebind:
            connection_created.send(sender=type(connection), connection=connection)
        rebind.assert_called_once_with(connection)

        class Wrapper:
            vendor = "postgresql"
            digitalbrain_tenant = str(self.app.pk)

            def __init__(self):
                self.statements = []

            @contextmanager
            def cursor(self):
                wrapper = self

                class Cursor:
                    def execute(self, sql, params):
                        wrapper.statements.append((sql, params))

                yield Cursor()

        bound = Wrapper()
        tenancy.rebind(bound)
        self.assertEqual(bound.statements[0][1], [tenancy.SETTING, str(self.app.pk)])
        unbound = Wrapper()
        unbound.digitalbrain_tenant = None
        tenancy.rebind(unbound)
        self.assertEqual(unbound.statements, [])


class DatabaseLayerTests(Twins):
    """PostgreSQL: bound to one application, nothing else is there."""

    def setUp(self):
        test_tenancy.RowSecurityTests.setUp(self)

    def as_runtime(self):
        return test_tenancy.RowSecurityTests.as_runtime(self)

    def test_every_secured_table_reads_only_the_bound_application(self):
        with self.as_runtime():
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT count(*) FROM platform_core_knowledgeentry WHERE application_id <> %s",
                    [self.app.pk],
                )
                self.assertEqual(cursor.fetchone()[0], 2, "unbound reads every application")
            with tenancy.scoped(self.app.pk), connection.cursor() as cursor:
                for table in sorted(test_tenancy.TABLES):
                    cursor.execute(
                        f"SELECT count(*) FROM {table} WHERE application_id <> %s", [self.app.pk]
                    )
                    self.assertEqual(cursor.fetchone()[0], 0, table)
            # The sibling in the same organization is another application too.
            with tenancy.scoped(self.sibling.pk):
                self.assertEqual(
                    set(KnowledgeEntry.objects.values_list("pk", flat=True)),
                    {self.entry_sibling.pk},
                )
                # A plain column, not a foreign key: passages are a copy, keyed by id.
                self.assertFalse(
                    KnowledgeChunk.objects.filter(application_id=self.app.pk).exists()
                )

    def test_consecutive_steps_on_one_connection_inherit_nothing(self):
        with self.as_runtime():
            with self.assertRaises(RuntimeError), tenancy.scoped(self.app.pk):
                raise RuntimeError("a step that failed")
            self.assertIsNone(tenancy.bound())
            with tenancy.scoped(self.app_b.pk):
                self.assertEqual(
                    list(KnowledgeEntry.objects.values_list("pk", flat=True)), [self.entry_b.pk]
                )
            self.assertEqual(KnowledgeEntry.objects.count(), 3)

    def test_a_write_for_another_application_is_refused_even_by_its_twin(self):
        with self.as_runtime(), tenancy.scoped(self.app.pk):
            with self.assertRaises(DatabaseError), transaction.atomic():
                KnowledgeEntry.objects.filter(pk=self.entry.pk).update(application=self.app_b)
            self.assertEqual(
                KnowledgeEntry.objects.filter(title=TITLE).update(title="Moved"), 1
            )


class RuntimeRoleIsolationTests(SimpleTestCase):
    """The role production connects as, signed in through the ORM.

    Rows are committed - a second role cannot see a test's transaction - and
    removed afterwards. Needs the superuser the migrate step uses, to make the
    role, as `test_database_roles` does.
    """

    databases = {"default"}

    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("Row security is PostgreSQL's; SQLite has none.")
        with connection.cursor() as cursor:
            cursor.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
            if not cursor.fetchone()[0]:
                self.skipTest("Making the runtime role needs the superuser the migrate step uses.")
        self.role = f"test_runtime_{uuid.uuid4().hex[:12]}"
        self.password = secrets.token_urlsafe(24)
        database_roles.ensure(self.role, self.password)
        self.addCleanup(self.drop_role)
        self.made = []
        self.addCleanup(self.remove_rows)
        user = get_user_model().objects.create_user(f"iso-{uuid.uuid4().hex[:8]}")
        self.made.append(user)
        self.apps, self.entries = [], []
        for _ in range(2):
            org, app = tree("Refunds")
            self.made[:0] = [org]
            self.apps.append(app)
            self.entries.append(
                KnowledgeEntry.objects.create(
                    application=app, author=user, title=TITLE, content=TEXT, digest="twin"
                )
            )

    def remove_rows(self):
        tenancy.clear()
        ids = [app.pk for app in self.apps]
        KnowledgeEntry.objects.filter(application_id__in=ids).delete()
        Job.objects.filter(application_id__in=ids).delete()
        for app in self.apps:
            product = app.product
            portfolio = product.portfolio
            app.delete()
            product.delete()
            portfolio.delete()
        for row in self.made:
            row.delete()

    def drop_role(self):
        with connection.cursor() as cursor:
            cursor.execute(f'DROP OWNED BY "{self.role}"')
            cursor.execute(f'DROP ROLE "{self.role}"')

    @contextmanager
    def as_runtime_role(self):
        settings = connection.settings_dict
        before = settings["USER"], settings["PASSWORD"]
        connection.close()
        settings["USER"], settings["PASSWORD"] = self.role, self.password
        try:
            yield
        finally:
            tenancy.clear()
            connection.close()
            settings["USER"], settings["PASSWORD"] = before

    def test_it_reads_and_writes_only_the_bound_application(self):
        mine, theirs = self.apps
        with self.as_runtime_role():
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_user")
                self.assertEqual(cursor.fetchone()[0], self.role)
            self.assertEqual(
                KnowledgeEntry.objects.filter(application__in=self.apps).count(), 2
            )
            with tenancy.scoped(mine.pk):
                self.assertFalse(KnowledgeEntry.objects.filter(application=theirs).exists())
                with self.assertRaises(KnowledgeEntry.DoesNotExist):
                    KnowledgeEntry.objects.get(pk=self.entries[1].pk)
                self.assertEqual(
                    KnowledgeEntry.objects.filter(pk=self.entries[1].pk).update(title="x"), 0
                )
                with self.assertRaises(DatabaseError), transaction.atomic():
                    KnowledgeEntry.objects.create(
                        application=theirs, author_id=self.made[-1].pk, title="Planted",
                        content="planted", digest="planted",
                    )

    def test_a_reconnect_inside_a_bound_block_stays_bound(self):
        mine, theirs = self.apps
        with self.as_runtime_role(), tenancy.scoped(mine.pk):
            connection.close()
            # A new session: before `rebind` it read every application's rows.
            self.assertFalse(KnowledgeEntry.objects.filter(application=theirs).exists())
            self.assertTrue(KnowledgeEntry.objects.filter(application=mine).exists())

    def test_a_failed_step_leaves_the_session_unbound_for_the_next(self):
        mine, theirs = self.apps
        with self.as_runtime_role():
            with self.assertRaises(RuntimeError), tenancy.scoped(mine.pk):
                raise RuntimeError("a step that failed")
            self.assertTrue(KnowledgeEntry.objects.filter(application=theirs).exists())
            with tenancy.scoped(theirs.pk):
                self.assertFalse(KnowledgeEntry.objects.filter(application=mine).exists())
