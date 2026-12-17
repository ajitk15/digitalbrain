"""One synthetic organization to look at every desktop screen with (Run 11).

Invented throughout: no customer, ticket, incident or person here is real. The same
module builds the same records under the release before and the release after, so a
pair of screenshots differs only by what the interface does with them.

`Workspace.build()` fills the application `BrowserTestCase` made with documents that
name each other's references, tickets, incidents with long titles that begin alike, a
published knowledge version with a newer draft, an answered conversation, Code
Factory runs waiting, delivered and failed, a triaged incident, and code. `fleet`
adds the other applications a portfolio owner holds.
"""

import hashlib
import json
from datetime import timedelta
from unittest.mock import patch

from django.utils import timezone

from platform_core import release
from platform_core.graphs import rebuild
from platform_core.models import (
    AIConfiguration,
    Application,
    ApplicationGrant,
    ApplicationShortcut,
    BenchmarkQuestion,
    ChangePlan,
    ChatConversation,
    ChatMessage,
    CodeFile,
    CodeRelationship,
    CodeRepository,
    CodeSnapshot,
    Connector,
    Document,
    FactoryRun,
    KnowledgeEntry,
    Organization,
    OrganizationMember,
    PlanItem,
    Portfolio,
    Product,
    RunEvent,
    RunPhase,
    TaskBaseline,
    User,
)
from platform_core.workbench import add_knowledge

JIRA = "https://northfield.atlassian.example"
SERVICENOW = "https://northfield.service-now.example"

DOCUMENTS = (
    ("Business requirements", "# Business requirements\n\nDocument: BRD-CP-001 Version: 3.1 "
     "Owner: Product\n\n## Purpose\n\nWhat the member services platform must do.\n\n"
     "## Requirements\n\n| ID | Requirement | Measure |\n| --- | --- | --- |\n"
     "| BR-05 | Every disclosure is checked against the member's current consent | 100% |\n"
     "| BR-07 | A member may withdraw consent at any time | Within 5 minutes |\n"
     "| NFR-03 | Audit events are kept for six years | 6 years |\n"
     "| NFR-06 | An export completes within five seconds | p95 under 5 s |\n"),
    ("Security design", "# Security design\n\n## Consent check\n\nThe consent check enforces "
     "BR-05 before any export. A withdrawn consent (BR-07) removes the member from the next "
     "export.\n\n## Token rotation\n\nAPI tokens are rotated every 90 days; see ADR-0002.\n"),
    ("ADR-0002 Keep consent decisions in one service", "# ADR-0002 Keep consent decisions in "
     "one service\n\n## Status\n\nAccepted\n\n## Context\n\nThree services read consent.\n\n"
     "## Decision\n\nOnly the consent service decides, for BR-05 and BR-07.\n\n"
     "## Consequences\n\nOther services call it and keep no copy.\n"),
    ("Deployment runbook", "# Deployment runbook\n\n## Before\n\nConfirm the green pool serves "
     "no traffic.\n\n## Steps\n\n1. Deploy to carepath-api-green.\n2. Run the smoke tests.\n"
     "3. Move traffic at the gateway.\n\n## Roll back\n\nMove traffic back to "
     "carepath-api-blue.\n"),
    ("Consent export runbook", "# Consent export runbook\n\n## When to use it\n\nThe nightly "
     "export did not finish. NFR-06 is the target.\n\n## Steps\n\n1. Check the queue depth on "
     "consent-export.\n2. Restart the export worker.\n3. Re-run the batch for the region.\n"),
    ("Control matrix", "# Control matrix\n\n| Control | Requirement | Evidence |\n"
     "| --- | --- | --- |\n| C-08 | BR-05 | Consent check log |\n"
     "| C-09 | NFR-03 | Audit retention report |\n"),
    ("Release plan 14.2", "# Release plan 14.2\n\n## Scope\n\nCARE-431 and CARE-438.\n\n"
     "## Dates\n\nFreeze Thursday, release Tuesday.\n\n## Rollback\n\nSee the deployment "
     "runbook.\n"),
)

