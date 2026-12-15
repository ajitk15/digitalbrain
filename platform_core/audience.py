"""Who may read a source that was written from other records.

Knowledge → Learned writes a source out of records the platform already holds: an
incident and the cause confirmed for it, a ticket and the passages its plan cited.
Some of those only some people may open (`permissions.py`). The source used to
start with no list at all, so accepting an incident learning showed its title,
its cause and triage's words to every member of the application - including the
ones the source system keeps the incident from.

**It keeps its records' audience.** `record` writes one `SourceOrigin` a record,
and `recompute` gives the source the intersection of their lists, dated by the
oldest check among them: it is readable by someone who may open every record it
came from, for exactly as long as that is known. So `permissions.permitted` and
`KnowledgeEntry.objects.visible_to` - which every screen, answer, tool and API
already read through - need no second rule.

**It follows them.** Any write to a record's list, its check, its restriction from
AI or whether it is current recomputes what was built from it, in the same
transaction (`KnowledgeEntryQuerySet.update`, `triggers.entry_saved`). A record is
found by its address, so a re-import is followed; one that was retired goes on
being read until its check expires, then closes; one that was deleted closes the
source if only some people could open it, and is ignored if everyone could.
`recompute_if_due` does it again for everything, for what wrote without saying so.

**Reaching more people takes two.** `ask` puts forward the text as it would be
shown, after `findings` has read it for what the restricted records say, with who
would gain it and why; `decide` is somebody else, an owner who may open every
record it came from - never the person who asked, whatever `allow_self_approval`
says, since that setting is about a change to code and this is about who reads a
record another system keeps from them. Both see the same `basis`, and an approval
of something that moved in between is refused. `take_back` puts the records'
audience back. Each step is audited with counts, never the words.
"""

import hashlib
import json
import logging
import re
import time
from collections import Counter
from dataclasses import dataclass

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .services import audit

logger = logging.getLogger(__name__)

#: A run of this many of a restricted record's words, repeated, is a quotation.
RUN_WORDS = 8
#: And of its title: "the Northgate payroll export" gives INC0042's away.
TITLE_WORDS = 3
#: A name or title shorter than this is too common a word to look for.
MIN_NAME = 4
#: How the maintenance lane finds what wrote without saying so.
RECONCILE_SECONDS = 600
REDACTED = "[restricted record]"

_last_reconcile = None


# ── what a source inherits ────────────────────────────────────────────────────


@dataclass(frozen=True)
class Inherited:
    """What a source's records give it. `principals` None: every member."""

    principals: list | None
    checked_at: object
    restricted: bool
    marked: str
    #: Records that are gone and had a list, which is why nobody may read it.
    missing: int


def watched(entries):
    """The ids of sources built from any of these, asked before they are written:
    the write may change what the queryset selects. One query where an
    application has no derived source, which is most writes."""
    from .models import SourceOrigin

    links = list(
        SourceOrigin.objects.filter(
            application__in=entries.order_by().values("application_id")
        ).values_list("entry_id", "origin_id", "application_id", "address")
    )
    if not links:
        return []
    written = list(entries.order_by().values_list("pk", "application_id", "source"))
    ids = {pk for pk, _, _ in written}
    addresses = {(app_id, source) for _, app_id, source in written if source}
    return sorted(
        {
            entry_id
            for entry_id, origin_id, app_id, address in links
            if origin_id in ids or (app_id, address) in addresses
        }
    )


def saved(entry):
    """After one source is saved or deleted: the same, for a single row."""
    from .models import SourceOrigin

    links = SourceOrigin.objects.filter(application_id=entry.application_id)
    mine = Q(origin_id=entry.pk) | Q(origin__isnull=True)
    if entry.source:
        mine |= Q(address=entry.source)
    found = list(links.filter(mine).values_list("entry_id", flat=True).distinct())
    if found:
        recompute(found)


