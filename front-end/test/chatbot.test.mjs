// Tests for public/chatbot.js without a browser or npm packages: the script runs in node:vm against a small fake DOM
// with a stubbed fetch. Run from the repo root:  node --test front-end/test/
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const SOURCE = readFileSync(new URL("../public/chatbot.js", import.meta.url), "utf8");
const STATIC_GREETING = "Chào bạn! Bạn muốn hỏi về giao hàng, đổi trả hay khuyến mãi?";

// ---------------------------------------------------------------- fake DOM (only what chatbot.js uses)

class Text {
  constructor(value) { this.value = value; this.parent = null; }
  get textContent() { return this.value; }
}

class El {
  constructor(tag, attrs = {}) {
    this.tagName = tag.toUpperCase();
    this.attrs = {};
    this.dataset = {};
    this.children = [];
    this.parent = null;
    this.listeners = {};
    this.hidden = false;
    this.disabled = false;
    this.scrollTop = 0;
    this.scrollHeight = 0;
    this.classes = new Set();
    this.classList = { add: (c) => this.classes.add(c), contains: (c) => this.classes.has(c), remove: (c) => this.classes.delete(c) };
    for (const [k, v] of Object.entries(attrs)) this.setAttribute(k, v);
  }
  get className() { return [...this.classes].join(" "); }
  set className(v) { this.classes = new Set(String(v).split(/\s+/).filter(Boolean)); }
  get id() { return this.attrs.id; }
  setAttribute(k, v) {
    if (k === "class") this.className = v;
    else if (k.startsWith("data-")) this.dataset[k.slice(5).replace(/-(\w)/g, (_, c) => c.toUpperCase())] = String(v);
    else this.attrs[k] = String(v);
  }
  getAttribute(k) {
    if (k.startsWith("data-")) return this.dataset[k.slice(5).replace(/-(\w)/g, (_, c) => c.toUpperCase())] ?? null;
    return this.attrs[k] ?? null;
  }
  removeAttribute(k) { delete this.attrs[k]; }
  append(...nodes) {
    for (const n of nodes) {
      const node = typeof n === "string" ? new Text(n) : n;
      node.parent?.children.splice(node.parent.children.indexOf(node), 1);
      node.parent = this;
      this.children.push(node);
    }
  }
  appendChild(node) { this.append(node); return node; }
  replaceChildren(...nodes) { for (const c of this.children) c.parent = null; this.children = []; this.append(...nodes); }
  remove() { this.parent?.children.splice(this.parent.children.indexOf(this), 1); this.parent = null; }
  get textContent() { return this.children.map((c) => c.textContent).join(""); }
  set textContent(v) { this.replaceChildren(String(v)); }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  dispatch(type, event = {}) { for (const fn of this.listeners[type] || []) fn({ preventDefault() {}, ...event }); }
  click() { this.clicks = (this.clicks || 0) + 1; this.dispatch("click", { target: this }); }
  showPopover() { if (this.popoverOpen) throw new DOMException("already open", "InvalidStateError"); this.popoverOpen = true; }
  hidePopover() { if (!this.popoverOpen) throw new DOMException("not open", "InvalidStateError"); this.popoverOpen = false; }
  close() { this.open = false; this.dispatch("close"); }  // <dialog>
  focus() {}
  matches(selector) { return selector.split(",").some((s) => matchesChain(this, s.trim().split(/\s+/))); }
  closest(selector) { for (let e = this; e instanceof El; e = e.parent) if (e.matches(selector)) return e; return null; }
  elements() { return this.children.filter((c) => c instanceof El).flatMap((c) => [c, ...c.elements()]); }
  querySelectorAll(selector) { return this.elements().filter((e) => e.matches(selector)); }
  querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; }
}

