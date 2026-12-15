"""Starting a browser for the tests, and telling "not here" from "broken here".

A test that cannot run skips and says why. That is right for a browser that is
not installed and wrong for one that is: an installed browser that will not
start used to read "Edge is not installed", so a broken driver, a policy that
blocks automation or a bad update passed as a skip. So the executable is looked
for first. Missing is a skip - or a failure where the job says it needs that
browser. Present but not starting is always a failure, with a reason that
carries no path into somebody's home folder.
"""

import os
import re
import sys
from pathlib import Path
from unittest import SkipTest

#: The setting that makes a missing browser a failure, by Playwright channel.
#: Linux CI requires Chrome and has no Edge; the Windows job requires Edge.
REQUIRED_BY = {
    "chrome": "DIGITAL_BRAIN_REQUIRE_BROWSER",
    "chromium": "DIGITAL_BRAIN_REQUIRE_BROWSER",
    "msedge": "DIGITAL_BRAIN_REQUIRE_EDGE",
}
NAMES = {"chrome": "Chrome", "chromium": "Chromium", "msedge": "Edge"}
#: Where each installer puts the browser: the places Playwright itself looks.
PLACES = {
    "chrome": {
        "win32": r"Google\Chrome\Application\chrome.exe",
        "darwin": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "linux": "/opt/google/chrome/chrome",
    },
    "msedge": {
        "win32": r"Microsoft\Edge\Application\msedge.exe",
        "darwin": "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "linux": "/opt/microsoft/msedge/msedge",
    },
}
#: Longest reason shown: enough to act on, not a browser's whole launch log.
REASON_LENGTH = 200


class BrowserBroken(RuntimeError):
    """An installed browser that did not start, or a required one that is missing."""


def executable(channel, driver=None, platform=sys.platform, environ=os.environ):
    """The installed browser's path, or None where it is not installed."""
    if channel not in PLACES:
        # Playwright's own Chromium: it says where it would be.
        path = Path(driver.chromium.executable_path) if driver else None
        return path if path and path.exists() else None
    place = PLACES[channel].get("linux" if platform.startswith("linux") else platform)
    if place is None:
        return None
    if platform == "win32":
        folders = ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")
        roots = [environ.get(name) for name in folders]
        candidates = [Path(root, place) for root in roots if root]
    else:
        candidates = [Path(place)]
    return next((path for path in candidates if path.exists()), None)


def reason(failure):
    """A launch failure in one line: the first thing it said, with no folder of
    the person running it and none of the command line that follows."""
    lines = [line.strip() for line in str(failure).splitlines() if line.strip()]
    text = lines[0] if lines else ""
    text = re.sub(r"(?i)([a-z]:\\users\\|/home/|/users/)[^\\/\s\"']+", r"\1~", text)
    text = f"{type(failure).__name__}: {text}" if text else type(failure).__name__
    return text[:REASON_LENGTH]


def start(driver, channel, environ=os.environ, find=executable):
    """The running browser. SkipTest where it is not installed and not required;
    BrowserBroken where it is required and missing, or installed and will not start."""
    name, setting = NAMES.get(channel, channel), REQUIRED_BY.get(channel)
    if find(channel, driver) is None:
        if setting and environ.get(setting) == "1":
            raise BrowserBroken(f"{name} is required here ({setting}=1) but is not installed.")
        raise SkipTest(f"{name} is not installed.")
    try:
        return driver.chromium.launch(channel=channel, headless=True)
    except Exception as failure:
        raise BrowserBroken(
            f"{name} is installed but did not start: {reason(failure)}"
        ) from None
