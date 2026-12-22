"""Private application-scoped document intake. Originals are preserved privately."""

import hashlib
import json
import logging
import uuid
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from . import originals
from .fetching import FetchError
from .models import Application, ApplicationGrant, Document, KnowledgeEntry, KnowledgeSource
from .policy import application_for
from .services import audit, feature_enabled
from .source_library import graph_usage, library_context, searchable_suffixes

logger = logging.getLogger(__name__)

MAX_BYTES = 20 * 1024 * 1024


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    widget = MultipleFileInput
    max_count = 20

    def clean(self, data, initial=None):
        values = data if isinstance(data, (list, tuple)) else [data]
        if len(values) > self.max_count:
            raise forms.ValidationError(f"Upload up to {self.max_count} documents at a time.")
        uploads = [super(MultipleFileField, self).clean(value, initial) for value in values]
        if sum(upload.size for upload in uploads) > MAX_BYTES:
            raise forms.ValidationError("Keep the combined upload size within 20 MB.")
        return uploads


#: How many files one folder upload may carry. The 20 MB total still applies.
MAX_FOLDER_FILES = 200

#: What a folder picker sends along with the documents and nobody meant to add.
SKIPPED_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}


class FolderField(MultipleFileField):
    max_count = MAX_FOLDER_FILES
    widget = MultipleFileInput(
        attrs={"webkitdirectory": True, "directory": True, "data-folder-input": True}
    )


class FolderForm(forms.Form):
    """A whole folder, subfolders included, chosen with the browser's own picker.

    The folder is picked on the reader's machine and its files are uploaded, so
    this server never reads a path anybody typed - a typed path would be read
    from the server's disk, where it could name anything the process can open.
    """

    folder = FolderField(
        label="Choose a folder",
        help_text=f"Every file in it and its subfolders, up to {MAX_FOLDER_FILES} files and "
        "20 MB in total.",
    )
    #: Each file's path inside the folder, as JSON, in the order the files are
    #: sent. Django keeps only a file's own name, so documents.js sends these
    #: beside it; without JavaScript every file keeps its bare name.
    paths = forms.CharField(required=False, widget=forms.HiddenInput)


def folder_names(uploads, raw_paths):
    """(folder name, [(upload, relative name)]) for a folder upload.

    A path is only ever a label: it is split, stripped of empty and `.` parts,
    refused if it climbs (`..`) or does not end in the file it came with, and
    then used as the document's name. Nothing is read or written at it.
    Hidden files and folders, and the clutter an OS leaves behind, are dropped.
    """
    try:
        paths = json.loads(raw_paths) if raw_paths else []
    except ValueError:
        paths = []
    if not isinstance(paths, list) or len(paths) != len(uploads):
        paths = [""] * len(uploads)
    split = []
    for upload, path in zip(uploads, paths, strict=True):
        own = Path(upload.name.replace("\\", "/")).name
        parts = [part for part in str(path).replace("\\", "/").split("/") if part not in ("", ".")]
        if not parts or ".." in parts or parts[-1] != own:
            parts = [own]
        split.append((upload, parts))
    tops = {parts[0] for _, parts in split if len(parts) > 1}
    shared = len(tops) == 1 and all(len(parts) > 1 for _, parts in split)
    top = tops.pop() if shared else "Uploaded folder"
    named = []
    for upload, parts in split:
        inside = parts[1:] if shared else parts
        if any(part.startswith(".") for part in inside) or inside[-1].lower() in SKIPPED_NAMES:
            continue
        name = "/".join(inside)
        named.append((upload, name if len(name) <= 200 else name[-200:]))
    return top[:240], named


def digest_of_upload(upload):
    digest = hashlib.sha256()
    for chunk in upload.chunks():
        digest.update(chunk)
    return digest.hexdigest()


def remove_document(app, document):
    """What deleting one document does: its file, its knowledge, then the row."""
    originals.store().delete(app, document.pk)
    KnowledgeEntry.objects.filter(document=document).delete()
    Document.objects.filter(pk=document.pk).update(status="deleted", conversion_error="")


