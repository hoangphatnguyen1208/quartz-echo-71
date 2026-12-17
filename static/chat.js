"use strict";

const get = (id) => document.getElementById(id);
const thread = get("thread");
const input = get("question");
const send = get("send");
const dialog = get("history");
const storageKey = "optibot.chats.v1";
let chats = [];
let current = null;
let pending = null;

try {
  const saved = JSON.parse(localStorage.getItem(storageKey) || "[]");
  if (Array.isArray(saved)) chats = saved;
} catch {
  // Private browsing can disable storage. Chat still works in memory.
}

function saveHistory() {
  try {
    localStorage.setItem(storageKey, JSON.stringify(chats));
  } catch {
    dialog.querySelector("p").textContent = "Browser storage is unavailable. New chats will only last for this session.";
  }
}

function element(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text) el.textContent = text;
  return el;
}

function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  const use = document.createElementNS(ns, "use");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", "#" + name);
  svg.append(use);
  return svg;
}

function resizeInput() {
  input.style.height = "auto";
  input.style.height = input.scrollHeight + "px";
  send.disabled = !input.value.trim() || Boolean(pending);
  get("counter").hidden = input.value.length < 1800;
  get("counter").textContent = input.value.length + "/2000";
}

function showConversation(active) {
  document.body.classList.toggle("chat", active);
  get("welcome").hidden = active;
  get("suggestions").hidden = active;
  thread.hidden = !active;
  input.placeholder = active ? "Ask a follow-up question…" : "Ask a question about OptiSigns…";
}

function addTurn(question) {
  const article = element("article");
  const bot = element("div", "bot");
  const response = element("div", "response");
  response.append(element("p", "author", "OptiBot"));
  bot.append(element("div", "avatar"), response);
  article.append(element("p", "user", question), bot);
  thread.append(article);
  return response;
}

// Never interpret model output as HTML. Only retrieved source URLs are clickable.
function renderInline(parent, text, sources) {
  const pattern = /(\*\*[^*\n]+\*\*|`[^`\n]+`|\[[^\]\n]+\]\([^)\n]+\))/g;
  for (const token of text.split(pattern)) {
    const link = token.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
    if (link && sources.includes(link[2])) {
      const anchor = element("a", "", link[1]);
      anchor.href = link[2];
      anchor.target = "_blank";
      anchor.rel = "noopener noreferrer";
      parent.append(anchor);
    } else if (token.startsWith("**") && token.endsWith("**")) {
      parent.append(element("strong", "", token.slice(2, -2)));
    } else if (token.startsWith("`") && token.endsWith("`")) {
      parent.append(element("code", "", token.slice(1, -1)));
    } else {
      parent.append(link ? link[1] : token);
    }
  }
}

function renderAnswer(response, turn) {
  const sources = turn.sources.filter((url) => /^https:\/\/support\.optisigns\.com\/hc\/en-us\/articles\/\d+/.test(url));
  const body = element("div", "answer");
  for (const line of turn.answer.split("\n")) {
    if (!line.trim()) continue;
    const item = line.match(/^\s*([-*•]|\d+[.)])\s+(.+)$/);
    if (item) {
      const tag = /^\d/.test(item[1]) ? "ol" : "ul";
      if (body.lastChild?.localName !== tag) body.append(element(tag));
      const li = element("li");
      renderInline(li, item[2], sources);
      body.lastChild.append(li);
    } else {
      const paragraph = element("p");
      renderInline(paragraph, line, sources);
      body.append(paragraph);
    }
  }
  response.append(body);

  for (const url of sources) {
    const link = element("a", "source");
    link.href = url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.append(element("span", "", "Article URL:"), url, icon("external"));
    response.append(link);
  }
  const copy = element("button", "copy");
  copy.append(icon("copy"), "Copy answer");
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText([turn.answer, ...sources.map((url) => "Article URL: " + url)].join("\n"));
      copy.textContent = "Copied";
    } catch {
      copy.textContent = "Clipboard unavailable";
    }
    setTimeout(() => copy.replaceChildren(icon("copy"), "Copy answer"), 1700);
  };
  response.append(copy);
}

function openChat(chat = null) {
  pending?.abort();
  pending = null;
  current = chat;
  thread.replaceChildren();
  showConversation(Boolean(chat));
  if (chat) {
    for (const turn of chat.turns) renderAnswer(addTurn(turn.question), turn);
    thread.scrollTop = thread.scrollHeight;
  }
  input.value = "";
  resizeInput();
  dialog.close();
  input.focus();
}

async function submit(question) {
  if (!question || pending) return;
  const controller = new AbortController();
  pending = controller;
  showConversation(true);
  input.value = "";
  resizeInput();
  const response = addTurn(question);
  const status = element("p", "pending", "Searching the help center…");
  response.append(status);
  thread.scrollTop = thread.scrollHeight;
  const history = (current?.turns || []).slice(-4).map((turn) => ({
    question: turn.question, answer: turn.answer.slice(0, 8000)
  }));
  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, history }),
      signal: controller.signal
    });
    const data = await res.json();
    if (controller.signal.aborted) return;
    if (!res.ok) {
      status.className = "error";
      status.textContent = typeof data.detail === "string" ? data.detail : "Please check your question.";
      return;
    }

    status.remove();
    const turn = { question, answer: data.answer, sources: data.sources };
    renderAnswer(response, turn);
    current ??= { turns: [] };
    current.turns.push(turn);
    chats = [current, ...chats.filter((chat) => chat !== current)].slice(0, 20);
    saveHistory();
  } catch {
    if (controller.signal.aborted) return;
    status.className = "error";
    status.textContent = "Couldn’t reach OptiBot. Check your connection and try again.";
  } finally {
    if (pending === controller) {
      pending = null;
      if (status.className === "error") {
        const retry = element("button", "retry", "Try again");
        retry.onclick = () => {
          if (pending) return;
          response.closest("article").remove();
          submit(question);
        };
        response.append(retry);
      }
      resizeInput();
      // Keep the beginning of long answers in view.
      thread.scrollTop = Math.min(thread.scrollHeight, response.closest("article").offsetTop - thread.offsetTop - 12);
      if (matchMedia("(pointer: fine)").matches) input.focus();
    }
  }
}

function renderHistory() {
  const list = get("chats");
  list.replaceChildren();
  if (!chats.length) list.append(element("p", "", "Your chats will appear here after your first answer."));
  for (const chat of chats) {
    const row = element("div");
    const open = element("button");
    const title = chat.turns[0].question;
    open.append(icon("message"), element("span", "", title));
    open.onclick = () => openChat(chat);
    const remove = element("button", "plain");
    remove.setAttribute("aria-label", "Delete chat: " + title);
    remove.append(icon("delete"));
    remove.onclick = () => {
      chats = chats.filter((item) => item !== chat);
      saveHistory();
      if (current === chat) openChat();
      renderHistory();
    };
    row.append(open, remove);
    list.append(row);
  }
}

get("composer").onsubmit = (event) => {
  event.preventDefault();
  submit(input.value.trim());
};
input.oninput = resizeInput;
input.onkeydown = (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    get("composer").requestSubmit();
  }
};
get("new-chat").onclick = () => openChat();
get("show-history").onclick = () => {
  renderHistory();
  dialog.showModal();
};
dialog.querySelector("button").onclick = () => dialog.close();
for (const button of get("suggestions").querySelectorAll("button")) {
  button.onclick = () => submit(button.textContent.trim());
}
resizeInput();
