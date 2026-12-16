"""Does Windows let two processes listen on one socket at the same moment? (tracker G11)

Several web processes share one bound socket, and each listens on it when it has
loaded. On Windows uvicorn duplicates the socket and listens on the duplicate, and
a duplicate made before another process listened does not know that it has: its
own listen is refused with error 10022. This binds a socket, hands it to two
processes, has both do that at once, and then connects - over and over - counting
what each was told and whether anything could connect afterwards. `--turns` has
them do it one at a time, as `digitalbrain/supervisor.py` does.

    python revalidation/tools/listen_race.py --rounds 2000
    python revalidation/tools/listen_race.py --rounds 2000 --turns

It opens loopback sockets only, and nothing of the platform.
"""

import argparse
import collections
import json
import multiprocessing
import os
import platform
import socket


def listen_on(shared):
    """As uvicorn does: duplicated again where Windows needs it, then listened on."""
    if hasattr(shared, "share"):
        shared = socket.fromshare(shared.share(os.getpid()))
    shared.listen(2048)
    return shared


def listen(conn, barrier, turn):
    while (shared := conn.recv()) is not None:
        barrier.wait()
        mine = None
        try:
            if turn is None:
                mine = listen_on(shared)
            else:
                with turn:
                    mine = listen_on(shared)
            told = "listening"
        except OSError as failure:
            told = f"error {getattr(failure, 'winerror', None) or failure.errno}"
        conn.send(told)
        conn.recv()
        shared.close()
        if mine is not None:
            mine.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rounds", type=int, default=2000)
    parser.add_argument("--turns", action="store_true", help="One at a time, under a lock.")
    args = parser.parse_args()
    context = multiprocessing.get_context("spawn")
    barrier, turn = context.Barrier(2), context.Lock() if args.turns else None
    pairs = [context.Pipe() for _ in range(2)]
    workers = [
        context.Process(target=listen, args=(theirs, barrier, turn), daemon=True)
        for _, theirs in pairs
    ]
    for worker in workers:
        worker.start()
    found = collections.Counter()
    for _ in range(args.rounds):
        with socket.socket() as bound:
            bound.bind(("127.0.0.1", 0))
            for ours, _ in pairs:
                ours.send(bound)
            told = sorted(ours.recv() for ours, _ in pairs)
            try:
                socket.create_connection(bound.getsockname(), timeout=2).close()
                reached = "connected"
            except OSError as failure:
                reached = type(failure).__name__
            found[" + ".join(told) + " -> " + reached] += 1
            for ours, _ in pairs:
                ours.send(True)
    for ours, _ in pairs:
        ours.send(None)
    print(json.dumps({"platform": platform.platform(), "rounds": args.rounds,
                      "one_at_a_time": args.turns, "found": dict(found.most_common())}, indent=2))


if __name__ == "__main__":
    main()
