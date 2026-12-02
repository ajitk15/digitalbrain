"""References are nodes: what joins documents that name the same BR-05.

Before them the only link a structural graph drew between two documents was a
table value under the same column with the same text, so CarePath - whose
documents name BR-05 in sixteen places - drew as twenty-eight separate stars.
Reference edges are a way of drawing those links, never a citation: retrieval,
the walk, the expansion and code links all leave them out.
"""

import json

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from platform_core import graph_ai, graph_store, graphs, references
from platform_core.document_types import BY_KEY, STAGES
from platform_core.graphs import build_graph, graph_map, is_reference, rebuild
from platform_core.workbench import add_knowledge

from . import test_documents

REQUIREMENTS = (
    "# Business requirements\n\n"
    "| ID | Requirement |\n| --- | --- |\n"
    "| BR-05 | Every disclosure is checked against consent |\n"
    "| BR-06 | Exports are logged |\n"
)
DESIGN = (
    "# Security design\n\n"
    "The consent check enforces BR-05 before any export.\n"
    "Checksums use SHA-256 and TLS-1 is refused.\n"
)
TICKET = (
    "CARE-431 - An auditor receives the full record\n\n"
    "Key: KAN-8\nType: Bug\n\n"
    "BR-05 requires the consent check. See also CARE-401.\n"
)


class ReferenceRulesTests(SimpleTestCase):
    def test_a_reference_is_defined_where_a_row_heading_or_list_starts_with_it(self):
        found = references.definitions(REQUIREMENTS)
        self.assertEqual(set(found), {"BR-05", "BR-06"})
        self.assertEqual(found["BR-05"], {4})
        self.assertEqual(references.defined_in(DESIGN), set())
        listed = "BR-01 one\nBR-02 two\nBR-03 three\n"
        self.assertEqual(references.defined_in(listed), {"BR-01", "BR-02", "BR-03"})
        self.assertEqual(references.defined_in("## NFR-03 Encryption\n"), {"NFR-03"})

    def test_standards_and_severities_are_not_references(self):
        self.assertEqual(list(references.references(DESIGN)), ["BR-05"])

    def test_a_ticket_is_its_title_key_and_its_imported_key(self):
        keys = references.own_keys("CARE-431 - An auditor receives the full record", TICKET)
        self.assertEqual(keys, {"CARE-431": 0, "KAN-8": 2})
        self.assertEqual(references.own_keys("Security design", DESIGN), {})

    def test_every_document_type_has_a_lifecycle_stage(self):
        self.assertEqual(set(STAGES), set(BY_KEY))


