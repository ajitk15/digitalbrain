"""A real Windows console, read and typed into by a program.

`start-all.cmd` asks a person things only in a window of their own, and reads a password
straight from the keyboard, so neither a pipe nor a redirected file can stand in for one.
This gives a command a console of its own (ConPTY, Windows 10 and later), answers it as a
person would, and keeps what was on screen. Nothing typed is kept: `said` is what the
program printed, and a hidden password is not printed.
"""

import ctypes
import os
import re
import subprocess
import threading
import time
from ctypes import wintypes

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True) if os.name == "nt" else None

#: Cursor moves, colours and titles: what a console draws with, not what it says.
CONTROL = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[@-Z\\-_]")
ATTRIBUTE_PSEUDOCONSOLE = 0x00020016
EXTENDED_STARTUPINFO, UNICODE_ENVIRONMENT = 0x00080000, 0x00000400
STILL_ACTIVE = 259


class _Size(ctypes.Structure):
    _fields_ = [("x", wintypes.SHORT), ("y", wintypes.SHORT)]


class _Startup(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("reserved", wintypes.LPWSTR), ("desktop", wintypes.LPWSTR),
        ("title", wintypes.LPWSTR), ("x", wintypes.DWORD), ("y", wintypes.DWORD),
        ("x_size", wintypes.DWORD), ("y_size", wintypes.DWORD), ("x_chars", wintypes.DWORD),
        ("y_chars", wintypes.DWORD), ("fill", wintypes.DWORD), ("flags", wintypes.DWORD),
        ("show", wintypes.WORD), ("reserved2_size", wintypes.WORD),
        ("reserved2", ctypes.c_void_p), ("input", wintypes.HANDLE),
        ("output", wintypes.HANDLE), ("error", wintypes.HANDLE),
        ("attributes", ctypes.c_void_p),
    ]


class _Process(ctypes.Structure):
    _fields_ = [("process", wintypes.HANDLE), ("thread", wintypes.HANDLE),
                ("process_id", wintypes.DWORD), ("thread_id", wintypes.DWORD)]


def _held(answer):
    if not answer:
        raise ctypes.WinError(ctypes.get_last_error())


class Console:
    """`with Console([...], cwd=..., env=...) as window:` then `expect` and `type`."""

    def __init__(self, command, cwd, env, width=110, height=40):
        self.raw = b""
        self.said_so_far = 0
        read_in, self._write = wintypes.HANDLE(), wintypes.HANDLE()
        self._read, write_out = wintypes.HANDLE(), wintypes.HANDLE()
        _held(kernel32.CreatePipe(ctypes.byref(read_in), ctypes.byref(self._write), None, 0))
        _held(kernel32.CreatePipe(ctypes.byref(self._read), ctypes.byref(write_out), None, 0))
        self._console = ctypes.c_void_p()
        kernel32.CreatePseudoConsole.argtypes = [
            _Size, wintypes.HANDLE, wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p]
        if kernel32.CreatePseudoConsole(
            _Size(width, height), read_in, write_out, 0, ctypes.byref(self._console)
        ):
            raise OSError("This Windows has no pseudo console.")
        kernel32.CloseHandle(read_in)
        kernel32.CloseHandle(write_out)
        size = ctypes.c_size_t()
        kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        self._attributes = ctypes.create_string_buffer(size.value)
        _held(kernel32.InitializeProcThreadAttributeList(
            self._attributes, 1, 0, ctypes.byref(size)))
        _held(kernel32.UpdateProcThreadAttribute(
            self._attributes, 0, ctypes.c_size_t(ATTRIBUTE_PSEUDOCONSOLE), self._console,
            ctypes.c_size_t(ctypes.sizeof(ctypes.c_void_p)), None, None))
        startup = _Startup()
        startup.cb = ctypes.sizeof(_Startup)
        # Without this a child inherits the standard handles of whoever runs the drill.
        startup.flags = 0x100
        startup.attributes = ctypes.cast(self._attributes, ctypes.c_void_p)
        self._process = _Process()
        block = "".join(f"{key}={value}\0" for key, value in sorted(env.items())) + "\0"
        _held(kernel32.CreateProcessW(
            None, ctypes.create_unicode_buffer(subprocess.list2cmdline(command)), None, None,
            False, EXTENDED_STARTUPINFO | UNICODE_ENVIRONMENT,
            ctypes.create_unicode_buffer(block), str(cwd), ctypes.byref(startup),
            ctypes.byref(self._process)))
        self._reader = threading.Thread(target=self._follow, daemon=True)
        self._reader.start()

    def _follow(self):
        buffer = ctypes.create_string_buffer(4096)
        count = wintypes.DWORD()
        while kernel32.ReadFile(self._read, buffer, 4096, ctypes.byref(count), None):
            if not count.value:
                break
            self.raw += buffer.raw[: count.value]

    @property
    def said(self):
        """Everything printed so far, without what a console draws with."""
        text = self.raw.decode("utf-8", errors="replace")
        # A move to the start of another row is a new line to somebody reading it.
        text = re.sub(r"\x1b\[\d+;1?H|\x1b\[\d*E", "\n", text)
        return CONTROL.sub("", text).replace("\r", "")

    def heard(self, words):
        """Whether it was said. A console draws words with moves as well as spaces."""
        return re.sub(r"\s+", "", words) in re.sub(r"\s+", "", self.said)

    @property
    def code(self):
        code = wintypes.DWORD()
        kernel32.GetExitCodeProcess(self._process.process, ctypes.byref(code))
        return None if code.value == STILL_ACTIVE else code.value

    def expect(self, words, seconds=120):
        """Wait for `words` in what is printed after the last `expect`. Returns where."""
        until = time.monotonic() + seconds
        wanted = re.sub(r"\s+", "", words)
        while time.monotonic() < until:
            # A console wraps a long line wherever its width falls.
            heard = re.sub(r"\s+", "", self.said)
            at = heard.find(wanted, self.said_so_far)
            if at >= 0:
                self.said_so_far = at + len(wanted)
                return at
            if self.code is not None and not self._reader.is_alive():
                break
            time.sleep(0.1)
        raise TimeoutError(f"Never said {words!r}. The last of it:\n{self.said[-1500:]}")

    def type(self, words="", enter=True):
        data = (words + ("\r" if enter else "")).encode("utf-8")
        wrote = wintypes.DWORD()
        _held(kernel32.WriteFile(self._write, data, len(data), ctypes.byref(wrote), None))

    def wait(self, seconds=120):
        until = time.monotonic() + seconds
        while self.code is None:
            if time.monotonic() > until:
                raise TimeoutError(f"Still running. The last of it:\n{self.said[-1500:]}")
            time.sleep(0.1)
        return self.code

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.code is None:
            kernel32.TerminateProcess(self._process.process, 1)
        # Closing the console ends the pipe the reader waits on.
        threading.Thread(
            target=kernel32.ClosePseudoConsole, args=(self._console,), daemon=True
        ).start()
        self._reader.join(5)
        for handle in (self._write, self._process.process, self._process.thread):
            kernel32.CloseHandle(handle)
