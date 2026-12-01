const chatbot = document.querySelector("#chatbot");
const chatbotToggle = document.querySelector("#chatbot-toggle");
const chatbotClose = document.querySelector("#chatbot-close");
const chatMessages = document.querySelector("#chatbot-messages");
const chatForm = document.querySelector("#chatbot-form");
const chatInput = document.querySelector("#chatbot-input");
const chatBackToTop = document.querySelector("#back-to-top");

const chatTopics = [
  [
    /giao hang|van chuyen|ship/,
    "Bạn có thể xem khu vực giao hàng, thời gian dự kiến và phí giao hàng trong chính sách.",
    "Xem giao hàng",
    "#chinh-sach/giao-hang",
  ],
  [
    /doi tra|hoan tien|tra hang|doi hang/,
    "Chính sách đổi trả có thông tin về thời hạn, điều kiện và cách gửi yêu cầu.",
    "Xem đổi trả",
    "#chinh-sach/doi-tra",
  ],
  [
    /tra gop/,
    "Bạn có thể tham khảo hình thức trả góp và điều kiện áp dụng tại đây.",
    "Xem trả góp",
    "#chinh-sach/tra-gop",
  ],
  [
    /khuyen mai|uu dai|ma giam|giam gia|voucher/,
    "Trang khuyến mãi liệt kê mã giảm, thời gian hiệu lực và điều kiện áp dụng.",
    "Xem khuyến mãi",
    "#khuyen-mai",
  ],
  [
    /bao hanh.*samsung|samsung.*bao hanh/,
    "Xem điều kiện và quy trình bảo hành cho thiết bị Samsung.",
    "Bảo hành Samsung",
    "#chinh-sach/bao-hanh-samsung",
  ],
  [
    /bao hanh.*(apple|iphone)|(apple|iphone).*bao hanh/,
    "Xem điều kiện và quy trình bảo hành cho thiết bị Apple.",
    "Bảo hành Apple",
    "#chinh-sach/bao-hanh-apple",
  ],
  [
    /bao hanh/,
    "Bạn có thể chọn chính sách bảo hành theo hãng ở trang chính sách.",
    "Xem các chính sách",
    "#chinh-sach",
  ],
  [
    /cu sac|adapter/,
    "Bạn có thể xem các mẫu củ sạc và giá trong danh mục.",
    "Xem củ sạc",
    "#cu-sac",
  ],
  [
    /phu kien/,
    "Danh mục phụ kiện có bộ lọc theo hãng để bạn tìm nhanh hơn.",
    "Xem phụ kiện",
    "#phu-kien",
  ],
  [
    /dien thoai|iphone|samsung/,
    "Bạn có thể chọn hãng, màu và dung lượng trong danh mục điện thoại.",
    "Xem điện thoại",
    "#dien-thoai",
  ],
];

function addChatMessage(text, user = false, linkText, href) {
  const bubble = document.createElement("div");
  bubble.className = user ? "chat-message user" : "chat-message";
  const message = document.createElement("p");
  message.textContent = text;
  bubble.append(message);
  if (href) {
    const link = document.createElement("a");
    link.href = href;
    link.textContent = linkText;
    bubble.append(link);
  }
  chatMessages.append(bubble);
  chatMessages.scrollTop = chatMessages.scrollHeight;
  return bubble;
}

// Text, **bold** and http(s) links (bare or [text](url)) built as DOM nodes, so agent output cannot inject HTML.
// Ported from agent/static/index.html (renderInline / appendLinked).
function appendInline(parent, text) {
  text.split(/\*\*(.+?)\*\*/g).forEach((part, index) => {
    part = part.replaceAll("**", "");
    if (!part) return;
    const target = index % 2 ? parent.appendChild(document.createElement("strong")) : parent;
    const link = /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])/g;
    let last = 0;
    for (let match; (match = link.exec(part));) {
      target.append(part.slice(last, match.index));
      const a = document.createElement("a");
      a.href = match[2] || match[3];
      a.textContent = match[1] || match[3];
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      target.append(a);
      last = link.lastIndex;
    }
    target.append(part.slice(last));
  });
}

// The agent answers in light markdown (agent/prompts.py rule 11b): paragraphs, "- " / "1. " lists, bold, links.
// Re-rendered on every streamed token, so it replaces the bubble's content.
function renderAgentMessage(bubble, text) {
  bubble.replaceChildren();
  let paragraph = [];
  let list = null;
  const flush = () => {
    const joined = paragraph.join("\n").trim();
    paragraph = [];
    if (!joined) return;
    const p = bubble.appendChild(document.createElement("p"));
    appendInline(p, joined);
  };
  for (const line of text.replace(/^#{1,6}\s+/gm, "").split("\n")) {
    const item = line.match(/^\s*(?:[-*•]|(\d+)[.)])\s+(.*)$/);
    if (item) {
      flush();
      const tag = item[1] ? "OL" : "UL";
      if (list?.tagName !== tag) list = bubble.appendChild(document.createElement(tag));
      appendInline(list.appendChild(document.createElement("li")), item[2]);
    } else if (!line.trim()) {
      if (!list) flush();
    } else {
      list = null;
      paragraph.push(line);
    }
  }
  flush();
  chatMessages.scrollTop = chatMessages.scrollHeight;
}

