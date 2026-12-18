"""The Overview and an application's home, one revision against another (tracker G1, G12).

    python revalidation/tools/bench_compare.py --base 7770191 --head b7e8f59 --out FILE

Two runs of `bench_overview` one after the other compare two moments of a laptop as
much as two revisions: five repetitions once read an owner's home as twice as slow.
So here, on one machine and one interpreter with the same locked packages:

- each revision is checked out into a folder of its own and asked for the same
  pages of the same workspace, built by its own code the same way;
- blocks alternate, and the order turns round in each, so warming up, throttling and
  whatever else the machine does fall on both alike;
- the base is measured **twice**, as two arms. What those two differ by is what this
  machine can call a difference between identical code;
- every request is kept: wall time, processor time, queries. So is how busy the
  machine was with other work and whether it slept - a block that slept is left out;
- each sample asks Windows not to slow it to save power, which read the same code four
  times slower from one block to the next, and says what power it ran on;
- Python's own collections are timed inside each request. A full one stops whichever
  page is next, so where they fall moves a median with nothing else changed: they are
  shown beside the verdict, with the mean, and never change it;
- each block keeps its own p50, p95 and p99 and the memory its process held, since a
  tail is made in a few blocks and a figure over all of them does not say which.

`--as-served` measures what a server does instead. Its process is slowed on battery or
with the screen off like any other, so it does not ask not to be; and it makes its
middleware once, where the test client the figures above use makes it anew for every
request - reading WhiteNoise's list of files each time, inside the time kept. It answers
another question - what a page costs here and now, not whether the code is slower - so
it is a file of its own, read with its power state.

The rule is fixed here, before any figure is read. A page is *slower* when the 95%
interval of its median's change lies wholly above `SLOWER` (5%); the interval is a
bootstrap over blocks, because requests inside one block share its luck. Where the
two arms of the same code differ by as much, the answer is *inconclusive*.

It reads the development configuration for settings only: the data is in a throwaway
database, as the scorecard's is. The checkouts are removed afterwards.
"""

import argparse
import ctypes
import gc
import importlib.util
import json
import math
import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SLOWER = 0.05
#: Above this share of the machine taken by anything else, the block says so.
QUIET = 0.15
RESAMPLES = 4000


def clocks():
    """(busy seconds of the whole machine, seconds awake, seconds passed)."""
    if os.name != "nt":
        with open("/proc/stat") as stat:
            ticks = [int(n) for n in stat.readline().split()[1:]]
        busy = (sum(ticks) - ticks[3] - ticks[4]) / os.sysconf("SC_CLK_TCK")
        return busy, time.clock_gettime(time.CLOCK_MONOTONIC), time.clock_gettime(
            time.CLOCK_BOOTTIME)
    idle, kernel, user, awake = (ctypes.c_ulonglong() for _ in range(4))
    ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(n) for n in (idle, kernel, user)))
    # Kernel time counts the idle time too.
    ctypes.windll.kernel32.QueryUnbiasedInterruptTime(ctypes.byref(awake))
    ctypes.windll.kernel32.GetTickCount64.restype = ctypes.c_ulonglong
    return ((kernel.value + user.value - idle.value) / 1e7, awake.value / 1e7,
            ctypes.windll.kernel32.GetTickCount64() / 1e3)


