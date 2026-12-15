"""Where a test keeps the figures it measured, when it is asked to."""

import os
from pathlib import Path


def evidence_folder():
    """The folder REVALIDATION_EVIDENCE names, made if it is not there, or None.

    Made here because a clean checkout has none: five tests failed on writing
    their figures, after passing, for want of a directory.
    """
    named = os.environ.get("REVALIDATION_EVIDENCE")
    if not named:
        return None
    folder = Path(named)
    folder.mkdir(parents=True, exist_ok=True)
    return folder
