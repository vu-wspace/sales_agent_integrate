const $ = (selector) => document.querySelector(selector);
const accountDialog = $("#account-dialog");
const cartDialog = $("#cart-dialog");
const credentials = $("#credentials");
const checkout = $("#checkout");
const money = new Intl.NumberFormat("vi-VN", { style: "currency", currency: "VND" });
const catalog = $("#products");

let token = sessionStorage.getItem("pocket-token");
let customer = null;
let registering = false;
let products = [];
let variants = new Map();
let brand = "";
let section = "dien-thoai";
let page = 1;
let catalogReady = false;
let quoteBusy = false;
let cartQuote = null;
let cartOrderConfirmed = false;
let noticeTimer;
let pendingOrder;
let ordering = false;
let cartKey = sessionStorage.getItem("pocket-cart-key");
let cart = new Map();
let cartRevision = 0;
let cartBusy = 0;
let cartQueue = Promise.resolve();

function notify(message) {
  $("#notice").textContent = message;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { $("#notice").textContent = ""; }, 4800);
}

async function api(path, method = "GET", body) {
  const headers = {};
  if (path === "/api/cart") {
    if (!cartKey) {
      cartKey = crypto.randomUUID();
      sessionStorage.setItem("pocket-cart-key", cartKey);
    }
    headers["X-Cart-Key"] = cartKey;
  } else if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  if (body) headers["Content-Type"] = "application/json";
  const response = await fetch(path, { method, headers, body: JSON.stringify(body) });
  if (!response.ok) {
    const error = new Error("Không thể xử lý yêu cầu. Vui lòng thử lại.");
    error.status = response.status;
    error.detail = (await response.json().catch(() => null))?.detail;
    throw error;
  }
  return response.status === 204 ? null : response.json();
}

function saveSession(nextToken, profile) {
  token = nextToken;
  customer = profile;
  if (token) sessionStorage.setItem("pocket-token", token);
  else sessionStorage.removeItem("pocket-token");
  $("#account").textContent = customer ? "Tài khoản" : "Đăng nhập";
}

function renderAccount() {
  const title = customer ? customer.display_name : registering ? "Tạo tài khoản" : "Đăng nhập";
  $("#account-title").textContent = title;
  credentials.hidden = Boolean(customer);
  $("#profile").hidden = !customer;
  $("#profile-handle").textContent = customer ? `@${customer.username}` : "";
  $("#name-field").hidden = !registering;
  credentials.elements.display_name.required = registering;
  credentials.elements.password.autocomplete = registering ? "new-password" : "current-password";
  setPasswordVisible(false);
  $("#auth-submit").textContent = registering ? "Tạo tài khoản" : "Đăng nhập";
  $("#switch-mode").textContent = registering ? "Quay lại đăng nhập" : "Tạo tài khoản";
  $("#auth-status").textContent = "";
}

function setPasswordVisible(visible) {
  credentials.elements.password.type = visible ? "text" : "password";
  const button = $("#toggle-password");
  button.textContent = visible ? "Ẩn" : "Hiện";
  button.setAttribute("aria-label", visible ? "Ẩn mật khẩu" : "Hiện mật khẩu");
}

function openAccount() {
  registering = false;
  renderAccount();
  accountDialog.showModal();
  if (!customer) credentials.elements.username.focus();
}

for (const dialog of [accountDialog, cartDialog]) {
  const closeButton = dialog.querySelector(".close");
  closeButton.addEventListener("click", () => dialog.close());
  let startedOnBackdrop = false;

  function isBackdrop(event) {
    if (event.target !== dialog) return false;
    const { left, right, top, bottom } = dialog.getBoundingClientRect();
    return event.clientX < left || event.clientX > right || event.clientY < top || event.clientY > bottom;
  }

  dialog.addEventListener("pointerdown", (event) => {
    startedOnBackdrop = event.button === 0 && isBackdrop(event);
  });
  dialog.addEventListener("click", (event) => {
    if (startedOnBackdrop && isBackdrop(event) && dialog.open && !closeButton.disabled) dialog.close();
    startedOnBackdrop = false;
  });
  dialog.addEventListener("close", () => { startedOnBackdrop = false; });
}
$("#account").addEventListener("click", openAccount);
$("#toggle-password").addEventListener("click", () => setPasswordVisible(credentials.elements.password.type === "password"));
$("#switch-mode").addEventListener("click", () => {
  registering = !registering;
  renderAccount();
  (registering ? credentials.elements.display_name : credentials.elements.username).focus();
});
credentials.addEventListener("submit", async (event) => {
  event.preventDefault();
  const submit = $("#auth-submit");
  const toggle = $("#switch-mode");
  submit.disabled = toggle.disabled = true;
  $("#auth-status").textContent = "";
  const { username, password, display_name } = Object.fromEntries(new FormData(credentials));
  try {
    if (registering) {
      await api("/api/auth/register", "POST", { username, password, display_name });
      registering = false;
      renderAccount();
      credentials.elements.password.value = "";
      credentials.elements.password.focus();
      $("#auth-status").textContent = "Đã tạo tài khoản. Bạn có thể đăng nhập.";
      return;
    }
    token = (await api("/api/auth/login", "POST", { username, password })).access_token;
    saveSession(token, await api("/api/users/me"));
    credentials.reset();
    accountDialog.close();
    history.replaceState(null, "", "/");
    renderRoute();
    window.scrollTo({ top: 0, behavior: "instant" });
    $("#hero-title").setAttribute("tabindex", "-1");
    $("#hero-title").focus({ preventScroll: true });
    notify(`Chào mừng ${customer.display_name}!`);
  } catch (error) {
    if (!customer) saveSession(null, null);
    const messages = {
      401: "Tên đăng nhập hoặc mật khẩu không đúng.", 409: "Tên đăng nhập đã tồn tại.",
      422: "Vui lòng kiểm tra thông tin đã nhập.", 429: "Bạn đã thử quá nhiều lần. Vui lòng chờ một phút rồi thử lại.",
    };
    $("#auth-status").textContent = messages[error.status] ?? "Không thể kết nối. Vui lòng thử lại.";
  } finally {
    submit.disabled = toggle.disabled = false;
  }
});

