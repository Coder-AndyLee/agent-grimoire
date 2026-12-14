import fs from "node:fs";

const DEFAULT_PORT = Number(process.env.CHROME_AGENT_PORT || 9222);
const DEFAULT_TIMEOUT = 15000;

function parseArgs(argv) {
  const pos = [];
  const opts = {};
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a.startsWith("--")) {
      const key = a.slice(2);
      const next = argv[i + 1];
      if (next !== undefined && !next.startsWith("--")) {
        if (key === "header") {
          opts.header = opts.header || [];
          opts.header.push(next);
        } else {
          opts[key] = next;
        }
        i++;
      } else {
        opts[key] = true;
      }
    } else {
      pos.push(a);
    }
  }
  return { cmd: pos[0] || "help", args: pos.slice(1), opts };
}

function getPort(opts) {
  const p = Number(opts.port || DEFAULT_PORT);
  if (!Number.isInteger(p) || p < 1024 || p > 65535) {
    throw new Error(`Invalid port: ${opts.port}`);
  }
  return p;
}

async function httpJson(url, timeoutMs = 3000) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(url, { signal: ctrl.signal });
    if (!res.ok) throw new Error(`HTTP ${res.status} for ${url}`);
    return await res.json();
  } finally {
    clearTimeout(timer);
  }
}

class CDPClient {
  constructor(wsUrl, timeoutMs = DEFAULT_TIMEOUT) {
    this.wsUrl = wsUrl;
    this.timeoutMs = timeoutMs;
    this.id = 0;
    this.pending = new Map();
    this.listeners = new Map();
  }

  async connect() {
    await new Promise((resolve, reject) => {
      const ws = new WebSocket(this.wsUrl);
      this.ws = ws;
      const timer = setTimeout(() => {
        try { ws.close(); } catch {}
        reject(new Error(`WebSocket connect timeout: ${this.wsUrl}`));
      }, this.timeoutMs);

      ws.addEventListener("open", () => {
        clearTimeout(timer);
        resolve();
      });
      ws.addEventListener("error", (err) => {
        clearTimeout(timer);
        reject(new Error(`WebSocket error: ${err?.message || "connection failed"}`));
      });
      ws.addEventListener("message", (ev) => {
        let msg;
        try {
          msg = JSON.parse(String(ev.data));
        } catch {
          return;
        }
        if (msg.id && this.pending.has(msg.id)) {
          const { resolve: res, reject: rej, timer: t } = this.pending.get(msg.id);
          clearTimeout(t);
          this.pending.delete(msg.id);
          if (msg.error) {
            rej(new Error(`CDP ${msg.error.code}: ${msg.error.message}`));
          } else {
            res(msg.result);
          }
        } else if (msg.method && this.listeners.has(msg.method)) {
          for (const fn of this.listeners.get(msg.method)) {
            fn(msg.params);
          }
        }
      });
      ws.addEventListener("close", () => {
        for (const [, p] of this.pending) {
          clearTimeout(p.timer);
          p.reject(new Error("WebSocket closed"));
        }
        this.pending.clear();
      });
    });
  }

  on(method, fn) {
    if (!this.listeners.has(method)) this.listeners.set(method, []);
    this.listeners.get(method).push(fn);
  }

  send(method, params = {}, timeoutMs = this.timeoutMs) {
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`CDP timeout on ${method}`));
      }, timeoutMs);
      this.pending.set(id, { resolve, reject, timer });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  close() {
    try { this.ws?.close(); } catch {}
  }
}

async function listPageTabs(port) {
  const list = await httpJson(`http://127.0.0.1:${port}/json/list`, 3000);
  return list.filter((t) => t.type === "page" && t.webSocketDebuggerUrl);
}

function resolveTab(tabs, selector) {
  if (!tabs.length) throw new Error("No open page tabs found in Chrome分身.");
  if (selector === undefined || selector === "") {
    throw new Error("Missing <tab> selector (index, tab id, or URL/title substring).");
  }
  if (/^\d+$/.test(selector)) {
    const idx = Number(selector);
    if (idx >= 0 && idx < tabs.length) return tabs[idx];
    throw new Error(`Tab index ${idx} out of range (0..${tabs.length - 1}).`);
  }
  const exact = tabs.find((t) => t.id === selector);
  if (exact) return exact;
  const q = selector.toLowerCase();
  const matches = tabs.filter(
    (t) => (t.url || "").toLowerCase().includes(q) || (t.title || "").toLowerCase().includes(q)
  );
  if (matches.length === 1) return matches[0];
  if (matches.length > 1) {
    const summary = matches.map((m) => `  - ${m.id} | ${m.title} | ${m.url}`).join("\n");
    throw new Error(`Multiple tabs matched "${selector}", use index or full id:\n${summary}`);
  }
  throw new Error(`No tab matched "${selector}". Run 'cdp tabs' to inspect open tabs.`);
}

async function withTab(port, selector, timeoutMs, fn) {
  const tabs = await listPageTabs(port);
  const tab = resolveTab(tabs, selector);
  const client = new CDPClient(tab.webSocketDebuggerUrl, timeoutMs);
  await client.connect();
  try {
    return await fn(client, tab);
  } finally {
    client.close();
  }
}

