"""One of several web processes under `scripts/serve.py` (`web_processes` in the configuration).

The supervisor starts each with `digitalbrain.web_process:application`, a name
rather than an object, because a web process is a fresh interpreter: it loads
Django itself, shares nothing with the others but the listening socket, and
reaches them through the database and Redis as a replica in another container
does. It runs no background lane; the supervisor does.
"""

import multiprocessing
import os
import threading

from .wsgi import application as _pages  # noqa: F401  Django is loaded before anything uses it.

#: How the supervisor tells each web process which proxy it was told to trust.
TRUSTED_PROXY = "DIGITAL_BRAIN_TRUSTED_PROXY"


def follow(parent, leave=os._exit):
    """End this process when the supervisor is gone without having ended it.

    Stopping the supervisor normally stops these first, each finishing what it
    is answering. Killed outright - as Windows ends a process - it cannot, and
    they would go on serving the old code from the port it was using.
    """

    def wait():
        parent.join()
        leave(1)

    thread = threading.Thread(target=wait, name="follow-supervisor", daemon=True)
    thread.start()
    return thread


def application():
    from django.conf import settings

    from .servers import uvicorn_application
    from .warm import warm

    parent = multiprocessing.parent_process()
    if parent is not None:
        follow(parent)
    warm()
    return uvicorn_application(
        trusted_proxy=os.environ.get(TRUSTED_PROXY, ""), processes=settings.WEB_PROCESSES
    )
