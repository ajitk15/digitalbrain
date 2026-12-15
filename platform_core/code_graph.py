"""Application-scoped repository graph pages."""

import uuid

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from . import code_graph_local
from .code_graph_analysis import ROLES
from .code_graph_ingest import refresh_head, register, register_local
from .connectors import credential_location
from .models import ApplicationGrant, CodeFile, CodeRepository
from .services import audit, feature_enabled
from .workbench import access


class RepositoryForm(forms.Form):
    repository = forms.CharField(
        max_length=240,
        label="GitHub repository",
        widget=forms.TextInput(attrs={"placeholder": "owner/repository"}),
        help_text=(
            "Public repositories work without a credential. Private repositories use "
            "this application's GitHub read credential. The repository is cloned at "
            "its current commit and the checkout is deleted after analysis."
        ),
    )
    ref = forms.CharField(
        max_length=200,
        required=False,
        label="Branch or tag",
        help_text=(
            "Leave blank to use the repository's default branch. The index records "
            "the exact commit."
        ),
    )


class FolderForm(forms.Form):
    folder = forms.CharField(
        max_length=240,
        label="Folder on this server",
        help_text=(
            "The full path of a code folder on the machine this platform runs on. "
            "It is read in place and never run, and git is not executed in it."
        ),
    )


#: The chip on a node card. Short enough to sit beside a filename.
LANGUAGE_BADGE = {
    "python": "PY",
    "javascript": "JS",
    "jsx": "JSX",
    "typescript": "TS",
    "tsx": "TSX",
    "java": "JAVA",
    "kotlin": "KT",
    "scala": "SC",
    "go": "GO",
    "rust": "RS",
    "c": "C",
    "cpp": "C++",
    "csharp": "C#",
    "swift": "SW",
    "ruby": "RB",
    "php": "PHP",
}
FUNCTION_KINDS = {"function"}
TYPE_KINDS = {"class", "interface", "enum", "type"}


def count_kind(symbols, kinds):
    """How many of a file's symbols are of these kinds.

    Snapshots taken before symbol kinds were distinguished stored everything as
    "symbol"; those count as neither rather than being guessed at.
    """
    return sum(1 for item in symbols or [] if item.get("kind") in kinds)


#: How far impact is traced, and how many files it will name. Past these the
#: answer stops being "where to look" and becomes "most of the repository".
MAX_HOPS = 6
MAX_REACHED = 200


def reach(snapshot, start_id, upstream):
    """Files reachable from one file, with the number of import hops to each.

    `upstream=False` walks *incoming* edges: who imports this, and who imports
    them - the files a change here could reach. `upstream=True` walks outgoing
    edges: what this rests on.

    Breadth-first, so the hop recorded is the shortest path, and bounded: a
    single well-used module otherwise reaches almost everything, and a list of
    "most of the repository" answers nothing.
    """
    links = {}
    for source, target in snapshot.relationships.values_list("source_id", "target_id"):
        # Upstream follows source -> target (what this rests on); downstream
        # follows target -> source (who would feel a change here).
        start, end = (source, target) if upstream else (target, source)
        links.setdefault(start, []).append(end)

    hops = {start_id: 0}
    frontier = [start_id]
    depth = 0
    while frontier and depth < MAX_HOPS and len(hops) < MAX_REACHED:
        depth += 1
        nxt = []
        for node in frontier:
            for neighbour in links.get(node, ()):
                if neighbour in hops:
                    continue
                hops[neighbour] = depth
                nxt.append(neighbour)
                if len(hops) >= MAX_REACHED:
                    break
            if len(hops) >= MAX_REACHED:
                break
        frontier = nxt
    hops.pop(start_id, None)
    return hops


