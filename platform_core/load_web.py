"""The web processes of `manage.py load_mixed --processes N`.

Each is what `digitalbrain/web_process.py` is in a deployment - a fresh
interpreter serving the same application with the same options from a shared
listening socket - with the load test's two stand-ins put in before the
application is made, because a patch in the parent does not reach it. The
parent keeps what the supervisor keeps: the background lanes.
"""

import multiprocessing
import threading
from contextlib import ExitStack, contextmanager

#: Seconds a web process may take to load the application and listen.
START_SECONDS = 60


def serve(spec, listener, ready, stop):
    """One web process, until `stop` is set or the parent is gone."""
    from django.conf import settings

    settings.DATABASES["default"].update(spec["database"])
    settings.REDIS = spec["redis"]
    import django

    django.setup()
    import uvicorn

    from digitalbrain import servers
    from digitalbrain.warm import warm
    from digitalbrain.web_process import follow

    from . import load_probe, load_streams

    follow(multiprocessing.parent_process())
    with ExitStack() as stack:
        for context in load_streams.stand_ins(spec["answer_seconds"]):
            stack.enter_context(context)
        probe = load_probe.Probe(spec["probe"], f"web-{spec['number']}")
        stack.enter_context(probe.watching())
        stack.enter_context(load_streams.quiet())
        warm()
        instance = uvicorn.Server(uvicorn.Config(
            load_streams.probed(probe, spec["processes"]),
            # Said as the supervisor says it: on Windows it chooses an event
            # loop that can share a listening socket, which the default cannot.
            workers=spec["processes"], **servers.uvicorn_options()
        ))

        def ending():
            while not instance.started:
                if stop.wait(0.05):
                    return
            ready.set()
            stop.wait()
            instance.should_exit = True

        threading.Thread(target=ending, daemon=True, name="load-web-end").start()
        instance.run(sockets=[listener])


@contextmanager
def running(processes, database, redis, answer_seconds, probe):
    """`processes` web processes on one free local port. Yields the port."""
    import socket

    listener = socket.create_server(("127.0.0.1", 0), backlog=2048)
    spawn = multiprocessing.get_context("spawn")
    stop, started = spawn.Event(), []
    try:
        for number in range(processes):
            ready = spawn.Event()
            process = spawn.Process(target=serve, daemon=True, name=f"load-web-{number}", args=(
                {"database": database, "redis": redis, "answer_seconds": answer_seconds,
                 "probe": str(probe), "processes": processes, "number": number},
                listener, ready, stop,
            ))
            process.start()
            started.append((process, ready))
        for process, ready in started:
            if not ready.wait(START_SECONDS):
                raise RuntimeError(f"{process.name} did not start (exit {process.exitcode}).")
        yield listener.getsockname()[1]
    finally:
        stop.set()
        for process, _ in started:
            process.join(20)
            if process.is_alive():
                process.kill()
        listener.close()
