"""Check a restored database is whole, and compare it with the system it came from."""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from platform_core import restore_check


class Command(BaseCommand):
    help = (
        "Check this database is consistent (digests, graph rows, published versions, "
        "originals, partitions) and, with --compare, that it holds what the manifest "
        "recorded. Numbers only; writes nothing to the database. See restore_check."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--record",
            metavar="FILE",
            help="Write this system's figures to FILE, beside the backup, and stop.",
        )
        parser.add_argument(
            "--compare",
            metavar="FILE",
            help="A manifest recorded when the backup was taken: any difference fails.",
        )
        parser.add_argument(
            "--no-originals",
            action="store_true",
            help="Do not read every original from the store (it can be large).",
        )
        parser.add_argument(
            "--json", action="store_true", dest="as_json", help="Print the report as JSON."
        )

    def handle(self, *args, record=None, compare=None, no_originals=False, as_json=False,
               **options):
        if record:
            target = Path(record)
            if target.exists():
                raise CommandError(f"{target} exists: a manifest is never written over.")
            target.write_text(
                json.dumps(restore_check.manifest(), indent=2), encoding="utf-8"
            )
            self.stdout.write(f"Recorded this system's figures in {target}.")
            return
        before = None
        if compare:
            try:
                before = restore_check.read_manifest(compare)
            except (OSError, ValueError) as failure:
                raise CommandError(f"Cannot read {compare}: {type(failure).__name__}") from None
        report = restore_check.run(originals=not no_originals, before=before)
        if as_json:
            self.stdout.write(json.dumps(report, indent=2))
        else:
            for line in describe(report):
                self.stdout.write(line)
        if not report["ok"]:
            raise CommandError("The restore is not whole: see above.")


def describe(report):
    for check in report["checks"]:
        yield f"{'ok  ' if check['ok'] else 'FAIL'} {check['label']}: {check['detail']}"
    figures = report["figures"]
    if figures:
        newest = ", ".join(f"{k} {v or 'none'}" for k, v in figures["newest"].items())
        yield f"Recovered data point (newest rows): {newest}"
        counts = figures["counts"]
        yield (
            f"Holds {counts['applications']} applications, {counts['sources_active']} "
            f"sources, {counts['graph_versions']} graph versions; benchmark found "
            f"{counts['benchmark_found']} of {counts['benchmark_asked']}."
        )
    if report["compared_with"]:
        if report["differences"]:
            yield f"FAIL Compared with the manifest of {report['compared_with']}:"
            for difference in report["differences"]:
                yield f"     {difference}"
        else:
            yield f"ok   Holds everything the manifest of {report['compared_with']} recorded."
    work = report["queued_work"]
    yield (
        f"Queued work: {work['waiting']} waiting, {work['running']} running, "
        f"{work['held_by_a_stopped_process']} held by a stopped process (put back when "
        f"its lease ends), {work['dead']} dead."
    )
    yield f"Elapsed: {report['elapsed_seconds']} s."