def rings(snapshot, hops):
    """Reached files grouped by hop distance, nearest first.

    Scoped to the snapshot rather than trusting the ids: `hops` is derived from
    that snapshot's own edges, so the filter costs nothing and is what keeps the
    guarantee local instead of resting on how the caller built the set.
    """
    if not hops:
        return []
    found = {
        item.pk: item
        for item in CodeFile.objects.filter(snapshot=snapshot, pk__in=hops).defer(
            "content", "symbols", "imports"
        )
    }
    grouped = {}
    for file_id, distance in hops.items():
        if file_id in found:
            grouped.setdefault(distance, []).append(found[file_id])
    return [
        {
            "hops": distance,
            "label": "Direct" if distance == 1 else f"{distance} hops away",
            "files": sorted(grouped[distance], key=lambda item: item.path),
        }
        for distance in sorted(grouped)
    ]


def folder_tree(files):
    """Group listed files by folder, deepest path first within each.

    A tree rather than a flat run of 200 rows: the list is how you find a file
    when the canvas is too dense to read, and a flat list of paths is not a way
    of finding anything.
    """
    folders = {}
    for item in files:
        folder = item.path.rsplit("/", 1)[0] if "/" in item.path else ""
        folders.setdefault(folder, []).append(item)
    return [
        {
            "folder": folder or "(repository root)",
            "depth": folder.count("/") if folder else 0,
            "files": folders[folder],
            "parse_issues": sum(1 for item in folders[folder] if not item.parse_ok),
        }
        for folder in sorted(folders)
    ]


#: Languages drawn individually; the rest are summed into one "Other" row.
LANGUAGES_SHOWN = 7


def language_mix(languages):
    """The snapshot's language census as rows for the bar and its legend.

    `x` and `width` are preformatted: they are SVG attributes, and a CSP of
    `style-src 'self'` rules out setting a width any other way.
    """
    rows = [dict(row) for row in languages[:LANGUAGES_SHOWN]]
    rest = languages[LANGUAGES_SHOWN:]
    if rest:
        rows.append(
            {
                "name": f"{len(rest)} other",
                "files": sum(row["files"] for row in rest),
                "share": round(sum(row["share"] for row in rest), 1),
                "analysed": all(row.get("analysed") for row in rest),
                "other": True,
            }
        )
    offset = 0.0
    for index, row in enumerate(rows):
        row["swatch"] = "other" if row.get("other") else index + 1
        row["x"] = f"{offset:.2f}"
        row["width"] = f"{row['share']:.2f}"
        row["label"] = "<0.1%" if row["share"] < 0.1 else f"{row['share']:.1f}%"
        offset += row["share"]
    return rows


def tabs(app, active, repository=None):
    """The Code Graph tabs this application has, in order.

    They sit under Knowledge → Code Repos, so the first is "Structure" rather
    than "Graph": Knowledge already has a Graph tab, versioned by revision, and
    this one is versioned by snapshot. Each carries the repository being read,
    so moving between them stays on it.
    """
    query = f"?repository={repository.pk}" if repository else ""
    found = [("graph", "Structure", reverse("code-graph", args=[app.pk]) + query)]
    if feature_enabled("code_review", app):
        found.append(("reviews", "Reviews", reverse("code-reviews", args=[app.pk])))
    if feature_enabled("code_docs", app):
        found.append(("docs", "Documentation", reverse("code-docs", args=[app.pk]) + query))
    return [
        {"key": key, "label": label, "url": url, "active": key == active}
        for key, label, url in found
    ]


def can_manage(grant):
    return grant.role in {ApplicationGrant.Role.OWNER, ApplicationGrant.Role.CONTRIBUTOR}


def selected_repository(app, raw):
    """The repository named in the query string, else the first one.

    An unreadable or unknown id falls back to the first repository rather than
    to nothing: returning None renders the "no repositories yet" empty state
    over an application that plainly has some, which reads as data loss.
    """
    repositories = CodeRepository.objects.filter(application=app, retired_at__isnull=True)
    if raw:
        try:
            chosen = repositories.filter(pk=uuid.UUID(raw)).first()
        except ValueError:
            chosen = None
        if chosen:
            return chosen
    return repositories.first()