async function evalInTab(client, expression, awaitPromise = true) {
  const res = await client.send("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise,
  });
  if (res.exceptionDetails) {
    const desc =
      res.exceptionDetails.exception?.description ||
      res.exceptionDetails.text ||
      "Evaluation exception";
    throw new Error(desc);
  }
  return res.result?.value;
}

function writeOrPrint(text, outPath, maxChars) {
  if (outPath) {
    fs.writeFileSync(outPath, text, "utf8");
    console.log(JSON.stringify({ ok: true, saved: outPath, chars: text.length }));
    return;
  }
  if (maxChars && text.length > maxChars) {
    console.log(text.slice(0, maxChars));
    console.error(`\n[truncated: total ${text.length} chars; pass --out <file> or --max-chars to read more]`);
  } else {
    console.log(text);
  }
}

async function main() {
  const { cmd, args, opts } = parseArgs(process.argv.slice(2));
  const port = getPort(opts);
  const timeoutMs = Number(opts.timeout || DEFAULT_TIMEOUT);

  if (cmd === "help" || cmd === "--help" || cmd === "-h") {
    console.log(`Usage: cdp <command> [args] [options]
Commands:
  status                                  Check if Chrome分身 is reachable on 127.0.0.1:<port>
  tabs [--json]                           List open page tabs
  open <url> [--tab <sel>] [--wait 2000]  Open URL in new tab (or navigate existing --tab)
  text <tab> [--selector css] [--max-chars 12000] [--out file]
                                          Extract visible text from page or element
  ax <tab> [--filter kw] [--limit 120]    Extract interactive accessibility nodes
  fetch <tab> <urlOrPath> [--method GET|POST] [--body json] [--header 'K:V'] [--out file] [--max-chars 12000]
                                          Fetch same-origin API using tab's logged-in cookies
  eval <tab> <jsExpr> [--file script.js] [--out file] [--max-chars 12000]
                                          Run JS expression in page context
  close <tab>                             Close a tab
Global options:
  --port <9222>  --timeout <15000>`);
    return;
  }

  if (cmd === "status") {
    try {
      const ver = await httpJson(`http://127.0.0.1:${port}/json/version`, 1500);
      const tabs = await listPageTabs(port);
      console.log(JSON.stringify({ ok: true, port, browser: ver.Browser, tabCount: tabs.length }));
    } catch (err) {
      console.log(JSON.stringify({ ok: false, port, reason: err.message }));
      process.exit(1);
    }
    return;
  }

  if (cmd === "tabs") {
    const tabs = await listPageTabs(port);
    if (opts.json) {
      console.log(
        JSON.stringify(
          tabs.map((t, i) => ({ index: i, id: t.id, title: t.title, url: t.url })),
          null,
          2
        )
      );
    } else {
      tabs.forEach((t, i) => {
        console.log(`[${i}] ${t.id} | ${t.title || "(untitled)"} | ${t.url}`);
      });
    }
    return;
  }

  if (cmd === "open") {
    const url = args[0];
    if (!url) throw new Error("Usage: cdp open <url> [--tab <sel>] [--wait 2000]");
    const waitMs = Number(opts.wait ?? 1500);

    if (opts.tab !== undefined) {
      await withTab(port, String(opts.tab), timeoutMs, async (client, tab) => {
        await client.send("Page.enable");
        const loaded = new Promise((res) => {
          const t = setTimeout(res, Math.min(timeoutMs, 8000));
          client.on("Page.loadEventFired", () => {
            clearTimeout(t);
            res();
          });
        });
        await client.send("Page.navigate", { url });
        await loaded;
        if (waitMs > 0) await new Promise((r) => setTimeout(r, waitMs));
        const info = await evalInTab(client, "({ title: document.title, url: location.href })");
        console.log(JSON.stringify({ ok: true, id: tab.id, ...info }));
      });
      return;
    }

    const ver = await httpJson(`http://127.0.0.1:${port}/json/version`, 3000);
    const bClient = new CDPClient(ver.webSocketDebuggerUrl, timeoutMs);
    await bClient.connect();
    let targetId;
    try {
      const created = await bClient.send("Target.createTarget", { url });
      targetId = created.targetId;
    } finally {
      bClient.close();
    }

    if (waitMs > 0) await new Promise((r) => setTimeout(r, waitMs));
    const tabs = await listPageTabs(port);
    const tab = tabs.find((t) => t.id === targetId) || { id: targetId, title: "", url };
    console.log(JSON.stringify({ ok: true, id: tab.id, title: tab.title, url: tab.url }));
    return;
  }

  if (cmd === "text") {
    const tabSel = args[0];
    const css = opts.selector || null;
    const maxChars = Number(opts["max-chars"] || 12000);
    const out = await withTab(port, tabSel, timeoutMs, async (client) => {
      const expr = `(() => {
        const sel = ${JSON.stringify(css)};
        const root = sel ? document.querySelector(sel) : document.body;
        if (!root) return { error: "Selector not found: " + sel };
        return {
          title: document.title,
          url: location.href,
          text: (root.innerText || root.textContent || "").replace(/\\n{3,}/g, "\\n\\n").trim()
        };
      })()`;
      return await evalInTab(client, expr);
    });
    if (out?.error) throw new Error(out.error);
    const payload = `TITLE: ${out.title}\nURL: ${out.url}\n---\n${out.text}`;
    writeOrPrint(payload, opts.out, maxChars);
    return;
  }

  if (cmd === "ax") {
    const tabSel = args[0];
    const filter = opts.filter ? String(opts.filter).toLowerCase() : "";
    const limit = Number(opts.limit || 120);
    const keepRoles = new Set([
      "button",
      "link",
      "textbox",
      "searchbox",
      "combobox",
      "tab",
      "menuitem",
      "checkbox",
      "radio",
      "switch",
      "heading",
      "option",
    ]);
    const lines = await withTab(port, tabSel, timeoutMs, async (client) => {
      await client.send("Accessibility.enable");
      const tree = await client.send("Accessibility.getFullAXTree", {});
      const out = [];
      for (const n of tree.nodes || []) {
        if (n.ignored) continue;
        const role = n.role?.value || "";
        const name = (n.name?.value || "").trim().replace(/\s+/g, " ");
        if (!keepRoles.has(role) || !name) continue;
        if (filter && !name.toLowerCase().includes(filter) && !role.toLowerCase().includes(filter)) {
          continue;
        }
        const val = n.value?.value ? ` val=${JSON.stringify(n.value.value)}` : "";
        out.push(`[${role}] ${name}${val}`);
        if (out.length >= limit) break;
      }
      return out;
    });
    console.log(lines.join("\n"));
    return;
  }

  if (cmd === "fetch") {
    const tabSel = args[0];
    const reqUrl = args[1];
    if (!tabSel || !reqUrl) {
      throw new Error("Usage: cdp fetch <tab> <urlOrPath> [--method GET|POST] [--body '...'] [--out file]");
    }
    const method = String(opts.method || "GET").toUpperCase();
    const headers = {};
    for (const h of opts.header || []) {
      const idx = h.indexOf(":");
      if (idx > 0) headers[h.slice(0, idx).trim()] = h.slice(idx + 1).trim();
    }
    let body = opts.body;
    if (opts["body-file"]) {
      body = fs.readFileSync(opts["body-file"], "utf8");
    }
    if (body !== undefined && !Object.keys(headers).some((k) => k.toLowerCase() === "content-type")) {
      headers["Content-Type"] = "application/json";
    }
    const maxChars = Number(opts["max-chars"] || 12000);
    const result = await withTab(port, tabSel, timeoutMs, async (client) => {
      const expr = `(async () => {
        const init = { method: ${JSON.stringify(method)}, credentials: "include", headers: ${JSON.stringify(headers)} };
        if (${JSON.stringify(body !== undefined)}) init.body = ${JSON.stringify(body ?? null)};
        const r = await fetch(${JSON.stringify(reqUrl)}, init);
        const text = await r.text();
        return { status: r.status, ok: r.ok, url: r.url, contentType: r.headers.get("content-type") || "", text };
      })()`;
      return await evalInTab(client, expr, true);
    });
    const meta = { status: result.status, ok: result.ok, url: result.url, contentType: result.contentType };
    if (opts.out) {
      fs.writeFileSync(opts.out, result.text, "utf8");
      console.log(JSON.stringify({ ...meta, saved: opts.out, chars: result.text.length }));
    } else {
      console.error(JSON.stringify(meta));
      writeOrPrint(result.text, null, maxChars);
    }
    if (!result.ok) process.exitCode = 2;
    return;
  }

  if (cmd === "eval") {
    const tabSel = args[0];
    let expr = args[1];
    if (opts.file) expr = fs.readFileSync(opts.file, "utf8");
    if (!tabSel || !expr) throw new Error("Usage: cdp eval <tab> <jsExpr> [--file script.js]");
    const maxChars = Number(opts["max-chars"] || 12000);
    const val = await withTab(port, tabSel, timeoutMs, async (client) => {
      return await evalInTab(client, expr, true);
    });
    const text = typeof val === "string" ? val : JSON.stringify(val, null, 2);
    writeOrPrint(text ?? "undefined", opts.out, maxChars);
    return;
  }

  if (cmd === "close") {
    const tabSel = args[0];
    const tabs = await listPageTabs(port);
    const tab = resolveTab(tabs, tabSel);
    const ver = await httpJson(`http://127.0.0.1:${port}/json/version`, 3000);
    const bClient = new CDPClient(ver.webSocketDebuggerUrl, timeoutMs);
    await bClient.connect();
    try {
      const res = await bClient.send("Target.closeTarget", { targetId: tab.id });
      console.log(JSON.stringify({ ok: Boolean(res.success), closed: tab.id, title: tab.title }));
    } finally {
      bClient.close();
    }
    return;
  }

  throw new Error(`Unknown command: ${cmd}. Run 'cdp help'.`);
}

main().catch((err) => {
  console.error(`ERROR: ${err.message}`);
  process.exit(1);
});
