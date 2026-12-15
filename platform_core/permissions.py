"""Source-system permissions: show and cite a record only to who may open it.

An application grant decides who can use an application. It does not say who
may open each Jira issue in it: a connector reads with one service account, so
everything that account can browse was citable to every member. With a
connector's "Enforce source permissions" on, each record it imports carries
the platform users the source system lets open it, and every answer path
filters by the person asking:

- graph citations and keyword search, including what embeddings found;
- the chat tools (search, fetch, citation checks) and the API;
- Code Factory, as the run's requester, and its ticket picker.

**Fail closed.** A record from an enforcing connector starts with nobody
allowed and stays invisible to AI until its first check. A caller with no user
(the operations graph's own rebuild, the benchmark's automatic run) sees only
records with no list at all. A member is allowed only if their account could
be found and the system said yes; a lookup that fails, a hidden email address,
a check past the per-sync cap - each leaves them out, never in.

**And on every screen a member reads** (`KnowledgeEntryQuerySet.visible_to`,
`documentation/engineering/source-permissions-matrix.md`): Tickets, Documents
and Automations list only what the person may open, a source's page and its
rules mark answer 404 as for a missing one, ServiceOps' incidents, what connects
them, triage and its API do the same (`ops_graph._live`), the graph's canvas, Map, export,
themes and health drop the record's nodes and edges (`graphs.for_viewer`, a copy
- a prepared revision is shared), Check sources reads only what they may see,
code-to-requirement links (`code_knowledge.references(viewer=)`) and a code
review's findings are held to the reader, and a Code Factory run or plan about
a ticket they may not open is not found, its Attention item and Learned change
record left out. A page everyone shares - code documentation, a run's before
and after picture, a stored benchmark or release report - reads as nobody
(`viewer=None`): only records with no list. Counts follow the reader too: a
member is told how many records they may open, never how many exist (tab badges,
the knowledge cycle's Feed stage). An answer shown earlier that cites a record
the reader can no longer open is withheld whole when the conversation is read
again (`chat_views.withhold`). What is still shown: a version's source count, and
to owners the connector itself and its waiting checks. ServiceNow and SharePoint
are not checked: ServiceNow ACLs are scripts evaluated per user and SharePoint
reads as the application, and both need delegated per-user access this
platform does not have. A connector of those kinds cannot switch it on.

Jira: each member is matched to an account by email (Cloud
`user/search?query`, Data Center `user/search?username`), remembered in
`ExternalIdentity`, and then asked of each issue with
`user/viewissue/search` - "can this account browse this issue". Issues imported
or changed in a sync, and those not checked for `RECHECK_HOURS`, are checked,
at most `MAX_CHECKS` questions a sync, **never more** - a membership larger than
the cap is checked over several syncs. An issue part-way through keeps its
answers in `access_progress` (with a fingerprint of the members and when the
check started) and goes first at the next sync; a partial check is never
published, except that a "no" takes the member out of the published list at once.
The queue interleaves never-checked and oldest-due issues, so arrivals cannot
starve re-checks. Jira asking to slow down (429/503) pauses the run with its
checkpoint; another failure is retried once, and **every call that leaves is
charged to the cap before it does**, the retry included. A finished check is
published only if no later-started check already was, and is dated by when it
started. An issue Jira cannot answer for - deleted, or refused twice - costs
itself: it is set aside and tried again in its turn, where it used to end the
whole refresh, first in the queue, every time. One refresh of a board runs at a
time (`claim`), and a worker that lost its turn writes nothing.
`Connector.permission_run` keeps the last run's figures for the connector list.

**Every connector is classified before it imports** (tracker A3): it checks per
member (`RESTRICTED`, Jira only), or an owner stated, audited, that every member
may see everything it imports (`APPLICATION`). Anything else is `UNCLASSIFIED`
and `connectors.sync` refuses it before a call goes out; migration 0131 disabled
the ones that existed.

**A check is believed for `EXPIRES_HOURS`, then nobody may see the record.**
The stored list used to stand until a sync replaced it, so a token that expired
or a Jira that stopped answering left someone removed from a project reading its
issues in answers for as long as nobody noticed. Now a list older than that is
read as unchecked - closed to everyone - until a sync checks it again, and
`backlog` says how many records are waiting, how many are hidden and since when.
"""