def store_folder(actor, application_id, uploads, raw_paths):
    """Upload a folder as one source. Returns (source, added, replaced, unchanged).

    Uploading the same folder again adds to the same source, the way importing
    the same link twice does: a file identical to the one already there is
    skipped, and a file whose content changed replaces it.
    """
    app, grant = application_for(actor, application_id)
    if grant.role not in {ApplicationGrant.Role.OWNER, ApplicationGrant.Role.CONTRIBUTOR}:
        raise PermissionDenied
    if not intake_enabled() or not feature_enabled("document_uploads", app):
        raise PermissionDenied("Production document intake requires private storage integration.")
    top, named = folder_names(uploads, raw_paths)
    if not named:
        raise forms.ValidationError("That folder has no files to upload.")
    source, created = KnowledgeSource.objects.get_or_create(
        application=app,
        url=f"folder:{top}",
        defaults={
            "added_by": actor,
            "provider": "folder",
            "name": top,
            "status": KnowledgeSource.Status.UPLOADED,
        },
    )
    if created:
        audit(actor, "source.registered", source.pk, app.product.portfolio.organization)
    added = replaced = unchanged = 0
    for upload, name in named:
        digest = digest_of_upload(upload)
        existing = list(
            Document.objects.filter(source=source, name=name).exclude(status="deleted")
        )
        if any(document.sha256 == digest for document in existing):
            unchanged += 1
            continue
        store_document(actor, application_id, upload, name=name, source=source, origin="folder")
        for document in existing:
            remove_document(app, document)
            replaced += 1
        added += 1
    KnowledgeSource.objects.filter(pk=source.pk).update(
        status=KnowledgeSource.Status.UPLOADED,
        drift_summary="",
        last_synced_at=timezone.now(),
    )
    audit(
        actor,
        "source.folder_uploaded",
        source.pk,
        app.product.portfolio.organization,
        details={"added": added, "replaced": replaced, "unchanged": unchanged},
    )
    return source, added, replaced, unchanged


class LinkForm(forms.Form):
    url = forms.CharField(
        max_length=2000,
        label="Add from a link",
        widget=forms.TextInput(
            attrs={"placeholder": "Paste a web page, GitHub repo, file or docs folder"}
        ),
        help_text=(
            "A page or document is imported as one source. A GitHub repository takes its "
            "README; a /tree/ link takes the documentation files under it."
        ),
    )


#: As long as a note may be: far more than anybody types, far less than a file.
NOTE_CHARACTERS = 100_000


class NoteForm(forms.Form):
    """Something written here, in plain text: the quickest source there is."""

    title = forms.CharField(
        max_length=200,
        label="Title",
        widget=forms.TextInput(
            attrs={"placeholder": "For example: Kitchen paint colours", "autocomplete": "off"}
        ),
    )
    text = forms.CharField(
        max_length=NOTE_CHARACTERS,
        label="Note",
        widget=forms.Textarea(attrs={"rows": 8, "placeholder": "Write or paste anything."}),
    )


class DocumentForm(forms.Form):
    file = MultipleFileField(
        label="Choose documents",
        help_text="All file types. Select up to 20 files, 20 MB total per upload.",
    )


def document_folder(app):
    """Where originals are kept on this server's disk (`originals.folder`)."""
    return originals.folder(app)


def document_path(app, document_id):
    """An original's file on disk; with a bucket configured, `originals.store()`."""
    return originals.DISK.path(app, document_id)


#: Said when a bucket of originals does not answer: the original is not lost.
STORE_UNANSWERED = "The document store is not answering. Try again shortly."


def original_stored(app, document_id):
    """Whether the original is stored: True, False, or None when the store
    cannot say right now - which must not read as "upload it again"."""
    try:
        return originals.store().exists(app, document_id)
    except OSError:
        return None


def intake_enabled():
    """Whether this deployment may take a document in at all.

    Storage is already per application - document_folder puts originals under
    the organization and application that own them, mode 0600 in a directory
    mode 0700, never anywhere the static server can reach. What was left was
    the scanner, so that is what this asks about.

    Imported inside the function: processing imports workbench, and workbench
    is reached from here, so a module-level import would close the circle.
    """
    from .processing import scanning_ready

    return scanning_ready()


def not_stored(failure):
    """Say in the log why a file was not kept: the page cannot, and a disk that is full or
    a folder this process may not write in is the operator's to put right. The class of
    the failure only - its words hold a path. A refusal (too large) is not one."""
    if isinstance(failure, OSError):
        logger.warning(
            "document_not_stored",
            extra={"event": "document_not_stored", "exception_type": type(failure).__name__},
        )


#: The same file from the same person this soon after is one press sent twice.
ONCE = timedelta(minutes=2)


class AlreadyStored(Exception):
    """This file was saved a moment ago: the form was sent twice."""


