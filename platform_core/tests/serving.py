"""Starting the real server for a test, and saying why when it does not answer.

The output of a server that never answered used to be thrown away, and a server
that had already exited was waited for to the end of the minute: "It never
answered" was all anybody knew. So its output is kept, the wait ends the moment
the process does, and what it said is shown with nothing of the person running
it - no home folder, no scratch folder, no secret.
"""

import http.client
import os
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
#: The end of what a server said that a failure shows: the last error is there.
SAID_LENGTH = 2000
#: How long a server may take to answer. It takes three seconds on an idle
#: laptop and up to thirty-five with every core taken twice over; but a web process
#: that says nothing is only replaced after `HEALTHCHECK_SECONDS`, a minute, so a
#: limit of a minute failed a server that was about to recover. A long one costs nothing: the wait
#: ends when the process does.
START_SECONDS = 240


def sanitized(text, *folders, secrets=()):
    """What a process printed, without whose machine it was or anything secret."""
    for value in secrets:
        if value and len(str(value)) >= 8:
            text = text.replace(str(value), "[secret]")
    for folder in folders:
        for written in {str(folder), str(folder).replace("\\", "/"),
                        str(folder).replace("\\", "\\\\")}:
            text = re.sub(re.escape(written), "<scratch>", text, flags=re.IGNORECASE)
    text = re.sub(r"(?i)([a-z]:[\\/]+users[\\/]+|/home/|/users/)[^\\/\s\"']+", r"\1~", text)
    return re.sub(
        r"(?i)\b([\w-]*(?:password|passwd|token|secret|api_key|authorization)\w*[\"']?\s*[=:]\s*)"
        r"(?!\s)(\"[^\"]*\"|'[^']*'|\S+)",
        r"\1[secret]", text,
    )


def free_port():
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        return free.getsockname()[1]


def released(port):
    """Whether nothing holds the port: a listener left behind keeps it."""
    with socket.socket() as one:
        if os.name == "nt":
            # Without it Windows lets a second listener share the port.
            one.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            one.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            one.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def until(wanted, seconds, pause=0.1):
    deadline = time.monotonic() + seconds
    while not wanted():
        if time.monotonic() >= deadline:
            return False
        time.sleep(pause)
    return True


class Served:
    """One server process, what it said, and whether it answers.

    ::

        with Served([sys.executable, "scripts/serve.py", ...], port, scratch) as server:
            self.assertTrue(server.answers(), server.why())
    """

    def __init__(self, command, port, scratch, path="/health/live", environ=None):
        self.port, self.path, self.scratch = port, path, Path(scratch)
        self.said = self.scratch / "said.txt"
        self.last = "nothing was asked"
        self.waited = 0.0
        with open(self.said, "wb") as out:
            self.process = subprocess.Popen(
                command, cwd=ROOT, stdout=out, stderr=subprocess.STDOUT,
                env={**os.environ, **(environ or {})},
                # A group of its own, so a stop reaches it and not this test.
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )

    def __enter__(self):
        return self

    def __exit__(self, *failure):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(10)

    def ask(self):
        """(status, body), or None with the reason kept for `why`."""
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request("GET", self.path, headers={"Host": "localhost"})
            response = connection.getresponse()
            self.last = f"status {response.status}"
            return response.status, response.read().decode(errors="replace")
        except (OSError, http.client.HTTPException) as failure:
            self.last = type(failure).__name__
            return None
        finally:
            connection.close()

    def ok(self):
        found = self.ask()
        return found is not None and found[0] == 200

    def answers(self, seconds=START_SECONDS):
        """Whether it answered in time. A process that has ended never will."""
        began = time.monotonic()
        try:
            until(lambda: self.ok() or self.process.poll() is not None, seconds)
            return self.ok()
        finally:
            self.waited = time.monotonic() - began

    def stop(self):
        """Ask it to stop as an operator's terminal or a container runtime does."""
        self.process.send_signal(
            signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGTERM
        )

    def text(self):
        return self.said.read_text(encoding="utf-8", errors="replace")

    def why(self):
        from django.conf import settings

        code = self.process.poll()
        state = "was still running" if code is None else f"had exited with code {code}"
        said = sanitized(
            self.text(), self.scratch, secrets=[settings.SECRET_KEY]
        ).strip()[-SAID_LENGTH:]
        return (
            f"It never answered: after {self.waited:.1f} s the server {state}, and the last "
            f"request got {self.last}. " + (f"It said:\n{said}" if said else "It said nothing.")
        )


def python(*arguments):
    return [sys.executable, *map(str, arguments)]
