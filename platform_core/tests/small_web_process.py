"""What a test has the supervisor serve instead of the whole platform."""

import ctypes
import multiprocessing
import os
import time

SILENT_SECONDS = 40


async def _pid(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": str(os.getpid()).encode()})


def answering():
    """An application that says which process answered, and goes when its supervisor does."""
    from digitalbrain.web_process import follow

    follow(multiprocessing.parent_process())
    return _pid


def failing():
    raise RuntimeError("This web process cannot start.")


def start_number(most):
    """Which start of this server this is: 0, 1 ... and `most` for every later one."""
    folder = os.environ["SMALL_WEB_PROCESS_STARTS"]
    for number in range(most):
        try:
            os.close(os.open(os.path.join(folder, f"start-{number}"), os.O_CREAT | os.O_EXCL))
        except FileExistsError:
            continue
        return number
    return most


def failing_at_first():
    """The first two starts end at once, as a busy machine ends one; the rest serve."""
    if start_number(2) < 2:
        os._exit(1)
    return answering()


def one_silent_one_ended():
    """One says nothing, not even that it is starting, and the other ends; the rest serve."""
    number = start_number(2)
    if number == 0:
        # A call that keeps the interpreter's lock: no thread of this process runs.
        if os.name == "nt":
            ctypes.PyDLL("kernel32").Sleep(SILENT_SECONDS * 1000)
        else:
            ctypes.PyDLL(None).sleep(SILENT_SECONDS)
    elif number == 1:
        time.sleep(1)  # After the other was first asked whether it is well.
        os._exit(1)
    return answering()