def store_document(
    actor, application_id, upload, *, name=None, source=None, origin="upload", once=False
):
    app, grant = application_for(actor, application_id)
    if grant.role not in {ApplicationGrant.Role.OWNER, ApplicationGrant.Role.CONTRIBUTOR}:
        raise PermissionDenied
    if not intake_enabled() or not feature_enabled("document_uploads", app):
        raise PermissionDenied("Production document intake requires private storage integration.")
    document_id = uuid.uuid4()
    store = originals.store()
    digest = hashlib.sha256()
    size = 0
    try:
        with store.writer(app, document_id) as destination:
            for chunk in upload.chunks():
                size += len(chunk)
                if size > MAX_BYTES:
                    raise forms.ValidationError("Document exceeds 20 MB.")
                digest.update(chunk)
                destination.write(chunk)
        with transaction.atomic():
            # Recheck authorization after receiving the file.
            app, current_grant = application_for(actor, application_id)
            if current_grant.role not in {"owner", "contributor"} or not feature_enabled(
                "document_uploads", app
            ):
                raise PermissionDenied
            name = (name or Path(upload.name.replace("\\", "/")).name)[:200]
            if once:
                # Two sends at once: the second waits here, then finds the first's file.
                Application.objects.select_for_update().get(pk=app.pk)
                if (
                    Document.objects.filter(
                        application=app, uploaded_by=actor, name=name,
                        sha256=digest.hexdigest(), created_at__gt=timezone.now() - ONCE,
                    )
                    .exclude(status="deleted")
                    .exists()
                ):
                    raise AlreadyStored
            doc = Document.objects.create(
                id=document_id,
                application=app,
                uploaded_by=actor,
                name=name,
                source=source,
                origin=origin,
                size=size,
                sha256=digest.hexdigest(),
                status=(
                    "queued"
                    if settings.DOCUMENT_AUTO_CONVERT and feature_enabled("knowledge", app)
                    else "quarantined"
                ),
                conversion_actor=actor,
            )
            audit(
                actor,
                "document.uploaded",
                doc.pk,
                app.product.portfolio.organization,
                details={"application_id": str(app.pk), "status": doc.status},
            )
        return doc
    except Exception:
        try:
            store.delete(app, document_id)
        except OSError:
            # A store that is down: report why the upload failed, not the cleanup.
            pass
        raise


def save_note(actor, application_id, title, text, key):
    """(entry, whether it was saved now). One key saves one note, however often it is sent.

    Through `add_knowledge`, like every other source: the same grant, masking and
    personal-data scan, and no file, so no scanner and no queue - it can be found
    as soon as this returns.
    """
    from .source_library import NOTE_PREFIX
    from .workbench import access, add_knowledge

    with transaction.atomic():
        app, _ = access(actor, application_id, "knowledge", write=True)
        # Two sends at once: the second waits here, then finds the first's note.
        Application.objects.select_for_update().get(pk=app.pk)
        source = f"{NOTE_PREFIX}{key}"
        held = KnowledgeEntry.objects.filter(application=app, source=source).first()
        if held is not None:
            return held, False
        return add_knowledge(actor, app.pk, title, text, source=source), True


def note_key(request):
    """The form's own one-time key, or a new one where it sent none."""
    try:
        return uuid.UUID(request.POST.get("submission", ""))
    except ValueError:
        return uuid.uuid4()


def can_write_notes(app, grant):
    """A note needs no upload switch and no virus scanner: nothing is uploaded."""
    return grant.role in {"owner", "contributor"} and feature_enabled("knowledge", app)


#: Where an upload or import may return to. `next` names a view, never a URL:
#: redirect() falls back to treating an unreversible string as a location, so an
#: unchecked value here would be an open redirect.
RETURN_ROUTES = {"graph", "documents", "application"}


def return_route(request):
    return request.POST.get("next") if request.POST.get("next") in RETURN_ROUTES else "documents"


@login_required
@require_http_methods(["GET"])
def tickets(request, pk):
    """Knowledge → Tickets: imported work items, listed as tickets.

    The same access as the documents list - no grant is a 404 - and the
    knowledge feature, because these are knowledge entries read another way.
    Filters are a GET form, so the page works with JavaScript off.
    """
    from .ticket_library import library

    app, grant = application_for(request.user, pk)
    if not feature_enabled("knowledge", app):
        raise PermissionDenied("This feature is disabled.")
    return render(
        request,
        "tickets.html",
        {"application": app, "grant": grant, **library(app, grant, request)},
    )