// ---------------------------------------------------------------- checkout from the chat
// When the agent closes a sale (order_form), the chat shows ORDER_FORM_MESSAGE, and OPEN_CART_DELAY_MS later the
// agent's cart is copied into the site cart and the cart opens, where checkout already exists. The same message
// then floats over the cart (#order-hint) until the order is placed or the cart is closed.
// The checkout ends in one of two ways, each reported to the agent, which answers in the chat and empties its cart:
// the order is placed (app.js "pocket:order-placed" -> /chat/order-placed: thanks) or the customer presses
// "Hủy đặt hàng" (-> /chat/order-cancel). Either way its buttons are disabled.
const ORDER_FORM_MESSAGE = "Dạ, anh/chị điền thông tin nhận hàng vào form bên dưới để em lên đơn ngay nha.";
const OPEN_CART_DELAY_MS = 3000;
// Used only when the agent cannot be reached; the agent's own texts are in agent/orders.py
const ORDER_THANKS_FALLBACK = "Dạ, em cảm ơn anh/chị đã đặt hàng bên em nha. Bên em sẽ gọi xác nhận trước khi giao.";
const CANCEL_FALLBACK = "Dạ, em đã hủy yêu cầu đặt hàng rồi nha. Em cảm ơn anh/chị, cần tư vấn thêm gì cứ nhắn em nha.";
const orderHint = document.querySelector("#order-hint");
let openCartTimer = null;
let orderHintShown = false;
let checkoutButtons = null;  // the pending checkout's buttons in the chat, null when none
let revealChatAfterCart = false;

function showOrderHint() {
  orderHint.querySelector("p").textContent = ORDER_FORM_MESSAGE;
  if (!orderHintShown) orderHint.showPopover();  // after the modal cart opened: drawn above it
  orderHintShown = true;
}

function hideOrderHint() {
  if (orderHintShown) orderHint.hidePopover();
  orderHintShown = false;
}

function cancelAutoOpenCart() {
  clearTimeout(openCartTimer);
  openCartTimer = null;
}

async function openSiteCart(items) {
  cancelAutoOpenCart();
  await updateCart((next) => {  // app.js
    for (const { variant_id, quantity } of items) {
      next.set(variant_id, Math.min(20, Math.max(next.get(variant_id) || 0, quantity)));
    }
  });
  setChatbotOpen(false, false);
  document.querySelector("#open-cart").click();
  showOrderHint();
}

function startCheckout(bubble, items) {
  renderAgentMessage(bubble, ORDER_FORM_MESSAGE);
  endCheckout();  // an earlier checkout still pending is replaced by this one
  // Also buttons: open the cart now (or again after closing it), or cancel
  const actions = bubble.appendChild(document.createElement("div"));
  actions.className = "chat-actions";
  const open = actions.appendChild(document.createElement("button"));
  open.type = "button";
  open.textContent = "Mở giỏ hàng để đặt";
  open.addEventListener("click", () => openSiteCart(items));
  const cancel = actions.appendChild(document.createElement("button"));
  cancel.type = "button";
  cancel.className = "secondary";
  cancel.textContent = "Hủy đặt hàng";
  cancel.addEventListener("click", cancelCheckout);
  checkoutButtons = [open, cancel];
  openCartTimer = setTimeout(() => openSiteCart(items), OPEN_CART_DELAY_MS);
}

// Ends the pending checkout: no more auto-open, hint hidden, buttons disabled. False when there was none.
function endCheckout() {
  cancelAutoOpenCart();
  hideOrderHint();
  if (!checkoutButtons) return false;
  checkoutButtons.forEach((button) => { button.disabled = true; });
  checkoutButtons = null;
  return true;
}

// Tell the agent how the checkout ended and show its answer (or the fallback) as a new chat message
async function reportCheckout(path, body, fallback) {
  const bubble = addChatMessage("Đang trả lời…");
  bubble.classList.add("md");
  let answer = fallback;
  try {
    const response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (response.ok) answer = (await response.json()).answer || fallback;
  } catch {
    // agent unreachable: the fallback text
  }
  renderAgentMessage(bubble, answer);
}

// Opened after the current click is done: the document click handler below closes the chat on clicks outside it
function revealChat() {
  setTimeout(() => setChatbotOpen(true, false));
}

