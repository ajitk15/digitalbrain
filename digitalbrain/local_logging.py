"""The development event log: one set of files for each process.

Every `manage.py` command, the server and each parallel test worker opened the
same `.runtime/events.jsonl`. Windows will not rename a file another process has
open, so once it was full every rotation failed (WinError 32), and a process that
did manage to rename it took the other's lines with it: two processes writing six
thousand events kept 5,661 of them. `logging` promises safety between threads,
never between processes, so each process has its own file - no lock, no second
writer to wait for.

Files are kept for `KEEP_DAYS` and at most `KEEP_FILES` of them, checked as a
process opens its first; one that a running process may still be writing is never
removed. Nothing is opened until something is logged, so a command that logs
nothing leaves no file. Production configures no file handler at all.
"""

import logging.handlers
import os
import re
import time
from pathlib import Path

KEEP_DAYS = 14
KEEP_FILES = 40
NAME = re.compile(r"^events-(\d+)\.jsonl(\.\d+)?$")


def running(pid):
    """Whether a process with this id exists. Unknown counts as running."""
    if os.name == "nt":
        # Signal 0 would terminate it here. Windows refuses to delete a file
        # that is open, which is the same protection.
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def prune(folder, now=None):
    """Remove what is past keeping. Never fails: the log must not stop a command."""
    now = now or time.time()
    found = []
    for path in Path(folder).glob("events-*.jsonl*"):
        match = NAME.match(path.name)
        if match is None:
            continue
        try:
            found.append((path.stat().st_mtime, path, int(match[1])))
        except OSError:
            continue  # another process removed it first
    found.sort(key=lambda row: row[0], reverse=True)
    removed = 0
    for place, (changed, path, pid) in enumerate(found):
        if place < KEEP_FILES and now - changed < KEEP_DAYS * 86400:
            continue
        if pid == os.getpid() or running(pid):
            continue
        try:
            path.unlink()
            removed += 1
        except OSError:
            continue  # open in the process that writes it
    return removed


class ProcessLogHandler(logging.handlers.RotatingFileHandler):
    """A `RotatingFileHandler` whose file belongs to this process alone.

    `filename` names the folder: `logs/events.jsonl` is written as
    `logs/events-<process id>.jsonl`.
    """

    def __init__(self, filename, maxBytes=0, backupCount=0, encoding="utf-8"):  # noqa: N803
        self.folder = Path(filename).parent
        self.pid = os.getpid()
        super().__init__(
            self.path(), maxBytes=maxBytes, backupCount=backupCount, encoding=encoding, delay=True
        )

    def path(self):
        return str(self.folder / f"events-{self.pid}.jsonl")

    def _open(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        prune(self.folder)
        return super()._open()

    def emit(self, record):
        # A forked child inherits its parent's handler, open file and all.
        if os.getpid() != self.pid:
            if self.stream is not None:
                self.stream.close()
                self.stream = None
            self.pid = os.getpid()
            self.baseFilename = os.path.abspath(self.path())
        super().emit(record)