@login_required
@require_http_methods(["GET", "POST"])
def repository_add(request, pk):
    """Register a GitHub repository or a server folder, on a page of its own.

    Opened as a popup from Knowledge → Code Repos by `modal.js`, which fetches
    this URL and lifts its `<main>`; with JavaScript off the button navigates
    here instead. Success lands on Code Repos, where indexing shows its progress.
    """
    app, grant = access(request.user, pk, "code_graph")
    if not can_manage(grant):
        raise PermissionDenied
    from_folder = request.POST.get("action") == "register_folder"
    form = RepositoryForm(request.POST if request.method == "POST" and not from_folder else None)
    folder_form = FolderForm(request.POST if from_folder else None)
    folder_roots = code_graph_local.roots()
    if folder_roots:
        folder_form.fields["folder"].widget.attrs["placeholder"] = str(
            folder_roots[0] / "my-service"
        )
    if request.method == "POST" and from_folder:
        access(request.user, pk, "code_graph", write=True)
        if not code_graph_local.enabled():
            raise PermissionDenied
        if folder_form.is_valid():
            try:
                register_local(request.user, pk, folder_form.cleaned_data["folder"])
            except ValidationError as failure:
                folder_form.add_error("folder", " ".join(failure.messages))
            else:
                messages.success(request, "Folder queued for indexing.")
                return redirect("code-repositories", pk=pk)
    elif request.method == "POST":
        access(request.user, pk, "code_graph", write=True)
        if form.is_valid():
            try:
                register(
                    request.user, pk, form.cleaned_data["repository"], form.cleaned_data["ref"]
                )
            except ValidationError as failure:
                form.add_error("repository", " ".join(failure.messages))
            else:
                messages.success(request, "Repository queued for indexing.")
                return redirect("code-repositories", pk=pk)
    return render(
        request,
        "repository_add.html",
        {
            "application": app,
            "form": form,
            "folder_form": folder_form if code_graph_local.enabled() else None,
            "folder_roots": folder_roots,
            "from_folder": from_folder,
        },
    )


@login_required
@require_http_methods(["GET"])
def repository_browse(request, pk):
    """Pick a server folder by walking down from the roots.

    A browser's own folder picker uploads files and never says where they were,
    so it cannot name a folder that stays on this server; this lists the
    server's folders instead, inside the operator's roots and under the same
    rules indexing applies. Each folder offers the ordinary register form, so
    the page works on its own and inside the Add repository popup alike.
    """
    from django.http import Http404

    app, grant = access(request.user, pk, "code_graph")
    if not can_manage(grant):
        raise PermissionDenied
    roots = code_graph_local.roots()
    if not roots:
        raise Http404
    raw = request.GET.get("path", "").strip()
    folder, error = None, ""
    if raw or len(roots) == 1:
        try:
            folder = code_graph_local.resolve_folder(raw or str(roots[0]))
        except ValidationError as failure:
            error = " ".join(failure.messages)
    if folder:
        children, more = code_graph_local.list_folders(folder)
    else:
        children = [
            {"name": str(root), "path": str(root), "repository": (root / ".git").exists()}
            for root in roots
        ]
        more = False
    return render(
        request,
        "repository_browse.html",
        {
            "application": app,
            "folder": folder,
            "parent": code_graph_local.parent_of(folder) if folder else None,
            "children": children,
            "more": more,
            "error": error,
            "max_listed": code_graph_local.MAX_LISTED,
        },
    )


