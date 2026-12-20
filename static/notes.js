/* Forms that hold something somebody made: written notes and chosen files.

   Each works with script off. This adds three things. A note is saved with
   Ctrl+Enter and is not lost to a stray Escape; a form that takes a while says
   so and cannot be pressed twice; and a chosen file says, before it is sent,
   whether its words can be searched. */
(() => {
  // Ctrl+Enter is this script's, so it is offered only with it; in a popup too.
  document.documentElement.classList.add("has-keys");
  const changed = (form) =>
    [...form.querySelectorAll("input:not([type=hidden]), textarea")]
      .some((field) => field.value.trim() !== field.defaultValue.trim());
  const unsaved = (root) =>
    [...root.querySelectorAll("form[data-keep]")].some((form) => !form.dataset.sent && changed(form));
  const leave = () => window.confirm("Leave without saving? What you wrote will be lost.");

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || !(event.ctrlKey || event.metaKey)) return;
    const form = event.target.closest && event.target.closest("form[data-keep]");
    if (!form) return;
    event.preventDefault();
    form.requestSubmit();
  });

  // A popup asks before it goes; modal.js listens for the answer.
  document.addEventListener("modal:closing", (event) => {
    if (unsaved(event.target) && !leave()) event.preventDefault();
  });
  window.addEventListener("beforeunload", (event) => {
    if (unsaved(document)) event.preventDefault();
  });

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (event.defaultPrevented && !form.matches("form[data-keep]")) return;
    if (form.matches("form[data-keep]")) {
      if (form.dataset.sent && !form.closest("dialog")) { event.preventDefault(); return; }
      form.dataset.sent = "true";
    }
    if (!form.matches("form[data-once]")) return;
    if (form.dataset.sent) { event.preventDefault(); return; }
    form.dataset.sent = "true";
    form.setAttribute("aria-busy", "true");
    const button = event.submitter || form.querySelector("button:not([type=button])");
    if (button) {
      button.dataset.label = button.textContent;
      button.textContent = form.dataset.once;
    }
  });
  // Come back to with the browser's Back: the form is as it was before it was sent.
  window.addEventListener("pageshow", (event) => {
    if (!event.persisted) return;
    document.querySelectorAll("form[data-sent]").forEach((form) => {
      delete form.dataset.sent;
      form.removeAttribute("aria-busy");
      const button = form.querySelector("button[data-label]");
      if (button) button.textContent = button.dataset.label;
    });
  });

  // Whether what was just chosen can be searched, while it can still be changed.
  document.addEventListener("change", (event) => {
    const input = event.target;
    const form = input.matches && input.matches("input[type=file]") && input.closest("form[data-searchable]");
    if (!form) return;
    const said = form.querySelector(".file-outlook");
    if (!said) return;
    const readable = form.dataset.searchable.split(" ");
    const files = [...input.files];
    const kept = files.filter((file) => {
      const name = file.name.toLowerCase();
      return !readable.some((suffix) => name.endsWith(suffix));
    });
    said.hidden = !files.length;
    const some = files.length - kept.length;
    said.textContent = !kept.length
      ? `${files.length === 1 ? "This file" : `All ${files.length} files`} can be searched once read.`
      : files.length === 1
        ? `${files[0].name} will be saved, but its words cannot be searched.`
        : `${some} of ${files.length} can be searched once read. The other${kept.length === 1 ? "" : "s"}, such as ${kept[0].name}, will only be saved.`;
  });
})();