@login_required
@require_http_methods(["GET"])
def automations(request, pk):
    """Knowledge → Automations: imported automations, listed as automations.

    Read-only and for anyone who may open the documents list, like Tickets:
    running one is ServiceOps' owner-only Automation page, not this.
    """
    from .automation_library import library

    app, grant = application_for(request.user, pk)
    if not feature_enabled("knowledge", app):
        raise PermissionDenied("This feature is disabled.")
    return render(
        request,
        "automations.html",
        {"application": app, "grant": grant, **library(app, request)},
    )


@login_required
@require_http_methods(["GET", "POST"])
def documents(request, pk):
    app, grant = application_for(request.user, pk)
    can_upload = can_add_sources(app, grant)
    response, form, link_form = intake(request, pk, can_upload)
    if response is not None:
        return response
    if request.method == "POST":
        # The forms live on their own page now, so a submission that failed is
        # shown there - re-rendering the list would hide the error it carries.
        return render_source_add(
            request, app, grant, form, link_form, getattr(request, "folder_form", None)
        )
    from .views import chat_ai_enabled

    return render(
        request,
        "documents.html",
        {
            "application": app,
            "grant": grant,
            "can_upload": can_upload,
            "can_add": can_upload or can_write_notes(app, grant),
            "intake_enabled": intake_enabled(),
            "uploads_enabled": feature_enabled("document_uploads", app),
            "ai_plan": graph_ai_plan(app) if can_upload else None,
            "chat_here": feature_enabled("chat", app) and feature_enabled("knowledge", app),
            "can_remove": grant.role in {"owner", "contributor"},
            # "Find a passage about ..." beside a search: what it would be answered by.
            "ai_answers": app.simple_view and chat_ai_enabled(app),
            "submission": uuid.uuid4(),
            **library_context(app, request),
        },
    )


def graph_ai_plan(app):
    """What the next graph version is built with, said before anything is uploaded."""
    from .graphs import automatic_ai
    from .models import KnowledgeGraph

    return automatic_ai(app, KnowledgeGraph.objects.filter(application=app).first())


def can_add_sources(app, grant):
    return (
        grant.role in {"owner", "contributor"}
        and intake_enabled()
        and feature_enabled("document_uploads", app)
    )


@login_required
@require_http_methods(["GET", "POST"])
def source_add(request, pk):
    """Upload files or import a link, on a page of its own.

    The Sources screen opens this as a popup through `modal.js`, which fetches
    this URL and lifts its `<main>`; with JavaScript off the button simply
    navigates here. It posts to itself and redirects to Sources on success.
    """
    app, grant = application_for(request.user, pk)
    can_upload = can_add_sources(app, grant)
    if not can_upload and not can_write_notes(app, grant):
        raise PermissionDenied
    response, form, link_form = intake(request, pk, can_upload)
    if response is not None:
        return response
    return render_source_add(
        request, app, grant, form, link_form, getattr(request, "folder_form", None)
    )


def library_return(request, app):
    """Back to the library as it was left: the same search, order and page.

    Read from the page that linked here, only when it was this application's own
    library on this site, and only its query is used - so there is nothing to store
    and nowhere else it can lead.
    """
    library = reverse("documents", args=[app.pk])
    came = urlsplit(request.META.get("HTTP_REFERER", ""))
    if came.netloc == request.get_host() and came.path == library and came.query:
        return f"{library}?{came.query}"
    return library


def render_source_add(request, app, grant, form, link_form, folder_form=None):
    from .link_sources import sharepoint_available

    # Where the popup was opened from, so its forms return there. Only a name
    # `return_route` accepts ever reaches the page.
    wanted = request.POST.get("next") or request.GET.get("next")
    can_upload, can_note = can_add_sources(app, grant), can_write_notes(app, grant)
    ways = ["note"] * can_note + ["files", "folder", "link"] * can_upload
    asked = {"folder": "folder", "link": "link", "note": "note"}.get(
        request.POST.get("action") or request.GET.get("kind", ""), "files"
    )
    # A note is first where notes and files are somebody's own.
    if request.method == "GET" and "kind" not in request.GET and app.simple_view:
        asked = "note"
    return render(
        request,
        "source_add.html",
        {
            "application": app,
            "grant": grant,
            "form": form,
            "link_form": link_form,
            "folder_form": folder_form or FolderForm(),
            "note_form": getattr(request, "note_form", None) or NoteForm(),
            # Kept when a form comes back with an error: it is the same note.
            "submission": note_key(request),
            "can_upload": can_upload,
            "can_note": can_note,
            "searchable": searchable_suffixes(),
            "pictures_read": bool(settings.CONFIG.get("ocr", False)),
            "next": wanted if wanted in RETURN_ROUTES else "",
            # Where Cancel goes with script off; a popup only closes.
            "back": reverse(
                wanted if wanted in ("graph", "application") else "documents", args=[app.pk]
            ),
            "sharepoint_ready": sharepoint_available(app),
            # Said before the upload, not after: whether the version these sources
            # start is built with AI, and if not, why.
            "ai_plan": graph_ai_plan(app),
            # Which way of adding is shown: the one just posted, so a form that
            # comes back with an error is the one on screen.
            "chosen": asked if asked in ways else ways[0],
        },
    )