$("#logout").addEventListener("click", async () => {
  const button = $("#logout");
  button.disabled = true;
  try {
    await api("/api/auth/logout", "POST");
    saveSession(null, null);
    accountDialog.close();
    notify("Bạn đã đăng xuất.");
  } catch {
    $("#auth-status").textContent = "Đăng xuất chưa thành công. Vui lòng thử lại.";
  } finally {
    button.disabled = false;
  }
});

const sections = { "dien-thoai": "Điện thoại", "phu-kien": "Phụ kiện", "cu-sac": "Củ sạc" };
const pageSize = 12;

function sectionProducts() {
  return products.filter((product) => {
    if (section === "cu-sac") return product.accessory_type === "charger";
    return product.category === (section === "phu-kien" ? "accessory" : "phone");
  });
}

function renderFilters() {
  const list = $("#brand");
  const names = [...new Set(sectionProducts().map((product) => product.brand).filter(Boolean))];
  names.sort((a, b) => a.localeCompare(b, "vi"));
  if (!names.includes(brand)) brand = "";
  list.replaceChildren();
  list.hidden = names.length === 0;
  for (const name of ["", ...names]) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.value = name;
    button.textContent = name || "Tất cả thương hiệu";
    button.setAttribute("aria-pressed", String(name === brand));
    item.append(button);
    list.append(item);
  }
}

function variantLabel(variant) {
  return [variant.storage, variant.color].filter(Boolean).join(" · ") || variant.variant_id;
}

function configureVariantPicker(card, product, onChange, preferredVariant) {
  const select = card.querySelector(".product-variant select");
  const storageField = card.querySelector(".product-storage");
  const storageSelect = storageField.querySelector("select");
  const variants = product.variants;
  const splitStorage = product.category === "phone" && variants.some((variant) => variant.storage?.trim());
  const stockSuffix = (inStock) => inStock ? "" : " · Hết hàng";
  select.setAttribute("aria-label", `${splitStorage ? "Màu" : "Phiên bản"} ${product.name}`);
  select.addEventListener("change", onChange);
  card.querySelector(".product-options").hidden = !variants.length;
  if (!splitStorage) {
    select.append(...variants.map((variant) =>
      new Option(variantLabel(variant) + stockSuffix(variant.stock), variant.variant_id)));
    const available = preferredVariant ?? variants.find((variant) => variant.stock > 0);
    if (available) select.value = available.variant_id;
    return;
  }

  storageField.hidden = false;
  const storageValue = storageField.querySelector(".product-storage-value");
  const groups = new Map();
  for (const variant of variants) {
    const rawStorage = variant.storage?.trim() || "";
    const match = rawStorage.match(/^([0-9]+(?:\.[0-9]+)?\s*(?:GB|TB))(?:\s*-\s*(RAM\s+.+))?$/i);
    const storage = match ? match[1].replace(/\s+/g, "").toUpperCase() : rawStorage || "Phiên bản khác";
    const ram = match?.[2] || "";
    const key = ram ? `${storage} - ${ram}` : storage;
    if (!groups.has(key)) groups.set(key, { storage, ram, options: [] });
    groups.get(key).options.push(variant);
  }
  const storageLabel = [...groups.values()].some(({ ram }) => ram) ? "Dung lượng / RAM" : "Dung lượng";
  storageField.querySelector(".product-storage-label").textContent = storageLabel;
  storageSelect.setAttribute("aria-label", `${storageLabel} ${product.name}`);
  card.querySelector(".product-variant span").textContent = "Màu";
  const capacity = (label) => {
    const match = label.match(/^([0-9]+(?:\.[0-9]+)?)\s*(GB|TB)$/i);
    return match ? Number(match[1]) * (match[2].toUpperCase() === "TB" ? 1024 : 1) : Infinity;
  };
  const ordered = [...groups].sort(([a, first], [b, second]) =>
    capacity(first.storage) - capacity(second.storage) || a.localeCompare(b, "vi", { numeric: true }));
  const inStock = (options) => options.some((variant) => variant.stock > 0);
  storageSelect.append(...ordered.map(([key, group]) =>
    new Option(key + stockSuffix(inStock(group.options)), key)));
  const initialGroup = ordered.find(([, group]) => group.options.includes(preferredVariant))
    ?? ordered.find(([, group]) => inStock(group.options)) ?? ordered[0];
  storageSelect.value = initialGroup[0];

  function updateColors(preferred = null) {
    const previousColor = variants.find((variant) => variant.variant_id === select.value)?.color;
    const group = groups.get(storageSelect.value);
    storageSelect.title = storageSelect.value;
    storageValue.textContent = group.storage;
    const options = [...group.options].sort((a, b) => (a.color || "").localeCompare(b.color || "", "vi"));
    const chosen = preferred ?? options.find((variant) => variant.stock > 0 && variant.color === previousColor)
      ?? options.find((variant) => variant.stock > 0) ?? options[0];
    select.replaceChildren(...options.map((variant) =>
      new Option((variant.color || variant.variant_id) + stockSuffix(variant.stock), variant.variant_id)));
    select.value = chosen.variant_id;
  }
  updateColors(preferredVariant);
  storageSelect.addEventListener("change", () => {
    updateColors();
    onChange();
  });
}

