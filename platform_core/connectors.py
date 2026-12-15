"""Read-only imports from external systems. Credentials are mounted per application.

The kinds themselves live in connector_kinds.py; everything here is kind-agnostic,
so a new system is an entry in that registry rather than another import pipeline.

Two boundaries this file exists to hold:

* Every outbound call goes through `fetching.fetch` inside the adapters. Jira and
  ServiceNow take a base URL from the user, so an unchecked fetch here would be a
  request forgery tool aimed at whatever the server can reach.
* Imported text is knowledge, never instruction. It lands in KnowledgeEntry the
  same way an uploaded document does, and is quoted and verified the same way.
"""

import hashlib
import logging
import time
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_http_methods

from .connector_kinds import KINDS, MAX_BODY_CHARACTERS, complete, kind_for
from .masking import stored_content
from .models import Application, Connector, KnowledgeEntry
from .permissions import (
    EXPIRES_HOURS,
    SUPPORTED,
    backlog,
    enforce,
    require_classified,
    sharing_mode,
    why_not_restricted,
)
from .policy import LIVE
from .services import audit, feature_enabled
from .workbench import access, add_knowledge

logger = logging.getLogger("digitalbrain.connectors")


def credential(app, kind):
    """The mounted secret for one connector kind, or "" when none is mounted.

    One file per kind per application, matching the platform's secret rule. Two
    connectors of the same kind in one application therefore share a credential -
    a deliberate consequence of that rule, not an oversight.
    """
    from .secrets import application_secret

    return application_secret(app, kind)


def credential_location(app, kind):
    """Where this application's secret for one kind belongs, and whether it is there.

    The value is never included. A screen that tells someone to mount a file
    without saying which file, in which directory, is a screen they cannot act
    on - which is what sent people to the filesystem to guess.
    """
    from .secrets import manageable_here, source_of

    name = f"{kind}_{app.pk}"
    directory = str(settings.SECRET_DIRECTORY)
    return {
        "name": name,
        "directory": directory,
        "path": str(Path(directory) / name),
        "mounted": bool(credential(app, kind)),
        "source": source_of(app, kind),
        "manageable": manageable_here(),
    }


def allowed_kinds(app):
    """The connector kinds this application's owner chose, in registry order.

    A kind switched off is not offered, cannot be added or edited, and its
    existing connectors stop importing - by hand or on a schedule.
    """
    from .services import connector_feature

    return [kind for kind in KINDS if feature_enabled(connector_feature(kind), app)]


def owner_access(user, app_id):
    app, grant = access(user, app_id, "connectors")
    if grant.role != "owner":
        raise PermissionDenied
    return app, grant


#: What an empty result means, for the kinds where it is worth saying. An empty
#: board or table is rarely what someone configured a connector for, and "ok
#: with nothing in it" read as working. GitHub is absent: a repository with no
#: open issues is an ordinary answer.
EMPTY_RESULT = {
    "servicenow": (
        "ServiceNow returned no records. Check the instance, account read access, "
        "table and filters."
    ),
    "jira": (
        "Jira accepted the credential but returned no issues. Check the JQL filter "
        "and that the account can browse the project."
    ),
}


#: How often a scheduled import reads the whole filter rather than what changed
#: since its high-water mark. Only a full read may prune, and it is also what
#: catches a change the mark missed.
FULL_READ_EVERY = timedelta(days=1)
#: How far before the mark a read since it starts: a source's clock and its
#: search index are not this platform's, and re-reading a few minutes costs
#: nothing - an unchanged record matches its digest and is skipped.
OVERLAP = timedelta(minutes=5)


def changes_since(connector, kind, now):
    """Where a scheduled import of `connector` starts reading, or None for all of it.

    From the mark only when the kind can read that way, a full read has set a
    mark, and that full read is under `FULL_READ_EVERY` old.
    """
    if not kind.incremental or connector.high_water is None:
        return None
    if connector.last_full_read_at is None or now - connector.last_full_read_at >= FULL_READ_EVERY:
        return None
    return connector.high_water - OVERLAP


def high_water(records, previous):
    """The newest change among `records`, never earlier than the mark before.

    Whatever order a read took, the newest change it saw is safe to read from:
    a full read is newest first, so it saw the newest; a read since the mark is
    oldest first, so everything before its newest was read too.
    """
    found = [parse_datetime(record.updated) for record in records if record.updated]
    newest = max((when for when in found if when is not None), default=None)
    if newest is None or (previous is not None and newest < previous):
        return previous
    return newest