@override_settings(
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    DOCUMENT_AUTO_CONVERT=False,
)
class ReferenceGraphTests(TestCase):
    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        graphs._fragments.clear()
        self.addCleanup(graphs._fragments.clear)
        self.requirements = add_knowledge(
            self.owner, self.app.pk, "Business requirements", REQUIREMENTS
        )
        self.design = add_knowledge(self.owner, self.app.pk, "Security design", DESIGN)
        self.ticket = add_knowledge(
            self.owner, self.app.pk, "CARE-431 - An auditor receives the full record", TICKET
        )

    def build(self):
        return build_graph([self.requirements, self.design, self.ticket])

    def reference(self, data, name):
        found = [n for n in data["nodes"] if n["kind"] == "reference" and n["label"] == name]
        self.assertEqual(len(found), 1, name)
        return found[0]["id"]

    def test_documents_that_name_one_reference_share_its_node(self):
        data, quality = self.build()
        br05 = self.reference(data, "BR-05")
        into = [e for e in data["edges"] if e["target"] == br05]
        self.assertEqual(
            {(e["knowledge_id"], e["relation"]) for e in into},
            {
                (str(self.requirements.pk), "defines"),
                (str(self.design.pk), "cites"),
                (str(self.ticket.pk), "cites"),
            },
        )
        for edge in into:
            self.assertTrue(is_reference(edge))
            # Quoted from the line that names it, so every quote still verifies.
            source = {str(e.pk): e for e in (self.requirements, self.design, self.ticket)}
            self.assertIn(edge["evidence"], source[edge["knowledge_id"]].content)
        self.assertNotIn("SHA-256", {n["label"] for n in data["nodes"] if n["kind"] == "reference"})
        self.assertEqual(quality["references"]["linking"], 1)
        self.assertEqual(quality["method"], "Deterministic Markdown structure v3")

    def test_a_ticket_defines_its_own_keys(self):
        data, _ = self.build()
        for name in ("CARE-431", "KAN-8"):
            node = self.reference(data, name)
            edge = next(e for e in data["edges"] if e["target"] == node)
            self.assertEqual(
                (edge["relation"], edge["knowledge_id"]), ("defines", str(self.ticket.pk))
            )
        # CARE-401 is only cited: it is a reference node all the same.
        self.reference(data, "CARE-401")

    def test_the_graph_now_connects_documents_that_share_no_table(self):
        data, _ = self.build()
        documents = {n["id"] for n in data["nodes"] if n["kind"] == "document"}

        def pieces(edges):
            parent = {}

            def find(x):
                while parent.get(x, x) != x:
                    x = parent[x]
                return x

            for edge in edges:
                parent[find(edge["source"])] = find(edge["target"])
            return len({find(d) for d in documents})

        self.assertEqual(pieces(data["edges"]), 1)
        self.assertEqual(pieces([e for e in data["edges"] if not is_reference(e)]), 3)

    def test_reference_edges_are_never_ranked_walked_or_expanded(self):
        data, _ = self.build()
        ready = graph_ai.prepare(data)
        self.assertTrue(any(is_reference(e) for e in data["edges"]))
        self.assertFalse([e for e, _ in ready.candidates if is_reference(e)])
        derived = graph_store.derive(data)
        for body, _, columns in derived["edges"]:
            if is_reference(body):
                self.assertNotIn("text", columns)
        plain = {"nodes": data["nodes"], "sources": data["sources"],
                 "edges": [e for e in data["edges"] if not is_reference(e)]}
        without = graph_ai.prepare(plain)
        self.assertEqual(
            [text for _, text in ready.candidates], [text for _, text in without.candidates]
        )
        self.assertEqual(ready.names, without.names)

    def test_the_map_is_one_node_a_source_joined_through_references(self):
        data, _ = self.build()
        drawn = graph_map(self.app.pk, data)
        kinds = {n["label"]: n["kind"] for n in drawn["nodes"]}
        self.assertEqual(kinds["CARE-431"], "ticket")
        self.assertEqual(kinds["Business requirements"], "document")
        self.assertEqual(kinds["BR-05"], "reference")
        br05 = next(n for n in drawn["nodes"] if n["label"] == "BR-05")
        self.assertEqual((br05["sources"], br05["defined_by"]), (3, 1))
        into = [e for e in drawn["edges"] if e["target"] == br05["id"]]
        self.assertEqual(len(into), 3)
        self.assertTrue(all(e["examples"] and e["count"] >= 1 for e in into))
        self.assertFalse([n for n in drawn["nodes"] if n["kind"] in {"section", "record"}])
        # The ticket is its own key: no twin reference node beside it.
        self.assertNotIn("KAN-8", kinds)
        self.assertEqual(sum(1 for n in drawn["nodes"] if n["label"] == "CARE-431"), 1)

    def test_a_label_value_is_left_off_the_map(self):
        shared = "| Item | Status |\n| --- | --- |\n| {name} | Done |\n"
        extra = [
            add_knowledge(self.owner, self.app.pk, f"Plan {n}", shared.format(name=f"Item {n}"))
            for n in range(graphs.MAX_VALUE_FANOUT + 1)
        ]
        data, _ = build_graph(extra)
        drawn = graph_map(self.app.pk, data)
        self.assertNotIn("Status: Done", {n["label"] for n in drawn["nodes"]})
        data, _ = build_graph(extra[:2])
        drawn = graph_map(self.app.pk, data)
        self.assertIn("Status: Done", {n["label"] for n in drawn["nodes"]})

    def test_the_graph_page_carries_the_map_and_both_views(self):
        rebuild(self.app.pk)
        response = self.client.get(reverse("graph", args=[self.app.pk]))
        self.assertContains(response, 'id="knowledge-graph-map"')
        self.assertContains(response, 'id="graph-mode-map"')
        self.assertContains(response, 'id="graph-dim"')
        start = response.content.decode().index('id="knowledge-graph-map"')
        payload = response.content.decode()[start:].split(">", 1)[1].split("</script>", 1)[0]
        self.assertEqual(json.loads(payload)["layer"], "map")

    def test_a_version_built_before_references_draws_the_same_map(self):
        """v2 versions stay in history and may be published: the Map reads their
        references from the quoted lines they already hold."""
        data, _ = self.build()
        older = {
            "sources": data["sources"],
            "nodes": [n for n in data["nodes"] if n["kind"] != "reference"],
            "edges": [e for e in data["edges"] if not is_reference(e)],
        }

        def drawn(version):
            found = graph_map(self.app.pk, version)
            labels = {n["id"]: n["label"] for n in found["nodes"]}
            return (
                sorted((n["id"], n["label"], n["kind"]) for n in found["nodes"]),
                sorted((labels[e["source"]], labels[e["target"]], e["relation"], e["count"])
                       for e in found["edges"]),
            )

        self.assertEqual(drawn(older), drawn(data))


