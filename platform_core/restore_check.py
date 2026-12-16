"""Is a restored database whole? Checks you can run, numbers only (review §7.4).

Backups, high availability and point-in-time recovery belong to whoever runs
the database; this platform cannot prove them. What it can prove is the other
half: that the copy it is now running on is consistent, and how it compares
with the system it was copied from. `manage.py verify_restore` runs both.

**Checks every sound database passes** (`checks`): each fails the command.

- every migration applied, and every index and unique key its models name there and
  built, with row security on every table it belongs on: a dump restored past an
  error holds every row without them, and nothing on a page shows it;
- every source's stored digest is the SHA-256 of its stored text, retired ones
  included - a citation verifies against exactly that pair;
- every graph version recorded as rows reads back exactly as its JSON;
- every published version loads;
- no source written from restricted records is open to more people than they are
  (`audience.py`);
- every original kept is in the store, and its bytes hash to the SHA-256
  recorded at upload (`--no-originals` skips reading them; a bucket that does
  not answer fails the check, never "missing");
- PostgreSQL's audit partitions are made ahead and the default one empty.

**Figures compared with the source** (`figures`): counts and fingerprints,
never a title, a text or a name - so a manifest can be kept beside a backup and
read by whoever restores it. `--record <file>` writes them on the live system
when the backup is taken; `--compare <file>` reads them after the restore, and
a difference fails the command: rows missing, sources or publications not the
same, a benchmark finding less, a credential or masking key the restored
system cannot read. The newest audit event, source and receipt are the
**recovered data point**, shown beside the manifest's, and the run's own
elapsed time is printed and kept, since the review asks for both.

Queued work is reported, not judged: a job a dead process held is put back by
the maintenance lane when its lease ends (`jobs.reclaim_expired`), and that is
the recovery of interrupted work - this says how many there are.

Nothing here writes to the database, calls a model or reaches the network
beyond the originals' store.
"""

import hashlib
import json
import time
from dataclasses import asdict, dataclass, field

from django.db import connection
from django.utils import timezone

#: Bumped when a figure changes meaning, so an old manifest is not misread.
MANIFEST_VERSION = 1
#: Rows read at a time where content is read.
BATCH = 200


@dataclass
class Check:
    key: str
    label: str
    ok: bool
    detail: str
    counts: dict = field(default_factory=dict)


def digest(rows):
    """One fingerprint over sorted rows of ids and digests - never their text."""
    hashed = hashlib.sha256()
    for row in sorted(rows):
        hashed.update("|".join(str(part) for part in row).encode())
        hashed.update(b"\n")
    return hashed.hexdigest()


# ── checks every sound database passes ───────────────────────────────────────


def _migrations():
    from django.db.migrations.executor import MigrationExecutor

    executor = MigrationExecutor(connection)
    pending = executor.migration_plan(executor.loader.graph.leaf_nodes())
    return Check(
        "migrations",
        "Every migration applied",
        not pending,
        "The schema is the code's." if not pending
        else f"{len(pending)} migrations not applied: run apply_migrations before serving.",
        {"pending": len(pending)},
    )


def _indexes():
    """Every index and key, by table: {table: {name: how it is introspected}}."""
    from django.apps import apps

    with connection.cursor() as cursor:
        return {
            model._meta.db_table: connection.introspection.get_constraints(
                cursor, model._meta.db_table)
            for model in apps.get_models(include_auto_created=True) if model._meta.managed
        }


def _schema():
    """What a row count cannot show: indexes, unique keys and row security.

    `django_migrations` is restored like any other table, so it says the schema is
    whole whether or not the statements that make it succeeded.
    """
    from django.apps import apps

    from . import tenancy

    held = _indexes()
    missing = sorted(
        one.name for model in apps.get_models() if model._meta.managed
        for one in (*model._meta.indexes, *model._meta.constraints)
        if one.name not in held[model._meta.db_table]
    )
    invalid, unsecured = [], []
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                "WHERE c.relnamespace = current_schema()::regnamespace "
                "AND NOT (i.indisvalid AND i.indisready) ORDER BY 1")
            invalid = [name for (name,) in cursor.fetchall()]
            cursor.execute(
                "SELECT c.relname FROM pg_class c JOIN pg_policy p ON p.polrelid = c.oid "
                "WHERE c.relnamespace = current_schema()::regnamespace "
                "AND c.relrowsecurity AND c.relforcerowsecurity")
            secured = {name for (name,) in cursor.fetchall()}
        unsecured = sorted(tenancy.narrowed() - secured)
    said = [
        f"{len(names)} {what} ({', '.join(names[:5])}{', ...' if len(names) > 5 else ''})"
        for names, what in ((missing, "missing"), (invalid, "not built"),
                            (unsecured, "without row security")) if names
    ]
    return Check(
        "schema",
        "Indexes, unique keys and row security are in place",
        not said,
        "Every one the code names is there." if not said
        else "; ".join(said) + ": restore again from the backup, or make each as its "
        "migration does, before serving.",
        {"missing": len(missing), "invalid": len(invalid), "unsecured": len(unsecured)},
    )