def manage_repository(request, app, action):
    """Check the branch, refresh the index or retire one repository.

    The buttons on Knowledge → Code Repos, also answered on the Structure page
    where they used to be. The caller has checked write access and the role.
    Returns the repository acted on, or None when the action is not one of
    these, and leaves the redirect to the caller.
    """
    if action == "refresh":
        repository = get_object_or_404(
            CodeRepository, pk=request.POST.get("repository"), application=app
        )
        repository.status = "queued"
        repository.error = ""
        repository.added_by = request.user
        repository.job_id = uuid.uuid4()
        repository.save(
            update_fields=["status", "error", "added_by", "job_id", "updated_at"]
        )
        messages.success(
            request, "Repository queued for refresh. The last snapshot remains available."
        )
        return repository
    if action == "check":
        # Ask where the branch points, and nothing else. Separate from
        # Refresh index on purpose: this costs one API call and changes
        # nothing, while re-indexing costs a clone and supersedes the
        # snapshot every past run reasoned about. Noticing and acting are
        # two decisions, and only one of them is safe to make for somebody.
        repository = get_object_or_404(
            CodeRepository,
            pk=request.POST.get("repository"),
            application=app,
            retired_at__isnull=True,
        )
        refresh_head(repository)
        repository.refresh_from_db()
        if repository.drifted:
            messages.warning(
                request,
                f"{repository.default_ref} has moved on since this snapshot was "
                f"indexed. Refresh the index to reason about the current code.",
            )
        elif repository.drifted is False:
            messages.success(
                request, f"Still in sync with {repository.default_ref}."
            )
        else:
            messages.warning(
                request,
                f"{repository.name} did not report a head commit for "
                f"{repository.default_ref}. The last known commit is unchanged.",
            )
        return repository
    if action == "retire":
        repository = get_object_or_404(
            CodeRepository,
            pk=request.POST.get("repository"),
            application=app,
            retired_at__isnull=True,
        )
        repository.retired_at = timezone.now()
        repository.save(update_fields=["retired_at", "updated_at"])
        audit(
            request.user,
            "code_repository.retired",
            repository.pk,
            app.product.portfolio.organization,
            {"repository": repository.name},
        )
        messages.success(
            request,
            f"{repository.name} was removed from this application. Runs no longer "
            "read it, and every past run keeps the snapshot it reasoned about. "
            "Registering the same repository again brings it back.",
        )
        return repository
    return None