import logging
import math
import uuid
from datetime import timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Min, Q
from django.db.models.fields.json import KeyTextTransform
from django.utils import timezone

logger = logging.getLogger(__name__)

#: Kinds whose permissions can be checked. Only these offer the switch.
SUPPORTED = {"jira"}
#: Questions asked of Jira per sync: members x issues. A board of a hundred
#: issues and twenty members fits; a bigger one is finished by later syncs.
MAX_CHECKS = 2000
#: How long a check stands before it is asked again. Someone removed from a
#: Jira project stops seeing its issues in answers within a day while imports
#: succeed, and within `EXPIRES_HOURS` whatever happens to them.
#: 24 unless the deployment's `[permissions]` asks for sooner (tracker B9).
RECHECK_HOURS = settings.PERMISSION_CHECKS["recheck_hours"]
#: How long a check is believed when no sync has checked it again: three missed
#: days (72), or what `[permissions]` says, never longer. Past it the record is
#: closed to everyone, owners included - the platform no longer knows who may
#: open it. This is the maximum revocation delay.
EXPIRES_HOURS = settings.PERMISSION_CHECKS["expires_hours"]


# ── Sharing modes ─────────────────────────────────────────────────────────────

#: Restricted: each record is shown only to members its system lets open it.
RESTRICTED = "restricted"
#: Approved application-wide: an owner stated every member may see it all.
APPLICATION = "application"
#: Neither: the connector does not import (`require_classified`).
UNCLASSIFIED = "unclassified"

WHY_NOT_RESTRICTED = {
    "servicenow": (
        "ServiceNow decides who may open a record with access-control scripts run "
        "for each user, and this platform reads with one integration account: it "
        "cannot ask on each member's behalf."
    ),
    "github": "GitHub is read with one token; per-member access is not checked.",
}
GENERIC_WHY = "This system is read with one service account; per-member access is not checked."


def sharing_mode(connector):
    """Restricted, approved for every member, or unclassified."""
    if connector.enforce_permissions and connector.kind in SUPPORTED:
        return RESTRICTED
    if connector.shared_approved_at is not None:
        return APPLICATION
    return UNCLASSIFIED


def why_not_restricted(kind):
    return WHY_NOT_RESTRICTED.get(kind, GENERIC_WHY)


def require_classified(connector):
    """Refuse to import from a connector nobody classified.

    A connector reads with one service account. Before this rule its records
    were shown to every member whatever that account could reach - the broad
    fallback the review's 7.1 forbids. Now an owner either has each record
    checked (Jira) or states that every member may see everything it imports.
    """
    if sharing_mode(connector) != UNCLASSIFIED:
        return
    if connector.kind in SUPPORTED:
        how = (
            "Edit it and either tick Enforce source permissions, so each issue is "
            "shown only to members Jira lets open it, or confirm every member may "
            "see everything it imports."
        )
    else:
        how = (
            why_not_restricted(connector.kind)
            + " Import only data every member of this application may see: edit the "
            "connector and confirm that, or leave it off."
        )
    raise ValidationError(f"{connector} is not classified, so it does not import. {how}")


class Everyone:
    """The viewer for a measurement that answers nobody: the benchmark."""


EVERYONE = Everyone()


def permitted(entry, viewer, now=None):
    """Whether this person may be shown this source in an answer.

    Reads `access_checked_at` as well as the list: a caller that narrows its
    query with `only()` names both (`FIELDS`), or each entry costs a query.
    """
    allowed = entry.access_principals
    if allowed is None or viewer is EVERYONE:
        return True
    if viewer is None or str(viewer.pk) not in allowed:
        return False
    return not expired(entry.access_checked_at, now)


def expired(checked_at, now=None):
    """Whether a check is too old to be believed, or was never made."""
    if checked_at is None:
        return True
    return checked_at <= (now or timezone.now()) - timedelta(hours=EXPIRES_HOURS)