function normalizeSearch(value) {
  return value.toLocaleLowerCase("vi").normalize("NFD").replace(/\p{M}/gu, "").replaceAll("đ", "d").trim();
}

function lowestAvailableVariant(product) {
  return product.variants.reduce((lowest, variant) =>
    variant.stock > 0 && (!lowest || variant.price < lowest.price) ? variant : lowest, null);
}

function renderProducts() {
  const search = normalizeSearch($("#search").value);
  const matches = sectionProducts().filter((product) =>
    (!brand || product.brand === brand) &&
    normalizeSearch(`${product.name} ${product.brand}`).includes(search)
  );
  const sort = $("#catalog-sort").value;
  const sortedVariants = new Map();
  if (sort) {
    const direction = sort === "price-desc" ? -1 : 1;
    for (const product of matches) sortedVariants.set(product, lowestAvailableVariant(product));
    matches.sort((a, b) => {
      const first = sortedVariants.get(a);
      const second = sortedVariants.get(b);
      if (!first) return second ? 1 : 0;
      if (!second) return -1;
      return (first.price - second.price) * direction;
    });
  }
  const pages = Math.max(1, Math.ceil(matches.length / pageSize));
  page = Math.min(page, pages);
  $("#pagination").hidden = pages === 1;
  $("#page-count").textContent = `Trang ${page} / ${pages}`;
  $("#prev-page").disabled = page === 1;
  $("#next-page").disabled = page === pages;
  $("#catalog-status").textContent = matches.length ? `${matches.length} sản phẩm` : "Không tìm thấy sản phẩm.";
  $("#clear-catalog-filters").hidden = Boolean(matches.length || (!brand && !search));
  catalog.replaceChildren();
  for (const product of matches.slice((page - 1) * pageSize, page * pageSize)) {
    const card = $("#product-template").content.cloneNode(true);
    const select = card.querySelector(".product-variant select");
    const price = card.querySelector(".product-price");
    const add = card.querySelector("button");
    card.querySelector(".brand").textContent = product.brand;
    card.querySelector("h3").textContent = product.name;
    if (product.category === "accessory") {
      const art = card.querySelector(".product-art");
      const charger = product.accessory_type === "charger";
      art.classList.add("accessory");
      const shape = document.createElement("span");
      shape.className = charger ? "accessory-shape charger" : "accessory-shape";
      shape.textContent = charger ? "↯" : "P";
      art.replaceChildren(shape);
    }
    add.setAttribute("aria-label", `Thêm ${product.name} vào giỏ`);
    let adding = false;
    function showVariant() {
      const variant = variants.get(select.value);
      price.textContent = variant ? money.format(variant.price) : "Chưa có giá";
      add.disabled = adding || !variant?.stock;
      add.textContent = adding ? "Đang thêm…" : variant?.stock ? "Thêm vào giỏ" : variant ? "Hết hàng" : "Chưa mở bán";
    }
    configureVariantPicker(card, product, showVariant, sortedVariants.get(product));
    add.addEventListener("click", async () => {
      const variant = variants.get(select.value);
      if (adding || !variant?.stock) return;
      adding = true;
      showVariant();
      try {
        await updateCart((next) => {
          const quantity = next.get(variant.variant_id) ?? 0;
          if (quantity >= Math.min(variant.stock, 20)) return "Đã đạt số lượng có thể đặt cho phiên bản này.";
          if (!quantity && next.size >= 50) return "Giỏ hàng chỉ chứa tối đa 50 phiên bản.";
          next.set(variant.variant_id, quantity + 1);
        }, `Đã thêm ${product.name} vào giỏ.`);
      } finally {
        adding = false;
        showVariant();
      }
    });
    showVariant();
    catalog.append(card);
  }
}

async function loadCatalog() {
  products = await api("/api/products?category=all");
  catalogReady = true;
  variants = new Map(products.flatMap((product) => product.variants.map(
    (variant) => [variant.variant_id, { ...variant, name: product.name }]
  )));
  renderFilters();
  renderProducts();
  if (cartDialog.open) renderCart();
}

