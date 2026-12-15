"""Which code runs each query on a page, for an owner and a viewer.

    .venv/Scripts/python.exe revalidation/tools/profile_queries.py [--apps 10] [--out file.json]

Builds the Overview benchmark's workspace in a throwaway database, opens
`dashboard` and an application's home once to warm it, then once more with every
query attributed to the innermost function of this project that asked for it.
Nothing real is read or written.
"""

import argparse
import json
import os
import sys
import traceback
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "digitalbrain.settings")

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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apps", type=int, default=10)
    parser.add_argument("--out")
    options = parser.parse_args()
    import django

    django.setup()
    from django.conf import settings
    from django.urls import reverse

    from platform_core import overview_bench
    from platform_core.scorecard import throwaway_database

    settings.ALLOWED_HOSTS = ["*"]
    report = {"applications": options.apps, "pages": {}}
    with throwaway_database():
        workspace = overview_bench.Workspace()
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
