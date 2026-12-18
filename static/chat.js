"use strict";

const get = (id) => document.getElementById(id);
const thread = get("thread");
const input = get("question");
const send = get("send");
const stop = get("stop");
const dialog = get("history");
const storageKey = "optibot.chats.v1";
const articleUrl = /^https:\/\/support\.optisigns\.com\/hc\/en-us\/articles\/\d+(?:-[^\s<>()[\]]+)?$/;
const articleLine = /^(?:[-*•#>`_\s]|\d+[.)])*article\s+url[\s*_`]*:/i;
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
  send.hidden = Boolean(pending);
  stop.hidden = !pending;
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

function renderText(body, text, sources) {
  const content = document.createDocumentFragment();
  for (const line of text.split("\n")) {
    if (!line.trim() || articleLine.test(line)) continue;
    const item = line.match(/^\s*([-*•]|\d+[.)])\s+(.+)$/);
    if (item) {
      const tag = /^\d/.test(item[1]) ? "ol" : "ul";
      if (content.lastChild?.localName !== tag) content.append(element(tag));
      const li = element("li");
      renderInline(li, item[2], sources);
      content.lastChild.append(li);
    } else {
      const paragraph = element("p");
      renderInline(paragraph, line, sources);
      content.append(paragraph);
    }
  }
  body.replaceChildren(content);
}

function renderAnswer(response, turn) {
  const sources = turn.sources.filter((url) => typeof url === "string" && articleUrl.test(url));
  const body = element("div", "answer");
  renderText(body, turn.answer, sources);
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

function nearBottom() {
  return thread.scrollHeight - thread.scrollTop - thread.clientHeight < 32;
}

async function* streamEvents(body) {
  const reader = body.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let remainder = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      const lines = (remainder + decoder.decode(value, { stream: !done })).split("\n");
      remainder = done ? "" : lines.pop();
      for (const line of lines) {
        if (line.trim()) yield JSON.parse(line);
      }
      if (done) return;
    }
  } finally {
    reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

async function submit(question) {
  if (!question || pending) return;
  const follow = nearBottom();
  const focusStop = document.activeElement === send;
  const controller = new AbortController();
  pending = controller;
  showConversation(true);
  input.value = "";
  resizeInput();
  if (focusStop) stop.focus({ preventScroll: true });
  const response = addTurn(question);
  const status = element("p", "pending", "Searching the help center…");
  const draft = element("div", "answer");
  draft.setAttribute("aria-live", "off");
  response.append(status, draft);
  if (follow) thread.scrollTop = thread.scrollHeight;
  const history = (current?.turns || []).slice(-4).map((turn) => ({
    question: turn.question, answer: turn.answer.slice(0, 8000)
  }));
  let text = "";
  let turn;
  let failure = "Couldn’t reach OptiBot. Check your connection and try again.";
  try {
    const res = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/x-ndjson" },
      body: JSON.stringify({ question, history }),
      signal: controller.signal
    });
    if (!res.ok) {
      const data = await res.json().catch(() => null);
      failure = typeof data?.detail === "string" ? data.detail : "Please check your question.";
      return;
    }
    failure = "The answer was interrupted. Please try again.";
    for await (const event of streamEvents(res.body)) {
      if (pending !== controller || controller.signal.aborted) return;
      if (event.type === "delta" && typeof event.text === "string") {
        const follow = nearBottom();
        text += event.text;
        const visible = text.replace(/\[([^\]\n]+)\]\([^\)\n]*(?:\)|$)/gm, "$1")
          .replace(/\bhttps?:\/\/[^\s<>]*/gi, "");
        renderText(draft, visible, []);
        if (draft.firstChild && status.className === "pending") {
          status.classList.add("checking");
          status.textContent = "Draft · Checking sources…";
        }
        if (follow) thread.scrollTop = thread.scrollHeight;
        continue;
      }
      if (event.type === "done" && typeof event.answer === "string" && event.answer.trim() && Array.isArray(event.sources)) {
        turn = { question, answer: event.answer, sources: event.sources };
      } else if (event.type === "error" && typeof event.detail === "string" && event.detail) {
        failure = event.detail;
      }
      break;
    }
  } catch {
    // A disconnect or malformed event takes the same retry path as an incomplete stream.
  } finally {
    if (pending === controller) {
      const follow = nearBottom();
      const restoreFocus = document.activeElement === stop;
      pending = null;
      draft.remove();
      if (turn && !controller.signal.aborted) {
        status.remove();
        renderAnswer(response, turn);
        current ??= { turns: [] };
        current.turns.push(turn);
        chats = [current, ...chats.filter((chat) => chat !== current)].slice(0, 20);
        saveHistory();
      } else {
        status.className = controller.signal.aborted ? "stopped" : "error";
        status.textContent = controller.signal.aborted ? "Answer stopped." : failure;
        const retry = element("button", "retry", "Try again");
        retry.onclick = () => {
          if (pending) return;
          response.closest("article").remove();
          submit(question);
        };
        response.append(retry);
      }
      resizeInput();
      if (restoreFocus) input.focus({ preventScroll: true });
      if (follow) thread.scrollTop = thread.scrollHeight;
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
stop.onclick = () => pending?.abort();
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