async function loadCatalogWithFeedback() {
  const retry = $("#retry-catalog");
  retry.hidden = true;
  catalog.setAttribute("aria-busy", "true");
  $("#catalog-status").textContent = "Đang tải sản phẩm…";
  try {
    await loadCatalog();
  } catch {
    $("#catalog-status").textContent = "Không tải được danh mục.";
    retry.hidden = false;
  } finally {
    catalog.removeAttribute("aria-busy");
  }
}

function updateCartUI() {
  $("#cart-count").textContent = [...cart.values()].reduce((sum, quantity) => sum + quantity, 0);
  if (cartDialog.open) renderCart();
}

function applyCart(snapshot) {
  if (snapshot.revision !== cartRevision) {
    cartQuote = null;
    $("#quote").textContent = "";
  }
  cartRevision = snapshot.revision;
  cart = new Map(snapshot.items.map(({ variant_id, quantity }) => [variant_id, quantity]));
}

async function writeCart(next) {
  const items = [...next].map(([variant_id, quantity]) => ({ variant_id, quantity }));
  applyCart(await api("/api/cart", "PUT", { revision: cartRevision, items }));
}

async function refreshCart() {
  applyCart(await api("/api/cart"));
  const legacy = sessionStorage.getItem("pocket-cart");
  if (legacy === null) return;
  if (cartRevision === 0) {
    let saved = [];
    try { saved = JSON.parse(legacy); } catch { /* Ignore unreadable legacy data. */ }
    if (Array.isArray(saved)) {
      const migrated = new Map(saved.filter((entry) => Array.isArray(entry)
        && typeof entry[0] === "string" && entry[0].length > 0 && entry[0].length <= 100
        && Number.isInteger(entry[1]) && entry[1] >= 1 && entry[1] <= 20));
      if (migrated.size) await writeCart(new Map([...migrated].slice(0, 50)));
    }
  }
  sessionStorage.removeItem("pocket-cart");
}

function queueCart(operation) {
  cartBusy += 1;
  if (cartDialog.open) renderCart();
  cartQueue = cartQueue.then(operation).catch(() => {
    const message = "Không thể kết nối dịch vụ giỏ hàng. Vui lòng thử lại.";
    if (cartDialog.open) $("#cart-status").textContent = message;
    else notify(message);
  }).finally(() => {
    cartBusy -= 1;
    updateCartUI();
  });
  return cartQueue;
}

function updateCart(change, successMessage) {
  if (ordering) return;
  return queueCart(async () => {
    await refreshCart();
    const next = new Map(cart);
    const warning = change(next);
    if (warning) {
      notify(warning);
      return;
    }
    try {
      await writeCart(next);
    } catch (error) {
      if (error.status !== 409) throw error;
      await refreshCart();
      const message = "Giỏ hàng vừa thay đổi. Vui lòng thử lại thao tác.";
      if (cartDialog.open) $("#cart-status").textContent = message;
      else notify(message);
      return;
    }
    if (cartDialog.open) $("#cart-status").textContent = "";
    if (successMessage) notify(successMessage);
  });
}