def sync(user, connector_id, app_id, incremental=False):
    """Import one connector's records as knowledge. Returns how many changed.

    The provider call happens outside the transaction; only the writes are inside
    it, so a slow or hanging instance never holds a database lock.

    `incremental` - a scheduled import - reads only what changed since the
    connector's high-water mark where its kind can (`changes_since`). A button
    press always reads the whole filter, and only a whole read prunes.
    """
    app, _ = owner_access(user, app_id)
    if not feature_enabled("knowledge", app):
        raise PermissionDenied
    connector = get_object_or_404(Connector, pk=connector_id, application=app)
    if not connector.enabled:
        raise ValidationError("Enable this connector before importing.")
    if connector.kind not in allowed_kinds(app):
        message = (
            f"{kind_for(connector.kind).label} is switched off for this application. "
            "Tick it under Settings › Features to import from it again."
        )
        finish(connector, "failed", 0, time.monotonic(), message)
        raise ValidationError(message)
    kind = kind_for(connector.kind)
    secret = credential(app, connector.kind)
    if kind.credential_required and not secret:
        raise ValidationError(
            f"Mount a credential for this application as {connector.kind}_{app.pk} "
            "in the configured secret directory before importing."
        )
    # Before any call goes out: an unclassified connector reads nothing.
    try:
        require_classified(connector)
    except ValidationError as refusal:
        finish(connector, "failed", 0, time.monotonic(), " ".join(refusal.messages))
        raise
    started = time.monotonic()
    since = changes_since(connector, kind, timezone.now()) if incremental else None
    try:
        if since is None:
            records = kind.records(connector.config, secret)
        else:
            records = kind.records(connector.config, secret, since=since)
    except ValidationError as failure:
        finish(connector, "failed", 0, started, " ".join(failure.messages))
        raise
    with transaction.atomic():
        app, current = access(user, app_id, "connectors")
        locked = Connector.objects.select_for_update().get(pk=connector.pk)
        # Re-check everything the run was authorised on: it may have changed while
        # the external system was answering.
        if current.role != "owner" or not locked.enabled or locked.config != connector.config:
            raise PermissionDenied
        # The classification is part of what the run was authorised on.
        if sharing_mode(locked) != sharing_mode(connector):
            raise PermissionDenied
        count = 0
        for record in records:
            content = (record.title + "\n\n" + record.body)[:MAX_BODY_CHARACTERS]
            # Compared as it would be stored: with masking on, the stored digest is
            # of the masked text, and the raw one would re-import every record.
            digest = hashlib.sha256(stored_content(app.pk, content).encode()).hexdigest()
            existing = KnowledgeEntry.objects.filter(
                application=app, source=record.url, active=True
            )
            if existing.filter(digest=digest).exists():
                continue
            previous = existing.values_list("access_principals", flat=True).first()
            # Prior revisions stay immutable for plan hashes and audit evidence.
            existing.update(active=False)
            entry = add_knowledge(user, app_id, record.title, content, source=record.url)
            if locked.enforce_permissions:
                # Closed until checked - with no check date nobody is shown it
                # (`permissions.expired`) - and checked first below.
                KnowledgeEntry.objects.filter(pk=entry.pk).update(
                    access_principals=previous if previous is not None else [],
                    access_checked_at=None,
                )
            if locked.kind == "servicenow" and locked.config.get("table") == "incident":
                from .serviceops_triage import profile

                profile(entry)
            count += 1
        # What did not change since the mark is not absent: only a whole read prunes.
        pruned = prune(locked, app, kind, records) if since is None else 0
        # Nothing changed since the mark is an ordinary answer, not an empty filter.
        empty = EMPTY_RESULT.get(locked.kind) if not records and since is None else None
        finish(locked, "empty" if empty else "ok", count, started, empty or "")
        marks = {"high_water": high_water(records, locked.high_water)}
        if since is None:
            marks["last_full_read_at"] = timezone.now()
        Connector.objects.filter(pk=locked.pk).update(**marks)
        audit(
            user,
            "connector.synced",
            locked.pk,
            app.product.portfolio.organization,
            details={
                "kind": locked.kind,
                "imported": count,
                "seen": len(records),
                "pruned": pruned,
                "since": since.isoformat() if since else "",
            },
        )
    # Who may open what: after the commit, because it asks the source system
    # once per member and issue and must not hold the import's locks meanwhile.
    from .permissions import check_after_sync

    check_after_sync(locked, app, secret)
    if count or pruned:
        # After the commit, so a slow build never holds the import's locks.
        from .ops_graph import ensure_current

        ensure_current(app)
    return count


