/* NanoCode web UI. Vanilla JS, no build step. */
(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const el = {
    app: $("#app"),
    sidebar: $("#sidebar"),
    backdrop: $("#backdrop"),
    menuBtn: $("#menuBtn"),
    sidebarClose: $("#sidebarClose"),
    projectBtn: $("#projectBtn"),
    projectPath: $("#projectPath"),
    cpuVal: $("#cpuVal"),
    cpuBar: $("#cpuBar"),
    ramVal: $("#ramVal"),
    ramBar: $("#ramBar"),
    diskVal: $("#diskVal"),
    diskBar: $("#diskBar"),
    toolsVal: $("#toolsVal"),
    modelsVal: $("#modelsVal"),
    activeModel: $("#activeModel"),
    poolState: $("#poolState"),
    poolDot: $("#poolDot"),
    version: $("#version"),
    topbarState: $("#topbarState"),
    workspace: $("#workspace"),
    greeting: $("#greeting"),
    chat: $("#chat"),
    composer: $("#composer"),
    input: $("#input"),
    sendBtn: $("#sendBtn"),
    stopBtn: $("#stopBtn"),
    sheet: $("#sheet"),
    sheetBackdrop: $("#sheetBackdrop"),
    sheetTitle: $("#sheetTitle"),
    sheetBody: $("#sheetBody"),
    sheetClose: $("#sheetClose"),
    projectModal: $("#projectModal"),
    projectClose: $("#projectClose"),
    projectCancel: $("#projectCancel"),
    projectChoose: $("#projectChoose"),
    browseUp: $("#browseUp"),
    browsePath: $("#browsePath"),
    browseGo: $("#browseGo"),
    browseList: $("#browseList"),
    browseError: $("#browseError"),
  };

  const state = {
    chatId: null,
    messages: [],
    generating: false,
    genId: null,
    project: "",
    model: { provider_label: "—", model: "—", mode: "auto", spec: "" },
    toolsCount: 0,
    modelsCount: 0,
    sys: null,
    poolState: "loading",
    sheetKind: null,
    browseCurrent: "",
    browseParent: "",
    autoScroll: true,
    pendingRender: null,
    pendingArticle: null,
    pendingText: "",
    greetingIndex: 0,
    greetingHour: -1,
  };

  /* ------------------------------------------------------------- Greetings */
  const GREETINGS = {
    morning: [
      "Доброе утро! Чем могу помочь сегодня?",
      "Утро доброе. С чего начнём?",
      "Доброе утро! Готов помочь с кодом и задачами.",
    ],
    day: [
      "Привет! Чем могу помочь сегодня?",
      "Добрый день! Что создадим?",
      "Добрый день! Опишите задачу — приступим.",
    ],
    evening: [
      "Добрый вечер! Чем могу помочь сегодня?",
      "Добрый вечер! Что будем делать?",
      "Вечер добрый. Готов помочь с проектом.",
    ],
    night: [
      "Доброй ночи! Чем могу помочь сегодня?",
      "Ночная смена на связи. Что нужно?",
      "Доброй ночи! Готов помочь с задачей.",
    ],
  };

  function periodForHour(h) {
    if (h >= 5 && h < 12) return "morning";
    if (h >= 12 && h < 18) return "day";
    if (h >= 18 && h < 23) return "evening";
    return "night";
  }

  function updateGreeting(force) {
    const now = new Date();
    const hour = now.getHours();
    const period = periodForHour(hour);
    if (force || hour !== state.greetingHour || !state.greetingIndex) {
      state.greetingHour = hour;
      state.greetingIndex = 1;
      setGreetingText(GREETINGS[period][0]);
      return;
    }
    state.greetingIndex = (state.greetingIndex % GREETINGS[period].length) + 1;
    const text = GREETINGS[period][state.greetingIndex - 1];
    el.greeting.classList.add("is-fading");
    window.setTimeout(() => {
      setGreetingText(text);
      el.greeting.classList.remove("is-fading");
    }, 380);
  }

  function setGreetingText(text) {
    el.greeting.textContent = text;
  }

  /* --------------------------------------------------------------- Helpers */
  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatTime(ts) {
    if (!ts) return "";
    const d = new Date(typeof ts === "number" ? ts * 1000 : ts);
    if (Number.isNaN(d.getTime())) return "";
    return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  }

  function shortModel(model) {
    if (!model) return "—";
    if (model.model && model.model !== "N/A") return model.model;
    return model.provider_label || "—";
  }

  function shortProvider(name) {
    if (!name) return "";
    const map = {
      openrouter: "OpenRouter",
      ollama: "Ollama",
      pollinations: "Pollinations",
      groq: "Groq",
      gemini: "Gemini",
      mistral: "Mistral",
      cerebras: "Cerebras",
      github_models: "GitHub Models",
    };
    return map[name] || name;
  }

  /* --------------------------------------------------------------- Markdown */
  const KEYWORDS = {
    js: "const let var function return if else for while do switch case break continue new class extends super import export from default async await try catch finally throw typeof instanceof in of this null undefined true false static get set yield delete void",
    ts: "const let var function return if else for while do switch case break continue new class extends super import export from default async await try catch finally throw typeof instanceof in of this null undefined true false static get set yield delete void interface type enum implements public private protected readonly as",
    py: "def class return if elif else for while in not and or is None True False import from as with try except finally raise pass break continue lambda yield global nonlocal async await assert del match case",
    sh: "if then else elif fi for in do done while case esac function return export local readonly set unset echo exit cd sudo",
    go: "package import func var const type struct interface if else for range return switch case break continue defer go map chan nil true false",
    rs: "fn let mut const struct enum impl trait pub use mod match if else for while loop return break continue Some None Ok Err true false self",
    java: "public private protected class interface extends implements static final void int long double float boolean char String if else for while switch case break continue return new try catch finally throw throws import package this null true false",
    c: "int long short char float double void struct union enum typedef const static extern if else for while do switch case break continue return sizeof include define NULL",
    css: "important media import keyframes from to",
    sql: "SELECT FROM WHERE INSERT INTO VALUES UPDATE SET DELETE CREATE TABLE DROP ALTER JOIN LEFT RIGHT INNER OUTER ON GROUP BY ORDER LIMIT OFFSET AND OR NOT NULL AS DISTINCT INSERT",
  };

  function langKey(lang) {
    const l = (lang || "").toLowerCase();
    if (l === "javascript" || l === "jsx" || l === "js") return "js";
    if (l === "typescript" || l === "tsx" || l === "ts") return "ts";
    if (l === "python" || l === "py") return "py";
    if (l === "bash" || l === "sh" || l === "shell" || l === "zsh" || l === "console") return "sh";
    if (l === "golang" || l === "go") return "go";
    if (l === "rust" || l === "rs") return "rs";
    if (l === "java" || l === "kotlin" || l === "kt") return "java";
    if (l === "c" || l === "h" || l === "cpp" || l === "c++" || l === "cs" || l === "csharp") return "c";
    if (l === "css" || l === "scss" || l === "less") return "css";
    if (l === "sql") return "sql";
    return "";
  }

  function highlight(code, lang) {
    const key = langKey(lang);
    if (!key) return escapeHtml(code);
    let parts = [];
    if (key === "js" || key === "ts" || key === "go" || key === "java" || key === "c" || key === "rs" || key === "css") {
      parts.push("\\/\\/[^\\n]*", "\\/\\*[\\s\\S]*?\\*\\/");
      if (key === "java" || key === "c" || key === "rs") parts.push("\\/\\/[^\\n]*");
    }
    if (key === "py" || key === "sh") parts.push("#[^\\n]*");
    if (key === "sql") parts.push("--[^\\n]*");
    const comment = parts.length ? `(?:${parts.join("|")})` : "";
    const string = "\"(?:[^\"\\\\\\n]|\\\\.)*\"|'(?:[^'\\\\\\n]|\\\\.)*'|`(?:[^`\\\\]|\\\\.)*`";
    const number = "\\b\\d+(?:\\.\\d+)?\\b";
    const words = (KEYWORDS[key] || "").split(/\s+/).filter(Boolean).join("|");
    const kw = words ? `\\b(?:${words})\\b` : "(?!x)x";
    const fn = "\\b[A-Za-z_$][\\w$]*(?=\\s*\\()";
    const groups = [];
    if (comment) groups.push(comment);
    const ci = groups.push(string) - 1;
    const ni = groups.push(number) - 1;
    const ki = groups.push(kw) - 1;
    const fi = groups.push(fn) - 1;
    let re;
    try {
      re = new RegExp(groups.map((g) => `(${g})`).join("|"), "g");
    } catch (_err) {
      return escapeHtml(code);
    }
    let out = "";
    let last = 0;
    let match;
    while ((match = re.exec(code)) !== null) {
      if (match[0] === "") {
        re.lastIndex += 1;
        continue;
      }
      out += escapeHtml(code.slice(last, match.index));
      const idx = match.slice(1).findIndex((v) => v !== undefined);
      let cls = "";
      if (comment && idx === 0) cls = "tok-comment";
      else if (idx === ci) cls = "tok-string";
      else if (idx === ni) cls = "tok-number";
      else if (idx === ki) cls = "tok-keyword";
      else if (idx === fi) cls = "tok-func";
      out += cls ? `<span class="${cls}">${escapeHtml(match[0])}</span>` : escapeHtml(match[0]);
      last = match.index + match[0].length;
    }
    out += escapeHtml(code.slice(last));
    return out;
  }

  function renderInline(text) {
    const tokens = [];
    let s = escapeHtml(text);
    s = s.replace(/`([^`]+)`/g, (_m, code) => {
      const id = tokens.length;
      tokens.push(`<code>${code}</code>`);
      return `\u0000${id}\u0000`;
    });
    s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_m, label, url) => {
      return `<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`;
    });
    s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/__([^_]+)__/g, "<strong>$1</strong>");
    s = s.replace(/(^|[\s(])\*([^*\n]+)\*/g, "$1<em>$2</em>");
    s = s.replace(/(^|[\s(])_([^_\n]+)_/g, "$1<em>$2</em>");
    s = s.replace(/\u0000(\d+)\u0000/g, (_m, id) => tokens[Number(id)] || "");
    return s;
  }

  function codeBlockHtml(code, lang) {
    const language = (lang || "").trim().split(/\s+/)[0] || "";
    return (
      `<div class="code-block"><div class="code-block__head">` +
      `<span class="code-block__lang">${escapeHtml(language || "code")}</span>` +
      `<button class="copy-btn" type="button" aria-label="Копировать код">Копировать</button>` +
      `</div><pre><code>${highlight(code, language)}</code></pre></div>`
    );
  }

  function renderMarkdown(source) {
    if (!source) return "";
    const lines = String(source).replace(/\r\n?/g, "\n").split("\n");
    const out = [];
    let i = 0;
    const listRe = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
    const headingRe = /^(#{1,6})\s+(.*)$/;
    while (i < lines.length) {
      const line = lines[i];
      const fence = line.match(/^```(.*)$/);
      if (fence) {
        const lang = fence[1].trim();
        const code = [];
        i += 1;
        while (i < lines.length && !/^```\s*$/.test(lines[i])) {
          code.push(lines[i]);
          i += 1;
        }
        if (i < lines.length) i += 1;
        out.push(codeBlockHtml(code.join("\n"), lang));
        continue;
      }
      if (!line.trim()) {
        i += 1;
        continue;
      }
      const heading = line.match(headingRe);
      if (heading) {
        const level = Math.min(heading[1].length, 4);
        out.push(`<h${level}>${renderInline(heading[2].trim())}</h${level}>`);
        i += 1;
        continue;
      }
      if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) {
        out.push("<hr>");
        i += 1;
        continue;
      }
      if (/^\s*>\s?/.test(line)) {
        const quote = [];
        while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
          quote.push(lines[i].replace(/^\s*>\s?/, ""));
          i += 1;
        }
        out.push(`<blockquote><p>${quote.map(renderInline).join("<br>")}</p></blockquote>`);
        continue;
      }
      const listMatch = line.match(listRe);
      if (listMatch) {
        const ordered = /\d/.test(listMatch[2]);
        const items = [];
        while (i < lines.length) {
          const m = lines[i].match(listRe);
          if (!m) break;
          if (/\d/.test(m[2]) !== ordered) break;
          let item = m[3];
          i += 1;
          while (
            i < lines.length &&
            lines[i].trim() &&
            !listRe.test(lines[i]) &&
            !headingRe.test(lines[i]) &&
            !/^```/.test(lines[i]) &&
            !/^\s*>\s?/.test(lines[i])
          ) {
            item += " " + lines[i].trim();
            i += 1;
          }
          items.push(`<li>${renderInline(item)}</li>`);
        }
        out.push(`<${ordered ? "ol" : "ul"}>${items.join("")}</${ordered ? "ol" : "ul"}>`);
        continue;
      }
      const para = [line];
      i += 1;
      while (
        i < lines.length &&
        lines[i].trim() &&
        !/^```/.test(lines[i]) &&
        !headingRe.test(lines[i]) &&
        !listRe.test(lines[i]) &&
        !/^\s*>\s?/.test(lines[i]) &&
        !/^\s*([-*_])(\s*\1){2,}\s*$/.test(lines[i])
      ) {
        para.push(lines[i]);
        i += 1;
      }
      out.push(`<p>${para.map(renderInline).join("<br>")}</p>`);
    }
    return `<div class="md">${out.join("")}</div>`;
  }

  /* ------------------------------------------------------------------ Chat */
  function isNearBottom() {
    const w = el.workspace;
    return w.scrollHeight - w.scrollTop - w.clientHeight < 140;
  }

  function scrollToBottom(force) {
    if (force || state.autoScroll) {
      el.workspace.scrollTop = el.workspace.scrollHeight;
    }
  }

  function createMessageElement(msg, animate) {
    const article = document.createElement("article");
    article.className = "msg";
    article.dataset.role = msg.role === "user" ? "user" : "assistant";
    if (animate === false) article.style.animation = "none";

    const head = document.createElement("div");
    head.className = "msg__head";
    const name = document.createElement("span");
    name.className = "msg__name";
    name.textContent = msg.role === "user" ? "Вы" : "NanoCode";
    const meta = document.createElement("span");
    meta.className = "msg__meta";
    if (msg.stopped) {
      const tag = document.createElement("span");
      tag.className = "msg__stopped";
      tag.textContent = "остановлено";
      meta.appendChild(tag);
    }
    const time = document.createElement("span");
    time.className = "msg__time";
    time.textContent = formatTime(msg.time);
    meta.appendChild(time);
    head.append(name, meta);

    const body = document.createElement("div");
    body.className = "msg__body";
    if (msg.role === "assistant") {
      body.innerHTML = renderMarkdown(msg.content || "");
    } else {
      const p = document.createElement("div");
      p.className = "md";
      p.innerHTML = `<p>${renderInline(msg.content || "").replace(/\n/g, "<br>")}</p>`;
      body.appendChild(p);
    }
    article.append(head, body);
    return article;
  }

  function renderChat() {
    el.chat.innerHTML = "";
    for (const msg of state.messages) {
      if (!msg || !msg.content && msg.role === "assistant") continue;
      el.chat.appendChild(createMessageElement(msg));
    }
    state.autoScroll = true;
    requestAnimationFrame(() => scrollToBottom(true));
  }

  function createThinkingElement() {
    const wrap = document.createElement("div");
    wrap.className = "thinking";
    const head = document.createElement("div");
    head.className = "thinking__head";
    const spinner = document.createElement("span");
    spinner.className = "thinking__spinner";
    const icon = document.createElement("span");
    icon.className = "thinking__icon";
    icon.hidden = true;
    const label = document.createElement("span");
    label.className = "thinking__label";
    label.innerHTML = `Thinking<span class="dots">...</span>`;
    head.append(spinner, icon, label);
    const tree = document.createElement("div");
    tree.className = "tree";
    const notice = document.createElement("div");
    notice.className = "thinking__notice";
    wrap.append(head, tree, notice);
    head.addEventListener("click", () => {
      if (wrap.classList.contains("completed")) wrap.classList.toggle("open");
    });
    return wrap;
  }

  const BRANCH_ICONS = { pending: "○", active: "▶", done: "✓", error: "✕", stopped: "■" };

  function updateThinking(wrap, branches) {
    const tree = $(".tree", wrap);
    const existing = new Map($$(".branch", tree).map((node) => [node.dataset.id, node]));
    const seen = new Set();
    for (const branch of branches || []) {
      seen.add(branch.id);
      let node = existing.get(branch.id);
      if (!node) {
        node = document.createElement("div");
        node.className = "branch";
        node.dataset.id = branch.id;
        const icon = document.createElement("span");
        icon.className = "branch__icon";
        const title = document.createElement("span");
        title.className = "branch__title";
        node.append(icon, title);
        tree.appendChild(node);
      }
      node.dataset.status = branch.status;
      $(".branch__icon", node).textContent = BRANCH_ICONS[branch.status] || "○";
      $(".branch__title", node).textContent = branch.title;
    }
    for (const [id, node] of existing) {
      if (!seen.has(id)) node.remove();
    }
  }

  function setThinkingNotice(wrap, text) {
    const notice = $(".thinking__notice", wrap);
    if (notice) notice.textContent = text || "";
  }

  function finalizeThinking(wrap, branches, ok, stopped) {
    if (!wrap || wrap.classList.contains("completed")) return;
    wrap.classList.add("completed");
    const head = $(".thinking__head", wrap);
    const spinner = $(".thinking__spinner", wrap);
    const icon = $(".thinking__icon", wrap);
    const label = $(".thinking__label", wrap);
    if (spinner) spinner.remove();
    icon.hidden = false;
    const count = (branches || []).length;
    const steps = count === 1 ? "1 шаг" : count >= 2 && count <= 4 ? `${count} шага` : `${count} шагов`;
    if (stopped) {
      icon.textContent = "■";
      label.textContent = `Остановлено · ${steps}`;
    } else if (ok) {
      icon.textContent = "✓";
      label.textContent = `Готово · ${steps}`;
    } else {
      icon.textContent = "✕";
      icon.style.color = "var(--err)";
      label.textContent = "Ошибка";
    }
    if (head) head.setAttribute("role", "button");
  }

  function showMessageError(article, message) {
    const body = $(".msg__body", article);
    if (!body) return;
    const box = document.createElement("div");
    box.className = "msg__error";
    box.textContent = message;
    body.appendChild(box);
  }

  function scheduleStreamRender(article, contentEl, text) {
    state.pendingArticle = article;
    state.pendingText = text;
    if (state.pendingRender) return;
    state.pendingRender = window.setTimeout(() => {
      state.pendingRender = null;
      const elContent = $(".msg__stream", state.pendingArticle);
      if (elContent) elContent.innerHTML = renderMarkdown(state.pendingText);
      scrollToBottom(false);
    }, 55);
  }

  /* ----------------------------------------------------------- Send / stop */
  async function sendMessage(text) {
    if (state.generating) return;
    const clean = text.trim();
    if (!clean) return;

    el.input.value = "";
    autoGrow();

    const userMsg = { role: "user", content: clean, time: Date.now() / 1000 };
    state.messages.push(userMsg);
    el.chat.appendChild(createMessageElement(userMsg));
    state.autoScroll = true;
    scrollToBottom(true);

    const genId =
      (window.crypto && typeof window.crypto.randomUUID === "function" && window.crypto.randomUUID()) ||
      `g-${Date.now()}-${Math.random().toString(16).slice(2)}`;
    state.generating = true;
    state.genId = genId;
    el.composer.classList.add("is-generating");
    el.stopBtn.disabled = false;
    el.topbarState.textContent = "Генерация…";

    const article = document.createElement("article");
    article.className = "msg";
    article.dataset.role = "assistant";
    const head = document.createElement("div");
    head.className = "msg__head";
    const name = document.createElement("span");
    name.className = "msg__name";
    name.textContent = "NanoCode";
    const meta = document.createElement("span");
    meta.className = "msg__meta";
    const tag = document.createElement("span");
    tag.className = "msg__stopped";
    tag.textContent = "остановлено";
    tag.hidden = true;
    const time = document.createElement("span");
    time.className = "msg__time";
    time.textContent = formatTime(Date.now() / 1000);
    meta.append(tag, time);
    head.append(name, meta);
    const body = document.createElement("div");
    body.className = "msg__body";
    const thinking = createThinkingElement();
    const stream = document.createElement("div");
    stream.className = "msg__stream";
    body.append(thinking, stream);
    article.append(head, body);
    el.chat.appendChild(article);
    scrollToBottom(true);

    let branches = [];
    let raw = "";
    let finished = false;
    let stoppedFlag = false;
    let okFlag = true;

    try {
      const response = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: clean, chat_id: state.chatId, gen_id: genId }),
      });
      if (!response.ok || !response.body) {
        let message = `Сервер вернул ошибку HTTP ${response.status}`;
        try {
          const data = await response.json();
          if (data && data.error) message = data.error;
        } catch (_err) { /* ignore */ }
        throw new Error(message);
      }
      const reader = response.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";
      let doneReading = false;
      while (!doneReading) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let sep;
        while ((sep = buffer.indexOf("\n\n")) !== -1) {
          const chunk = buffer.slice(0, sep);
          buffer = buffer.slice(sep + 2);
          const dataLines = chunk
            .split("\n")
            .filter((line) => line.startsWith("data:"))
            .map((line) => line.slice(5).trim());
          if (!dataLines.length) continue;
          let event;
          try {
            event = JSON.parse(dataLines.join("\n"));
          } catch (_err) {
            continue;
          }
          if (event.type === "phase") {
            branches = event.branches || [];
            updateThinking(thinking, branches);
          } else if (event.type === "delta") {
            raw += event.text || "";
            scheduleStreamRender(article, stream, raw);
          } else if (event.type === "notice") {
            setThinkingNotice(thinking, event.text || "");
            scrollToBottom(false);
          } else if (event.type === "error") {
            okFlag = false;
            finalizeThinking(thinking, branches, false, false);
            showMessageError(article, event.message || "Ошибка ИИ.");
            setThinkingNotice(thinking, "");
          } else if (event.type === "done") {
            finished = true;
            stoppedFlag = Boolean(event.stopped);
            okFlag = event.ok !== false;
            if (event.chat_id) state.chatId = event.chat_id;
            if (typeof event.content === "string") raw = event.content;
            doneReading = true;
          }
        }
      }
    } catch (err) {
      okFlag = false;
      finalizeThinking(thinking, branches, false, false);
      showMessageError(article, err && err.message ? err.message : "Не удалось получить ответ.");
    }

    if (state.pendingRender) {
      window.clearTimeout(state.pendingRender);
      state.pendingRender = null;
    }
    stream.innerHTML = renderMarkdown(raw);
    if (!finished && !okFlag) {
      finalizeThinking(thinking, branches, false, false);
    }
    finalizeThinking(thinking, branches, okFlag, stoppedFlag);
    setThinkingNotice(thinking, "");
    if (stoppedFlag) tag.hidden = false;
    if (raw) {
      state.messages.push({
        role: "assistant",
        content: raw,
        time: Date.now() / 1000,
        stopped: stoppedFlag,
      });
    }
    if (okFlag && raw) {
      updatePoolStatus("online");
    }
    state.generating = false;
    state.genId = null;
    el.composer.classList.remove("is-generating");
    el.stopBtn.disabled = false;
    el.topbarState.textContent = "";
    scrollToBottom(false);
    if (window.matchMedia("(min-width: 901px)").matches) el.input.focus({ preventScroll: true });
  }

  async function stopGeneration() {
    if (!state.generating) return;
    el.stopBtn.disabled = true;
    try {
      await fetch("/api/stop", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ gen_id: state.genId }),
      });
    } catch (_err) {
      el.stopBtn.disabled = false;
    }
  }

  function autoGrow() {
    const input = el.input;
    input.style.height = "auto";
    const max = window.innerWidth <= 560 ? 140 : 180;
    input.style.height = `${Math.min(input.scrollHeight, max)}px`;
  }

  /* ------------------------------------------------------------- Sidebar */
  function openSidebar() {
    el.app.classList.add("sidebar-open");
  }
  function closeSidebar() {
    el.app.classList.remove("sidebar-open");
  }

  function updatePoolStatus(poolState, error) {
    state.poolState = poolState;
    el.poolDot.classList.toggle("is-online", poolState === "online");
    el.poolDot.classList.toggle("is-offline", poolState === "offline");
    if (poolState === "online") {
      el.poolState.textContent = "Online";
      el.topbarState.textContent = "";
    } else if (poolState === "offline") {
      el.poolState.textContent = "Offline";
      el.topbarState.textContent = error ? "ИИ недоступен" : "";
    } else {
      el.poolState.textContent = "Проверка…";
      el.topbarState.textContent = "Проверка моделей…";
    }
  }

  function updateModel(model) {
    if (!model) return;
    state.model = model;
    const name = model.mode === "manual" ? model.model : model.model;
    el.activeModel.textContent = name || "—";
    el.activeModel.title = `${model.provider_label || ""}${model.model ? " · " + model.model : ""}`;
  }

  function updateProject(path) {
    state.project = path || "";
    el.projectPath.textContent = path || "—";
    el.projectPath.title = path || "";
  }

  function applySystem(data) {
    if (!data) return;
    const info = data.info || {};
    state.sys = info;
    state.toolsCount = data.tools_count || 0;
    state.modelsCount = data.models_count || 0;

    const cpu = parsePercent(info.cpu_percent);
    const ram = parsePercent(info.ram_percent);
    const disk = parsePercent(info.disk_percent);
    el.cpuVal.textContent = info.cpu_percent !== "N/A" ? `${info.cpu_percent}` : "N/A";
    el.ramVal.textContent = info.ram_percent !== "N/A" ? `${info.ram_percent}` : "N/A";
    el.diskVal.textContent = info.disk_percent !== "N/A" ? `${info.disk_percent}` : "N/A";
    el.cpuBar.style.width = `${cpu}%`;
    el.ramBar.style.width = `${ram}%`;
    el.diskBar.style.width = `${disk}%`;
    el.cpuVal.title = info.cpu_percent !== "N/A" ? `load ${info.cpu_load}, ${info.cpu_threads} потоков` : "";
    el.ramVal.title = info.ram_total !== "N/A" ? `${info.ram_used} / ${info.ram_total}` : "";
    el.diskVal.title = info.disk_total !== "N/A" ? `${info.disk_used} / ${info.disk_total}` : "";

    el.toolsVal.textContent = String(state.toolsCount);
    el.modelsVal.textContent = String(state.modelsCount);
    if (data.model) updateModel(data.model);
    updatePoolStatus(data.pool_state, data.pool_state === "offline" ? "нет доступных моделей" : "");
  }

  function parsePercent(value) {
    const n = parseFloat(String(value || "").replace("%", ""));
    if (!Number.isFinite(n)) return 0;
    return Math.max(0, Math.min(100, n));
  }

  async function refreshSystem() {
    try {
      const res = await fetch("/api/system", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      applySystem(data);
      if (state.sheetKind && ["cpu", "ram", "disk"].includes(state.sheetKind) && !el.sheet.hidden) {
        renderDetailBody(state.sheetKind, data.info || {});
      }
    } catch (_err) {
      /* network error: keep last values */
    }
  }

  /* --------------------------------------------------------- Detail sheet */
  const DETAIL_TITLES = {
    cpu: "CPU",
    ram: "RAM",
    disk: "Disk",
    tools: "Tools",
    models: "Models",
  };

  function openSheet(kind) {
    state.sheetKind = kind;
    el.sheetTitle.textContent = DETAIL_TITLES[kind] || "Детали";
    el.sheetBody.innerHTML = `<div class="detail-note">Загрузка…</div>`;
    el.sheet.classList.add("open");
    el.sheet.setAttribute("aria-hidden", "false");
    el.sheetBackdrop.classList.add("open");
    closeSidebar();
    loadDetail(kind);
  }

  function closeSheet() {
    state.sheetKind = null;
    el.sheet.classList.remove("open");
    el.sheet.setAttribute("aria-hidden", "true");
    el.sheetBackdrop.classList.remove("open");
  }

  async function loadDetail(kind) {
    try {
      if (kind === "tools") {
        const res = await fetch("/api/tools", { cache: "no-store" });
        const data = await res.json();
        if (state.sheetKind !== "tools") return;
        renderTools(data.tools || []);
      } else if (kind === "models") {
        const res = await fetch("/api/models", { cache: "no-store" });
        const data = await res.json();
        if (state.sheetKind !== "models") return;
        renderModels(data);
        if (data.state === "loading") {
          window.setTimeout(() => {
            if (state.sheetKind === "models") loadDetail("models");
          }, 2500);
        }
      } else {
        const res = await fetch("/api/system", { cache: "no-store" });
        const data = await res.json();
        if (state.sheetKind !== kind) return;
        applySystem(data);
        renderDetailBody(kind, data.info || {});
      }
    } catch (err) {
      if (state.sheetKind === kind) {
        el.sheetBody.innerHTML = `<div class="detail-error">Не удалось загрузить данные: ${escapeHtml(err.message || "ошибка сети")}</div>`;
      }
    }
  }

  function rowsHtml(rows) {
    return (
      `<div class="detail-grid">` +
      rows
        .map(
          ([label, value]) =>
            `<div class="detail-row"><span class="detail-row__label">${escapeHtml(label)}</span><span class="detail-row__value">${escapeHtml(value == null || value === "" ? "N/A" : String(value))}</span></div>`
        )
        .join("") +
      `</div>`
    );
  }

  function renderDetailBody(kind, info) {
    let html = "";
    if (kind === "cpu") {
      html =
        `<div class="detail-block-title">Процессор</div>` +
        rowsHtml([
          ["Модель", info.cpu_name],
          ["Загрузка", info.cpu_percent],
          ["Load average", info.cpu_load],
          ["Ядра", info.cpu_cores],
          ["Потоки", info.cpu_threads],
          ["Частота", info.cpu_freq],
          ["ОС", info.os],
          ["Хост", info.host],
          ["Ядро", info.kernel],
        ]) +
        (info.gpu_name && info.gpu_name !== "N/A"
          ? `<div class="detail-block-title">GPU</div>` +
            rowsHtml([
              ["Модель", info.gpu_name],
              ["Загрузка", info.gpu_util],
              ["Память", info.gpu_vram],
              ["Температура", info.gpu_temp],
            ])
          : "");
    } else if (kind === "ram") {
      html = rowsHtml([
        ["Использовано", info.ram_used],
        ["Свободно", info.ram_free],
        ["Всего", info.ram_total],
        ["Загрузка", info.ram_percent],
      ]);
    } else if (kind === "disk") {
      html = rowsHtml([
        ["Использовано", info.disk_used],
        ["Свободно", info.disk_free],
        ["Всего", info.disk_total],
        ["Загрузка", info.disk_percent],
        ["Точка монтирования", info.disk_mount],
      ]);
    }
    el.sheetBody.innerHTML = html || `<div class="detail-note">Нет данных.</div>`;
  }

  function renderTools(tools) {
    if (!tools.length) {
      el.sheetBody.innerHTML = `<div class="detail-note">Инструменты не найдены.</div>`;
      return;
    }
    el.sheetBody.innerHTML =
      `<div class="detail-note">Активные инструменты NanoCode: ${tools.length}</div>` +
      tools
        .map(
          (tool) =>
            `<div class="tool-row"><span class="tool-row__mark">✓</span><div><div class="tool-row__name">${escapeHtml(tool.name)}</div><div class="tool-row__desc">${escapeHtml(tool.desc)}</div></div></div>`
        )
        .join("");
  }

  function renderModels(data) {
    const routes = data.routes || [];
    const active = data.active || state.model;
    const selected = data.selected || "";
    let html = "";

    html += `<div><div class="detail-block-title">Активная модель</div>${rowsHtml([
      ["Режим", selected ? "выбрана вручную" : "авто (бесплатный пул)"],
      ["Модель", active.model],
      ["Провайдер", active.provider_label],
    ])}</div>`;

    if (data.state === "loading") {
      html += `<div class="detail-note">Ищу доступные бесплатные модели…</div>`;
    } else if (data.state === "offline") {
      html += `<div class="detail-error">${escapeHtml(data.error || "Модели недоступны.")}</div>`;
    }
    if (data.notes && data.notes.length) {
      html += `<div>${data.notes.map((n) => `<div class="detail-note">· ${escapeHtml(n)}</div>`).join("")}</div>`;
    }

    html += `<div><div class="detail-block-title">Выбор модели</div>`;
    html += `<button class="model-row ${!selected ? "is-active" : ""}" type="button" data-spec="auto">
      <span class="model-row__main"><span class="model-row__name">Авто (бесплатный пул)</span><span class="model-row__sub">NanoCode выбирает первую доступную модель</span></span>
      <span class="model-row__mark ${!selected ? "" : "is-off"}">${!selected ? "●" : "○"}</span>
    </button>`;
    for (const route of routes) {
      const isActive = selected && route.spec === selected;
      html += `<button class="model-row ${isActive ? "is-active" : ""}" type="button" data-spec="${escapeHtml(route.spec)}">
        <span class="model-row__main"><span class="model-row__name">${escapeHtml(route.model)}</span><span class="model-row__sub">${escapeHtml(route.provider_label || shortProvider(route.provider))}</span></span>
        <span class="model-row__mark ${isActive ? "" : "is-off"}">${isActive ? "●" : "○"}</span>
      </button>`;
    }
    if (!routes.length && data.state !== "loading") {
      html += `<div class="detail-note">Доступных моделей нет. Проверьте сеть или ключи API.</div>`;
    }
    html += `</div>`;
    html += `<div><button class="ghost-btn" type="button" id="modelsRefresh">Обновить список моделей</button></div>`;

    el.sheetBody.innerHTML = html;

    $$(".model-row", el.sheetBody).forEach((btn) => {
      btn.addEventListener("click", async () => {
        const spec = btn.dataset.spec || "auto";
        btn.disabled = true;
        try {
          const res = await fetch("/api/model", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ spec }),
          });
          const result = await res.json();
          if (!res.ok || !result.ok) throw new Error(result.error || "Не удалось выбрать модель");
          updateModel(result.model);
          await loadDetail("models");
          refreshSystem();
        } catch (err) {
          el.sheetBody.insertAdjacentHTML(
            "afterbegin",
            `<div class="detail-error">${escapeHtml(err.message || "Ошибка")}</div>`
          );
        }
      });
    });
    const refreshBtn = $("#modelsRefresh", el.sheetBody);
    if (refreshBtn) {
      refreshBtn.addEventListener("click", async () => {
        refreshBtn.disabled = true;
        refreshBtn.textContent = "Обновляю…";
        try {
          await fetch("/api/models?refresh=1", { cache: "no-store" });
          el.sheetBody.innerHTML = `<div class="detail-note">Ищу доступные бесплатные модели…</div>`;
          window.setTimeout(() => {
            if (state.sheetKind === "models") loadDetail("models");
          }, 1800);
        } catch (_err) {
          refreshBtn.disabled = false;
          refreshBtn.textContent = "Обновить список моделей";
        }
      });
    }
  }

  /* -------------------------------------------------------- Project picker */
  function openProjectModal() {
    el.projectModal.classList.add("open");
    el.projectModal.setAttribute("aria-hidden", "false");
    el.browseError.textContent = "";
    closeSidebar();
    loadBrowse(state.browseCurrent || state.project);
    if (window.matchMedia("(max-width: 560px)").matches) {
      try { el.browsePath.focus({ preventScroll: true }); } catch (_e) { /* ignore */ }
    }
  }

  function closeProjectModal() {
    el.projectModal.classList.remove("open");
    el.projectModal.setAttribute("aria-hidden", "true");
  }

  async function loadBrowse(path) {
    el.browseError.textContent = "";
    el.browseList.innerHTML = `<div class="browse-empty">Загрузка…</div>`;
    try {
      const url = `/api/browse${path ? `?path=${encodeURIComponent(path)}` : ""}`;
      const res = await fetch(url, { cache: "no-store" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Не удалось открыть папку");
      state.browseCurrent = data.path;
      state.browseParent = data.parent || "";
      el.browsePath.value = data.path;
      el.browseUp.disabled = !data.parent;
      const rows = [];
      for (const dir of data.dirs || []) {
        rows.push(
          `<button class="browse-row" type="button" data-path="${escapeHtml(dir.path)}"><span class="browse-row__icon">▸</span><span class="browse-row__name">${escapeHtml(dir.name)}</span></button>`
        );
      }
      if (!rows.length) {
        rows.push(`<div class="browse-empty">Вложенных папок нет</div>`);
      }
      const files = data.files || [];
      if (files.length) {
        rows.push(
          `<div class="browse-row browse-row--muted"><span class="browse-row__icon">·</span><span class="browse-row__name">${escapeHtml(files.slice(0, 12).map((f) => f.name).join(", "))}${files.length > 12 ? " …" : ""}</span></div>`
        );
      }
      el.browseList.innerHTML = rows.join("");
      $$(".browse-row[data-path]", el.browseList).forEach((btn) => {
        btn.addEventListener("click", () => loadBrowse(btn.dataset.path));
      });
    } catch (err) {
      el.browseList.innerHTML = `<div class="browse-empty">Папка недоступна</div>`;
      el.browseError.textContent = err.message || "Ошибка";
    }
  }

  async function chooseProject() {
    const path = state.browseCurrent || el.browsePath.value.trim();
    if (!path) {
      el.browseError.textContent = "Укажите путь к папке.";
      return;
    }
    el.projectChoose.disabled = true;
    try {
      const res = await fetch("/api/project", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || "Не удалось выбрать папку");
      updateProject(data.project);
      if (data.system) applySystem(data.system);
      closeProjectModal();
    } catch (err) {
      el.browseError.textContent = err.message || "Ошибка";
    } finally {
      el.projectChoose.disabled = false;
    }
  }

  /* ------------------------------------------------------------- Bootstrap */
  function bindEvents() {
    el.menuBtn.addEventListener("click", openSidebar);
    el.sidebarClose.addEventListener("click", closeSidebar);
    el.backdrop.addEventListener("click", closeSidebar);

    $$("[data-detail]").forEach((btn) => {
      btn.addEventListener("click", () => openSheet(btn.dataset.detail));
    });

    el.projectBtn.addEventListener("click", openProjectModal);
    el.projectClose.addEventListener("click", closeProjectModal);
    el.projectCancel.addEventListener("click", closeProjectModal);
    el.projectChoose.addEventListener("click", chooseProject);
    el.projectModal.addEventListener("click", (event) => {
      if (event.target === el.projectModal) closeProjectModal();
    });
    el.browseUp.addEventListener("click", () => {
      if (state.browseParent) loadBrowse(state.browseParent);
    });
    el.browseGo.addEventListener("click", () => {
      const value = el.browsePath.value.trim();
      if (value) loadBrowse(value);
    });
    el.browsePath.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        const value = el.browsePath.value.trim();
        if (value) loadBrowse(value);
      }
    });

    el.sheetClose.addEventListener("click", closeSheet);
    el.sheetBackdrop.addEventListener("click", closeSheet);

    el.composer.addEventListener("submit", (event) => {
      event.preventDefault();
      sendMessage(el.input.value);
    });
    el.input.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        sendMessage(el.input.value);
      }
    });
    el.input.addEventListener("input", autoGrow);
    el.stopBtn.addEventListener("click", stopGeneration);

    el.chat.addEventListener("click", (event) => {
      const btn = event.target.closest && event.target.closest(".copy-btn");
      if (!btn) return;
      const block = btn.closest(".code-block");
      const codeEl = block && block.querySelector("code");
      if (!codeEl) return;
      copyText(codeEl.textContent || "").then((ok) => {
        const old = btn.textContent;
        btn.textContent = ok ? "Скопировано" : "Ошибка";
        btn.classList.toggle("is-copied", ok);
        window.setTimeout(() => {
          btn.textContent = old;
          btn.classList.remove("is-copied");
        }, 1300);
      });
    });

    el.workspace.addEventListener("scroll", () => {
      state.autoScroll = isNearBottom();
    }, { passive: true });

    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape") return;
      if (el.projectModal.classList.contains("open")) {
        closeProjectModal();
      } else if (el.sheet.classList.contains("open")) {
        closeSheet();
      } else if (el.app.classList.contains("sidebar-open")) {
        closeSidebar();
      }
    });

    window.addEventListener("resize", () => {
      autoGrow();
      syncViewport();
    });
    if (window.visualViewport) {
      window.visualViewport.addEventListener("resize", syncViewport);
      window.visualViewport.addEventListener("scroll", syncViewport);
    }
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (_err) { /* fall back */ }
    try {
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.left = "-9999px";
      area.style.top = "0";
      document.body.appendChild(area);
      area.select();
      const ok = document.execCommand("copy");
      area.remove();
      return ok;
    } catch (_err) {
      return false;
    }
  }

  function syncViewport() {
    if (!window.visualViewport) return;
    if (window.innerWidth <= 900) {
      document.documentElement.style.setProperty("--app-h", `${window.visualViewport.height}px`);
    } else {
      document.documentElement.style.removeProperty("--app-h");
    }
  }

  async function loadState() {
    try {
      const res = await fetch("/api/state", { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      updateProject(data.project);
      state.browseCurrent = data.project;
      el.version.textContent = data.version || "";
      if (data.chat) {
        state.chatId = data.chat.id;
        state.messages = (data.chat.messages || []).filter((m) => m && (m.role === "user" || m.role === "assistant"));
        renderChat();
      }
      if (data.model) updateModel(data.model);
      if (data.pool) {
        state.toolsCount = data.pool.tools_count || 0;
        state.modelsCount = data.pool.models_count || 0;
        el.toolsVal.textContent = String(state.toolsCount);
        el.modelsVal.textContent = String(state.modelsCount);
        updatePoolStatus(data.pool.state, data.pool.error);
      }
    } catch (err) {
      el.topbarState.textContent = "Нет связи с сервером";
      el.poolState.textContent = "Offline";
      el.poolDot.classList.add("is-offline");
    }
  }

  async function init() {
    bindEvents();
    updateGreeting(true);
    window.setInterval(() => updateGreeting(false), 45000);
    window.setInterval(() => {
      if (new Date().getHours() !== state.greetingHour) updateGreeting(true);
    }, 30000);
    syncViewport();
    await loadState();
    await refreshSystem();
    window.setInterval(refreshSystem, 2500);
    window.setTimeout(() => {
      if (window.matchMedia("(min-width: 901px)").matches) {
        try { el.input.focus({ preventScroll: true }); } catch (_e) { /* ignore */ }
      }
    }, 100);
  }

  init();
})();
