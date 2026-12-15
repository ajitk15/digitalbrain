"""The Jira permission refresh is bounded, resumable, fair and never widens access.

Workstream B of REVALIDATION_TRACKER.md (review section 7.2). The source system
is simulated: `jira_account` and `jira_can_browse` are replaced by counters, so
these tests prove the loop's arithmetic and safety, not Jira's throughput.
Set REVALIDATION_EVIDENCE to a folder to have the scale run write its figures.
"""

import json
import math
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from platform_core import permissions
from platform_core.models import (
    Application,
    ApplicationGrant,
    Connector,
    KnowledgeEntry,
    Organization,
    OrganizationMember,
    Portfolio,
    Product,
    User,
)

from .evidence import evidence_folder

SITE = "https://scale.atlassian.net"


class Jira:
    """Counts each kind of call; `deny` says which (issue, user id) pairs are refused."""

    def __init__(self, deny=(), fail=None):
        self.deny = set(deny)
        self.fail = fail  # (call number) -> exception to raise, or None
        self.issue_calls = 0
        self.lookups = 0

    def account(self, user, config, headers):
        self.lookups += 1
        return f"acc-{user.pk}"

    def browse(self, config, headers, key, account):
        self.issue_calls += 1
        if self.fail:
            failure = self.fail(self.issue_calls)
            if failure is not None:
                raise failure
        return (key, account.removeprefix("acc-")) not in self.deny


