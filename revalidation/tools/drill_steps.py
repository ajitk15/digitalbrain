"""The steps of the restore drill, each run in its own process (see restore_drill.py).

Synthetic data only: one organization, one application, an owner and a viewer,
six sources (one restricted to the owner as a Jira check would leave it), an
uploaded original, a published graph version, a benchmark question and a
queued job.
"""

import json
import os
import sys

import django

django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from django.core.files.uploadedfile import SimpleUploadedFile  # noqa: E402
from django.db import transaction  # noqa: E402
from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402
from django.utils import timezone  # noqa: E402

from platform_core import graph_store, jobs  # noqa: E402
from platform_core.graphs import build_graph, sources_for  # noqa: E402
from platform_core.models import (  # noqa: E402
    Application,
    ApplicationGrant,
    BenchmarkQuestion,
    Document,
    GraphRevision,
    Job,
    KnowledgeEntry,
    Organization,
    OrganizationMember,
    Portfolio,
    Product,
)
from platform_core.workbench import add_knowledge, retrieve  # noqa: E402

SOURCES = [
    ("Retention policy", "Audit events are kept for six years. Receipts for 400 days."),
    ("Consent export runbook", "Exports run nightly and are checked by the on-call engineer."),
    ("Incident severity", "A Sev-1 incident pages the on-call engineer within five minutes."),
    ("Token rotation", "Service tokens rotate every ninety days."),
    ("Backup schedule", "Backups are taken every fifteen minutes with point-in-time recovery."),
]
RESTRICTED = ("KAN-9 Restricted audit finding", "The restricted audit finding names DRILL-MARKER.")


def seed():
    User = get_user_model()
    owner = User.objects.create_user("drill-owner", email="owner@drill.test")
    viewer = User.objects.create_user("drill-viewer", email="viewer@drill.test")
    org = Organization.objects.create(name="Drill Org")
    for user in (owner, viewer):
        OrganizationMember.objects.create(organization=org, user=user)
    app = Application.objects.create(
        name="Drill App",
        product=Product.objects.create(
            name="P", portfolio=Portfolio.objects.create(name="F", organization=org)
        ),
    )
    ApplicationGrant.objects.create(application=app, user=owner, role="owner", can_approve=True)
    ApplicationGrant.objects.create(application=app, user=viewer, role="viewer")
    for title, text in SOURCES:
        add_knowledge(owner, app.pk, title, text)
    secret = add_knowledge(owner, app.pk, *RESTRICTED, source="https://drill.atlassian.net/browse/KAN-9")
    KnowledgeEntry.objects.filter(pk=secret.pk).update(
        access_principals=[str(owner.pk)], access_checked_at=timezone.now()
    )
    client = Client()
    client.force_login(owner, backend="django.contrib.auth.backends.ModelBackend")
    response = client.post(
        reverse("documents", args=[app.pk]),
        {"file": SimpleUploadedFile("drill.md", b"# Drill\nOriginal bytes kept for the drill.")},
    )
    assert response.status_code == 302, response.status_code
    entries = list(sources_for(app.pk))
    data, quality = build_graph(entries, len(entries))
    with transaction.atomic():
        graph_store.record(GraphRevision.objects.create(
            application=app, number=1, fingerprint="drill", data=data, quality=quality,
            published_at=timezone.now(),
        ))
    BenchmarkQuestion.objects.create(
        application=app, question="How long are audit events kept?",
        expected="Retention policy", created_by=owner,
    )
    # add_knowledge already asked for a graph refresh (triggers.py): one waiting job.
    print(json.dumps({"seeded": True, "sources": len(SOURCES) + 1}))


def validate():
    """What a restored system must still do, beyond verify_restore's figures."""
    User = get_user_model()
    app = Application.objects.get(name="Drill App")
    owner, viewer = (
        User.objects.get(username=name) for name in ("drill-owner", "drill-viewer"))
    found = {}
    owner_hits = [e.title for _, e, _ in retrieve(app, "restricted audit finding", owner)]
    viewer_hits = [e.title for _, e, _ in retrieve(app, "restricted audit finding", viewer)]
    found["owner_retrieves_restricted"] = RESTRICTED[0] in owner_hits
    found["viewer_cannot_retrieve_restricted"] = RESTRICTED[0] not in viewer_hits
    found["viewer_visible_count"] = (
        KnowledgeEntry.objects.filter(application=app).visible_to(viewer).count())
    found["retention_answer_found"] = "Retention policy" in [
        e.title for _, e, _ in retrieve(app, "how long are audit events kept", viewer)
    ]
    from platform_core.graph_ai import graph_citations

    found["graph_answers_from_published"] = bool(
        graph_citations(app.pk, "audit events six years", user=viewer))
    client = Client()
    client.force_login(viewer, backend="django.contrib.auth.backends.ModelBackend")
    page = client.get(reverse("tickets", args=[app.pk]))
    found["viewer_tickets_page_status"] = page.status_code
    found["viewer_tickets_page_leaks"] = b"DRILL-MARKER" in page.content or b"KAN-9" in page.content
    doc = Document.objects.get(application=app)
    from platform_core import originals

    found["original_present"] = originals.store().exists(app, doc.pk)
    found["queued_jobs"] = Job.objects.filter(status="queued").count()
    ok = (
        found["owner_retrieves_restricted"] and found["viewer_cannot_retrieve_restricted"]
        and found["retention_answer_found"] and found["graph_answers_from_published"]
        and found["viewer_tickets_page_status"] == 200 and not found["viewer_tickets_page_leaks"]
        and found["original_present"] and found["queued_jobs"] == 1
        and found["viewer_visible_count"] == len(SOURCES) + int(os.environ.get("DRILL_ADDED", 0))
    )
    print(json.dumps({"validate_ok": ok, **found}))
    sys.exit(0 if ok else 1)


