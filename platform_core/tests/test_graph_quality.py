from types import SimpleNamespace

from django.test import SimpleTestCase

from platform_core.graph_quality import (
    at_a_glance,
    components,
    cross_document_links,
    document_share,
    health_report,
    node_themes,
    notes,
    provenance_bands,
    quality_overview,
    themes,
)


def node(node_id, kind="record", knowledge_id="doc-a"):
    return {"id": node_id, "kind": kind, "label": node_id, "knowledge_id": knowledge_id}


def edge(source, target, knowledge_id="doc-a", **extra):
    return {
        "source": source,
        "target": target,
        "relation": "contains",
        "knowledge_id": knowledge_id,
        "evidence": "a quoted line",
        **extra,
    }


class ComponentTests(SimpleTestCase):
    def test_an_empty_graph_has_no_components(self):
        self.assertEqual(components([], []), (0, 0))

    def test_unconnected_nodes_are_each_their_own_component(self):
        self.assertEqual(components([node("a"), node("b"), node("c")], []), (3, 1))

    def test_a_connected_chain_is_one_component(self):
        nodes = [node("a"), node("b"), node("c")]
        self.assertEqual(components(nodes, [edge("a", "b"), edge("b", "c")]), (1, 3))

    def test_two_clusters_report_the_larger_one(self):
        nodes = [node(x) for x in "abcde"]
        edges = [edge("a", "b"), edge("b", "c"), edge("d", "e")]
        self.assertEqual(components(nodes, edges), (2, 3))

    def test_edges_pointing_at_missing_nodes_are_ignored(self):
        """A revision can outlive nodes its edges referenced."""
        self.assertEqual(components([node("a")], [edge("a", "ghost")]), (1, 1))


class CrossDocumentTests(SimpleTestCase):
    def test_a_value_node_reached_from_two_documents_counts_once(self):
        nodes = [
            node("r1", knowledge_id="doc-a"),
            node("r2", knowledge_id="doc-b"),
            node("shared", kind="value", knowledge_id=None),
        ]
        edges = [edge("r1", "shared", "doc-a"), edge("r2", "shared", "doc-b")]
        self.assertEqual(cross_document_links(nodes, edges), 1)

    def test_a_value_node_reached_from_one_document_does_not_count(self):
        nodes = [node("r1"), node("shared", kind="value", knowledge_id=None)]
        self.assertEqual(cross_document_links(nodes, [edge("r1", "shared", "doc-a")]), 0)

    def test_document_owned_nodes_are_never_cross_document(self):
        """Only unattributed nodes can join documents; owned ones belong to one."""
        nodes = [node("r1", knowledge_id="doc-a"), node("r2", knowledge_id="doc-b")]
        edges = [edge("r1", "r2", "doc-a"), edge("r1", "r2", "doc-b")]
        self.assertEqual(cross_document_links(nodes, edges), 0)


class ProvenanceTests(SimpleTestCase):
    def test_bands_split_extracted_inferred_and_unquoted(self):
        edges = [
            edge("a", "b"),
            edge("c", "d", inferred=True),
            edge("e", "f", evidence=""),
        ]
        bands = provenance_bands(edges)
        self.assertEqual(
            {k: bands[k] for k in ("extracted", "inferred", "unquoted", "total")},
            {"extracted": 1, "inferred": 1, "unquoted": 1, "total": 3},
        )
        # Percentages are precomputed because CSP forbids inline style widths.
        self.assertEqual(bands["extracted_pct"], 33)

    def test_an_empty_graph_reports_zeroes_not_an_error(self):
        bands = provenance_bands([])
        self.assertEqual(
            {k: bands[k] for k in ("extracted", "inferred", "unquoted", "total")},
            {"extracted": 0, "inferred": 0, "unquoted": 0, "total": 0},
        )
        self.assertEqual(bands["extracted_pct"], 0)


class DocumentShareTests(SimpleTestCase):
    def test_shares_are_ordered_and_total_one_hundred(self):
        data = {
            "nodes": [
                node("a", knowledge_id="doc-a"),
                node("b", knowledge_id="doc-b"),
                node("c", knowledge_id="doc-b"),
                node("v", kind="value", knowledge_id=None),
            ],
            "sources": [{"id": "doc-a", "title": "A.csv"}, {"id": "doc-b", "title": "B.csv"}],
        }
        rows = document_share(data)
        self.assertEqual([r["title"] for r in rows], ["B.csv", "A.csv"])
        # Unattributed shared nodes are excluded, so shares total the attributed set.
        self.assertEqual(sum(r["percent"] for r in rows), 100.0)

    def test_a_source_missing_from_the_snapshot_is_labelled_not_dropped(self):
        data = {"nodes": [node("a", knowledge_id="gone")], "sources": []}
        self.assertEqual(document_share(data)[0]["title"], "Removed source")


