"""The Git mirror of published knowledge (`mirror.py`, `github_write.commit_files`).

One-way and owner-switched: a published version is committed as Markdown and
JSON, with everything that may not leave the platform taken out, by the owner
who switched it on while they still own the application. No test reaches
GitHub: the transport is `github_write.call`, replaced by a fake that answers
like the git data API and records what it was asked.
"""

import hashlib
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import transaction
from django.test import TestCase, override_settings
from django.urls import reverse

from platform_core import github_write, jobs, mirror
from platform_core.graphs import build_graph, fingerprint
from platform_core.models import (
    ApplicationGrant,
    AuditEvent,
    GraphRevision,
    Job,
    KnowledgeEntry,
    KnowledgeMirror,
)
from platform_core.release import publish

from .test_documents import DocumentTests

TOKEN = "ghp_not_a_real_token_0123456789"


class FakeGitHub:
    """Answers the git data API calls `commit_files` makes, and keeps them."""

    def __init__(self, branches=("digital-brain/knowledge",), fail=None):
        self.branches = {name: "head0" for name in branches}
        self.branches["main"] = "main0"
        self.calls = []
        self.fail = fail
        self.commits = 0

    def __call__(self, url, token, *, method="GET", payload=None, label="GitHub"):
        self.calls.append((method, url.removeprefix(f"{github_write.API}/repos/"), payload))
        if self.fail and self.fail in url:
            raise ValidationError(f"{label}: refused for token {token}")
        path = url.split("/repos/", 1)[1]
        repository, _, rest = path.partition("/")[2].partition("/")
        if method == "GET" and not rest:
            return {"default_branch": "main"}
        if method == "GET" and rest.startswith("git/ref/heads/"):
            name = rest.removeprefix("git/ref/heads/")
            if name not in self.branches:
                error = ValidationError("GitHub branch: not found")
                error.status = 404
                raise error
            return {"object": {"sha": self.branches[name]}}
        if method == "POST" and rest == "git/refs":
            self.branches[payload["ref"].removeprefix("refs/heads/")] = payload["sha"]
            return {}
        if method == "GET" and rest.startswith("git/commits/"):
            return {"sha": rest.rsplit("/", 1)[-1], "tree": {"sha": "tree0"}}
        if method == "POST" and rest == "git/trees":
            return {"sha": "tree1"}
        if method == "POST" and rest == "git/commits":
            self.commits += 1
            return {"sha": f"commit{self.commits}"}
        if method == "PATCH" and rest.startswith("git/refs/heads/"):
            self.branches[rest.removeprefix("git/refs/heads/")] = payload["sha"]
            return {}
        raise AssertionError(f"unexpected call {method} {url}")

    def written(self):
        """{path: content} of every tree posted, later trees over earlier ones."""
        files = {}
        for method, rest, payload in self.calls:
            if method == "POST" and rest.endswith("git/trees"):
                files.update({entry["path"]: entry["content"] for entry in payload["tree"]})
        return files


