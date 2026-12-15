"""Run a pilot's mixed load against the real application (`platform_core/load_mixed.py`).

Throwaway database, no model call, no Jira. `--redis host:port` names a throwaway
Redis with no password, or "fake".
"""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from platform_core import load_mixed


class Command(BaseCommand):
    help = "Measure what people wait at peak, twice peak, in a burst and beside a noisy tenant."

    def add_arguments(self, parser):
        parser.add_argument("--profile", default=str(load_mixed.PROFILE))
        parser.add_argument("--redis", default="fake")
        parser.add_argument("--server", default="uvicorn", choices=("uvicorn", "waitress"))
        parser.add_argument("--phase", action="append", help="Only this phase (repeatable).")
        parser.add_argument("--seconds", type=int, help="Every phase this long, for a trial.")
        parser.add_argument("--json", metavar="FILE")
        parser.add_argument("--check", action="store_true", help="Fail when an objective missed.")

    def handle(self, *args, **options):
        try:
            profile = load_mixed.load_profile(options["profile"])
        except (OSError, ValueError) as failure:
            raise CommandError(f"The profile cannot be used: {failure}") from None
        if options["phase"]:
            profile["phases"] = [p for p in profile["phases"] if p["name"] in options["phase"]]
            if not profile["phases"]:
                raise CommandError("The profile has no such phase.")
        if options["seconds"]:
            profile["phases"] = [{**p, "seconds": options["seconds"]} for p in profile["phases"]]
        found = load_mixed.run(profile, options["redis"], options["server"], self.say)
        if found["assumption"]:
            self.stdout.write(
                "The profile's rates and limits are an assumption: nobody is named in agreed_by."
            )
        if options["json"]:
            Path(options["json"]).write_text(json.dumps(found, indent=1), encoding="utf-8")
        self.stdout.write("Every objective held." if found["met"] else "An objective was missed.")
        if options["check"] and not found["met"]:
            raise CommandError("An objective was missed.")

    def say(self, row):
        self.stdout.write(
            f"{row['phase']} ({row['times_peak']}x, {row['seconds']} s): "
            f"{row['offered']} offered, {row['failures_percent']}% failed, graph waited "
            f"{row['longest_graph_wait_seconds']} s, AI slot p95 "
            f"{row['work']['ai_wait_p95_ms']} ms - {'held' if row['met'] else 'MISSED'}"
        )
        for kind, figures in row["kinds"].items():
            self.stdout.write(
                f"    {kind:<10} {figures['asked']:>5}  p50 {figures['p50_ms']}  "
                f"p95 {figures['p95_ms']} of {figures['limit_ms']} ms"
                + (f"  {figures['statuses']}" if figures["statuses"] else "")
            )
        for said in (*row["work"]["first_failures"], *row["first_errors"]):
            self.stdout.write(f"    ! {said}")
