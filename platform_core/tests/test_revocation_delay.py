"""How long somebody Jira removed goes on reading, whatever Jira does (tracker B9, B12).

The data owner is asked to agree a maximum, and only the windows were known. Here the
real refresh runs an import an hour over a simulated board and a simulated clock: it
settles, one member is taken off every issue, and each issue is watched until that
person can no longer open it. It proves the platform's own part - no network, no
throughput of a real Jira, which is B10.

Set REVALIDATION_EVIDENCE to a folder to keep the figures.
"""

import json
import statistics
from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.utils import timezone

from platform_core import permissions
from platform_core.models import ApplicationGrant, KnowledgeEntry, User

from .evidence import evidence_folder
from .test_permission_refresh import Fixture, Jira

ISSUES, MEMBERS = 40, 10
#: Long enough for the first checks to be due again, and then for the last to expire.
SETTLE = 96


def refusal(status):
    failure = ValidationError("Simulated.")
    failure.http_status = status
    return failure


#: What Jira does, and how many questions one import may ask (of 400 for the board).
SCENARIOS = {
    "every record checked by one import": {"budget": 400},
    "backlog: twelve imports to check every record": {"budget": 34},
    "backlog: longer than access is believed": {"budget": 5},
    "slowed down after 30 questions an import": {"budget": 400, "slow_after": 30},
    "every fourth question fails and is asked again": {"budget": 400, "flaky": True},
    "no answer from the moment of removal": {"budget": 400, "outage": True},
}


class RevocationDelayTests(Fixture):
    def delays(self, recheck, expires, budget, slow_after=None, flaky=False, outage=False):
        """(hours each issue stayed open to the removed member, what was asked)."""
        people = self.members(MEMBERS)
        issues = self.issues(ISSUES)
        gone, begin = people[-1], timezone.now() - timedelta(days=30)
        removed = begin + timedelta(hours=SETTLE + 0.5)
        jira, state = Jira(), {"asked": 0, "down": False}

        def fail(_):
            state["asked"] += 1
            if state["down"]:
                return refusal(None)
            if slow_after and state["asked"] > slow_after:
                return refusal(429)
            return refusal(500) if flaky and state["asked"] % 4 == 0 else None

        jira.fail = fail
        open_until, figures = {}, {"requests": 0, "retries": 0, "imports": 0, "failed_imports": 0}
        with patch.multiple(permissions, MAX_CHECKS=budget, RECHECK_HOURS=recheck,
                            EXPIRES_HOURS=expires):
            for hour in range(SETTLE + expires + recheck + 2):
                now = begin + timedelta(hours=hour)
                if now > removed:
                    jira.deny = {(issue.title, str(gone.pk)) for issue in issues}
                    state["down"] = outage
                state["asked"] = 0
                before, figures["imports"] = jira.issue_calls, figures["imports"] + 1
                try:
                    result, _ = self.refresh(jira, now=now)
                    figures["retries"] += result["retries"]
                except ValidationError:
                    figures["failed_imports"] += 1
                figures["requests"] += jira.issue_calls - before
                self.assertLessEqual(jira.issue_calls - before, budget)
                for entry in KnowledgeEntry.objects.filter(application=self.app).only(
                    "pk", "title", *permissions.FIELDS
                ):
                    if permissions.permitted(entry, gone, now):
                        # Until the next import, or until the check is too old - if that
                        # is still to come: open past it is open, whatever the window says.
                        ends = entry.access_checked_at + timedelta(hours=expires)
                        following = now + timedelta(hours=1)
                        open_until[entry.title] = (
                            min(following, ends) if ends > now else following)
        hours = [
            max(0, (open_until[issue.title] - removed).total_seconds() / 3600)
            for issue in issues if issue.title in open_until
        ]
        return hours, figures

    def test_the_agreed_maximum_holds_whatever_jira_does(self):
        kept = []
        for recheck, expires in ((24, 72), (12, 24), (4, 12)):
            for name, scenario in SCENARIOS.items():
                with self.subTest(scenario=name, recheck=recheck, expires=expires):
                    KnowledgeEntry.objects.all().delete()
                    ApplicationGrant.objects.exclude(user=self.owner).delete()
                    User.objects.exclude(pk=self.owner.pk).delete()
                    hours, asked = self.delays(recheck, expires, **scenario)
                    self.assertTrue(hours, "Nobody could open anything, so nothing was measured.")
                    self.assertLessEqual(max(hours), expires)
                    if scenario == {"budget": 400}:
                        # A Jira that answers closes it at the next check, not at the expiry.
                        self.assertLessEqual(max(hours), recheck + 1)
                    kept.append({
                        "scenario": name, "recheck_hours": recheck, "expires_hours": expires,
                        "issues_open_to_them_before": len(hours),
                        "delay_hours": {"median": round(statistics.median(hours), 1),
                                        "longest": round(max(hours), 1)},
                        **asked,
                    })
        if folder := evidence_folder():
            (folder / "B12-revocation-delay.json").write_text(json.dumps({
                "what": "Hours an issue stayed open to somebody Jira had removed from it. The "
                        "platform's own refresh, an import an hour, simulated Jira and clock.",
                "board": {"issues": ISSUES, "members": MEMBERS, "questions": ISSUES * MEMBERS},
                "runs": kept,
            }, indent=1), encoding="utf-8")
