"""Clearing an organization's work between demonstrations.

Nothing else in this platform deletes a run, a graph version or a code
snapshot. Every record that matters is kept because it is the account of what
was done and what it cost; disabling is the supported answer, and it is the
right one for a real deployment.

A demonstration instance is the case that argument does not cover. The same
story is told a dozen times, and each telling needs the *work* back at its
start - no knowledge graph, no code graph, no runs - while the *setup* a
demonstration takes time to build stays: the applications, their connectors,
credentials, sources, AI settings, features and people. This used to delete the
applications and everything beneath them, which meant rebuilding connectors and
re-entering credentials before every telling. It now removes exactly the
things a demonstration re-creates on screen:

* **the knowledge graph** - the working graph and every saved version. It stays
  gone: each application is left with an *idle* graph row carrying its
  sources' current fingerprint, which the background worker leaves alone until
  a source changes. Without it the worker saw sources with no graph and rebuilt
  a draft within a second, so the reset appeared not to have happened. A
  demonstration starts at "Generate graph". The cached extraction answers go
  too (`DocumentAIResult`, task `extract`): every rebuild carries them forward
  with no model call, so keeping them would put the AI relationships back on
  the first source change, unasked;
* **the code graph** - registered repositories and their snapshots, files and
  edges, so "Add repository" is a step again;
* **runs** - Code Factory runs with their phases, log, prepared changes, and the
  change plans and gaps they produced, and ServiceOps triage runs;
* **connector imports** - every record a Jira, ServiceNow or GitHub connector
  brought in, superseded revisions included, so "Import" is a step again. The
  connectors themselves stay, configured, with their last-import status
  cleared and its high-water mark with it, so its next scheduled import reads
  the whole filter again. A scheduled connector's interval restarts from the
  reset rather than finding itself long overdue and importing on the next
  worker tick - the same trap the graph fell into;
* **link sources** - a GitHub folder or SharePoint library pasted into
  Knowledge, with every document it brought in, their stored files and the
  knowledge read from them, so pasting the link is a step again. A source is
  an address, not a set-up connection: there is nothing to keep but the
  address itself. Documents somebody uploaded by hand are not an import and
  stay.

Everything else is kept as it is, including automatic graph refresh (carried
to the idle graph row), chat history (a conversation pinned
to a removed graph version is unpinned, not deleted), spend records and the
audit log.

It is fenced accordingly:

* `allow_demo_reset` in `config/local.toml`, off unless somebody writes it down,
  and **refused outright** by `load_config` under `mode = "production"` - the
  same treatment `claude_use_host_login` gets.
* Platform administrators only.
* The organization's name has to be typed. A button that clears a workspace
  should cost more than a click that could be a misclick.
"""

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import originals
from .connector_kinds import kind_for
from .graph_ai import EXTRACTION_TASK
from .graphs import fingerprint
from .models import (
    Application,
    AutomationRun,
    BenchmarkRun,
    ChangePlan,
    ChatConversation,
    CodeDocumentation,
    CodeFile,
    CodeRelationship,
    CodeRepository,
    CodeReview,
    CodeReviewFile,
    CodeSnapshot,
    Connector,
    Document,
    DocumentAIResult,
    FactoryRun,
    GraphElement,
    GraphRevision,
    IncidentProfile,
    KnowledgeEntry,
    KnowledgeGraph,
    KnowledgeMirror,
    KnowledgeSource,
    LearningCandidate,
    OperationsGraph,
    OpsEdge,
    OpsNode,
    PlanItem,
    ProposedChange,
    RunEvent,
    RunPhase,
    TriageHypothesis,
    TriageRun,
    TriageVerdict,
)
from .policy import require_platform_admin
from .services import audit