def only_permitted(entries, viewer):
    now = timezone.now()
    return [entry for entry in entries if permitted(entry, viewer, now)]


def quoted_sources(citation):
    """The ids of every source a citation's words come from: its own, and each one
    its path was reached through (`via`) - "Reached by:" is a sentence from them."""
    return {str(pk) for pk in (citation.get("id"), *(citation.get("via") or ())) if pk}


def path_unrecorded(citation):
    """Whether it quotes a path from before `via` was kept, so from who knows where.

    A path that only names a reference ("names C-09") quotes no other source.
    """
    _, marker, path = str(citation.get("excerpt") or "").partition("\nReached by: ")
    return bool(marker) and "via" not in citation and not path.startswith(
        ("names ", "evidence names ")
    )


def withheld(citation, hidden):
    """Whether somebody `hidden` is kept from may not read this citation again.

    `hidden` is their `hidden_ids` over the application. A path nobody recorded
    the sources of is kept from anybody anything is hidden from.
    """
    return bool(quoted_sources(citation) & hidden) or (bool(hidden) and path_unrecorded(citation))


#: The fields `permitted` reads, for a query narrowed with `only()`.
FIELDS = ("access_principals", "access_checked_at")


# ── Jira ──────────────────────────────────────────────────────────────────────


def issue_key(url):
    """The issue key at the end of a /browse/ address, or ""."""
    _, marker, key = url.rpartition("/browse/")
    return key if marker and key and "/" not in key else ""


def jira_account(user, config, headers):
    """The member's Jira account id, found by email once and then remembered."""
    from .connector_kinds import api_json
    from .models import ExternalIdentity

    site = config["base_url"]
    known = ExternalIdentity.objects.filter(user=user, system="jira", site=site).first()
    if known and (known.method == "manual" or known.resolved_at > _stale()):
        return known.account
    account = ""
    email = (user.email or "").strip().casefold()
    if email:
        cloud = config.get("auth") == "cloud"
        url = (
            f"{site}/rest/api/3/user/search?{urlencode({'query': email})}"
            if cloud
            else f"{site}/rest/api/2/user/search?{urlencode({'username': email})}"
        )
        found = api_json(url, headers, label="Jira")
        matches = [
            person
            for person in (found if isinstance(found, list) else [])
            if isinstance(person, dict) and str(person.get("emailAddress", "")).casefold() == email
        ]
        # Exactly one, matched on the whole address. Hidden addresses or two
        # people answering is no answer: the member is left out.
        if len(matches) == 1:
            account = str(matches[0].get("accountId" if cloud else "name") or "")
    ExternalIdentity.objects.update_or_create(
        user=user,
        system="jira",
        site=site,
        defaults={"account": account, "method": "email"},
    )
    return account


def jira_can_browse(config, headers, key, account):
    from .connector_kinds import api_json

    field = "accountId" if config.get("auth") == "cloud" else "username"
    version = "3" if config.get("auth") == "cloud" else "2"
    query = urlencode({field: account, "issueKey": key, "maxResults": 1})
    found = api_json(
        f"{config['base_url']}/rest/api/{version}/user/viewissue/search?{query}",
        headers,
        label="Jira",
    )
    return isinstance(found, list) and any(
        isinstance(person, dict)
        and str(person.get("accountId" if field == "accountId" else "name")) == account
        for person in found
    )


def _stale():
    return timezone.now() - timedelta(hours=RECHECK_HOURS)


class Stopped(Exception):
    """A refresh stopped before its end. `str()` is the reason kept on the
    connector: budget, rate_limited, or superseded (another worker has the board)."""


