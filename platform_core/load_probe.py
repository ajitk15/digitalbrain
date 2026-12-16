"""Where a request's time went while `manage.py load_mixed` ran (tracker G7).

The clients say what people waited. This says why: how long each request stood
in line before a thread took it up, the processor time it used, its database
time and queries, the wait for a connection, the drawing of its template and the
sending of its answer - and, for each process, how many cores it used, the memory
it held and how long a thread that was ready to run waited to.

A Python process runs one thread at a time, so a process using about one core is
full whatever the machine has left, and its pages then wait for each other.

Each process appends numbers to a file of its own in a folder the run made;
nothing a person wrote is in them. Only the load test uses this.
"""

import json
import os
import sys
import threading
import time
from collections import deque
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from .load_clients import percentile

#: Seconds between readings of how busy a process is, and between writes.
EVERY = 0.25
#: A thread asks to sleep this long; what it oversleeps is its wait to run.
NAP = 0.01
ARRIVED = b"x-load-request"
#: What a request's time is divided into, in milliseconds.
PARTS = ("queue", "view", "cpu", "database", "connect", "render", "send", "total")


def kind_of(path, query):
    """Which of the profile's kinds a path is. The harness asks for these only."""
    if "/serviceops/" in path:
        return "incident" if "incident=" in query else "incidents"
    if "/search/" in path:
        return "search"
    return "chat" if "/chat/" in path else "home"


def resident():
    """The megabytes of memory this process holds now, or None where nothing says."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD),
                            *((name, ctypes.c_size_t) for name in (
                                "peak", "working", "q1", "q2", "q3", "q4", "page", "peakpage"))]

            ask = ctypes.WinDLL("kernel32").K32GetProcessMemoryInfo
            ask.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
            held = Counters(cb=ctypes.sizeof(Counters))
            # -1 is this process, to any call that takes a handle.
            held_bytes = held.working if ask(
                wintypes.HANDLE(-1), ctypes.byref(held), held.cb) else 0
        else:
            pages = int(Path("/proc/self/statm").read_text(encoding="ascii").split()[1])
            held_bytes = pages * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, AttributeError):
        return None
    return round(held_bytes / 1024 / 1024) or None


class Probe:
    def __init__(self, folder, name="web"):
        self.path = Path(folder) / f"{name}-{os.getpid()}.jsonl"
        self.rows, self.waiting, self.here = deque(), {}, threading.local()
        self.number, self.running = 0, 0
        self.lock, self.stop = threading.Lock(), threading.Event()

    # ── one request ───────────────────────────────────────────────────────────

    def asgi(self, app):
        """Times a page from its arrival to the last byte sent."""

        async def timed(scope, receive, send):
            self.number += 1
            key = str(self.number)
            row = self.waiting[key] = {"arrived": time.perf_counter()}
            scope = {**scope, "headers": [*scope["headers"], (ARRIVED, key.encode())]}
            try:
                await app(scope, receive, send)
            finally:
                self.waiting.pop(key, None)
                ended = time.perf_counter()
                if "began" in row:
                    row["send"] = ended - row["ended"] if "ended" in row else 0
                    row["total"] = ended - row["arrived"]
                    self.rows.append(self.finished(row))

        return timed

    def finished(self, row):
        return {
            "at": time.time(), "kind": row["kind"], "queries": row["queries"],
            "queue": row["began"] - row["arrived"], "view": row.get("view", 0),
            **{part: row.get(part, 0) for part in PARTS if part not in {"queue", "view"}},
        }

    def wsgi(self, app):
        """Times the thread's part of it, and notes what the thread did."""

        def timed(environ, start_response):
            row = self.waiting.get(environ.pop("HTTP_X_LOAD_REQUEST", ""), {})
            row.update(
                began=time.perf_counter(), queries=0, database=0, connect=0, render=0,
                kind=kind_of(environ.get("PATH_INFO", ""), environ.get("QUERY_STRING", "")),
            )
            self.here.row, cpu = row, time.thread_time()
            with self.lock:
                self.running += 1
            answer = app(environ, start_response)
            try:
                yield from answer
            finally:
                getattr(answer, "close", lambda: None)()
                with self.lock:
                    self.running -= 1
                self.here.row = None
                row["ended"] = time.perf_counter()
                row["view"] = row["ended"] - row["began"]
                row["cpu"] = time.thread_time() - cpu

        return timed

    def add(self, part, seconds):
        row = getattr(self.here, "row", None)
        if row is not None:
            row[part] += seconds

    def query(self, execute, sql, params, many, context):
        began = time.perf_counter()
        try:
            return execute(sql, params, many, context)
        finally:
            self.add("database", time.perf_counter() - began)
            self.add("queries", 1)

    @contextmanager
    def watching(self):
        """Django told to say when it connects, asks and draws; the sampler running."""
        from django.db.backends.base.base import BaseDatabaseWrapper
        from django.template.backends.django import Template

        connect, render = BaseDatabaseWrapper.connect, Template.render
        probe = self

        def connecting(wrapper):
            began = time.perf_counter()
            try:
                return connect(wrapper)
            finally:
                probe.add("connect", time.perf_counter() - began)
                if probe.query not in wrapper.execute_wrappers:
                    wrapper.execute_wrappers.append(probe.query)

        def drawing(template, *args, **kwargs):
            # A tag draws templates of its own inside the page's; count the page.
            if getattr(probe.here, "drawing", False):
                return render(template, *args, **kwargs)
            probe.here.drawing, began = True, time.perf_counter()
            try:
                return render(template, *args, **kwargs)
            finally:
                probe.here.drawing = False
                probe.add("render", time.perf_counter() - began)

        threads = [
            threading.Thread(target=self.sample, daemon=True, name="load-probe"),
            threading.Thread(target=self.nap, daemon=True, name="load-probe-nap"),
        ]
        self.late = deque(maxlen=200)
        with ExitStack() as stack:
            stack.enter_context(patch.object(BaseDatabaseWrapper, "connect", connecting))
            stack.enter_context(patch.object(Template, "render", drawing))
            for thread in threads:
                thread.start()
            try:
                yield self
            finally:
                self.stop.set()
                for thread in threads:
                    thread.join(5)

    # ── the process ───────────────────────────────────────────────────────────

    def nap(self):
        while not self.stop.is_set():
            began = time.perf_counter()
            time.sleep(NAP)
            self.late.append(max(0, time.perf_counter() - began - NAP))

    def sample(self):
        clock, cpu = time.perf_counter(), time.process_time()
        while not self.stop.wait(EVERY):
            now, used = time.perf_counter(), time.process_time()
            late, waiting = list(self.late), len(self.waiting)
            self.late.clear()
            self.rows.append({
                "at": time.time(), "cores": (used - cpu) / (now - clock),
                "late": max(late, default=0), "running": self.running,
                "waiting": max(0, waiting - self.running), "memory": resident(),
            })
            clock, cpu = now, used
            self.write()
        self.write()

    def write(self):
        lines = []
        while self.rows:
            lines.append(json.dumps(self.rows.popleft()))
        if lines:
            with self.path.open("a", encoding="utf-8") as file:
                file.write("\n".join(lines) + "\n")