def intake(request, pk, can_upload):
    """Handle a note, upload or link POST. Returns (redirect or None, form, link_form)."""
    if request.method == "POST" and request.POST.get("action") == "note":
        return take_note(request, pk), DocumentForm(), LinkForm()
    form = DocumentForm(request.POST or None, request.FILES or None)
    link_form = LinkForm(request.POST or None)
    if request.method == "POST" and request.POST.get("action") == "link":
        from .link_sources import submit

        form = DocumentForm()
        if link_form.is_valid():
            notes = []
            try:
                created = submit(request.user, pk, link_form.cleaned_data["url"], notes)
            except (FetchError, ValidationError) as failure:
                link_form.add_error("url", " ".join(getattr(failure, "messages", [str(failure)])))
            else:
                messages.success(
                    request,
                    f"{counted(len(created), 'link')} added. Each is downloaded, then read; "
                    "its state below says when it can be searched.",
                )
                # A warning rather than part of the success line: not everything
                # the link held was queued, and that needs to read as a caveat
                # instead of arriving as good news.
                for note in notes:
                    messages.warning(request, note)
                return redirect(return_route(request), pk=pk), form, link_form
    elif request.method == "POST" and request.POST.get("action") == "folder":
        if not can_upload:
            raise PermissionDenied
        form = DocumentForm()
        folder_form = FolderForm(request.POST, request.FILES)
        if folder_form.is_valid():
            try:
                source, added, replaced, unchanged = store_folder(
                    request.user,
                    pk,
                    folder_form.cleaned_data["folder"],
                    folder_form.cleaned_data["paths"],
                )
            except (forms.ValidationError, OSError, DatabaseError) as failure:
                not_stored(failure)
                # Files before the failing one are stored and stay; uploading
                # the folder again skips them and adds the rest.
                folder_form.add_error(
                    "folder",
                    " ".join(getattr(failure, "messages", []))
                    or "A file could not be stored. Anything already uploaded is listed, "
                    "and uploading the folder again adds only what is missing.",
                )
            else:
                parts = [f"{counted(added, 'document')} added from {source.name}"]
                if replaced:
                    parts.append(f"{replaced} replaced a changed file")
                if unchanged:
                    parts.append(f"{unchanged} unchanged and skipped")
                messages.success(request, "; ".join(parts) + ".")
                return redirect(return_route(request), pk=pk), form, link_form
        request.folder_form = folder_form
    elif request.method == "POST":
        if not can_upload:
            raise PermissionDenied
        if form.is_valid():
            saved = repeated = 0
            for upload in form.cleaned_data["file"]:
                try:
                    store_document(request.user, pk, upload, once=True)
                    saved += 1
                except AlreadyStored:
                    repeated += 1
                except (forms.ValidationError, OSError) as failure:
                    not_stored(failure)
                    messages.error(
                        request,
                        "A file could not be stored. Successfully uploaded files are listed below.",
                    )
                    break
            if saved:
                messages.success(request, saved_note(request, pk, saved))
            if repeated:
                messages.info(
                    request,
                    f"{counted(repeated, 'document')} "
                    f"{'was' if repeated == 1 else 'were'} saved a moment ago already.",
                )
            return redirect(return_route(request), pk=pk), form, link_form
    return None, form, link_form