#: HTTP answers that mean "slow down", not "no": the batch stops and resumes.
RATE_LIMITED = {429, 503}
#: Answers about the one issue asked of - it is gone, or Jira will not have the
#: question. Asking again says the same, and they say nothing about the next one.
ABOUT_THE_ISSUE = {400, 404, 410}
#: Answers about the credential: every other question would be refused too.
ABOUT_THE_CREDENTIAL = {401, 403}
#: Transient failures retried once before the issue is set aside (a lookup that
#: failed twice is a failure, not a "no").
RETRIES = 1
#: Issues in a row that failed for no reason of their own before the source is
#: taken to be down, rather than asking the rest of the budget of it.
MAX_FAILURES = 3
#: Answers gathered on one issue before they are saved part-way, so a worker
#: killed mid-issue loses at most this many.
CHECKPOINT_EVERY = 200
#: How long a worker holds a board without renewing. Two calls at the fetcher's
#: own limit fit inside a quarter of it, and it renews every quarter.
LEASE_SECONDS = 240


def clock():
    return timezone.now()


# ── One refresh of a board at a time ──────────────────────────────────────────
#
# A button press beside a scheduled import, or two connectors with different
# filters on one site, checked the same issues twice over: twice the budget, and
# the slower one could publish a "yes" it was given before the other heard "no".


def _live_lease(run, now):
    lease = (run or {}).get("lease") or {}
    until = parse(lease.get("until"))
    return lease if until is not None and until > now else None


def _lease(token):
    return {"token": token, "until": (clock() + timedelta(seconds=LEASE_SECONDS)).isoformat()}


def claim(connector):
    """A token for the only refresh of this site's issues here, or None while one runs."""
    from .connector_kinds import jira_namespace
    from .models import Connector

    with transaction.atomic():
        rows = [
            row
            for row in Connector.objects.select_for_update()
            .filter(application_id=connector.application_id, kind=connector.kind)
            .order_by("pk")
            if jira_namespace(row.config) == jira_namespace(connector.config)
        ]
        if any(_live_lease(row.permission_run, clock()) for row in rows):
            return None
        token = uuid.uuid4().hex
        for row in rows:
            if row.pk == connector.pk:
                run = {**(row.permission_run or {}), "lease": _lease(token)}
                Connector.objects.filter(pk=row.pk).update(permission_run=run)
                return token
    return None


def holding(connector, token):
    """The connector's row, locked, if this worker may still write; else `Stopped`.

    Not once its lease ran out or went to another worker, nor once the owner
    switched enforcement off or pointed the connector elsewhere: what it was
    told is no longer an answer to the question being asked.
    """
    from .models import Connector

    row = Connector.objects.select_for_update().filter(pk=connector.pk).first()
    lease = _live_lease(row.permission_run, clock()) if row is not None else None
    if (
        lease is None
        or lease.get("token") != token
        or not row.enforce_permissions
        or row.config != connector.config
    ):
        raise Stopped("superseded")
    return row


def release(connector, token, run=None):
    """End a refresh, keeping its figures - unless another worker has the board."""
    from .models import Connector

    with transaction.atomic():
        row = Connector.objects.select_for_update().filter(pk=connector.pk).first()
        if row is None or ((row.permission_run or {}).get("lease") or {}).get("token") != token:
            return
        kept = {key: value for key, value in row.permission_run.items() if key != "lease"}
        if run is not None:
            if "completed" not in run and kept.get("completed"):
                run["completed"] = kept["completed"]
            kept = run
        Connector.objects.filter(pk=row.pk).update(permission_run=kept or None)


class Refresh:
    """One refresh's lease and its counts.

    `asked` is calls that left, which is what `MAX_CHECKS` bounds; `answered` is
    questions settled; the difference is calls that failed. `lookups` are the
    account searches, at most one a member a day, counted apart.
    """

    def __init__(self, connector, token):
        self.connector = connector
        self.token = token
        self.renewed = clock()
        self.asked = self.answered = self.retries = self.lookups = 0
        self.checked = self.partial = self.failed = 0

    def charge(self):
        """Take one call from the budget before it is made, retries included."""
        if self.asked >= MAX_CHECKS:
            raise Stopped("budget")
        if clock() - self.renewed > timedelta(seconds=LEASE_SECONDS / 4):
            self.renew()
        self.asked += 1

    def renew(self):
        with transaction.atomic():
            row = holding(self.connector, self.token)
            row.permission_run["lease"] = _lease(self.token)
            row.save(update_fields=["permission_run"])
        self.renewed = clock()

    def write(self, change, *args):
        """Run one database change, only while this worker still has the board."""
        with transaction.atomic():
            holding(self.connector, self.token)
            return change(*args)

    def figures(self):
        return {
            "checked": self.checked,
            "asked": self.asked,
            "answered": self.answered,
            "partial": self.partial,
            "failed": self.failed,
            "lookups": self.lookups,
            "retries": self.retries,
        }


