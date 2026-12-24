/*
 * Progressive enhancement only.
 *
 * Every control on this page is a real <form method="post"> that works with
 * JavaScript disabled and lands on the synchronous server path. This file only
 * intercepts those forms to make them feel immediate. Nothing here is ever the
 * only way to do something.
 *
 * Model output is never rendered as markup by this file. Streaming text is
 * inserted with textContent; when a stream ends the finished message is replaced
 * by a server-rendered fragment produced by the trusted chat_text filter, so the
 * escaping rules live in exactly one place.
 */
(() => {
  const form = document.getElementById("chat-composer");
  if (!form) return;

  const input = form.querySelector("textarea");
  const messages = document.getElementById("chat-messages");
  const sendButton = document.getElementById("chat-send");
  const status = document.getElementById("chat-status");
  const waitingText = status.textContent;
  const csrf = form.querySelector("[name=csrfmiddlewaretoken]");
  const modeSelect = document.getElementById("chat-mode");

  // A question typed on the application's home arrives in a POST, so it is in no
  // address. This page then takes Chat's own: a refresh, or coming back to it,
  // opens a new chat rather than asking to send that form again.
  // Which means a refresh drops the words, so the composer says so until Send.
  const chat = new URL(form.action);
  const draftNote = document.getElementById("draft-note");
  const showDraftNote = (on) => {
    draftNote.hidden = !on;
    if (on) input.setAttribute("aria-describedby", draftNote.id);
    else input.removeAttribute("aria-describedby");
  };
  if (location.pathname !== chat.pathname) {
    history.replaceState(null, "", `${chat.pathname}?new=1`);
    if (input.value) showDraftNote(true);
  }

  const canStream =
    "EventSource" in window && modeSelect && modeSelect.value !== "search";

  // Open at the latest message - but only when there are messages. An empty
  // conversation scrolled to its bottom hid the starter questions above.
  if (
    !new URLSearchParams(location.search).has("messages") &&
    messages.querySelector(".chat-message")
  ) {
    messages.scrollTop = messages.scrollHeight;
    // Drawn simply, an answer is read from its first line: a short conversation is
    // opened at the last question, and a link to one message (the way back from its
    // source) at that message.
    const linked = location.hash.startsWith("#message-")
      && document.getElementById(location.hash.slice(1));
    const questions = messages.querySelectorAll(".chat-user");
    const first = linked && messages.contains(linked) ? linked : questions[questions.length - 1];
    if (first && document.body.classList.contains("personal")) {
      messages.scrollTop += first.getBoundingClientRect().top
        - messages.getBoundingClientRect().top - 8;
    }
  }

  const scrollDown = () => { messages.scrollTop = messages.scrollHeight; };

  let submitting = false;
  let active = null;

  const setBusy = (busy) => {
    submitting = busy;
    sendButton.disabled = busy && !active;
    status.hidden = !busy;
    if (busy) form.setAttribute("aria-busy", "true");
    else form.removeAttribute("aria-busy");
  };

  const avatar = document.getElementById("chat-avatar");

  // The same shape _chat_message.html renders, so the finished fragment that
  // replaces this bubble does not jump: an answer is an avatar beside a bubble
  // holding its header and body; a question is a plain pill.
  const bubble = (role, text) => {
    const article = document.createElement("article");
    article.className = `chat-message chat-${role}`;
    const body = document.createElement("div");
    body.className = "message-body";
    body.textContent = text || "";
    let meta;
    if (role === "user") {
      meta = document.createElement("div");
      meta.className = "message-meta";
      meta.textContent = "You";
      article.append(meta, body);
    } else {
      meta = document.createElement("header");
      meta.className = "message-meta";
      const author = document.createElement("span");
      author.className = "message-author";
      author.textContent = "Digital Brain";
      meta.append(author);
      const wrap = document.createElement("div");
      wrap.className = "message-bubble";
      wrap.append(meta, body);
      if (avatar) article.append(avatar.content.cloneNode(true));
      article.append(wrap);
    }
    const empty = messages.querySelector(".chat-empty");
    if (empty) empty.remove();
    messages.append(article);
    scrollDown();
    return { article, body, meta };
  };

  const showStop = (on) => {
    sendButton.textContent = on ? "Stop" : "Send";
    sendButton.dataset.state = on ? "stop" : "send";
    sendButton.disabled = false;
  };

  const finish = async (payload, assistant, text) => {
    if (active) { active.close(); active = null; }
    showStop(false);
    setBusy(false);
    try {
      const response = await fetch(payload.fragment, {
        headers: { "X-Requested-With": "fetch" },
      });
      if (response.ok) {
        const holder = document.createElement("div");
        // Server-rendered, already escaped by the chat_text filter.
        holder.innerHTML = await response.text();
        const rendered = holder.firstElementChild;
        if (rendered) {
          assistant.article.replaceWith(rendered);
          wireMessage(rendered);
        }
      }
    } catch {
      assistant.body.textContent = text;
    }
    assistant.article.removeAttribute("data-status");
    scrollDown();
  };

  // `existing` is an answer already on the page - one resumed after its first
  // request was lost - rather than a bubble made for a question just sent.
  const stream = (payload, existing) => {
    const assistant = existing || bubble("assistant", "");
    assistant.article.dataset.status = "streaming";
    let text = "";
    let tools = null;
    showStop(true);

    const source = new EventSource(payload.stream);
    active = source;
    let reconnecting = false;

    // Back after a dropped connection: the server replays from the last event
    // this page received, so the text simply carries on.
    source.addEventListener("open", () => {
      if (!reconnecting) return;
      reconnecting = false;
      status.hidden = true;
    });

    source.addEventListener("delta", (event) => {
      try {
        text += JSON.parse(event.data).t || "";
      } catch { return; }
      assistant.body.textContent = text;
      scrollDown();
    });

    source.addEventListener("tool", (event) => {
      let info;
      try { info = JSON.parse(event.data); } catch { return; }
      if (!tools) {
        tools = document.createElement("p");
        tools.className = "chat-tool";
        assistant.body.before(tools);
      }
      tools.textContent = `Searching sources: ${info.detail || info.name}`;
      scrollDown();
    });

    source.addEventListener("title", (event) => {
      let name;
      try { name = JSON.parse(event.data).title; } catch { return; }
      if (!name) return;
      const heading = document.querySelector(".conversation-title h2");
      if (heading) heading.textContent = name;
      const field = document.getElementById("rename-title");
      if (field) field.value = name;
      const current = document.querySelector(".conversation-link[aria-current]");
      if (current) {
        const label = current.querySelector("strong");
        if (label) label.textContent = name;
      }
    });

    // A server "error" frame: the answer failed, and the worker says why. A
    // dropped connection raises an "error" event too, but with no data - that
    // one is onerror's below.
    source.addEventListener("error", (event) => {
      if (!event.data) return;
      let message = "The answer could not be completed.";
      try { message = JSON.parse(event.data).message || message; } catch { /* malformed */ }
      assistant.body.textContent = text || message;
      finish(payload, assistant, text || message);
    });

    source.addEventListener("done", () => {
      if (tools) tools.remove();
      finish(payload, assistant, text);
    });

    source.onerror = () => {
      if (active !== source) return;
      // Refused outright (the server was too busy to start it): nothing is
      // running, so the answer is shown as it stands.
      if (source.readyState === EventSource.CLOSED) {
        finish(payload, assistant, text);
        return;
      }
      // Dropped mid-answer, on a server that keeps writing it (Redis): the
      // browser reconnects by itself, sending the last event it has, and the
      // answer carries on from there. Nothing is asked of the model again.
      if (payload.resumes) {
        reconnecting = true;
        status.textContent = "Connection lost. Reconnecting…";
        status.hidden = false;
        return;
      }
      // Dropped mid-answer. The browser would reconnect by itself, and
      // opening this stream again starts the answer again - a second paid
      // call - so it is closed here instead. The server's worker sees its
      // reader gone and saves the row; what it saved is then shown.
      source.close();
      active = null;
      showStop(false);
      sendButton.disabled = true;
      status.textContent = "Connection lost. Checking what was saved…";
      status.hidden = false;
      settle(payload, assistant, text);
    };
  };

  // How long to wait for a dropped answer's worker to save its row. It notices
  // the reader has gone at its next write, a heartbeat at most ten seconds
  // away, and then stops.
  const SETTLE_TRIES = 40;
  const SETTLE_MS = 1500;

  const settle = async (payload, assistant, text) => {
    for (let attempt = 0; attempt < SETTLE_TRIES; attempt += 1) {
      await new Promise((resume) => window.setTimeout(resume, SETTLE_MS));
      try {
        const response = await fetch(payload.fragment, {
          headers: { "X-Requested-With": "fetch" },
        });
        if (response.ok) {
          const holder = document.createElement("div");
          holder.innerHTML = await response.text();
          const saved = holder.firstElementChild;
          if (saved && saved.dataset.status !== "streaming") break;
        }
      } catch { /* still unreachable; ask again */ }
    }
    status.textContent = waitingText;
    finish(payload, assistant, text);
  };

  const stop = async () => {
    if (!active || !active.stopUrl) return;
    try {
      await fetch(active.stopUrl, {
        method: "POST",
        headers: { "X-CSRFToken": csrf.value, "X-Requested-With": "fetch" },
      });
    } catch { /* the stream will end on its own */ }
  };

  form.addEventListener("submit", async (event) => {
    if (sendButton.dataset.state === "stop") {
      event.preventDefault();
      stop();
      return;
    }
    if (submitting) { event.preventDefault(); return; }
    if (!canStream) { setBusy(true); return; }

    event.preventDefault();
    const question = input.value.trim();
    if (!question) return;
    setBusy(true);
    showDraftNote(false);
    bubble("user", question);
    input.value = "";

    let payload;
    try {
      const response = await fetch(form.action || location.pathname, {
        method: "POST",
        headers: {
          "X-CSRFToken": csrf.value,
          "X-Digital-Brain-Stream": "1",
          "X-Requested-With": "fetch",
        },
        body: formData(question),
      });
      if (response.status === 409) {
        // This exact send was already saved: show it rather than ask again.
        const duplicate = await response.json();
        location.assign(duplicate.redirect);
        return;
      }
      if (!response.ok) throw new Error("start failed");
      payload = await response.json();
    } catch {
      // Fall back to the plain form post rather than losing the question. It
      // carries the same submission key, so if the first request was saved
      // after all, the server shows that conversation instead of asking twice.
      input.value = question;
      setBusy(false);
      form.submit();
      return;
    }
    renewSubmission();
    const hidden = form.querySelector("[name=conversation]");
    if (!hidden) {
      const field = document.createElement("input");
      field.type = "hidden";
      field.name = "conversation";
      field.value = payload.conversation;
      form.append(field);
    }
    stream(payload);
    active.stopUrl = payload.stop;
  });

  function formData(question) {
    const data = new FormData();
    data.append("csrfmiddlewaretoken", csrf.value);
    data.append("question", question);
    const hidden = form.querySelector("[name=conversation]");
    if (hidden) data.append("conversation", hidden.value);
    if (modeSelect) data.append("mode", modeSelect.value);
    // Everything else the form would post, including controls that belong to it
    // from elsewhere on the page through form="chat-composer" - the graph
    // version picker for a new conversation is one. Building this list by hand
    // is how that one was once left out, and every answer quietly came from
    // the published graph instead of the version the reader chose.
    const taken = new Set(["csrfmiddlewaretoken", "question", "conversation", "mode"]);
    for (const element of form.elements) {
      if (!element.name || taken.has(element.name) || element.disabled) continue;
      if ((element.type === "checkbox" || element.type === "radio") && !element.checked) continue;
      data.append(element.name, element.value);
    }
    return data;
  }

  // A new one-time key for the next send, once this one is safely started.
  function renewSubmission() {
    const field = form.querySelector("[name=submission]");
    if (!field) return;
    if (crypto.randomUUID) {
      field.value = crypto.randomUUID();
      return;
    }
    // randomUUID needs a secure context; plain HTTP to a named host is not one.
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 0x0f) | 0x40; // version 4
    bytes[8] = (bytes[8] & 0x3f) | 0x80; // RFC 4122 variant
    const hex = [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
    field.value = `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
  }

  // An answer saved as streaming that nothing is producing: the request that
  // would have opened its stream was lost, or the server restarted. Open it
  // now. The server starts at most one stream per answer, so a second tab
  // doing the same is simply refused. Only the latest can be in flight. With
  // Redis an answer still being written is opened too, and replayed from its
  // first word.
  const stranded = [...messages.querySelectorAll(".chat-assistant[data-resume]")].pop();
  if (canStream && stranded) {
    const payload = {
      stream: stranded.dataset.resume,
      fragment: stranded.dataset.fragment,
      stop: stranded.dataset.stop,
      resumes: "resumes" in stranded.dataset,
    };
    const body = stranded.querySelector(".message-body");
    body.textContent = "";
    stranded.removeAttribute("data-resume");
    setBusy(true);
    stream(payload, { article: stranded, body });
    active.stopUrl = payload.stop;
  }

  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  });

  // Restores the composer when the page is reached through bfcache. Only then:
  // pageshow also fires on an ordinary load, and closing the stream there shut
  // the one a stranded answer had just resumed before it was even requested.
  window.addEventListener("pageshow", (event) => {
    if (!event.persisted) return;
    if (active) { active.close(); active = null; }
    showStop(false);
    setBusy(false);
  });

  // The rename form ships visible so it works without JavaScript. Only once JS is
  // running do we collapse it behind a toggle.
  const renameForm = document.getElementById("rename-form");
  const renameToggle = document.querySelector("[data-rename-toggle]");
  if (renameForm && renameToggle) {
    renameForm.classList.add("collapsed");
    renameToggle.hidden = false;
    renameToggle.addEventListener("click", () => {
      renameForm.classList.toggle("collapsed");
      const menu = renameToggle.closest(".nav-disclosure");
      if (menu) menu.open = false;
      if (!renameForm.classList.contains("collapsed")) {
        const field = renameForm.querySelector("input[type=text]");
        field.focus();
        field.select();
      }
    });
  }

  // A citation badge and the source it points at light up together, and
  // choosing a badge opens that source. Without this the badge is still the
  // number, and the chip still carries the same number.
  function wireCitations(root) {
    const chips = [...root.querySelectorAll(".source-chip[data-numbers]")];
    const chipFor = (number) =>
      chips.find((chip) => chip.dataset.numbers.split(" ").includes(number));
    root.querySelectorAll(".cite[data-cite]").forEach((badge) => {
      const chip = chipFor(badge.dataset.cite);
      if (!chip) return;
      badge.tabIndex = 0;
      badge.setAttribute("role", "button");
      const title = chip.querySelector(".chip-title");
      if (title) badge.title = title.textContent;
      const light = (on) => chip.classList.toggle("is-lit", on);
      badge.addEventListener("pointerenter", () => light(true));
      badge.addEventListener("pointerleave", () => light(false));
      badge.addEventListener("focus", () => light(true));
      badge.addEventListener("blur", () => light(false));
      const open = () => {
        // In a simple workspace the source is a link that opens over the answer.
        if (chip.matches("a")) { chip.click(); return; }
        const more = chip.closest(".more-sources");
        if (more) more.open = true;
        chip.open = true;
        chip.scrollIntoView({ block: "nearest", behavior: "smooth" });
      };
      badge.addEventListener("click", open);
      badge.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          open();
        }
      });
    });
  }

  function wireMessage(root) {
    wireCitations(root);
    if (!(navigator.clipboard && window.isSecureContext)) return;
    root.querySelectorAll("[data-copy]").forEach((button) => {
      button.hidden = false;
      button.addEventListener("click", async () => {
        const body = button.closest(".chat-message").querySelector(".message-body");
        try {
          await navigator.clipboard.writeText(button.dataset.plain || body.textContent.trim());
          const original = button.textContent;
          button.textContent = "Copied";
          window.setTimeout(() => { button.textContent = original; }, 1500);
        } catch {
          button.textContent = "Copy failed";
        }
      });
    });
  }

  messages.querySelectorAll(".chat-message").forEach(wireMessage);
})();