def interrupted_job():
    """A worker claimed the graph refresh and died mid-run.

    By design (CLAUDE.md, "Both kinds are one attempt") a graph refresh is
    never re-run blindly - it may have been a paid call - so the expired lease
    marks the job dead; the reconcile pass then asks for a fresh refresh, which
    runs once and leaves exactly one new version, and a second reconcile finds
    nothing to build (no duplicate side effect).
    """
    from datetime import timedelta

    from platform_core import graphs

    app = Application.objects.get(name="Drill App")
    before = GraphRevision.objects.filter(application=app).count()
    job = jobs.claim("graph")
    assert job is not None, "no graph job to claim"
    Job.objects.filter(pk=job.pk).update(lease_expires_at=timezone.now() - timedelta(minutes=1))
    jobs.reclaim_expired()
    state_after_reclaim = Job.objects.get(pk=job.pk).status
    graphs.reconcile_if_due()
    runs = 0
    while jobs.run_next("graph") and runs < 5:
        runs += 1
    middle = GraphRevision.objects.filter(application=app).count()
    graphs._last_reconciled = None  # a second reconcile pass, as ten minutes later
    graphs.reconcile_if_due()
    while jobs.run_next("graph") and runs < 10:
        runs += 1
    after = GraphRevision.objects.filter(application=app).count()
    result = {
        "state_after_lease_expired": state_after_reclaim,
        "graph_versions_before": before,
        "graph_versions_after_first_reconcile": middle,
        "graph_versions_after_second_reconcile": after,
        "jobs_run": runs,
        "dead_jobs": Job.objects.filter(status="dead").count(),
        "waiting_jobs": Job.objects.filter(status="queued").count(),
    }
    ok = state_after_reclaim == "dead" and middle == before + 1 and after == middle
    print(json.dumps({"job_ok": ok, **result}))
    sys.exit(0 if ok else 1)


def write(title):
    """One more source, as a person would add it: the database must accept it."""
    app = Application.objects.get(name="Drill App")
    owner = get_user_model().objects.get(username="drill-owner")
    entry = add_knowledge(owner, app.pk, title, f"{title}: written by the drill.")
    print(json.dumps({"wrote": KnowledgeEntry.objects.filter(pk=entry.pk).count()}))


def holds(*titles):
    """Which of these sources this database has."""
    print(json.dumps({t: KnowledgeEntry.objects.filter(title=t).exists() for t in titles}))


def old_release():
    """This step runs the *previous* release's code on the schema this one made.

    It must be that code: an applied migration it does not have is the proof.
    Then it does a day's work - add, find, build and publish, open the screens -
    and leaves rows the new release reads afterwards.
    """
    from django.db import connection
    from django.db.migrations.loader import MigrationLoader

    loader = MigrationLoader(connection)
    newer = sorted(
        name for app, name in loader.applied_migrations
        if app == "platform_core" and (app, name) not in loader.disk_migrations
    )
    app = Application.objects.get(name="Drill App")
    owner = get_user_model().objects.get(username="drill-owner")
    add_knowledge(owner, app.pk, "Written by the previous release", "Tokens rotate yearly here.")
    hits = [e.title for _, e, _ in retrieve(app, "tokens rotate yearly", owner)]
    entries = list(sources_for(app.pk))
    data, quality = build_graph(entries, len(entries))
    number = GraphRevision.objects.filter(application=app).count() + 1
    with transaction.atomic():
        graph_store.record(GraphRevision.objects.create(
            application=app, number=number, fingerprint=f"old-{number}", data=data,
            quality=quality, published_at=timezone.now(),
        ))
    client = Client()
    client.force_login(owner, backend="django.contrib.auth.backends.ModelBackend")
    pages = {
        name: client.get(reverse(name, args=[app.pk])).status_code
        for name in ("application", "documents", "tickets", "chat", "graph", "application-features")
    }
    ok = (bool(newer) and "Written by the previous release" in hits
          and set(pages.values()) == {200})
    print(json.dumps({"old_release_ok": ok, "migrations_it_does_not_have": newer,
                      "found_what_it_wrote": "Written by the previous release" in hits,
                      "pages": pages}))
    sys.exit(0 if ok else 1)


STEPS = {"seed": seed, "validate": validate, "interrupted_job": interrupted_job,
         "write": write, "holds": holds, "old_release": old_release}

if __name__ == "__main__":
    STEPS[sys.argv[1]](*sys.argv[2:])
    sys.stdout.flush()
    os._exit(0)
