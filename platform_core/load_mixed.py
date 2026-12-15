"""Everything at once: searches, pages, answers, imports, permission checks, AI queues.

`manage.py load_mixed` (tracker G2, G3) runs the real application the way a pilot
would use it, in a throwaway database, and holds it to the objectives a profile
names. `load_streams` measures how many answers a process can carry; this
measures what people wait when other people's work is going on:

- **people**, from a process of their own (`load_mixed_clients`), on a timetable:
  opening an application, searching, the incident queue, an incident, asking a
  question and following its answer;
- **the platform's own work**, in this process as in an all-in-one deployment:
  sources imported, the graph lane rebuilding after each, a Jira's permissions
  refreshed, and paid calls queueing for the gateway's slots.

Only two things are stood in for: the model, by a worker that writes words at a
provider's pace, and Jira, by an answer that takes as long as one. Nothing is
paid for and nothing leaves the machine.

**A profile says what peak is** (`revalidation/pilot-profile.json`): events a
minute over the whole deployment, and what people should wait. Each phase runs
it at a multiple: the peak, twice it, a short burst, and a *noisy* phase where
one application does ten times its share and only the **others** are judged.
Until somebody who knows the pilot fills in `agreed_by`, the figures are an
assumption and the report says so: a pass then shows the harness and the code,
not that a pilot will be well served. The machine it runs on is part of the
result; run it where the pilot will run.
"""

import json
import logging
import subprocess
import sys
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from .load_clients import ANSWER_SECONDS, percentile
from .load_streams import ROOT, fake_worker, quiet, redis, running, throwaway_database

PROFILE = ROOT / "revalidation" / "pilot-profile.json"
#: What people do, and what the platform does, in a profile's `per_minute`.
PEOPLE = ("home", "search", "incidents", "incident", "chat")
WORK = ("import", "permission_refresh", "ai_call")
#: How much more than its share the noisy application asks for.
NOISY = 10

logger = logging.getLogger(__name__)


def load_profile(path=PROFILE):
    """The profile, or ValueError saying what is wrong with it."""
    profile = json.loads(Path(path).read_text(encoding="utf-8"))
    rates, limits = profile.get("per_minute", {}), profile.get("objectives", {})
    if set(rates) != {*PEOPLE, *WORK}:
        raise ValueError(f"per_minute names exactly: {', '.join([*PEOPLE, *WORK])}.")
    if not all(isinstance(rate, int | float) and rate > 0 for rate in rates.values()):
        raise ValueError("Every per_minute rate is a number over 0.")
    if not set(PEOPLE) <= set(limits) or not {"failures_percent", "graph_wait_seconds"} <= set(
        limits
    ):
        raise ValueError(
            "objectives gives p95 milliseconds for each of "
            f"{', '.join(PEOPLE)}, failures_percent and graph_wait_seconds."
        )
    if not isinstance(profile.get("applications"), int) or profile["applications"] < 2:
        raise ValueError("applications is at least 2: one of them is the noisy one.")
    if not profile.get("phases"):
        raise ValueError("phases lists at least one.")
    for phase in profile["phases"]:
        if not (phase.get("name") and phase.get("seconds", 0) > 0 and phase.get("times", 0) > 0):
            raise ValueError("A phase has a name, seconds and times (the multiple of peak).")
    return profile


# ── the deployment ────────────────────────────────────────────────────────────


