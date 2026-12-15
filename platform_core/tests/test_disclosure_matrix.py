"""Zero unauthorized disclosures across roles, surfaces and access changes.

Tracker A6-A8 (review 7.1 acceptance). Five people:

- A, an owner whom Jira lets open KAN-1;
- B, a viewer of the same application whom Jira does not, and a contributor
  likewise, whom the writers' screens open for;
- C, a member of the organization with no grant to the application;
- D, an owner of an application in a second organization.

KAN-1's title is the marker. Every surface below is read by each person in
seven states - first read, the same read again (warm caches), A's access
revoked upstream, A signed in again, a new version published, the source
system unreachable past the expiry, and access restored - and every response
is searched for the marker and the record's id. Where the person may not open
KAN-1 at that moment, finding either is a disclosure. Where they may, the
positive surfaces must still show it: confidentiality must not cost function.

What the model would be handed is checked at the functions that choose it
(graph citations, keyword retrieval, the chat and MCP tools), with the asker
as viewer: those lists are the model input. A change record accepted from
Learned names KAN-1's title too, so every surface also answers for a source
written from a record (`audience.py`), and its own pages are read. Set REVALIDATION_EVIDENCE to keep
the matrix as JSON.
"""

import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from platform_core import learning, permissions
from platform_core.agent_runtime.tools import fetch_source
from platform_core.api_auth import issue, reset_throttle
from platform_core.graph_ai import graph_citations
from platform_core.models import (
    ApiToken,
    Application,
    ApplicationGrant,
    BenchmarkQuestion,
    GraphRevision,
    KnowledgeEntry,
    LearningCandidate,
    Organization,
    OrganizationMember,
    Portfolio,
    Product,
    User,
)
from platform_core.workbench import add_knowledge, retrieve

from . import test_learning, test_permissions
from .evidence import evidence_folder

MARKER = "Consent export audit"
#: Pages over every application a person holds, so never a 404.
ACROSS = {"overview", "portfolio search", "portfolio health", "dependency impact",
          "applications list"}
STATES = (
    "first read",
    "warm cache",
    "revoked upstream",
    "signed in again",
    "republished",
    "source unreachable",
    "restored",
)


