"""`manage.py verify_restore`: a restored database checked, and compared with its source."""

import json
import tempfile
from contextlib import contextmanager
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, transaction
from django.test import TestCase, skipUnlessDBFeature

from platform_core import originals, partitions, restore_check
from platform_core.models import Document, Job, KnowledgeEntry, LearningCandidate
from platform_core.workbench import add_knowledge

from . import test_documents

SECRET_TITLE = "Refund window for the Northstar pilot"


class RestoreCheckTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        # What every deploy does as the owner (apply_migrations): the test
        # database is made by migrate alone, with fewer months made ahead.
        partitions.ensure()
        self.entry = add_knowledge(self.owner, self.app.pk, SECRET_TITLE, "Thirty days.")
        self.assertEqual(test_documents.DocumentTests.upload(self).status_code, 302)
        self.document = Document.objects.get()

    def by_key(self, **options):
        return {check.key: check for check in restore_check.checks(**options)}

    def test_a_sound_database_passes_every_check(self):
        found = self.by_key()
        expected = {
            "migrations", "schema", "source_digests", "graph_rows", "published", "originals",
            "derived_audiences",
        }
        if connection.vendor == "postgresql":
            expected.add("partitions")
        self.assertEqual(set(found), expected)
        for check in found.values():
            self.assertTrue(check.ok, check.detail)
        self.assertEqual(found["originals"].counts["originals"], 1)

    def sql(self, *statements):
        with connection.cursor() as cursor:
            for statement in statements:
                cursor.execute(statement)

    def test_an_index_the_restore_left_out_is_named_and_counted(self):
        """D4: pg_restore carries on past an index it could not build, and every
        row count and digest still matches."""
        before = restore_check.manifest()
        name = "job_one_queued_per_key"  # Two jobs for one change, where it is gone.
        self.assertIn(name, {one.name for one in Job._meta.constraints})
        self.sql(f"DROP INDEX {name}")
        check = self.by_key()["schema"]
        self.assertFalse(check.ok)
        self.assertIn(name, check.detail)
        self.assertEqual(check.counts["missing"], 1)
        said = restore_check.compare(before, restore_check.figures())
        self.assertEqual([line.split(":")[0] for line in said], ["indexes"])

    def test_a_manifest_from_before_indexes_were_counted_still_compares(self):
        before = restore_check.manifest()
        del before["figures"]["counts"]["indexes"]
        self.assertEqual(restore_check.compare(before, restore_check.figures()), [])

    @skipUnlessDBFeature("has_select_for_update_skip_locked")
    def test_row_security_the_restore_left_off_is_found(self):
        """On PostgreSQL: the second layer is gone, and nothing on a page shows it."""
        table = LearningCandidate._meta.db_table
        for statement in (
            f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY",
            f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY",
            f"DROP POLICY digitalbrain_tenant ON {table}",
        ):
            with self.subTest(statement), transaction.atomic():
                self.sql(statement)
                check = self.by_key()["schema"]
                self.assertFalse(check.ok)
                self.assertEqual(check.counts["unsecured"], 1)
                self.assertIn(table, check.detail)
                transaction.set_rollback(True)

    @skipUnlessDBFeature("has_select_for_update_skip_locked")
    def test_an_index_whose_build_failed_is_not_one(self):
        # PostgreSQL keeps one made ON ONLY a partitioned table as not yet built.
        self.sql("CREATE TABLE half (at int) PARTITION BY RANGE (at)",
                 "CREATE TABLE half_1 PARTITION OF half FOR VALUES FROM (0) TO (9)",
                 "CREATE INDEX half_built ON ONLY half (at)")
        check = self.by_key()["schema"]
        self.assertFalse(check.ok)
        self.assertEqual(check.counts["invalid"], 1)
        self.assertIn("1 not built (half_built)", check.detail)

    def test_a_source_whose_text_no_longer_matches_its_digest_fails(self):
        KnowledgeEntry.objects.filter(pk=self.entry.pk).update(content="Sixty days.")
        check = self.by_key()["source_digests"]
        self.assertFalse(check.ok)
        self.assertEqual(check.counts["wrong"], 1)

    def test_an_original_changed_or_missing_fails_and_a_silent_store_is_not_missing(self):
        path = originals.DISK.path(self.app, self.document.pk)
        Path(path).write_bytes(b"not what was uploaded")
        self.assertEqual(self.by_key()["originals"].counts["wrong"], 1)
        Path(path).unlink()
        self.assertEqual(self.by_key()["originals"].counts["missing"], 1)

        class Silent:
            def exists(self, app, document_id):
                raise originals.StoreUnavailable("not answering")

        originals.use(Silent())
        self.addCleanup(originals.use, None)
        check = self.by_key()["originals"]
        self.assertFalse(check.ok)
        self.assertEqual((check.counts["unanswered"], check.counts["missing"]), (1, 0))
        # And skipped when asked, since a bucket can be large.
        self.assertNotIn("originals", self.by_key(originals=False))

    def test_a_manifest_holds_numbers_and_fingerprints_never_text(self):
        written = json.dumps(restore_check.manifest())
        self.assertNotIn(SECRET_TITLE, written)
        self.assertNotIn("Thirty days", written)
        self.assertNotIn(self.document.name, written)
        self.assertNotIn(self.owner.username, written)

    def test_a_restore_holding_everything_compares_equal_and_a_loss_is_named(self):
        before = restore_check.manifest()
        self.assertEqual(restore_check.compare(before, restore_check.figures()), [])
        KnowledgeEntry.objects.filter(pk=self.entry.pk).update(active=False)
        said = restore_check.compare(before, restore_check.figures())
        self.assertIn("sources_active: 0, was 1", said)
        self.assertTrue([line for line in said if line.startswith("sources are not the same")])
        stale = {**before, "manifest_version": restore_check.MANIFEST_VERSION + 1}
        self.assertIn("record a new one", restore_check.compare(stale, restore_check.figures())[0])

    def test_fewer_unreadable_secrets_is_not_a_difference_more_is(self):
        before = restore_check.manifest()
        now = restore_check.figures()
        now["counts"]["credentials_unreadable"] = before["figures"]["counts"][
            "credentials_unreadable"
        ] + 1
        self.assertTrue(restore_check.compare(before, now))
        now["counts"]["credentials_unreadable"] = 0
        before["figures"]["counts"]["credentials_unreadable"] = 1
        self.assertEqual(restore_check.compare(before, now), [])

    @contextmanager
    def folder(self):
        with tempfile.TemporaryDirectory() as folder:
            yield Path(folder)

    def test_the_command_records_compares_and_fails_on_a_difference(self):
        with self.folder() as folder:
            manifest = folder / "manifest.json"
            call_command("verify_restore", record=str(manifest), stdout=StringIO())
            with self.assertRaisesMessage(CommandError, "never written over"):
                call_command("verify_restore", record=str(manifest), stdout=StringIO())
            out = StringIO()
            call_command("verify_restore", compare=str(manifest), stdout=out)
            self.assertIn("Holds everything the manifest", out.getvalue())
            self.assertIn("Elapsed:", out.getvalue())
            self.assertIn("Recovered data point", out.getvalue())
            KnowledgeEntry.objects.filter(pk=self.entry.pk).delete()
            out = StringIO()
            with self.assertRaisesMessage(CommandError, "not whole"):
                call_command("verify_restore", compare=str(manifest), stdout=out)
            self.assertIn("sources_active: 0, was 1", out.getvalue())
            out = StringIO()
            with self.assertRaises(CommandError):
                call_command("verify_restore", compare=str(manifest), as_json=True, stdout=out)
            report = json.loads(out.getvalue())
            self.assertFalse(report["ok"])
            self.assertIn("elapsed_seconds", report)

    def test_held_work_is_reported_not_judged(self):
        from datetime import timedelta

        from django.utils import timezone

        from platform_core.models import Job

        Job.objects.create(
            kind="graph_refresh", lane="graph", key="probe", status="running",
            run_after=timezone.now(), lease_expires_at=timezone.now() - timedelta(minutes=1),
        )
        work = restore_check.queued_work()
        self.assertEqual(work["held_by_a_stopped_process"], 1)
        report = restore_check.run()
        self.assertTrue(report["ok"], report)

    def test_a_check_that_left_something_out_says_so(self):
        """Sound by itself, and silent on whether anything was lost or the files are there."""
        before = restore_check.manifest()
        for options, complete in (
            ({"before": before}, True), ({}, False), ({"before": before, "originals": False}, False)
        ):
            with self.subTest(options=options):
                report = restore_check.run(**options)
                self.assertEqual((report["ok"], report["complete"]), (True, complete))