def current(links):
    """The rows to read now for each link: the record's live revision - found by its
    address, since a re-import is a new row - else the row it was written from.

    A learned source is never re-imported: another row at its address is a
    redacted text an owner published, which says nothing about who may read what
    this one was written from. So it is always its own row.
    """
    from .code_knowledge import LEARNED_PREFIX
    from .models import KnowledgeEntry

    addresses = {
        (link.application_id, link.address)
        for link in links
        if link.address and not link.address.startswith(LEARNED_PREFIX)
    }
    live = {}
    if addresses:
        for row in KnowledgeEntry.objects.filter(
            application_id__in={app_id for app_id, _ in addresses},
            source__in={address for _, address in addresses},
            active=True,
        ).defer("content"):
            live.setdefault((row.application_id, row.source), []).append(row)
    return [
        live.get((link.application_id, link.address)) or ([link.origin] if link.origin_id else [])
        for link in links
    ]


def inherited(links, rows):
    """`Inherited` from these links, read as `current` found them."""
    from .sensitivity import RESTRICTED, rank

    lists, checks, restricted, marked, missing = [], [], False, "", 0
    for link, found in zip(links, rows, strict=True):
        if not found and link.listed:
            # It had a list and it is gone: nobody is known to be allowed.
            missing += 1
            lists.append(set())
        for row in found:
            if row.access_principals is not None:
                lists.append(set(row.access_principals))
                checks.append(row.access_checked_at)
            restricted = restricted or row.sensitivity == RESTRICTED
            marked = max(marked, row.personal_marked, key=rank)
    return Inherited(
        principals=sorted(set.intersection(*lists)) if lists else None,
        # Believed only as long as the oldest of them is; unchecked, not at all.
        checked_at=None if not checks or None in checks else min(checks),
        restricted=restricted,
        marked=marked,
        missing=missing,
    )


def published_ids(entry_ids):
    """Which of these a second person approved for every member."""
    from .models import AudienceRequest

    return set(
        AudienceRequest.objects.filter(
            published__in=entry_ids, state="approved"
        ).values_list("published_id", flat=True)
    )


def recompute(entry_ids):
    """Give derived sources their records' audience. Returns how many changed.

    The derived rows are locked before their records are read, so two records
    changing at once cannot each write a list without the other's change. A
    source an owner published keeps what was approved. Restriction from AI is
    only ever added here: lifting it is a person's decision on the source.
    """
    from .models import KnowledgeEntry, SourceOrigin
    from .sensitivity import RESTRICTED, rank

    changed = 0
    with transaction.atomic():
        entries = list(
            KnowledgeEntry.objects.select_for_update()
            .filter(pk__in=list(entry_ids))
            .order_by("pk")
            .defer("content")
        )
        approved = published_ids([entry.pk for entry in entries])
        links = {}
        for link in SourceOrigin.objects.filter(
            entry__in=[e.pk for e in entries if e.pk not in approved]
        ).select_related("origin").defer("origin__content"):
            links.setdefault(link.entry_id, []).append(link)
        for entry in entries:
            mine = links.get(entry.pk)
            if not mine:
                continue
            rows = current(mine)
            for link, found in zip(mine, rows, strict=True):
                listed = any(row.access_principals is not None for row in found)
                if found and listed != link.listed:
                    SourceOrigin.objects.filter(pk=link.pk).update(listed=listed)
            given = inherited(mine, rows)
            values = {}
            if given.principals != entry.access_principals:
                values["access_principals"] = given.principals
            if given.checked_at != entry.access_checked_at:
                values["access_checked_at"] = given.checked_at
            if given.restricted and entry.sensitivity != RESTRICTED:
                values["sensitivity"] = RESTRICTED
            if rank(given.marked) > rank(entry.personal_marked):
                values["personal_marked"] = given.marked
            if values:
                # Through the queryset, so a source built from this one follows.
                KnowledgeEntry.objects.filter(pk=entry.pk).update(**values)
                changed += 1
    return changed


