"""How fast a Jira answers permission questions, and whether a board keeps up (B10).

A permission refresh asks the source one question a member an issue
(`permissions.sync_jira`), at most `MAX_CHECKS` an import, and a check is
believed for `EXPIRES_HOURS`. Whether a real board can be kept fresh depends on
two things only its tenant can say: how long one question takes, and how many it
answers before it says to slow down. This asks a bounded sample of the same
questions, writes nothing, and says what they mean for a board of any size.

    manage.py permission_rate <connector id> --as <owner> [--calls 200]
    manage.py permission_rate --project --records 5000 --members 60 --ms 120

The first sends at most `--calls` read-only requests with the connector's own
credential, as an import does, and stops at the first "slow down". The second
sends nothing: it is the same arithmetic over figures you already have.
"""

import itertools
import math
import time

from django.core.exceptions import ValidationError

from .load_clients import percentile

#: The most questions one measurement sends, whatever was asked for.
MAX_CALLS = 2000


def project(records, members, ms, every_minutes=60):
    """What a board of this size needs, at `ms` a question and an import every so often."""
    from .permissions import EXPIRES_HOURS, MAX_CHECKS, RECHECK_HOURS

    questions = records * members
    imports = math.ceil(questions / MAX_CHECKS)
    # An import ends before the next starts, so a long one sets the pace.
    each = max(every_minutes, min(questions, MAX_CHECKS) * ms / 60000)
    hours = round(imports * each / 60, 1)
    return {
        "records": records,
        "members": members,
        "questions": questions,
        "ms_a_question": ms,
        "imports": imports,
        "hours_for_every_record": hours,
        "checked_again_within": RECHECK_HOURS,
        "closed_after": EXPIRES_HOURS,
        "keeps_up": hours <= EXPIRES_HOURS,
        "within_recheck": hours <= RECHECK_HOURS,
    }


def measure(connector, app, secret, calls=200, clock=time.perf_counter):
    """Ask up to `calls` of the board's own questions. Counts and times only."""
    from .connector_kinds import jira_headers, jira_namespace
    from .models import ExternalIdentity, KnowledgeEntry
    from .permissions import RATE_LIMITED, issue_key, jira_can_browse

    config = connector.config
    headers = jira_headers(config, secret)
    keys = [
        key
        for source in KnowledgeEntry.objects.filter(
            application=app, active=True, source__startswith=jira_namespace(config)
        ).order_by("pk").values_list("source", flat=True)
        if (key := issue_key(source))
    ]
    accounts = list(
        ExternalIdentity.objects.filter(system="jira", site=config["base_url"])
        .exclude(account="")
        .filter(user__applicationgrant__application=app)
        .order_by("pk")
        .values_list("account", flat=True)
        .distinct()
    )
    if not keys or not accounts:
        raise ValidationError(
            "Nothing to ask: this needs imported issues and at least one member matched to a "
            "Jira account. Import once with Enforce source permissions on."
        )
    took, limited_at, failed = [], None, 0
    questions = itertools.islice(itertools.product(keys, accounts), min(calls, MAX_CALLS))
    began = clock()
    for number, (key, account) in enumerate(questions, 1):
        started = clock()
        try:
            jira_can_browse(config, headers, key, account)
        except ValidationError as failure:
            if getattr(failure, "http_status", None) in RATE_LIMITED:
                limited_at = number
                break
            failed += 1
            continue
        took.append((clock() - started) * 1000)
    seconds = clock() - began
    asked = len(took) + failed + (1 if limited_at else 0)
    return {
        "asked": asked,
        "answered": len(took),
        "failed": failed,
        "slowed_down_at": limited_at,
        "seconds": round(seconds, 2),
        "a_second": round(len(took) / seconds, 1) if seconds and took else None,
        "p50_ms": percentile(took, 50),
        "p95_ms": percentile(took, 95),
        "board": (
            project(len(keys), len(accounts), percentile(took, 50),
                    connector.sync_interval_minutes or 60)
            if took else None
        ),
        "scheduled": bool(connector.sync_interval_minutes),
    }