def workspace(profile):
    """The profile's applications, each with sources, incidents, a published graph and a board."""
    from django.conf import settings
    from django.db import transaction
    from django.test import Client
    from django.urls import reverse
    from django.utils import timezone

    from . import graph_store
    from .graphs import build_graph, sources_for
    from .models import (
        AIConfiguration,
        Application,
        ApplicationGrant,
        Connector,
        ExternalIdentity,
        GraphRevision,
        KnowledgeEntry,
        Organization,
        OrganizationMember,
        Portfolio,
        Product,
        User,
    )
    from .workbench import add_knowledge

    size = profile.get("size", {})
    org = Organization.objects.create(name="Load")
    product = Product.objects.create(
        name="Load", portfolio=Portfolio.objects.create(name="Load", organization=org)
    )
    people = []
    for number in range(profile["applications"]):
        app = Application.objects.create(name=f"Load {number}", slug=f"load-{number}",
                                         product=product)
        site = f"https://load-{number}.atlassian.net"
        owner = None
        for member in range(size.get("members", 8)):
            user = User.objects.create_user(f"load-{number}-{member}")
            OrganizationMember.objects.create(organization=org, user=user)
            ApplicationGrant.objects.create(
                application=app, user=user, role="viewer" if owner else "owner"
            )
            ExternalIdentity.objects.create(
                user=user, system="jira", site=site, account=f"a{member}", method="manual",
                resolved_at=timezone.now(),
            )
            owner = owner or user
        for purpose in ("chat", "graph_retrieval"):
            AIConfiguration.objects.update_or_create(
                application=app, purpose=purpose,
                defaults={"provider": "claude", "model": "load-model", "enabled": True,
                          "input_rate": 3, "output_rate": 15},
            )
        for item in range(size.get("sources", 40)):
            add_knowledge(owner, app.pk, f"Runbook {item} for service {item % 7}", text(item))
        for item in range(size.get("incidents", 60)):
            add_knowledge(
                owner, app.pk, f"Queue {item} timed out",
                f"Queue {item} timed out\n\nType: Incident\nNumber: INC{number:02}{item:05}\n"
                f"Priority: 3\nState: New\nService: service-{item % 7}\nCI: api-{item % 5}\n"
                f"Opened: 2026-01-{1 + item % 28:02}T00:00:00Z\n\n{text(item)}",
                source=f"https://load.service-now.com/nav_to.do?uri=incident.do%3Fsys_id%3D{item}",
            )
        for item in range(size.get("issues", 40)):
            add_knowledge(owner, app.pk, f"LOAD-{item} Issue {item}", text(item),
                          source=f"{site}/browse/LOAD-{item}")
        board = Connector.objects.create(
            application=app, kind="jira", name="Board", created_by=owner,
            enforce_permissions=True,
            config={"base_url": site, "auth": "cloud", "account_email": "load@load.example",
                    "jql": "project = LOAD"},
        )
        entries = list(sources_for(app.pk))
        data, quality = build_graph(entries, len(entries))
        with transaction.atomic():
            graph_store.record(GraphRevision.objects.create(
                application=app, number=1, fingerprint="load", data=data, quality=quality,
                published_at=timezone.now(), published_by=owner,
            ))
        client = Client()
        client.force_login(owner, backend="django.contrib.auth.backends.ModelBackend")
        session = client.cookies[settings.SESSION_COOKIE_NAME].value
        opened = list(KnowledgeEntry.objects.filter(
            application=app, title__startswith="Queue"
        ).values_list("pk", flat=True)[:12])
        words = ("retention", "timeout", "runbook", "queue", "rotation", "consent")
        people.append({
            "tenant": number,
            "cookie": f"{settings.SESSION_COOKIE_NAME}={session}",
            # Any value of the right shape: the cookie and the header must agree.
            "csrf": "a" * 32,
            "home": [reverse("application", args=[app.pk])],
            "search": [f"{reverse('portfolio-search')}?q={word}+service+{n}"
                       for n, word in enumerate(words)],
            "incidents": [f"{reverse('serviceops', args=[app.pk])}?q={word}"
                          for word in ("", "queue", "timed", "service-3")],
            "incident": [f"{reverse('serviceops', args=[app.pk])}?incident={entry}"
                         for entry in opened],
            "chat": reverse("chat", args=[app.pk]),
            "_app": app, "_owner": owner, "_board": board,
        })
    return people


def text(item):
    return (
        f"Service {item % 7} keeps its audit events for {item % 9 + 1} years. "
        f"When queue {item} times out, restart api-{item % 5} and check BR-{item % 12:02}. "
        "Consent is checked before an export leaves; tokens rotate every ninety days. " * 6
    )


# ── the platform's own work ───────────────────────────────────────────────────


