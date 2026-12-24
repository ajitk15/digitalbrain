import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from platform_core.graph_ai import EXTRACTION_TIMEOUT
from platform_core.graphs import STALL_MINUTES, build_graph, process_next_graph, rebuild
from platform_core.models import (
    AIConfiguration,
    ApplicationGrant,
    Document,
    FeatureSwitch,
    GraphRevision,
    KnowledgeEntry,
    KnowledgeGraph,
)
from platform_core.workbench import add_knowledge

from . import test_documents


@override_settings(
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    DOCUMENT_AUTO_CONVERT=False,
)
class GraphTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)

    def source(self, content=None, app=None):
        return add_knowledge(
            self.owner,
            (app or self.app).pk,
            "Configuration",
            content or "| Node | Queue |\n| --- | --- |\n| NODE1 | Q1 |\n| NODE2 | Q1 |",
        )

    def test_tables_create_shared_values_and_evidenced_relationships(self):
        entry = self.source()
        data, quality = build_graph([entry], 1)
        self.assertEqual(quality["included_rows"], 2)
        self.assertEqual(quality["coverage_percent"], 100)
        self.assertEqual(quality["provenance_percent"], 100)
        shared = [n for n in data["nodes"] if n.get("field") == "Queue"]
        self.assertEqual(len(shared), 1)
        self.assertEqual(len([e for e in data["edges"] if e["target"] == shared[0]["id"]]), 2)
        self.assertTrue(all(e["knowledge_id"] == str(entry.pk) for e in data["edges"]))
        self.assertTrue(all(e["digest"] == entry.digest for e in data["edges"]))
        ids = {n["id"] for n in data["nodes"]}
        self.assertTrue(all(e["source"] in ids and e["target"] in ids for e in data["edges"]))

    @patch("platform_core.graphs.MAX_RECORDS_PER_SOURCE", 150)
    def test_quality_reports_missing_values_duplicate_rows_and_limits(self):
        entry = self.source("| Node | Queue |\n| --- | --- |\n" + "| N |  |\n" * 160)
        data, quality = build_graph([entry], 1)
        self.assertEqual(quality["table_rows"], 160)
        self.assertEqual(quality["included_rows"], 150)
        self.assertEqual(quality["duplicate_rows"], 159)
        self.assertEqual(quality["empty_cells"], 160)
        self.assertLess(quality["coverage_percent"], 100)
        self.assertEqual(quality["result"], "Needs attention")

    def test_graph_worker_builds_and_rebuilds_changed_sources(self):
        entry = self.source()
        self.assertTrue(process_next_graph())
        graph = KnowledgeGraph.objects.get(application=self.app)
        old_version = graph.version
        self.assertFalse(process_next_graph())
        entry.active = False
        entry.save()
        self.assertTrue(process_next_graph())
        graph.refresh_from_db()
        # No source left is nothing to build: no empty version is saved, and
        # the working graph is idle and empty rather than the old one.
        self.assertEqual(graph.version, old_version)
        self.assertEqual(GraphRevision.objects.filter(application=self.app).count(), 1)
        self.assertEqual((graph.status, graph.data), ("idle", {}))
        self.assertFalse(process_next_graph())

    def test_graph_page_has_view_and_quality_and_export_is_scoped(self):
        self.source()
        rebuild(self.app.pk)
        response = self.client.get(reverse("graph", args=[self.app.pk]))
        self.assertContains(response, 'id="graph-canvas"')
        self.assertContains(response, ">Quality</a>")
        # The quality view is identified by what it shows, not by a visible
        # heading repeating the tab above it - that heading is now carried in
        # the document outline for anyone navigating by heading and hidden from
        # everyone else.
        quality = self.client.get(reverse("graph", args=[self.app.pk]), {"tab": "quality"})
        self.assertContains(quality, 'class="quality-title"')
        self.assertContains(quality, "Links that quote their source")
        self.assertContains(quality, "Detailed checks")
        response = self.client.get(reverse("graph", args=[self.app.pk]), {"format": "json"})
        payload = json.loads(response.content)
        self.assertEqual(payload["application_id"], str(self.app.pk))
        self.assertEqual(payload["quality"]["table_rows"], 2)

    def test_the_canvas_is_given_the_graphify_themes(self):
        self.source()
        rebuild(self.app.pk)
        response = self.client.get(reverse("graph", args=[self.app.pk]))
        self.assertContains(response, 'id="knowledge-graph-themes"')

    def test_a_clustering_failure_still_draws_the_graph_coloured_by_kind(self):
        self.source()
        rebuild(self.app.pk)
        with patch("platform_core.graph_quality.node_themes", side_effect=RuntimeError):
            response = self.client.get(reverse("graph", args=[self.app.pk]))
        self.assertContains(response, 'id="graph-canvas"')
        self.assertNotContains(response, 'id="knowledge-graph-themes"')
        self.assertNotContains(response, 'id="graph-colour"')

    def test_stale_graph_is_not_exposed_after_source_removed(self):
        entry = self.source()
        rebuild(self.app.pk)
        entry.delete()
        response = self.client.get(reverse("graph", args=[self.app.pk]), {"format": "json"})
        self.assertEqual(response.status_code, 409)
        self.assertNotIn("NODE1", response.content.decode())
        response = self.client.get(reverse("graph", args=[self.app.pk]))
        self.assertNotContains(response, 'id="graph-canvas"')

    def test_other_application_and_platform_admin_cannot_read_graph(self):
        self.source()
        rebuild(self.app.pk)
        self.assertEqual(self.client.get(reverse("graph", args=[self.other.pk])).status_code, 404)
        self.client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(self.client.get(reverse("graph", args=[self.app.pk])).status_code, 404)

    def test_graph_feature_enforcement_and_revocation(self):
        self.source()
        rebuild(self.app.pk)
        FeatureSwitch.objects.create(key="knowledge", enabled=False)
        self.assertEqual(self.client.get(reverse("graph", args=[self.app.pk])).status_code, 403)
        FeatureSwitch.objects.all().delete()
        ApplicationGrant.objects.filter(application=self.app, user=self.owner).delete()
        self.assertEqual(self.client.get(reverse("graph", args=[self.app.pk])).status_code, 404)

    def test_application_values_never_merge_across_graphs(self):
        ApplicationGrant.objects.create(application=self.other, user=self.owner, role="owner")
        self.source()
        self.source("| Private |\n| --- |\n| FOREIGN |", self.other)
        rebuild(self.app.pk)
        graph = KnowledgeGraph.objects.get(application=self.app)
        self.assertNotIn("FOREIGN", json.dumps(graph.data))

    def test_untrusted_graph_text_is_safely_embedded(self):
        self.source("| Node |\n| --- |\n| </script><img src=x onerror=alert(1)> |")
        rebuild(self.app.pk)
        response = self.client.get(reverse("graph", args=[self.app.pk]))
        self.assertNotContains(response, "</script><img")
        self.assertContains(response, "\\u003C/script\\u003E")

    def test_prose_structure_is_not_presented_as_semantic_inference(self):
        entry = self.source("# Requirements\nRefunds need approval.")
        data, quality = build_graph([entry], 1)
        self.assertEqual({e["relation"] for e in data["edges"]}, {"contains section"})
        self.assertIn("Not measured", quality["semantic_accuracy"])

    def test_graph_scripts_allowed_without_inline_execution(self):
        self.source()
        rebuild(self.app.pk)
        response = self.client.get(reverse("graph", args=[self.app.pk]))
        policy = response["Content-Security-Policy"]
        self.assertIn("script-src 'self'", policy)
        self.assertNotIn("unsafe-inline", policy)
        self.assertNotIn("unsafe-eval", policy)
        self.assertContains(response, "/static/graph.js")

    def test_versions_are_saved_and_unchanged_rebuild_does_not_duplicate(self):
        from platform_core.models import GraphRevision

        self.source()
        rebuild(self.app.pk)
        first = GraphRevision.objects.get(application=self.app)
        original = json.dumps(first.data, sort_keys=True)
        rebuild(self.app.pk)
        self.assertEqual(GraphRevision.objects.count(), 1)
        self.source("# Additional source\nAnother requirement.")
        rebuild(self.app.pk)
        self.assertEqual(list(GraphRevision.objects.values_list("number", flat=True)), [2, 1])
        first.refresh_from_db()
        self.assertEqual(json.dumps(first.data, sort_keys=True), original)
        response = self.client.get(
            reverse("graph", args=[self.app.pk]), {"version": "1", "format": "json"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)["version_number"], 1)
        self.assertEqual(json.loads(response.content)["graph"], first.data)
        response = self.client.get(reverse("graph", args=[self.app.pk]), {"tab": "versions"})
        # Both rows are listed, and the newest carries the draft state on the
        # same chip as its number rather than in a pill beside it.
        self.assertContains(response, '<span class="version-chip">v1</span>')
        self.assertContains(
            response, '<span class="version-chip is-draft">v2<span class="state">Draft</span>'
        )

    def test_historical_graph_cannot_restore_deleted_source_content(self):
        entry = self.source()
        rebuild(self.app.pk)
        entry.delete()
        rebuild(self.app.pk)
        response = self.client.get(
            reverse("graph", args=[self.app.pk]), {"version": "1", "format": "json"}
        )
        self.assertEqual(response.status_code, 409)
        self.assertNotIn("NODE1", response.content.decode())
        response = self.client.get(reverse("graph", args=[self.app.pk]), {"version": "1"})
        self.assertContains(response, "source evidence is no longer available")
        self.assertNotContains(response, 'id="graph-canvas"')

    def test_version_lookup_is_application_scoped_and_validated(self):
        self.source()
        rebuild(self.app.pk)
        ApplicationGrant.objects.create(application=self.other, user=self.owner, role="owner")
        self.assertEqual(
            self.client.get(reverse("graph", args=[self.other.pk]), {"version": "1"}).status_code,
            404,
        )
        for value in ["abc", "-1", "9999999999999999"]:
            self.assertEqual(
                self.client.get(
                    reverse("graph", args=[self.app.pk]), {"version": value}
                ).status_code,
                400,
            )

    def test_one_knowledge_menu_with_sources_graph_quality_and_versions(self):
        self.source()
        rebuild(self.app.pk)
        response = self.client.get(reverse("graph", args=[self.app.pk]))
        self.assertNotContains(response, ">Graph &amp; quality</a>")
        self.assertContains(response, 'aria-label="Knowledge views"')
        for title in ["Graph", "Documents", "Quality", "Versions"]:
            self.assertContains(response, f">{title}</a>")


