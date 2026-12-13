"""The MCP server's read-only tools beyond graph search (`mcp_tools.py`)."""

import json

from django.test import TestCase, override_settings

from platform_core.models import CodeFile, CodeRepository, CodeSnapshot, KnowledgeEntry
from platform_core.sensitivity import RESTRICTED
from platform_core.workbench import add_knowledge

from . import test_api


@override_settings(
    DOCUMENT_AUTO_CONVERT=False,
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
)
class McpToolTests(TestCase):
    setUp = test_api.GraphApiTests.setUp
    publish = test_api.GraphApiTests.publish
    mint = test_api.GraphApiTests.mint
    rpc = test_api.GraphApiTests.rpc

    def tool(self, name, **arguments):
        return self.rpc("tools/call", name=name, arguments=arguments).json()["result"]

    def test_every_tool_is_listed(self):
        names = {tool["name"] for tool in self.rpc("tools/list").json()["result"]["tools"]}
        self.assertTrue({"fetch_source", "search_code", "incident_context",
                         "release_status"} <= names)

    def test_fetch_source_reads_a_window_and_says_where_to_go_on(self):
        long = add_knowledge(self.owner, self.app.pk, "Long", "word " * 2000)
        first = self.tool("fetch_source", source_id=str(long.pk))["structuredContent"]
        self.assertEqual(len(first["text"]), 6000)
        self.assertEqual(first["next_offset"], 6000)
        rest = self.tool("fetch_source", source_id=str(long.pk), offset=6000)
        self.assertIsNone(rest["structuredContent"]["next_offset"])

    def test_a_restricted_or_foreign_source_reads_as_not_found(self):
        KnowledgeEntry.objects.filter(pk=self.source.pk).update(sensitivity=RESTRICTED)
        refused = self.tool("fetch_source", source_id=str(self.source.pk))
        self.assertTrue(refused["isError"])
        self.assertEqual(refused["content"][0]["text"], "No such source.")
        foreign = KnowledgeEntry.objects.create(
            application=self.other, author=self.owner, title="Other", content="Elsewhere.",
            digest="d",
        )
        self.assertTrue(self.tool("fetch_source", source_id=str(foreign.pk))["isError"])
        self.assertTrue(self.tool("fetch_source", source_id="not-an-id")["isError"])

    def test_search_code_reads_the_newest_snapshot(self):
        repository = CodeRepository.objects.create(
            application=self.app, added_by=self.owner, external_id="acme/app", name="acme/app",
            source_url="https://github.com/acme/app",
        )
        old = CodeSnapshot.objects.create(repository=repository, number=1, ref="main",
                                          commit_sha="a", manifest_digest="a")
        new = CodeSnapshot.objects.create(repository=repository, number=2, ref="main",
                                          commit_sha="b", manifest_digest="b")
        CodeFile.objects.create(snapshot=old, path="old.py", language="python", digest="1",
                                content="def refund_window(): pass")
        CodeFile.objects.create(snapshot=new, path="refunds.py", language="python", digest="2",
                                content="def refund_window():\n    return 30")
        found = self.tool("search_code", query="refund window")["structuredContent"]
        self.assertEqual([item["path"] for item in found["files"]], ["refunds.py"])
        self.assertEqual(found["files"][0]["snapshot"], 2)

    def test_release_status_names_the_answering_version(self):
        status = self.tool("release_status")["structuredContent"]
        self.assertEqual(status["answering"]["version"], 1)

    def test_a_tool_whose_feature_is_closed_says_so(self):
        from platform_core.models import ApplicationFeature

        ApplicationFeature.objects.create(application=self.app, key="service_ops",
                                          enabled=False)
        result = self.tool("incident_context", incident_id=str(self.source.pk))
        self.assertTrue(result["isError"])
        self.assertIn("service ops", result["content"][0]["text"])

    def test_a_viewer_token_reads_but_the_tools_spend_nothing(self):
        from unittest.mock import patch

        with patch("platform_core.ai.invoke_ai") as model:
            self.tool("release_status")
            self.tool("fetch_source", source_id=str(self.source.pk))
        model.assert_not_called()
        self.assertEqual(json.loads(json.dumps(self.tool("release_status")))["isError"], False)