class Fixture(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("owner")
        org = Organization.objects.create(name="Scale")
        OrganizationMember.objects.create(organization=org, user=self.owner, is_admin=True)
        product = Product.objects.create(
            name="P", portfolio=Portfolio.objects.create(name="P", organization=org)
        )
        self.app = Application.objects.create(name="Board", product=product)
        ApplicationGrant.objects.create(application=self.app, user=self.owner, role="owner")
        self.connector = Connector.objects.create(
            application=self.app,
            kind="jira",
            name="Board",
            config={"base_url": SITE, "auth": "cloud", "account_email": "bot@example.com"},
            enforce_permissions=True,
        )

    def members(self, count):
        """`count` matched members in total, the owner included."""
        made = User.objects.bulk_create(
            [User(username=f"m{index}") for index in range(count - 1)]
        )
        ApplicationGrant.objects.bulk_create(
            [ApplicationGrant(application=self.app, user=user, role="viewer") for user in made]
        )
        return [self.owner, *made]

    def issues(self, count, start=0, checked_at=None):
        return KnowledgeEntry.objects.bulk_create(
            [
                KnowledgeEntry(
                    application=self.app,
                    author=self.owner,
                    title=f"K-{index}",
                    content=f"K-{index}",
                    digest=f"{index:064d}",
                    source=f"{SITE}/browse/K-{index}",
                    access_principals=[],
                    access_checked_at=checked_at,
                )
                for index in range(start, start + count)
            ]
        )

    def refresh(self, jira, now=None):
        with patch.object(permissions, "jira_account", jira.account), patch.object(
            permissions, "jira_can_browse", jira.browse
        ):
            before = jira.issue_calls
            result = permissions.sync_jira(self.connector, self.app, "token", now=now)
            self.connector.refresh_from_db()
            return result, jira.issue_calls - before


class BudgetAtScaleTests(Fixture):
    """10 to 2,001 matched members: never more than MAX_CHECKS issue calls a
    sync, every issue finishes, and the number of syncs is the arithmetic minimum."""

    SIZES = (10, 100, 500, 1000, 2000, 2001)
    ISSUES = 5

    def test_every_size_respects_the_budget_and_finishes(self):
        figures = []
        for size in self.SIZES:
            with self.subTest(members=size):
                KnowledgeEntry.objects.all().delete()
                ApplicationGrant.objects.exclude(user=self.owner).delete()
                User.objects.exclude(pk=self.owner.pk).delete()
                self.members(size)
                self.issues(self.ISSUES)
                jira = Jira()
                syncs, worst = 0, 0
                while KnowledgeEntry.objects.filter(access_checked_at__isnull=True).exists():
                    result, calls = self.refresh(jira)
                    syncs += 1
                    worst = max(worst, calls)
                    self.assertLessEqual(calls, permissions.MAX_CHECKS)
                    self.assertEqual(calls, result["asked"])
                    self.assertLess(syncs, 100, "no progress")
                expected = math.ceil(size * self.ISSUES / permissions.MAX_CHECKS)
                self.assertEqual(syncs, expected)
                self.assertEqual(jira.issue_calls, size * self.ISSUES)
                for entry in KnowledgeEntry.objects.all():
                    self.assertEqual(len(entry.access_principals), size)
                    self.assertIsNone(entry.access_progress)
                figures.append(
                    {
                        "matched_members": size,
                        "issues": self.ISSUES,
                        "syncs_to_complete": syncs,
                        "max_issue_calls_in_one_sync": worst,
                        "issue_calls": jira.issue_calls,
                        "identity_lookups": jira.lookups,
                        "retries": 0,
                        "budget": permissions.MAX_CHECKS,
                    }
                )
        folder = evidence_folder()
        if folder:
            Path(folder, "permission-refresh-scale.json").write_text(
                json.dumps(figures, indent=2), encoding="utf-8"
            )

    def test_retry_budget(self):
        self.members(10)
        self.issues(201)
        jira = Jira(fail=lambda n: ValidationError("temporary") if n == 2 else None)
        result, actual = self.refresh(jira)
        self.assertEqual(result["retries"], 1)
        self.assertLessEqual(actual, permissions.MAX_CHECKS)

    def test_before_the_change_2001_members_made_2001_calls_in_one_sync(self):
        """The defect, stated as the arithmetic of the loop it replaced: one
        whole issue was always allowed. Kept so the number is not forgotten."""
        self.members(2001)
        self.issues(1)
        result, calls = self.refresh(Jira())
        self.assertEqual(calls, permissions.MAX_CHECKS)
        self.assertEqual(result["checked"], 0)
        self.assertEqual(result["partial"], 1)


class CheckpointTests(Fixture):
    def setUp(self):
        super().setUp()
        self.people = self.members(4)
        self.ids = [str(person.pk) for person in self.people]

    def test_a_partial_check_is_never_published_and_resumes(self):
        (entry,) = self.issues(1)
        with patch.object(permissions, "MAX_CHECKS", 3):
            self.refresh(Jira())
        entry.refresh_from_db()
        self.assertEqual(entry.access_principals, [])  # nobody added yet
        self.assertIsNone(entry.access_checked_at)
        self.assertEqual(len(entry.access_progress["answers"]), 3)
        jira = Jira()
        with patch.object(permissions, "MAX_CHECKS", 3):
            _, calls = self.refresh(jira)
        self.assertEqual(calls, 1)  # only the one not yet asked
        entry.refresh_from_db()
        self.assertEqual(sorted(entry.access_principals), sorted(self.ids))
        self.assertIsNone(entry.access_progress)

    def test_a_check_is_dated_by_its_first_answer(self):
        """A check spread over two syncs is believed from when it began, so a
        slow refresh cannot extend access past EXPIRES_HOURS from its oldest answer."""
        (entry,) = self.issues(1)
        start = timezone.now() - timedelta(hours=2)
        with patch.object(permissions, "MAX_CHECKS", 2):
            self.refresh(Jira(), now=start)
            self.refresh(Jira())
        entry.refresh_from_db()
        self.assertEqual(entry.access_checked_at, start)

    def test_a_no_takes_effect_at_once(self):
        """A published list loses a member the moment Jira says no, mid-issue."""
        (entry,) = self.issues(1, checked_at=timezone.now() - timedelta(hours=30))
        KnowledgeEntry.objects.filter(pk=entry.pk).update(access_principals=self.ids)
        with patch.object(permissions, "MAX_CHECKS", 1):
            self.refresh(Jira(deny={("K-0", uid) for uid in self.ids}))
        entry.refresh_from_db()
        # One question asked, one "no" heard: that member is off the list now,
        # the three not yet asked keep their earlier answer until asked.
        self.assertEqual(len(entry.access_principals), 3)
        (asked,) = entry.access_progress["answers"]
        self.assertNotIn(asked, entry.access_principals)

    def test_a_membership_change_discards_the_checkpoint(self):
        (entry,) = self.issues(1)
        with patch.object(permissions, "MAX_CHECKS", 3):
            self.refresh(Jira())
        removed = self.people[-1]
        ApplicationGrant.objects.filter(user=removed).delete()
        jira = Jira()
        self.refresh(jira)
        self.assertEqual(jira.issue_calls, 3)  # everyone asked again
        entry.refresh_from_db()
        self.assertNotIn(str(removed.pk), entry.access_principals)
        self.assertEqual(len(entry.access_principals), 3)

    def test_a_stale_checkpoint_is_asked_again(self):
        (entry,) = self.issues(1)
        long_ago = timezone.now() - timedelta(hours=permissions.RECHECK_HOURS + 1)
        with patch.object(permissions, "MAX_CHECKS", 3):
            self.refresh(Jira(), now=long_ago)
        jira = Jira()
        self.refresh(jira)
        self.assertEqual(jira.issue_calls, 4)

    def test_a_later_finish_cannot_restore_revoked_access(self):
        """Worker 1 starts, worker 2 starts later and finishes first with a no;
        worker 1's older yes is refused when it finishes."""
        (entry,) = self.issues(1)
        early = timezone.now() - timedelta(minutes=30)
        with patch.object(permissions, "MAX_CHECKS", 3):
            self.refresh(Jira(), now=early)  # worker 1 part-way: three yeses
        stale_progress = KnowledgeEntry.objects.get(pk=entry.pk).access_progress
        denied = self.ids[0]
        KnowledgeEntry.objects.filter(pk=entry.pk).update(access_progress=None)
        self.refresh(Jira(deny={("K-0", denied)}))  # worker 2, later, complete
        entry.refresh_from_db()
        self.assertNotIn(denied, entry.access_principals)
        newer = entry.access_checked_at
        KnowledgeEntry.objects.filter(pk=entry.pk).update(access_progress=stale_progress)
        self.assertEqual(permissions.publish(entry.pk, self.ids, early), 0)
        entry.refresh_from_db()
        self.assertNotIn(denied, entry.access_principals)
        self.assertEqual(entry.access_checked_at, newer)


class FailureTests(Fixture):
    def setUp(self):
        super().setUp()
        self.members(3)

    def test_a_rate_limit_pauses_and_keeps_the_checkpoint(self):
        (entry,) = self.issues(1)

        def limited(call):
            if call == 2:
                failure = ValidationError("Jira: too many requests")
                failure.http_status = 429
                return failure
            return None

        result, _ = self.refresh(Jira(fail=limited))
        self.assertEqual(result["stopped"], "rate_limited")
        self.assertEqual(self.connector.permission_run["stopped"], "rate_limited")
        entry.refresh_from_db()
        self.assertEqual(len(entry.access_progress["answers"]), 1)
        self.assertIsNone(entry.access_checked_at)
        permissions.check_after_sync(self.connector, self.app, "token")  # refreshes figures

    def test_a_transient_failure_is_retried_once(self):
        self.issues(1)
        result, calls = self.refresh(
            Jira(fail=lambda call: ValidationError("blip") if call == 1 else None)
        )
        self.assertEqual(result["retries"], 1)
        self.assertEqual(result["checked"], 1)
        self.assertEqual(calls, 4)

    def test_a_failed_refresh_never_extends_expired_access(self):
        old = timezone.now() - timedelta(hours=permissions.EXPIRES_HOURS + 1)
        (entry,) = self.issues(1, checked_at=old)
        KnowledgeEntry.objects.filter(pk=entry.pk).update(
            access_principals=[str(self.owner.pk)]
        )
        with self.assertRaises(ValidationError):
            self.refresh(Jira(fail=lambda call: ValidationError("down")))
        self.connector.refresh_from_db()
        entry.refresh_from_db()
        self.assertEqual(entry.access_checked_at, old)
        self.assertFalse(permissions.permitted(entry, self.owner))
        self.assertEqual(self.connector.permission_run["stopped"], "error")


class FairnessTests(Fixture):
    def test_old_checks_progress_under_continuous_arrivals(self):
        """Each sync, more new issues arrive than the budget can check. Before,
        never-checked always went first and every old check starved until it
        expired. Taking turns gives the oldest at least half the budget."""
        self.members(10)
        old = timezone.now() - timedelta(hours=permissions.RECHECK_HOURS + 1)
        olds = self.issues(20, checked_at=old)
        start = 1000
        with patch.object(permissions, "MAX_CHECKS", 50):  # five issues a sync
            for _ in range(4):
                self.issues(10, start=start)  # ten new a sync: more than fits
                start += 10
                self.refresh(Jira())
        refreshed = KnowledgeEntry.objects.filter(
            pk__in=[entry.pk for entry in olds], access_checked_at__gt=old
        ).count()
        self.assertGreaterEqual(refreshed, 8)  # at least half of 4 x 5

    def test_the_backlog_reports_age_progress_and_completion(self):
        self.members(3)
        self.issues(2)
        with patch.object(permissions, "MAX_CHECKS", 4):
            self.refresh(Jira())
        figures = permissions.backlog(self.connector, self.app)
        self.assertEqual(figures["partial"], 1)
        self.assertIsNotNone(figures["oldest_pending"])
        self.assertEqual(figures["stopped"], "budget")
        self.assertIsNone(figures["last_completed"])
        self.refresh(Jira())
        figures = permissions.backlog(self.connector, self.app)
        self.assertEqual((figures["partial"], figures["due"]), (0, 0))
        self.assertIsNotNone(figures["last_completed"])


def refused(status, message="Jira: refused"):
    failure = ValidationError(message)
    failure.http_status = status
    return failure


class RetryChargingTests(Fixture):
    """Every call that leaves is charged, wherever in the budget a failure falls."""

    BUDGET = 20

    def setUp(self):
        super().setUp()
        self.members(4)

    def test_a_failure_on_any_call_of_the_budget_keeps_it(self):
        """First, middle and last attempt: the count of calls made never passes
        the budget, the tally equals it, and later syncs finish every issue once."""
        self.issues(12)
        for position in (1, 2, self.BUDGET // 2, self.BUDGET - 1, self.BUDGET):
            with self.subTest(fails_at=position), patch.object(
                permissions, "MAX_CHECKS", self.BUDGET
            ):
                KnowledgeEntry.objects.update(
                    access_checked_at=None, access_principals=[], access_progress=None
                )
                jira = Jira(fail=lambda n, at=position: ValidationError("x") if n == at else None)
                result, calls = self.refresh(jira)
                self.assertEqual(calls, self.BUDGET)
                self.assertEqual(result["asked"], calls)
                self.assertEqual(result["answered"], calls - 1)
                # On the last call there is no budget left to retry with.
                self.assertEqual(result["retries"], 0 if position == self.BUDGET else 1)
                for _ in range(5):
                    _, calls = self.refresh(jira)
                    self.assertLessEqual(calls, self.BUDGET)
                for entry in KnowledgeEntry.objects.all():
                    self.assertEqual(len(entry.access_principals), 4)
                    self.assertIsNone(entry.access_progress)
                # Every pair answered once, one attempt lost: nothing asked twice.
                self.assertEqual(jira.issue_calls, 12 * 4 + 1)

    def test_a_retry_the_budget_cannot_pay_for_publishes_nothing(self):
        (entry,) = self.issues(1)
        jira = Jira(fail=lambda n: ValidationError("x") if n == 4 else None)
        with patch.object(permissions, "MAX_CHECKS", 4):
            result, calls = self.refresh(jira)
        self.assertEqual((calls, result["stopped"]), (4, "budget"))
        entry.refresh_from_db()
        self.assertEqual(entry.access_principals, [])
        self.assertIsNone(entry.access_checked_at)
        self.assertEqual(len(entry.access_progress["answers"]), 3)  # only what was answered
        _, calls = self.refresh(jira)
        self.assertEqual(calls, 1)  # the unfinished pair, and nothing else
        entry.refresh_from_db()
        self.assertEqual(len(entry.access_principals), 4)

    def test_many_transient_failures_stay_inside_the_budget(self):
        self.issues(30)
        jira = Jira(fail=lambda n: ValidationError("x") if n % 3 == 0 else None)
        with patch.object(permissions, "MAX_CHECKS", self.BUDGET):
            for _ in range(15):
                result, calls = self.refresh(jira)
                self.assertLessEqual(calls, self.BUDGET)
                self.assertEqual(result["asked"], calls)
                # What was not answered failed: retried, or the budget's last call.
                self.assertIn(calls - result["answered"] - result["retries"], (0, 1))
        self.assertFalse(KnowledgeEntry.objects.filter(access_checked_at__isnull=True).exists())

    def test_every_size_with_failures_respects_the_budget_and_finishes(self):
        """B7 again, with a transient failure every hundredth call."""
        figures = []
        for size in BudgetAtScaleTests.SIZES:
            with self.subTest(members=size):
                KnowledgeEntry.objects.all().delete()
                ApplicationGrant.objects.exclude(user=self.owner).delete()
                User.objects.exclude(pk=self.owner.pk).delete()
                self.members(size)
                self.issues(5)
                jira = Jira(fail=lambda n: ValidationError("x") if n % 100 == 0 else None)
                syncs = worst = retries = answered = 0
                while KnowledgeEntry.objects.filter(access_checked_at__isnull=True).exists():
                    result, calls = self.refresh(jira)
                    syncs, worst = syncs + 1, max(worst, calls)
                    retries, answered = retries + result["retries"], answered + result["answered"]
                    self.assertEqual(calls, result["asked"])
                    self.assertLessEqual(calls, permissions.MAX_CHECKS)
                    self.assertLess(syncs, 100, "no progress")
                self.assertEqual(answered, size * 5)
                for entry in KnowledgeEntry.objects.all():
                    self.assertEqual(len(entry.access_principals), size)
                figures.append(
                    {
                        "matched_members": size,
                        "issues": 5,
                        "syncs_to_complete": syncs,
                        "max_issue_calls_in_one_sync": worst,
                        "logical_checks": answered,
                        "provider_attempts": jira.issue_calls,
                        "retries": retries,
                        "identity_lookups": jira.lookups,
                        "budget": permissions.MAX_CHECKS,
                    }
                )
        folder = evidence_folder()
        if folder:
            Path(folder, "permission-refresh-retries.json").write_text(
                json.dumps(figures, indent=2), encoding="utf-8"
            )


class OneBadIssueTests(Fixture):
    """An issue Jira cannot answer for costs itself, never the rest of the board."""

    def setUp(self):
        super().setUp()
        self.members(3)

    def jira(self, bad, status):
        jira = Jira()
        browse = jira.browse

        def answer(config, headers, key, account):
            if key in bad:
                jira.issue_calls += 1
                raise refused(status) if status else ValidationError("Jira: unreadable")
            return browse(config, headers, key, account)

        jira.browse = answer
        return jira

    def test_a_deleted_issue_does_not_block_the_others(self):
        """It is first in the queue, and used to end every refresh there: the
        rest expired and closed to everyone, for good."""
        for status in (404, 410, 400, None):
            with self.subTest(status=status):
                KnowledgeEntry.objects.all().delete()
                self.issues(6)
                result, _ = self.refresh(self.jira({"K-0"}, status))
                self.assertEqual(result["checked"], 5)
                self.assertEqual(result["failed"], 1)
                bad = KnowledgeEntry.objects.get(title="K-0")
                self.assertEqual(bad.access_principals, [])
                self.assertIsNone(bad.access_checked_at)
                self.assertNotIn("completed", self.connector.permission_run)
                figures = permissions.backlog(self.connector, self.app)
                self.assertEqual((figures["failed"], figures["partial"]), (1, 0))

    def test_failing_issues_take_turns_and_open_once_they_answer(self):
        self.issues(8)
        bad = {f"K-{index}" for index in range(5)}
        with patch.object(permissions, "MAX_CHECKS", 9):
            for _ in range(3):
                self.refresh(self.jira(bad, 404))
            good = KnowledgeEntry.objects.filter(access_checked_at__isnull=False)
            self.assertEqual({entry.title for entry in good}, {"K-5", "K-6", "K-7"})
            for _ in range(3):
                self.refresh(Jira())
        self.assertFalse(KnowledgeEntry.objects.filter(access_checked_at__isnull=True).exists())

    def test_an_outage_stops_after_a_few_issues_not_the_whole_budget(self):
        self.issues(50)
        jira = Jira(fail=lambda n: ValidationError("Jira: not reachable"))
        with self.assertRaises(ValidationError):
            self.refresh(jira)
        self.assertLessEqual(jira.issue_calls, 2 * permissions.MAX_FAILURES)
        self.connector.refresh_from_db()
        self.assertEqual(self.connector.permission_run["stopped"], "error")

    def test_a_refused_credential_stops_at_once(self):
        self.issues(5)
        jira = Jira(fail=lambda n: refused(401))
        with self.assertRaises(ValidationError):
            self.refresh(jira)
        self.assertEqual(jira.issue_calls, 1)

    def test_the_connector_says_some_could_not_be_checked(self):
        self.issues(3)
        with patch.object(permissions, "jira_account", Jira().account), patch.object(
            permissions, "jira_can_browse", self.jira({"K-0"}, 404).browse
        ):
            permissions.check_after_sync(self.connector, self.app, "token")
        self.connector.refresh_from_db()
        self.assertIn("1 issue could not be checked", self.connector.last_error)


class LargeMembershipTests(Fixture):
    def test_more_members_than_the_budget_finish_on_a_daily_schedule(self):
        """Every checkpoint is a day old by the next daily import. It was always
        too old to carry on, so such an issue was asked again from the start each
        day and never published. It still dates from its first answer."""
        self.members(5)
        (entry,) = self.issues(1)
        first = timezone.now() - timedelta(hours=26)
        with patch.object(permissions, "MAX_CHECKS", 3):
            self.refresh(Jira(), now=first)
            _, calls = self.refresh(Jira())
        self.assertEqual(calls, 2)
        entry.refresh_from_db()
        self.assertEqual(len(entry.access_principals), 5)
        self.assertEqual(entry.access_checked_at, first)

    def test_answers_past_the_expiry_are_never_carried_on(self):
        self.members(5)
        (entry,) = self.issues(1)
        first = timezone.now() - timedelta(hours=permissions.EXPIRES_HOURS + 1)
        with patch.object(permissions, "MAX_CHECKS", 3):
            self.refresh(Jira(), now=first)
            _, calls = self.refresh(Jira())
        self.assertEqual(calls, 3)
        entry.refresh_from_db()
        self.assertIsNone(entry.access_checked_at)


class OverlapTests(Fixture):
    """One refresh of a board at a time; a worker that lost its turn writes nothing."""

    def setUp(self):
        super().setUp()
        self.people = self.members(3)
        self.ids = [str(person.pk) for person in self.people]

    def test_a_second_worker_asks_nothing_while_one_runs(self):
        self.issues(2)
        second = {}
        jira = Jira()
        browse = jira.browse

        def answer(config, headers, key, account):
            if not second:
                second["result"] = None
                second["result"] = permissions.sync_jira(self.connector, self.app, "token")
            return browse(config, headers, key, account)

        jira.browse = answer
        result, calls = self.refresh(jira)
        self.assertEqual(second["result"]["stopped"], "busy")
        self.assertEqual(second["result"]["asked"], 0)
        self.assertEqual((calls, result["checked"]), (6, 2))
        # Finished: the next one may start.
        self.assertEqual(self.refresh(Jira())[0]["stopped"], "")

    def test_a_worker_that_lost_its_lease_cannot_restore_access(self):
        """It stalls; another worker takes over and hears "no"; it wakes with the
        older "yes" and must not publish it - nor overwrite the run's figures."""
        (entry,) = self.issues(1)
        denied = self.ids[0]
        jira, taken = Jira(), []
        browse = jira.browse

        def answer(config, headers, key, account):
            said = browse(config, headers, key, account)
            if jira.issue_calls == 3 and not taken:
                taken.append(True)
                later = timezone.now() + timedelta(seconds=permissions.LEASE_SECONDS + 1)
                with patch.object(permissions, "clock", return_value=later), patch.object(
                    permissions, "jira_can_browse", Jira(deny={("K-0", denied)}).browse
                ):
                    # Dated earlier than the stalled run, so the date alone
                    # would let the older answers through.
                    permissions.sync_jira(
                        self.connector, self.app, "token", now=timezone.now() - timedelta(hours=1)
                    )
            return said

        jira.browse = answer
        result, _ = self.refresh(jira)
        self.assertEqual(result["stopped"], "superseded")
        entry.refresh_from_db()
        self.assertNotIn(denied, entry.access_principals)
        self.assertEqual(len(entry.access_principals), 2)
        self.assertEqual(self.connector.permission_run["checked"], 1)

    def test_a_dead_workers_lease_runs_out(self):
        self.issues(1)
        with self.assertRaises(KeyboardInterrupt), patch.object(
            permissions, "release", lambda *a, **k: None
        ):
            self.refresh(Jira(fail=lambda n: KeyboardInterrupt()))
        self.assertEqual(self.refresh(Jira())[0]["stopped"], "busy")
        later = timezone.now() + timedelta(seconds=permissions.LEASE_SECONDS + 1)
        with patch.object(permissions, "clock", return_value=later):
            self.assertEqual(self.refresh(Jira())[0]["checked"], 1)

    def test_two_connectors_on_one_site_do_not_overlap(self):
        self.issues(1)
        other = Connector.objects.create(
            application=self.app,
            kind="jira",
            name="Other filter",
            config=self.connector.config,
            enforce_permissions=True,
        )
        self.assertIsNotNone(permissions.claim(other))
        self.assertEqual(self.refresh(Jira())[0]["stopped"], "busy")

    def test_enforcement_switched_off_mid_run_is_not_undone(self):
        (entry,) = self.issues(1)

        def off(call):
            if call == 2:
                Connector.objects.filter(pk=self.connector.pk).update(enforce_permissions=False)
                permissions.enforce(self.connector, self.app, False)
            return None

        result, _ = self.refresh(Jira(fail=off))
        self.assertEqual(result["stopped"], "superseded")
        entry.refresh_from_db()
        self.assertIsNone(entry.access_principals)

    def test_a_restart_keeps_the_answers_of_a_large_issue(self):
        """A worker killed mid-issue loses at most CHECKPOINT_EVERY answers."""
        (entry,) = self.issues(1)
        with patch.object(permissions, "CHECKPOINT_EVERY", 2), self.assertRaises(
            KeyboardInterrupt
        ):
            self.refresh(Jira(fail=lambda n: KeyboardInterrupt() if n == 3 else None))
        entry.refresh_from_db()
        self.assertEqual(len(entry.access_progress["answers"]), 2)
        self.assertIsNone(entry.access_checked_at)
        self.assertEqual(self.refresh(Jira())[1], 1)


class LookupTests(Fixture):
    def test_a_rate_limit_while_matching_members_pauses_too(self):
        self.members(3)
        self.issues(1)
        jira = Jira()

        def account(user, config, headers):
            jira.lookups += 1
            raise refused(429)

        jira.account = account
        result, calls = self.refresh(jira)
        self.assertEqual((result["stopped"], calls, jira.lookups), ("rate_limited", 0, 1))

    def test_a_member_already_matched_costs_no_lookup(self):
        from platform_core.models import ExternalIdentity

        self.members(3)
        self.issues(1)
        ExternalIdentity.objects.create(
            user=self.owner,
            system="jira",
            site=SITE,
            account=f"acc-{self.owner.pk}",
            method="email",
        )
        jira = Jira()
        result, _ = self.refresh(jira)
        self.assertEqual((result["lookups"], jira.lookups), (2, 2))
        self.assertEqual(result["checked"], 1)


class CapacityTests(Fixture):
    def test_the_backlog_says_how_many_imports_it_needs(self):
        self.members(10)
        self.issues(5)
        with patch.object(permissions, "MAX_CHECKS", 20):
            self.refresh(Jira())  # two issues done, three due
            Connector.objects.filter(pk=self.connector.pk).update(sync_interval_minutes=1440)
            self.connector.refresh_from_db()
            figures = permissions.backlog(self.connector, self.app)
            self.assertEqual(figures["due"], 3)
            self.assertEqual(figures["imports_needed"], 2)
            self.assertFalse(figures["cannot_keep_up"])
            self.issues(60, start=100)
            figures = permissions.backlog(self.connector, self.app)
            self.assertTrue(figures["cannot_keep_up"])  # 32 daily imports, believed 3 days
