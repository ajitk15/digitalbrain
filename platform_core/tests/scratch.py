"""A temporary folder a test may write in, or a failure that says why it may not."""

import tempfile
from pathlib import Path


def private_folder(test):
    """A folder of `test`'s own, removed afterwards; a `TemporaryDirectory`.

    Python makes it private (mode 0700), as `originals.Disk` makes the folders it
    keeps originals in. On Windows that is an access list naming the owner, SYSTEM
    and administrators and nobody else, so a program held to fewer rights than the
    person who started it - a tool's sandbox - may make such a folder and then not
    write in it, wherever the temporary folder is. An upload there was refused with
    a message on the page, and thirty tests said "Document matching query does not
    exist" (Run 15). Nothing is loosened for it: run these outside the sandbox.
    """
    folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    test.addCleanup(folder.cleanup)
    probe = Path(folder.name) / "probe"
    try:
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as refused:
        raise AssertionError(
            f"This process may not write in a private folder it just made ({folder.name}): "
            f"{type(refused).__name__}. Uploads need one, as a server does. Run the tests "
            "outside the sandbox, as the person who owns the folder."
        ) from refused
    return folder
