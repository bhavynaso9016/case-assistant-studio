// Small vanilla JS client for the Case Assistant Studio API.
const state = { assistants: [], current: null, history: [], last: null };
const $ = (id) => document.getElementById(id);

async function api(path, options = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...options });
  const isJson = (res.headers.get("content-type") || "").includes("application/json");
  const body = isJson ? await res.json() : await res.text();
  if (!res.ok) {
    const detail = typeof body === "object" ? body.detail : body;
    const message = Array.isArray(detail) ? detail.map((d) => d.msg).join("; ") : detail;
    throw new Error(body.hint ? `${message} – ${body.hint}` : message || `HTTP ${res.status}`);
  }
  return body;
}

function showError(message) {
  $("error").textContent = message;
  $("error").hidden = !message;
}

function selectAssistant(assistant) {
  state.current = assistant;
  state.history = [];
  document.querySelectorAll("#assistants button").forEach((b) => b.classList.toggle("active", b.dataset.id === assistant.id));
  $("a-name").textContent = assistant.name;
  $("a-desc").textContent = assistant.description;
  $("starters").replaceChildren(...assistant.conversation_starters.map((text) => {
    const b = document.createElement("button");
    b.textContent = text;
    b.onclick = () => { $("message").focus(); $("message").placeholder = `${text}…`; };
    return b;
  }));
  ["message", "send", "export"].forEach((id) => ($(id).disabled = false));
  $("answer").hidden = true;
  $("rate").hidden = true;
  $("meta").textContent = "";
  showError("");
}

async function send() {
  const message = $("message").value.trim();
  if (!message) return showError("Please paste some text first.");
  showError("");
  $("send").disabled = true;
  $("status").textContent = "Working…";
  try {
    const reply = await api(`/api/assistants/${state.current.id}/chat`, {
      method: "POST",
      body: JSON.stringify({ message, history: state.history }),
    });
    state.history.push({ role: "user", content: message }, { role: "assistant", content: reply.text });
    $("answer").textContent = reply.data ? JSON.stringify(reply.data, null, 2) : reply.text;
    $("answer").hidden = false;
    state.last = { message, reply: reply.text };
    $("rate").hidden = false;
    const warn = reply.format_ok ? "" : ` · format warning: ${reply.format_error}`;
    $("meta").textContent = `${reply.provider}/${reply.model} · ${reply.output_tokens} output tokens` +
      (reply.sources.length ? ` · sources: ${reply.sources.join(", ")}` : "") + warn;
  } catch (err) {
    showError(err.message);
  } finally {
    $("send").disabled = false;
    $("status").textContent = "";
  }
}

async function rate(rating) {
  if (!state.last) return;
  try {
    await api(`/api/assistants/${state.current.id}/feedback`, {
      method: "POST",
      body: JSON.stringify({ rating, ...state.last, comment: $("comment").value.trim() }),
    });
    $("rate").hidden = true;
    $("comment").value = "";
    $("status").textContent = "Thanks, feedback saved.";
  } catch (err) {
    showError(err.message);
  }
}

async function exportSheet() {
  try {
    const text = await api(`/api/assistants/${state.current.id}/export`);
    $("answer").textContent = text;
    $("answer").hidden = false;
    $("rate").hidden = true;
    $("meta").textContent = "Setup sheet for a custom GPT or Claude Project";
  } catch (err) {
    showError(err.message);
  }
}

async function init() {
  try {
    const [health, assistants] = await Promise.all([api("/health"), api("/api/assistants")]);
    $("provider").textContent = health.provider === "mock" ? "offline demo mode" : `provider: ${health.provider}`;
    state.assistants = assistants;
    $("assistants").replaceChildren(...assistants.map((a) => {
      const li = document.createElement("li");
      const b = document.createElement("button");
      b.textContent = a.name;
      b.dataset.id = a.id;
      b.onclick = () => selectAssistant(a);
      li.append(b);
      return li;
    }));
  } catch (err) {
    showError(`Could not load assistants: ${err.message}`);
  }
  $("send").onclick = send;
  $("export").onclick = exportSheet;
  $("up").onclick = () => rate("up");
  $("down").onclick = () => rate("down");
}

init();