def full_speed(ask=True):
    """`overview_bench.full_speed` of this tool's checkout: what is measured may be older."""
    spec = importlib.util.spec_from_file_location(
        "bench_speed", ROOT / "platform_core/overview_bench.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.full_speed(ask)


def memory():
    """(bytes this process holds now, the most it has held), or None where not known."""
    if os.name != "nt":
        import resource

        with open("/proc/self/statm") as held:
            now = int(held.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
        return now, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    # PROCESS_MEMORY_COUNTERS: its size, page faults, the peak working set, the present one.
    size = ctypes.c_size_t
    counters = type("Counters", (ctypes.Structure,), {"_fields_": [
        ("cb", ctypes.c_ulong), ("faults", ctypes.c_ulong), ("peak", size), ("now", size),
        *((f"rest{n}", size) for n in range(6))]})()
    counters.cb = ctypes.sizeof(counters)
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    if not kernel.K32GetProcessMemoryInfo(
        ctypes.c_void_p(kernel.GetCurrentProcess()), ctypes.byref(counters), counters.cb
    ):
        return None, None
    return counters.now, counters.peak


def served():
    """`overview_bench.request` through one handler, made once as a server makes it."""
    from django.core.handlers.wsgi import WSGIHandler
    from django.db import connection
    from django.test import Client, RequestFactory
    from django.test.utils import CaptureQueriesContext

    handler, cookies = WSGIHandler(), {}

    def request(user, url):
        if user.pk not in cookies:
            client = Client()
            client.force_login(user)
            cookies[user.pk] = client.cookies.output(header="", sep=";")
        environ = RequestFactory()._base_environ(PATH_INFO=url, HTTP_COOKIE=cookies[user.pk])
        answered = []
        connection.queries_log.clear()
        with CaptureQueriesContext(connection) as captured:
            started = time.perf_counter()
            response = handler(environ, lambda status, *rest: answered.append(status))
            for _ in response:
                pass
            response.close()
            elapsed = (time.perf_counter() - started) * 1000
        return {"ms": elapsed, "queries": len(captured), "status": int(answered[0].split()[0])}

    return request


def sample(size, repetitions, as_served=False):
    """One block of one revision, in the process of its own checkout."""
    # Python put this file's folder first; the checkout it was started in is what runs.
    sys.path[0] = os.getcwd()
    import django

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "digitalbrain.settings")
    django.setup()
    from django.urls import reverse

    from platform_core import overview_bench
    from platform_core.scorecard import throwaway_database

    assert Path(overview_bench.__file__).is_relative_to(os.getcwd()), "the wrong checkout ran"
    speed = full_speed(ask=not as_served)
    collections = {"ms": 0.0, "full": 0, "began": 0.0}

    def collected(phase, info):
        if phase == "start":
            collections["began"] = time.perf_counter()
        else:
            collections["ms"] += (time.perf_counter() - collections["began"]) * 1000
            collections["full"] += info["generation"] == 2

    with throwaway_database():
        workspace = overview_bench.Workspace()
        workspace.grow(size)
        urls = {
            "dashboard": reverse("dashboard"),
            "application": reverse("application", args=[workspace.apps[0].pk]),
        }
        ask = served() if as_served else overview_bench.request
        pages = [(role, page) for page in urls for role in overview_bench.ROLES]
        for role, page in pages * 3:
            ask(getattr(workspace, role), urls[page])
        found = {f"{role}/{page}": [] for role, page in pages}
        gc.callbacks.append(collected)
        busy, awake, passed = clocks()
        mine = time.process_time()
        for turn in range(repetitions):
            # A different page first each time: none is always after the heaviest.
            for role, page in pages[turn % 4:] + pages[:turn % 4]:
                collections.update(ms=0.0, full=0)
                spent = time.process_time()
                row = ask(getattr(workspace, role), urls[page])
                row["cpu_ms"] = (time.process_time() - spent) * 1000
                row["gc_ms"], row["full_collections"] = collections["ms"], collections["full"]
                found[f"{role}/{page}"].append(row)
        now = clocks()
        gc.callbacks.remove(collected)
        held, most = memory()
        others = (now[0] - busy) - (time.process_time() - mine)
        return {
            "samples": found,
            **speed,
            "memory_mb": held and round(held / 2**20, 1),
            "most_memory_mb": most and round(most / 2**20, 1),
            "others_share": round(max(0.0, others) / ((now[1] - awake) * os.cpu_count()), 4),
            "slept_s": round((now[2] - passed) - (now[1] - awake), 1),
        }


def percentile(values, share):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def change(blocks, arm, against, page, field, pick=None):
    """The share by which `arm`'s median is over `against`'s, over these blocks."""
    chosen = blocks if pick is None else [blocks[n] for n in pick]
    middle = [
        statistics.median(row[field] for block in chosen for row in block[one]["samples"][page])
        for one in (arm, against)
    ]
    return middle[0] / middle[1] - 1


def interval(blocks, arm, against, page, field):
    chance = random.Random(20261216)
    drawn = sorted(
        change(blocks, arm, against, page, field,
               [chance.randrange(len(blocks)) for _ in blocks])
        for _ in range(RESAMPLES)
    )
    return [round(drawn[int(RESAMPLES * 0.025)], 4), round(drawn[int(RESAMPLES * 0.975)], 4)]


def verdict(compared, control):
    """`compared` and `control` are intervals of a change: head over base, base over base."""
    if max(map(abs, control)) >= SLOWER and not control[0] <= 0 <= control[1]:
        return "inconclusive"
    if compared[0] > SLOWER:
        return "slower"
    if compared[1] < -SLOWER:
        return "faster"
    return "no regression" if compared[1] <= SLOWER else "not shown slower"


def report(blocks):
    pages = {}
    for page in blocks[0]["base"]["samples"]:
        row = {}
        for arm in ("base", "again", "head"):
            rows = [one for block in blocks for one in block[arm]["samples"][page]]
            row[arm] = {
                "requests": len(rows),
                "median_ms": round(statistics.median(r["ms"] for r in rows), 1),
                "p95_ms": round(percentile([r["ms"] for r in rows], 0.95), 1),
                "p99_ms": round(percentile([r["ms"] for r in rows], 0.99), 1),
                "mean_ms": round(statistics.fmean(r["ms"] for r in rows), 1),
                "mean_gc_ms": round(statistics.fmean(r["gc_ms"] for r in rows), 1),
                "full_collections": sum(r["full_collections"] for r in rows),
                "median_cpu_ms": round(statistics.median(r["cpu_ms"] for r in rows), 1),
                "queries": sorted({r["queries"] for r in rows}),
                "statuses": sorted({r["status"] for r in rows}),
            }
        for field in ("ms", "cpu_ms"):
            row[f"{field}_change"] = {
                "head_over_base": round(change(blocks, "head", "base", page, field), 4),
                "interval": interval(blocks, "head", "base", page, field),
                "base_over_base": round(change(blocks, "again", "base", page, field), 4),
                "base_over_base_interval": interval(blocks, "again", "base", page, field),
            }
        row["by_block"] = [
            {arm: {
                **{f"p{share}_ms": round(percentile(
                    [r["ms"] for r in block[arm]["samples"][page]], share / 100), 1)
                   for share in (50, 95, 99)},
                "cpu_ms": round(statistics.median(
                    r["cpu_ms"] for r in block[arm]["samples"][page]), 1),
                "full_collections": sum(
                    r["full_collections"] for r in block[arm]["samples"][page]),
            } for arm in ("base", "again", "head")}
            for block in blocks
        ]
        told = row["ms_change"]
        row["verdict"] = verdict(told["interval"], told["base_over_base_interval"])
        pages[page] = row
    return pages


def git(*arguments, where=ROOT):
    return subprocess.run(["git", *arguments], cwd=where, check=True, capture_output=True,
                          text=True).stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base")
    parser.add_argument("--head")
    parser.add_argument("--blocks", type=int, default=9)
    parser.add_argument("--repetitions", type=int, default=10, help="Of each page, a block.")
    parser.add_argument("--size", type=int, default=500, help="Applications each person may open.")
    parser.add_argument("--out", required=True)
    parser.add_argument("--as-served", action="store_true",
                        help="One handler for the process, and Windows free to slow it.")
    parser.add_argument("--sample", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.sample:
        Path(args.out).write_text(json.dumps(sample(args.size, args.repetitions, args.as_served)),
                                  encoding="utf-8")
        return None
    if args.blocks * args.repetitions < 30:
        parser.error("Blocks times repetitions must be at least 30: fewer is one moment's luck.")
    if git("diff", "--stat", args.base, args.head, "--", "uv.lock"):
        parser.error("The two revisions lock different packages; compare them with their own.")
    environ = {
        **os.environ,
        "DIGITAL_BRAIN_CONFIG": os.environ.get(
            "DIGITAL_BRAIN_CONFIG", str(ROOT / "config/local.toml")),
        "PYTHONDONTWRITEBYTECODE": "", "PYTHONHASHSEED": "0",
    }
    folder = Path(tempfile.mkdtemp(prefix="bench-"))
    revisions = {"base": git("rev-parse", args.base), "head": git("rev-parse", args.head)}
    try:
        for name, revision in revisions.items():
            git("worktree", "add", "--detach", str(folder / name), revision)
            subprocess.run([sys.executable, "manage.py", "collectstatic", "--noinput", "-v", "0"],
                           cwd=folder / name, env=environ, check=True)
        kept, left_out = [], []
        arms = [("base", "base"), ("head", "head"), ("again", "base")]
        for number in range(args.blocks):
            turn = arms[number % 3:] + arms[:number % 3]
            block = {}
            for arm, name in turn if number % 2 else turn[::-1]:
                out = folder / "sample.json"
                subprocess.run(
                    [sys.executable, str(Path(__file__).resolve()), "--sample", "--out", str(out),
                     "--size", str(args.size), "--repetitions", str(args.repetitions),
                     *(["--as-served"] if args.as_served else [])],
                    cwd=folder / name, env=environ, check=True,
                )
                block[arm] = json.loads(out.read_text(encoding="utf-8"))
            slept = max(block[arm]["slept_s"] for arm in block)
            (left_out if slept > 1 else kept).append(block)
            print(f"block {number + 1}/{args.blocks}: others used "
                  + ", ".join(f"{arm} {block[arm]['others_share']:.1%}" for arm in block)
                  + (f"; slept {slept} s, left out" if slept > 1 else ""), flush=True)
    finally:
        for name in revisions:
            subprocess.run(["git", "worktree", "remove", "--force", str(folder / name)], cwd=ROOT,
                           capture_output=True)
        shutil.rmtree(folder, ignore_errors=True)
    requests = len(kept) * args.repetitions
    if requests < 30:
        raise SystemExit(f"Only {requests} requests a page were left; nothing is concluded.")
    pages = report(kept)
    Path(args.out).write_text(json.dumps({
        "revisions": revisions, "applications": args.size, "blocks_kept": len(kept),
        "blocks_left_out": len(left_out), "requests_a_page_an_arm": requests,
        "rule": f"slower when the 95% interval of the median's change is wholly over {SLOWER:.0%}",
        "machine": {"system": platform.platform(), "python": platform.python_version(),
                    "cores": os.cpu_count(),
                    "power": sorted({str(b[a].get("power")) for b in kept for a in b}),
                    "throttling": sorted({str(b[a].get("throttling")) for b in kept for a in b})},
        "as_served": args.as_served,
        "blocks": [{arm: {key: block[arm].get(key) for key in (
            "power", "throttling", "memory_mb", "most_memory_mb", "others_share", "slept_s")}
            for arm in block} for block in kept],
        "others_share": {
            "median": statistics.median(b[a]["others_share"] for b in kept for a in b),
            "most": max(b[a]["others_share"] for b in kept for a in b),
            "quiet_under": QUIET,
        },
        "pages": pages,
        "samples": [{arm: {page: [[round(r["ms"], 1), round(r["cpu_ms"], 1), r["queries"],
                                   round(r["gc_ms"], 1), r["full_collections"]]
                                  for r in rows] for page, rows in block[arm]["samples"].items()}
                     for arm in block} for block in kept],
    }, indent=1), encoding="utf-8")
    for page, row in pages.items():
        told = row["ms_change"]
        print(f"{page:<20} base {row['base']['median_ms']:>6} head {row['head']['median_ms']:>6} ms"
              f"  change {told['head_over_base']:+.1%} [{told['interval'][0]:+.1%},"
              f" {told['interval'][1]:+.1%}]  same code {told['base_over_base']:+.1%}"
              f"  queries {row['base']['queries']} {row['head']['queries']}  {row['verdict']}"
              f"  (mean {row['base']['mean_ms']} {row['head']['mean_ms']}, full collections"
              f" {row['base']['full_collections']} {row['head']['full_collections']})")
    return None


if __name__ == "__main__":
    main()
