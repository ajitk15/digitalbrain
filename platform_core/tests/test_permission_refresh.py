"""The Jira permission refresh is bounded, resumable, fair and never widens access.

Workstream B of REVALIDATION_TRACKER.md (review section 7.2). The source system
is simulated: `jira_account` and `jira_can_browse` are replaced by counters, so
these tests prove the loop's arithmetic and safety, not Jira's throughput.
Set REVALIDATION_EVIDENCE to a folder to have the scale run write its figures.
"""

import json
import math
import os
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
        folder = os.environ.get("REVALIDATION_EVIDENCE")
        if folder:
            Path(folder, "permission-refresh-scale.json").write_text(
                json.dumps(figures, indent=2), encoding="utf-8"
            )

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
