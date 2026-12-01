"""Build ground-truth replay cases from history (free: calls no model).

    manage.py replay_mine --repo owner/name --keys "CARE-\\d+" --app <application id> \\
        --out benchmarks/replay-<name>.json
    manage.py replay_mine --from-git 9300775 --key CARE-401 [--app <application id>] \\
        --kind both --out benchmarks/replay-pack.json

From GitHub: every merged pull request among the newest closed ones (`--pages` of
a hundred, at most `github_history.MAX_PAGES`) whose title, branch or body names a
ticket key `--keys` matches, and whose ticket the application imported, becomes a
case - its files read at the pull request's base and merge commit, through
`github_history` (read-only, the application's GitHub credential if one is set).
From this repository: one commit, its CarePath files mapped to where CarePath
lives today, the ticket from `--app`'s import or else from the repository's own
Jira export read as the connector reads it.

The ticket's imported Type line chooses the kind - a Bug is a fix (code review),
anything else a story (gap analysis) - unless `--kind` says otherwise. Labels are
worked out from the change by rule (`replay_pack.labels`). Cases are added to
`--out`, replacing any with the same key. See `platform_core/replay_pack.py`.
"""

import re
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from platform_core import github_history, replay_pack
from platform_core.models import Application


class Command(BaseCommand):
    help = "Build ground-truth replay cases from merged pull requests or a commit (free)."

    def add_arguments(self, parser):
        parser.add_argument("--repo", help="owner/name on GitHub")
        parser.add_argument("--keys", help="A regular expression matching ticket keys")
        parser.add_argument("--pages", type=int, default=github_history.MAX_PAGES,
                            help="Pages of closed pull requests to read (100 a page)")
        parser.add_argument("--from-git", dest="commit", help="A commit of this repository")
        parser.add_argument("--key", help="The ticket the commit closed (with --from-git)")
        parser.add_argument("--app", help="Application id whose imported tickets are read")
        parser.add_argument("--kind", choices=("auto", "story", "fix", "both"), default="auto",
                            help="auto: the ticket's Type line (Bug is a fix)")
        parser.add_argument("--out", required=True, help="The pack file to add cases to")
        parser.add_argument("--repository-label", default="documentation/demo/carepath",
                            help="What the case paths are relative to, for the pack's readers")

    def handle(self, *args, **options):
        app = None
        if options["app"]:
            app = Application.objects.filter(pk=options["app"]).first()
            if app is None:
                raise CommandError("No such application.")
        out = Path(options["out"])
        try:
            existing = replay_pack.load_pack(out)["cases"] if out.is_file() else {}
            if options["commit"]:
                found = self.from_git(app, options)
                label = options["repository_label"]
            elif options["repo"] and options["keys"] and app is not None:
                found = self.from_github(app, options)
                label = options["repo"]
            else:
                raise CommandError(
                    "Name --repo, --keys and --app, or --from-git and --key."
                )
        except (ValidationError, re.error) as failure:
            raise CommandError(" ".join(getattr(failure, "messages", [str(failure)]))) from None
        existing.update(found)
        pack = replay_pack.write_pack(out, existing, label)
        for key, case in found.items():
            expect = case["expect"]
            self.stdout.write(
                f"{key}: {len(expect['paths'])} file(s), symbols {expect['symbols']}, "
                f"identifiers {expect['identifiers']}"
            )
        self.stdout.write(f"{len(found)} case(s) written; {pack['about']}")

    def kinds(self, options, ticket):
        chosen = options["kind"]
        if chosen == "both":
            return ("story", "fix")
        return (replay_pack.kind_of(ticket["text"]),) if chosen == "auto" else (chosen,)

    def from_git(self, app, options):
        key = options["key"]
        if not key:
            raise CommandError("Name the ticket the commit closed with --key.")
        ticket = (replay_pack.application_ticket(app, key) if app
                  else replay_pack.repository_ticket(key))
        if ticket is None:
            raise CommandError(f"No imported ticket is titled {key}.")
        files, parent, sha = replay_pack.git_case(options["commit"])
        return {
            replay_pack.case_key(kind, key, sha): replay_pack.make_case(
                kind, ticket, files, parent, sha, f"git:{sha}"
            )
            for kind in self.kinds(options, ticket)
        }

    def from_github(self, app, options):
        from platform_core.link_sources import github_token

        repository = options["repo"]
        token = github_token(app)
        pulls, complete = github_history.merged_pulls(repository, token, options["pages"])
        self.stdout.write(
            f"{len(pulls)} merged pull request(s) read"
            + ("" if complete else f", the newest {options['pages']} page(s) only")
        )
        found = {}
        for pull in pulls:
            for key in github_history.keys_in(pull, options["keys"]):
                ticket = replay_pack.application_ticket(app, key)
                if ticket is None:
                    continue
                files, base, merged = github_history.case_files(repository, pull, token)
                if not files:
                    continue
                for kind in self.kinds(options, ticket):
                    found[replay_pack.case_key(kind, key, merged)] = replay_pack.make_case(
                        kind, ticket, files, base, merged,
                        f"github:{repository}#{pull['number']}",
                    )
        return found
