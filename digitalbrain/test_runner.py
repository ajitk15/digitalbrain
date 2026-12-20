"""The test runner: Django's own, minus machine-local credentials and services."""

import os
import re
import sys

from django.conf import settings
from django.test.runner import DiscoverRunner, ParallelTestSuite, _init_worker


def hermetic(settings_holder):
    # A test that wants the shared folder sets it with override_settings.
    settings_holder.CONNECTOR_SECRET_DIRECTORY = ""
    # Development offers an administrator a personal workspace, which changes what
    # the Overview draws; a test of the offer switches it on.
    settings_holder.PERSONAL_WORKSPACES = False
    # An operator's outside MCP servers would add tools to every run the suite pins.
    settings_holder.MCP_SERVERS = []
    # Local embeddings would switch Embeddings on for every application.
    settings_holder.LOCAL_EMBEDDINGS = {}
    # Tests mount made-up Claude credentials and patch the CLI adapter; one
    # that means the Messages API turns it on with override_settings.
    settings_holder.CLAUDE_MESSAGES_API = False
    # A developer's `claude_use_host_login` made a missing Claude credential
    # read as present, so tests that forgot to mount one passed here and failed
    # in CI. A test of the host login turns it on with override_settings.
    settings_holder.CLAUDE_USE_HOST_LOGIN = False
    # A developer's `[originals]` bucket must not receive test uploads; a test
    # of the bucket store names one with override_settings.
    settings_holder.ORIGINALS = {}
    # Development runs the services production does - Redis, a clamd, a
    # collector - and tests must not stream through, scan with or report to a
    # developer's. A test of any of them names it with override_settings.
    settings_holder.REDIS = {}
    settings_holder.OTEL = {}
    settings_holder.SHARED_STREAMS = False
    settings_holder.WEB_SERVER = "waitress"
    settings_holder.WEB_PROCESSES = 1
    # Development switches the agents' tools on; a test asks for the path it
    # means with override_settings, so the suite reads the same on every machine.
    settings_holder.CODE_FACTORY_AGENT_TOOLS = False
    settings_holder.CODE_FACTORY_REVISE = False
    settings_holder.SERVICEOPS_TRIAGE_AGENT_TOOLS = False
    settings_holder.CODE_REVIEW_AGENT_TOOLS = False
    settings_holder.CODE_DOCS_AGENT_TOOLS = False
    settings_holder.DOCUMENT_REVIEW_AGENT_TOOLS = False
    settings_holder.GAP_ANALYSIS_AGENT_TOOLS = False
    settings_holder.CLAUDE_MESSAGES_AGENTS = False
    settings_holder.CLAUDE_PROMPT_CACHING = False
    settings_holder.CONFIG = {
        key: value for key, value in settings_holder.CONFIG.items()
        if key not in {"clamd", "scanner", "redis", "otel", "originals", "web_server",
                       "web_processes"}
    }


def init_worker(*args, **kwargs):
    """A `--parallel` worker, which on Windows loads settings afresh.

    Spawned workers never run the runner's own `setup_test_environment`, so
    without this every one read the developer's shared connector folder.
    """
    _init_worker(*args, **kwargs)
    hermetic(settings)


class HermeticSuite(ParallelTestSuite):
    init_worker = init_worker


#: Skip reasons by the environment a test needs. A CI job names the ones it
#: provides in DIGITAL_BRAIN_FORBID_SKIPS, and a test that still skips for one
#: of them fails the run: a PostgreSQL job whose role, row-security or pgvector
#: tests all skipped used to go green, which proved nothing.
SKIP_CATEGORIES = {
    "postgres": re.compile(
        r"Only PostgreSQL|only on PostgreSQL|exist only on PostgreSQL|"
        r"runs only against PostgreSQL",
    ),
    "pgvector": re.compile(r"needs PostgreSQL with the pgvector"),
    "rowsecurity": re.compile(r"Row security is PostgreSQL"),
    "roles": re.compile(r"Roles are PostgreSQL"),
    "superuser": re.compile(r"needs the superuser"),
    "redis": re.compile(r"DIGITAL_BRAIN_TEST_REDIS"),
}


def forbidden_skips(skipped, categories):
    """[(test, reason, category)] for each skip in a category the job forbids."""
    found = []
    for test, reason in skipped:
        for name in categories:
            pattern = SKIP_CATEGORIES.get(name)
            if pattern is None:
                raise ValueError(f"Unknown skip category {name!r}: {sorted(SKIP_CATEGORIES)}")
            if pattern.search(str(reason)):
                found.append((test, reason, name))
    return found


def forbidden_categories():
    value = os.environ.get("DIGITAL_BRAIN_FORBID_SKIPS", "")
    return [name.strip() for name in value.split(",") if name.strip()]


def named_skips(skipped):
    """One line for each skipped test and why, in order: `OK (skipped=15)` says
    how many did not run, and a reader has to know which."""
    return sorted(
        f"SKIPPED {getattr(test, 'id', test.__str__)()}: {reason}" for test, reason in skipped
    )


def unpooled(databases):
    """Every connection closed when its request or thread is done with it.

    Served, a thread keeps its PostgreSQL connection for the next request. A
    test's thread that did would hold the test database open when the run ends
    and has to drop it.
    """
    for database in databases.values():
        database.update(CONN_MAX_AGE=0, CONN_HEALTH_CHECKS=False)


class HermeticRunner(DiscoverRunner):
    parallel_test_suite = HermeticSuite

    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        hermetic(settings)

    def setup_databases(self, **kwargs):
        from django.db import connections

        unpooled(connections.settings)
        return super().setup_databases(**kwargs)

    def suite_result(self, suite, result, **kwargs):
        failures = super().suite_result(suite, result, **kwargs)
        if os.environ.get("DIGITAL_BRAIN_LIST_SKIPS") == "1":
            for line in named_skips(result.skipped):
                sys.stderr.write(line + "\n")
        categories = forbidden_categories()
        if categories:
            refused = forbidden_skips(result.skipped, categories)
            for test, reason, name in refused:
                sys.stderr.write(f"FORBIDDEN SKIP [{name}] {test}: {reason}\n")
            if refused:
                sys.stderr.write(
                    f"{len(refused)} test(s) skipped for an environment this job "
                    f"provides (DIGITAL_BRAIN_FORBID_SKIPS={','.join(categories)}).\n"
                )
            failures += len(refused)
        return failures
