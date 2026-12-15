"""Check, and run, every agent's measurement pack (charges apply with --run).

    manage.py measure_agents <application id> --as <username>
    manage.py measure_agents <application id> --as <username> --load-questions
    manage.py measure_agents <application id> --as <username> --estimate [--repeat 3]
    manage.py measure_agents <application id> --as <username> --run
    manage.py measure_agents <application id> --as <username> --run --repeat 3

Without --run nothing is spent: it says which packs are ready and what each of the
others needs. See `platform_core/measure_agents.py`.
"""

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from platform_core import agent_measurements, measure_agents
from platform_core.models import Application, User
from platform_core.policy import application_for


class Command(BaseCommand):
    help = "Check, and with --run run, every agent's measurement pack (charges apply)."

    def add_arguments(self, parser):
        parser.add_argument("application", help="Application id")
        parser.add_argument("--as", dest="actor", help="Username the calls are made and charged as")
        parser.add_argument("--run", action="store_true",
                            help="Run every ready pack with --record, then llm_drift (paid)")
        parser.add_argument("--repeat", type=int, default=1, choices=range(1, 6),
                            metavar="N",
                            help="Run each ready pack N times (1-5) and say whether most "
                                 "of the runs cleared the bar; N times the cost")
        parser.add_argument("--estimate", action="store_true",
                            help="The most --run could cost here, pack by pack (free)")
        parser.add_argument("--load-questions", action="store_true",
                            help="Add the demo's benchmark questions if there are none (free)")

    def handle(self, *args, **options):
        app = Application.objects.filter(pk=options["application"] or None).first()
        user = User.objects.filter(username=options["actor"] or "", is_active=True).first()
        if app is None or user is None:
            raise CommandError("Name an application and --as an active user, who is charged.")
        try:
            application_for(user, app.pk)
        except Exception:
            raise CommandError(f"{user.username} may not open that application.") from None
        if options["load_questions"]:
            added = measure_agents.load_questions(app, user)
            self.stdout.write(f"Benchmark questions: {added} added." if added
                              else "Benchmark questions: already there, none added.")
        if options["estimate"]:
            return self.estimated(app, options["repeat"])
        ready = []
        for check, ok, said in measure_agents.readiness(app):
            self.stdout.write(f"{'ready  ' if ok else 'not yet'} {check.agent} "
                              f"({check.pack}): {said}")
            if ok:
                ready.append(check.pack)
        drift = measure_agents.drift_ready(app)
        self.stdout.write(f"{'ready  ' if drift else 'not yet'} LLM drift (llm_drift): "
                          + ("graph generation and graph answers are set up" if drift
                             else "set up Graph generation and Graph retrieval in AI settings"))
        if not options["run"]:
            self.stdout.write(f"{len(ready)} of {len(measure_agents.checks())} packs ready. "
                              "Nothing was spent; add --run to run them (paid).")
            return
        ran = []
        repeat = options["repeat"]
        for pack in ready:
            states, seen = [], set()
            for number in range(1, repeat + 1):
                self.stdout.write(
                    f"\n== {pack}" + (f" ({number} of {repeat})" if repeat > 1 else "")
                )
                state = self.run_pack(app, user, pack, seen)
                if state == "stopped":
                    ran.append((pack, "stopped"))
                    break
                if state:
                    states.append(state)
            else:
                ran.append((pack, "done"))
                if repeat > 1:
                    _, said = agent_measurements.combine(states, repeat)
                    self.stdout.write(f"{pack}: {said}")
        if drift:
            self.stdout.write("\n== llm_drift")
            try:
                call_command("llm_drift", str(app.pk), "--as", user.username, "--record",
                             stdout=self.stdout, stderr=self.stderr)
                ran.append(("llm_drift", "done"))
            except CommandError as failure:
                self.stdout.write(f"stopped: {failure}")
                ran.append(("llm_drift", "stopped"))
        self.stdout.write("\nRan: " + ", ".join(f"{pack} {state}" for pack, state in ran))
        self.stdout.write("Each verdict is above; recorded ones are on Settings → AI → Agents.")

    def estimated(self, app, repeat):
        total, unpriced = 0, []
        for row in measure_agents.estimate(app, repeat):
            cost = row["cost_at_most"]
            self.stdout.write(
                f"{'ready  ' if row['ready'] else 'not yet'} {row['agent']} ({row['pack']}): "
                f"{row['cases']} case(s), at most {row['calls_at_most']} calls"
                + (f", ${cost:.2f} on {row['model']}" if cost is not None else ", no model set up")
            )
            if row["ready"] and cost is not None:
                total += cost
                if not row["priced"]:
                    unpriced.append(row["model"])
        self.stdout.write(
            f"At most ${total:.2f} for the packs that are ready"
            + (f", {repeat} runs each" if repeat > 1 else "") + ". Nothing was spent."
        )
        if unpriced:
            self.stdout.write(
                "Not priced, so counted as $0: " + ", ".join(sorted(set(unpriced)))
                + ". Enter their prices in AI settings before approving this figure."
            )

    def run_pack(self, app, user, pack, seen):
        """One recorded run of `pack`: the state it was kept with, "" when it compared
        nothing (and so was not kept), or "stopped". `seen` holds the rows earlier
        runs kept, so a run in the same clock tick never reads one as its own."""
        from django.utils import timezone

        from platform_core.models import AgentMeasurement

        since = timezone.now()
        command, *extra = measure_agents.COMMANDS.get(pack, (pack,))
        arguments = [command, str(app.pk), "--as", user.username, *extra, "--record"]
        if pack == "chat_pack" and self.routed(app):
            arguments.append("--routed")
        if pack == "triage_pack" and measure_agents.triage_labelled(app):
            arguments.append("--labelled")
        try:
            call_command(*arguments, stdout=self.stdout, stderr=self.stderr)
        except CommandError as failure:
            self.stdout.write(f"stopped: {failure}")
            return "stopped"
        kept = (
            AgentMeasurement.objects.filter(application=app, pack=pack, created_at__gte=since)
            .exclude(pk__in=seen)
            .order_by("-created_at")
            .first()
        )
        if kept is None:
            return ""
        seen.add(kept.pk)
        return kept.verdict

    def routed(self, app):
        from platform_core.ai import routing_config
        from platform_core.models import AIConfiguration

        chat = AIConfiguration.objects.filter(application=app, purpose="chat").first()
        return chat is not None and routing_config(app, chat) is not None