@login_required
@require_http_methods(["GET", "POST"])
def code_graph(request, pk):
    app, grant = access(request.user, pk, "code_graph")
    form = RepositoryForm(request.POST or None)
    if request.method == "POST":
        access(request.user, pk, "code_graph", write=True)
        if not can_manage(grant):
            raise PermissionDenied
        action = request.POST.get("action")
        if action in {"register", "register_folder"}:
            # The form lives on its own page; a failed submission is shown there.
            return repository_add(request, pk)
        # Check, Refresh and Retire live on Code Repos now. The same POST still
        # works here, so a page left open from before the move keeps working.
        repository = manage_repository(request, app, action)
        if repository is not None:
            if action == "retire":
                return redirect(request.path)
            return redirect(f"{request.path}?repository={repository.pk}")

    repositories = CodeRepository.objects.filter(
        application=app, retired_at__isnull=True
    ).prefetch_related("snapshots")
    repository = selected_repository(app, request.GET.get("repository", ""))
    snapshot = repository.snapshots.first() if repository else None
    search = request.GET.get("q", "").strip()[:200]
    files = CodeFile.objects.none()
    if snapshot:
        files = snapshot.files.all()
        if search:
            files = files.filter(Q(path__icontains=search) | Q(content__icontains=search))
    # One row past the cap, so "there is more" is known without a second
    # count() over the same icontains scan.
    listed_files = list(files.defer("content")[:201])
    more_files = len(listed_files) > 200
    listed_files = listed_files[:200]
    listed_ids = {item.pk for item in listed_files}
    edges = (
        list(
            snapshot.relationships.filter(
                source_id__in=listed_ids, target_id__in=listed_ids
            ).select_related("source", "target")[:600]
        )
        if snapshot
        else []
    )
    graph_data = {
        "nodes": [
            {
                "id": str(item.pk),
                "label": item.path.rsplit("/", 1)[-1],
                "path": item.path,
                "folder": item.path.rsplit("/", 1)[0] if "/" in item.path else "",
                "language": item.language,
                "badge": LANGUAGE_BADGE.get(item.language, item.language[:3].upper()),
                "parse_ok": item.parse_ok,
                # Decided over the whole snapshot at index time. Blank on older
                # snapshots, which the renderer then works out for itself.
                "role": item.role,
                "functions": count_kind(item.symbols, FUNCTION_KINDS),
                "classes": count_kind(item.symbols, TYPE_KINDS),
                "lines": item.lines,
                "url": reverse("code-file", args=[app.pk, item.pk]),
            }
            for item in listed_files
        ],
        "edges": [
            {
                "source": str(edge.source_id),
                "target": str(edge.target_id),
                "confidence": edge.confidence,
                # What crossed the edge. Older snapshots have no names; the
                # renderer simply draws no label for them.
                "kind": edge.kind,
                "label": (
                    ", ".join(
                        (edge.evidence or {}).get("names")
                        or (edge.evidence or {}).get("endpoints")
                        or []
                    )
                )[:60],
            }
            for edge in edges
        ],
    }
    languages = sorted({item.language for item in listed_files if item.language})
    return render(
        request,
        "code_graph.html",
        {
            "application": app,
            "grant": grant,
            "can_manage": can_manage(grant),
            "form": form,
            "repositories": repositories,
            "repository": repository,
            "snapshot": snapshot,
            "files": listed_files,
            "tree": folder_tree(listed_files),
            "edges": edges,
            "graph_data": graph_data,
            "query": search,
            "more_files": more_files,
            "languages": languages,
            "language_mix": language_mix(snapshot.languages) if snapshot else [],
            "roles": ROLES,
            "shown_count": len(listed_files),
            "edge_count": len(edges),
            # The same file the GitHub connector uses. Indexing fails here long
            # before anyone thinks to look at a connector screen, so the answer
            # belongs on this page too.
            "github_credential": credential_location(app, "github"),
            "tabs": tabs(app, "graph", repository),
            "folders_enabled": code_graph_local.enabled(),
            "repository_folder": (
                code_graph_local.path_of(repository)
                if repository and repository.provider == "local"
                else ""
            ),
            "connector_url": reverse("connectors", args=[app.pk]),
            "file_count": snapshot.files.count() if snapshot else 0,
            "relationship_count": snapshot.relationships.count() if snapshot else 0,
        },
    )


#: How a repository's status reads as a pill, in the classes Documents uses.
STATUS_PILLS = {
    "queued": "status-queued",
    "indexing": "status-converting",
    "ready": "status-ready",
    "failed": "status-failed",
}


def repository_rows(app):
    """One row per active repository for Code Repos, in a fixed number of queries.

    Drift is read from the prefetched snapshots rather than `drifted`, which
    asks for the latest snapshot again and would cost a query a row. Documents
    imported from a GitHub repository are counted by their path, the way the
    Documents table links them the other way (`source_library.repository_of`).
    """
    from collections import Counter

    from .models import Document
    from .source_library import repository_of

    documents = Counter(
        repository_of(url)
        for url in Document.objects.filter(application=app, origin="github")
        .exclude(status="deleted")
        .values_list("source_url", flat=True)
    )
    rows = []
    for repository in CodeRepository.objects.filter(
        application=app, retired_at__isnull=True
    ).prefetch_related("snapshots"):
        snapshot = next(iter(repository.snapshots.all()), None)
        drifted = (
            None
            if not repository.head_sha or snapshot is None or not snapshot.commit_sha
            else repository.head_sha != snapshot.commit_sha
        )
        rows.append(
            {
                "repository": repository,
                "snapshot": snapshot,
                "drifted": drifted,
                "pill": STATUS_PILLS.get(repository.status, ""),
                "documents_only": repository.status == "documentation",
                "pending": repository.status in {"queued", "indexing"},
                "languages": [row.get("name") for row in snapshot.languages][:3]
                if snapshot
                else [],
                "documents": documents.get(repository.external_id.lower(), 0)
                if repository.provider == "github"
                else 0,
                "folder": code_graph_local.path_of(repository)
                if repository.provider == "local"
                else "",
            }
        )
    return rows