class HealthReportTests(SimpleTestCase):
    def healthy(self):
        nodes = [node(x) for x in "abcd"]
        edges = [edge("a", "b"), edge("b", "c"), edge("c", "d")]
        return {"nodes": nodes, "edges": edges, "sources": [{"id": "doc-a", "title": "A"}]}

    def test_a_connected_evidenced_graph_grades_good(self):
        report = health_report(self.healthy(), {"nodes": 4, "edges": 3, "isolated_nodes": 0})
        self.assertEqual(report["grade"], "Good")
        self.assertEqual(report["issues"], [])
        self.assertEqual(report["components"], 1)
        self.assertEqual(report["evidence_percent"], 100.0)

    def test_orphans_above_the_threshold_are_reported(self):
        data = self.healthy()
        data["nodes"].extend(node(x) for x in "efgh")
        report = health_report(data, {"nodes": 8, "edges": 3, "isolated_nodes": 4})
        self.assertNotEqual(report["grade"], "Good")
        self.assertTrue(any("orphans" in issue for issue in report["issues"]))
        self.assertEqual(report["orphan_percent"], 50.0)

    def test_fragmentation_is_reported_with_the_largest_share(self):
        nodes = [node(str(i)) for i in range(40)]
        report = health_report({"nodes": nodes, "edges": []}, {"nodes": 40, "edges": 0})
        self.assertEqual(report["grade"], "Poor")
        self.assertTrue(any("fragmented" in issue for issue in report["issues"]))

    def test_unquoted_relationships_are_surfaced(self):
        data = self.healthy()
        data["edges"].append(edge("a", "d", evidence=""))
        report = health_report(data, {"nodes": 4, "edges": 4, "isolated_nodes": 0})
        self.assertTrue(any("quote" in issue for issue in report["issues"]))
        self.assertEqual(report["bands"]["unquoted"], 1)

    def test_the_saved_orphan_count_is_reused_not_recomputed(self):
        """The panel must never contradict the warning list beside it."""
        report = health_report(self.healthy(), {"nodes": 4, "edges": 3, "isolated_nodes": 9})
        self.assertEqual(report["orphans"], 9)

    def test_an_empty_graph_does_not_divide_by_zero(self):
        report = health_report({"nodes": [], "edges": [], "sources": []}, {})
        self.assertEqual(report["nodes"], 0)
        self.assertEqual(report["orphan_percent"], 0.0)
        self.assertEqual(report["evidence_percent"], 0.0)
        self.assertEqual(report["documents"], [])

    def test_inferred_relationships_still_count_as_evidenced(self):
        """AI edges are quote-verified before storage; they are not low-confidence."""
        data = self.healthy()
        data["edges"] = [edge("a", "b", inferred=True), edge("b", "c", inferred=True)]
        report = health_report(data, {"nodes": 4, "edges": 2, "isolated_nodes": 0})
        self.assertEqual(report["evidence_percent"], 100.0)
        self.assertEqual(report["bands"]["inferred"], 2)


