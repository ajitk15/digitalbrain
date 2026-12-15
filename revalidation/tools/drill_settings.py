"""Settings for the isolated restore drill: the platform's own, pointed at DRILL_ROOT.

The database file and the originals folder (`originals.folder` reads BASE_DIR)
live under DRILL_ROOT, so the drill never reads or writes .runtime/.
"""

import os
from pathlib import Path

from digitalbrain.settings import *  # noqa: F403
from digitalbrain.settings import DATABASES, LOGGING

_root = Path(os.environ["DRILL_ROOT"])
BASE_DIR = _root
DATABASES = {"default": {**DATABASES["default"], "NAME": _root / "db.sqlite3"}}
LOGGING["handlers"]["rotating"]["filename"] = str(_root / "logs/events.jsonl")
DOCUMENT_AUTO_CONVERT = False
DOCUMENT_SCAN_REQUIRED = False