class Records:
    """The records some text was written from, read once for a page of them."""

    def __init__(self, app, ids):
        from .models import KnowledgeEntry, SourceOrigin

        rows = list(
            KnowledgeEntry.objects.filter(application=app, pk__in=list(ids)).defer("content")
        )
        links = [
            SourceOrigin(
                application=app, origin=row, address=row.source,
                listed=row.access_principals is not None,
            )
            for row in rows
        ]
        self.found = {
            str(row.pk): (link, now)
            for row, link, now in zip(rows, links, current(links), strict=True)
        }

    def _of(self, ids):
        return [self.found[pk] for pk in ids if pk in self.found]

    def gone(self, ids):
        return [pk for pk in ids if pk not in self.found]

    def may_open(self, ids, user):
        from .permissions import permitted

        return all(permitted(row, user) for _, now in self._of(ids) for row in now)

    def given(self, ids):
        mine = self._of(ids)
        return inherited([link for link, _ in mine], [now for _, now in mine])


def enforced(app):
    """Whether any record here is, or will be, only for some people. Where none is,
    a record that is gone kept nothing from anybody."""
    from .models import Connector, KnowledgeEntry

    return (
        KnowledgeEntry.objects.filter(application=app, access_principals__isnull=False).exists()
        or Connector.objects.filter(application=app, enforce_permissions=True).exists()
    )


def record(entry, ids, user, lost=0):
    """Say what a new source was written from, and give it their audience.

    In the caller's transaction. The records are locked and read again first: a
    list that lost `user` since they opened the page refuses the whole thing,
    and so does a record that is no longer there (`lost`, or an id that finds
    nothing) where any is only for some people - nobody can say who may read
    what it told.
    """
    from .models import KnowledgeEntry, SourceOrigin

    rows = list(
        KnowledgeEntry.objects.select_for_update()
        .filter(application_id=entry.application_id, pk__in=list(ids))
        .order_by("pk")
        .defer("content")
    )
    if (lost or len(rows) != len(set(ids))) and enforced(entry.application):
        raise ValidationError(
            "A record this was written from is no longer here, so who may read it cannot "
            "be worked out. Nothing was added."
        )
    links = [
        SourceOrigin(
            application_id=entry.application_id,
            entry=entry,
            origin=row,
            address=row.source,
            listed=row.access_principals is not None,
        )
        for row in rows
    ]
    if not may_open_all(links, user):
        raise ValidationError(
            "You can no longer open every record this was written from. Nothing was added."
        )
    SourceOrigin.objects.bulk_create(links)
    recompute([entry.pk])
    entry.refresh_from_db()


def may_open_all(links, user):
    """Whether this person may open every record behind these links, as it is now."""
    from .permissions import permitted

    return all(
        all(permitted(row, user) for row in rows) if rows else not link.listed
        for link, rows in zip(links, current(links), strict=True)
    )


def links_of(entry):
    from .models import SourceOrigin

    return list(
        SourceOrigin.objects.filter(entry=entry)
        .select_related("origin")
        .defer("origin__content")
        .order_by("pk")
    )


# ── who reads it, and who would ───────────────────────────────────────────────


@dataclass(frozen=True)
class Readers:
    """Who in an application may read something, against everyone who has it open."""

    reads: list
    gains: list

    @property
    def total(self):
        return len(self.reads) + len(self.gains)


def members(app):
    """Everyone whose grant opens this application now."""
    from .models import ApplicationGrant

    grants = ApplicationGrant.objects.filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()),
        application=app,
        user__is_active=True,
    ).select_related("user")
    return sorted((grant.user for grant in grants), key=lambda user: user.get_username())


def readers(people, principals, checked_at):
    """`Readers` of something with this list, by `permissions.permitted`'s rule."""
    from .permissions import expired

    if principals is None:
        return Readers(list(people), [])
    closed = expired(checked_at)
    reads = [p for p in people if not closed and str(p.pk) in principals]
    return Readers(reads, [p for p in people if p not in reads])


# ── redaction review ──────────────────────────────────────────────────────────

