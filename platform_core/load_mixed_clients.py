"""The people in `manage.py load_mixed`, in a process of their own.

Run as `python -m platform_core.load_mixed_clients` with a phase as JSON on
stdin; what each request took comes back as JSON on stdout.

Requests are sent **on a timetable, whatever the server is doing** - so many a
minute, evenly spread - and each is timed from when it was due, not from when a
free client got round to it. A pool of clients that waits for one answer before
asking the next slows down with the server and then reports it as fast.
"""

import asyncio
import json
import os
import sys
import time
from urllib.parse import urlencode

from .load_clients import ANSWER_SECONDS, request, status_of

#: Requests a phase keeps open at once. Past it one is counted as not sent,
#: which fails the phase: the machine asking is the limit, not the server.
MAX_OPEN = 600


async def headers_of(reader):
    while (line := await asyncio.wait_for(reader.readline(), ANSWER_SECONDS)).strip():
        if not line:
            return


async def exchange(port, payload):
    """(status, body) of one request on a connection of its own."""
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection("127.0.0.1", port), ANSWER_SECONDS
    )
    try:
        writer.write(payload)
        status = await status_of(reader)
        await headers_of(reader)
        return status, await asyncio.wait_for(reader.read(), ANSWER_SECONDS)
    finally:
        writer.close()


def ask(person, question):
    body = urlencode({"question": question, "mode": "ai"}).encode()
    return (
        f"POST {person['chat']} HTTP/1.1\r\nHost: localhost\r\n"
        f"Cookie: {person['cookie']}; csrftoken={person['csrf']}\r\n"
        f"X-CSRFToken: {person['csrf']}\r\nX-Digital-Brain-Stream: 1\r\n"
        "X-Requested-With: fetch\r\nContent-Type: application/x-www-form-urlencoded\r\n"
        f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
    ).encode() + body


async def chat(port, person, number, due):
    """Ask, then follow the answer to its end. Timed to the first word."""
    status, body = await exchange(port, ask(person, f"Load question {number}: how long?"))
    if status != 201:
        return status, None
    # A small JSON reply; a server that sends it in chunks wraps it in sizes.
    stream = json.loads(body[body.index(b"{"):body.rindex(b"}") + 1])["stream"]
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection("127.0.0.1", port), ANSWER_SECONDS
    )
    try:
        writer.write(request(stream, person["cookie"]))
        status = await status_of(reader)
        if status != 200:
            return status, None
        first = None
        while line := await asyncio.wait_for(reader.readline(), ANSWER_SECONDS):
            if line.startswith(b"event: delta") and first is None:
                first = (time.monotonic() - due) * 1000
            if line.startswith(b"event: done"):
                return (200, first) if first is not None else (0, None)
        return 0, None
    finally:
        writer.close()


async def one(port, kind, person, number, due, after, results):
    try:
        if kind == "chat":
            status, took = await chat(port, person, number, due)
        else:
            paths = person[kind]
            status, _ = await exchange(
                port, request(paths[number % len(paths)], person["cookie"], close=True)
            )
            took = (time.monotonic() - due) * 1000
    except (TimeoutError, OSError, ValueError, KeyError):
        status, took = 0, None
    results.append([
        kind, person["tenant"], status, took if status == 200 else None, round(after, 2)
    ])


async def drive(spec):
    """Every kind's timetable: `every` seconds apart, from its own offset."""
    began, results, not_sent, running = time.monotonic(), [], 0, set()
    timetable = sorted(
        (offset + step * every, kind, tenant, step)
        for kind, tenant, every, offset in spec["timetable"]
        for step in range(int((spec["seconds"] - offset) / every) + 1)
        if offset + step * every < spec["seconds"]
    )
    late = 0
    for after, kind, tenant, step in timetable:
        due = began + after
        if (wait := due - time.monotonic()) > 0:
            await asyncio.sleep(wait)
        late = max(late, time.monotonic() - due)
        if len(running) >= MAX_OPEN:
            not_sent += 1
            continue
        task = asyncio.ensure_future(
            one(spec["port"], kind, spec["people"][tenant], step, due, after, results)
        )
        running.add(task)
        task.add_done_callback(running.discard)
    if running:
        await asyncio.wait(running, timeout=ANSWER_SECONDS * 2)
    for task in running:
        task.cancel()
    return {
        "offered": len(timetable),
        "not_sent": not_sent,
        "unfinished": len(timetable) - not_sent - len(results),
        "sent_late_ms": round(late * 1000, 1),
        "results": results,
    }


def main():
    async def said():
        sys.stdout.write(json.dumps(await drive(json.loads(sys.stdin.read()))))
        sys.stdout.flush()
        # The figures are out. Closing hundreds of sockets a stalled server
        # still holds could otherwise keep this process past its phase.
        os._exit(0)

    asyncio.run(said())


if __name__ == "__main__":
    main()