@override_settings(
    DOCUMENT_AUTO_CONVERT=False,
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class GraphRunTests(TestCase):
    """One run at a time, and never a paid call nobody asked for."""

    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        GraphTests.source(self)
        self.url = reverse("graph", args=[self.app.pk])
        AIConfiguration.objects.create(
            application=self.app,
            purpose="graph_generation",
            enabled=True,
            provider="claude",
            model="claude-sonnet-5",
            input_rate=Decimal("3"),
            output_rate=Decimal("15"),
            configured_by=self.owner,
        )

    def generate(self, choice="claude:claude-sonnet-5"):
        # The model is replaced in these tests, so the credential the button now
        # checks for is said to be there; the refusal is MissingCredentialTests'.
        with patch("platform_core.ai.credential_problem", return_value=None):
            return self.client.post(self.url, {"action": "generate", "model_choice": choice})

    def graph(self):
        return KnowledgeGraph.objects.get(application=self.app)

    def test_the_generate_popup_is_a_page_that_stands_on_its_own(self):
        """modal.js lifts <main> out of a real page, so this must be one.

        With JavaScript off the button is an ordinary link to an ordinary form;
        there is no fragment mode, and the POST is the same `queue_generation`
        the plain page used, so the two paths cannot diverge.
        """
        page = reverse("graph-generate", args=[self.app.pk])
        response = self.client.get(page)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "<main")
        self.assertContains(response, f'action="{page}"')
        self.assertContains(response, 'name="model_choice"')

        posted = self.client.post(page, {"action": "generate", "model_choice": "structural"})
        # A redirect is the contract for "accepted"; modal.js follows it.
        self.assertEqual(posted.status_code, 302)
        self.assertEqual(posted.headers["Location"], reverse("graph", args=[self.app.pk]))
        self.assertEqual(self.graph().status, "queued")
        # Structural asks for no model, so nothing can be billed for it.
        self.assertEqual(self.graph().requested_model, "")

    def test_a_viewer_cannot_reach_the_generate_page(self):
        self.client.force_login(self.viewer, backend="django.contrib.auth.backends.ModelBackend")
        for method in (self.client.get, self.client.post):
            with self.subTest(method=method.__name__):
                response = method(reverse("graph-generate", args=[self.app.pk]))
                self.assertEqual(response.status_code, 403)

    def test_the_graph_tab_names_what_answers_and_what_is_newest(self):
        from platform_core.models import GraphRevision

        rebuild(self.app.pk)
        revision = GraphRevision.objects.filter(application=self.app).first()
        revision.published_at = timezone.now()
        revision.published_by = self.owner
        revision.save(update_fields=["published_at", "published_by"])
        body = self.client.get(self.url).content.decode()
        self.assertIn(f"Published <strong>v{revision.number}</strong>", body)
        self.assertIn(f"Latest <strong>v{revision.number}</strong>", body)

    def test_a_second_generation_is_refused_while_one_is_running(self):
        self.generate()
        first = self.graph()
        self.assertEqual(first.status, "queued")
        self.generate("claude:claude-opus-5")
        second = self.graph()
        # The live run keeps its own model and its own start time.
        self.assertEqual(second.requested_model, "claude-sonnet-5")
        self.assertEqual(second.started_at, first.started_at)

    def test_retry_is_refused_while_the_run_is_still_live(self):
        self.generate()
        KnowledgeGraph.objects.filter(application=self.app).update(status="building")
        self.client.post(self.url, {"action": "retry"})
        self.assertEqual(self.graph().status, "building")

    def test_a_stalled_run_can_be_retried_so_a_crash_cannot_wedge_it(self):
        self.generate()
        KnowledgeGraph.objects.filter(application=self.app).update(
            status="building", updated_at=timezone.now() - timedelta(minutes=STALL_MINUTES + 1)
        )
        self.client.post(self.url, {"action": "retry"})
        self.assertEqual(self.graph().status, "queued")

    def test_a_failed_paid_run_is_not_repeated_when_sources_change(self):
        """The invariant: only a run someone queued may spend money."""
        self.generate()
        with patch("platform_core.graph_ai.enrich_graph", side_effect=RuntimeError("provider")):
            with self.assertRaises(RuntimeError):
                rebuild(self.app.pk)
        self.assertEqual(self.graph().status, "failed")
        # A source changes, so the worker rebuilds - carrying forward what is
        # cached, with no AI call.
        GraphTests.source(self, "# Another\nA second requirement.")
        with patch("platform_core.ai.invoke_ai") as invoke:
            rebuild(self.app.pk)
        invoke.assert_not_called()
        self.assertEqual(self.graph().requested_model, "")

    def test_an_explicit_retry_does_repeat_the_requested_model(self):
        self.generate()
        with patch("platform_core.graph_ai.enrich_graph", side_effect=RuntimeError("provider")):
            with self.assertRaises(RuntimeError):
                rebuild(self.app.pk)
        self.client.post(self.url, {"action": "retry"})
        self.assertEqual(self.graph().status, "queued")
        self.assertEqual(self.graph().requested_model, "claude-sonnet-5")

    def test_the_page_reports_the_stage_the_run_is_actually_in(self):
        self.generate()
        KnowledgeGraph.objects.filter(application=self.app).update(
            status="building", stage="Extracting relationships with claude-sonnet-5"
        )
        response = self.client.get(self.url)
        self.assertContains(response, "Extracting relationships with claude-sonnet-5")
        self.assertContains(response, 'data-live="graph-run" data-live-pending')
        # No button that would start a second paid run while this one is live.
        self.assertNotContains(response, 'value="retry"')

    def running(self, step, **figures):
        KnowledgeGraph.objects.filter(application=self.app).update(
            status="building", stage="Working", progress={"step": step, **figures}
        )
        return self.client.get(self.url)

    def test_the_run_card_shows_what_was_counted(self):
        self.generate()
        response = self.running("extract", to_read=8, read=3, found=21, reused=5, later=2)
        self.assertContains(response, '<progress value="3" max="8"')
        self.assertContains(response, "reading number 4 now")
        self.assertContains(response, "Step 2 of 3")
        for label, value in (
            ("Relationships proposed", 21), ("Already read, no charge", 5),
            ("Left for a later run", 2),
        ):
            self.assertContains(response, f"<dt>{label}</dt><dd>{value}</dd>")
        # Read to the end, and saving: nothing is being read any more.
        response = self.running("save", to_read=8, read=8)
        self.assertContains(response, "Step 3 of 3")
        self.assertNotContains(response, "reading number")

    def test_a_queued_run_never_shows_the_last_runs_figures(self):
        self.generate()
        KnowledgeGraph.objects.filter(application=self.app).update(
            progress={"step": "save", "to_read": 8, "read": 8}
        )
        response = self.client.get(self.url)
        self.assertContains(response, "It starts once the worker is free")
        self.assertNotContains(response, "<progress value=\"8\"")

    def test_somebody_with_hidden_sources_is_told_the_step_and_no_figures(self):
        self.generate()
        entry = KnowledgeEntry.objects.filter(application=self.app).first()
        KnowledgeEntry.objects.filter(pk=entry.pk).update(
            access_principals=[], access_checked_at=timezone.now()
        )
        response = self.running("extract", to_read=8, read=3, found=21)
        self.assertContains(response, "Step 2 of 3")
        self.assertNotContains(response, "Relationships proposed")
        self.assertNotContains(response, "of 8")

    def test_a_regenerate_keeps_the_last_good_graph_on_screen(self):
        """Requesting a rebuild must not blank the workspace, or a failure strands you."""
        from platform_core.models import GraphRevision

        rebuild(self.app.pk)
        revision = GraphRevision.objects.get(application=self.app)
        revision.published_at = timezone.now()
        revision.save(update_fields=["published_at"])
        self.generate()
        response = self.client.get(self.url)
        # The run is reported in a banner...
        self.assertContains(response, "graph-run")
        self.assertContains(response, "claude-sonnet-5")
        # ...and the published graph is still rendered beneath it, not replaced.
        self.assertContains(response, 'id="graph-canvas"')
        self.assertContains(response, "latest available version")
        self.assertNotContains(response, "return to current")

    def test_a_failed_run_still_shows_the_previous_version_and_offers_retry(self):
        from platform_core.models import GraphRevision

        rebuild(self.app.pk)
        GraphRevision.objects.filter(application=self.app).update(published_at=timezone.now())
        self.generate()
        KnowledgeGraph.objects.filter(application=self.app).update(
            status="failed", started_at=timezone.now() - timedelta(minutes=STALL_MINUTES + 1)
        )
        response = self.client.get(self.url)
        self.assertContains(response, "The last graph generation failed")
        self.assertContains(response, "nothing was lost")
        self.assertContains(response, 'value="retry"')
        self.assertContains(response, 'id="graph-canvas"')

    def test_a_failure_says_what_to_do_about_it(self):
        """"It failed" is not actionable; the reason is recorded and shown."""
        from django.core.exceptions import ValidationError as Invalid

        self.generate()
        with patch(
            "platform_core.graph_ai.enrich_graph",
            side_effect=Invalid("Claude rejected the credentials for this application."),
        ):
            with self.assertRaises(Invalid):
                rebuild(self.app.pk)
        self.assertIn("rejected the credentials", self.graph().failure_reason)
        KnowledgeGraph.objects.filter(application=self.app).update(
            started_at=timezone.now() - timedelta(minutes=STALL_MINUTES + 1)
        )
        self.assertContains(self.client.get(self.url), "rejected the credentials")

    def test_an_internal_fault_is_not_echoed_to_the_page(self):
        self.generate()
        with patch(
            "platform_core.graph_ai.enrich_graph", side_effect=RuntimeError("/srv/secret/path")
        ):
            with self.assertRaises(RuntimeError):
                rebuild(self.app.pk)
        reason = self.graph().failure_reason
        self.assertNotIn("/srv/secret/path", reason)
        self.assertIn("stopped unexpectedly", reason)

    def test_a_missing_credential_is_said_plainly_not_as_a_fault(self):
        from platform_core.ai import MissingCredential, missing_credential_message

        self.generate()
        with patch(
            "platform_core.graph_ai.enrich_graph",
            side_effect=MissingCredential(missing_credential_message("claude")),
        ):
            with self.assertRaises(MissingCredential):
                rebuild(self.app.pk)
        reason = self.graph().failure_reason
        self.assertIn("no Claude credential", reason)
        self.assertNotIn("unexpectedly", reason)

    def test_generate_with_an_unreachable_model_is_refused_and_queues_nothing(self):
        response = self.client.post(
            self.url, {"action": "generate", "model_choice": "claude:claude-sonnet-5"}, follow=True
        )
        self.assertContains(response, "no Claude credential")
        queued = KnowledgeGraph.objects.filter(application=self.app, status="queued")
        self.assertFalse(queued.exists())
        # Structure alone needs no credential, so it is still offered and taken.
        self.generate("structural")
        self.assertEqual(self.graph().status, "queued")

    def test_the_form_selects_structural_when_the_saved_model_cannot_be_reached(self):
        page = reverse("graph-generate", args=[self.app.pk])
        self.assertContains(
            self.client.get(page), '<option value="structural" selected>', html=False
        )
        with patch("platform_core.ai.credential_problem", return_value=None):
            reachable = self.client.get(page)
        self.assertContains(reachable, '<option value="claude:claude-sonnet-5" selected>')
        self.assertNotContains(reachable, '<option value="structural" selected>')

    def test_the_stall_window_outlasts_several_touches(self):
        """A window one late touch could cross would re-offer Retry mid-run and bill twice."""
        from platform_core.graphs import KEEPALIVE_SECONDS

        self.assertGreaterEqual(STALL_MINUTES * 60, 4 * KEEPALIVE_SECONDS)
        # And it no longer waits out a whole extraction timeout after a crash.
        self.assertLess(STALL_MINUTES * 60, EXTRACTION_TIMEOUT)

    def test_a_running_build_keeps_its_own_row_alive(self):
        """Touched through the opaque provider call, so only a stopped worker ages."""
        touched = []

        class Recorder:
            def __init__(self, rows, every):
                touched.append((rows, every))

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        self.generate()
        with (
            patch("platform_core.keepalive.KeepAlive", Recorder),
            patch("platform_core.graph_ai.enrich_graph", side_effect=lambda *a, **k: a[3:5]),
        ):
            rebuild(self.app.pk)
        (rows, every), = touched
        self.assertEqual(rows.model, KnowledgeGraph)
        # Its own claim only: nothing after it is saved, failed or stopped.
        self.assertIn("status", str(rows.query))
        self.assertIn("fingerprint", str(rows.query))

    def test_stop_ends_a_run_between_calls_and_saves_nothing(self):
        from platform_core.graphs import stop_generation
        from platform_core.models import AuditEvent

        self.generate()
        calls = []

        def answer(app_id, config, citation, domain=None):
            calls.append(citation["id"])
            stop_generation(self.owner, self.app)
            return []

        with patch("platform_core.graph_ai.extract_relationships", side_effect=answer):
            self.assertTrue(rebuild(self.app.pk))
        graph = self.graph()
        self.assertEqual(graph.status, "failed")
        self.assertIn("Stopped by owner", graph.failure_reason)
        self.assertEqual(len(calls), 1)
        self.assertFalse(GraphRevision.objects.filter(application=self.app).exists())
        self.assertTrue(AuditEvent.objects.filter(action="graph.generation_stopped").exists())

    def test_the_run_card_offers_stop_to_writers_only(self):
        self.generate()
        self.assertContains(self.client.get(self.url), 'value="stop"')
        response = self.client.post(self.url, {"action": "stop"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.graph().status, "failed")
        self.client.force_login(self.viewer, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(self.client.post(self.url, {"action": "stop"}).status_code, 403)

    def test_a_long_running_extraction_is_not_mistaken_for_a_stall(self):
        self.generate()
        # Its keep-alive touched it half a minute ago, an hour into its call.
        KnowledgeGraph.objects.filter(application=self.app).update(
            status="building",
            stage="Extracting relationships with claude-sonnet-5",
            started_at=timezone.now() - timedelta(hours=1),
            updated_at=timezone.now() - timedelta(seconds=30),
        )
        response = self.client.get(self.url)
        # Still reported as running, with no control that would start a second run.
        self.assertContains(response, "Extracting relationships")
        self.assertNotContains(response, 'value="retry"')

class ProviderDiagnosisTests(SimpleTestCase):
    """A failure category is safe to show; the provider's own text is not."""

    def diagnose(self, failure):
        from platform_core.claude_agents import diagnosis

        return diagnosis(failure)

    def test_an_expired_login_is_named_as_such(self):
        from claude_agent_sdk._errors import ResultError

        message = self.diagnose(
            ResultError("Failed to authenticate: OAuth session expired and could not be refreshed")
        )
        self.assertIn("claude /login", message)
        # The provider's own wording never reaches the user.
        self.assertNotIn("OAuth session expired", message)

    def test_a_timeout_says_so(self):
        self.assertIn("did not respond in time", self.diagnose(TimeoutError("timed out")))

    def test_anything_unrecognised_falls_back_to_the_generic_message(self):
        self.assertIn("response unavailable", self.diagnose(ValueError("weird internal state")))


@override_settings(
    DOCUMENT_AUTO_CONVERT=False,
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class IntakeSettlingTests(TestCase):
    """One import, one version.

    The graph worker waited only for documents that were `queued` or
    `converting`. A link import creates them all as `pending` and downloads them
    one at a time, so between each conversion nothing was in either of those two
    states and the worker rebuilt. Twenty-seven files produced twenty-four saved
    versions - every one of them a full graph build, and every one of them a row
    somebody has to look past to find the version they published.
    """

    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        add_knowledge(
            self.owner,
            self.app.pk,
            "Configuration",
            "| Node | Queue |\n| --- | --- |\n| NODE1 | Q1 |",
        )

    def waiting(self, status):
        return Document.objects.create(
            application=self.app,
            uploaded_by=self.owner,
            name=f"waiting-{status}.md",
            size=1,
            sha256=status.ljust(64, "0"),
            status=status,
            origin="github",
        )

    def revisions(self):
        return GraphRevision.objects.filter(application=self.app).count()

    def test_a_document_waiting_to_download_holds_the_rebuild(self):
        """`pending` is the state most of a link import sits in."""
        self.waiting("pending")
        self.assertFalse(process_next_graph())
        self.assertEqual(self.revisions(), 0)

    def test_a_document_downloading_holds_the_rebuild(self):
        self.waiting("fetching")
        self.assertFalse(process_next_graph())
        self.assertEqual(self.revisions(), 0)

    def test_a_document_converting_still_holds_the_rebuild(self):
        self.waiting("converting")
        self.assertFalse(process_next_graph())
        self.assertEqual(self.revisions(), 0)

    def test_the_batch_produces_one_version_once_it_settles(self):
        documents = [self.waiting(status) for status in ("pending", "pending", "fetching")]
        for _ in range(3):
            self.assertFalse(process_next_graph())
        self.assertEqual(self.revisions(), 0)
        # The batch finishes: every row leaves the in-flight set.
        Document.objects.filter(pk__in=[d.pk for d in documents]).update(status="ready")
        self.assertTrue(process_next_graph())
        self.assertEqual(self.revisions(), 1)

    def test_a_terminal_document_never_holds_the_rebuild(self):
        """A failed download must not block the graph for ever."""
        for status in ("failed", "rejected", "deleted"):
            with self.subTest(status=status):
                self.assertNotIn(status, Document.IN_FLIGHT)

    def test_every_in_flight_state_is_one_intake_moves_out_of(self):
        """The guard is only safe because each of these states is transient."""
        self.assertEqual(Document.IN_FLIGHT, ("pending", "fetching", "queued", "converting"))