def _source_digests():
    from .models import KnowledgeEntry

    checked = wrong = 0
    rows = KnowledgeEntry.objects.order_by("pk").values_list("pk", "digest", "content")
    for _pk, stored, content in rows.iterator(chunk_size=BATCH):
        checked += 1
        if hashlib.sha256(content.encode()).hexdigest() != stored:
            wrong += 1
    return Check(
        "source_digests",
        "Every source's digest matches its text",
        wrong == 0,
        f"All {checked} sources hash to their stored digest." if not wrong
        else f"{wrong} of {checked} sources do not hash to their stored digest: their text "
        "or digest was not restored as written, and their citations will not verify.",
        {"sources": checked, "wrong": wrong},
    )


def _graph_rows():
    from . import graph_store

    wrong = graph_store.mismatched()
    return Check(
        "graph_rows",
        "Graph versions read back exactly",
        not wrong,
        "Every recorded graph version reads back as its JSON." if not wrong
        else f"{len(wrong)} graph versions do not read back as their JSON.",
        {"wrong": len(wrong)},
    )


def _published():
    from .models import GraphRevision

    loaded = broken = 0
    for revision in GraphRevision.objects.filter(published_at__isnull=False).iterator(
        chunk_size=20
    ):
        data = revision.data
        if isinstance(data, dict) and isinstance(data.get("sources"), list):
            loaded += 1
        else:
            broken += 1
    return Check(
        "published",
        "Every published version loads",
        broken == 0,
        f"All {loaded} published versions load." if not broken
        else f"{broken} published versions do not load.",
        {"published": loaded, "broken": broken},
    )


def _originals():
    from .models import Document
    from .originals import sha256_of, store

    kept = (
        Document.objects.filter(original_removed_at__isnull=True)
        .exclude(status__in=["pending", "fetching", "deleted"])
        .exclude(sha256="")
        .select_related("application__product__portfolio")
        .order_by("pk")
    )
    checked = missing = wrong = unanswered = 0
    files = store()
    for document in kept.iterator(chunk_size=BATCH):
        checked += 1
        try:
            if not files.exists(document.application, document.pk):
                missing += 1
                continue
            with files.opened(document.application, document.pk) as path:
                if sha256_of(path) != document.sha256:
                    wrong += 1
        except FileNotFoundError:
            missing += 1
        except OSError:
            unanswered += 1
    ok = not (missing or wrong or unanswered)
    said = [
        f"{missing} missing" if missing else "",
        f"{wrong} whose bytes differ from the upload" if wrong else "",
        f"{unanswered} the store did not answer for" if unanswered else "",
    ]
    return Check(
        "originals",
        "Every original kept is stored, byte for byte",
        ok,
        f"All {checked} originals kept are stored and hash to their upload." if ok
        else f"Of {checked} originals kept: " + ", ".join(s for s in said if s) + ".",
        {"originals": checked, "missing": missing, "wrong": wrong, "unanswered": unanswered},
    )


def _derived_audiences():
    """No source is readable by somebody the records it was written from are not."""
    from .audience import wider_than_records

    wide = len(wider_than_records())
    return Check(
        "derived_audiences",
        "Sources written from restricted records keep their audience",
        not wide,
        "None is open to somebody who may not open every record it was written from."
        if not wide
        else f"{wide} source{'' if wide == 1 else 's'} written from restricted records "
        f"{'is' if wide == 1 else 'are'} open to people who may not open them. The "
        "maintenance lane puts this right within ten minutes; keep people out until it has.",
        {"wide": wide},
    )


def _partitions():
    from . import partitions

    if connection.vendor != "postgresql":
        return None
    said = partitions.problems(partitions.status())
    return Check(
        "partitions",
        "Audit partitions are made ahead",
        not said,
        "The audit table has months made ahead and an empty default partition." if not said
        else "; ".join(said) + ": run apply_migrations or manage.py partitions as the owner.",
        {"problems": len(said)},
    )


def checks(originals=True):
    found = [_migrations()]
    if found[0].ok:
        found += [_schema(), _source_digests(), _graph_rows(), _published(), _derived_audiences()]
        if originals:
            found.append(_originals())
        partition = _partitions()
        if partition is not None:
            found.append(partition)
    return found


# ── figures compared with the system it was copied from ─────────────────────


def _benchmark_found(apps):
    """Benchmark questions whose expected source the answering version finds - free."""
    from .benchmark import score
    from .graphs import published_revision
    from .models import BenchmarkQuestion

    asked = found = 0
    for app in apps:
        questions = list(BenchmarkQuestion.objects.filter(application=app).order_by("pk"))
        if not questions:
            continue
        revision = published_revision(app.pk)
        if revision is None:
            continue
        for result in score(app, revision, questions):
            asked += 1
            found += result["rank"] is not None
    return asked, found