class CommitFilesTests(TestCase):
    def test_one_commit_is_a_tree_a_commit_and_the_branch_moved(self):
        fake = FakeGitHub()
        with patch("platform_core.github_write.call", fake):
            sha = github_write.commit_files(
                "acme/knowledge", "digital-brain/knowledge",
                {"knowledge/index.md": "# Index\n", "knowledge/a.json": "{}"}, "Knowledge v1",
                TOKEN,
            )
        self.assertEqual(sha, "commit1")
        steps = [(method, rest.split("/", 2)[-1]) for method, rest, _ in fake.calls]
        self.assertEqual(
            steps,
            [
                ("GET", "git/ref/heads/digital-brain/knowledge"),
                ("GET", "git/commits/head0"),
                ("POST", "git/trees"),
                ("POST", "git/commits"),
                ("PATCH", "git/refs/heads/digital-brain/knowledge"),
            ],
        )
        tree, commit, ref = (payload for _, _, payload in fake.calls[2:])
        self.assertEqual(tree["base_tree"], "tree0")
        self.assertEqual(
            [(entry["path"], entry["mode"], entry["type"]) for entry in tree["tree"]],
            [("knowledge/a.json", "100644", "blob"), ("knowledge/index.md", "100644", "blob")],
        )
        self.assertEqual(commit, {"message": "Knowledge v1", "tree": "tree1", "parents": ["head0"]})
        self.assertEqual(ref, {"sha": "commit1", "force": False})

    def test_a_missing_branch_is_made_from_the_default_branch(self):
        fake = FakeGitHub(branches=())
        with patch("platform_core.github_write.call", fake):
            github_write.commit_files(
                "acme/knowledge", "digital-brain/knowledge", {"a.md": "x"}, "m", TOKEN
            )
        created = [payload for method, rest, payload in fake.calls if rest.endswith("git/refs")]
        self.assertEqual(created, [{"ref": "refs/heads/digital-brain/knowledge", "sha": "main0"}])
        commit = next(p for m, r, p in fake.calls if m == "POST" and r.endswith("git/commits"))
        self.assertEqual(commit["parents"], ["main0"])

    def test_the_prefix_names_and_paths_are_refused_before_anything_is_sent(self):
        fake = FakeGitHub()
        refused = [
            ("acme/knowledge", "main", {"a.md": "x"}),
            ("acme/knowledge", "digital-brain/../main", {"a.md": "x"}),
            ("acme/knowledge", "digital-brain/x?y", {"a.md": "x"}),
            ("acme", "digital-brain/knowledge", {"a.md": "x"}),
            ("acme/../evil", "digital-brain/knowledge", {"a.md": "x"}),
            ("https://evil.example/a", "digital-brain/knowledge", {"a.md": "x"}),
            ("acme/knowledge", "digital-brain/knowledge", {"../escape.md": "x"}),
            ("acme/knowledge", "digital-brain/knowledge", {".git/config": "x"}),
            ("acme/knowledge", "digital-brain/knowledge", {}),
        ]
        with patch("platform_core.github_write.call", fake):
            for repository, branch, files in refused:
                with self.subTest(repository=repository, branch=branch, files=files):
                    with self.assertRaises(ValidationError):
                        github_write.commit_files(repository, branch, files, "m", TOKEN)
        self.assertEqual(fake.calls, [])

    def test_a_commit_too_large_is_refused(self):
        fake = FakeGitHub()
        with patch("platform_core.github_write.call", fake), patch.object(
            github_write, "MAX_COMMIT_BYTES", 10
        ):
            with self.assertRaises(ValidationError):
                github_write.commit_files(
                    "acme/k", "digital-brain/k", {"a.md": "x" * 11}, "m", TOKEN
                )
        self.assertEqual(fake.calls, [])