def counted(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def saved_note(request, pk, saved):
    """What happens next to a file just saved, for this application as it is."""
    app, _ = application_for(request.user, pk)
    said = f"{counted(saved, 'document')} saved."
    if not feature_enabled("knowledge", app):
        return f"{said} Knowledge is switched off here, so nothing is read from it."
    if not settings.DOCUMENT_AUTO_CONVERT:
        return f"{said} Open it and choose Convert to make it searchable."
    which = "It can" if saved == 1 else "They can"
    return f"{said} {which} be searched once its state below says Ready to search."


def take_note(request, pk):
    """Save the note that was sent, or None to draw the form again with what is wrong."""
    form = NoteForm(request.POST)
    request.note_form = form
    if not form.is_valid():
        return None
    try:
        entry, made = save_note(
            request.user, pk, form.cleaned_data["title"], form.cleaned_data["text"],
            note_key(request),
        )
    except ValidationError as refused:
        form.add_error(None, " ".join(refused.messages))
        return None
    if made:
        messages.success(request, f"Saved \u201c{entry.title}\u201d. You can search it now.")
    else:
        messages.info(request, f"\u201c{entry.title}\u201d was saved already.")
    return redirect(return_route(request), pk=pk)


def reconvert(request, app, grant, document):
    """Convert a ready document again from its stored original.

    How an existing document picks up a converter improvement. The current
    text stays in use until the new text replaces it, and replaces it only if
    it differs; a failed attempt leaves it as it was and says so. Owner only:
    it can change what every answer from this source cites.
    """
    if grant.role != "owner":
        raise PermissionDenied("Only an owner may convert a document again.")
    with transaction.atomic():
        locked = Document.objects.select_for_update().get(pk=document.pk)
        stored = not locked.original_removed_at and original_stored(app, locked.pk)
        if stored is None:
            messages.error(request, STORE_UNANSWERED)
            return redirect("document-detail", pk=app.pk, document_id=locked.pk)
        if locked.status != "ready" or not stored:
            messages.info(
                request,
                "Only a converted document whose original is still stored can be converted "
                "again. Upload it again instead.",
            )
            return redirect("document-detail", pk=app.pk, document_id=locked.pk)
        locked.status = "queued"
        locked.conversion_actor = request.user
        locked.conversion_error = ""
        locked.save(update_fields=["status", "conversion_actor", "conversion_error"])
        audit(
            request.user, "document.reconversion_queued", locked.pk,
            app.product.portfolio.organization,
        )
    messages.success(request, "Queued to convert again. The current text stays in use until then.")
    return redirect("document-detail", pk=app.pk, document_id=locked.pk)


@login_required
@require_http_methods(["GET", "POST"])
def document_detail(request, pk, document_id):
    app, grant = application_for(request.user, pk)
    try:
        document = Document.objects.exclude(status="deleted").get(pk=document_id, application=app)
    except Document.DoesNotExist:
        raise Http404 from None
    if request.method == "POST":
        from .workbench import access

        access(request.user, pk, "knowledge", write=True)
        if request.POST.get("action") == "reconvert":
            return reconvert(request, app, grant, document)
        with transaction.atomic():
            locked = Document.objects.select_for_update().get(pk=document.pk)
            if locked.status in {"quarantined", "failed"}:
                # A link that never downloaded has no stored bytes to convert, so
                # queueing conversion only fails again on the missing file. Send it
                # back to the download queue instead.
                never_downloaded = locked.origin != "upload" and not locked.size
                locked.status = "pending" if never_downloaded else "queued"
                locked.conversion_actor = request.user
                locked.conversion_error = ""
                locked.save(update_fields=["status", "conversion_actor", "conversion_error"])
                audit(
                    request.user,
                    "document.download_queued"
                    if never_downloaded
                    else "document.conversion_queued",
                    locked.pk,
                    app.product.portfolio.organization,
                )
                queued = "download" if never_downloaded else "conversion"
            else:
                queued = None
        if queued == "download":
            messages.success(request, "Queued for download again.")
        elif queued == "conversion":
            messages.success(request, "Document queued for Markdown conversion.")
        else:
            messages.info(
                request,
                f"Nothing to retry: this document is {locked.get_status_display().lower()}.",
            )
        return redirect("document-detail", pk=pk, document_id=document_id)
    entry = KnowledgeEntry.objects.filter(document=document, active=True).first()
    if not feature_enabled("knowledge", app):
        entry = None
    download = request.GET.get("download")
    if download in {"markdown", "graph"}:
        if document.status != "ready" or not entry or not feature_enabled("knowledge", app):
            raise Http404
        if download == "markdown":
            body, content_type, extension = entry.content, "text/markdown; charset=utf-8", "md"
        else:
            body = json.dumps(
                {
                    "schema_version": 1,
                    "organization_id": str(app.organization_id),
                    "application_id": str(app.pk),
                    "document_id": str(document.pk),
                    "source_name": document.name,
                    "source_sha256": document.sha256,
                    "knowledge_id": str(entry.pk),
                    "markdown_sha256": entry.digest,
                    "converter": document.converter,
                    "markdown": entry.content,
                },
                indent=2,
            )
            content_type, extension = "application/json", "json"
        response = HttpResponse(body, content_type=content_type)
        response["Content-Disposition"] = f'attachment; filename="{document.pk}.{extension}"'
        return response
    from .capability_views import panel as capability_panel
    from .document_ai import panel as document_ai_panel
    from .document_types import CHOICES as TYPE_CHOICES
    from .source_quality import for_entries

    source_check = for_entries([entry])[entry.pk] if entry else None
    return render(
        request,
        "document_detail.html",
        {
            "library": library_return(request, app),
            "application": app,
            "grant": grant,
            "document": document,
            "entry": entry,
            "source_check": source_check,
            "type_choices": TYPE_CHOICES,
            "capability": capability_panel(app, entry) if entry else None,
            "document_ai": document_ai_panel(app, grant, entry, source_check),
            "versions": graph_usage(app, [entry]).get(str(entry.pk), []) if entry else [],
            "can_delete": grant.role == "owner"
            or (grant.role == "contributor" and document.uploaded_by_id == request.user.pk),
            "scan_required": settings.DOCUMENT_SCAN_REQUIRED,
            "can_process": grant.role in {"owner", "contributor"}
            and feature_enabled("knowledge", app),
            "can_reconvert": grant.role == "owner"
            and feature_enabled("knowledge", app)
            and document.status == "ready"
            and not document.original_removed_at
            and bool(original_stored(app, document.pk)),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
@login_required
@require_http_methods(["GET", "POST"])
def source_delete(request, pk, source_id):
    """Stop tracking an origin, and decide what happens to what it brought in.

    Two different things get called "delete a source", and which one somebody
    means is not guessable: forgetting where documents came from, or removing
    the documents as well. The dialog asks, and names the count either way,
    rather than picking the destructive reading on their behalf.

    Forgetting is the safe one and is offered first. The documents stay and
    reappear under everything else; what is lost is the ability to check the
    origin again, which is recoverable by importing the address once more.
    """
    from .knowledge_sources import forget

    app, grant = application_for(request.user, pk)
    if grant.role != "owner":
        raise PermissionDenied
    source = get_object_or_404(KnowledgeSource, pk=source_id, application=app)
    files = Document.objects.filter(source=source).exclude(status="deleted")
    if request.method == "POST":
        remove_documents = request.POST.get("documents") == "delete"
        kept, removed = forget(request.user, pk, source_id, remove_documents=remove_documents)
        if removed:
            messages.success(
                request, f"Source removed, along with {removed} document(s) it brought in."
            )
        else:
            messages.success(
                request,
                f"Source removed. {kept} document(s) it brought in were kept and now "
                "appear under everything else.",
            )
        return redirect("documents", pk=pk)
    return render(
        request,
        "source_delete.html",
        {"application": app, "source": source, "file_count": files.count()},
    )


@login_required
@require_http_methods(["POST"])
def source_resync(request, pk, source_id):
    """Bring a source up to date, because a person asked.

    The scheduled check notices drift and stops there. This is the other half:
    the only path that acts on what it found, and it exists only behind a button
    somebody presses. A POST, because it downloads.
    """
    from .knowledge_sources import resync

    try:
        queued, orphaned = resync(request.user, pk, source_id)
    except ValidationError as failure:
        messages.error(request, " ".join(getattr(failure, "messages", [str(failure)])))
        return redirect(return_route(request), pk=pk)
    except FetchError as failure:
        messages.error(request, str(failure))
        return redirect(return_route(request), pk=pk)
    if queued:
        messages.success(request, f"Queued {queued} new or changed file(s) for download.")
    else:
        messages.success(request, "This source is already up to date.")
    if orphaned:
        messages.warning(
            request,
            f"{orphaned} document(s) under this source are no longer at the origin. "
            "They are kept and marked, not deleted.",
        )
    return redirect(return_route(request), pk=pk)


@login_required
@require_http_methods(["POST"])
def document_retry(request, pk, document_id):
    """Put a failed document back in the queue for the step that failed.

    A conversion can fail for reasons that have nothing to do with the file -
    the worker restarting mid-run, a moment of contention, a host that was
    briefly unreachable. Until now the only way back was to delete the source
    and import it again, which for one file out of a directory import meant
    re-importing the directory.

    Where it goes back to depends on what is missing. A document whose bytes are
    still stored failed at conversion, so it returns to `queued`. A link-sourced
    document with nothing stored never got them, so it returns to `pending` and
    the download is attempted again.
    """
    app, grant = application_for(request.user, pk)
    doc = get_object_or_404(
        Document.objects.filter(status="failed"), pk=document_id, application=app
    )
    if not (
        grant.role == "owner"
        or (grant.role == "contributor" and doc.uploaded_by_id == request.user.pk)
    ):
        raise PermissionDenied
    stored = original_stored(app, doc.pk)
    if stored is None:
        messages.error(request, STORE_UNANSWERED)
        return redirect(return_route(request), pk=pk)
    if not stored and not doc.source_url:
        messages.error(
            request,
            "This document has no stored file and no link to fetch it from. Upload it again.",
        )
        return redirect(return_route(request), pk=pk)
    with transaction.atomic():
        # Guarded on `failed` so two people pressing retry queue one attempt.
        moved = Document.objects.filter(pk=doc.pk, status="failed").update(
            status="queued" if stored else "pending",
            conversion_error="",
            conversion_started_at=None,
            conversion_actor=request.user,
        )
        if moved:
            audit(request.user, "document.retried", doc.pk, app.product.portfolio.organization)
    if moved:
        messages.success(
            request,
            "Queued for another attempt. Progress appears beside it."
            if stored
            else "Queued to download again. Progress appears beside it.",
        )
    return redirect(return_route(request), pk=pk)


def document_delete(request, pk, document_id):
    app, grant = application_for(request.user, pk)
    doc = get_object_or_404(
        Document.objects.exclude(status="deleted"), pk=document_id, application=app
    )
    if not (
        grant.role == "owner"
        or (grant.role == "contributor" and doc.uploaded_by_id == request.user.pk)
    ):
        raise PermissionDenied
    if request.method == "POST":
        try:
            with transaction.atomic():
                locked = Document.objects.select_for_update().get(pk=doc.pk)
                originals.store().delete(app, doc.pk)
                KnowledgeEntry.objects.filter(document=locked).delete()
                locked.status = "deleted"
                locked.conversion_error = ""
                locked.save(update_fields=["status", "conversion_error"])
                audit(
                    request.user, "document.deleted", locked.pk, app.product.portfolio.organization
                )
        except OSError:
            messages.error(request, "The file is currently in use. Please retry deletion shortly.")
            return redirect("document-delete", pk=pk, document_id=document_id)
        messages.success(request, f"Deleted \u201c{doc.name}\u201d and the text read from it.")
        return redirect("documents", pk=pk)
    entry = KnowledgeEntry.objects.filter(document=doc, active=True).first()
    return render(
        request,
        "document_delete.html",
        {"application": app, "document": doc, "quoted": times_quoted(app, request.user, entry)},
    )


@login_required
@require_http_methods(["GET", "POST"])
def source_remove(request, pk, entry_id):
    """Take a note or an imported record out of the library, after asking by name.

    The same archiving its own page does (`knowledge_views.knowledge_detail`): the
    row is retired, never deleted, so what was decided from it still says what it
    rested on. A file has its own page for this (`document_delete`).
    """
    from .workbench import access

    app, _ = access(request.user, pk, "knowledge", write=True)
    entry = get_object_or_404(
        KnowledgeEntry.objects.visible_to(request.user).filter(document__isnull=True),
        pk=entry_id, application=app, active=True,
    )
    if request.method == "POST":
        with transaction.atomic():
            entry.active = False
            entry.save(update_fields=["active"])
            audit(request.user, "knowledge.archived", entry.pk, app.product.portfolio.organization)
        messages.success(request, f"Removed \u201c{entry.title}\u201d from the library.")
        return redirect("documents", pk=pk)
    return render(
        request,
        "source_remove.html",
        {"application": app, "entry": entry, "quoted": times_quoted(app, request.user, entry)},
    )


def times_quoted(app, user, entry):
    """How many of this person's own conversations quote a source: said before it goes."""
    from .models import ChatMessage

    if entry is None:
        return 0
    cited = ChatMessage.objects.filter(application=app, user=user, role="assistant").exclude(
        citations=[]
    ).values_list("conversation_id", "citations")
    return len({
        conversation for conversation, citations in cited
        if any(citation.get("id") == str(entry.pk) for citation in citations)
    })
