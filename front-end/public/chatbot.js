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
}

function sendChatMessage(text) {
  const message = text.trim();
  if (!message) return;
  addChatMessage(message, true);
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

function setChatbotOpen(open, restoreFocus = true) {
  chatbot.hidden = !open;
  chatbotToggle.hidden = open;

  chatbotToggle.setAttribute("aria-expanded", String(open));
  chatbotToggle.setAttribute(
    "aria-label",
    open ? "Đóng chatbot" : "Mở chatbot",
  );

  if (open) {
    chatMessages.scrollTop = chatMessages.scrollHeight;
    chatbotClose.focus();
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
  sendChatMessage(chatInput.value);
  chatInput.value = "";
  chatInput.focus();
});
document.querySelector("#chatbot-topics").addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (button) sendChatMessage(button.textContent);
});
