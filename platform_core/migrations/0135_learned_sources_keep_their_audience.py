"""Sources accepted from Learned before 0134 keep their records' audience.

Until now accepting a change record or an incident learning wrote a source every
member could read, whatever the source system said about the incident or the
ticket it quoted. Each one gets a `SourceOrigin` a record and the intersection of
their lists - `audience.record`'s rule, written out here so a later change to
that module never changes what this migration did. One whose record cannot be
found is closed where the application has any record only some people may open.

Nobody gains access. Going back leaves the lists as they are: the release before
this reads them like any other record's, so nothing is opened by a rollback.
"""

import uuid

from django.db import migrations


def as_id(value):
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def named(candidate, KnowledgeEntry, PlanItem):
    """(ids of the records it was written from, how many cannot be found)."""
    found, lost = set(), 0
    if candidate.run_id:
        run = candidate.run
        if run.ticket_url and not run.ticket_body:
            ticket = (
                KnowledgeEntry.objects.filter(
                    application_id=candidate.application_id, source=run.ticket_url
                )
                .order_by("-active", "-created_at")
                .values_list("pk", flat=True)
                .first()
            )
            if ticket:
                found.add(ticket)
            else:
                lost += 1
        for citations in PlanItem.objects.filter(
            plan_id=run.plan_id, status="accepted"
        ).values_list("citations", flat=True):
            found |= {citation.get("id") for citation in citations or []}
    if candidate.verdict_id:
        verdict = candidate.verdict
        run = verdict.hypothesis.run
        found |= {run.incident_id, verdict.actual_cause_id}
        found |= {row.get("id") for row in run.evidence or []}
        found |= {citation.get("id") for citation in verdict.hypothesis.citations or []}
    return {pk for pk in map(as_id, found) if pk}, lost


def keep(apps, schema_editor):
    KnowledgeEntry = apps.get_model("platform_core", "KnowledgeEntry")
    LearningCandidate = apps.get_model("platform_core", "LearningCandidate")
    PlanItem = apps.get_model("platform_core", "PlanItem")
    Connector = apps.get_model("platform_core", "Connector")
    SourceOrigin = apps.get_model("platform_core", "SourceOrigin")

    candidates = LearningCandidate.objects.filter(
        kind__in=["change", "incident"], entry__isnull=False, entry__origins__isnull=True
    ).select_related("entry", "run", "verdict__hypothesis__run")
    for candidate in candidates:
        app_id = candidate.application_id
        ids, lost = named(candidate, KnowledgeEntry, PlanItem)
        rows = {row.pk: row for row in KnowledgeEntry.objects.filter(
            application_id=app_id, pk__in=ids
        ).defer("content")}
        lost += len(ids - set(rows))
        enforced = (
            KnowledgeEntry.objects.filter(
                application_id=app_id, access_principals__isnull=False
            ).exists()
            or Connector.objects.filter(application_id=app_id, enforce_permissions=True).exists()
        )
        lists, checks, links, restricted = [], [], [], False
        for row in rows.values():
            live = list(KnowledgeEntry.objects.filter(
                application_id=app_id, source=row.source, active=True
            ).defer("content")) if row.source else []
            listed = False
            for now in live or [row]:
                restricted = restricted or now.sensitivity == "restricted"
                if now.access_principals is not None:
                    listed = True
                    lists.append(set(now.access_principals))
                    checks.append(now.access_checked_at)
            links.append(SourceOrigin(
                application_id=app_id, entry_id=candidate.entry_id, origin_id=row.pk,
                address=row.source, listed=listed,
            ))
        if lost and enforced:
            lists.append(set())
            links.append(SourceOrigin(
                application_id=app_id, entry_id=candidate.entry_id, listed=True
            ))
        SourceOrigin.objects.bulk_create(links)
        values = {}
        if lists:
            values["access_principals"] = sorted(set.intersection(*lists))
            values["access_checked_at"] = None if None in checks or not checks else min(checks)
        if restricted:
            values["sensitivity"] = "restricted"
        if values:
            KnowledgeEntry.objects.filter(pk=candidate.entry_id).update(**values)


class Migration(migrations.Migration):
    dependencies = [("platform_core", "0134_derived_audience")]

    operations = [migrations.RunPython(keep, migrations.RunPython.noop, elidable=False)]
