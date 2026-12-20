/* A workspace drawn simply, and the sample while it is presented.

   Finding a workspace and finding notes are two boxes here, and the first is in
   a panel, so Ctrl+K opens it. While presenting, Escape finds the way out. */
(() => {
  const picker = document.querySelector(".workspace-picker");
  const box = picker && picker.querySelector("input[type=search]");
  if (picker) {
    // Before switcher.js, which puts the cursor in the box only where it is drawn.
    document.addEventListener("keydown", (event) => {
      if (event.key.toLowerCase() !== "k" || !(event.ctrlKey || event.metaKey)) return;
      if (event.shiftKey || event.altKey || document.querySelector("dialog[open]")) return;
      picker.open = true;
    }, true);
    picker.addEventListener("toggle", () => { if (picker.open) box.focus(); });
  }

  document.querySelectorAll("[data-focus-mode]").forEach((button) => {
    const toggle = document.getElementById("focus-toggle");
    if (!toggle) return;
    button.hidden = false;
    button.addEventListener("click", () => toggle.click());
  });

  // Restored by Back rather than asked for again, a form holds a key that was
  // used: sent as it is, a new question would open the old one's answer.
  window.addEventListener("pageshow", (event) => {
    if (!event.persisted || !crypto.randomUUID) return;
    document.querySelectorAll("form[data-fresh] input[name=submission]")
      .forEach((field) => { field.value = crypto.randomUUID(); });
  });

  const exit = document.getElementById("demo-exit");
  if (exit) {
    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      if (document.querySelector("dialog[open]")) return;
      if (document.documentElement.classList.contains("focus-mode")) return;
      if (event.target.closest("input, textarea, select, details[open]")) return;
      exit.focus();
    });
  }
})();
