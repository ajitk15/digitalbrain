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
(ServiceOps' page-level evidence, the benchmark's automatic run) sees only
records with no list at all. A member is allowed only if their account could
be found and the system said yes; a lookup that fails, a hidden email address,
a check past the per-sync cap - each leaves them out, never in.

**And on every screen a member reads** (`KnowledgeEntryQuerySet.visible_to`,
`documentation/engineering/source-permissions-matrix.md`): Tickets, Documents
and Automations list only what the person may open, a source's page and its
rules mark answer 404 as for a missing one, the graph's canvas, Map, export,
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
checkpoint; any other failure is retried once. A finished check is published
only if no later-started check already was, and is dated by when it started.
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
from datetime import timedelta
from urllib.parse import urlencode

from django.core.exceptions import ValidationError
from django.db.models import Count, Min, Q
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
RECHECK_HOURS = 24
#: How long a check is believed when no sync has checked it again: three missed
#: days. Past it the record is closed to everyone, owners included - the
#: platform no longer knows who may open it.
EXPIRES_HOURS = 3 * RECHECK_HOURS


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
    """A refresh stopped by the source system: rate limited or unreachable."""


#: HTTP answers that mean "slow down", not "no": the batch stops and resumes.
RATE_LIMITED = {429, 503}
#: Transient failures retried once before the batch stops (a lookup that
#: failed twice is a source outage, not a "no").
RETRIES = 1


def membership(accounts):
    """A fingerprint of who is being asked: matched members and their accounts.

    A checkpoint made for another membership is thrown away - a member removed
    since must not be published from answers given while they belonged.
    """
    import hashlib

    text = ";".join(f"{uid}={account}" for uid, account in sorted(accounts.items()))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def resumable(progress, fingerprint, now):
    """Whether a checkpoint may be carried on: same members, not older than a
    recheck interval (older answers are stale approvals and are asked again)."""
    if not isinstance(progress, dict) or progress.get("members") != fingerprint:
        return False
    started = parse(progress.get("started"))
    return started is not None and started > now - timedelta(hours=RECHECK_HOURS)


def parse(value):
    from django.utils.dateparse import parse_datetime

    return parse_datetime(value) if isinstance(value, str) else None


def interleaved(first, second):
    """first[0], second[0], first[1], ...: neither queue can starve the other."""
    first, second = iter(first), iter(second)
    pending = [first, second]
    while pending:
        for queue in list(pending):
            try:
                yield next(queue)
            except StopIteration:
                pending.remove(queue)


def queue(app, namespace, now, limit):
    """Issues to check, in order: part-way checks first (they hold answers that
    go stale), then never-checked and oldest-checked taken in turns.

    Never-checked first used to be the whole rule, so a board with more new
    issues a day than the budget never re-checked an old one: each expired and
    stayed closed. Taking turns gives the oldest checks at least half.
    """
    from .models import KnowledgeEntry

    mine = KnowledgeEntry.objects.filter(
        application=app, active=True, source__startswith=namespace
    ).only("pk", "source", "access_principals", "access_checked_at", "access_progress")
    stale = now - timedelta(hours=RECHECK_HOURS)
    partway = mine.filter(access_progress__isnull=False).order_by("created_at", "pk")[:limit]
    never = (
        mine.filter(access_progress__isnull=True, access_checked_at__isnull=True)
        .order_by("created_at", "pk")[:limit]
    )
    oldest = (
        mine.filter(access_progress__isnull=True, access_checked_at__lte=stale)
        .order_by("access_checked_at", "created_at", "pk")[:limit]
    )
    seen = set()
    for entry in list(partway) + list(interleaved(list(never), list(oldest))):
        if entry.pk not in seen:
            seen.add(entry.pk)
            yield entry


def ask(config, headers, key, account, tally):
    """One "can this account browse this issue", retried once if it fails."""
    for attempt in range(RETRIES + 1):
        try:
            return jira_can_browse(config, headers, key, account)
        except ValidationError as failure:
            status = getattr(failure, "http_status", None)
            if status in RATE_LIMITED:
                tally["rate_limited"] = True
                raise Stopped(failure) from None
            if attempt == RETRIES:
                raise
            tally["retries"] += 1
    return False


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


