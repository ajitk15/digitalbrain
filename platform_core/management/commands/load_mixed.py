"""Run a pilot's mixed load against the real application (`platform_core/load_mixed.py`).

Throwaway database, no model call, no Jira. `--redis host:port` names a throwaway
Redis with no password, or "fake".
"""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from digitalbrain.configuration import MAX_WEB_PROCESSES
from platform_core import load_mixed


class Command(BaseCommand):
    help = "Measure what people wait at peak, twice peak, in a burst and beside a noisy tenant."

    def add_arguments(self, parser):
        parser.add_argument("--profile", default=str(load_mixed.PROFILE))
        parser.add_argument("--redis", default="fake")
        parser.add_argument("--server", default="uvicorn", choices=("uvicorn", "waitress"))
        parser.add_argument(
            "--processes", type=int, default=1,
            help="Processes answering people, beside this one: web_processes as deployed.",
        )
        parser.add_argument("--phase", action="append", help="Only this phase (repeatable).")
        parser.add_argument(
            "--repeat", type=int, default=1, help="Run the phases this often, in order."
        )
        parser.add_argument("--seconds", type=int, help="Every phase this long, for a trial.")
        parser.add_argument("--json", metavar="FILE", help="Written after every phase.")
        parser.add_argument("--summary", metavar="FILE", help="Add the result to it as Markdown.")
        parser.add_argument(
            "--check", action="store_true",
            help="Fail when an objective missed. An agreed profile always does.",
        )

    def handle(self, *args, **options):
        try:
            profile = load_mixed.load_profile(options["profile"])
        except (OSError, ValueError) as failure:
            raise CommandError(f"The profile cannot be used: {failure}") from None
        if options["phase"]:
            profile["phases"] = [p for p in profile["phases"] if p["name"] in options["phase"]]
            if not profile["phases"]:
                raise CommandError("The profile has no such phase.")
            profile["trial"] = True
        if options["seconds"]:
            profile["trial"] = True
            profile["phases"] = [{**p, "seconds": options["seconds"]} for p in profile["phases"]]
        if not 1 <= options["repeat"] <= 10:
            raise CommandError("--repeat is from 1 to 10.")
        if not 1 <= options["processes"] <= MAX_WEB_PROCESSES:
            raise CommandError(f"--processes is from 1 to {MAX_WEB_PROCESSES}.")
        # Each time through in order: after-burst is measured straight after a burst.
        profile["phases"] = profile["phases"] * options["repeat"]

        def keep(found):
            if options["json"]:
                Path(options["json"]).write_text(json.dumps(found, indent=1), encoding="utf-8")

        try:
            found = load_mixed.run(profile, options["redis"], options["server"], self.say,
                                   options["processes"], keep)
        except ValueError as failure:
            raise CommandError(str(failure)) from None
        if options["summary"]:
            with open(options["summary"], "a", encoding="utf-8") as page:
                page.write(load_mixed.summary(found))
        if found["assumption"]:
            self.stdout.write(
                "The profile's rates and limits are an assumption: nobody is named in agreed_by."
            )
        self.stdout.write("Every objective held." if found["met"] else "An objective was missed.")
        if not found["met"] and (options["check"] or not found["assumption"]):
            raise CommandError("An objective was missed.")

    def say(self, row):
        if "stopped_by" in row:
            self.stdout.write(f"{row['phase']}: stopped by {row['stopped_by']} - MISSED")
            return
        self.stdout.write(
            f"{row['phase']} ({row['times_peak']}x, {row['seconds']} s): "
            f"{row['offered']} offered, {row['failures_percent']}% failed, graph waited "
            f"{row['longest_graph_wait_seconds']} s, AI slot p95 "
            f"{row['work']['ai_wait_p95_ms']} ms - {'held' if row['met'] else 'MISSED'}"
        )
        for kind, figures in row["kinds"].items():
            self.stdout.write(
                f"    {kind:<10} {figures['asked']:>5}  p50 {figures['p50_ms']}  "
                f"p95 {figures['p95_ms']} of {figures['limit_ms']} ms  p99 {figures['p99_ms']}"
                + (f"  {figures['statuses']}" if figures["statuses"] else "")
            )
        for name, seen in row["inside"]["processes"].items():
            self.stdout.write(
                f"    {name}: {seen['cores_mean']} cores, {seen['memory_mb_max']} MB, "
                f"{seen['requests_waiting_max']} waiting "
                f"and {seen['requests_running_max']} running at most, a thread waited "
                f"{seen['thread_waited_p95_ms']} ms to run (p95)"
            )
        for said in (*row["work"]["first_failures"], *row["first_errors"]):
            self.stdout.write(f"    ! {said}")