def membership(accounts):
    """A fingerprint of who is being asked: matched members and their accounts.

    A checkpoint made for another membership is thrown away - a member removed
    since must not be published from answers given while they belonged.
    """
    import hashlib

    text = ";".join(f"{uid}={account}" for uid, account in sorted(accounts.items()))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def resumable(progress, fingerprint, now, hours=RECHECK_HOURS):
    """Whether a checkpoint may be carried on: same members, not older than
    `hours` (older answers are stale approvals and are asked again)."""
    if not isinstance(progress, dict) or progress.get("members") != fingerprint:
        return False
    started = parse(progress.get("started"))
    return started is not None and started > now - timedelta(hours=hours)


def carried_for(members):
    """How old a checkpoint may be and still be carried on, in hours.

    A recheck interval where one sync can ask everybody. Where none can, the next
    daily import always found the checkpoint a day old and began again, so the
    issue was never published at all; those are carried until they expire. The
    check is dated by its first answer either way, so nothing is believed longer.
    """
    return RECHECK_HOURS if members <= MAX_CHECKS else EXPIRES_HOURS


def parse(value):
    from django.utils.dateparse import parse_datetime

    return parse_datetime(value) if isinstance(value, str) else None


def interleaved(*queues):
    """One from each queue in turn: none can starve another."""
    pending = [iter(queue) for queue in queues]
    while pending:
        for queue in list(pending):
            try:
                yield next(queue)
            except StopIteration:
                pending.remove(queue)


def queue(app, namespace, now, limit):
    """Issues to check, in order: part-way checks first (they hold answers that
    go stale), then never-checked, oldest-checked and set-aside taken in turns.

    Never-checked first used to be the whole rule, so a board with more new
    issues a day than the budget never re-checked an old one: each expired and
    stayed closed. Taking turns gives the oldest checks their share, and an
    issue that failed last time its own, without holding up the rest.
    """
    from .models import KnowledgeEntry

    mine = KnowledgeEntry.objects.filter(
        application=app, active=True, source__startswith=namespace
    ).only("pk", "source", "access_principals", "access_checked_at", "access_progress")
    stale = now - timedelta(hours=RECHECK_HOURS)
    begun = mine.filter(access_progress__isnull=False)
    partway = begun.exclude(access_progress__has_key="failed").order_by("created_at", "pk")[:limit]
    failed = begun.filter(access_progress__has_key="failed").order_by(
        KeyTextTransform("failed", "access_progress"), "pk"
    )[:limit]
    never = (
        mine.filter(access_progress__isnull=True, access_checked_at__isnull=True)
        .order_by("created_at", "pk")[:limit]
    )
    oldest = (
        mine.filter(access_progress__isnull=True, access_checked_at__lte=stale)
        .order_by("access_checked_at", "created_at", "pk")[:limit]
    )
    seen = set()
    for entry in list(partway) + list(interleaved(list(never), list(oldest), list(failed))):
        if entry.pk not in seen:
            seen.add(entry.pk)
            yield entry


def ask(refresh, config, headers, key, account):
    """One "can this account browse this issue", asked again once if the call failed.

    Each call is charged before it is made. A retry the budget cannot pay for
    stops the run with the question unanswered: it is the next sync's first.
    """
    for attempt in range(RETRIES + 1):
        refresh.charge()
        if attempt:
            refresh.retries += 1
        try:
            return jira_can_browse(config, headers, key, account)
        except ValidationError as failure:
            status = getattr(failure, "http_status", None)
            if status in RATE_LIMITED:
                raise Stopped("rate_limited") from None
            if attempt == RETRIES or status in ABOUT_THE_ISSUE | ABOUT_THE_CREDENTIAL:
                raise