function matchesSimple(el, part) {
  const m = part.match(/^([a-z]+)?(?:#([\w-]+))?((?:\.[\w-]+)*)(?:\[([\w-]+)=['"]([^'"]*)['"]\])?$/i);
  if (!m) throw new Error(`fake DOM does not support selector ${part}`);
  const [, tag, id, classes, attr, value] = m;
  return (!tag || el.tagName === tag.toUpperCase()) && (!id || el.id === id)
    && classes.split(".").filter(Boolean).every((c) => el.classList.contains(c))
    && (!attr || el.getAttribute(attr) === value);
}

function matchesChain(el, parts) {
  if (!matchesSimple(el, parts.at(-1))) return false;
  let rest = parts.slice(0, -1);
  for (let a = el.parent; rest.length && a instanceof El; a = a.parent) if (matchesSimple(a, rest.at(-1))) rest = rest.slice(0, -1);
  return rest.length === 0;
}

function h(tag, attrs = {}, ...children) { const e = new El(tag, attrs); e.append(...children); return e; }

// The chatbot part of index.html
function buildPage() {
  const root = h("body", {},
    h("section", { id: "chatbot" },
      h("button", { id: "chatbot-close" }),
      h("div", { id: "chatbot-messages", class: "chatbot-messages" }, h("div", { class: "chat-message" }, h("p", {}, STATIC_GREETING))),
      h("div", { id: "chatbot-topics", role: "group" },
        h("button", {}, "Giao hàng"), h("button", {}, "Đổi trả"),
        h("button", { "data-hint": "promotions", "data-question": "Bên mình đang có khuyến mãi gì?" }, "Khuyến mãi")),
      h("form", { id: "chatbot-form" }, h("input", { id: "chatbot-input" }), h("button", { type: "submit" }, "Gửi"))),
    h("button", { id: "chatbot-toggle" }),
    h("button", { id: "back-to-top" }),
    h("button", { id: "open-cart" }),
    h("dialog", { id: "cart-dialog" }, h("button", { class: "close" }, "×"),
      h("div", { id: "order-hint" }, h("p"), h("button", { class: "order-hint-close" }, "×"),
        h("button", { class: "order-hint-cancel" }, "Hủy đặt hàng"))));
  root.querySelector("#chatbot").hidden = true;
  return root;
}

// ---------------------------------------------------------------- harness

const json = (status, body) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const sse = (...chunks) => new Response(new ReadableStream({
  start(c) { const enc = new TextEncoder(); for (const ch of chunks) c.enqueue(enc.encode(ch)); c.close(); },
}), { status: 200 });
const event = (e) => `data: ${JSON.stringify(e)}\n\n`;
const tick = async (n = 20) => { for (let i = 0; i < n; i++) await new Promise((r) => setImmediate(r)); };

const POLICIES = [
  { id: "bao-hanh-apple", title: "Chính sách bảo hành sản phẩm Apple" },
  { id: "doi-tra", title: "Chính sách đổi trả" },
];
const SESSION = { thread_id: "t-session", greeting: "Dạ, em chào anh/chị nha." };

/** Load chatbot.js into a fresh page. routes: url -> handler(opts) returning a Response or a Promise of one. */
function load(routes = {}) {
  const page = buildPage();
  const calls = [];
  const docListeners = {};
  const document = {
    querySelector: (s) => page.querySelector(s),
    querySelectorAll: (s) => page.querySelectorAll(s),
    createElement: (tag) => new El(tag),
    addEventListener: (type, fn) => (docListeners[type] ||= []).push(fn),
    dispatchEvent: (event) => { for (const fn of docListeners[event.type] || []) fn(event); },
  };
  const fetch = async (url, opts = {}) => {
    calls.push({ url, body: opts.body });
    const route = routes[url];
    if (!route) throw new TypeError(`no route for ${url}`);
    return route(opts);
  };
  // Fake clock: chatbot.js timers only run when the test calls runTimers()
  const timers = new Map();
  let nextTimer = 0;
  const setTimeout = (fn, ms) => { timers.set(++nextTimer, { fn, ms }); return nextTimer; };
  const clearTimeout = (id) => timers.delete(id);
  const runTimers = () => { const due = [...timers.values()]; timers.clear(); for (const t of due) t.fn(); return due.map((t) => t.ms); };
  // app.js's updateCart: applies the change to a Map, like the real one
  const siteCart = new Map();
  const updateCart = async (change) => { change(siteCart); };
  // MutationObserver: the test calls attributeChanged(el) after changing an attribute such as dialog.open
  const observers = [];
  class MutationObserver {
    constructor(fn) { this.fn = fn; }
    observe(target) { observers.push({ target, fn: this.fn }); }
  }
  const attributeChanged = (el) => { for (const o of observers) if (o.target === el) o.fn([]); };
  const ctx = vm.createContext({ document, fetch, console, setTimeout, clearTimeout, updateCart, MutationObserver, Response,
    ReadableStream, TextDecoderStream, TextEncoder });
  vm.runInContext(SOURCE, ctx);
  const run = (code) => vm.runInContext(code, ctx);
  const firstBubble = () => page.querySelector("#chatbot-messages").querySelector(".chat-message").textContent;
  const lastBubble = () => page.querySelector("#chatbot-messages").querySelectorAll(".chat-message").at(-1);
  const chips = () => page.querySelector("#chatbot-topics").querySelectorAll("button");
  const send = (text) => { page.querySelector("#chatbot-input").value = text; page.querySelector("#chatbot-form").dispatch("submit"); };
  return { page, calls, run, firstBubble, lastBubble, chips, send, timers, runTimers, siteCart, document, attributeChanged,
    open: () => run("setChatbotOpen(true)"), close: () => run("setChatbotOpen(false)") };
}

// ---------------------------------------------------------------- page scripts share one global scope

test("chatbot.js declares no top-level name that another page script already declares", () => {
  // Classic <script>s share the global lexical scope: a second `const x` is a SyntaxError that stops the whole file
  const topLevel = (file) => new Set([...readFileSync(new URL(`../public/${file}`, import.meta.url), "utf8")
    .matchAll(/^(?:const|let|var|class|(?:async\s+)?function\*?)\s+([A-Za-z_$][\w$]*)/gm)].map((m) => m[1]));
  const mine = topLevel("chatbot.js");
  for (const other of ["app.js", "promotions-ux.js"]) {
    const clashes = [...topLevel(other)].filter((name) => mine.has(name));
    assert.deepEqual(clashes, [], `chatbot.js and ${other} both declare ${clashes.join(", ")}`);
  }
});

// ---------------------------------------------------------------- policy hint labels

test("policyHint shortens policy titles and keeps the full question", () => {
  const { run } = load();
  const hint = (title) => JSON.parse(JSON.stringify(run(`policyHint(${JSON.stringify(title)})`)));
  assert.deepEqual(hint("Chính sách bảo hành sản phẩm Apple"),
    { label: "Bảo hành Apple", question: "Cho em hỏi về chính sách bảo hành sản phẩm Apple" });
  assert.equal(hint("Chính sách đổi trả").label, "Đổi trả");
  assert.equal(hint("CHÍNH SÁCH giao hàng").label, "Giao hàng");
  assert.equal(hint("Chính sách đổi trả sản phẩm lỗi").label, "Đổi trả sản phẩm lỗi");  // not before a brand: kept
  assert.equal(hint("Chính sách đổi trả".normalize("NFD")).label, "Đổi trả");  // decomposed Unicode
  assert.equal(hint("Chính sách").label, "Chính sách");  // nothing to shorten: never an empty chip
  for (const bad of [null, undefined, "", "   ", 42]) assert.equal(run(`policyHint(${JSON.stringify(bad) ?? "undefined"})`), null);
});

// ---------------------------------------------------------------- greeting from the agent

test("first open shows the agent greeting and uses its thread", async () => {
  const p = load({ "/chat/session": () => json(200, SESSION), "/api/policies": () => json(200, POLICIES) });
  p.open();
  await tick();
  assert.equal(p.firstBubble(), SESSION.greeting);
  assert.equal(p.run("chatThreadId"), "t-session");
  assert.equal(p.calls.find((c) => c.url === "/chat/session").body, "{}");
});

test("a thread started by a message sent meanwhile is kept", async () => {
  let release;
  const p = load({ "/chat/session": () => new Promise((r) => { release = () => r(json(200, SESSION)); }),
    "/api/policies": () => json(200, POLICIES) });
  p.open();
  await tick();
  p.run("chatThreadId = 'from-first-message'");  // the stream's start event arrived before the session reply
  release();
  await tick();
  assert.equal(p.run("chatThreadId"), "from-first-message");
  assert.equal(p.firstBubble(), SESSION.greeting);
});

test("a failed greeting keeps the static one and is retried at the next open", async () => {
  let answers = [() => json(429, { detail: "slow down" }), () => json(200, SESSION)];
  const p = load({ "/chat/session": () => answers.shift()(), "/api/policies": () => json(200, POLICIES) });
  p.open();
  await tick();
  assert.equal(p.firstBubble(), STATIC_GREETING);
  p.close();
  p.open();
  await tick();
  assert.equal(p.firstBubble(), SESSION.greeting);
  assert.equal(p.calls.filter((c) => c.url === "/chat/session").length, 2);
});

test("opening twice while loading, or after success, calls each endpoint once", async () => {
  let release;
  const p = load({ "/chat/session": () => new Promise((r) => { release = () => r(json(200, SESSION)); }),
    "/api/policies": () => json(200, POLICIES) });
  p.open();
  p.close();
  p.open();
  release();
  await tick();
  p.close();
  p.open();
  await tick();
  assert.equal(p.calls.filter((c) => c.url === "/chat/session").length, 1);
  assert.equal(p.calls.filter((c) => c.url === "/api/policies").length, 1);
});

// ---------------------------------------------------------------- policy hints

test("policy hints replace the static ones, promotions last, broken entries skipped", async () => {
  const p = load({ "/chat/session": () => json(200, SESSION),
    "/api/policies": () => json(200, [...POLICIES, { id: "x" }, null, { id: "y", title: "" }]) });
  p.open();
  await tick();
  const chips = p.chips().map((b) => [b.textContent, b.dataset.question]);
  assert.deepEqual(chips, [
    ["Bảo hành Apple", "Cho em hỏi về chính sách bảo hành sản phẩm Apple"],
    ["Đổi trả", "Cho em hỏi về chính sách đổi trả"],
    ["Khuyến mãi", "Bên mình đang có khuyến mãi gì?"],
  ]);
});

test("unreachable policies keep the static hints", async () => {
  const p = load({ "/chat/session": () => json(200, SESSION), "/api/policies": () => { throw new TypeError("offline"); } });
  p.open();
  await tick();
  assert.deepEqual(p.chips().map((b) => b.textContent), ["Giao hàng", "Đổi trả", "Khuyến mãi"]);
});

test("hints arriving during a reply are disabled like the others", async () => {
  const p = load({ "/chat/session": () => json(200, SESSION), "/api/policies": () => json(200, POLICIES) });
  p.run("setChatBusy(true)");
  p.open();
  await tick();
  assert.ok(p.chips().every((b) => b.disabled));
});

test("clicking a hint sends its full question", async () => {
  const p = load({ "/chat/session": () => json(200, SESSION), "/api/policies": () => json(200, POLICIES),
    "/chat/stream": () => sse(event({ type: "start", thread_id: "t-session" }), event({ type: "done", answer: "Dạ" })) });
  p.open();
  await tick();
  const chip = p.chips().find((b) => b.textContent === "Đổi trả");
  p.page.querySelector("#chatbot-topics").dispatch("click", { target: chip });
  await tick();
  const sent = JSON.parse(p.calls.find((c) => c.url === "/chat/stream").body);
  assert.deepEqual(sent, { message: "Cho em hỏi về chính sách đổi trả", thread_id: "t-session" });
});

// ---------------------------------------------------------------- checkout from the chat

const INVITE = "Dạ, anh/chị điền thông tin nhận hàng vào form bên dưới để em lên đơn ngay nha.";
const AGENT_CART = [{ variant_id: "SM-A07S-128-BLK", quantity: 1, price: 4190000, name: "Galaxy A07s" }];
const closingReply = () => sse(event({ type: "start", thread_id: "t1" }),
  event({ type: "done", answer: "Dạ, anh/chị điền form đặt hàng bên dưới giúp em nha.", order_form: true, cart: AGENT_CART }));

async function closeSale(routes = {}) {
  const p = load({ "/chat/stream": closingReply, ...routes });
  p.send("Chốt đơn giúp tôi");
  await tick();
  return p;
}

test("closing a sale shows the invitation in the chat and opens the cart 3 seconds later", async () => {
  const p = await closeSale();
  const hint = p.page.querySelector("#order-hint");
  assert.equal(p.lastBubble().querySelector("p").textContent, INVITE);
  assert.equal(p.page.querySelector("#open-cart").clicks, undefined);  // not yet: the customer reads the reply first
  assert.ok(!hint.popoverOpen);
  assert.deepEqual(p.runTimers(), [3000]);
  await tick();
  assert.deepEqual([...p.siteCart], [["SM-A07S-128-BLK", 1]]);  // agent's cart copied into the site cart
  assert.equal(p.page.querySelector("#open-cart").clicks, 1);
  assert.ok(p.page.querySelector("#chatbot").hidden);
  assert.ok(hint.popoverOpen);  // the invitation floats over the cart
  assert.equal(hint.querySelector("p").textContent, INVITE);
});

test("the floating invitation hides when the order is placed, the cart closes, or the customer dismisses it", async () => {
  for (const finish of [
    (p) => p.document.dispatchEvent({ type: "pocket:order-placed" }),
    (p) => p.page.querySelector("#cart-dialog").dispatch("close"),
    (p) => {  // the dialog loses its open attribute before (or without) its close event arriving
      const dialog = p.page.querySelector("#cart-dialog");
      dialog.open = false;
      p.attributeChanged(dialog);
    },
    (p) => p.page.querySelector("#order-hint").querySelector("button").click(),
  ]) {
    const p = await closeSale();
    p.runTimers();
    await tick();
    finish(p);
    assert.ok(!p.page.querySelector("#order-hint").popoverOpen);
    p.page.querySelector("#cart-dialog").dispatch("close");  // closing afterwards must not throw
  }
});

test("a new message within the 3 seconds cancels opening the cart", async () => {
  const p = await closeSale();
  p.send("À khoan, cho tôi hỏi thêm");
  assert.equal(p.timers.size, 0);
});

test("the button opens the cart at once and the timer does not open it a second time", async () => {
  const p = await closeSale();
  p.lastBubble().querySelector("button").click();
  await tick();
  assert.equal(p.page.querySelector("#open-cart").clicks, 1);
  assert.equal(p.timers.size, 0);
  assert.ok(p.page.querySelector("#order-hint").popoverOpen);
});

test("a reply without order_form opens nothing", async () => {
  const p = load({ "/chat/stream": () => sse(event({ type: "done", answer: "Dạ, iPhone 16 còn hàng nha." })) });
  p.send("iPhone 16 còn không?");
  await tick();
  assert.equal(p.timers.size, 0);
  assert.equal(p.lastBubble().querySelector("button"), null);
});

// ---------------------------------------------------------------- how the chat's checkout ends

const THANKS = "Dạ, đơn **#ABC** đã đặt thành công.\n\nEm cảm ơn anh Minh nha.";
const CANCELLED = "Dạ, em đã hủy yêu cầu đặt hàng rồi nha. Em cảm ơn anh/chị.";
const checkoutButtons = (p) => p.page.querySelector("#chatbot-messages").querySelectorAll("div.chat-actions button");
const cartOpenedByChat = async (routes) => {
  const p = await closeSale(routes);
  p.runTimers();  // the cart opens
  await tick();
  p.page.querySelector("#cart-dialog").open = true;
  return p;
};

test("an order placed in the cart the chat opened is reported, thanked in the chat, and its buttons disabled", async () => {
  const p = await cartOpenedByChat({ "/chat/order-placed": () => json(200, { thread_id: "t1", answer: THANKS }) });
  p.document.dispatchEvent({ type: "pocket:order-placed", detail: { order_id: "abc" } });
  await tick();
  assert.deepEqual(JSON.parse(p.calls.find((c) => c.url === "/chat/order-placed").body), { thread_id: "t1", order_id: "abc" });
  assert.equal(p.lastBubble().textContent, "Dạ, đơn #ABC đã đặt thành công.Em cảm ơn anh Minh nha.");
  assert.deepEqual(checkoutButtons(p).map((b) => [b.textContent, b.disabled]),
    [["Mở giỏ hàng để đặt", true], ["Hủy đặt hàng", true]]);
  assert.ok(!p.page.querySelector("#order-hint").popoverOpen);
  assert.ok(p.page.querySelector("#chatbot").hidden);  // the cart still shows its confirmation
  p.page.querySelector("#cart-dialog").close();
  p.runTimers();
  assert.ok(!p.page.querySelector("#chatbot").hidden);  // the thanks is visible once the cart is closed
  p.page.querySelector("#cart-dialog").close();  // a second close does not report or reopen anything
  assert.equal(p.calls.filter((c) => c.url === "/chat/order-placed").length, 1);
});

test("an order placed without a checkout from the chat is not reported", async () => {
  const p = load({ "/chat/order-placed": () => json(200, { answer: THANKS }) });
  p.document.dispatchEvent({ type: "pocket:order-placed", detail: { order_id: "abc" } });
  await tick();
  assert.equal(p.calls.length, 0);
});

test("the thanks falls back to a fixed text when the agent cannot be reached", async () => {
  const p = await cartOpenedByChat({ "/chat/order-placed": () => json(503, { detail: "down" }) });
  p.document.dispatchEvent({ type: "pocket:order-placed", detail: { order_id: "abc" } });
  await tick();
  assert.equal(p.lastBubble().textContent, p.run("ORDER_THANKS_FALLBACK"));
});

test("Hủy đặt hàng in the chat cancels: no cart opening, agent's answer shown, buttons disabled", async () => {
  const p = await closeSale({ "/chat/order-cancel": () => json(200, { thread_id: "t1", answer: CANCELLED }) });
  checkoutButtons(p)[1].click();
  await tick();
  assert.deepEqual(JSON.parse(p.calls.find((c) => c.url === "/chat/order-cancel").body), { thread_id: "t1" });
  assert.equal(p.lastBubble().textContent, CANCELLED);
  assert.ok(checkoutButtons(p).every((b) => b.disabled));
  p.runTimers();
  await tick();
  assert.equal(p.page.querySelector("#open-cart").clicks, undefined);  // the 3-second opening was cancelled
});

test("Hủy đặt hàng in the hint over the cart closes the cart and shows the answer in the chat", async () => {
  const p = await cartOpenedByChat({ "/chat/order-cancel": () => json(200, { answer: CANCELLED }) });
  p.page.querySelector("#order-hint").querySelector(".order-hint-cancel").click();
  await tick();
  assert.ok(!p.page.querySelector("#cart-dialog").open);
  assert.ok(!p.page.querySelector("#order-hint").popoverOpen);
  p.runTimers();
  assert.ok(!p.page.querySelector("#chatbot").hidden);
  assert.equal(p.lastBubble().textContent, CANCELLED);
});

test("cancelling while the order is being submitted does nothing", async () => {
  const p = await cartOpenedByChat({ "/chat/order-cancel": () => json(200, { answer: CANCELLED }) });
  p.page.querySelector("#cart-dialog").querySelector(".close").disabled = true;  // app.js, during submit
  p.page.querySelector("#order-hint").querySelector(".order-hint-cancel").click();
  await tick();
  assert.equal(p.calls.filter((c) => c.url === "/chat/order-cancel").length, 0);
  assert.ok(checkoutButtons(p).every((b) => !b.disabled));
});

// ---------------------------------------------------------------- SSE reply parsing

async function stream(...chunks) {
  const p = load({ "/chat/stream": () => sse(...chunks) });
  const bubble = new El("div");
  const result = await p.run("(bubble) => streamAgent('hi', bubble)")(bubble);
  return { result: result && JSON.parse(JSON.stringify(result)), bubble, threadId: p.run("chatThreadId") };
}

test("an event split across chunks is joined, and the done event is the result", async () => {
  const done = event({ type: "done", answer: "Giá 24.999.000đ", order_form: false });
  const { result, threadId } = await stream(
    event({ type: "start", thread_id: "t1" }), event({ type: "token", text: "Để em xem" }), event({ type: "reset" }),
    event({ type: "token", text: "Giá " }), done.slice(0, 15), done.slice(15));
  assert.equal(threadId, "t1");
  assert.deepEqual(result, { type: "done", answer: "Giá 24.999.000đ", order_form: false });
});

test("reset drops the lead-in written before a tool call", async () => {
  // No done event, so the result is the text kept after the reset
  const { result, bubble } = await stream(event({ type: "token", text: "Để em xem " }), event({ type: "reset" }),
    event({ type: "status", text: "Đang tìm sản phẩm phù hợp…" }), event({ type: "token", text: "Có 3 máy" }));
  assert.deepEqual(result, { answer: "Có 3 máy" });
  assert.equal(bubble.textContent, "Có 3 máy");
});

test("overload error shows the agent's message; other errors fall back to keyword replies", async () => {
  assert.deepEqual((await stream(event({ type: "error", status: 429, detail: "Thử lại sau" }))).result, { answer: "Thử lại sau" });
  assert.equal((await stream(event({ type: "error", status: 502, detail: "bad key" }))).result, null);
});

test("a stream cut before done keeps the text that arrived", async () => {
  const { result, bubble } = await stream(event({ type: "token", text: "Dạ, bên em " }), event({ type: "token", text: "có" }));
  assert.deepEqual(result, { answer: "Dạ, bên em có" });
  assert.equal(bubble.textContent, "Dạ, bên em có");
});