#: A key as an address ends with one: letters, then digits.
ADDRESS_KEY = re.compile(r"[A-Za-z]{2,10}-?\d{1,10}")
WORD = re.compile(r"[\w'-]+")

#: Each rule, as the page says what it found.
FINDINGS = {
    "title": "repeats the title of a record only some people may open",
    "phrase": f"uses {TITLE_WORDS} or more words of such a title in a row",
    "key": "names such a record by its key or number",
    "quotation": f"repeats {RUN_WORDS} or more of its words in a row",
    "person": "names a person",
}


def restricted_rows(entry):
    """The current rows, with text, of the records only some people may open."""
    from .models import KnowledgeEntry

    rows = [
        row
        for found in current(links_of(entry))
        for row in found
        if row.access_principals is not None
    ]
    return list(KnowledgeEntry.objects.filter(pk__in=[row.pk for row in rows]).order_by("pk"))


def keys_of(row):
    """What a record is called by: its ticket key, its ServiceNow number, and the
    last part of its address where that is a key (`.../browse/CARE-9`)."""
    from .references import RECORD_NUMBER, own_keys

    last = row.source.rstrip("/").rsplit("/", 1)[-1]
    return (
        set(own_keys(row.title, row.content))
        | set(RECORD_NUMBER.findall(f"{row.title}\n{row.content[:600]}"))
        | ({last} if ADDRESS_KEY.fullmatch(last) else set())
    )


def whole(phrase):
    """`phrase` as words of their own, whatever its case and spacing."""
    parts = [re.escape(part) for part in phrase.split()]
    return re.compile(r"(?<![\w-])" + r"\s+".join(parts) + r"(?![\w-])", re.IGNORECASE)


def title_runs(text, title):
    """[(start, end)] where `text` uses `TITLE_WORDS` or more of a title's words
    in the title's own order. Two of them must be more than a joining word."""
    said = [(word.group().casefold(), word.span()) for word in WORD.finditer(text)]
    named = [word.casefold() for word in WORD.findall(title)]
    runs, at = [], 0
    while at < len(said):
        longest = 0
        for start in range(len(named)):
            length = 0
            while (
                at + length < len(said)
                and start + length < len(named)
                and said[at + length][0] == named[start + length]
            ):
                length += 1
            longest = max(longest, length)
        words = [said[at + step][0] for step in range(longest)]
        if longest >= TITLE_WORDS and sum(len(word) >= MIN_NAME for word in words) >= 2:
            runs.append((said[at][1][0], said[at + longest - 1][1][1]))
            at += longest
        else:
            at += 1
    return runs


def findings(app, title, text, rows, people):
    """[(rule, what it matched)] in the text as it would be shown, by rules.

    Never a verdict that it is safe: a description in other words passes all of
    them, which is why two people read it. Personal data is not here - `ask`
    refuses it.
    """
    body = f"{title}\n{text}"
    found = []
    for row in rows:
        if len(row.title) >= MIN_NAME and whole(row.title).search(body):
            found.append(("title", row.title))
        elif spans := title_runs(body, row.title):
            found.append(("phrase", body[slice(*spans[0])]))
        found += [("key", key) for key in sorted(keys_of(row)) if whole(key).search(body)]
    words = [word.casefold() for word in WORD.findall(body)]
    runs = {
        tuple(words[start : start + RUN_WORDS])
        for start in range(len(words) - RUN_WORDS + 1)
    }
    for row in rows:
        said = [word.casefold() for word in WORD.findall(row.content)]
        for start in range(len(said) - RUN_WORDS + 1):
            if tuple(said[start : start + RUN_WORDS]) in runs:
                found.append(("quotation", " ".join(said[start : start + RUN_WORDS])))
                break
    names = {
        name
        for person in people
        for name in (person.get_full_name(), person.get_username())
        if name and len(name) >= MIN_NAME
    }
    found += [("person", name) for name in sorted(names) if whole(name).search(body)]
    return found


