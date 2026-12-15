"""Time the Overview and an application's home at 1/10/100/500 applications.

    manage.py bench_overview [--sizes 1,10,100,500] [--repetitions 30]
                             [--concurrency 1] [--json FILE] [--max-p95-ms N]

Free and isolated: a throwaway database, as the scorecard uses. See
platform_core.overview_bench.
"""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from platform_core import overview_bench


class Command(BaseCommand):
    help = "Benchmark the Overview and application home for owners and viewers."

    def add_arguments(self, parser):
        parser.add_argument("--sizes", default=",".join(map(str, overview_bench.SIZES)))
        parser.add_argument("--repetitions", type=int, default=30)
        parser.add_argument("--concurrency", type=int, default=1)
        parser.add_argument("--json", metavar="FILE")
        parser.add_argument("--max-p95-ms", type=float,
                            help="Fail when any page's p95 is above this.")

    def handle(self, *args, sizes, repetitions, concurrency, json=None, max_p95_ms=None,
               **options):
        try:
            chosen = [int(size) for size in sizes.split(",") if size.strip()]
        except ValueError:
            raise CommandError("--sizes takes numbers separated by commas.") from None
        if not chosen or min(chosen) < 1 or repetitions < 1 or concurrency < 1:
            raise CommandError("Sizes, repetitions and concurrency must be at least 1.")
        from django.db import connection

        if concurrency > 1 and connection.vendor == "sqlite":
            # The throwaway SQLite database is one shared in-memory file: clients
            # at once lock its tables ("database table is locked"). Measure
            # concurrency on PostgreSQL.
            raise CommandError("--concurrency above 1 needs PostgreSQL; SQLite locks.")
        report = overview_bench.run(chosen, repetitions, concurrency,
                                    progress=lambda line: self.stderr.write(line))
        self.stdout.write(f"{'apps':>5} {'role/page':<22}{'p50':>8}{'p95':>8}{'p99':>8}  queries")
        over = []
        for size, found in report["sizes"].items():
            for key, row in found["results"].items():
                self.stdout.write(
                    f"{size:>5} {key:<22}{row['p50_ms']:>8}{row['p95_ms']:>8}{row['p99_ms']:>8}"
                    f"  {row['queries_min']}-{row['queries_max']}  {row['statuses']}"
                )
                if max_p95_ms is not None and row["p95_ms"] > max_p95_ms:
                    over.append(f"{size}/{key}")
                if row["statuses"] != [200]:
                    over.append(f"{size}/{key} answered {row['statuses']}")
        if json:
            Path(json).write_text(_dumps(report), encoding="utf-8")
        if over:
            raise CommandError("Over the limit: " + ", ".join(over))


def _dumps(report):
    return json.dumps(report, indent=1)
