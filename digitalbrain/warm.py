"""What a web process loads before it takes its first request (tracker G9).

Django loads the URL configuration - every view, and what each imports - and
compiles a template when a request first needs it. A process that started
listening first took its first seconds' requests all at once, each waiting for
the same imports: after a restart under load, pages took seconds until the
backlog cleared. So a server loads them, then listens.

It never stops a server starting: what cannot be loaded here is logged, and is
loaded, or fails, when a request asks for it, as before.
"""

import importlib
import logging
import pkgutil
import time
from pathlib import Path

logger = logging.getLogger(__name__)

#: Not loaded: no page needs them. The two Claude adapters bring a provider's
#: whole SDK, which the first paid call loads - seconds, in front of a call
#: that itself takes seconds.
SKIPPED = {"claude_agents", "claude_messages", "management", "migrations", "tests"}


def steps():
    """(what, how) for each thing a page would otherwise load while somebody waits."""
    from django.template import engines
    from django.urls import get_resolver, reverse

    import platform_core

    yield "urls", lambda: (get_resolver().url_patterns, reverse("login"))
    for module in pkgutil.iter_modules(platform_core.__path__):
        if module.name not in SKIPPED and not module.name.startswith("load_"):
            name = f"platform_core.{module.name}"
            yield name, lambda name=name: importlib.import_module(name)
    engine = engines["django"]
    for folder in engine.dirs:
        for path in sorted(Path(folder).rglob("*.html")):
            name = path.relative_to(folder).as_posix()
            yield name, lambda name=name: engine.get_template(name)


def warm():
    """Load them all; returns how many could not be."""
    began, failed, loaded = time.monotonic(), 0, 0
    for name, load in steps():
        try:
            load()
            loaded += 1
        except Exception as failure:
            failed += 1
            logger.warning(
                "warm_failed",
                extra={"event": "warm_failed", "step": name,
                       "exception_type": type(failure).__name__},
            )
    logger.info("warmed", extra={
        "event": "warmed", "loaded": loaded, "failed": failed,
        "seconds": round(time.monotonic() - began, 2),
    })
    return failed