def checkpoint(entry_pk, progress):
    """Keep a check part-way. Never read as who may open the record."""
    from .models import KnowledgeEntry

    KnowledgeEntry.objects.filter(pk=entry_pk).update(access_progress=progress)


def revoke(entry_pk, user_id):
    """Take one member off a published list now: a "no" never waits for the rest."""
    from .models import KnowledgeEntry

    row = KnowledgeEntry.objects.filter(pk=entry_pk).values_list("access_principals", flat=True)
    current = row.first()
    if current and user_id in current:
        KnowledgeEntry.objects.filter(pk=entry_pk).update(
            access_principals=[uid for uid in current if uid != user_id]
        )


def publish(entry_pk, allowed, started):
    """Publish a finished check - unless a check that started later already did.

    The check is dated when it *started*: its oldest answer. So a check that
    took two syncs is believed for `EXPIRES_HOURS` from its first answer, never
    longer, and a slow worker finishing late cannot write older answers over
    newer ones (and so cannot give back access a newer check took away).
    """
    from .models import KnowledgeEntry

    return KnowledgeEntry.objects.filter(pk=entry_pk).filter(
        Q(access_checked_at__isnull=True) | Q(access_checked_at__lt=started)
    ).update(access_principals=sorted(allowed), access_checked_at=started, access_progress=None)


def matched_accounts(refresh, app, config, headers):
    """({user id: account}, [usernames with none]): who is asked about, by email.

    An account found in the last day, or set by hand, is not looked up again, and
    each is kept as it is found - so a run paused here loses nothing.
    """
    from .models import ApplicationGrant, ExternalIdentity

    members = [
        grant.user
        for grant in ApplicationGrant.objects.filter(application=app, user__is_active=True)
        .select_related("user")
        .order_by("user_id")
    ]
    known = {
        identity.user_id: identity.account
        for identity in ExternalIdentity.objects.filter(
            system="jira",
            site=config["base_url"],
            user__in=ApplicationGrant.objects.filter(application=app).values("user"),
        ).filter(Q(method="manual") | Q(resolved_at__gt=_stale()))
    }
    accounts, unmatched = {}, []
    for member in members:
        account = known.get(member.pk)
        if account is None:
            refresh.lookups += 1
            try:
                account = jira_account(member, config, headers)
            except ValidationError as failure:
                if getattr(failure, "http_status", None) in RATE_LIMITED:
                    raise Stopped("rate_limited") from None
                raise
        if account:
            accounts[str(member.pk)] = account
        else:
            unmatched.append(member.username)
    return accounts, unmatched


def check_issue(refresh, entry, key, accounts, config, headers, progress):
    """Ask about everyone not yet answered for, then publish. Raises to stop."""
    answers = progress["answers"]
    unsaved = 0
    for user_id in [uid for uid in accounts if uid not in answers]:
        answers[user_id] = bool(ask(refresh, config, headers, key, accounts[user_id]))
        refresh.answered += 1
        unsaved += 1
        if not answers[user_id]:
            refresh.write(revoke, entry.pk, user_id)
        if unsaved >= CHECKPOINT_EVERY:
            refresh.write(checkpoint, entry.pk, progress)
            unsaved = 0
    allowed = [uid for uid, yes in answers.items() if yes]
    if refresh.write(publish, entry.pk, allowed, parse(progress["started"])):
        refresh.checked += 1
    else:
        refresh.write(checkpoint, entry.pk, None)


