/*
 * Focus mode: hides the top bar and narrows the sidebar to its rail, so the graph
 * or the conversation fills the window and the application's sections stay a press
 * away.
 *
 * This file is loaded in <head> WITHOUT defer, on purpose. navigation.js is
 * deferred, so the sidebar visibly paints and then collapses; the same flash here
 * would mean the entire chrome vanishing after first paint. Writing one class on
 * documentElement before the first paint is the fix, and a blocking external
 * script is the only CSP-legal way to do it - inline <script> is forbidden by
 * script-src 'self'. Nothing below <html> is touched, so this cannot race the
 * parser.
 *
 * It deliberately never touches sidebar.hidden. navigation.js owns that property,
 * so leaving focus mode restores whatever sidebar preference the user had. It only
 * paints that preference early: a minimized sidebar drawn whole and then narrowed
 * moves the page under somebody already reading it.
 *
 * The preference key is read from <html> and written back to the same place. It
 * used to be declared twice - once here and once on the button - and the button's
 * copy rendered without the user id, because application_nav is an inclusion tag
 * whose context holds only `application`, so `request` was undefined in it. The
 * toggle wrote a key nothing read, and focus mode silently reset on every
 * navigation. One declaration cannot drift from itself.
 */
(() => {
  const root = document.documentElement;
  const key = root.dataset.focusKey;

  const paint = (on) => root.classList.toggle("focus-mode", on);

  // Before first paint: no flash of full chrome.
  try {
    paint(key && localStorage.getItem(key) === "on");
  } catch {
    paint(false);
  }

  try {
    const sidebar = root.dataset.sidebarKey;
    if (sidebar && localStorage.getItem(sidebar) === "collapsed") {
      root.classList.add("sidebar-collapsed");
    }
  } catch {
    /* Drawn whole, as it is without script. */
  }

  document.addEventListener("DOMContentLoaded", () => {
    const toggle = document.getElementById("focus-toggle");
    if (!toggle) {
      // No toggle on this screen: never strand the user in a chrome-less page.
      paint(false);
      return;
    }

    const apply = (on) => {
      paint(on);
      toggle.setAttribute("aria-pressed", String(on));
      const label = on ? "Exit focus mode (Escape)" : "Enter focus mode";
      toggle.setAttribute("aria-label", label);
      toggle.title = label;
      try {
        if (key) localStorage.setItem(key, on ? "on" : "off");
      } catch {
        /* private mode: the preference simply does not persist */
      }
    };

    toggle.hidden = false;
    apply(root.classList.contains("focus-mode"));

    toggle.addEventListener("click", () =>
      apply(!root.classList.contains("focus-mode"))
    );

    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape") return;
      if (!root.classList.contains("focus-mode")) return;
      // Let an open disclosure or dialog have Escape first.
      if (event.target.closest && event.target.closest("details[open] > summary, dialog[open]")) {
        return;
      }
      apply(false);
      toggle.focus();
    });
  });
})();