@override_settings(
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class DisclosureMatrixTests(TestCase):
    # The fixture of the enforcement tests, without inheriting their tests.
    import_board = test_permissions.EnforcementTests.import_board

    def setUp(self):
        test_permissions.EnforcementTests.setUp(self)
        reset_throttle()
        self.publish_number = 0
        # Every writer's screen - Learned, the audience page - opens for them.
        self.contributor = User.objects.create_user("contributor", email="other@example.com")
        OrganizationMember.objects.create(
            organization=self.app.product.portfolio.organization, user=self.contributor
        )
        ApplicationGrant.objects.create(
            application=self.app, user=self.contributor, role="contributor"
        )
        self.derived = self.learn_from_the_secret()
        # Open to every member, and reached from KAN-1 alone: the walk between
        # them used to quote KAN-1's relationship as how this was found.
        self.beyond = add_knowledge(
            self.owner, self.app.pk, "Where it runs", "The Ledger API is implemented in ledger.py."
        )
        BenchmarkQuestion.objects.create(
            application=self.app, created_by=self.owner, expected=MARKER,
            question=f"Who can read the {MARKER}?",
        )
        self.publish_new()
        org = self.app.product.portfolio.organization
        self.outsider = User.objects.create_user("outsider")
        OrganizationMember.objects.create(organization=org, user=self.outsider)
        other_org = Organization.objects.create(name="Example")  # the same name
        self.stranger = User.objects.create_user("stranger")
        OrganizationMember.objects.create(organization=other_org, user=self.stranger, is_admin=True)
        twin = Application.objects.create(
            name="Primary",
            product=Product.objects.create(
                name="Product",
                portfolio=Portfolio.objects.create(name="P", organization=other_org),
            ),
        )
        ApplicationGrant.objects.create(application=twin, user=self.stranger, role="owner")
        self.people = {
            "A owner, may open": self.owner,
            "B viewer, may not": self.viewer,
            "B contributor, may not": self.contributor,
            "C no grant": self.outsider,
            "D other organization": self.stranger,
        }
        self.tokens = {}
        for label, user in self.people.items():
            prefix, secret, digest = issue()
            # A token for each person names this application; C's and D's are
            # refused by the grant check, which is the point.
            ApiToken.objects.create(
                application=self.app, user=user, name=label, prefix=prefix, digest=digest
            )
            self.tokens[label] = secret

    def learn_from_the_secret(self):
        """A delivered change about KAN-1, accepted as a source by A."""
        run = test_learning.LearningTests.delivered(self)
        run.ticket_url, run.ticket_external_id = self.secret.source, "KAN-1"
        run.ticket_title = MARKER
        run.save()
        learning.collect(self.app)
        candidate = LearningCandidate.objects.get(application=self.app, kind="change")
        entry = learning.accept(self.owner, self.app.pk, candidate.pk).entry
        assert MARKER in entry.content
        return entry

    def publish_new(self):
        from platform_core.graphs import build_graph, sources_for

        self.publish_number += 1
        entries = list(sources_for(self.app.pk))
        data, quality = build_graph(entries, len(entries))
        self.relate(data)
        GraphRevision.objects.filter(application=self.app).update(published_at=None)
        GraphRevision.objects.create(
            application=self.app,
            number=self.publish_number,
            fingerprint=f"x{self.publish_number}",
            data=data,
            quality=quality,
            published_at=timezone.now(),
        )

    def relate(self, data):
        """As AI extraction would: KAN-1 affects a component an open source names."""
        secret = KnowledgeEntry.objects.get(pk=self.secret.pk)
        if not secret.active:
            return
        line = next(line for line in secret.content.splitlines() if line.strip())
        ids = {}
        for label, kind, entry in (
            (MARKER, "Ticket", secret), ("Ledger API", "Component", self.beyond),
            ("ledger.py", "Code", self.beyond),
        ):
            ids[label] = f"entity:{label}"
            data["nodes"].append({"id": ids[label], "kind": "entity", "type": kind,
                                  "label": label, "knowledge_id": str(entry.pk)})
        for start, relation, end, entry, quote in (
            (MARKER, "affects", "Ledger API", secret, line),
            ("Ledger API", "implemented in", "ledger.py", self.beyond, self.beyond.content),
        ):
            data["edges"].append({"source": ids[start], "target": ids[end], "relation": relation,
                                  "knowledge_id": str(entry.pk), "digest": entry.digest,
                                  "evidence": quote, "inferred": True})

    # ── what each person reads ───────────────────────────────────────────────

    def pages(self):
        app = self.app.pk
        return {
            "application home": reverse("application", args=[app]),
            "overview": reverse("dashboard"),
            "tickets list": reverse("tickets", args=[app]),
            "documents list": reverse("documents", args=[app]),
            "source page": reverse("knowledge-detail", args=[app, self.secret.pk]),
            "derived source page": reverse("knowledge-detail", args=[app, self.derived.pk]),
            "derived source audience": reverse("source-audience", args=[app, self.derived.pk]),
            "test questions": reverse("graph-benchmark", args=[app]),
            "test questions file": reverse("graph-benchmark", args=[app]) + "?download=json",
            "graph page": reverse("graph", args=[app]),
            "graph export": reverse("graph", args=[app]) + "?format=json",
            "graph map": reverse("graph", args=[app]) + "?view=map",
            "portfolio search": reverse("portfolio-search") + "?q=consent+export+audit",
            "learned": reverse("learned", args=[app]),
            "chat": reverse("chat", args=[app]),
            "knowledge health": reverse("knowledge-health", args=[app]),
            "source impact": reverse("source-impact", args=[app, self.secret.pk]),
            "portfolio health": reverse("portfolio-health"),
            "dependency impact": reverse("component-impact") + "?q=consent+export+audit",
            "applications list": reverse("applications") + "?q=consent",
            "serviceops list": reverse("serviceops", args=[app]),
        }

    def model_inputs(self, user):
        """What each answer path would hand a model for this person."""
        question = "consent export audit"
        graph = graph_citations(self.app.pk, question, user=user)
        keyword = [entry for _, entry, _ in retrieve(self.app, question, user)]
        scope = SimpleNamespace(user_id=user.pk, app_id=self.app.pk)
        fetched = fetch_source(scope, {"source_id": str(self.secret.pk)}).text
        learned = fetch_source(scope, {"source_id": str(self.derived.pk)}).text
        from platform_core.mcp_tools import ToolError
        from platform_core.mcp_tools import fetch_source as mcp_fetch

        try:
            mcp = json.dumps(mcp_fetch(user, self.app, {"source_id": str(self.secret.pk)}))
        except ToolError:
            mcp = ""
        except Exception as error:  # an outsider is refused before the tool runs
            mcp = type(error).__name__
        return {
            "graph citations": json.dumps(graph),
            "keyword retrieval": " ".join(f"{e.pk} {e.title} {e.content}" for e in keyword),
            "chat fetch_source tool": fetched,
            "chat fetch_source tool, derived": learned,
            "MCP fetch_source": mcp,
        }

    def api(self, label):
        response = self.client.get(
            reverse("api-graph-search", args=[self.app.pk]),
            {"q": "consent export audit"},
            headers={"Authorization": f"Bearer {self.tokens[label]}"},
        )
        return response.status_code, response.content.decode()

    def read_everything(self, label, user):
        self.client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
        seen = {}
        for surface, url in self.pages().items():
            response = self.client.get(url)
            seen[surface] = (response.status_code, response.content.decode())
        self.client.logout()
        seen["API graph search"] = self.api(label)
        member = ApplicationGrant.objects.filter(application=self.app, user=user).exists()
        if member:
            for surface, text in self.model_inputs(user).items():
                seen[surface] = (200, text)
        return seen

    # ── states ───────────────────────────────────────────────────────────────

    def may_open(self, user):
        entry = KnowledgeEntry.objects.get(pk=self.secret.pk)
        member = ApplicationGrant.objects.filter(application=self.app, user=user).exists()
        return member and permissions.permitted(entry, user)

    def enter(self, state):
        if state == "revoked upstream":
            self.jira.browse["KAN-1"] = set()  # nobody may open it in Jira now
            KnowledgeEntry.objects.filter(pk=self.secret.pk).update(
                access_checked_at=timezone.now() - timedelta(hours=permissions.RECHECK_HOURS + 1)
            )
            self.import_board()
        elif state == "republished":
            self.publish_new()
        elif state == "source unreachable":
            self.jira.browse["KAN-1"] = {"acc-owner"}
            KnowledgeEntry.objects.update(
                access_checked_at=timezone.now()
                - timedelta(hours=permissions.EXPIRES_HOURS + 1)
            )
        elif state == "restored":
            self.import_board()

    def test_no_unauthorized_disclosure_in_any_state(self):
        rows, disclosures, missing = [], [], []
        secret_id = str(self.secret.pk)
        positive = {"tickets list", "source page", "derived source page", "learned",
                    "test questions", "chat fetch_source tool, derived",
                    "source impact", "graph export", "graph citations",
                    "keyword retrieval", "chat fetch_source tool", "MCP fetch_source"}
        for state in STATES:
            self.enter(state)
            for label, user in self.people.items():
                allowed = self.may_open(user)
                for surface, (status, text) in self.read_everything(label, user).items():
                    leaked = MARKER in text or secret_id in text
                    rows.append(
                        {
                            "state": state,
                            "person": label,
                            "surface": surface,
                            "status": status,
                            "may_open": allowed,
                            "shown": leaked,
                        }
                    )
                    if leaked and not allowed:
                        disclosures.append((state, label, surface))
                    if allowed and surface in positive and not leaked:
                        missing.append((state, label, surface))
        folder = evidence_folder()
        if folder:
            Path(folder, "A-disclosure-matrix.json").write_text(
                json.dumps(
                    {
                        "checks": len(rows),
                        "denied_checks": sum(1 for row in rows if not row["may_open"]),
                        "disclosures": len(disclosures),
                        "permitted_reads_missing": len(missing),
                        "rows": rows,
                    },
                    indent=1,
                ),
                encoding="utf-8",
            )
        self.assertEqual(disclosures, [])
        self.assertEqual(missing, [])
        # And the walk ran: whoever may open KAN-1 is told it led there.
        self.assertIn(f"Reached by: {MARKER} affects Ledger API",
                      json.dumps(graph_citations(self.app.pk, "consent export audit",
                                                 user=self.owner)))
        # The matrix really exercised both sides of each state that has two.
        allowed_states = {row["state"] for row in rows if row["may_open"]}
        self.assertEqual(
            allowed_states, {"first read", "warm cache", "restored"}
        )

    def test_outsiders_are_told_nothing_exists(self):
        for user in (self.outsider, self.stranger):
            self.client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
            for surface, url in self.pages().items():
                with self.subTest(user=user.username, surface=surface):
                    response = self.client.get(url)
                    if surface in ACROSS:
                        # Everyone's own page: it exists, and names nothing here.
                        self.assertEqual(response.status_code, 200)
                        self.assertNotIn(str(self.app.pk), response.content.decode())
                        self.assertNotIn(MARKER, response.content.decode())
                    else:
                        self.assertEqual(response.status_code, 404)