def sync_jira(connector, app, secret, now=None):
    """Check who may open this connector's issues, at most `MAX_CHECKS` calls.

    Returns {checked, asked, answered, partial, failed, lookups, retries,
    unmatched, stopped}. Network calls happen here, outside any transaction.

    **Bounded.** No sync makes more than `MAX_CHECKS` issue calls, whatever the
    membership and however many fail: it used to finish one whole issue
    regardless, and then to count a retried question once. An issue the budget
    cuts short keeps its answers in `access_progress` and the next sync carries
    on from there.

    **Partial answers are never published as a list** - who may open a record
    is written only when every member has been asked - **except a "no"**, which
    takes that member off the published list at once.
    """
    from .connector_kinds import jira_headers, jira_namespace

    now = now or timezone.now()
    config = connector.config
    headers = jira_headers(config, secret)
    token = claim(connector)
    if token is None:
        return {**Refresh(connector, "").figures(), "unmatched": [], "stopped": "busy"}
    refresh = Refresh(connector, token)
    run = {"started": now.isoformat(), "members": 0}
    unmatched, stopped, error = [], "", None
    try:
        try:
            accounts, unmatched = matched_accounts(refresh, app, config, headers)
            run["members"] = len(accounts)
            stopped, error = _check_all(
                refresh, queue(app, jira_namespace(config), now, MAX_CHECKS),
                accounts, config, headers, now,
            )
        except Stopped as reason:
            stopped = str(reason)
        except ValidationError as failure:
            stopped, error = "error", failure
        # Nothing at all was answered: a source that is down, not a bad issue.
        if error is not None and not refresh.answered:
            stopped = "error"
        run.update(refresh.figures(), stopped=stopped)
        if not stopped and not refresh.failed:
            run["completed"] = timezone.now().isoformat()
        release(connector, token, run)
    finally:
        release(connector, token)
    if stopped == "error":
        raise error
    return {**refresh.figures(), "unmatched": unmatched, "stopped": stopped}


def _check_all(refresh, entries, accounts, config, headers, now):
    """Work down the queue. (why it stopped or "", last failure not one issue's own)."""
    fingerprint = membership(accounts)
    hours = carried_for(len(accounts))
    in_a_row, error = 0, None
    for entry in entries:
        key = issue_key(entry.source)
        if not key:
            continue
        progress = entry.access_progress
        if not resumable(progress, fingerprint, now, hours):
            progress = {"members": fingerprint, "started": now.isoformat(), "answers": {}}
        progress.pop("failed", None)
        try:
            check_issue(refresh, entry, key, accounts, config, headers, progress)
            in_a_row = 0
        except Stopped as reason:
            if str(reason) != "superseded" and progress["answers"]:
                refresh.write(checkpoint, entry.pk, progress)
                refresh.partial += 1
            return str(reason), error
        except ValidationError as failure:
            refresh.failed += 1
            progress["failed"] = clock().isoformat()
            refresh.write(checkpoint, entry.pk, progress)
            status = getattr(failure, "http_status", None)
            if status not in ABOUT_THE_ISSUE:
                error = failure
                in_a_row += 1
            if status in ABOUT_THE_CREDENTIAL or in_a_row >= MAX_FAILURES:
                return "error", error
    return "", error