TICKETS = (
    ("CARE-431", "An auditor receives the full member record", "Bug", "In Progress", "High",
     "The export sent to auditors ignores BR-05: a member who withdrew consent is still in the "
     "file.\n\nAcceptance criteria\n- The export calls the consent check\n- A withdrawn member "
     "is absent from the next file"),
    ("CARE-438", "Rotate partner API tokens without an outage", "Story", "To Do", "Medium",
     "Partner tokens are replaced by hand. ADR-0002 keeps decisions in one service; rotation "
     "should follow it."),
    ("CARE-440", "Show members which partners hold their consent", "Story", "To Do", "Medium",
     "Members ask support who received their data. BR-07 lets them withdraw it."),
    ("CARE-442", "Nightly export misses its five second target in the west region", "Bug",
     "In Progress", "High", "NFR-06 is missed on the west region since release 14.1."),
    ("CARE-447", "Retire the legacy consent table", "Task", "Done", "Low",
     "Nothing reads it since ADR-0002."),
)

#: A queue whose titles begin alike, which is how monitoring writes them.
ALERT = "CarePath production monitoring: consent-export-service "
INCIDENTS = (
    ("INC0010241", ALERT + "exceeded its nightly completion window in the west region", "1", "New"),
    ("INC0010240", ALERT + "returned stale consent decisions after the cache rollout", "1",
     "In Progress"),
    ("INC0010238", ALERT + "cannot reach the enrolment database from the green pool", "2", "New"),
    ("INC0010236", ALERT + "is retrying the same member batch every thirty seconds", "2",
     "In Progress"),
    ("INC0010235", "Partner API token expired for Meridian Labs", "3", "New"),
    ("INC0010233", ALERT + "raised memory use past 90% on two instances", "3", "On Hold"),
    ("INC0010230", "Member portal shows yesterday's appointment list after midnight", "3", "New"),
    ("INC0010228", "Support cannot open a member record that has two surnames", "4", "New"),
    ("INC0010226", ALERT + "wrote duplicate rows for members who changed region", "3", "New"),
    ("INC0010224", "Audit report for March is missing three days", "2", "In Progress"),
    ("INC0010221", "Gateway returned 504 for the consent lookup during the freeze", "2", "New"),
    ("INC0010219", "Two-factor text messages arrive ten minutes late", "4", "New"),
)
RESOLVED = (
    ("INC0010107", ALERT + "exceeded its nightly completion window in the east region", "2",
     "Resolved", "Rolled back the cache rollout CHG0030051 and re-ran the batch."),
    ("INC0010098", "Consent cache served old decisions after a rollout", "2", "Closed",
     "Cleared the cache and rolled back CHG0030051."),
)


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def record(kind, number, title, priority, state, *, opened, service="Member consent",
           ci="consent-export", notes="", text="", start=""):
    lines = [f"Type: {kind}", f"Number: {number}", f"Priority: {priority}", f"State: {state}",
             f"Service: {service}", f"CI: {ci}", "Assignment group: Member Platform",
             f"Opened: {opened}"]
    if start:
        lines.append(f"Start: {start}")
    if notes:
        lines.append(f"Close notes: {notes}")
    body = text or f"{title}. The export queue is growing and members are affected."
    return f"{title}\n\n" + "\n".join(lines) + f"\n\n{body}"