RECORD = "{title}\n\nType: {kind}\nNumber: {number}\nService: CAREPATH_OPS\nCI: {ci}\n\n{body}\n"


@override_settings(DOCUMENT_AUTO_CONVERT=False)
class OperationsRecordMapTests(TestCase):
    """ServiceNow records are joined by the configuration item they are on and
    by their numbers, which have no hyphen for `REFERENCE` to read."""

    def setUp(self):
        test_documents.DocumentTests.setUp(self)
        graphs._fragments.clear()
        self.addCleanup(graphs._fragments.clear)

        def record(title, kind, number, ci, body):
            return add_knowledge(self.owner, self.app.pk, title, RECORD.format(
                title=title, kind=kind, number=number, ci=ci, body=body))

        self.records = [
            record("Raise the page size", "Change", "CHG0030001", "carepath-api-green",
                   "Raises the limit GET /patients accepts."),
            record("Patient search exhausted connections", "Incident", "INC0010001",
                   "carepath-api-green", "Began after CHG0030001 was deployed."),
            record("Renew the certificate", "Change", "CHG0030002", "carepath-ingress",
                   "Replaces the certificate."),
        ]

    def test_records_are_what_their_type_says_and_meet_on_their_ci(self):
        data, _ = build_graph(self.records)
        drawn = graph_map(self.app.pk, data)
        nodes = {n["label"]: n for n in drawn["nodes"]}
        self.assertEqual(nodes["CHG0030001"]["kind"], "change")
        self.assertEqual(nodes["INC0010001"]["kind"], "incident")
        self.assertEqual(nodes["INC0010001"]["title"], "Patient search exhausted connections")
        self.assertEqual(nodes["carepath-api-green"]["kind"], "component")
        self.assertEqual(nodes["carepath-api-green"]["sources"], 2)
        self.assertEqual(nodes["CAREPATH_OPS"]["kind"], "service")
        labels = {n["id"]: n["label"] for n in drawn["nodes"]}
        links = {(labels[e["source"]], e["relation"], labels[e["target"]]) for e in drawn["edges"]}
        self.assertIn(("INC0010001", "is on", "carepath-api-green"), links)
        self.assertIn(("CHG0030001", "is on", "carepath-api-green"), links)
        # A record naming another's number points at that record, never a twin.
        self.assertIn(("INC0010001", "cites", "CHG0030001"), links)
        self.assertEqual(sum(1 for n in drawn["nodes"] if n["label"] == "CHG0030001"), 1)