class ThemeTests(SimpleTestCase):
    """Leiden clusters from Graphify, named after a real node, never invented."""

    def two_topics(self):
        # Two dense groups of five, joined by one bridge.
        nodes, edges = [], []
        for topic, document in (("billing", "doc-a"), ("auth", "doc-b")):
            members = [f"{topic}-{i}" for i in range(5)]
            nodes += [node(member, knowledge_id=document) for member in members]
            edges += [
                edge(left, right, knowledge_id=document)
                for i, left in enumerate(members)
                for right in members[i + 1 :]
            ]
            # One node every other member points at, so the theme has a clear hub.
            nodes.append(node(topic, kind="value", knowledge_id=None))
            edges += [edge(member, topic, knowledge_id=document) for member in members]
        edges.append(edge("billing", "auth"))
        return nodes, edges

    def test_dense_groups_become_themes_named_after_their_hub(self):
        found = themes(*self.two_topics())
        self.assertEqual(found["count"], 2)
        labels = {row["label"] for row in found["rows"]}
        self.assertEqual(labels, {"billing", "auth"})
        for row in found["rows"]:
            self.assertEqual(row["nodes"], 6)
            self.assertEqual(row["documents"], 1)
            self.assertEqual(row["percent"], 50.0)
            self.assertEqual(row["cohesion"], 100)

    def test_the_same_graph_gives_the_same_themes(self):
        self.assertEqual(themes(*self.two_topics()), themes(*self.two_topics()))

    def test_stray_pairs_and_an_unlinked_graph_are_not_themes(self):
        self.assertEqual(
            themes([node("a"), node("b")], []), {"count": 0, "rows": [], "joining": [], "single": 0}
        )
        found = themes([node("a"), node("b")], [edge("a", "b")])
        self.assertEqual(found["count"], 0)

    def test_the_health_report_carries_themes_without_changing_the_grade(self):
        nodes, edges = self.two_topics()
        report = health_report({"nodes": nodes, "edges": edges}, {})
        self.assertEqual(report["themes"]["count"], 2)
        self.assertEqual(report["grade"], "Good")

    def test_the_canvas_gets_the_same_themes_in_the_same_order(self):
        """Colour 1 on the graph is row 1 in the Quality table, or the legend lies."""
        nodes, edges = self.two_topics()
        table = themes(nodes, edges)["rows"]
        canvas = node_themes({"nodes": nodes, "edges": edges})
        self.assertEqual([t["label"] for t in canvas["themes"]], [r["label"] for r in table])
        for index, row in enumerate(table):
            members = {k for k, v in canvas["membership"].items() if v == index}
            self.assertEqual(len(members), row["nodes"])
            self.assertIn(row["label"], members)

    def test_a_node_in_no_theme_has_no_membership(self):
        found = node_themes({"nodes": [node("a"), node("b")], "edges": [edge("a", "b")]})
        self.assertEqual(found, {"themes": [], "membership": {}})

    def test_a_clustering_failure_hides_the_themes_not_the_panel(self):
        from unittest.mock import patch

        with patch("platform_core.graph_quality.themes", side_effect=RuntimeError):
            report = health_report({"nodes": [node("a")], "edges": []}, {})
        self.assertIsNone(report["themes"])
        self.assertEqual(report["nodes"], 1)


    def render_quality(self, report):
        import uuid

        from django.template.loader import render_to_string

        cards = at_a_glance(report, {"processed_sources": 2}, 2)
        return render_to_string(
            "_kb_quality.html",
            {
                "health": report,
                "glance": cards,
                "quality_summary": quality_overview(report, cards),
                "graph": {"quality": {}},
                "application": SimpleNamespace(pk=uuid.uuid4()),
                "grant": SimpleNamespace(role="owner"),
                "can_write": True,
            },
        )

    def test_the_quality_panel_lists_the_themes_that_join_sources(self):
        nodes, edges = self.two_topics()
        # Billing spans two documents, auth stays inside one.
        for item in nodes + edges:
            if str(item.get("id", item.get("source", ""))).startswith("billing-3"):
                item["knowledge_id"] = "doc-c"
        report = health_report({"nodes": nodes, "edges": edges}, {})
        html = self.render_quality(report)
        self.assertIn("Themes that join sources", html)
        joining = report["themes"]["joining"]
        self.assertTrue(joining)
        self.assertIn(f'{joining[0]["label"]}</td>', html)
        # A theme keeps its rank's colour, the colour it has on the graph.
        self.assertIn(f'class="swatch theme-swatch theme-{joining[0]["rank"]}"', html)
        self.assertIn("1 more theme sits inside a single source", html)
        # Nothing to cluster: no themes panel, and the rest of the page still renders.
        bare = health_report({"nodes": [node("a")], "edges": []}, {})
        html = self.render_quality(bare)
        self.assertNotIn("Themes that join sources", html)
        self.assertIn("Where the links come from", html)
        self.assertIn("What it's built from", html)
        # A graph with no links has nothing to judge, and is not "in good shape".
        self.assertIn("<strong>No links</strong>", html)
        self.assertIn("Nothing is linked yet", html)