def told(folder, since, until):
    """What every process wrote between two moments, as figures only."""
    requests, processes = {}, {}
    for path in sorted(Path(folder).glob("*.jsonl")):
        samples = []
        for line in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if not since <= row["at"] <= until:
                continue
            if "cores" in row:
                samples.append(row)
            else:
                requests.setdefault(row["kind"], []).append(row)
        if samples:
            cores = [row["cores"] for row in samples]
            processes[path.stem] = {
                "cores_mean": round(sum(cores) / len(cores), 2),
                "cores_p95": rounded(percentile([c * 100 for c in cores], 95), 100),
                "thread_waited_p95_ms": percentile([r["late"] * 1000 for r in samples], 95),
                "requests_running_max": max(row["running"] for row in samples),
                "requests_waiting_max": max(row["waiting"] for row in samples),
                "memory_mb_max": max((row["memory"] for row in samples if row["memory"]),
                                     default=None),
            }
    kinds = {}
    for kind, rows in sorted(requests.items()):
        kinds[kind] = {"requests": len(rows), "queries_p50": percentile(
            [row["queries"] for row in rows], 50)}
        for part in PARTS:
            times = [row[part] * 1000 for row in rows]
            kinds[kind][f"{part}_ms"] = {
                "p50": percentile(times, 50), "p95": percentile(times, 95),
            }
    return {"requests": kinds, "processes": processes}


def rounded(value, by):
    return None if value is None else round(value / by, 2)
