"""Replay gap analysis or code review against real history (charges apply).

    manage.py replay_pack <application id> --as <username> --pack stories
    manage.py replay_pack <application id> --as <username> --pack fixes --record
    manage.py replay_pack <application id> --as <username> --pack fixes --only tools

Each case of benchmarks/replay-pack.json of that kind - a ticket and the change
that closed it, labelled from the change - is asked one-shot and with tools through
the application's own configuration, credential and monthly budget, receipted as
usual. Stories are scored on where gap analysis points against the files and
definitions the change touched; fixes on whether a review of the bug put back
quotes what the fix changed. See `platform_core/replay_pack.py`.
"""

from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.http import Http404

from platform_core import agent_measurements, replay_pack
from platform_core.models import Application, User


class Command(BaseCommand):
    help = "Replay gap analysis (stories) or code review (fixes) against history (paid)."

    def add_arguments(self, parser):
        parser.add_argument("application", help="Application id")
        parser.add_argument("--as", dest="actor", help="Username the calls are made and charged as")
        parser.add_argument("--pack", choices=tuple(replay_pack.KINDS), required=True,
                            help="stories (gap analysis) or fixes (code review)")
        parser.add_argument(
            "--record", action="store_true",
            help="Save under benchmarks/replay/<pack>/ and on the agent's page",
        )
        parser.add_argument("--only", choices=replay_pack.MODES, help="Run one way only")

    def handle(self, *args, **options):
        app = Application.objects.filter(pk=options["application"] or None).first()
        user = User.objects.filter(username=options["actor"] or "", is_active=True).first()
        if app is None or user is None:
            raise CommandError("Name an application and --as an active user, who is charged.")
        which = options["pack"]
        modes = (options["only"],) if options["only"] else replay_pack.MODES
        try:
            record = replay_pack.run(user, app, which, modes)
        except (ValidationError, ImproperlyConfigured) as failure:
            raise CommandError(" ".join(getattr(failure, "messages", [str(failure)]))) from None
        except (PermissionDenied, Http404):
            raise CommandError(f"{user.username} may not run that here.") from None
        for row in record["details"]:
            self.stdout.write(f"{row['case']} ({row['mode']}): {self.said(which, row)}")
        for mode, found in record["metrics"].items():
            if which == "stories":
                figures = (
                    f"files {found['paths_hit']}/{found['paths_expected']} "
                    f"(recall {found['recall']}%, precision {found['precision']}%), "
                    f"symbols {found['symbols_named']}/{found['symbols_expected']}, "
                    f"identifiers {found['identifiers_cited']}/{found['identifiers_expected']}"
                )
            else:
                figures = f"found {found['found']}/{found['cases']}, noise {found['noise']}"
            self.stdout.write(
                f"{mode}: {figures}, {found['failed']} failed, {found['turns']} turns, "
                f"${found['cost']}, {found['seconds']} s"
            )
        self.stdout.write(replay_pack.verdict(record["metrics"]))
        key, _ = replay_pack.MEASURED[which]
        if options["record"] and agent_measurements.nothing_compared(record["metrics"]):
            self.stdout.write("Not recorded: nothing was compared.")
        elif options["record"]:
            agent_measurements.stamp(app, key, record)
            path = replay_pack.save(record, which)
            self.stdout.write(f"Recorded {path}")
            agent_measurements.record(app, key, record, user, path)
            self.stdout.write("Kept for its agent's page (Settings → AI → Agents).")

    @staticmethod
    def said(which, row):
        if row["failure"]:
            return row["failure"]
        if which == "stories":
            return (
                f"cited {row['paths_hit']} of {row['paths_expected']} changed files "
                f"({row['paths_cited']} cited), named {row['symbols_named']} of "
                f"{row['symbols_expected']} definitions, {row['identifiers_cited']} of "
                f"{row['identifiers_expected']} references; {row['items']} items, "
                f"{row['turns']} turns"
            )
        return (
            f"{'found' if row['found'] else 'missed'}; {row['findings']} finding(s), "
            f"{row['noise']} noise, {row['turns']} turns"
        )