function renderCart() {
  const list = $("#cart-items");
  list.replaceChildren();
  let total = 0;
  let hasStockIssue = false;
  for (const [id, quantity] of cart) {
    const variant = variants.get(id) ?? { variant_id: id, name: "Phiên bản chưa khả dụng", price: 0, stock: 0 };
    total += variant.price * quantity;
    const row = document.createElement("tr");
    row.className = "cart-row";
    row.dataset.variantId = id;

    const details = document.createElement("td");
    details.className = "cart-product";
    const name = document.createElement("strong");
    name.textContent = variant.name;
    const meta = document.createElement("p");
    meta.textContent = `${variantLabel(variant)} · ${money.format(variant.price)}`;
    details.append(name, meta);
    if (quantity > variant.stock) {
      hasStockIssue = true;
      const warning = document.createElement("small");
      warning.textContent = `Còn ${variant.stock} máy`;
      details.append(warning);
    }

    const controls = document.createElement("td");
    controls.className = "cart-controls";
    const stepper = document.createElement("div");
    stepper.className = "cart-stepper";
    const itemLabel = `${variant.name} ${variantLabel(variant)}`;
    stepper.setAttribute("role", "group");
    stepper.setAttribute("aria-label", `Số lượng ${itemLabel}`);
    const locked = ordering || quoteBusy || cartBusy > 0;
    const limit = Math.min(variant.stock, 20);
    const count = document.createElement("span");
    count.className = "cart-quantity";
    count.textContent = String(quantity).padStart(2, "0");

    function stepButton(action, symbol, delta, disabled) {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.step = String(delta);
      button.textContent = symbol;
      button.disabled = locked || disabled;
      button.setAttribute("aria-label", `${action} số lượng ${itemLabel}`);
      button.addEventListener("click", async () => {
        const hadFocus = document.activeElement === button;
        await updateCart((next) => {
          if (!next.has(id)) return "Sản phẩm này đã được xóa khỏi giỏ.";
          const amount = next.get(id) + delta;
          if (amount < 1 || (delta > 0 && amount > limit)) return "Đã đạt giới hạn số lượng.";
          next.set(id, amount);
        });
        if (hadFocus && cartDialog.open && (document.activeElement === document.body || document.activeElement === cartDialog)) {
          const updated = [...list.children].find((item) => item.dataset.variantId === id);
          const target = updated?.querySelector(`[data-step="${delta}"]:enabled`)
            ?? updated?.querySelector("button:enabled") ?? cartDialog.querySelector(".close");
          target.focus({ preventScroll: true });
        }
      });
      return button;
    }
    stepper.append(
      stepButton("Giảm", "−", -1, quantity <= 1),
      count,
      stepButton("Tăng", "+", 1, quantity >= limit),
    );
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "quiet";
    remove.textContent = "Xóa";
    remove.disabled = locked;
    remove.setAttribute("aria-label", `Xóa ${itemLabel}`);
    remove.addEventListener("click", () => {
      updateCart((next) => { next.delete(id); });
      cartDialog.querySelector(".close").focus();
    });
    controls.append(stepper);
    const lineTotal = document.createElement("td");
    lineTotal.className = "cart-line-total";
    lineTotal.textContent = money.format(variant.price * quantity);
    const actions = document.createElement("td");
    actions.className = "cart-actions";
    actions.append(remove);
    row.append(details, controls, lineTotal, actions);
    list.append(row);
  }
  const empty = list.childElementCount === 0;
  $("#cart-table").hidden = empty;
  $("#cart-empty").hidden = !empty || cartOrderConfirmed;
  $("#browse-from-cart").hidden = !empty || cartOrderConfirmed || Boolean(cartBusy);
  $("#cart-empty").textContent = cartOrderConfirmed ? "" : cartBusy ? "Đang tải giỏ hàng…" : "Giỏ hàng đang trống.";
  const discount = cartQuote?.subtotal === total ? cartQuote.discount : 0;
  $("#cart-subtotal-row").hidden = !discount;
  $("#cart-discount-row").hidden = !discount;
  $("#cart-subtotal").textContent = money.format(total);
  $("#cart-discount").textContent = discount ? `−${money.format(discount)}` : "";
  $("#cart-total-label").textContent = cartQuote?.subtotal === total ? "Tổng cộng" : "Tạm tính";
  $("#cart-total").textContent = money.format(total - discount);
  checkout.hidden = empty || hasStockIssue;  // guests can order too; signing in is optional
  checkout.querySelector('button[type="submit"]').disabled = ordering || quoteBusy || cartBusy > 0;
  $("#check-promo").disabled = ordering || quoteBusy || cartBusy > 0;
}

$("#open-cart").addEventListener("click", () => {
  cartQuote = null;
  cartOrderConfirmed = false;
  $("#order-confirmation").hidden = true;
  $("#cart-status").textContent = "";
  $("#quote").textContent = "";
  renderCart();
  cartDialog.showModal();
  cartDialog.scrollTop = 0;
  queueCart(refreshCart);
});
$("#continue-shopping").addEventListener("click", () => cartDialog.close());
$("#browse-from-cart").addEventListener("click", () => {
  cartDialog.close();
  if (location.hash === "#dien-thoai") renderRoute(true);
});

const promoErrors = {
  promo_unknown: "Mã khuyến mãi không tồn tại.",
  promo_expired: "Mã khuyến mãi đã hết hạn.",
  promo_upcoming: "Mã khuyến mãi chưa bắt đầu.",
  promo_ineligible: "Giỏ hàng chưa đáp ứng điều kiện áp dụng mã.",
  promo_limit: "Mã khuyến mãi đã hết lượt sử dụng.",
  price_changed: "Tổng tiền đã thay đổi. Hãy tính lại ưu đãi trước khi đặt.",
  // The limits repeat GUEST_MAX_PER_VARIANT, GUEST_MAX_PER_ORDER and DAILY_MAX_UNITS in back-end/main.py
  guest_quantity_limit: "Đặt không cần đăng nhập: tối đa 3 máy mỗi phiên bản và 10 sản phẩm mỗi đơn. Đăng nhập để đặt nhiều hơn.",
  daily_quantity_limit: "Mỗi khách đặt tối đa 20 sản phẩm trong 24 giờ. Vui lòng giảm số lượng hoặc liên hệ cửa hàng.",
};

function orderItems() {
  return [...cart].map(([variant_id, quantity]) => ({ variant_id, quantity }));
}

function showOrderConfirmation(order) {
  $("#confirmation-id").textContent = order.order_id.toUpperCase();
  $("#confirmation-total").textContent = money.format(order.total);
  $("#confirmation-discount-label").hidden = !order.discount;
  const discount = $("#confirmation-discount");
  discount.hidden = !order.discount;
  discount.textContent = order.discount ? `−${money.format(order.discount)}` : "";
  $("#order-confirmation").hidden = false;
  $("#order-confirmation-title").focus();
  // chatbot.js: hides its order hint, and tells the agent when the chat opened this cart
  document.dispatchEvent(new CustomEvent("pocket:order-placed", { detail: { order_id: order.order_id } }));
}