def prune(connector, app, kind, records):
    """Retire knowledge for records this connector no longer returns.

    Three conditions, and all three are load-bearing:

    * The owner ticked `prune_missing`. Absence only means deletion when the
      filter returns the whole set; under `updated >= -30d` it means the ticket
      is old. Only the person who wrote the filter knows which they have.
    * The result was not truncated. At `MAX_RECORDS` the set is a page, not an
      answer, and everything past the cap would look deleted. A kind that pages
      says whether it reached the end instead (`connector_kinds.complete`).
    * No other enabled connector shares this namespace. Two connectors onto one
      Jira site with different filters would otherwise retire each other's
      imports, each correctly concluding the records are not in *its* results.

    Retiring is `active=False`, the same supersede the loop above performs. The
    rows stay for plan hashes and audit evidence; nothing is deleted.
    """
    # An empty response can also mean that provider permissions changed. Never
    # retire every imported source on that ambiguous signal.
    if not records or not connector.prune_missing or not complete(records):
        return 0
    try:
        namespace = kind.namespace(connector.config)
    except KeyError:
        return 0
    rivals = Connector.objects.filter(application=app, kind=connector.kind, enabled=True).exclude(
        pk=connector.pk
    )
    for rival in rivals:
        try:
            if kind.namespace(rival.config) == namespace:
                return 0
        except KeyError:
            continue
    return (
        KnowledgeEntry.objects.filter(application=app, active=True, source__startswith=namespace)
        .exclude(source__in=[record.url for record in records])
        .update(active=False)
    )


def finish(connector, status, count, started, error):
    """Record the outcome on the row, so a failure leaves a visible trace."""
    Connector.objects.filter(pk=connector.pk).update(
        last_status=status,
        last_error=error[:500],
        last_count=count if status in {"ok", "empty"} else connector.last_count,
        last_synced_at=timezone.now() if status in {"ok", "empty"} else connector.last_synced_at,
        # Always, on both paths. The schedule counts from the attempt, so a
        # connector whose instance is down waits its interval rather than being
        # retried on every tick of the lane.
        last_attempt_at=timezone.now(),
        last_duration_ms=int((time.monotonic() - started) * 1000),
    )