class Work:
    """Imports, permission refreshes and paid calls on their own timetables."""

    def __init__(self, people, rates, seconds):
        self.people, self.rates, self.seconds = people, rates, seconds
        self.done = {kind: 0 for kind in WORK}
        self.failed = {kind: 0 for kind in WORK}
        self.waits = []
        self.failures = []
        self.threads = []
        self.stop = threading.Event()
        self.lock = threading.Lock()

    def __enter__(self):
        for kind in WORK:
            thread = threading.Thread(target=self.timetable, args=(kind,), daemon=True,
                                      name=f"load-{kind}")
            thread.start()
            self.threads.append(thread)
        return self

    def __exit__(self, *exc):
        self.stop.set()
        for thread in list(self.threads):
            thread.join(60)

    def timetable(self, kind):
        every, number, began = 60 / self.rates[kind], 0, time.monotonic()
        while not self.stop.wait(max(0, began + number * every - time.monotonic())):
            if time.monotonic() - began >= self.seconds:
                return
            thread = threading.Thread(
                target=self.one, args=(kind, self.people[number % len(self.people)], number),
                daemon=True, name=f"load-{kind}-{number}",
            )
            with self.lock:
                self.threads.append(thread)
            thread.start()
            number += 1

    def one(self, kind, person, number):
        from django.db import close_old_connections, connections

        close_old_connections()
        try:
            getattr(self, kind if kind != "import" else "bring_in")(person, number)
            outcome = self.done
        except Exception as failure:
            outcome = self.failed
            with self.lock:
                if len(self.failures) < 5:
                    self.failures.append(f"{kind}: {type(failure).__name__}")
        finally:
            connections.close_all()
        with self.lock:
            outcome[kind] += 1

    def bring_in(self, person, number):
        from .workbench import add_knowledge

        add_knowledge(person["_owner"], person["_app"].pk,
                      f"Imported {time.monotonic_ns()}", text(number))

    def permission_refresh(self, person, number):
        from . import permissions
        from .models import KnowledgeEntry

        # Every record due again, as a day later.
        KnowledgeEntry.objects.filter(
            application=person["_app"], source__contains="/browse/"
        ).update(access_checked_at=None)
        permissions.sync_jira(person["_board"], person["_app"], "load")

    def ai_call(self, person, number):
        from . import gateway
        from .models import AIConfiguration

        config = AIConfiguration.objects.get(application=person["_app"], purpose="chat")
        began = time.monotonic()
        with gateway.admitted(person["_owner"], person["_app"], config, "chat", 6000, 1024):
            with self.lock:
                self.waits.append(time.monotonic() - began)
            time.sleep(1.5)


def jira(url, headers, *, label):
    """A Jira that takes as long as one, and lets everybody but the last member in."""
    time.sleep(0.03)
    account = url.partition("accountId=")[2].partition("&")[0]
    return [{"accountId": account}] if account != "a7" else []


# ── phases ────────────────────────────────────────────────────────────────────


def timetable(rates, people, times, noisy=False):
    """[kind, tenant, seconds apart, first at]: each application's share of each kind."""
    rows = []
    for k, kind in enumerate(PEOPLE):
        for tenant in range(people):
            rate = rates[kind] * times / people * (NOISY if noisy and tenant == 0 else 1)
            every = 60 / rate
            rows.append([kind, tenant, every, every * ((tenant * len(PEOPLE) + k) % 13) / 13])
    return rows


def judged(found, work, graph_wait, objectives, noisy=False):
    """One phase's figures and whether each objective held. Pure arithmetic."""
    kinds, every = {}, 0
    for kind in PEOPLE:
        rows = [row for row in found["results"] if row[0] == kind and not (noisy and row[1] == 0)]
        times = [row[3] for row in rows if row[3] is not None]
        failed = len(rows) - len(times)
        every += len(rows)
        statuses = {}
        for row in rows:
            if row[2] != 200:
                statuses[str(row[2])] = statuses.get(str(row[2]), 0) + 1
        p95 = percentile(times, 95)
        kinds[kind] = {
            "asked": len(rows), "failed": failed, "statuses": statuses,
            "p50_ms": percentile(times, 50), "p95_ms": p95, "limit_ms": objectives[kind],
            "met": p95 is not None and p95 <= objectives[kind],
        }
    lost = found["not_sent"] + found["unfinished"]
    failures = sum(row["failed"] for row in kinds.values()) + lost
    share = round(100 * failures / max(every + lost, 1), 2)
    checks = {
        "pages_and_answers": all(row["met"] for row in kinds.values()),
        "failures": share <= objectives["failures_percent"],
        "graph_keeps_up": graph_wait <= objectives["graph_wait_seconds"],
        "work_done": not any(work["failed"].values()),
    }
    return {
        "offered": found["offered"], "not_sent": found["not_sent"],
        "unfinished": found["unfinished"], "sent_late_ms": found["sent_late_ms"],
        "kinds": kinds, "failures_percent": share, "work": work,
        "longest_graph_wait_seconds": round(graph_wait, 1),
        "checks": checks, "met": all(checks.values()),
    }