checkout.elements.promo_code.addEventListener("input", () => {
  if (cartQuote) {
    cartQuote = null;
    renderCart();
  }
  $("#quote").textContent = "";
});
checkout.elements.promo_code.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.isComposing) return;
  event.preventDefault();
  $("#check-promo").click();
});
$("#check-promo").addEventListener("click", async () => {
  if (!cart.size || cartBusy || ordering || quoteBusy) return;
  const output = $("#quote");
  quoteBusy = true;
  cartQuote = null;
  checkout.elements.promo_code.readOnly = true;
  renderCart();
  output.textContent = "Đang tính ưu đãi…";
  try {
    const quote = await api("/api/orders/quote", "POST", {
      items: orderItems(), promo_code: checkout.elements.promo_code.value,
    });
    cartQuote = quote;
    output.textContent = quote.discount ? "Đã áp dụng ưu đãi." : "Giỏ hàng chưa có ưu đãi.";
  } catch (error) {
    output.textContent = promoErrors[error.detail] ?? "Chưa tính được ưu đãi. Vui lòng thử lại.";
  } finally {
    quoteBusy = false;
    checkout.elements.promo_code.readOnly = false;
    renderCart();
  }
});

checkout.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (ordering || quoteBusy || cartBusy || !cart.size) return;
  const submit = checkout.querySelector('button[type="submit"]');
  const status = $("#cart-status");
  const details = Object.fromEntries(new FormData(checkout));
  details.email = (details.email || "").trim() || null;
  const items = orderItems();
  const signature = JSON.stringify([customer?.id ?? null, details, items]);
  if (pendingOrder?.signature !== signature) {
    // The total is quoted again below with the phone: per-customer promotion limits count by phone, so a quote
    // without it (the "Tính ưu đãi" button) can price differently from the order
    pendingOrder = { signature, id: crypto.randomUUID(), total: undefined };
  }
  ordering = true;
  checkout.elements.promo_code.readOnly = true;
  submit.disabled = true;
  cartDialog.querySelector(".close").disabled = true;
  status.textContent = "Đang đặt hàng…";
  renderCart();
  let confirmed = false;
  try {
    if (pendingOrder.total === undefined) {
      const quote = await api("/api/orders/quote", "POST", {
        items, promo_code: details.promo_code, phone: details.phone,
      });
      if (cartQuote && quote.total !== cartQuote.total) {
        // Never order at a price the customer has not seen: show the new total and let them submit again
        cartQuote = quote;
        $("#quote").textContent = quote.discount ? "Đã áp dụng ưu đãi." : "Giỏ hàng chưa có ưu đãi.";
        status.textContent = "Ưu đãi đã được tính lại theo số điện thoại. Kiểm tra tổng tiền rồi bấm Đặt hàng.";
        return;
      }
      pendingOrder.total = quote.total;
    }
    const order = await api("/api/orders", "POST", {
      ...details, items, order_id: pendingOrder.id, expected_total: pendingOrder.total,
    });
    confirmed = true;
    cartOrderConfirmed = true;
    pendingOrder = null;
    try {
      await writeCart(new Map());
    } catch {
      // The order already exists. Keep the current tab from submitting the same cart again.
      cartKey = null;
      sessionStorage.removeItem("pocket-cart-key");
      applyCart({ revision: 0, items: [] });
    }
    updateCartUI();
    checkout.reset();
    $("#quote").textContent = "";
    status.textContent = "";
    showOrderConfirmation(order);
  } catch (error) {
    if (error.status === 401) {
      // Expired sign-in: drop it. Ordering again goes through as a guest, or the customer can sign in first.
      saveSession(null, null);
      status.textContent = "Phiên đăng nhập đã hết hạn. Bấm Đặt hàng để đặt không cần đăng nhập, hoặc đăng nhập lại.";
    } else if (error.status === 429) {
      status.textContent = "Bạn đang đặt hàng hơi nhanh. Vui lòng chờ một phút rồi thử lại.";
    } else if (promoErrors[error.detail]) {
      status.textContent = promoErrors[error.detail];
    } else if (error.status === 409) {
      status.textContent = "Số lượng không còn đủ hoặc mã đơn đã được dùng. Vui lòng kiểm tra lại giỏ.";
    } else if (error.status === 422) {
      status.textContent = "Vui lòng kiểm tra thông tin giao hàng.";
    } else {
      status.textContent = "Chưa xác nhận được đơn. Bấm đặt hàng để thử lại.";
    }
    if (error.status === 409) {
      pendingOrder = null;
      cartQuote = null;
      $("#quote").textContent = "";
      await loadCatalog().catch(() => {});
    }
  } finally {
    ordering = false;
    checkout.elements.promo_code.readOnly = false;
    submit.disabled = false;
    cartDialog.querySelector(".close").disabled = false;
    renderCart();
  }
  if (confirmed) await loadCatalog().catch(() => {});
});