class Workspace:
    """The records every screen is drawn from."""

    def __init__(self, test):
        self.test, self.app, self.owner, self.viewer = test, test.app, test.owner, test.viewer

    def build(self):
        self.now = timezone.now().replace(minute=0, second=0, microsecond=0)
        self.people()
        self.documents()
        self.records()
        self.code()
        self.knowledge()
        self.ai()
        self.chat()
        self.factory()
        self.triage()
        self.upkeep()
        return self

    def people(self):
        organization = self.app.product.portfolio.organization
        Organization.objects.filter(pk=organization.pk).update(name="Northfield Health")
        Portfolio.objects.filter(pk=self.app.product.portfolio_id).update(name="Member services")
        Product.objects.filter(pk=self.app.product_id).update(name="Care coordination")
        Application.objects.filter(pk=self.app.pk).update(
            name="CarePath", setup_completed_at=self.now
        )
        User.objects.filter(pk=self.owner.pk).update(first_name="Morgan", last_name="Avery")
        self.app = Application.objects.select_related(
            "product__portfolio__organization").get(pk=self.app.pk)
        self.contributor = User.objects.create_user("contributor", first_name="Sam")
        self.reviewer = User.objects.create_user("reviewer", first_name="Robin")
        for user, role in ((self.contributor, "contributor"), (self.reviewer, "owner")):
            OrganizationMember.objects.create(organization=organization, user=user)
            ApplicationGrant.objects.create(
                application=self.app, user=user, role=role, can_approve=role == "owner"
            )
        ApplicationGrant.objects.filter(application=self.app, user=self.owner).update(
            can_approve=True
        )
        self.newcomer = User.objects.create_user("newcomer")
        OrganizationMember.objects.create(organization=organization, user=self.newcomer)

    def document(self, title, text, days=3):
        document = Document.objects.create(
            application=self.app, uploaded_by=self.owner, name=f"{title}.md",
            size=len(text) * 9, sha256=digest(text), status="ready",
        )
        entry = add_knowledge(self.owner, self.app.pk, title, text, document=document)
        KnowledgeEntry.objects.filter(pk=entry.pk).update(
            created_at=self.now - timedelta(days=days)
        )
        Document.objects.filter(pk=document.pk).update(created_at=self.now - timedelta(days=days))
        return entry

    def documents(self):
        self.entries = {
            title: self.document(title, text, days=4 + 5 * place)
            for place, (title, text) in enumerate(DOCUMENTS)
        }

    def records(self):
        Connector.objects.create(
            application=self.app, kind="jira", name="Care board", created_by=self.owner,
            config={"base_url": JIRA, "auth": "cloud"}, sync_interval_minutes=60,
            last_synced_at=self.now, last_attempt_at=self.now,
            shared_approved_by=self.owner, shared_approved_at=self.now,
        )
        for key, title, kind, status, priority, text in TICKETS:
            name = f"{key} - {title}"
            self.entries[key] = add_knowledge(
                self.owner, self.app.pk, name,
                f"{name}\n\nKey: {key}\nType: {kind}\nStatus: {status}\nPriority: {priority}\n\n"
                f"{text}", source=f"{JIRA}/browse/{key}",
            )
        for table, name in (("incident", "Incidents"), ("change_request", "Changes")):
            Connector.objects.create(
                application=self.app, kind="servicenow", name=f"ServiceNow {name.lower()}",
                config={"base_url": SERVICENOW, "table": table}, created_by=self.owner,
                last_synced_at=self.now, last_attempt_at=self.now,
                shared_approved_by=self.owner, shared_approved_at=self.now,
            )
        rows = [(*row, "") for row in INCIDENTS] + list(RESOLVED)
        for place, (number, title, priority, state, notes) in enumerate(rows):
            opened = (self.now - timedelta(hours=3 + 7 * place)).strftime("%Y-%m-%dT%H:%M:%SZ")
            self.entries[number] = add_knowledge(
                self.owner, self.app.pk, title,
                record("Incident", number, title, priority, state, opened=opened, notes=notes),
                source=f"{SERVICENOW}/nav_to.do?uri=incident.do%3Fsys_id%3D{number}",
            )
        # Each started six hours before the incident it caused opened, which is
        # what joins a change to an incident (`ops_graph.BEFORE_WINDOW`).
        for number, title, hours in (
            ("CHG0030062", "Roll out the consent decision cache to the west region", 9),
            ("CHG0030051", "Roll out the consent decision cache to the east region", 93),
        ):
            opened = (self.now - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
            self.entries[number] = add_knowledge(
                self.owner, self.app.pk, title,
                record("Change", number, title, "3", "Implemented", opened=opened, start=opened,
                       text=f"{title}. Adds a ten minute cache in front of consent-export."),
                source=f"{SERVICENOW}/nav_to.do?uri=change_request.do%3Fsys_id%3D{number}",
            )

    def code(self):
        self.repository = CodeRepository.objects.create(
            application=self.app, added_by=self.owner, name="northfield/carepath",
            external_id="northfield/carepath", status="ready", head_sha="a" * 40,
            head_checked_at=self.now, source_url="https://github.com/northfield/carepath",
        )
        self.snapshot = CodeSnapshot.objects.create(
            repository=self.repository, number=1, ref="main", commit_sha="a" * 40,
            manifest_digest="m", languages=[{"name": "Python", "files": 6, "share": 100.0}],
            test_setup={"python": "pytest", "ci": True},
        )
        files = {}
        for path, role, text in (
            ("carepath/api/export.py", "service", "from carepath.consent import allowed\n\n\n"
             "def export(members):\n    return [member for member in members]\n"),
            ("carepath/consent.py", "leaf", "def allowed(member, purpose):\n    return True\n"),
            ("carepath/api/routes.py", "entry", "from carepath.api.export import export\n"),
            ("carepath/audit.py", "leaf", "def record(event):\n    return event\n"),
            ("carepath/worker.py", "entry", "from carepath.api.export import export\n"),
            ("tests/test_export.py", "test", "from carepath.api.export import export\n\n\n"
             "def test_export():\n    assert export([]) == []\n"),
        ):
            files[path] = CodeFile.objects.create(
                snapshot=self.snapshot, path=path, content=text, language="python",
                digest=digest(text), lines=len(text.splitlines()), role=role,
            )
        for source, target in (
            ("carepath/api/routes.py", "carepath/api/export.py"),
            ("carepath/worker.py", "carepath/api/export.py"),
            ("carepath/api/export.py", "carepath/consent.py"),
            ("carepath/api/export.py", "carepath/audit.py"),
            ("tests/test_export.py", "carepath/api/export.py"),
        ):
            CodeRelationship.objects.create(
                snapshot=self.snapshot, source=files[source], target=files[target],
                kind="import", confidence="static", evidence={"lines": [1], "names": []},
            )

    def knowledge(self):
        for question, expected in (
            ("How long are audit events kept?", "Business requirements"),
            ("Who decides consent?", "ADR-0002"),
            ("How do we roll back a deployment?", "Deployment runbook"),
        ):
            BenchmarkQuestion.objects.create(
                application=self.app, question=question, expected=expected, created_by=self.owner
            )
        rebuild(self.app.pk)
        release.publish(self.owner, self.app, 1, "First version of the synthetic workspace.")
        # A source changed since: the published version is behind, and a draft is waiting.
        self.document("Data retention standard", "# Data retention standard\n\n## Rules\n\n"
                      "Audit events are kept for six years (NFR-03). Exports are deleted after "
                      "30 days.\n", days=0)
        rebuild(self.app.pk)

    def ai(self):
        for purpose in ("chat", "graph_retrieval", "serviceops_triage", "plan_drafting"):
            AIConfiguration.objects.update_or_create(
                application=self.app, purpose=purpose,
                defaults={"provider": "openai", "model": "gpt-5.6-luna", "enabled": True,
                          "input_rate": 1, "output_rate": 2, "configured_by": self.owner},
            )

    def citation(self, title, excerpt):
        entry = self.entries[title]
        assert excerpt in entry.content, excerpt
        return {"id": str(entry.pk), "title": entry.title, "digest": entry.digest,
                "excerpt": excerpt}

    def chat(self):
        self.conversation = self.talk(
            "Does the export check consent?",
            ("Does the nightly export check consent before a file is sent?",
             "It should, but today it does not.\n\n"
             "- **The rule:** every disclosure is checked against the member's current consent "
             "[1].\n- **The design:** the consent check enforces that rule before any export "
             "[2].\n- **What happens now:** CARE-431 reports that a member who withdrew consent "
             "is still in the auditor's file [3].\n\nTreat the export as out of compliance with "
             "BR-05 until CARE-431 is closed.",
             [self.citation("Business requirements",
                            "Every disclosure is checked against the member's current consent"),
              self.citation("Security design",
                            "The consent check enforces BR-05 before any export."),
              self.citation("CARE-431", "a member who withdrew consent is still in the file")]),
            ("What do I do tonight if the export does not finish?",
             "Follow the consent export runbook [1]:\n\n1. Check the queue depth on "
             "consent-export.\n2. Restart the export worker.\n3. Re-run the batch for the "
             "region.\n\nThe target it is measured against is five seconds at the 95th "
             "percentile [2].",
             [self.citation("Consent export runbook", "Restart the export worker."),
              self.citation("Business requirements", "An export completes within five seconds")]),
        )
        for title in ("How do we roll back a deployment?", "Who decides consent?",
                      "What changed in release 14.2?", "Which controls cover audit retention?"):
            self.talk(title, (title, "See the linked source [1].", [
                self.citation("Deployment runbook", "Deploy to carepath-api-green.")]))

    def talk(self, title, *turns):
        conversation = ChatConversation.objects.create(
            application=self.app, user=self.owner, title=title
        )
        sequence = 0
        for question, answer, citations in turns:
            for role, body in (("user", question), ("assistant", answer)):
                sequence += 1
                ChatMessage.objects.create(
                    application=self.app, user=self.owner, conversation=conversation, role=role,
                    body=body, sequence=sequence, citations=citations if role == "assistant"
                    else [], provider="openai", model="gpt-5.6-luna", finished_at=self.now,
                )
        return conversation

    def factory(self):
        plan = ChangePlan.objects.create(
            application=self.app, author=self.contributor, status="pending", graph_version=1,
            title="CARE-431 An auditor receives the full member record", digest=digest("plan"),
            proposal="Call the consent check before a member is written to the export.",
            validation="Run the export suite with one withdrawn member.",
        )
        for place, (category, rubric, severity, title, why, change, cites) in enumerate((
            ("stated", "", "high", "The export never calls the consent check",
             "BR-05 asks for a consent check before every disclosure. `export` returns every "
             "member it is given.", "Filter members through `consent.allowed` before writing.",
             [("Business requirements",
               "Every disclosure is checked against the member's current consent")]),
            ("functional", "", "high", "A withdrawn member stays in files already queued",
             "The design says a withdrawal removes the member from the next export; queued "
             "batches keep the old list.", "Read consent when the batch is written, not queued.",
             [("Security design", "The consent check enforces BR-05 before any export.")]),
            ("non_functional", "auditability", "medium", "Refused members are not recorded",
             "The control matrix expects a consent check log as evidence for C-08.",
             "Record each refusal through `audit.record`.",
             [("Control matrix", "Consent check log")]),
            ("non_functional", "performance", "low", "One lookup per member may miss NFR-06",
             "Exports must finish within five seconds at the 95th percentile.",
             "Look consent up in one batch.",
             [("Business requirements", "An export completes within five seconds")]),
        )):
            PlanItem.objects.create(
                plan=plan, sequence=place, category=category, rubric=rubric, severity=severity,
                title=title, explanation=why, change_summary=change,
                targets=["carepath/api/export.py"],
                citations=[{**self.citation(source, quote), "origin": "knowledge_graph",
                            "origin_label": "Knowledge graph v1"} for source, quote in cites],
            )
        self.run = self.factory_run(1, "CARE-431", "awaiting_review", plan=plan)
        self.factory_run(2, "CARE-442", "delivered", plan=self.approved("CARE-442"),
                         pull_request_url="https://github.com/northfield/carepath/pull/212",
                         checks=[{"name": "tests", "conclusion": "success"}],
                         finished_at=self.now)
        self.factory_run(3, "CARE-438", "failed", finished_at=self.now,
                         error="The provider credential was refused. Set it on Credentials, "
                         "then retry the analysis.")

    def approved(self, key):
        return ChangePlan.objects.create(
            application=self.app, author=self.contributor, status="approved", graph_version=1,
            title=f"{key} plan", proposal="p", validation="v", digest=digest(key),
            reviewed_by=self.owner, reviewed_at=self.now,
        )

    def factory_run(self, number, key, status, **fields):
        entry = self.entries[key]
        run = FactoryRun.objects.create(
            number=number, application=self.app, requested_by=self.contributor, status=status,
            ticket_external_id=key, ticket_title=entry.title.partition(" - ")[2],
            ticket_url=entry.source, ticket_digest=entry.digest, ticket_body=entry.content,
            graph_version=1, code_snapshot=self.snapshot,
            proposed_repository="northfield/carepath", repository_confirmed=True, **fields,
        )
        failed = status == "failed"
        for place, (name, agent) in enumerate((("triage", "Triage"), ("analysis", "Gap analysis"),
                                               ("design", "Design"))):
            RunPhase.objects.create(
                run=run, name=name, sequence=place, agent=agent, provider="openai",
                status="failed" if failed and name == "triage" else
                "pending" if failed else "ok", model="gpt-5.6-luna",
                prompt_tokens=None if failed else 4100, duration_ms=0 if failed else 5200,
                completion_tokens=None if failed else 900, citations_verified=0 if failed else 4,
                started_at=self.now, finished_at=self.now,
            )
        for place, text in enumerate(("Read the ticket and the published knowledge",
                                      "Pinned northfield/carepath at aaaaaaa",
                                      "Compared the ticket with 4 cited sources"), 1):
            RunEvent.objects.create(run=run, sequence=place, phase="analysis", message=text)
        return run

    def triage(self):
        from django.urls import reverse

        incident, prior = self.entries["INC0010241"], self.entries["INC0010107"]
        change = self.entries["CHG0030062"]
        answer = {"hypotheses": [
            {"title": "The cache rollout slows the nightly batch",
             "statement": "The same alert in the east region ended when the cache rollout was "
             "rolled back. The west region received the same rollout this morning.",
             "next_step": "Compare batch times before and after CHG0030062 in the west region.",
             "counter_evidence": "Nothing read yet shows the batch time before the rollout.",
             "citations": [
                 {"id": str(prior.pk), "quote": "Rolled back the cache rollout CHG0030051"},
                 {"id": str(change.pk), "quote": "Adds a ten minute cache in front of "
                  "consent-export"}]},
            {"title": "The export queue is not being drained",
             "statement": "The incident says the export queue is growing, which a stopped worker "
             "would also explain.", "next_step": "Check the queue depth on consent-export.",
             "counter_evidence": "", "citations": [
                 {"id": str(prior.pk), "quote": "The export queue is growing"}]},
        ]}
        self.test.client.force_login(
            self.owner, backend="django.contrib.auth.backends.ModelBackend")
        with patch("platform_core.ai.invoke_ai", return_value=json.dumps(answer)):
            self.test.client.post(
                reverse("serviceops", args=[self.app.pk]),
                {"action": "triage", "incident": str(incident.pk)},
            )
            from platform_core.serviceops_triage import process_next_triage

            process_next_triage()
        self.incident = incident

    def upkeep(self):
        self.document("Disaster recovery plan", "# Disaster recovery plan\n\nRestore from the "
                      "last backup, then run the checks in the deployment runbook.\n", days=320)
        TaskBaseline.objects.create(
            application=self.app, task="question", minutes_before=20, minutes_after=5,
            sample=12, set_by=self.owner, basis="Timed twelve lookups by hand.",
        )

    def fleet(self, count=11):
        """The other applications somebody who runs a portfolio holds."""
        portfolio = self.app.product.portfolio
        products = [
            self.app.product,
            Product.objects.create(name="Claims", portfolio=portfolio),
            Product.objects.create(name="Provider network", portfolio=portfolio),
        ]
        names = ("Claims intake", "Claims adjudication", "Provider directory", "Eligibility",
                 "Prior authorization", "Member portal", "Contact centre", "Appeals",
                 "Benefits catalogue", "Pharmacy network", "Data exchange")
        self.others = []
        for place, name in enumerate(names[:count]):
            app = Application.objects.create(
                name=name, product=products[place % 3],
                setup_completed_at=None if place in {7, 9} else self.now,
            )
            role = "viewer" if place % 4 == 3 else "contributor" if place % 4 == 2 else "owner"
            ApplicationGrant.objects.create(application=app, user=self.owner, role=role)
            if role != "viewer" and place < 6:
                add_knowledge(self.owner, app.pk, f"{name} overview",
                              f"# {name} overview\n\nWhat {name} does, for BR-05.\n")
                rebuild(app.pk)
                if place % 2 == 0:
                    release.publish(self.owner, app, 1, "First version.")
            self.others.append(app)
        for place, app in enumerate([self.app, *self.others[:4]]):
            ApplicationShortcut.objects.update_or_create(
                application=app, user=self.owner,
                defaults={"visited_at": self.now - timedelta(hours=place),
                          "pinned_at": self.now if place in {0, 2} else None},
            )
        return self