def redacted(text, rows):
    """A first draft with the restricted records' titles, phrases of them and keys
    taken out. What is left still has to be read: a rule cannot tell what a sentence gives away."""
    for row in rows:
        for phrase in sorted({row.title, *keys_of(row)}, key=len, reverse=True):
            if len(phrase) >= MIN_NAME:
                text = whole(phrase).sub(REDACTED, text)
        for start, end in reversed(title_runs(text, row.title)):
            text = text[:start] + REDACTED + text[end:]
    return text


# ── showing it to every member ────────────────────────────────────────────────


def basis(entry, links):
    """A fingerprint of what somebody reviewed: the source, each record behind it
    and who may open each. Not when they were last checked, which moves daily."""
    seen = [
        [
            str(row.pk), row.digest, row.sensitivity,
            None if row.access_principals is None else sorted(row.access_principals),
        ]
        for rows in current(links)
        for row in rows
    ]
    gone = sum(not rows for rows in current(links))
    return hashlib.sha256(
        json.dumps([entry.digest, entry.title, sorted(seen, key=str), gone]).encode()
    ).hexdigest()


CHANGED = (
    "The source, a record it came from or who may open one has changed since this page was "
    "opened. Nothing was changed. Read it again."
)


def _held(user, app_id, entry_id, owner=False):
    """(app, grant, entry, links) for someone acting on a derived source's audience,
    with the records and then the source locked. In the caller's transaction."""
    from .models import KnowledgeEntry
    from .workbench import access

    app, grant = access(user, app_id, "knowledge", write=True)
    if owner and grant.role != "owner":
        raise PermissionDenied
    entry = (
        KnowledgeEntry.objects.filter(application=app, active=True, pk=entry_id)
        .visible_to(user)
        .first()
    )
    if entry is None:
        raise KnowledgeEntry.DoesNotExist
    links = links_of(entry)
    origins = [row.pk for rows in current(links) for row in rows]
    list(
        KnowledgeEntry.objects.select_for_update()
        .filter(pk__in=origins)
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    entry = KnowledgeEntry.objects.select_for_update().get(pk=entry.pk)
    if not may_open_all(links, user):
        raise PermissionDenied
    return app, grant, entry, links


def ask(user, app_id, entry_id, title, text, reason, seen, acknowledged=False):
    """Put a derived source forward for every member. Returns the `AudienceRequest`.

    Changes who may read nothing: that waits for `decide`.
    """
    from .models import AudienceRequest
    from .sensitivity import scan

    title, text, reason = title.strip()[:200], text.strip(), reason.strip()[:1000]
    if not title or not text:
        raise ValidationError("Write the title and the text as every member should see them.")
    if not reason:
        raise ValidationError("Say why every member should be able to read it.")
    with transaction.atomic():
        app, _, entry, links = _held(user, app_id, entry_id)
        if entry.access_principals is None:
            raise ValidationError("Every member can read this source already.")
        if basis(entry, links) != seen:
            raise ValidationError(CHANGED)
        if AudienceRequest.objects.filter(entry=entry, state="pending").exists():
            raise ValidationError("This is already waiting for a second person.")
        if scan(f"{title}\n{text}") or entry.personal_marked:
            raise ValidationError(
                "The text looks like it holds personal data, or the source is marked as "
                "holding it. Take it out first: it cannot be shown to every member."
            )
        people = members(app)
        found = findings(app, title, text, restricted_rows(entry), people)
        if found and not acknowledged:
            raise ValidationError(
                "The text still says something from the restricted records. Change it, or "
                "confirm you read each finding and it may be shown."
            )
        request = AudienceRequest.objects.create(
            application=app,
            entry=entry,
            title=title,
            text=text,
            reason=reason,
            basis=seen,
            gains=len(readers(people, entry.access_principals, entry.access_checked_at).gains),
            findings=dict(Counter(rule for rule, _ in found)),
            requested_by=user,
        )
        _audited(user, "asked", request)
    return request


def decide(user, app_id, request_id, approve, seen, note=""):
    """Approve or decline what somebody else asked for. Returns the request.

    A request whose source or records moved since it was made is marked out of
    date instead, whoever is deciding: what would be shown was reviewed against
    records that no longer say that.
    """
    from .models import AudienceRequest

    with transaction.atomic():
        request = (
            AudienceRequest.objects.filter(application_id=app_id, pk=request_id)
            .select_related("entry")
            .first()
        )
        if request is None:
            raise AudienceRequest.DoesNotExist
        app, _, entry, links = _held(user, app_id, request.entry_id, owner=True)
        request = AudienceRequest.objects.select_for_update().get(pk=request.pk)
        if request.state != "pending":
            raise ValidationError("This was already decided.")
        if request.requested_by_id == user.pk:
            raise ValidationError(
                "A second person decides this: whoever asked for it cannot approve it."
            )
        now = basis(entry, links)
        if now != request.basis:
            state = "stale"
        elif now != seen:
            raise ValidationError(CHANGED)
        else:
            state = "approved" if approve else "declined"
        request.state = state
        request.decided_by = user
        request.decided_at = timezone.now()
        request.decision_note = note.strip()[:1000]
        if state == "approved":
            request.published = _publish(user, app, entry, links, request)
            request.gains = len(
                readers(members(app), entry.access_principals, entry.access_checked_at).gains
            )
        request.save()
        _audited(user, state, request)
    return request


def _publish(user, app, entry, links, request):
    """The source every member may read: this row if its text was left as it was,
    else a new one under the same address that supersedes it, as any record does."""
    from .models import KnowledgeEntry, LearningCandidate, SourceOrigin
    from .workbench import add_knowledge

    if (request.title, request.text) == (entry.title, entry.content.strip()):
        KnowledgeEntry.objects.filter(pk=entry.pk).update(
            access_principals=None, access_checked_at=None
        )
        return entry
    KnowledgeEntry.objects.filter(pk=entry.pk).update(active=False)
    shown = add_knowledge(user, app.pk, request.title, request.text, source=entry.source)
    # Its records stay with it, so taking it back puts their audience on it.
    SourceOrigin.objects.bulk_create(
        SourceOrigin(
            application=app, entry=shown, origin_id=link.origin_id,
            address=link.address, listed=link.listed,
        )
        for link in links
    )
    LearningCandidate.objects.filter(entry=entry).update(entry=shown)
    return shown


def take_back(user, app_id, request_id, note=""):
    """Withdraw a request that is waiting, or one that was approved - which gives the
    source its records' audience again. The asker or an owner."""
    from .models import AudienceRequest
    from .workbench import access

    app, grant = access(user, app_id, "knowledge", write=True)
    with transaction.atomic():
        request = (
            AudienceRequest.objects.select_for_update()
            .filter(application=app, pk=request_id)
            .first()
        )
        if request is None:
            raise AudienceRequest.DoesNotExist
        if request.state not in {"pending", "approved"}:
            raise ValidationError("There is nothing to take back.")
        if grant.role != "owner" and request.requested_by_id != user.pk:
            raise PermissionDenied
        shown = request.published_id
        request.state = "withdrawn"
        request.decided_by = user
        request.decided_at = timezone.now()
        request.decision_note = note.strip()[:1000]
        request.save()
        if shown:
            recompute([shown])
        _audited(user, "taken_back", request)
    return request


def _audited(user, what, request):
    audit(
        user,
        f"learning.audience_{what}",
        request.entry_id,
        request.application.product.portfolio.organization,
        details={
            "request": str(request.pk),
            "gains": request.gains,
            "findings": request.findings,
            "asked_by": str(request.requested_by_id),
        },
    )


def deciding(grants):
    """{application id: how many requests this person could decide}, for the
    Attention item. `grants` is their own, by application; one query."""
    from types import SimpleNamespace

    from .models import AudienceRequest
    from .permissions import permitted

    owned = {app_id: grant for app_id, grant in grants.items() if grant and grant.role == "owner"}
    if not owned:
        return {}
    viewer = SimpleNamespace(pk=next(iter(owned.values())).user_id)
    return Counter(
        app_id
        for app_id, asked_by, principals, checked_at in AudienceRequest.objects.filter(
            application__in=list(owned), state="pending", entry__active=True
        ).values_list(
            "application_id", "requested_by_id",
            "entry__access_principals", "entry__access_checked_at",
        )
        if asked_by != viewer.pk
        and permitted(
            SimpleNamespace(access_principals=principals, access_checked_at=checked_at), viewer
        )
    )


def waiting_for(app, user):
    """Requests here that this person could decide: another's, as an owner who may
    open the source."""
    from .models import AudienceRequest, KnowledgeEntry

    pending = list(
        AudienceRequest.objects.filter(application=app, state="pending", entry__active=True)
        .exclude(requested_by=user)
        .select_related("entry", "requested_by")
        .defer("text", "entry__content")
    )
    hidden = KnowledgeEntry.objects.filter(
        pk__in=[request.entry_id for request in pending]
    ).hidden_ids(user)
    return [request for request in pending if str(request.entry_id) not in hidden]


# ── keeping up ────────────────────────────────────────────────────────────────


def backfill():
    """Record what accepted learnings were written from where nothing says so: one a
    release before this table existed wrote. Closed if a record cannot be found.
    Migration 0134 did the same for those accepted before it."""
    from .learning import origin_sets
    from .models import KnowledgeEntry, LearningCandidate, SourceOrigin

    made = 0
    candidates = LearningCandidate.objects.filter(
        kind__in=["change", "incident"], entry__isnull=False, entry__origins__isnull=True
    ).select_related("application", "entry", "run", "verdict__hypothesis__run")
    for candidate in candidates:
        app = candidate.application
        ids, lost = origin_sets(app, [candidate])[candidate.pk]
        rows = KnowledgeEntry.objects.filter(application=app, pk__in=ids).defer("content")
        links = [
            SourceOrigin(
                application=app, entry=candidate.entry, origin=row, address=row.source,
                listed=row.access_principals is not None,
            )
            for row in rows
        ]
        if lost and enforced(app):
            links.append(SourceOrigin(application=app, entry=candidate.entry, listed=True))
        if not links:
            continue
        with transaction.atomic():
            SourceOrigin.objects.bulk_create(links)
            recompute([candidate.entry_id])
        made += 1
    return made


def wider_than_records():
    """Derived sources readable by somebody their records are not: always empty.
    `verify_restore` and the tests ask; `recompute_if_due` puts one right."""
    from .models import KnowledgeEntry, SourceOrigin

    links = {}
    for link in SourceOrigin.objects.select_related("origin").defer("origin__content"):
        links.setdefault(link.entry_id, []).append(link)
    approved = published_ids(list(links))
    wide = []
    for entry in KnowledgeEntry.objects.filter(pk__in=list(links)).defer("content"):
        if entry.pk in approved:
            continue
        mine = links[entry.pk]
        given = inherited(mine, current(mine))
        if given.principals is None:
            continue
        if entry.access_principals is None or set(entry.access_principals) - set(
            given.principals
        ):
            wide.append(entry.pk)
    return wide


def recompute_if_due():
    """The maintenance lane's step: every derived source again, every
    `RECONCILE_SECONDS`, for a write that said nothing - a restore, a release
    before this one still serving while this one starts."""
    global _last_reconcile
    from .models import SourceOrigin

    now = time.monotonic()
    if _last_reconcile is not None and now - _last_reconcile < RECONCILE_SECONDS:
        return False
    _last_reconcile = now
    made = backfill()
    changed = recompute(
        SourceOrigin.objects.order_by().values_list("entry_id", flat=True).distinct()
    )
    if made or changed:
        logger.info(
            "derived_audience_reconciled",
            extra={"event": "derived_audience_reconciled", "recorded": made, "changed": changed},
        )
    return True
