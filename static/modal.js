/* Short forms reuse their ordinary URL and POST contract. */
(() => {
  const dialog = document.createElement("dialog");
  dialog.className = "modal";
  dialog.id = "app-modal";
  const body = document.createElement("div");
  body.className = "modal-body";
  // A header close outside the body, so every render keeps it. With script off
  // there is no dialog - the link navigated - so it needs no fallback.
  const dismiss = document.createElement("button");
  dismiss.type = "button";
  dismiss.className = "modal-dismiss";
  dismiss.setAttribute("aria-label", "Close");
  dismiss.textContent = "×";
  dialog.append(dismiss, body);
  document.body.append(dialog);
  let opener = null;
  let request = null;
  let generation = 0;
  let submitting = false;
  // Anything on the page may ask for it to stay: `notes.js`, for a note not saved.
  const staying = () =>
    !body.dispatchEvent(new CustomEvent("modal:closing", { bubbles: true, cancelable: true }));
  function close() { if (!submitting && !staying()) dialog.close(); }
  dismiss.addEventListener("click", close);
  dialog.addEventListener("cancel", (event) => { if (submitting || staying()) event.preventDefault(); });
  dialog.addEventListener("click", (event) => { if (event.target === dialog) close(); });
  dialog.addEventListener("close", () => {
    generation += 1;
    request?.abort();
    body.replaceChildren();
    // The page is where it was left: giving focus back must not move it.
    if (opener?.isConnected) opener.focus({ preventScroll: true });
    opener = null;
  });
  function focusContent() {
    const target = body.querySelector(".errorlist") ||
      (body.querySelector("button.danger") ? body.querySelector("[data-modal-close]") :
        body.querySelector("input:not([type=hidden]), select, textarea")) || body.querySelector("h1");
    if (target) { if (!target.matches("input, select, textarea, button, a")) target.tabIndex = -1; target.focus(); }
  }
  function status(message) {
    let notice = body.querySelector(".modal-status");
    if (!notice) {
      notice = document.createElement("p");
      notice.className = "notice notice-error modal-status";
      notice.setAttribute("role", "alert");
      notice.tabIndex = -1;
      body.prepend(notice);
    }
    notice.textContent = message;
    notice.focus();
  }
  function render(markup, url) {
    const parsed = new DOMParser().parseFromString(markup, "text/html");
    const main = parsed.querySelector("main");
    if (!main) throw new Error("No form page");
    main.querySelectorAll(".breadcrumbs, .application-menu, .tabs, .skip-link").forEach((node) => node.remove());
    body.replaceChildren(...main.childNodes);
    const heading = body.querySelector("h1, h2");
    if (heading) {
      heading.id = "app-modal-title";
      dialog.setAttribute("aria-labelledby", heading.id);
      dialog.removeAttribute("aria-label");
    } else {
      dialog.removeAttribute("aria-labelledby");
      dialog.setAttribute("aria-label", "Edit details");
    }
    if (!body.querySelector("[data-modal-close]")) {
      const cancel = document.createElement("button");
      cancel.type = "button";
      cancel.className = "button secondary";
      cancel.textContent = "Cancel";
      cancel.dataset.modalClose = "";
      // Beside the primary button, not on a line of its own under the help text -
      // unless the popup holds several forms, where one Cancel at the foot serves all.
      const actions = body.querySelector(".actions");
      const forms = body.querySelectorAll("form");
      const primary = forms.length === 1 ? [...forms[0].querySelectorAll("button[type=submit], button:not([type])")].pop() : null;
      if (actions) actions.append(cancel);
      else if (primary) primary.after(cancel);
      else body.append(cancel);
    }
    body.querySelectorAll("[data-modal-close]").forEach((control) => {
      control.addEventListener("click", (event) => { event.preventDefault(); close(); });
    });
    body.querySelectorAll("form").forEach((form) => {
      // Read the attribute, never `form.action`: a control named "action" (the
      // hidden field several forms use to say which button was meant) shadows
      // that property, and the POST then went to "[object HTMLInputElement]".
      if (!form.getAttribute("action")) form.setAttribute("action", url);
      const target = new URL(form.getAttribute("action"), window.location.href).href;
      form.addEventListener("submit", async (event) => {
        if (event.defaultPrevented || form.getAttribute("enctype") === "multipart/form-data" || (form.getAttribute("method") || "get").toLowerCase() !== "post") return;
        event.preventDefault();
        if (submitting || form.dataset.outcomeUnknown) return;
        const data = new FormData(form);
        if (event.submitter?.name) data.append(event.submitter.name, event.submitter.value);
        const buttons = [...form.querySelectorAll("button[type=submit], button:not([type]), input[type=submit]")];
        const enabledButtons = buttons.filter((button) => !button.disabled);
        enabledButtons.forEach((button) => { button.disabled = true; });
        submitting = true;
        form.setAttribute("aria-busy", "true");
        let uncertain = false;
        let landedAway = false;
        try {
          const response = await fetch(target, { method: "POST", body: data,
            // The second header rides along a redirect, so the page it lands on knows it
            // is about to be opened properly and keeps what it has to say until then.
            headers: { "X-Requested-With": "fetch", "X-Modal-Form": new URL(target).pathname }, credentials: "same-origin", redirect: "follow", signal: AbortSignal.timeout(30000) });
          if (!response.ok) {
            uncertain = response.status >= 500;
            status(uncertain ? "The server could not confirm the result. Close this window and check the list before trying again." :
              "This request could not be saved. Your entries are still here. Close this window if you need to sign in again.");
            return;
          }
          const landed = new URL(response.url);
          if (landed.pathname !== new URL(target).pathname) { landedAway = true; window.location.assign(landed.href); return; }
          render(await response.text(), target);
          focusContent();
        } catch {
          uncertain = true;
          status("The connection was interrupted and the result is unknown. Close this window and check the list before trying again.");
        } finally {
          submitting = false;
          form.removeAttribute("aria-busy");
          if (form.isConnected && !landedAway) delete form.dataset.sent;
          if (uncertain) form.dataset.outcomeUnknown = "true";
          else enabledButtons.forEach((button) => { button.disabled = false; });
        }
      });
    });
  }
  document.addEventListener("click", async (event) => {
    const link = event.target.closest("a[data-modal]");
    if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
    event.preventDefault();
    if (submitting) return;
    request?.abort();
    request = new AbortController();
    const ticket = ++generation;
    opener = link;
    const title = document.createElement("h1");
    title.id = "app-modal-title";
    title.textContent = "Loading…";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "button secondary";
    cancel.textContent = "Cancel";
    cancel.addEventListener("click", close);
    body.replaceChildren(title, cancel);
    dialog.setAttribute("aria-labelledby", title.id);
    if (!dialog.open) dialog.showModal();
    cancel.focus();
    try {
      const response = await fetch(link.href, { headers: { "X-Requested-With": "fetch" }, credentials: "same-origin", signal: request.signal });
      if (!response.ok) throw new Error("Page unavailable");
      // Expired sessions belong on the real sign-in page, not inside a popup.
      if (new URL(response.url).pathname !== new URL(link.href).pathname) {
        if (ticket === generation) window.location.assign(response.url);
        return;
      }
      const markup = await response.text();
      if (ticket !== generation || !dialog.open) return;
      render(markup, link.href);
      focusContent();
      // The link named a place in the page (`reading.source_read`): go to it.
      if (link.hash) body.querySelector(`#${CSS.escape(link.hash.slice(1))}`)?.scrollIntoView({ block: "center" });
    } catch (error) {
      if (ticket !== generation || error.name === "AbortError") return;
      close();
      window.location.assign(link.href);
    }
  });
})();