function cancelCheckout() {
  if (orderHintCart.querySelector(".close")?.disabled) return;  // the order is being submitted (app.js)
  if (!endCheckout()) return;
  if (orderHintCart.open) orderHintCart.close();  // pressed in the hint floating over the cart
  reportCheckout("/chat/order-cancel", { thread_id: chatThreadId }, CANCEL_FALLBACK);
  revealChat();
}

orderHint.querySelector(".order-hint-close").addEventListener("click", hideOrderHint);
orderHint.querySelector(".order-hint-cancel").addEventListener("click", cancelCheckout);
// Hide when the cart closes. The dialog's "close" event is a queued task that can arrive late (or, in a background
// tab, not before the popover is still showing); its open attribute changes at once, so watch that as well.
// (not named cartDialog: app.js declares that, and both classic scripts share one global scope)
const orderHintCart = document.querySelector("#cart-dialog");
function onCartClosed() {
  hideOrderHint();
  if (!revealChatAfterCart) return;
  revealChatAfterCart = false;  // the agent's thanks is waiting in the chat
  revealChat();
}
orderHintCart.addEventListener("close", onCartClosed);
new MutationObserver(() => { if (!orderHintCart.open) onCartClosed(); })
  .observe(orderHintCart, { attributes: true, attributeFilter: ["open"] });
// app.js, after the order is confirmed in the cart. Only an order from the cart the agent opened is reported.
document.addEventListener("pocket:order-placed", (event) => {
  const orderId = event.detail?.order_id;
  if (!endCheckout() || !orderId) return;
  revealChatAfterCart = true;  // the cart now shows the confirmation; the chat opens once it is closed
  reportCheckout("/chat/order-placed", { thread_id: chatThreadId, order_id: orderId }, ORDER_THANKS_FALLBACK);
});

let chatThreadId = null;
let chatBusy = false;

// Send the message as an HTTP POST and stream the agent's Server-Sent Events reply into `bubble`
// (gateway POST /chat/stream -> agent/api.py; EventSource cannot POST, so the body is read as a stream).
// Events: start {thread_id}, status {text}, token {text}, reset, done {answer, cart, order_form...}, error {status, detail}.
// Returns the done event, {answer} for an overload message or a reply cut off midway, or null to use the keyword replies.
async function streamAgent(message, bubble) {
  let text = "";
  try {
    const response = await fetch("/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify({ message, thread_id: chatThreadId }),
    });
    // nginx rate limit (10 messages/minute): say so instead of silently switching to keyword replies
    if (response.status === 429) return { answer: "Dạ, anh/chị nhắn hơi nhanh, chờ khoảng một phút rồi hỏi lại giúp em nha." };
    if (!response.ok || !response.body) return null;
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop();  // last block may be incomplete
      for (const block of blocks) {
        const data = block.split("\n").filter((line) => line.startsWith("data:"))
          .map((line) => line.slice(5).trimStart()).join("\n");
        if (!data) continue;
        const event = JSON.parse(data);
        if (event.type === "start") chatThreadId = event.thread_id;
        else if (event.type === "status" && !text) renderAgentMessage(bubble, event.text);
        else if (event.type === "token") renderAgentMessage(bubble, (text += event.text));
        else if (event.type === "reset") {  // text before a tool call was only a lead-in: drop it from view too
          text = "";
          renderAgentMessage(bubble, "Đang trả lời…");
        }
        else if (event.type === "done") return event;
        // Overloaded: the agent's own "try again later" message. Other errors (e.g. bad API key) use the keyword replies.
        else if (event.type === "error") return event.status === 429 ? { answer: event.detail } : null;
      }
    }
  } catch {
    // network error or malformed event: keep what already arrived, else fall back
  }
  return text ? { answer: text } : null;
}

function setChatBusy(busy) {
  chatBusy = busy;
  chatbot.querySelectorAll("#chatbot-form button, #chatbot-topics button").forEach((button) => {
    button.disabled = busy;
  });
}

async function sendChatMessage(text) {
  const message = text.trim();
  if (!message || chatBusy) return;
  cancelAutoOpenCart();  // a new message within the 3 seconds means the customer is not checking out yet
  addChatMessage(message, true);
  const bubble = addChatMessage("Đang trả lời…");
  bubble.classList.add("md");
  bubble.setAttribute("aria-busy", "true");  // screen readers wait for the finished answer, not every token
  setChatBusy(true);
  const reply = await streamAgent(message, bubble);
  setChatBusy(false);
  bubble.removeAttribute("aria-busy");
  if (reply) {
    renderAgentMessage(bubble, reply.answer);
    if (reply.order_form && reply.cart?.length) startCheckout(bubble, reply.cart);
    return;
  }
  bubble.remove();
  const query = message
    .toLowerCase()
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .replaceAll("đ", "d");
  const topic = chatTopics.find(([keywords]) => keywords.test(query));
  if (topic) {
    const [, reply, label, href] = topic;
    addChatMessage(reply, false, label, href);
  } else {
    addChatMessage(
      "Bạn thử hỏi về giao hàng, đổi trả, bảo hành, trả góp hoặc khuyến mãi nhé.",
    );
  }
}

