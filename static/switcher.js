/* The application switcher: the top bar's "Find an application", as you type.

   The box is an ordinary form onto /applications/, which is what Enter does
   with no row chosen and what it is with script off. This only fetches that
   same page and lists its `data-switch` links underneath, as text, so what may
   be opened and how it is ranked is decided in one place, on the server. */
(() => {
  const form = document.querySelector("[data-switcher]");
  if (!form) return;
  const input = form.querySelector("input[type=search]");
  const panel = form.querySelector(".switcher-results");
  const status = form.querySelector("[role=status]");
  const hint = form.querySelector("kbd");
  const SHOWN = 8;
  // What a row is called where this is drawn: the simple view never says application.
  const noun = form.closest(".workspace-picker") ? "workspace" : "application";
  let request = null;
  let timer = 0;
  let active = -1;
  let asked = null;

  hint.hidden = false;
  panel.setAttribute("role", "listbox");
  panel.setAttribute("aria-label", noun === "workspace" ? "Workspaces" : "Applications");
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-controls", panel.id);
  input.setAttribute("aria-expanded", "false");
  input.setAttribute("aria-keyshortcuts", "Control+K");

  const options = () => [...panel.querySelectorAll("[role=option]")];

  function choose(index) {
    const rows = options();
    active = rows.length ? (index + rows.length) % rows.length : -1;
    rows.forEach((row, at) => row.setAttribute("aria-selected", String(at === active)));
    if (active < 0) input.removeAttribute("aria-activedescendant");
    else {
      input.setAttribute("aria-activedescendant", rows[active].id);
      rows[active].scrollIntoView({ block: "nearest" });
    }
  }

  function close() {
    clearTimeout(timer);
    if (request) request.abort();
    request = null;
    asked = null;
    active = -1;
    panel.hidden = true;
    panel.replaceChildren();
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
    status.textContent = "";
  }

  function draw(page, query) {
    const links = [...page.querySelectorAll("a[data-switch]")];
    panel.replaceChildren();
    links.slice(0, SHOWN).forEach((link, at) => {
      const row = document.createElement("a");
      const name = document.createElement("strong");
      const place = document.createElement("small");
      row.id = `switcher-option-${at}`;
      row.href = link.getAttribute("href");
      const here = row.getAttribute("href") === form.dataset.current;
      if (here) row.classList.add("is-here");
      row.tabIndex = -1;
      row.setAttribute("role", "option");
      name.textContent = link.textContent.trim();
      place.textContent = [
        here ? "Open now" : "", link.hasAttribute("data-pinned") ? "Pinned" : "", link.dataset.place,
      ].filter(Boolean).join(" · ");
      row.append(name, place);
      panel.append(row);
    });
    if (!links.length) {
      const none = document.createElement("p");
      none.textContent = `No ${noun} you can open matches.`;
      panel.append(none);
    }
    panel.hidden = false;
    input.setAttribute("aria-expanded", "true");
    status.textContent = links.length
      ? `${links.length > SHOWN ? `First ${SHOWN} shown` : links.length} - use the arrow keys`
      : `No ${noun} matches`;
    // A search has a first answer, so Enter opens it; before one, Enter is the
    // form's own, which opens the whole list.
    choose(query && links.length ? 0 : -1);
  }

  async function ask() {
    const query = input.value.trim();
    if (query === asked) return;
    asked = query;
    if (request) request.abort();
    const mine = request = new AbortController();
    const url = new URL(form.action, location.href);
    if (query) url.searchParams.set("q", query);
    try {
      const response = await fetch(url, { signal: mine.signal, credentials: "same-origin" });
      // Signed out meanwhile: the form still works, and says so on its page.
      if (!response.ok || new URL(response.url).pathname !== url.pathname) return close();
      const text = await response.text();
      if (mine !== request) return;
      draw(new DOMParser().parseFromString(text, "text/html"), query);
    } catch (error) {
      if (error.name !== "AbortError") close();
    }
  }

  input.addEventListener("input", () => {
    // The rows listed answered the last text, so Enter must not open one now.
    choose(-1);
    clearTimeout(timer);
    timer = setTimeout(ask, 150);
  });
  input.addEventListener("focus", ask);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !panel.hidden) { event.preventDefault(); close(); return; }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (panel.hidden) { ask(); return; }
      choose(event.key === "ArrowDown" ? active + 1 : active < 0 ? -1 : active - 1);
    }
    if (event.key === "Enter" && active >= 0) {
      event.preventDefault();
      location.assign(options()[active].href);
    }
  });
  form.addEventListener("focusout", (event) => {
    if (!form.contains(event.relatedTarget)) close();
  });
  // A press on a row must not take focus from the box first: that closes it.
  panel.addEventListener("mousedown", (event) => event.preventDefault());
  document.addEventListener("keydown", (event) => {
    if (event.key.toLowerCase() !== "k" || !(event.ctrlKey || event.metaKey)) return;
    if (event.shiftKey || event.altKey || document.querySelector("dialog[open]")) return;
    if (!input.getClientRects().length) return;
    event.preventDefault();
    input.focus();
    input.select();
  });
})();