#: Deepest first. Each is PROTECT or CASCADE onto something above it, so the
#: order is not a preference - a delete out of order is refused by the
#: database, which is the protection working. Nothing outside this list points
#: at anything in it except `FactoryRun.code_snapshot`, which is SET_NULL and
#: goes with its run first anyway.
ORDER = (
    # What use taught: built from the runs, verdicts and answers below.
    (LearningCandidate, "application_id__in"),
    # Runs, and the plans they produced.
    (ProposedChange, "run__application_id__in"),
    (RunEvent, "run__application_id__in"),
    (RunPhase, "run__application_id__in"),
    (FactoryRun, "application_id__in"),
    (PlanItem, "plan__application_id__in"),
    (ChangePlan, "application_id__in"),
    # ServiceOps triage. A run PROTECTs the imported incident it triaged, so it
    # has to go before the imports below.
    (TriageVerdict, "hypothesis__run__application_id__in"),
    (TriageHypothesis, "run__application_id__in"),
    (TriageRun, "application_id__in"),
    # "Simulate run" on an automation: it PROTECTs the imported automation and
    # incident it names, and a reset with one recorded refused whole.
    (AutomationRun, "application_id__in"),
    # The operations graph, confirmed causes included: they name records the
    # reset is about to remove.
    (OpsEdge, "application_id__in"),
    (OpsNode, "application_id__in"),
    (OperationsGraph, "application_id__in"),
    # The code graph, and the reviews and documentation read from it.
    (CodeReviewFile, "review__application_id__in"),
    (CodeReview, "application_id__in"),
    (CodeDocumentation, "application_id__in"),
    (CodeRelationship, "snapshot__repository__application_id__in"),
    (CodeFile, "snapshot__repository__application_id__in"),
    (CodeSnapshot, "repository__application_id__in"),
    (CodeRepository, "application_id__in"),
    # The knowledge graph. Benchmark runs score its versions and go with them;
    # the questions are configuration and stay for the next build.
    (BenchmarkRun, "application_id__in"),
    (GraphElement, "application_id__in"),
    (GraphRevision, "application_id__in"),
    (KnowledgeGraph, "application_id__in"),
)

#: What the console lists before the button is pressed, in the words it uses.
LABELS = {
    "FactoryRun": "runs",
    "ChangePlan": "plans",
    "CodeRepository": "code repositories",
    "CodeSnapshot": "code snapshots",
    "GraphRevision": "graph versions",
}


#: How `QuerySet.delete` names source rows in the count it returns per model.
ENTRY_LABEL = KnowledgeEntry._meta.label

def imported(ids):
    """Knowledge a connector brought in, for these applications.

    An import is an ordinary entry with no document behind it, whose source is a
    record URL under its connector's namespace - the same test `connectors.prune`
    uses to decide what a connector owns. Documentation reverse-engineered from
    the code graph is counted with them: it was made from the graph a reset
    removes, and Code Graph is its connector. So are sources accepted from
    Knowledge → Learned, made from the runs and verdicts it removes.
    """
    from .code_knowledge import derived

    # Learned sources too: written from the runs and verdicts a reset removes.
    owned = Q(application_id__in=ids) & derived()
    for connector in Connector.objects.filter(application_id__in=ids):
        try:
            namespace = kind_for(connector.kind).namespace(connector.config)
        except (KeyError, ValidationError):
            continue
        owned |= Q(application_id=connector.application_id, source__startswith=namespace)
    return KnowledgeEntry.objects.filter(owned, document__isnull=True)


def allowed():
    """Whether this deployment offers the reset at all."""
    return bool(getattr(settings, "ALLOW_DEMO_RESET", False))


def application_ids(organization):
    return list(
        Application.objects.filter(product__portfolio__organization=organization).values_list(
            "pk", flat=True
        )
    )


def summary(organization):
    """What a reset would remove, for the screen to say before it is pressed."""
    ids = application_ids(organization)
    counts = {}
    for model, lookup in ORDER:
        label = LABELS.get(model.__name__)
        if label and ids:
            counts[label] = model.objects.filter(**{lookup: ids}).count()
    if ids:
        counts["imported records"] = imported(ids).filter(active=True).count()
        counts["link sources"] = KnowledgeSource.objects.filter(application_id__in=ids).count()
    return counts


