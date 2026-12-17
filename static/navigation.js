/* The sidebar: full or a rail of icons on a desktop, a drawer on a phone.

   On a desktop it never goes away. Minimized it is a rail, so the application's
   sections stay one press away and the width goes to the page; the preference is
   kept and painted before first paint by focus.js. A phone has no room for a
   rail: there it is a drawer, and the application's own bar is moved above the
   page, where one row holds every section. */
(() => {
  const root = document.documentElement;
  const toggle = document.getElementById("sidebar-toggle");
  const sidebar = document.getElementById("workspace-sidebar");
  const close = document.getElementById("sidebar-close");
  const backdrop = document.getElementById("sidebar-backdrop");
  if (!toggle || !sidebar || !close || !backdrop) return;
  const shell = document.querySelector(".shell");
  const topbar = document.querySelector(".topbar");
  const bar = sidebar.querySelector(".application-bar");
  const links = [...sidebar.querySelectorAll(".application-menu a, .workspace-menu a")];
  const mobile = window.matchMedia("(max-width: 700px)");
  const key = root.dataset.sidebarKey;
  let collapsed = root.classList.contains("sidebar-collapsed");
  let drawerOpen = false;

  function apply() {
    const phone = mobile.matches;
    const hidden = phone && !drawerOpen;
    if (bar) {
      if (phone) shell.prepend(bar);
      else close.after(bar);
    }
    if (hidden && sidebar.contains(document.activeElement)) toggle.focus();
    sidebar.hidden = hidden;
    close.hidden = !phone;
    backdrop.hidden = !(phone && drawerOpen);
    shell.inert = topbar.inert = phone && drawerOpen;
    root.classList.toggle("sidebar-collapsed", phone ? hidden : collapsed);
    root.classList.toggle("drawer-open", phone && drawerOpen);
    const open = phone ? drawerOpen : !collapsed;
    toggle.setAttribute("aria-expanded", String(open));
    const label = phone
      ? (open ? "Close navigation" : "Open navigation")
      : (open ? "Minimize navigation" : "Expand navigation");
    toggle.setAttribute("aria-label", label);
    toggle.title = label;
    // A rail shows icons alone, so a pointer is told what each one is.
    links.forEach((link) => {
      if (!phone && collapsed) link.title = link.textContent.trim();
      else link.removeAttribute("title");
    });
    if (phone && drawerOpen) close.focus();
  }
  toggle.hidden = false;
  toggle.addEventListener("click", () => {
    if (mobile.matches) drawerOpen = !drawerOpen;
    else {
      collapsed = !collapsed;
      try { if (key) localStorage.setItem(key, collapsed ? "collapsed" : "expanded"); }
      catch { /* Persistence is optional. */ }
    }
    apply();
  });
  function dismiss() {
    drawerOpen = false;
    apply();
    toggle.focus();
  }
  close.addEventListener("click", dismiss);
  backdrop.addEventListener("click", dismiss);
  document.addEventListener("keydown", (event) => {
    if (!mobile.matches || !drawerOpen || document.querySelector("dialog[open]")) return;
    if (event.key === "Escape") { event.preventDefault(); dismiss(); }
    if (event.key !== "Tab") return;
    const controls = [...sidebar.querySelectorAll("a, button, summary")]
      .filter((element) => element.getClientRects().length && !element.hidden);
    const first = controls[0];
    const last = controls[controls.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  });
  mobile.addEventListener("change", () => { drawerOpen = false; apply(); });

  // The organizations folded away stay folded: somebody who finds applications
  // with Ctrl+K has no use for the tree on every page.
  const tree = sidebar.querySelector(".workspace-tree");
  if (tree && key) {
    const treeKey = `${key}.tree`;
    try { if (localStorage.getItem(treeKey) === "closed") tree.open = false; }
    catch { /* Open, as it is drawn. */ }
    tree.addEventListener("toggle", (event) => {
      if (event.target !== tree) return;
      try { localStorage.setItem(treeKey, tree.open ? "open" : "closed"); }
      catch { /* Persistence is optional. */ }
    });
  }
  apply();
})();