@login_required
@require_http_methods(["GET", "POST"])
def connectors(request, pk):
    """List an application's connectors, and act on one of them."""
    app, grant = owner_access(request.user, pk)
    rows = Connector.objects.filter(application=app)
    if request.method == "POST":
        action = request.POST.get("action")
        connector = get_object_or_404(Connector, pk=request.POST.get("connector"), application=app)
        if action == "sync":
            try:
                count = sync(request.user, connector.pk, pk)
            except ValidationError as failure:
                messages.error(request, " ".join(failure.messages))
            else:
                connector.refresh_from_db(fields=["last_status", "last_error"])
                if connector.last_status == "empty":
                    messages.warning(request, connector.last_error)
                else:
                    messages.success(
                        request,
                        f"Imported {count} new or updated record(s) from {connector.name}."
                        if count
                        else f"{connector.name} had nothing new to import.",
                    )
        elif action in {"enable", "disable"}:
            Connector.objects.filter(pk=connector.pk).update(enabled=action == "enable")
            audit(
                request.user,
                f"connector.{action}d",
                connector.pk,
                app.product.portfolio.organization,
            )
            messages.success(request, f"{connector.name} {action}d.")
        elif action == "delete":
            audit(
                request.user,
                "connector.deleted",
                connector.pk,
                app.product.portfolio.organization,
                details={"kind": connector.kind, "name": connector.name},
            )
            connector.delete()
            messages.success(
                request, f"{connector.name} removed. Knowledge it already imported is kept."
            )
        else:
            messages.error(request, "Unknown connector action.")
        return redirect("connectors", pk=pk)
    now = timezone.now()
    return render(
        request,
        "connectors.html",
        {
            "application": app,
            "grant": grant,
            "connectors": [
                {
                    "row": row,
                    "kind": KINDS.get(row.kind),
                    "target": KINDS[row.kind].identity(row.config) if row.kind in KINDS else "",
                    "credential": bool(credential(app, row.kind)),
                    "schedule": dict(SYNC_INTERVALS).get(row.sync_interval_minutes, ""),
                    "since": (
                        changes_since(row, KINDS[row.kind], now) if row.kind in KINDS else None
                    ),
                    # Counts and ages only; None where the connector does not enforce.
                    "permissions": backlog(row, app, now),
                    "sharing": sharing_mode(row),
                }
                for row in rows
            ],
            "kinds": [KINDS[kind] for kind in allowed_kinds(app)],
            "expires_hours": EXPIRES_HOURS,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def connector_form(request, pk, connector_id=None):
    """Add a connector of a chosen kind, or edit an existing one."""
    app, grant = owner_access(request.user, pk)
    connector = (
        get_object_or_404(Connector, pk=connector_id, application=app) if connector_id else None
    )
    key = connector.kind if connector else request.GET.get("kind", "")
    allowed = allowed_kinds(app)
    if key not in KINDS:
        return render(
            request,
            "connector_choose.html",
            {"application": app, "grant": grant, "kinds": [KINDS[kind] for kind in allowed]},
        )
    if key not in allowed:
        # Deny by default: a kind the owner switched off reads as absent.
        raise Http404
    kind = KINDS[key]
    initial = dict(connector.config) if connector else {}
    if connector:
        initial["name"] = connector.name
    form = kind.form(request.POST or None, initial=initial)
    name_field = forms_name(request, connector, kind)
    schedule = forms_schedule(request, connector)
    if request.method == "POST" and form.is_valid() and name_field["value"]:
        config = {field: value for field, value in form.cleaned_data.items()}
        with transaction.atomic():
            if connector is None:
                connector = Connector(application=app, kind=key, created_by=request.user)
            connector.name = name_field["value"]
            if connector.config != config:
                # A different filter is a different set: its mark says nothing
                # about it, and the next scheduled import reads it whole.
                connector.high_water = connector.last_full_read_at = None
            connector.config = config
            connector.sync_interval_minutes = schedule["interval"]
            connector.prune_missing = schedule["prune"]
            was_enforcing = connector.enforce_permissions
            was_shared = connector.shared_approved_at is not None
            connector.enforce_permissions = schedule["enforce"] and key in SUPPORTED
            if schedule["shared"] and not connector.enforce_permissions:
                if not was_shared:
                    connector.shared_approved_by = request.user
                    connector.shared_approved_at = timezone.now()
            else:
                connector.shared_approved_by = None
                connector.shared_approved_at = None
            try:
                connector.full_clean(exclude=["created_by"])
                connector.save()
            except ValidationError as failure:
                messages.error(request, " ".join(failure.messages))
                return redirect("connectors", pk=pk)
            if connector.enforce_permissions != was_enforcing:
                enforce(connector, app, connector.enforce_permissions)
            audit(
                request.user,
                "connector.saved",
                connector.pk,
                app.product.portfolio.organization,
                details={
                    "kind": key,
                    "name": connector.name,
                    "enforce_permissions": connector.enforce_permissions,
                    "sharing": sharing_mode(connector),
                },
            )
            if (connector.shared_approved_at is not None) != was_shared:
                audit(
                    request.user,
                    "connector.sharing_approved"
                    if connector.shared_approved_at
                    else "connector.sharing_withdrawn",
                    connector.pk,
                    app.product.portfolio.organization,
                    details={"kind": key},
                )
        messages.success(request, f"{connector.name} saved.")
        return redirect("connectors", pk=pk)
    return render(
        request,
        "connector_form.html",
        {
            "application": app,
            "grant": grant,
            "kind": kind,
            "form": form,
            "connector": connector,
            "name_field": name_field,
            "schedule": schedule,
            "permissions_supported": key in SUPPORTED,
            "why_not_restricted": why_not_restricted(key),
            "secret_name": f"{key}_{app.pk}",
            "credential": bool(credential(app, key)),
            "location": credential_location(app, key),
        },
    )


def forms_schedule(request, connector):
    """How often this connector imports by itself, and whether it prunes.

    Kept beside the name rather than inside the kind's form: every system is
    imported on the same schedule mechanism, so repeating these two fields in
    three per-kind forms would be three places for them to drift.
    """
    if request.method == "POST":
        try:
            interval = int(request.POST.get("interval") or 0)
        except ValueError:
            interval = 0
        if interval not in dict(SYNC_INTERVALS):
            interval = 0
        prune_missing = request.POST.get("prune") == "on"
        enforce = request.POST.get("enforce") == "on"
        shared = request.POST.get("shared") == "on"
    else:
        interval = connector.sync_interval_minutes if connector else 0
        prune_missing = connector.prune_missing if connector else False
        enforce = connector.enforce_permissions if connector else False
        shared = bool(connector and connector.shared_approved_at)
    return {
        "shared": shared,
        "interval": interval,
        "prune": prune_missing,
        "enforce": enforce,
        "choices": [
            {"value": value, "label": label, "selected": value == interval}
            for value, label in SYNC_INTERVALS
        ],
    }


def forms_name(request, connector, kind):
    """The connector's display name, kept out of the kind-specific form."""
    if request.method == "POST":
        value = (request.POST.get("name") or "").strip()[:120]
    else:
        value = connector.name if connector else kind.label
    return {"value": value, "error": "" if value or request.method == "GET" else "Enter a name."}


#: What an owner may choose on the form. Nothing shorter than a quarter of an
#: hour: an import is a full pull of up to a hundred records against somebody
#: else's rate limit, and a ticket board does not change faster than a person
#: can read it.
SYNC_INTERVALS = [
    (0, "Manual only"),
    (15, "Every 15 minutes"),
    (60, "Every hour"),
    (240, "Every 4 hours"),
    (1440, "Once a day"),
]


def is_due(connector, now):
    if not connector.enabled or connector.sync_interval_minutes <= 0:
        return False
    if connector.last_attempt_at is None:
        return True
    return connector.last_attempt_at <= now - timedelta(minutes=connector.sync_interval_minutes)


def due_connectors():
    """Every enabled connector whose interval has elapsed, longest waiting first.

    Ordered by how long it has been waiting, so a single slow instance cannot
    starve every other connector behind it.
    """
    now = timezone.now()
    # Only where the application is live: a disabled one's schedule waits,
    # unchanged, for it to be turned back on, rather than failing every tick.
    candidates = Connector.objects.filter(
        enabled=True,
        sync_interval_minutes__gt=0,
        application__in=Application.objects.filter(**LIVE),
    ).order_by(
        models.F("last_attempt_at").asc(nulls_first=True)
    )
    return [connector for connector in candidates if is_due(connector, now)]


def due_connector():
    """The next enabled connector whose interval has elapsed, or None."""
    due = due_connectors()
    return due[0] if due else None


def schedule_due():
    """Ask for an import of every connector that is due. One waiting job each.

    A lane step that returns False: asking is not work, and a connector stays
    due until its import writes `last_attempt_at`, so asking again on the next
    tick folds into the job already waiting.
    """
    from .jobs import enqueue

    for connector in due_connectors():
        enqueue("connector_sync", connector.pk, application_id=connector.application_id)
    return False


def scheduled_job(job):
    """The `connector_sync` job. Due is asked again: the job may have waited
    behind a button press, or behind another job for the same connector."""
    connector = Connector.objects.select_related("created_by").filter(pk=job.subject).first()
    if connector is None or not is_due(connector, timezone.now()):
        return
    run_scheduled(connector)


def process_next_connector():
    """Run the longest-waiting scheduled import. Returns True when there was one.

    The connectors lane runs `connector_sync` jobs instead; this is the same
    import without the queue, for tests and a one-off catch-up.
    """
    connector = due_connector()
    if connector is None:
        return False
    run_scheduled(connector)
    return True


def run_scheduled(connector):
    """Run one scheduled import.

    **An unattended run is still somebody's run.** It is performed as the person
    who created the connector, and `sync` re-checks their owner grant exactly as
    it does for a button press - so revoking a grant stops the schedule with no
    extra code, the same property API tokens have. A connector whose creator has
    been removed or demoted stops and says so on the row rather than falling back
    to some privileged identity, because there isn't one.
    """
    started = time.monotonic()
    if connector.created_by is None or not connector.created_by.is_active:
        finish(
            connector,
            "failed",
            0,
            started,
            "Scheduled import needs the person who created this connector. "
            "Import it by hand, or recreate it.",
        )
        return
    try:
        count = sync(
            connector.created_by, connector.pk, connector.application_id, incremental=True
        )
    except PermissionDenied:
        finish(
            connector,
            "failed",
            0,
            started,
            "Scheduled import stopped: the person who created this connector no "
            "longer owns this application.",
        )
    except (ValidationError, Http404):
        # sync already recorded the reason on the row, or the application is
        # gone. Either way the lane keeps going.
        pass
    else:
        logger.info(
            "scheduled import finished",
            extra={
                "event": "connector_scheduled_sync",
                "connector_id": str(connector.pk),
                "kind": connector.kind,
                "imported": count,
            },
        )