def _unreadable_secrets(apps):
    """Applications whose model credential or masking key this system cannot read."""
    from .ai import credential_problem
    from .masking import key_source, kinds_for
    from .models import AIConfiguration

    credentials = keys = 0
    for app in apps:
        providers = set(
            AIConfiguration.objects.filter(application=app, enabled=True)
            .exclude(model="")
            .values_list("provider", flat=True)
        )
        if any(credential_problem(app, provider) for provider in providers):
            credentials += 1
        if kinds_for(app.pk) and not key_source(app.pk):
            keys += 1
    return credentials, keys


def figures():
    """Counts, fingerprints and the newest rows - what a manifest keeps."""
    from django.db.models import Max

    from .models import (
        AIUsage,
        Application,
        ApplicationGrant,
        AuditEvent,
        Document,
        GraphRevision,
        KnowledgeEntry,
        User,
    )
    from .policy import LIVE

    apps = list(Application.objects.filter(**LIVE).order_by("pk"))
    active = KnowledgeEntry.objects.filter(active=True)
    published = {}
    for app_id, number in (
        GraphRevision.objects.filter(published_at__isnull=False)
        .order_by("application_id", "-published_at", "-number")
        .values_list("application_id", "number")
    ):
        published.setdefault(str(app_id), number)
    asked, found = _benchmark_found(apps)
    credentials, keys = _unreadable_secrets(apps)
    newest = {
        "audit_event": AuditEvent.objects.aggregate(at=Max("created_at"))["at"],
        "source": KnowledgeEntry.objects.aggregate(at=Max("created_at"))["at"],
        "receipt": AIUsage.objects.aggregate(at=Max("created_at"))["at"],
    }
    return {
        "counts": {
            "applications": len(apps),
            "users": User.objects.count(),
            "grants": ApplicationGrant.objects.count(),
            "sources_active": active.count(),
            "sources_all": KnowledgeEntry.objects.count(),
            "documents": Document.objects.count(),
            "graph_versions": GraphRevision.objects.count(),
            "audit_events": AuditEvent.objects.count(),
            "receipts": AIUsage.objects.count(),
            "benchmark_asked": asked,
            "benchmark_found": found,
            "credentials_unreadable": credentials,
            "masking_keys_unreadable": keys,
            "indexes": sum(
                1 for table in _indexes().values() for one in table.values()
                if one["index"] or one["unique"] or one["primary_key"]
            ),
        },
        "fingerprints": {
            "sources": digest(active.values_list("pk", "digest")),
            "published": digest(published.items()),
            "documents": digest(Document.objects.values_list("pk", "sha256")),
        },
        "newest": {key: value.isoformat() if value else None for key, value in newest.items()},
    }


#: Figures that must not be higher after a restore than before it.
NOT_MORE = {"credentials_unreadable", "masking_keys_unreadable"}
#: Figures that may be higher: a deploy after the restore makes indexes of its own.
NOT_FEWER = {"indexes"}


def compare(before, now):
    """Differences between a manifest and this system, as sentences. Empty is whole."""
    said = []
    if before.get("manifest_version") != MANIFEST_VERSION:
        return [f"The manifest is version {before.get('manifest_version')}, "
                f"this check reads version {MANIFEST_VERSION}: record a new one."]
    for key, then in before["figures"]["counts"].items():
        found = now["counts"].get(key)
        if key in NOT_MORE:
            if found is not None and found > then:
                said.append(f"{key}: {found}, was {then}")
        elif key in NOT_FEWER and found is not None and found >= then:
            continue
        elif found != then:
            said.append(f"{key}: {found}, was {then}")
    for key, then in before["figures"]["fingerprints"].items():
        if now["fingerprints"].get(key) != then:
            said.append(f"{key} are not the same as when the manifest was recorded")
    return said


def queued_work(now=None):
    from .models import Job

    now = now or timezone.now()
    jobs = Job.objects.all()
    return {
        "waiting": jobs.filter(status="queued").count(),
        "held_by_a_stopped_process": jobs.filter(
            status="running", lease_expires_at__lt=now
        ).count(),
        "running": jobs.filter(status="running", lease_expires_at__gte=now).count(),
        "dead": jobs.filter(status="dead").count(),
    }


def manifest():
    """What `--record` writes: figures, the time, and nothing anyone wrote."""
    return {
        "manifest_version": MANIFEST_VERSION,
        "recorded_at": timezone.now().isoformat(),
        "database": connection.vendor,
        "figures": figures(),
    }


def run(originals=True, before=None):
    """Everything `verify_restore` reports. `ok` is the command's exit."""
    started = time.monotonic()
    found = checks(originals=originals)
    now = figures() if all(check.ok for check in found[:1]) else None
    differences = compare(before, now) if before is not None and now is not None else []
    elapsed = time.monotonic() - started
    return {
        "ok": all(check.ok for check in found) and not differences,
        # Compared with what was backed up, and every file read: sound is not the same
        # as nothing lost. This is what gate D4 asks for.
        "complete": originals and before is not None and now is not None,
        "checks": [asdict(check) for check in found],
        "figures": now,
        "compared_with": before.get("recorded_at") if before else None,
        "differences": differences,
        "queued_work": queued_work(),
        "elapsed_seconds": round(elapsed, 2),
    }


def read_manifest(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)
