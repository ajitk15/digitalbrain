"""Start the two-process server over and over, with the machine kept busy (tracker G11).

    python revalidation/tools/start_repeat.py --starts 56 --lanes 4 --busy 28 --json FILE
    python revalidation/tools/start_repeat.py ... --root <another checkout>

One start that works says little: a start that fails one time in twenty passes a
test suite nineteen times. This starts `scripts/serve.py` with two web processes
`--starts` times, `--lanes` at once, while `--busy` processes take every core, and
says for each how long it took to answer or why it did not. `--root` starts another
checkout's script the same way, so two revisions are compared on one machine.

SQLite, no Redis, no worker lane and nothing of the development workspace is used
but its secret folder. Keep the machine awake: a sleep reads as a slow start.
"""

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--starts", type=int, default=56)
    parser.add_argument("--lanes", type=int, default=4, help="Servers started at once.")
    parser.add_argument("--busy", type=int, default=0, help="Processes that only use a core.")
    parser.add_argument("--seconds", type=int, default=150, help="Given up on after this.")
    parser.add_argument("--root", default=str(ROOT), help="The checkout whose server is started.")
    parser.add_argument("--json", metavar="FILE")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    from django.conf import settings

    import digitalbrain.wsgi  # noqa: F401  Settings, for the secret folder's place.
    from platform_core.tests.serving import Served, free_port, python

    config = (
        'mode = "development"\nhosts = ["localhost"]\nweb_server = "uvicorn"\n'
        "shared_streams = true\nweb_processes = 2\n"
        f"secret_directory = {json.dumps(str(settings.SECRET_DIRECTORY))}\n"
    )
    rows, lock, left = [], threading.Lock(), list(range(args.starts))

    def lane():
        while True:
            with lock:
                if not left:
                    return
                left.pop()
            port = free_port()
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
                path = Path(scratch) / "two.toml"
                path.write_text(config, encoding="utf-8")
                with Served(
                    python(root / "scripts/serve.py", "--port", port, "--instance", "repeat",
                           "--no-worker"),
                    port, scratch, environ={"DIGITAL_BRAIN_CONFIG": str(path)},
                ) as server:
                    answered = server.answers(args.seconds)
                    row = {"answered": answered, "seconds": round(server.waited, 1)}
                    if not answered:
                        row["why"] = server.why()
            with lock:
                rows.append(row)
                print(json.dumps(row), flush=True)

    burning = [subprocess.Popen([sys.executable, "-c", "while True: pass"])
               for _ in range(args.busy)]
    try:
        lanes = [threading.Thread(target=lane) for _ in range(args.lanes)]
        for one in lanes:
            one.start()
        for one in lanes:
            one.join()
    finally:
        for one in burning:
            one.kill()
    good = sorted(row["seconds"] for row in rows if row["answered"])
    found = {
        "revision": subprocess.run(["git", "describe", "--always", "--dirty", "--abbrev=40"],
                                   cwd=root, capture_output=True, text=True).stdout.strip(),
        "machine": platform.platform(), "cores": os.cpu_count(), "at_once": args.lanes,
        "busy_processes": args.busy, "starts": len(rows), "answered": len(good),
        "seconds": {"median": statistics.median(good), "most": good[-1]} if good else None,
        "did_not": [row for row in rows if not row["answered"]],
    }
    print(json.dumps({key: value for key, value in found.items() if key != "did_not"}, indent=1))
    if args.json:
        Path(args.json).write_text(json.dumps(found, indent=1), encoding="utf-8")
    return 0 if len(good) == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
