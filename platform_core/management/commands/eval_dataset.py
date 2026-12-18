"""Check an evaluation dataset, or score it against an application's published version.

    manage.py eval_dataset FILE                         # check only
    manage.py eval_dataset FILE --score APP [--split heldout] [--include-drafts] [--json]
    manage.py eval_dataset FILE --progress              # towards 500 reviewed questions
    manage.py eval_dataset FILE --questions written.csv --reviewer NAME --out NEW.json
    manage.py eval_dataset FILE --sheet review.csv --reviewer NAME
    manage.py eval_dataset FILE --reviews review.csv --reviewer NAME --out NEW.json
    manage.py eval_dataset FILE --reopen --out NEW.json # decisions that no longer hold

Each row of a sheet says which version of its question it shows. One somebody has
changed since is refused: export a new sheet. The others in the same sheet are read.

Free: scoring goes through benchmark.score (no model). See platform_core.eval_dataset.
"""

import csv
import io
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from platform_core import eval_dataset
from platform_core.load_mixed import revision as measured_at


class Command(BaseCommand):
    help = "Check an evaluation dataset and, with --score, measure retrieval on one split."

    def add_arguments(self, parser):
        parser.add_argument("file")
        parser.add_argument("--score", metavar="APPLICATION", help="Application id or name.")
        parser.add_argument("--split", default="dev", choices=eval_dataset.SPLITS)
        parser.add_argument("--include-drafts", action="store_true")
        parser.add_argument("--json", action="store_true", dest="as_json")
        parser.add_argument("--progress", action="store_true")
        parser.add_argument("--questions", metavar="CSV",
                            help="Add what --reviewer wrote: question, expected, domain.")
        parser.add_argument("--sheet", metavar="CSV", help="Write what is left for --reviewer.")
        parser.add_argument("--reviews", metavar="CSV", help="Read --reviewer's decisions back.")
        parser.add_argument("--reopen", action="store_true",
                            help="Ask again about questions whose decisions no longer hold.")
        parser.add_argument("--reviewer", default="", help="A name or id the team agreed to use.")
        parser.add_argument("--out", metavar="FILE", help="Where the reviewed dataset is written.")

    def handle(
        self, *args, file, score=None, split="dev", include_drafts=False, as_json=False, **options
    ):
        try:
            data = eval_dataset.load(file)
        except (OSError, ValueError, RecursionError) as failure:
            raise CommandError(f"Cannot read {file}: {failure}") from None
        if any(options[key] for key in ("questions", "sheet", "reviews", "reopen", "progress")):
            return self.reviewing(data, options)
        report = eval_dataset.check(data)
        output = {
            "check": {
                "ok": report.ok,
                "errors": report.errors,
                "faults": report.faults,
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
            output["score"]["revision"] = measured_at()
        if as_json:
            self.stdout.write(json.dumps(output, indent=1))
        else:
            check = output["check"]
            self.stdout.write(f"{'ok  ' if check['ok'] else 'FAIL'} {check['counts']}")
            for said in check["errors"]:
                self.stdout.write(f"  error: {said}")
            for said in check["warnings"]:
                self.stdout.write(f"  warning: {said}")
            if "score" in output:
                s = output["score"]
                which = "reviewed only" if s["reviewed_only"] else "drafts included"
                self.stdout.write(f"{s['split']} (v{s['version']}, {which}): " + line(s["overall"]))
                if s["no_such_source"]:
                    self.stdout.write("  no source here answers to the label of: "
                                      + ", ".join(s["no_such_source"]))
                if s["several_sources"]:
                    self.stdout.write("  more than one source answers to the label of: "
                                      + ", ".join(s["several_sources"]))
                for domain, figures in s["by_domain"].items():
                    self.stdout.write(f"  {domain}: " + line(figures))
        if not report.ok:
            raise CommandError("The dataset has errors.")

    def reviewing(self, data, options):
        reviewer = options["reviewer"].strip()
        if not options["progress"] and (wrong := eval_dataset.structure(data)):
            # Nothing is written out of a file that cannot be read whole.
            raise CommandError("\n  ".join([
                f"{len(wrong)} thing(s) in this dataset cannot be read:", *wrong[:20]]))
        if options["sheet"]:
            if not reviewer:
                raise CommandError("Say who it is for with --reviewer.")
            rows = eval_dataset.sheet(data, reviewer)
            written = io.StringIO(newline="")
            writer = csv.DictWriter(written, eval_dataset.SHEET, restval="")
            writer.writeheader()
            writer.writerows(rows)
            save(new_file(options["sheet"]), written.getvalue, "utf-8-sig")
            self.stdout.write(f"{len(rows)} question(s) for {reviewer} in {options['sheet']}.")
        if sum(bool(options[key]) for key in ("questions", "reviews", "reopen")) > 1:
            raise CommandError("Add questions, read reviews and reopen one at a time.")
        if options["reopen"]:
            target = new_file(options["out"])
            asked = eval_dataset.reopen(data)
            if not asked:
                raise CommandError("Nothing to reopen, so nothing was written.")
            write(target, data)
            self.stdout.write(f"{len(asked)} question(s) to review again in {target}: "
                              + ", ".join(asked))
        if given := options["questions"] or options["reviews"]:
            target = new_file(options["out"])
            try:
                with open(given, encoding="utf-8-sig", newline="") as found:
                    sheet = csv.DictReader(found)
                    rows = list(sheet)
                wanted = ({"question", "expected", "domain"} if options["questions"]
                          else {"id", "decision"})
                if missing := sorted(wanted - set(sheet.fieldnames or ())):
                    raise ValueError(f"it has no {' or '.join(missing)} column: save it "
                                     "as comma-separated values")
                # Of two columns of one name only the last is read: a reject, then an accept.
                names = [name.strip().casefold() for name in sheet.fieldnames]
                if twice := sorted({name for name in names if name and names.count(name) > 1}):
                    raise ValueError(f"it has more than one {' and '.join(twice)} column: leave "
                                     "the one --sheet wrote")
                done, refused = (
                    eval_dataset.add_questions(data, rows, reviewer) if options["questions"]
                    else eval_dataset.apply_reviews(
                        data, rows, reviewer, timezone.localdate().isoformat())
                )
            except (OSError, ValueError, csv.Error) as failure:
                raise CommandError(f"Cannot read {given}: {failure}") from None
            for said in refused:
                self.stdout.write(f"  refused: {said}")
            if not done:
                raise CommandError("Nothing was accepted, so nothing was written.")
            write(target, data)
            what = "question(s)" if options["questions"] else "decision(s)"
            self.stdout.write(f"{done} {what} by {reviewer} recorded in {target}.")
        found = eval_dataset.progress(data)
        self.stdout.write(json.dumps(found, indent=1))
        if not found["ok"]:
            raise CommandError("The dataset has errors, so it is evidence of nothing.")


def new_file(name):
    """A file that does not exist yet: a review or a dataset is never written over."""
    if not name:
        raise CommandError("Name the file to write with --out.")
    if Path(name).exists():
        raise CommandError(f"{name} exists. Name a new file.")
    return Path(name)


def created(path):
    """The file, made now: of two people naming one at the same moment, the second is told."""
    try:
        return path.open("xb")
    except FileExistsError:
        raise CommandError(f"{path} exists. Name a new file.") from None


def save(path, made, encoding="utf-8"):
    """A whole file or none: all of it is made, and can be kept, before the file is."""
    try:
        held = made().encode(encoding)
    except ValueError as failure:
        raise CommandError(f"Nothing was written: {failure}") from None
    with created(path) as out:
        out.write(held)


def write(path, data):
    save(path, lambda: json.dumps(data, indent=1, ensure_ascii=False))


def line(figures):
    total, top = figures["questions"], figures["top_three"]
    said = (
        f"found {figures['found']}/{total}, top three {figures['top3']}/{total}, "
        f"MRR {figures['mrr']}"
    )
    if top["interval"]:
        low, high = top["interval"]
        said += (f" (top three {low:.0%} to {high:.0%}, "
                 f"{eval_dataset.TOP_THREE:.0%} {top['against_target']})")
    return said
