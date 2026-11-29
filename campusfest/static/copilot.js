const dialog = document.querySelector("#copilot-dialog");

for (const opener of document.querySelectorAll("[data-open-copilot]")) {
  opener.addEventListener("click", () => dialog.showModal());
}

const chat = document.querySelector("#chat-form");
if (chat) {
  const question = document.querySelector("#chat-question");
  const feed = document.querySelector("#copilot-body");
  const status = document.querySelector("#chat-status");
  const ask = chat.querySelector("button");
  const history = [];
  const numbers = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });

  function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text) element.textContent = text;
    if (className) element.className = className;
    return element;
  }

  function amount(value) {
    return value === null ? "—" : `${value < 0 ? "−" : ""}₹${numbers.format(Math.abs(value))}`;
  }

  function addEvidence(container, evidence) {
    for (const source of evidence) {
      const details = node("details", "", "chat-evidence");
      details.append(node("summary", `Source figures · ${source.as_of} · ${source.mode}`));
      const event = source.event;
      details.append(node("p", `${numbers.format(event.verified)} verified attendees · ${amount(event.net_spend_inr)} event net spend`));
      const rows = node("ul");
      for (const row of source.campaigns) {
        const showUp = row.registered_show_up_pct === null ? "unavailable" : `${row.registered_show_up_pct.toFixed(1)}%`;
        rows.append(node("li", `${row.name} · ${showUp} show-up · ${amount(row.net_spend_inr)} net spend · ${amount(row.cost_per_visitor_inr)} per visitor`));
      }
      details.append(rows, node("p", source.sources.join(" · "), "citation"));
      container.append(details);
    }
  }

  function draftField(form, label, name, value, options = {}) {
    const wrapper = node("label", label, "field");
    const input = node(options.multiline ? "textarea" : "input");
    input.name = name;
    if (options.type) input.type = options.type;
    if (options.limit) input.maxLength = options.limit;
    if (options.multiline) input.rows = 2;
    input.required = options.required ?? false;
    input.value = value ?? "";
    wrapper.append(input);
    form.append(wrapper);
  }

  function addDraft(container, draft) {
    const form = node("form", "", "draft-form");
    form.append(node("h3", "Review task draft"), node("p", draft.campaign_name));
    draftField(form, "Task title", "title", draft.title, { required: true, limit: 160 });
    draftField(form, "Owner", "owner", draft.owner, { required: true, limit: 100 });
    draftField(form, "Due date", "due_date", draft.due_date, { type: "date" });
    draftField(form, "Notes", "notes", draft.notes, { multiline: true, limit: 1000 });
    const actions = node("div", "", "inline-actions");
    const confirm = node("button", "Confirm task");
    confirm.type = "submit";
    const update = node("p");
    update.setAttribute("role", "status");
    actions.append(confirm, update);
    form.append(actions);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      confirm.disabled = true;
      update.textContent = "Saving task…";
      const payload = new FormData(form);
      payload.set("csrf_token", dialog.dataset.csrf);
      payload.set("campaign_id", draft.campaign_id);
      payload.set("request_key", draft.request_key);
      try {
        const response = await fetch(dialog.dataset.tasks, { method: "POST", headers: { Accept: "application/json" }, body: payload });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || "Task could not be saved.");
        const link = node("a", "Open task board");
        link.href = result.url;
        update.replaceChildren(document.createTextNode("Task saved. "), link);
        for (const input of form.querySelectorAll("input, textarea")) input.readOnly = true;
      } catch (error) {
        confirm.disabled = false;
        update.textContent = error.message;
      }
    });
    container.append(form);
  }

  chat.addEventListener("submit", async (event) => {
    event.preventDefault();
    const message = question.value.trim();
    if (!message || ask.disabled) return;
    ask.disabled = true;
    status.textContent = "Reading this snapshot…";
    const userBubble = node("p", message, "chat-user");
    feed.append(userBubble);
    question.value = "";
    feed.scrollTop = feed.scrollHeight;
    try {
      const response = await fetch(dialog.dataset.chat, {
        method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": dialog.dataset.csrf },
        body: JSON.stringify({ message, history: history.slice(-8), as_of: dialog.dataset.asOf,
          mode: dialog.dataset.mode, campaign_id: dialog.dataset.campaign,
          show_up_percent: Number(dialog.dataset.showUp), walk_ins: Number(dialog.dataset.walkIns) }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "This request could not be answered.");
      const reply = node("section", "", "chat-reply");
      reply.append(node("p", result.answer, "chat-answer"));
      if (result.draft) addDraft(reply, result.draft);
      addEvidence(reply, result.evidence);
      feed.append(reply);
      history.push({ role: "user", text: message }, { role: "assistant", text: result.answer.slice(0, 2000) });
      status.textContent = "";
      userBubble.scrollIntoView({ block: "start" });
    } catch (error) {
      userBubble.remove();
      question.value = message;
      status.textContent = error.message;
    } finally {
      ask.disabled = false;
    }
  });

  for (const button of dialog.querySelectorAll("[data-prompt]")) {
    button.addEventListener("click", () => {
      if (ask.disabled) return;
      question.value = button.dataset.prompt;
      chat.requestSubmit();
    });
  }
}