def sync_jira(connector, app, secret, now=None):
    """Check who may open this connector's issues, at most `MAX_CHECKS` questions.

    Returns {checked, asked, partial, lookups, retries, unmatched, stopped}.
    Network calls happen here, outside any transaction.

    **Bounded.** No sync asks more than `MAX_CHECKS` issue questions, whatever
    the membership: it used to finish one whole issue regardless, so 2,001
    matched members meant 2,001 questions. An issue the budget cuts short keeps
    its answers in `access_progress` and the next sync carries on from there.

    **Partial answers are never published as a list** - who may open a record
    is written only when every member has been asked - **except a "no"**, which
    takes that member off the published list at once.
    """
    from .connector_kinds import jira_headers, jira_namespace
    from .models import ApplicationGrant, Connector, KnowledgeEntry

    now = now or timezone.now()
    config = connector.config
    headers = jira_headers(config, secret)
    namespace = jira_namespace(config)
    members = [
        grant.user
        for grant in ApplicationGrant.objects.filter(application=app, user__is_active=True)
        .select_related("user")
        .order_by("user_id")
    ]
    tally = {"asked": 0, "lookups": 0, "retries": 0, "rate_limited": False}
    accounts, unmatched = {}, []
    for member in members:
        tally["lookups"] += 1
        account = jira_account(member, config, headers)
        if account:
            accounts[str(member.pk)] = account
        else:
            unmatched.append(member.username)
    fingerprint = membership(accounts)
    checked = partial = 0
    stopped = ""
    run = {"started": now.isoformat(), "members": len(accounts)}
    for entry in queue(app, namespace, now, MAX_CHECKS):
        key = issue_key(entry.source)
        if not key:
            continue
        progress = entry.access_progress
        if not resumable(progress, fingerprint, now):
            progress = {"members": fingerprint, "started": now.isoformat(), "answers": {}}
        answers = progress["answers"]
        remaining = [uid for uid in accounts if uid not in answers]
        try:
            for user_id in remaining:
                if tally["asked"] >= MAX_CHECKS:
                    raise Stopped("budget")
                tally["asked"] += 1
                answers[user_id] = bool(ask(config, headers, key, accounts[user_id], tally))
                if not answers[user_id]:
                    revoke(entry.pk, user_id)
        except (Stopped, ValidationError) as reason:
            if answers:
                KnowledgeEntry.objects.filter(pk=entry.pk).update(access_progress=progress)
                partial += 1
            if isinstance(reason, ValidationError):
                stopped = "error"
            else:
                stopped = "rate_limited" if tally["rate_limited"] else "budget"
            if isinstance(reason, ValidationError):
                Connector.objects.filter(pk=connector.pk).update(
                    permission_run={**run, **_figures(tally, checked, partial), "stopped": stopped}
                )
                raise
            break
        allowed = [uid for uid, yes in answers.items() if yes]
        if publish(entry.pk, allowed, parse(progress["started"])):
            checked += 1
        else:
            KnowledgeEntry.objects.filter(pk=entry.pk).update(access_progress=None)
    figures = _figures(tally, checked, partial)
    run.update(figures, stopped=stopped)
    if not stopped:
        run["completed"] = timezone.now().isoformat()
    else:
        previous = connector.permission_run or {}
        if previous.get("completed"):
            run["completed"] = previous["completed"]
    Connector.objects.filter(pk=connector.pk).update(permission_run=run)
    return {**figures, "unmatched": unmatched, "stopped": stopped}


def _figures(tally, checked, partial):
    return {
        "checked": checked,
        "asked": tally["asked"],
        "partial": partial,
        "lookups": tally["lookups"],
        "retries": tally["retries"],
        "rate_limited": tally["rate_limited"],
    }


def backlog(connector, app, now=None):
    """How far behind this connector's permission checks are: counts and ages only.

    `due` will be asked at the next sync; `hidden` is closed to everyone now -
    never checked, or checked longer ago than `EXPIRES_HOURS`; `overdue` is the
    part of it that has waited past that too, which is what Attention reports
    (a record imported a minute ago is closed, correctly, until its first check).
    `unmatched` counts members with no Jira account found. None for a connector
    that does not enforce.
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
        partial=Count("id", filter=Q(access_progress__isnull=False)),
        # The longest any record has waited for its next check: the oldest
        # check still due, else the oldest never-checked import.
        waiting_since=Min(
            "created_at", filter=never
        ),
    )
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
            access_principals=[], access_checked_at=None
        )
    else:
        records.update(access_principals=None, access_checked_at=None)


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
    if result.get("stopped") == "rate_limited":
        Connector.objects.filter(pk=connector.pk).update(
            last_error=(
                "Permission check paused: Jira asked this platform to slow down. "
                "It carries on from where it stopped at the next import; records "
                "not yet checked stay closed."
            )
        )
    if result["unmatched"]:
        Connector.objects.filter(pk=connector.pk).update(
            last_error=(
                "No Jira account found for "
                + ", ".join(result["unmatched"][:5])
                + ("..." if len(result["unmatched"]) > 5 else "")
                + ": they are not shown these issues in answers."
            )[:500]
        )
    return result