class GlanceTests(SimpleTestCase):
    health = {"orphan_percent": 5, "evidence_percent": 100}

    def test_five_checks_each_a_figure_a_unit_and_a_tone(self):
        run = SimpleNamespace(found=2, questions=4)
        health = {**self.health, "largest_percent": 95, "components": 2, "cross_document": 3,
                  "evidenced_edges": 8, "edges": 8}
        cards = at_a_glance(health, {"processed_sources": 9}, 12, run)
        self.assertEqual(
            [card["key"] for card in cards],
            ["sources", "evidence", "connected", "ai", "retrieval"],
        )
        sources, evidence, connected, ai, retrieval = cards
        def shown(card):
            return card["figure"], card["unit"], card["tone"]

        self.assertEqual(shown(sources), ("9", "of 12", "fair"))
        self.assertEqual(shown(evidence), ("100%", "8 of 8", "good"))
        self.assertEqual((connected["figure"], connected["percent"]), ("95%", 95))
        self.assertEqual(
            connected["meaning"], "2 pieces · 3 values shared between documents · 5% unconnected"
        )
        self.assertEqual((ai["figure"], ai["tone"]), ("Not used", "none"))
        self.assertEqual(shown(retrieval), ("2", "of 4", "poor"))
        self.assertIs(retrieval["run"], run)
        statuses = {"On track", "Room to improve", "Needs attention", "Not measured"}
        for card in cards:
            self.assertIn(card["status"], statuses)

    def test_ai_proposals_kept_counts_what_its_quotes_kept(self):
        def ai(quality):
            return at_a_glance(self.health, quality, 1)[3]

        none = ai({"semantic_relationships": 0, "rejected_relationships": 0})
        self.assertEqual(none["figure"], "None")
        kept = ai({"semantic_relationships": 3, "rejected_relationships": 1})
        self.assertEqual((kept["figure"], kept["unit"], kept["percent"]), ("3", "of 4", 75))

    def test_an_unscored_version_says_so_rather_than_zero(self):
        retrieval = at_a_glance(self.health, {}, 0)[-1]
        self.assertEqual((retrieval["figure"], retrieval["percent"]), ("Not measured", None))

    def test_notes_already_shown_as_figures_are_not_repeated(self):
        kept = "AI enrichment stopped at the relationship limit."
        warnings = [
            "42 empty table cells were found.",
            "7 repeated table rows were found.",
            "3 unsupported or invalid AI relationship(s) were excluded.",
            kept,
        ]
        self.assertEqual(notes(warnings), [kept])
        self.assertEqual(notes(None), [])


class QualityOverviewTests(SimpleTestCase):
    def test_uncitable_links_are_prioritized_above_unmeasured_retrieval(self):
        health = {
            "nodes": 100, "orphans": 20, "orphan_percent": 20,
            "evidence_percent": 80, "bands": {"unquoted": 10},
            "components": 1, "largest_percent": 80,
        }
        cards = at_a_glance(health, {"processed_sources": 3}, 4)
        summary = quality_overview(health, cards)
        self.assertEqual(summary["title"], "Some links can't be cited")
        self.assertEqual(
            [action["key"] for action in summary["actions"]], ["unquoted", "sources", "questions"]
        )
        self.assertEqual(summary["actions"][2]["route"], "graph-benchmark")
        self.assertEqual([action["key"] for action in summary["more"]], ["pieces"])
        self.assertEqual(summary["additional"], 1)
        self.assertEqual(summary["tone"], "fair")
        # A step names the checks it moves, never the figure again.
        self.assertEqual(summary["actions"][0]["affects"], ["Links that quote their source"])
        self.assertNotIn("80", summary["actions"][0]["detail"])

    def test_healthy_structure_still_calls_out_unmeasured_answers(self):
        health = {
            "nodes": 10, "orphan_percent": 0, "evidence_percent": 100,
            "bands": {"unquoted": 0}, "components": 1, "largest_percent": 100,
        }
        summary = quality_overview(health, at_a_glance(health, {"processed_sources": 2}, 2))
        self.assertEqual(summary["title"], "In good shape, but untested")
        self.assertEqual(summary["tone"], "fair")
        self.assertEqual([action["key"] for action in summary["actions"]], ["questions"])
        self.assertIn("not been tested", summary["detail"])

    def test_weak_ai_is_named_beside_a_solid_structure(self):
        health = {
            "nodes": 10, "orphan_percent": 0, "evidence_percent": 100,
            "bands": {"unquoted": 0}, "components": 1, "largest_percent": 100,
        }
        quality = {
            "processed_sources": 2, "semantic_relationships": 0, "rejected_relationships": 20,
        }
        summary = quality_overview(health, at_a_glance(health, quality, 2), quality)
        self.assertTrue(summary["title"].startswith("Solid structure. AI"))
        self.assertEqual(summary["tone"], "poor")
        refused = next(a for a in summary["actions"] + summary["more"] if a["key"] == "refused")
        self.assertEqual((refused["route"], refused["route_arg"]), ("ai-task", "graph_generation"))
        self.assertTrue(refused["owner"])

    def test_an_empty_graph_is_not_presented_as_healthy(self):
        summary = quality_overview({"nodes": 0}, [])
        self.assertEqual(summary["tone"], "none")
        self.assertIn("not enough", summary["detail"])

    def test_partial_content_is_surfaced_even_when_all_sources_were_processed(self):
        health = {
            "nodes": 10, "orphan_percent": 0, "evidence_percent": 100,
            "bands": {"unquoted": 0}, "components": 1, "largest_percent": 100,
        }
        cards = at_a_glance(health, {"processed_sources": 2}, 2)
        summary = quality_overview(health, cards, {"coverage_percent": 75, "table_rows": 20})
        self.assertEqual(summary["title"], "Some source content was left out")
        self.assertEqual(summary["actions"][0]["key"], "coverage")
        self.assertEqual(summary["actions"][0]["route"], "documents")
