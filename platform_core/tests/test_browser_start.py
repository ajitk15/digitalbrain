"""A missing browser, a broken one and a working one are three outcomes.

`EdgeDesktopTests` used to turn every launch failure into "Edge is not
installed", so a present and broken Edge passed as a skip. No browser is needed
here: the driver is a stand-in, and `find` says whether one is installed.
"""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import SkipTest

from django.test import SimpleTestCase

from . import browsers

LAUNCH_LOG = (
    "BrowserType.launch: Target page, context or browser has been closed\n"
    "Browser logs:\n<launching> C:\\Program Files (x86)\\Microsoft\\Edge\\msedge.exe "
    "--user-data-dir=C:\\Users\\someone\\AppData\\Local\\Temp\\profile"
)


def driver(outcome):
    def launch(**kwargs):
        if isinstance(outcome, Exception):
            raise outcome
        return (outcome, kwargs)

    return SimpleNamespace(chromium=SimpleNamespace(launch=launch))


def here(channel, driver=None):
    return Path("msedge.exe")


def nowhere(channel, driver=None):
    return None


class BrowserStartTests(SimpleTestCase):
    def test_a_browser_that_is_not_installed_skips_and_says_so(self):
        with self.assertRaisesMessage(SkipTest, "Edge is not installed."):
            browsers.start(driver("never"), "msedge", environ={}, find=nowhere)

    def test_a_missing_browser_a_job_requires_fails(self):
        with self.assertRaisesMessage(
            browsers.BrowserBroken, "Edge is required here (DIGITAL_BRAIN_REQUIRE_EDGE=1)"
        ):
            browsers.start(
                driver("never"), "msedge", environ={"DIGITAL_BRAIN_REQUIRE_EDGE": "1"},
                find=nowhere,
            )

    def test_requiring_chrome_does_not_require_edge(self):
        with self.assertRaises(SkipTest):
            browsers.start(
                driver("never"), "msedge", environ={"DIGITAL_BRAIN_REQUIRE_BROWSER": "1"},
                find=nowhere,
            )

    def test_an_installed_browser_that_will_not_start_fails_and_is_never_a_skip(self):
        for environ in ({}, {"DIGITAL_BRAIN_REQUIRE_EDGE": "1"}):
            with self.subTest(environ=environ), self.assertRaises(browsers.BrowserBroken) as raised:
                browsers.start(
                    driver(RuntimeError(LAUNCH_LOG)), "msedge", environ=environ, find=here
                )
            said = str(raised.exception)
            self.assertIn("Edge is installed but did not start", said)
            self.assertIn("has been closed", said)
            self.assertNotIn("someone", said)
            self.assertNotIn("<launching>", said)
            # Nothing chained either: a traceback prints the whole log.
            self.assertIsNone(raised.exception.__cause__)
            self.assertTrue(raised.exception.__suppress_context__)

    def test_a_reason_names_nobodys_folder(self):
        for text in (r"spawn C:\Users\someone\AppData\x.exe", "spawn /home/someone/x"):
            self.assertNotIn("someone", browsers.reason(OSError(text)))
        self.assertEqual(browsers.reason(OSError("")), "OSError")

    def test_a_working_browser_is_returned_as_the_one_asked_for(self):
        browser, kwargs = browsers.start(driver("running"), "msedge", environ={}, find=here)
        self.assertEqual(browser, "running")
        self.assertEqual(kwargs, {"channel": "msedge", "headless": True})

    def test_it_is_looked_for_where_each_system_installs_it(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        environ = {"ProgramFiles(x86)": str(folder)}
        find = browsers.executable
        # On another system the relative Windows path is one odd file name.
        target = Path(str(folder), browsers.PLACES["msedge"]["win32"])
        self.assertIsNone(find("msedge", platform="win32", environ=environ))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("")
        self.assertEqual(find("msedge", platform="win32", environ=environ), target)
        self.assertIsNone(find("msedge", platform="win32", environ={}))
        self.assertIsNone(find("msedge", platform="plan9", environ=environ))