class GraphWait:
    """The longest any graph job waited past its due time while a phase ran."""

    def __init__(self):
        self.longest, self.stop = 0, threading.Event()
        self.thread = threading.Thread(target=self.watch, daemon=True, name="load-graph-wait")

    def watch(self):
        from django.db import connections
        from django.utils import timezone

        from .models import Job

        try:
            while not self.stop.wait(1):
                now = timezone.now()
                oldest = (Job.objects.filter(lane="graph", status="queued", run_after__lte=now)
                          .order_by("run_after").values_list("run_after", flat=True).first())
                if oldest:
                    self.longest = max(self.longest, (now - oldest).total_seconds())
        finally:
            connections.close_all()

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join(10)


def phase(port, people, profile, spec):
    noisy, times, seconds = bool(spec.get("noisy")), spec["times"], spec["seconds"]
    rates = profile["per_minute"]
    sent = {key: value for key, value in (
        ("port", port), ("seconds", seconds),
        ("people", [{k: v for k, v in person.items() if not k.startswith("_")}
                    for person in people]),
        ("timetable", timetable(rates, len(people), times, noisy)),
    )}
    own = {kind: rates[kind] * times for kind in WORK}
    with quiet() as errors, GraphWait() as waited, Work(people, own, seconds) as work:
        done = subprocess.run(
            [sys.executable, "-m", "platform_core.load_mixed_clients"], input=json.dumps(sent),
            capture_output=True, text=True, cwd=ROOT, timeout=seconds + ANSWER_SECONDS * 6,
            check=False,
        )
    if done.returncode:
        raise RuntimeError(f"The load clients failed: {done.stderr.strip()[-500:]}")
    figures = {
        "done": work.done, "failed": work.failed, "first_failures": work.failures,
        "ai_wait_p95_ms": percentile([wait * 1000 for wait in work.waits], 95),
    }
    result = judged(json.loads(done.stdout), figures, waited.longest, profile["objectives"], noisy)
    return {"phase": spec["name"], "times_peak": times, "seconds": seconds, "noisy": noisy,
            **result, "errors_logged": errors.count, "first_errors": errors.first}


def run(profile, redis_at="fake", server="uvicorn", report=print):
    from django.db import connection

    from .document_worker import default_concurrency, lanes_named, start_lanes

    phases = []
    with ExitStack() as stack:
        stack.enter_context(throwaway_database())
        stack.enter_context(redis(redis_at))
        stack.enter_context(patch("platform_core.chat_views.answer_worker",
                                  fake_worker(profile.get("answer_seconds", 6))))
        stack.enter_context(patch("platform_core.connector_kinds.api_json", jira))
        people = workspace(profile)
        stop = threading.Event()
        lanes = start_lanes(lanes_named(["graph"]), stop, default_concurrency())
        try:
            with running(server) as port:
                for spec in profile["phases"]:
                    phases.append(phase(port, people, profile, spec))
                    report(phases[-1])
        finally:
            stop.set()
            for thread in lanes:
                thread.join(60)
        vendor = connection.vendor
    agreed = str(profile.get("agreed_by") or "").strip()
    return {
        "profile": profile["name"], "agreed_by": agreed,
        "assumption": not agreed, "server": server, "database": vendor,
        "redis": "fake" if redis_at == "fake" else "real",
        "phases": phases, "met": all(row["met"] for row in phases),
    }