cartDialog.addEventListener("cancel", (event) => {
  if (ordering) event.preventDefault();
});
$("#search").addEventListener("input", () => {
  page = 1;
  if (products.length) renderProducts();
});
$("#catalog-sort").addEventListener("change", () => {
  page = 1;
  if (catalogReady) renderProducts();
});
$("#retry-catalog").addEventListener("click", loadCatalogWithFeedback);
$("#clear-catalog-filters").addEventListener("click", () => {
  $("#search").value = "";
  $("#catalog-sort").value = "";
  brand = "";
  page = 1;
  renderFilters();
  renderProducts();
  $("#search").focus();
});
$("#brand").addEventListener("click", (event) => {
  const selected = event.target.closest("button");
  if (!selected || brand === selected.value) return;
  brand = selected.value;
  page = 1;
  for (const button of event.currentTarget.querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button === selected));
  }
  renderProducts();
});
for (const [id, direction] of [["#prev-page", -1], ["#next-page", 1]]) {
  $(id).addEventListener("click", () => {
    page += direction;
    renderProducts();
    $("#catalog").scrollIntoView({ block: "start" });
  });
}
function element(tag, value, className) {
  const node = document.createElement(tag);
  if (value !== undefined) node.textContent = value;
  if (className) node.className = className;
  return node;
}

function policyInline(node, text) {
  const tokens = /\*\*([^*]+)\*\*|\[([^\]]+)\]\(([^)]+)\)/g;
  let end = 0;
  for (const match of text.matchAll(tokens)) {
    node.append(text.slice(end, match.index));
    if (match[1]) {
      node.append(element("strong", match[1]));
    } else {
      const link = element("a", match[2]);
      if (/^[a-z0-9-]+\.md$/.test(match[3])) {
        link.href = "#chinh-sach/" + match[3].slice(0, -3);
        node.append(link);
      } else if (/^https?:\/\//i.test(match[3])) {
        link.href = match[3];
        node.append(link);
      } else {
        node.append(match[2]);
      }
    }
    end = match.index + match[0].length;
  }
  node.append(text.slice(end));
}