def backlog(connector, app, now=None):
    """How far behind this connector's permission checks are: counts and ages only.

    `due` will be asked at the next sync; `hidden` is closed to everyone now -
    never checked, or checked longer ago than `EXPIRES_HOURS`; `overdue` is the
    part of it that has waited past that too, which is what Attention reports
    (a record imported a minute ago is closed, correctly, until its first check).
    `unmatched` counts members with no Jira account found; `failed` issues Jira
    could not answer for. `imports_needed` is how many imports what is due takes at
    `MAX_CHECKS` a time, and `cannot_keep_up` says the whole board takes longer
    than a check is believed, on this schedule: part of it will always be closed.
    None for a connector that does not enforce.
    """
    from .connector_kinds import KINDS
    from .models import ApplicationGrant, ExternalIdentity, KnowledgeEntry

    if not connector.enforce_permissions or connector.kind not in SUPPORTED:
        return None
    now = now or timezone.now()
    limit = now - timedelta(hours=EXPIRES_HOURS)
    recheck = now - timedelta(hours=RECHECK_HOURS)
    never = Q(access_checked_at__isnull=True)
    figures = KnowledgeEntry.objects.filter(
        application=app,
        active=True,
        source__startswith=KINDS[connector.kind].namespace(connector.config),
        access_principals__isnull=False,
    ).aggregate(
        records=Count("id"),
        due=Count("id", filter=never | Q(access_checked_at__lte=recheck)),
        hidden=Count("id", filter=never | Q(access_checked_at__lte=limit)),
        overdue=Count(
            "id", filter=(never & Q(created_at__lte=limit)) | Q(access_checked_at__lte=limit)
        ),
        oldest=Min("access_checked_at"),
        begun=Count("id", filter=Q(access_progress__isnull=False)),
        failed=Count("id", filter=Q(access_progress__has_key="failed")),
        # The longest any record has waited for its next check: the oldest
        # check still due, else the oldest never-checked import.
        waiting_since=Min(
            "created_at", filter=never
        ),
    )
    figures["partial"] = figures.pop("begun") - figures["failed"]
    due_since = [
        when for when in (figures["oldest"] if figures["due"] else None, figures["waiting_since"])
        if when is not None
    ]
    figures["oldest_pending"] = min(due_since) if due_since else None
    figures["oldest_pending_hours"] = (
        round((now - figures["oldest_pending"]).total_seconds() / 3600, 1)
        if figures["oldest_pending"] else 0
    )
    run = connector.permission_run or {}
    figures["last_run"] = parse(run.get("started"))
    figures["last_completed"] = parse(run.get("completed"))
    figures["stopped"] = run.get("stopped", "")
    members = run.get("members") or 0
    figures["imports_needed"] = math.ceil(figures["due"] * members / MAX_CHECKS)
    cycle = math.ceil(figures["records"] * members / MAX_CHECKS) * connector.sync_interval_minutes
    figures["cannot_keep_up"] = cycle > EXPIRES_HOURS * 60
    figures["unmatched"] = ExternalIdentity.objects.filter(
        system="jira",
        site=connector.config.get("base_url", ""),
        account="",
        user__in=ApplicationGrant.objects.filter(
            application=app, user__is_active=True
        ).values("user"),
    ).count()
    return figures


def enforce(connector, app, enabled):
    """Turn enforcement on or off for a connector's existing records.

    On, every record it imported becomes invisible to AI until checked - not
    visible until someone notices. Off, its records go back to "not checked".
    """
    from .connector_kinds import KINDS
    from .models import KnowledgeEntry

    try:
        namespace = KINDS[connector.kind].namespace(connector.config)
    except KeyError:
        return
    records = KnowledgeEntry.objects.filter(application=app, source__startswith=namespace)
    if enabled:
        records.filter(access_principals__isnull=True).update(
            access_principals=[], access_checked_at=None, access_progress=None
        )
    else:
        records.update(access_principals=None, access_checked_at=None, access_progress=None)


def check_after_sync(connector, app, secret):
    """The permission step of an import, recorded on the connector, never raising."""
    from .models import Connector

    if not connector.enforce_permissions or connector.kind not in SUPPORTED:
        return None
    try:
        result = sync_jira(connector, app, secret)
    except ValidationError as failure:
        message = "Permission check failed: " + " ".join(failure.messages)
        Connector.objects.filter(pk=connector.pk).update(last_error=message[:500])
        logger.warning("permission_sync_failed", extra={"event": "permission_sync_failed"})
        return None
    notes = []
    if result["stopped"] == "rate_limited":
        notes.append(
            "Permission check paused: Jira asked this platform to slow down. "
            "It carries on from where it stopped at the next import; records "
            "not yet checked stay closed."
        )
    if result["failed"]:
        count = result["failed"]
        notes.append(
            f"{count} issue{'' if count == 1 else 's'} could not be checked: Jira could "
            "not say who may open them, which is how it answers for a deleted issue. "
            "They are tried again at each import and stay closed once their last check "
            "expires."
        )
    if result["unmatched"]:
        notes.append(
            "No Jira account found for "
            + ", ".join(result["unmatched"][:5])
            + ("..." if len(result["unmatched"]) > 5 else "")
            + ": they are not shown these issues in answers."
        )
    if notes:
        Connector.objects.filter(pk=connector.pk).update(last_error=" ".join(notes)[:500])
    return result
