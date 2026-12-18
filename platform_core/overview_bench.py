"""A reproducible benchmark of the Overview and an application's home (tracker G1).

The review's dashboard figures came from a probe run once by hand. This builds
the same workspace every time - in a throwaway database, as the scorecard does,
so nothing reads or writes a real one - at each size asked for, and times real
requests through Django's test client for an owner and a viewer:

- each application is either **complete** (a source, a published version, a
  newer draft, a Learned question, a watch past its threshold - what the
  Overview's readers query for) or **incomplete** (setup not finished, nothing
  imported), alternating, so both kinds of attention item are on the page;
- the Overview (`dashboard`) and the first application's home (`application`)
  are each requested `repetitions` times per role after one warm-up request,
  by `concurrency` clients at once;
- every request's wall time and query count are kept; the report gives p50, p95
  and p99 (nearest rank) and the query count's range, which must not grow with
  the number of applications.

Concurrency above one needs PostgreSQL: the throwaway SQLite database is one
shared in-memory file whose tables lock under clients at once, so the command
refuses it there. It measures one process on one machine against the configured database engine
(SQLite unless a `[database]` table names PostgreSQL). It is a regression
benchmark, not a capacity claim: production capacity is tracker G2/G3.
"""

import ctypes
import math
import os
import platform
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor

SIZES = (1, 10, 100, 500)
#: Windows' names for what `full_speed` sets: the process's power throttling, and its
#: execution speed within it.
PROCESS_POWER_THROTTLING, EXECUTION_SPEED = 4, 1
ROLES = ("owner", "viewer")
PAGES = ("dashboard", "application")


def full_speed(ask=True):
    """Ask not to be slowed to save power, and say what that was asked on.

    Windows runs a process with no window at a fraction of its speed on battery,
    or while the screen is off: the same code read 165 and 720 ms an hour apart,
    in processor time too, with nothing else busy and nothing asleep (Run 14).
    It changes this process only, and nothing anywhere but Windows. `ask` False
    leaves it to Windows, as a server is left, and says only what it ran on.
    """
    if os.name != "nt":
        return {"power": None, "throttling": None}
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    # Version, which settings are named, and which of those are on: none.
    state = (ctypes.c_ulong * 3)(1, EXECUTION_SPEED, 0)
    asked = ask and kernel.SetProcessInformation(
        ctypes.c_void_p(kernel.GetCurrentProcess()), PROCESS_POWER_THROTTLING, state,
        ctypes.sizeof(state),
    )
    # SYSTEM_POWER_STATUS: its first byte is 1 on mains, 0 on battery, 255 unknown.
    status = (ctypes.c_ubyte * 12)()
    kernel.GetSystemPowerStatus(status)
    return {"power": {0: "battery", 1: "mains"}.get(status[0]),
            "throttling": "opted out" if asked else "left to Windows"}