// The agent's own greeting (POST /chat/session -> agent /session) replaces the static one in index.html and
// opens the conversation thread. Returns false when the agent is unreachable: the static greeting stays.
async function startAgentSession() {
  try {
    const response = await fetch("/chat/session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    if (!response.ok) return false;
    const { greeting, thread_id: threadId } = await response.json();
    chatThreadId ??= threadId;  // a message sent meanwhile already started its own thread: keep that one
    const first = chatMessages.querySelector(".chat-message");
    if (greeting && first) {
      first.classList.add("md");
      renderAgentMessage(first, greeting);
    }
    return true;
  } catch {
    return false;
  }
}

// One hint per store policy: a short label and the full question it sends.
// "Chính sách bảo hành sản phẩm Apple" -> "Bảo hành Apple" / "Cho em hỏi về chính sách bảo hành sản phẩm Apple".
// "sản phẩm" is dropped only before a brand (capital letter). null when the policy has no usable title.
function policyHint(title) {
  if (typeof title !== "string" || !title.trim()) return null;
  const full = title.normalize("NFC").trim();
  const short = full.replace(/^chính sách\s+/i, "").replace(/\s+sản phẩm(?=\s+\p{Lu})/u, "");
  return {
    label: short.charAt(0).toUpperCase() + short.slice(1),
    question: `Cho em hỏi về ${full.charAt(0).toLowerCase()}${full.slice(1)}`,
  };
}

// Policy hints above the input, from /api/policies. They replace the static Giao hàng / Đổi trả hints;
// "Khuyến mãi" (not a policy) stays last. Returns false on failure: the static hints stay.
async function loadPolicyHints() {
  try {
    const response = await fetch("/api/policies");
    if (!response.ok) return false;
    const hints = (await response.json()).map((policy) => policyHint(policy?.title)).filter(Boolean);
    if (!hints.length) return true;
    const topics = document.querySelector("#chatbot-topics");
    const buttons = hints.map(({ label, question }) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = label;
      button.dataset.question = question;
      return button;
    });
    const promo = topics.querySelector("[data-hint='promotions']");
    topics.replaceChildren(...buttons, ...(promo ? [promo] : []));
    setChatBusy(chatBusy);  // new buttons follow the current busy state
    return true;
  } catch {
    return false;
  }
}

// Run task on panel open until it has succeeded once; a failure (429, agent restarting) retries at the next open.
function untilSucceeded(task) {
  let state = "idle";  // idle -> running -> done, or back to idle when the task fails
  return async () => {
    if (state !== "idle") return;
    state = "running";
    state = (await task()) ? "done" : "idle";
  };
}

const ensureGreeting = untilSucceeded(startAgentSession);
const ensurePolicyHints = untilSucceeded(loadPolicyHints);

function setChatbotOpen(open, restoreFocus = true) {
  if (open) {
    ensureGreeting();
    ensurePolicyHints();
  }
  chatbot.hidden = !open;
  chatbotToggle.hidden = open;

  chatbotToggle.setAttribute("aria-expanded", String(open));
  chatbotToggle.setAttribute(
    "aria-label",
    open ? "Đóng chatbot" : "Mở chatbot",
  );

  if (open) {
    chatMessages.scrollTop = chatMessages.scrollHeight;
    chatInput.focus();
  } else if (restoreFocus) {
    chatbotToggle.focus();
  }
}

chatbotToggle.addEventListener("click", () => setChatbotOpen(chatbot.hidden));
chatbotClose.addEventListener("click", () => setChatbotOpen(false));
document.addEventListener("click", (event) => {
  const target = event.target;
  if (!chatbot.hidden && !chatbot.contains(target) && !chatbotToggle.contains(target) && !chatBackToTop.contains(target)) {
    setChatbotOpen(false, false);
  }
});
chatbot.addEventListener("keydown", (event) => {
  if (event.key === "Escape") setChatbotOpen(false);
});
chatMessages.addEventListener("click", (event) => {
  if (event.target.closest("a")) setChatbotOpen(false, false);
});
chatForm.addEventListener("submit", (event) => {
  event.preventDefault();
  if (chatBusy) return;
  sendChatMessage(chatInput.value);
  chatInput.value = "";
  chatInput.focus();
});
document.querySelector("#chatbot-topics").addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (button) sendChatMessage(button.dataset.question || button.textContent);
});
