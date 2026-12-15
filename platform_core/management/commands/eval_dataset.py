"""Check an evaluation dataset, or score it against an application's published version.

    manage.py eval_dataset FILE                         # check only
    manage.py eval_dataset FILE --score APP [--split heldout] [--include-drafts] [--json]
    manage.py eval_dataset FILE --progress              # towards 500 reviewed questions
    manage.py eval_dataset FILE --sheet review.csv --reviewer NAME
    manage.py eval_dataset FILE --reviews review.csv --reviewer NAME --out NEW.json

Free: scoring goes through benchmark.score (no model). See platform_core.eval_dataset.
"""

import csv
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from platform_core import eval_dataset


class Command(BaseCommand):
    help = "Check an evaluation dataset and, with --score, measure retrieval on one split."

    def add_arguments(self, parser):
        parser.add_argument("file")
        parser.add_argument("--score", metavar="APPLICATION", help="Application id or name.")
        parser.add_argument("--split", default="dev", choices=eval_dataset.SPLITS)
        parser.add_argument("--include-drafts", action="store_true")
        parser.add_argument("--json", action="store_true", dest="as_json")
        parser.add_argument("--progress", action="store_true")
        parser.add_argument("--sheet", metavar="CSV", help="Write what is left for --reviewer.")
        parser.add_argument("--reviews", metavar="CSV", help="Read --reviewer's decisions back.")
        parser.add_argument("--reviewer", default="", help="A name or id the team agreed to use.")
        parser.add_argument("--out", metavar="FILE", help="Where the reviewed dataset is written.")

    def handle(
        self, *args, file, score=None, split="dev", include_drafts=False, as_json=False, **options
    ):
        try:
            data = eval_dataset.load(file)
        except (OSError, ValueError) as failure:
            raise CommandError(f"Cannot read {file}: {type(failure).__name__}") from None
        if options["sheet"] or options["reviews"] or options["progress"]:
            return self.reviewing(data, options)
        report = eval_dataset.check(data)
        output = {
            "check": {
                "ok": report.ok,
                "errors": report.errors,
                "warnings": report.warnings,
                "counts": report.counts,
            }
        }
        if score and report.ok:
            from platform_core.models import Application, GraphRevision

            app = (
                Application.objects.filter(pk=score).first()
                if len(score) == 36
                else Application.objects.filter(name=score).first()
            )
            if app is None:
                raise CommandError("No such application.")
            revision = (
                GraphRevision.objects.filter(application=app, published_at__isnull=False)
                .order_by("-number")
                .first()
            )
            if revision is None:
                raise CommandError("Nothing is published in that application.")
            output["score"] = eval_dataset.score(
                app, revision, data, split=split, reviewed_only=not include_drafts
            )
            output["score"]["version"] = revision.number
        if as_json:
            self.stdout.write(json.dumps(output, indent=1))
        else:
            check = output["check"]
            self.stdout.write(f"{'ok  ' if check['ok'] else 'FAIL'} {check['counts']}")
            for line in check["errors"]:
                self.stdout.write(f"  error: {line}")
            for line in check["warnings"]:
                self.stdout.write(f"  warning: {line}")
            if "score" in output:
                s = output["score"]
                which = "reviewed only" if s["reviewed_only"] else "drafts included"
                self.stdout.write(f"{s['split']} (v{s['version']}, {which}): " + line(s["overall"]))
                for domain, figures in s["by_domain"].items():
                    self.stdout.write(f"  {domain}: " + line(figures))
        if not report.ok:
            raise CommandError("The dataset has errors.")

    def reviewing(self, data, options):
        reviewer = options["reviewer"].strip()
        if options["sheet"]:
            if not reviewer:
                raise CommandError("Say who it is for with --reviewer.")
            rows = eval_dataset.sheet(data, reviewer)
            with new_file(options["sheet"]).open("w", encoding="utf-8-sig", newline="") as out:
                writer = csv.DictWriter(out, eval_dataset.SHEET, restval="")
                writer.writeheader()
                writer.writerows(rows)
            self.stdout.write(f"{len(rows)} question(s) for {reviewer} in {options['sheet']}.")
        if options["reviews"]:
            target = new_file(options["out"])
            try:
                with open(options["reviews"], encoding="utf-8-sig", newline="") as given:
                    rows = list(csv.DictReader(given))
                done, refused = eval_dataset.apply_reviews(
                    data, rows, reviewer, timezone.localdate().isoformat()
                )
            except (OSError, UnicodeDecodeError, ValueError) as failure:
                raise CommandError(f"Cannot read the reviews: {failure}") from None
            for said in refused:
                self.stdout.write(f"  refused: {said}")
            if not done:
                raise CommandError("No decision was recorded, so nothing was written.")
            target.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
            self.stdout.write(f"{done} decision(s) by {reviewer} recorded in {target}.")
        self.stdout.write(json.dumps(eval_dataset.progress(data), indent=1))


def new_file(name):
    """A file that does not exist yet: a review or a dataset is never written over."""
    if not name:
        raise CommandError("Name the file to write with --out.")
    if Path(name).exists():
        raise CommandError(f"{name} exists. Name a new file.")
    return Path(name)


def line(figures):
    total = figures["questions"]
    return (
        f"found {figures['found']}/{total}, top three {figures['top3']}/{total}, "
        f"MRR {figures['mrr']}"
    )
