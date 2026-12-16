"""Keeping several web processes up, and saying so when one ends (tracker G11).

uvicorn's own supervisor replaces a web process that ends and says it at INFO,
which this platform's log does not write: one ended by a memory limit took the
answers it was writing with it and left no line anywhere. A process that cannot
start at all was started again for ever - about 180 of them, when it was tried,
before it was stopped by hand - by a server that looked up and answered nobody.
And it waits on each in turn, for a minute: while one said nothing, another that
had ended was not seen, and a stop was not heard.

So here: none is waited on, and each one that ends is replaced and logged. One that
ends before it ever served is tried again too, a little later each time, because a
machine short of memory does refuse one now and then - Windows ended some with
0xC0000142, "could not initialise", with every core taken twice over. But
`FAILED_STARTS` of them with none serving is not bad luck: the server stops with a
failing code, so whatever runs it - Docker, a service manager, a person - is told
rather than left with a listener nobody answers.

A stop is told to each over its own pipe on Windows. uvicorn sends Ctrl+Break to
the process's number, but a console takes that for the number of a *group*: one
still running never heard it, and for one that had just ended Windows sent it to
everything sharing the console - the terminal, and the program that started this.

And there they start listening one at a time. Windows needs the shared socket
duplicated for each, and a duplicate made just before another listened is then
refused its own listen (error 10022): in 3 of 40 starts of two small processes,
and in one pair in three made to do it at the same instant
(`revalidation/tools/listen_race.py`).
"""

import logging
import os
import pickle
import time
from multiprocessing import get_context

import uvicorn
from uvicorn.config import STARTUP_FAILURE
from uvicorn.server import Server
from uvicorn.supervisors import Multiprocess
from uvicorn.supervisors.multiprocess import Process

from .servers import HEALTHCHECK_SECONDS, uvicorn_options

logger = logging.getLogger(__name__)

#: How many may end before serving, with none serving, before the server stops.
#: Each is tried again a second later than the last: fifteen seconds in all.
FAILED_STARTS = 6
WINDOWS = os.name == "nt"
STOP = b"stop"
#: Seconds after a stop before a process that has not ended is ended. Its own
#: limit on finishing what it answers (`timeout_graceful_shutdown`) comes first.
STOP_SECONDS = 30
#: Listening takes milliseconds. One that ended during its turn never gives it
#: up, so the next goes ahead after this rather than never.
TURN_SECONDS = 10


class TakesTurns(Server):
    """uvicorn's, listening only while no other of these processes is starting to."""

    def __init__(self, config, turn):
        super().__init__(config)
        self.turn = turn

    async def startup(self, sockets=None):
        mine = self.turn.acquire(timeout=TURN_SECONDS)
        try:
            await super().startup(sockets=sockets)
        finally:
            if mine:
                self.turn.release()


class WebProcess(Process):
    """uvicorn's, but stopped without its console and listening in its turn on Windows."""

    def __init__(self, config, sockets, turn=None):
        super().__init__(config, sockets)
        self.turn = turn

    @property
    def server(self):
        if self._server is None and self.turn is not None:
            self._server = TakesTurns(self.config, self.turn)
        return super().server

    def pong(self):
        if self.child_conn.recv() == STOP:
            # What its own answer to a signal does: finish, then leave.
            self.server.should_exit = True
        else:
            self.child_conn.send(self.server.started)

    def terminate(self):
        if not WINDOWS:
            return super().terminate()
        if self.process.exitcode is None:
            try:
                self.parent_conn.send(STOP)
            except OSError:
                self.process.kill()

    def join(self):
        self.process.join(STOP_SECONDS)
        if self.process.exitcode is None:
            logger.warning("web_process_killed", extra={"event": "web_process_killed"})
            self.process.kill()
            self.process.join()


class Supervisor(Multiprocess):
    def __init__(self, config, sockets):
        super().__init__(config, sockets)
        #: The web processes that have said they are serving.
        self.serving = set()
        #: When each was asked whether it is well, until it answers.
        self.asked = {}
        self.failed_starts = 0
        self.failed = False
        self.turn = get_context("spawn").Lock() if WINDOWS else None

    def well(self, process):
        """Whether it answers, or has not yet had `HEALTHCHECK_SECONDS` to. Never waits."""
        now = time.monotonic()
        try:
            if process not in self.asked:
                process.parent_conn.send(b"ping")
                self.asked[process] = now
            if process.parent_conn.poll():
                del self.asked[process]
                if process.parent_conn.recv():
                    self.serving.add(process)
                    self.failed_starts = 0
                return True
        except (OSError, EOFError, pickle.UnpicklingError):
            return False
        return now - self.asked[process] < self.config.timeout_worker_healthcheck

    def keep_subprocess_alive(self):
        for place, process in enumerate(self.processes):
            if self.should_exit.is_set():
                return
            ended = not process.process.is_alive()
            if not ended and self.well(process):
                continue
            served = process in self.serving
            self.serving.discard(process)
            self.asked.pop(process, None)
            process.kill()
            process.join()
            about = {"exit_code": process.exitcode,
                     "failure_kind": "ended" if ended else "not_answering"}
            if ended and not served and not self.serving:
                self.failed_starts += 1
                # uvicorn's own code says the application itself would not start.
                if process.exitcode == STARTUP_FAILURE or self.failed_starts >= FAILED_STARTS:
                    logger.error("web_process_failed_to_start", extra={
                        "event": "web_process_failed_to_start",
                        "count": self.failed_starts, **about})
                    self.give_up()
                    return
            logger.warning("web_process_replaced",
                           extra={"event": "web_process_replaced", **about})
            if not served:
                self.pause(self.failed_starts)
            self.processes[place] = self.another()

    def pause(self, seconds):
        """Wait, hearing a stop meanwhile."""
        until = time.monotonic() + seconds
        while time.monotonic() < until and not self.should_exit.wait(0.1):
            self.handle_signals()

    def init_processes(self):
        self.processes = [self.another() for _ in range(self.processes_num)]

    def another(self):
        process = WebProcess(self.config, self.sockets, self.turn)
        process.start()
        return process

    def give_up(self):
        """None has served, so none has anything to finish: they end now, and so does this."""
        self.failed = True
        self.should_exit.set()
        for process in self.processes:
            if process.exitcode is None:
                process.kill()
                process.join()


def supervise(host, port, processes, app="digitalbrain.web_process:application"):
    """Serve `app` from `processes` processes until told to stop. Returns the exit code.

    `app` is a name, not an object: each is a fresh interpreter and loads its own.
    """
    config = uvicorn.Config(
        app, factory=True, host=host, port=port, workers=processes,
        timeout_worker_healthcheck=HEALTHCHECK_SECONDS, **uvicorn_options(),
    )
    supervisor = Supervisor(config, [config.bind_socket()])
    supervisor.run()
    return STARTUP_FAILURE if supervisor.failed else 0