@override_settings(
    STORAGES={"staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class MirrorTests(TestCase):
    def setUp(self):
        DocumentTests.setUp(self)
        self.kept = self.entry("Runbook", "Restart the export worker when it stalls.")
        self.restricted = self.entry("Secret plan", "Zebra restricted wording here.")
        self.retired = self.entry("Old notes", "Walrus retired wording here.")
        self.held = self.entry("Jira ticket", "Narwhal permission wording here.")
        self.flagged = self.entry("Patient list", "Okapi flagged wording here.")
        self.marked = self.entry("Handover", "Quokka marked wording here.")

    def entry(self, title, content):
        return KnowledgeEntry.objects.create(
            application=self.app,
            author=self.owner,
            title=title,
            content=content,
            digest=hashlib.sha256(content.encode()).hexdigest(),
        )

    def version(self, number, published=True, edges=()):
        entries = list(KnowledgeEntry.objects.filter(application=self.app, active=True))
        data, built = build_graph(entries, len(entries))
        data["edges"] = data.get("edges", []) + list(edges)
        return GraphRevision.objects.create(
            application=self.app,
            number=number,
            fingerprint=fingerprint(self.app.pk),
            data=data,
            quality=built,
            published_at="2026-11-01T00:00:00Z" if published else None,
        )

    def switched_on(self, **settings):
        return KnowledgeMirror.objects.create(
            application=self.app,
            repository=settings.get("repository", "acme/knowledge"),
            branch=settings.get("branch", "digital-brain/knowledge"),
            folder=settings.get("folder", "knowledge"),
            enabled_by=self.owner,
        )

    def withhold_everything_but_the_runbook(self):
        KnowledgeEntry.objects.filter(pk=self.restricted.pk).update(sensitivity="restricted")
        KnowledgeEntry.objects.filter(pk=self.retired.pk).update(active=False)
        KnowledgeEntry.objects.filter(pk=self.held.pk).update(access_principals=[str(self.owner.pk)])
        KnowledgeEntry.objects.filter(pk=self.flagged.pk).update(personal_data={"mrn": 1})
        KnowledgeEntry.objects.filter(pk=self.marked.pk).update(personal_marked="PII")

    def mirrored(self, fake=None):
        fake = fake or FakeGitHub()
        with patch("platform_core.github_write.call", fake), patch(
            "platform_core.secrets.application_secret", return_value=TOKEN
        ):
            made = mirror.run(self.app)
        return fake, made

    # ---- what may leave ----

    def test_withheld_sources_and_stale_relationships_never_appear(self):
        stale = {
            "source": "a", "target": "b", "relation": "depends on",
            "knowledge_id": str(self.kept.pk), "digest": self.kept.digest,
            "evidence": "Words the runbook never said.", "inferred": True,
        }
        self.version(1, edges=[stale])
        self.withhold_everything_but_the_runbook()
        self.switched_on()
        fake, made = self.mirrored()
        self.assertEqual(made, 1)
        files = fake.written()
        self.assertEqual(
            sorted(files),
            ["knowledge/index.md", "knowledge/versions/v1/README.md",
             "knowledge/versions/v1/graph.json"],
        )
        everything = "\n".join(files.values())
        for word in ("Zebra", "Walrus", "Narwhal", "Okapi", "Quokka", "never said",
                     "Secret plan", "Old notes", "Jira ticket", "Patient list", "Handover"):
            self.assertNotIn(word, everything)
        for entry in (self.restricted, self.retired, self.held, self.flagged, self.marked):
            self.assertNotIn(str(entry.pk), everything)
        self.assertIn("Restart the export worker", everything)
        graph = json.loads(files["knowledge/versions/v1/graph.json"])
        self.assertEqual([source["title"] for source in graph["sources"]], ["Runbook"])
        self.assertEqual(
            graph["withheld"]["sources"],
            {"removed": 0, "retired": 1, "restricted": 1, "permissions": 1, "personal": 2},
        )
        self.assertEqual(graph["withheld"]["relationships_stale"], 1)
        readme = files["knowledge/versions/v1/README.md"]
        self.assertIn("Sources restricted from AI: 1", readme)
        self.assertIn("flagged or marked as holding personal data: 2", readme)
        self.assertIn("no longer verifies against its source: 1", readme)

    def test_a_merged_entity_never_names_the_withheld_source_it_came_from(self):
        quote = "Restart the export worker"
        merged = {"id": "entity1", "kind": "entity", "type": "Service", "label": "export worker",
                  "knowledge_id": str(self.restricted.pk), "line": 1}
        other = {"id": "entity2", "kind": "entity", "type": "Service", "label": "runbook",
                 "knowledge_id": str(self.kept.pk), "line": 1}
        revision = self.version(1, edges=[{
            "source": "entity2", "target": "entity1", "relation": "depends on",
            "knowledge_id": str(self.kept.pk), "digest": self.kept.digest, "line": 1,
            "evidence": quote, "inferred": True,
        }])
        revision.data["nodes"] += [merged, other]
        revision.save(update_fields=["data"])
        self.withhold_everything_but_the_runbook()
        self.switched_on()
        fake, _ = self.mirrored()
        graph = json.loads(fake.written()["knowledge/versions/v1/graph.json"])
        node = next(node for node in graph["nodes"] if node["id"] == "entity1")
        self.assertNotIn("knowledge_id", node)
        self.assertNotIn(str(self.restricted.pk), json.dumps(graph))
        self.assertEqual(sum(edge.get("inferred", False) for edge in graph["edges"]), 1)

    def test_a_source_changed_since_takes_its_relationships_out(self):
        self.version(1)
        KnowledgeEntry.objects.filter(pk=self.kept.pk).update(digest="0" * 64)
        self.switched_on()
        fake, _ = self.mirrored()
        graph = json.loads(fake.written()["knowledge/versions/v1/graph.json"])
        self.assertFalse(
            [edge for edge in graph["edges"] if edge["knowledge_id"] == str(self.kept.pk)]
        )
        self.assertGreater(graph["withheld"]["relationships_stale"], 0)

    def test_commit_messages_carry_the_version_and_counts_and_no_name(self):
        self.owner.first_name, self.owner.last_name = "Ada", "Lovelace"
        self.owner.save()
        GraphRevision.objects.filter(pk=self.version(1).pk).update(published_by=self.owner)
        self.switched_on()
        fake, _ = self.mirrored()
        message = next(p for m, r, p in fake.calls if m == "POST" and r.endswith("commits"))
        self.assertTrue(message["message"].startswith("Knowledge v1: 6 sources"))
        everything = "\n".join(fake.written().values()) + message["message"]
        for said in ("Ada", "Lovelace", self.owner.username):
            self.assertNotIn(said, everything)

    # ---- the job ----

    def test_every_published_version_above_the_last_goes_in_number_order(self):
        self.version(1)
        self.version(2, published=False)
        self.version(3)
        self.switched_on()
        fake, made = self.mirrored()
        self.assertEqual(made, 2)
        messages = [p["message"] for m, r, p in fake.calls if m == "POST" and r.endswith("commits")]
        self.assertEqual([text.split(":")[0] for text in messages],
                         ["Knowledge v1", "Knowledge v3"])
        state = KnowledgeMirror.objects.get()
        self.assertEqual((state.last_version, state.last_commit_sha), (3, "commit2"))
        events = AuditEvent.objects.filter(action="mirror.committed").order_by("created_at")
        self.assertEqual([event.details["version"] for event in events], [1, 3])
        self.assertEqual(events[0].details, {"version": 1, "sha": "commit1", "files": 3})
        # Nothing new: nothing sent.
        again, made = self.mirrored()
        self.assertEqual((made, again.calls), (0, []))

    def test_a_lost_grant_stops_the_mirror_and_commits_nothing(self):
        self.version(1)
        self.switched_on()
        ApplicationGrant.objects.filter(application=self.app, user=self.owner).update(
            role="contributor"
        )
        fake, made = self.mirrored()
        self.assertEqual((made, fake.calls), (0, []))
        state = KnowledgeMirror.objects.get()
        self.assertIsNone(state.enabled_by_id)
        self.assertIn("no longer owns", state.last_error)
        self.assertTrue(AuditEvent.objects.filter(action="mirror.stopped").exists())

    def test_a_failure_is_written_without_the_token_and_the_next_run_retries(self):
        self.version(1)
        self.switched_on()
        fake, made = self.mirrored(FakeGitHub(fail="git/trees"))
        state = KnowledgeMirror.objects.get()
        self.assertEqual((made, state.last_version), (0, 0))
        self.assertTrue(state.last_error.startswith("ValidationError: GitHub tree"))
        self.assertNotIn(TOKEN, state.last_error)
        _, made = self.mirrored()
        state.refresh_from_db()
        self.assertEqual((made, state.last_version, state.last_error), (1, 1, ""))

    def test_no_write_credential_is_said_and_nothing_is_sent(self):
        self.version(1)
        self.switched_on()
        fake = FakeGitHub()
        with patch("platform_core.github_write.call", fake), patch(
            "platform_core.secrets.application_secret", return_value=""
        ):
            mirror.run(self.app)
        self.assertEqual(fake.calls, [])
        self.assertIn("No GitHub write credential", KnowledgeMirror.objects.get().last_error)

    def test_the_job_runs_on_the_graph_lane_as_one_attempt(self):
        self.assertEqual(jobs.KINDS["knowledge_mirror"].lane, "graph")
        self.assertEqual(jobs.KINDS["knowledge_mirror"].max_attempts, 1)
        self.version(1)
        self.switched_on()
        Job.objects.all().delete()
        mirror.request(self.app.pk)
        fake = FakeGitHub()
        with patch("platform_core.github_write.call", fake), patch(
            "platform_core.secrets.application_secret", return_value=TOKEN
        ):
            self.assertTrue(jobs.run_next("graph"))
        self.assertEqual(Job.objects.get(kind="knowledge_mirror").status, "done")
        self.assertEqual(KnowledgeMirror.objects.get().last_version, 1)

    # ---- asked for by a publish ----

    def queued(self):
        return Job.objects.filter(kind="knowledge_mirror", status="queued")

    def test_a_publish_asks_once_and_only_when_a_mirror_is_on(self):
        self.version(1, published=False)
        self.version(2, published=False)
        publish(self.owner, self.app, 1)
        self.assertFalse(self.queued().exists())
        self.switched_on()
        publish(self.owner, self.app, 2, reason="test")
        mirror.on_change(self.app.pk)
        self.assertEqual(self.queued().count(), 1)
        self.assertEqual(self.queued().get().key, f"knowledge_mirror:{self.app.pk}")

    def test_a_publish_rolled_back_asks_for_nothing(self):
        self.version(1, published=False)
        self.switched_on()

        class Probe(Exception):
            pass

        with self.assertRaises(Probe), transaction.atomic():
            publish(self.owner, self.app, 1)
            self.assertEqual(self.queued().count(), 1)
            raise Probe
        self.assertFalse(self.queued().exists())

    def test_a_switched_off_mirror_is_not_asked(self):
        KnowledgeMirror.objects.create(application=self.app, repository="acme/k")
        mirror.on_change(self.app.pk)
        self.assertFalse(self.queued().exists())

    # ---- code documentation ----

    def test_documentation_traceability_keeps_only_sources_that_may_leave(self):
        self.withhold_everything_but_the_runbook()
        doc = SimpleNamespace(
            application_id=self.app.pk,
            knowledge_entry=self.kept,
            created_at=None,
            ai_result={"components": [{"name": "gone"}]},
            sections={"traceability": {"available": True, "rows": [
                {"requirement": "BR-01", "passages": [{"entry": str(self.kept.pk)}]},
                {"requirement": "BR-02", "passages": [{"entry": str(self.restricted.pk)}]},
            ], "no_code": [
                {"requirement": "BR-03", "passages": [{"entry": str(self.flagged.pk)}]},
            ]}},
        )
        with patch("platform_core.code_docs.checked_ai", return_value=([], 1)), patch(
            "platform_core.code_docs.markdown",
            side_effect=lambda view: json.dumps([view.sections, view.ai_result]),
        ):
            sections, ai = json.loads(mirror.export_docs(doc))
        trace = sections["traceability"]
        self.assertEqual([row["requirement"] for row in trace["rows"]], ["BR-01"])
        self.assertEqual(trace["no_code"], [])
        self.assertEqual(ai["components"], [])
        # The documentation's own source restricted: it does not leave at all.
        doc.knowledge_entry = self.restricted
        self.assertIsNone(mirror.export_docs(doc))

    # ---- the card ----

    def post(self, **data):
        return self.client.post(reverse("knowledge-mirror", args=[self.app.pk]), data)

    def test_an_owner_switches_it_on_changes_it_and_off_and_each_is_audited(self):
        response = self.post(repository="acme/knowledge", branch="digital-brain/knowledge",
                             folder="knowledge", enabled="on")
        self.assertRedirects(
            response, f"{reverse('graph', args=[self.app.pk])}?tab=versions",
            fetch_redirect_response=False,
        )
        state = KnowledgeMirror.objects.get()
        self.assertEqual((state.repository, state.enabled_by_id), ("acme/knowledge", self.owner.pk))
        self.post(repository="acme/other", branch="digital-brain/knowledge", folder="k",
                  enabled="on")
        self.post(action="off")
        self.assertIsNone(KnowledgeMirror.objects.get().enabled_by_id)
        self.assertEqual(
            list(AuditEvent.objects.filter(action__startswith="mirror.").order_by("created_at")
                 .values_list("action", flat=True)),
            ["mirror.on", "mirror.changed", "mirror.off"],
        )

    def test_a_branch_outside_the_prefix_or_a_bad_repository_is_refused(self):
        for repository, branch in (("acme/knowledge", "main"), ("acme", "digital-brain/k"),
                                   ("acme/k", "digital-brain/")):
            with self.subTest(repository=repository, branch=branch):
                self.post(repository=repository, branch=branch, folder="k", enabled="on")
                self.assertFalse(KnowledgeMirror.objects.exists())

    def test_only_an_owner_may_use_it(self):
        self.client.force_login(self.viewer, backend="django.contrib.auth.backends.ModelBackend")
        self.assertEqual(self.post(repository="acme/k", enabled="on").status_code, 403)
        ApplicationGrant.objects.filter(user=self.viewer).update(role="contributor")
        self.assertEqual(self.post(repository="acme/k", enabled="on").status_code, 403)
        page = self.client.get(f"{reverse('graph', args=[self.app.pk])}?tab=versions")
        self.assertNotContains(page, "Mirror to Git")
        ApplicationGrant.objects.filter(user=self.viewer).delete()
        self.assertEqual(self.post(repository="acme/k", enabled="on").status_code, 404)
        self.assertFalse(KnowledgeMirror.objects.exists())

    def test_the_versions_tab_shows_the_card_to_an_owner_as_a_plain_form(self):
        page = self.client.get(f"{reverse('graph', args=[self.app.pk])}?tab=versions")
        self.assertContains(page, "Mirror to Git")
        self.assertContains(page, f'action="{reverse("knowledge-mirror", args=[self.app.pk])}"')

    def test_mirror_now_asks_for_a_run(self):
        self.switched_on()
        Job.objects.all().delete()
        self.post(action="now")
        self.assertEqual(self.queued().count(), 1)

    def test_the_write_credential_is_offered_once_a_mirror_exists(self):
        from platform_core.models import ApplicationFeature
        from platform_core.secrets import relevant

        ApplicationFeature.objects.update_or_create(
            application=self.app, key="code_factory", defaults={"enabled": False}
        )
        self.assertFalse(relevant(self.app, "github_write"))
        self.switched_on()
        self.assertTrue(relevant(self.app, "github_write"))
