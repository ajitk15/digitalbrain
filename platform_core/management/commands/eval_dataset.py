"""Check an evaluation dataset, or score it against an application's published version.

    manage.py eval_dataset FILE                         # check only
    manage.py eval_dataset FILE --score APP [--split heldout] [--include-drafts] [--json]

Free: scoring goes through benchmark.score (no model). See platform_core.eval_dataset.
"""

import json

from django.core.management.base import BaseCommand, CommandError

from platform_core import eval_dataset


class Command(BaseCommand):
    help = "Check an evaluation dataset and, with --score, measure retrieval on one split."

    def add_arguments(self, parser):
        parser.add_argument("file")
        parser.add_argument("--score", metavar="APPLICATION", help="Application id or name.")
        parser.add_argument("--split", default="dev", choices=eval_dataset.SPLITS)
        parser.add_argument("--include-drafts", action="store_true")
        parser.add_argument("--json", action="store_true", dest="as_json")

    def handle(
        self, *args, file, score=None, split="dev", include_drafts=False, as_json=False, **options
    ):
        try:
            data = eval_dataset.load(file)
        except (OSError, ValueError) as failure:
            raise CommandError(f"Cannot read {file}: {type(failure).__name__}") from None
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


def line(figures):
    total = figures["questions"]
    return (
        f"found {figures['found']}/{total}, top three {figures['top3']}/{total}, "
        f"MRR {figures['mrr']}"
    )
