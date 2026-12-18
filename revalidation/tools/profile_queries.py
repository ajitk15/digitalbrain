"""Which code runs each query on a page, for an owner and a viewer.

    .venv/Scripts/python.exe revalidation/tools/profile_queries.py [--apps 10] [--out file.json]
    .venv/Scripts/python.exe revalidation/tools/profile_queries.py --time 100,500 [--out file.json]

Builds the Overview benchmark's workspace in a throwaway database, opens
`dashboard` and an application's home once to warm it, then once more with every
query attributed to the innermost function of this project that asked for it.
Nothing real is read or written.

`--time` says instead where the Overview's time goes as a person's applications grow:
the rows it loads, the database's own time, building the rows as objects, reading who
may open what, the summaries, what is waiting, the template and Python's garbage
collector. Parts overlap (a summary loads rows), so they do not add up to the page; each
is the median of `REPEATS` requests with nothing but timers around it.
"""

import argparse
import gc
import json
import os
import statistics
import sys
import time
import traceback
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "digitalbrain.settings")

#: Requests each timed figure is the median of.
REPEATS = 25
#: What `--time` times: a name, and the function's module, class and own name.
PARTS = {
    "summaries": ("platform_core.lifecycle", None, "summaries"),
    "waiting on you": ("platform_core.attention", None, "items"),
    "of which setup": ("platform_core.readiness", None, "setup"),
    "template": ("platform_core.views", None, "render"),
    "of which side menu": ("django.template.library", "InclusionNode", "render"),
}

#: Helpers every caller goes through: the caller is the interesting name.
PLUMBING = {"feature_enabled", "enabled_features", "get_queryset"}


def caller():
    frames = [
        frame for frame in traceback.extract_stack()
        if str(ROOT) in frame.filename and ".venv" not in frame.filename
        and "profile_queries" not in frame.filename and "overview_bench" not in frame.filename
    ]
    names = [f"{Path(f.filename).name}:{f.name}" for f in frames]
    inner = [name for name in names if name.split(":")[1] not in PLUMBING]
    return " < ".join(reversed(names[-3:])) if names else (inner[-1:] or ["django"])[0]


def profile(user, url):
    from django.db import connection
    from django.test import Client

    client = Client()
    client.force_login(user)
    client.get(url)
    asked, shapes = Counter(), Counter()

    def note(execute, sql, params, many, context):
        asked[caller()] += 1
        shapes[(caller(), sql.split(" WHERE ")[0][:70] if sql else "")] += 1
        return execute(sql, params, many, context)

    with connection.execute_wrapper(note):
        response = client.get(url)
    return {
        "status": response.status_code,
        "queries": sum(asked.values()),
        "by_caller": dict(asked.most_common()),
    }


def timed(user, url):
    """Where one page's time goes, as medians in milliseconds, and the rows it loads."""
    from importlib import import_module
    from unittest.mock import patch

    from django.db import connection
    from django.db.models import QuerySet
    from django.test import Client

    client = Client()
    client.force_login(user)
    for _ in range(3):
        client.get(url)
    spent, asked, began = Counter(), [], []

    def timing(name, function):
        def run(*args, **kwargs):
            started = time.perf_counter()
            try:
                return function(*args, **kwargs)
            finally:
                spent[name] += (time.perf_counter() - started) * 1000
        return run

    def fetched(self, fetch=QuerySet._fetch_all):
        if self._result_cache is not None:
            return fetch(self)
        timing("rows read and built", fetch)(self)
        spent["rows"] += len(self._result_cache)
        if self.model.__name__ in {"Application", "ApplicationGrant"}:
            spent["rows of applications and grants"] += len(self._result_cache)

    def streamed(self, *chunks, read=QuerySet._iterator):
        # `iterator()` keeps no list, so its rows are timed as each is asked for.
        rows, done = read(self, *chunks), object()
        while (row := timing("rows read and built", next)(rows, done)) is not done:
            spent["rows"] += 1
            if self.model.__name__ in {"Application", "ApplicationGrant"}:
                spent["rows of applications and grants"] += 1
            yield row

    def execute(run, *asked_for):
        spent["queries"] += 1
        return timing("database", run)(*asked_for)

    def collected(phase, info):
        if phase == "start":
            began.append(time.perf_counter())
        elif began:
            spent["garbage collector"] += (time.perf_counter() - began.pop()) * 1000

    patches = [patch.object(QuerySet, "_fetch_all", fetched),
               patch.object(QuerySet, "_iterator", streamed)]
    for name, (module, owner, function) in PARTS.items():
        holder = import_module(module)
        holder = getattr(holder, owner) if owner else holder
        patches.append(patch.object(holder, function, timing(name, getattr(holder, function))))
    for one in patches:
        one.start()
    gc.callbacks.append(collected)
    try:
        with connection.execute_wrapper(execute):
            for _ in range(REPEATS):
                spent.clear()
                response = timing("page", client.get)(url)
                asked.append(dict(spent))
    finally:
        gc.callbacks.remove(collected)
        for one in patches:
            one.stop()
    return {"status": response.status_code, "kilobytes": round(len(response.content) / 1024)} | {
        name: round(statistics.median(row.get(name, 0) for row in asked), 1)
        for name in dict.fromkeys(name for row in asked for name in row)
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apps", type=int, default=10)
    parser.add_argument("--time", metavar="SIZES", help="where the time goes, at each size")
    parser.add_argument("--out")
    options = parser.parse_args()
    import django

    django.setup()
    from django.conf import settings
    from django.urls import reverse

    from platform_core import overview_bench
    from platform_core.scorecard import throwaway_database

    settings.ALLOWED_HOSTS = ["*"]
    overview_bench.full_speed()
    report = {"applications": options.apps, "pages": {}}
    with throwaway_database():
        workspace = overview_bench.Workspace()
        if options.time:
            report = {"repeats": REPEATS, "sizes": {}}
            for size in map(int, options.time.split(",")):
                workspace.grow(size)
                report["sizes"][size] = {role: timed(getattr(workspace, role), reverse("dashboard"))
                                         for role in overview_bench.ROLES}
                print(json.dumps({size: report["sizes"][size]}, indent=1))
            if options.out:
                Path(options.out).write_text(
                    json.dumps(report, indent=1), encoding="utf-8", newline="\n")
            return
        workspace.grow(options.apps)
        pages = {
            "dashboard": reverse("dashboard"),
            "application": reverse("application", args=[workspace.apps[0].pk]),
        }
        for role in overview_bench.ROLES:
            for page, url in pages.items():
                report["pages"][f"{role}/{page}"] = profile(getattr(workspace, role), url)
    for name, found in report["pages"].items():
        print(f"\n{name}: {found['queries']} queries ({found['status']})")
        for who, count in found["by_caller"].items():
            print(f"  {count:3}  {who}")
    if options.out:
        Path(options.out).write_text(json.dumps(report, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
