// Small vanilla JS client. Text from the API is always inserted with textContent, never as HTML.
const $ = (id) => document.getElementById(id);
const state = { claimId: "", assistants: [], last: null };

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

async function api(path, body) {
  const options = body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {};
  const res = await fetch(path, options);
  const isJson = (res.headers.get("content-type") || "").includes("application/json");
  const data = isJson ? await res.json() : await res.text();
  if (!res.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail;
    throw new Error([detail || `HTTP ${res.status}`, data.hint].filter(Boolean).join(" – "));
  }
  return data;
}

// Runs an action, disables its button meanwhile and shows errors in one place.
async function run(button, action) {
  $("error").hidden = true;
  if (button) button.disabled = true;
  try {
    await action();
  } catch (err) {
    $("error").textContent = err.message;
    $("error").hidden = false;
  } finally {
    if (button) button.disabled = false;
  }
}

const germanDate = (iso) => iso.split("-").reverse().join(".");

function passage(source, open) {
  return el("details", { open, className: "passage" },
    el("summary", { textContent: `${source.ref} · Version ${source.version}, gültig ab ${germanDate(source.valid_from)} · ${source.owner}` }),
    el("blockquote", { textContent: source.passage }));
}

function notes(list) {
  return el("ul", { className: "warnings" }, ...list.map((text) => el("li", { textContent: text })));
}

async function searchHotline() {
  const r = await api("/api/hotline/search", { question: $("question").value });
  const parts = [el("p", { className: r.found ? "answer" : "answer none", textContent: r.answer })];
  if (r.hint) parts.push(el("p", { textContent: r.hint }));
  if (r.to_check.length) parts.push(notes(r.to_check));
  if (r.source) parts.push(el("h3", { textContent: "Quelle" }), passage(r.source, true));
  if (r.alternatives.length) {
    parts.push(el("h3", { textContent: "Weitere Passagen" }), ...r.alternatives.map((s) => passage(s, false)));
  }
  $("hotline-result").replaceChildren(...parts);
}

async function processClaim() {
  const r = await api("/api/claims/process", { text: $("claim-text").value, claim_id: state.claimId });
  const rows = r.known.map((k) => el("tr", {},
    el("th", { textContent: k.label, scope: "row" }),
    el("td", { textContent: k.key === "date" ? germanDate(k.value) : k.value }),
    el("td", { className: "meta", textContent: k.source })));
  const message = el("textarea", { rows: 12, value: r.message, ariaLabel: "Rückfrage an den Kunden" });
  const later = el("button", { className: "secondary", textContent: "Auf Wiedervorlage legen (3 Tage)" });
  later.onclick = () => run(later, async () => {
    const due = new Date(Date.now() + 3 * 86400000).toISOString().slice(0, 10);
    const name = r.claim_id || r.type_name;
    const res = await api("/api/followups", { text: `Antwort des Kunden zu ${name} prüfen`, source: `Schadenmeldung ${name}`, owner: "Schadenabteilung", due });
    later.textContent = res.added ? "Liegt auf Wiedervorlage" : "Lag schon auf Wiedervorlage";
  });
  $("claim-result").replaceChildren(
    el("h3", { textContent: `${r.type_name}: schon bekannt` }),
    el("div", { className: "scroll" }, el("table", {}, el("tbody", {}, ...rows))),
    el("h3", { textContent: "Es fehlt noch" }),
    el("p", { textContent: r.missing.join(", ") || "nichts" }),
    notes([...r.warnings, ...r.rejected]),
    el("h3", { textContent: "Rückfrage an den Kunden" }), message,
    el("p", { className: "meta", textContent: r.notice }),
    el("div", { className: "row" }, later));
}

async function loadFollowUps() {
  const items = await api("/api/followups");
  $("items").replaceChildren(...items.map((i) => {
    const button = el("button", { className: "secondary", textContent: "Erledigt" });
    const note = el("input", { value: i.maybe_done ? `Laut Notiz: ${i.maybe_done}` : "", placeholder: "Wie geklärt?", ariaLabel: `Notiz zu: ${i.text}`, maxLength: 300 });
    button.onclick = () => run(button, async () => {
      await api(`/api/followups/${i.id}/close`, { note: note.value });
      await loadFollowUps();
    });
    return el("tr", {},
      el("td", { textContent: i.due_text }),
      el("td", {}, i.text, ...i.warnings.map((w) => el("span", { className: "chip", textContent: w }))),
      el("td", { textContent: i.owner || "offen" }),
      el("td", { className: "meta", textContent: i.source }),
      el("td", {}, el("div", { className: "close" }, note, button)));
  }));
}