def percentile(values, share):
    """Nearest-rank percentile: a value that was actually measured."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def summary(samples):
    times = [s["ms"] for s in samples]
    queries = [s["queries"] for s in samples]
    return {
        "requests": len(samples),
        "p50_ms": round(percentile(times, 0.50), 1),
        "p95_ms": round(percentile(times, 0.95), 1),
        "p99_ms": round(percentile(times, 0.99), 1),
        "mean_ms": round(statistics.fmean(times), 1),
        "queries_min": min(queries),
        "queries_max": max(queries),
        "statuses": sorted({s["status"] for s in samples}),
    }


class Workspace:
    """One organization; an owner and a viewer granted every application."""

    def __init__(self):
        from platform_core.models import (
            Organization,
            OrganizationMember,
            Portfolio,
            Product,
            User,
        )

        self.owner = User.objects.create_user("bench-owner")
        self.viewer = User.objects.create_user("bench-viewer")
        organization = Organization.objects.create(name="Benchmark")
        for user in (self.owner, self.viewer):
            OrganizationMember.objects.create(organization=organization, user=user)
        portfolio = Portfolio.objects.create(name="Portfolio", organization=organization)
        self.product = Product.objects.create(name="Product", portfolio=portfolio)
        self.apps = []

    def grow(self, total):
        from platform_core.models import Application, ApplicationGrant

        while len(self.apps) < total:
            index = len(self.apps)
            app = Application.objects.create(name=f"App {index:03}", product=self.product)
            ApplicationGrant.objects.create(application=app, user=self.owner, role="owner")
            ApplicationGrant.objects.create(application=app, user=self.viewer, role="viewer")
            if index % 2 == 0:
                self.complete(app)
            self.apps.append(app)

    def complete(self, app):
        from django.utils import timezone

        from platform_core.graphs import build_graph, fingerprint, sources_for
        from platform_core.models import (
            Application,
            ContentFilter,
            GraphRevision,
            LearningCandidate,
            ScreenCount,
        )
        from platform_core.workbench import add_knowledge

        add_knowledge(self.owner, app.pk, f"Runbook {app.name}", "Restart the queue.")
        entries = list(sources_for(app.pk))
        data, quality = build_graph(entries, len(entries))
        GraphRevision.objects.create(
            application=app, number=1, fingerprint="old", data=data, quality=quality,
            published_at=timezone.now(),
        )
        GraphRevision.objects.create(
            application=app, number=2, fingerprint=fingerprint(app.pk), data=data,
            quality=quality,
        )
        LearningCandidate.objects.create(
            application=app, kind="gap", title="Unanswered", signal_at=timezone.now()
        )
        ContentFilter.objects.create(
            application=app, name="Falcon", pattern="falcon", points=["question"],
            action="tag", kind="watch", threshold=1,
        )
        ScreenCount.objects.create(
            application=app, day=timezone.localdate(), point="question",
            check_name="watch:Falcon", count=3,
        )
        Application.objects.filter(pk=app.pk).update(setup_completed_at=timezone.now())


def request(user, url):
    from django.db import connection
    from django.test import Client
    from django.test.utils import CaptureQueriesContext

    client = Client()
    client.force_login(user)
    # A fresh log each time: past 9,000 queries Django's log rolls over and
    # CaptureQueriesContext's count reads zero.
    connection.queries_log.clear()
    with CaptureQueriesContext(connection) as captured:
        started = time.perf_counter()
        response = client.get(url)
        elapsed = (time.perf_counter() - started) * 1000
    return {"ms": elapsed, "queries": len(captured), "status": response.status_code}


def measure(workspace, repetitions, concurrency):
    from django.db import connections
    from django.urls import reverse

    urls = {
        "dashboard": reverse("dashboard"),
        "application": reverse("application", args=[workspace.apps[0].pk]),
    }
    results = {}
    for role in ROLES:
        user = getattr(workspace, role)
        for page in PAGES:
            request(user, urls[page])  # warm-up: caches, the first template load
            lock = threading.Lock()
            samples = []

            def one(_, user=user, url=urls[page], lock=lock, samples=samples):
                try:
                    found = request(user, url)
                finally:
                    if threading.current_thread() is not threading.main_thread():
                        connections.close_all()
                with lock:
                    samples.append(found)

            if concurrency == 1:
                for n in range(repetitions):
                    one(n)
            else:
                with ThreadPoolExecutor(max_workers=concurrency) as pool:
                    list(pool.map(one, range(repetitions)))
            results[f"{role}/{page}"] = summary(samples)
    return results


def run(sizes=SIZES, repetitions=30, concurrency=1, progress=None):
    """Every size in one throwaway database, growing it between sizes."""
    from django.conf import settings
    from django.db import connection

    from platform_core.scorecard import throwaway_database

    report = {
        "environment": {
            "python": platform.python_version(),
            "machine": platform.machine(),
            "system": platform.system(),
            "database": connection.vendor,
            "debug": settings.DEBUG,
            **full_speed(),
        },
        "repetitions": repetitions,
        "concurrency": concurrency,
        "sizes": {},
    }
    with throwaway_database():
        workspace = Workspace()
        for size in sorted(sizes):
            started = time.perf_counter()
            workspace.grow(size)
            built = time.perf_counter() - started
            if progress:
                progress(f"{size} applications built in {built:.1f} s; measuring")
            report["sizes"][str(size)] = {
                "applications": size,
                "complete": sum(1 for n in range(size) if n % 2 == 0),
                "results": measure(workspace, repetitions, concurrency),
            }
    return report
