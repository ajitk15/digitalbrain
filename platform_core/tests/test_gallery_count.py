"""How many applications a picture of the Overview shows (Run 11 confirmation, E27).

The gallery's figure added recent links to table rows, so twelve applications were
reported as thirteen in view. These hold the count to the applications themselves:
an application named twice is one, and the two ways of drawing it are said apart.
"""

from django.urls import reverse

from .desktop_fixture import Workspace
from .test_browser import BrowserTestCase
from .test_desktop_gallery import MEASURE, WINDOWS

DRAWN = ("recent_links_whole", "application_rows_whole", "application_cards_whole",
         "application_alone_whole")


class ApplicationCountTests(BrowserTestCase):
    def counted(self, window, user=None):
        if user:
            self.sign_in(user)
        self.page.set_viewport_size(dict(zip(("width", "height"), WINDOWS[window], strict=True)))
        self.open("dashboard")
        self.page.wait_for_load_state("networkidle")
        measured = self.page.evaluate(MEASURE)
        return measured["applications_in_view"], tuple(measured[key] for key in DRAWN)

    def in_window(self, box, link="a"):
        """The applications whose `box` is whole in the window, read apart from the count:
        how many fit depends on the machine's font, which is wider on Linux."""
        height = self.page.viewport_size["height"]
        return [
            found.query_selector(link).get_attribute("href").split("/")[2]
            for found in self.page.query_selector_all(box)
            if (place := found.bounding_box()) and place["y"] + place["height"] <= height
        ]

    def test_twelve_applications_are_never_counted_as_thirteen(self):
        Workspace(self).build().fleet()
        for window in WINDOWS:
            with self.subTest(window):
                count, drawn = self.counted(window)
                recent = self.in_window(".resume-list li")
                rows = self.in_window(".app-row", ".app-cell a")
                self.assertEqual(len(self.page.query_selector_all(".app-row")), 12)
                self.assertEqual(drawn, (5, len(rows), 0, 0))
                self.assertEqual(count, len(set(recent) | set(rows)))
                # Five are links and rows both: what the old figure counted twice.
                self.assertLessEqual(count, 12)
                if window == "1920x1080":
                    self.assertGreater(len(rows), 5)
                    self.assertLess(count, drawn[0] + drawn[1])
        self.assertNoScriptErrors()

    def test_one_application_is_one_and_none_is_none(self):
        work = Workspace(self).build()
        for window in WINDOWS:
            with self.subTest(window):
                self.assertEqual(self.counted(window, work.contributor), (1, (0, 0, 0, 1)))
                self.assertEqual(self.counted(window, work.newcomer), (0, (0, 0, 0, 0)))

    def test_a_link_to_a_part_of_an_application_is_not_an_application(self):
        """Connector kinds are drawn as cards inside one application."""
        self.open("connector-new", self.app.pk)
        self.assertGreater(len(self.page.query_selector_all("main .app-card")), 1)
        measured = self.page.evaluate(MEASURE)
        self.assertEqual(
            (measured["applications_in_view"], measured["application_cards_whole"]), (0, 0))

    def test_the_list_of_every_application_counts_its_rows(self):
        Workspace(self).build().fleet()
        self.page.set_viewport_size({"width": 1920, "height": 1080})
        self.page.goto(f"{self.live_server_url}{reverse('applications')}")
        measured = self.page.evaluate(MEASURE)
        self.assertEqual(measured["applications_in_view"], measured["application_rows_whole"])
        self.assertEqual(measured["applications_in_view"], 12)