@transaction.atomic
def reset(user, organization, typed_name):
    """Clear one organization's graphs and runs, keeping everything it is set up with.

    The name is typed rather than confirmed, because there is no undo. Compared
    case-sensitively and whole: "carepath" is not "CarePath", and a reset is not
    a place to be helpful about typing.
    """
    require_platform_admin(user)
    if not allowed():
        raise PermissionDenied("Demonstration reset is not enabled on this deployment.")
    if (typed_name or "") != organization.name:
        raise ValidationError(
            f"Type the organization's name exactly - {organization.name} - to "
            "confirm. Nothing was removed."
        )
    ids = application_ids(organization)
    # Automatic refresh is a standing request an owner made, which is setup: it
    # lives on the graph row the reset replaces, so it is carried to the new one.
    refreshing = dict(
        KnowledgeGraph.objects.filter(application_id__in=ids, auto_refresh_by__isnull=False)
        .values_list("application_id", "auto_refresh_by_id")
    )
    # So is an owner's "off": on is the default, so dropping it would switch it on.
    declined = set(
        KnowledgeGraph.objects.filter(
            application_id__in=ids, auto_refresh_declined=True
        ).values_list("application_id", flat=True)
    )
    removed = {}
    for model, lookup in ORDER:
        count, _ = model.objects.filter(**{lookup: ids}).delete()
        if count:
            removed[model.__name__] = count
    # What the model said while extracting the graph. Typing and review answers
    # are about sources a reset keeps, so they stay with them.
    count, _ = DocumentAIResult.objects.filter(
        application_id__in=ids, task=EXTRACTION_TASK
    ).delete()
    if count:
        removed["DocumentAIResult extraction"] = count
    entries = imported(ids)
    IncidentProfile.objects.filter(entry__in=entries).delete()
    # Records, not rows: each source's passages go with it and are not counted.
    count = entries.delete()[1].get(ENTRY_LABEL, 0)
    if count:
        removed["KnowledgeEntry imported"] = count
    sources = KnowledgeSource.objects.filter(application_id__in=ids)
    brought = Document.objects.filter(source__in=sources).select_related("application")
    for document in brought:
        # The original bytes first, as deleting a document does: a row removed
        # with its file left behind is storage nothing can find again.
        originals.store().delete(document.application, document.pk)
    read = KnowledgeEntry.objects.filter(document__in=brought)
    IncidentProfile.objects.filter(entry__in=read).delete()
    count = read.delete()[1].get(ENTRY_LABEL, 0)
    if count:
        removed["KnowledgeEntry from sources"] = count
    count, _ = brought.delete()
    if count:
        removed["Document from sources"] = count
    count, _ = sources.delete()
    if count:
        removed["KnowledgeSource"] = count
    # The connector reads as never imported, and its schedule counts from now.
    # Its high-water mark goes too: kept, the next scheduled import read only
    # what changed since it, so the records removed above never came back.
    Connector.objects.filter(application_id__in=ids).update(
        high_water=None,
        last_full_read_at=None,
        last_synced_at=None,
        last_attempt_at=timezone.now(),
        last_count=0,
        last_status="",
        last_error="",
        last_duration_ms=0,
    )
    # Idle, not absent: an application with sources and no graph row is exactly
    # what the worker rebuilds. Matching the fingerprint is what holds it off,
    # and only until the sources actually change.
    KnowledgeGraph.objects.bulk_create(
        KnowledgeGraph(application_id=pk, status="idle", fingerprint=fingerprint(pk),
                       auto_refresh_by_id=refreshing.get(pk),
                       auto_refresh_declined=pk in declined)
        for pk in ids
    )
    # A Git mirror is setup and stays, switched as it was; the versions it
    # counted are gone, so it counts again from the first one built after this.
    KnowledgeMirror.objects.filter(application_id__in=ids).update(
        last_version=0, last_commit_sha="", last_error="", mirrored_docs={}
    )
    # A conversation can pin a graph version for its graph answers. The version
    # is gone; the conversation is not, so it goes back to the current graph
    # rather than failing to find the one it named.
    unpinned = ChatConversation.objects.filter(
        application_id__in=ids, graph_version__isnull=False
    ).update(graph_version=None)
    if unpinned:
        removed["ChatConversation unpinned"] = unpinned
    audit(
        user,
        "organization.reset",
        organization.pk,
        organization,
        details={"removed": removed},
    )
    return removed