function renderMarkdown(output, markdown) {
  output.replaceChildren();
  let block = null;
  let kind = "";
  for (const raw of markdown.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) {
      kind = "";
      continue;
    }
    const heading = line.match(/^(#{1,6}) (.+)$/);
    const item = line.match(/^(?:([-*])|([0-9]+)\.) (.+)$/);
    if (heading) {
      const title = element("h" + Math.min(6, heading[1].length + 2));
      policyInline(title, heading[2]);
      output.append(title);
      kind = "";
    } else if (line.startsWith("|") && line.endsWith("|")) {
      const cells = line.slice(1, -1).split("|").map((cell) => cell.trim());
      if (cells.every((cell) => /^:?-{3,}:?$/.test(cell))) continue;
      const header = kind !== "table";
      if (header) {
        const wrapper = element("div", undefined, "policy-table");
        block = element("table");
        wrapper.append(block);
        output.append(wrapper);
        kind = "table";
      }
      const row = block.insertRow();
      for (const value of cells) {
        const cell = element(header ? "th" : "td");
        if (header) cell.scope = "col";
        policyInline(cell, value);
        row.append(cell);
      }
    } else if (item) {
      const type = item[1] ? "ul" : "ol";
      if (kind !== type) {
        block = element(type);
        if (item[2]) block.start = Number(item[2]);
        output.append(block);
        kind = type;
      }
      const li = element("li");
      policyInline(li, item[3]);
      block.append(li);
    } else {
      const paragraph = element(line.startsWith(">") ? "blockquote" : "p");
      policyInline(paragraph, line.replace(/^>\s*/, ""));
      output.append(paragraph);
      kind = "";
    }
  }
}

let policyList;
let policyRequest = 0;
async function showPolicy(id) {
  const target = $("#policy-content");
  const currentRequest = ++policyRequest;
  target.textContent = "Đang tải chính sách…";
  try {
    policyList ??= await api("/api/policies");
    const selected = id || policyList[0]?.id;
    if (currentRequest !== policyRequest) return;
    const menu = $("#policy-list");
    menu.replaceChildren();
    for (const policy of policyList) {
      const link = element("a", policy.title);
      link.href = "#chinh-sach/" + policy.id;
      if (policy.id === selected) link.setAttribute("aria-current", "page");
      menu.append(link);
    }
    if (!policyList.some((policy) => policy.id === selected)) {
      target.textContent = "Không tìm thấy chính sách.";
      return;
    }
    const policy = await api("/api/policies/" + encodeURIComponent(selected));
    if (currentRequest === policyRequest) renderMarkdown(target, policy.markdown);
  } catch {
    if (currentRequest === policyRequest) target.textContent = "Không tải được chính sách.";
  }
}

async function showPromotions() {
  const target = $("#promotion-list");
  target.textContent = "Đang tải khuyến mãi…";
  try {
    const offers = await api("/api/promotions");
    const dates = new Intl.DateTimeFormat("vi-VN", { dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Ho_Chi_Minh" });
    const status = { active: "Đang áp dụng", expired: "Đã hết hạn", upcoming: "Sắp diễn ra" };
    const scopes = { all: "Toàn bộ đơn hàng", category: "Phụ kiện", brand: null, product: null };
    target.replaceChildren();
    for (const offer of offers) {
      const card = element("article", undefined, "promotion-card");
      if (offer.status === "expired" || offer.status === "upcoming") card.classList.add(`is-${offer.status}`);
      const value = offer.discount_type === "percent" ? offer.value + "%" : money.format(offer.value);
      card.append(element("h3", offer.description), element("p", "Giảm " + value, "discount"));
      card.append(element(offer.code ? "code" : "p", offer.code || "Tự động áp dụng"));
      card.append(element("p", "Phạm vi · " + (scopes[offer.scope] || offer.scope_value)));
      if (offer.min_order) card.append(element("p", "Đơn tối thiểu · " + money.format(offer.min_order)));
      if (offer.max_discount) card.append(element("p", "Giảm tối đa · " + money.format(offer.max_discount)));
      if (offer.per_customer_limit) card.append(element("p", offer.per_customer_limit + " lượt mỗi khách"));
      if (offer.usage_limit) card.append(element("p", "Giới hạn " + offer.usage_limit + " lượt toàn chương trình"));
      const date = (value) => dates.format(new Date(value));
      card.append(element("p", date(offer.starts_at) + " – " + date(offer.ends_at)));
      card.append(element("strong", status[offer.status]));
      target.append(card);
    }
    if (!offers.length) target.textContent = "Chưa có khuyến mãi.";
  } catch {
    target.textContent = "Không tải được khuyến mãi.";
  }
}

function renderRoute(scroll = false) {
  const [hash, policyId] = location.hash.slice(1).split("/");
  const policy = hash === "chinh-sach";
  const promotion = hash === "khuyen-mai";
  const browse = Object.hasOwn(sections, hash) ? hash : "dien-thoai";
  $("#hero").hidden = Boolean(hash && hash !== "dien-thoai");
  $("#catalog").hidden = policy || promotion;
  $("#policies").hidden = !policy;
  $("#promotions").hidden = !promotion;
  for (const link of document.querySelectorAll(".store-nav a")) {
    const active = hash ? "#" + (policy || promotion ? hash : browse) : "";
    if (link.hash === active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (policy) showPolicy(policyId);
  else if (promotion) showPromotions();
  else {
    if (section !== browse) {
      section = browse;
      brand = "";
      page = 1;
      $("#search").value = "";
    }
    $("#catalog-title").textContent = sections[section];
    if (catalogReady) {
      renderFilters();
      renderProducts();
    }
  }
  if (scroll && hash) {
    $(policy ? "#policies" : promotion ? "#promotions" : "#catalog").scrollIntoView({ block: "start" });
  }
}

const backToTop = $("#back-to-top");
function updateBackToTop() {
  backToTop.hidden = window.scrollY < 360;
}
window.addEventListener("scroll", updateBackToTop, { passive: true });
backToTop.addEventListener("click", () => {
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  window.scrollTo({ top: 0, behavior: reduceMotion ? "instant" : "smooth" });
});
updateBackToTop();

window.addEventListener("hashchange", () => renderRoute(true));
$(".skip-link").addEventListener("click", (event) => {
  event.preventDefault();
  $("#main-content").focus();
});
renderRoute(Boolean(location.hash));
if (cartKey || sessionStorage.getItem("pocket-cart")) queueCart(refreshCart);
loadCatalogWithFeedback();
if (token) {
  const storedToken = token;
  api("/api/users/me").then((profile) => {
    if (token === storedToken) saveSession(storedToken, profile);
  }).catch((error) => {
    if (error.status === 401 && token === storedToken) saveSession(null, null);
  }).finally(() => {
    if (cartDialog.open) renderCart();
  });
}

// Hamburger menu cho Pocket
(() => {
  const header = document.querySelector('.site-header');
  const toggle = document.querySelector('.menu-toggle');
  const menu = document.getElementById('main-menu');
  if (!header || !toggle || !menu) return;

  const isOpen = () => header.classList.contains('menu-open');

  function setMenu(open) {
    header.classList.toggle('menu-open', open);
    toggle.setAttribute('aria-expanded', String(open));
    toggle.setAttribute('aria-label', open ? 'Đóng menu' : 'Mở menu');
  }

  toggle.addEventListener('click', () => setMenu(!isOpen()));

  // Bấm một danh mục thì đóng menu
  menu.querySelectorAll('a').forEach((a) => a.addEventListener('click', () => setMenu(false)));

  // Nút "Đăng nhập" trong menu dùng lại chức năng của nút #account gốc
  const login = menu.querySelector('.nav-login button');
  const account = document.getElementById('account');
  if (login && account) {
    login.addEventListener('click', () => {
      setMenu(false);
      account.click();
    });
    // Đồng bộ chữ khi app.js đổi nút #account (ví dụ hiện tên sau khi đăng nhập)
    const sync = () => { login.textContent = account.textContent.trim() || 'Đăng nhập'; };
    sync();
    new MutationObserver(sync).observe(account, { childList: true, characterData: true, subtree: true });
  }

  // Esc để đóng
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && isOpen()) {
      setMenu(false);
      toggle.focus();
    }
  });

  // Phóng to lại màn hình desktop thì tự reset
  window.matchMedia('(min-width: 681px)').addEventListener('change', (e) => {
    if (e.matches) setMenu(false);
  });
})();