function selectAssistant() {
  const a = state.assistants.find((x) => x.id === $("assistant").value);
  $("a-desc").textContent = `${a.department} · ${a.description}`;
  $("message").placeholder = a.conversation_starters[0] || "Text einfügen";
  showAnswer("", []);
}

function showAnswer(text, steps, meta = "") {
  $("answer").textContent = text;
  $("answer").hidden = !text;
  $("steps").replaceChildren(...steps.map((s) => el("li", { textContent: `${s.ok ? "ok" : "Fehler"}: ${s.tool} → ${s.preview}` })));
  $("meta").textContent = meta;
  $("rate").hidden = true;
}

async function send() {
  const message = $("message").value;
  const r = await api(`/api/assistants/${$("assistant").value}/chat`, { message });
  const masked = Object.entries(r.masked).map(([kind, n]) => `${n} ${kind}`).join(", ");
  showAnswer(r.data ? JSON.stringify(r.data, null, 2) : r.text, r.steps,
    [r.notice, `${r.provider}/${r.model}`, masked && `vor dem Senden maskiert: ${masked}`, r.format_error].filter(Boolean).join(" · "));
  state.last = { message, reply: r.text };
  $("rate").hidden = false;
}

async function rate(rating) {
  await api(`/api/assistants/${$("assistant").value}/feedback`, { rating, ...state.last, comment: $("comment").value });
  $("rate").hidden = true;
  $("comment").value = "";
  $("meta").textContent = "Danke, die Rückmeldung ist gespeichert.";
}

function showTab(name) {
  document.querySelectorAll("main > section").forEach((s) => { s.hidden = s.id !== `tab-${name}`; });
  document.querySelectorAll("nav button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  $("error").hidden = true;
  if (name === "followups") run(null, loadFollowUps);
}

async function init() {
  document.querySelectorAll("nav button").forEach((b) => { b.onclick = () => showTab(b.dataset.tab); });
  $("hotline-form").onsubmit = (e) => { e.preventDefault(); run(e.submitter, searchHotline); };
  $("claim-run").onclick = (e) => run(e.target, processClaim);
  $("claim-text").oninput = () => { state.claimId = ""; };
  $("brief").onclick = (e) => run(e.target, async () => {
    $("brief-text").textContent = (await api("/api/followups/brief")).markdown;
    $("brief-text").hidden = false;
  });
  $("assistant").onchange = selectAssistant;
  $("send").onclick = (e) => run(e.target, send);
  $("example").onclick = (e) => run(e.target, async () => {
    $("message").value = (await api(`/api/assistants/${$("assistant").value}`)).example_input;
  });
  $("guide").onclick = (e) => run(e.target, async () => showAnswer(await api(`/api/assistants/${$("assistant").value}/guide`), []));
  document.querySelectorAll("[data-rating]").forEach((b) => { b.onclick = () => run(b, () => rate(b.dataset.rating)); });

  const [health, claims, assistants] = await Promise.all([api("/health"), api("/api/claims"), api("/api/assistants")]);
  $("provider").textContent = health.provider === "mock" ? "Demo ohne KI-Modell" : `KI-Modell: ${health.provider}`;
  $("claim-examples").replaceChildren(...claims.map((c) => {
    const b = el("button", { className: "secondary", textContent: `${c.claim_id}: ${c.subject}` });
    b.onclick = () => run(b, async () => {
      $("claim-text").value = await api(`/api/claims/${c.claim_id}`);
      state.claimId = c.claim_id;
      $("claim-result").replaceChildren();
    });
    return b;
  }));
  state.assistants = assistants;
  $("assistant").replaceChildren(...assistants.map((a) => el("option", { value: a.id, textContent: a.name })));
  selectAssistant();
}

run(null, init);