@login_required
@require_http_methods(["GET", "POST"])
def code_repositories(request, pk):
    """Knowledge → Code Repos: the repositories this application reads.

    The one place a repository is added, checked, re-indexed or retired; Code
    Graph's Structure, Reviews and Documentation read from this list. Gated on
    Code Graph, not on Knowledge - repositories exist for Code Graph and Code
    Factory, and an application with Knowledge off must still be able to add
    one. Code is not a knowledge source: chat and the knowledge graph do not
    read it, and the page says so.
    """
    app, grant = access(request.user, pk, "code_graph")
    if request.method == "POST":
        access(request.user, pk, "code_graph", write=True)
        if not can_manage(grant):
            raise PermissionDenied
        action = request.POST.get("action")
        if action == "index_code":
            # A repository whose documents were imported but whose code never
            # was. Registering it is the ordinary path, which queues an index.
            repository = get_object_or_404(
                CodeRepository,
                pk=request.POST.get("repository"),
                application=app,
                retired_at__isnull=True,
                status="documentation",
            )
            try:
                register(request.user, pk, repository.name, repository.default_ref)
            except ValidationError as failure:
                messages.error(request, " ".join(failure.messages))
            else:
                messages.success(request, f"{repository.name} queued for indexing.")
        elif manage_repository(request, app, action) is None:
            return HttpResponse("Unknown action.", status=400)
        return redirect("code-repositories", pk=pk)
    rows = repository_rows(app)
    return render(
        request,
        "code_repositories.html",
        {
            "application": app,
            "grant": grant,
            "can_manage": can_manage(grant),
            "rows": rows,
            # Reloads the page while something is indexing, as Documents does.
            "pending": any(row["pending"] for row in rows),
            "folders_enabled": code_graph_local.enabled(),
        },
    )


@login_required
@require_http_methods(["GET"])
def code_file(request, pk, file_id):
    app, grant = access(request.user, pk, "code_graph")
    file = get_object_or_404(
        CodeFile.objects.select_related("snapshot__repository"),
        pk=file_id,
        snapshot__repository__application=app,
    )
    dependencies = file.dependencies.filter(snapshot=file.snapshot).select_related("target")
    dependents = file.dependents.filter(snapshot=file.snapshot).select_related("source")
    affected = reach(file.snapshot, file.pk, upstream=False)
    rests_on = reach(file.snapshot, file.pk, upstream=True)
    from .code_knowledge import links
    from .graphs import published_revision

    knowledge_links, links_limited = [], False
    try:
        access(request.user, pk, "knowledge")
    except PermissionDenied:
        pass
    else:
        revision = published_revision(app.pk)
        if revision:
            knowledge_links, links_limited = links(
                revision, file.snapshot, file_id=file.pk, viewer=request.user
            )
    return render(
        request,
        "code_file.html",
        {
            "application": app,
            "grant": grant,
            "file": file,
            "knowledge_links": knowledge_links,
            "links_limited": links_limited,
            "repository": file.snapshot.repository,
            "snapshot": file.snapshot,
            "dependencies": dependencies,
            "dependents": dependents,
            "functions": count_kind(file.symbols, FUNCTION_KINDS),
            "classes": count_kind(file.symbols, TYPE_KINDS),
            "badge": LANGUAGE_BADGE.get(file.language, file.language[:3].upper()),
            "affected_rings": rings(file.snapshot, affected),
            "affected_count": len(affected),
            "rests_on_rings": rings(file.snapshot, rests_on),
            "rests_on_count": len(rests_on),
            "impact_capped": len(affected) >= MAX_REACHED or len(rests_on) >= MAX_REACHED,
        },
    )
