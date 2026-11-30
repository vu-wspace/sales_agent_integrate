/* promotions-ux.js — cải thiện UX mục Khuyến mãi của Pocket.
 * Không sửa app.js: script này "nâng cấp" các thẻ .promotion-card sau khi app.js render.
 * Thêm vào index.html, SAU app.js:
 *   <link rel="stylesheet" href="/promotions-ux.css">
 *   <script src="/promotions-ux.js" defer></script>
 */
(() => {
  'use strict';

  const SOON_MS = 48 * 60 * 60 * 1000; // dưới 48 giờ => "Sắp hết hạn"
  const DATE_RE = /(\d{1,2}):(\d{2})\s+(\d{1,2})\s+thg\s+(\d{1,2}),?\s+(\d{4})/g;

  // Phạm vi ưu đãi -> nơi mua + bộ lọc thương hiệu (nếu có)
  const SCOPE_TARGETS = [
    { match: /phụ kiện/i, hash: '#phu-kien', label: 'Xem phụ kiện' },
    { match: /củ sạc|sạc/i, hash: '#cu-sac', label: 'Xem củ sạc' },
    { match: /samsung/i, hash: '#dien-thoai', brand: 'Samsung', label: 'Xem Samsung' },
    { match: /apple|iphone/i, hash: '#dien-thoai', brand: 'Apple', label: 'Xem iPhone' },
    { match: /.*/, hash: '#dien-thoai', label: 'Mua ngay' },
  ];

  const pad = (n) => String(n).padStart(2, '0');

  function parseDates(text) {
    const out = [];
    for (const m of text.matchAll(DATE_RE)) {
      const [, hh, mm, d, mo, y] = m.map(Number);
      out.push(new Date(y, mo - 1, d, hh, mm, 59));
    }
    return out;
  }

  function formatRange(start, end) {
    const sameYear = start.getFullYear() === end.getFullYear();
    const s = `${pad(start.getDate())}/${pad(start.getMonth() + 1)}` + (sameYear ? '' : `/${start.getFullYear()}`);
    const e = `${pad(end.getDate())}/${pad(end.getMonth() + 1)}/${end.getFullYear()}`;
    return `${s} – ${e}`;
  }

  function timeLeft(ms) {
    const h = Math.floor(ms / 3600000);
    if (h >= 1) return `Còn ${h} giờ`;
    return `Còn ${Math.max(1, Math.ceil(ms / 60000))} phút`;
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.cssText = 'position:fixed;opacity:0;pointer-events:none';
      document.body.appendChild(ta);
      ta.select();
      let ok = false;
      try { ok = document.execCommand('copy'); } catch { ok = false; }
      ta.remove();
      return ok;
    }
  }

  function announce(msg) {
    let live = document.getElementById('promo-live');
    if (!live) {
      live = document.createElement('div');
      live.id = 'promo-live';
      live.className = 'promo-sr-only';
      live.setAttribute('role', 'status');
      live.setAttribute('aria-live', 'polite');
      document.body.appendChild(live);
    }
    live.textContent = '';
    setTimeout(() => { live.textContent = msg; }, 30);
  }

  // Đi tới danh mục + bật bộ lọc thương hiệu sau khi danh sách tải xong.
  function goShop(target) {
    if (location.hash !== target.hash) location.hash = target.hash;
    const deadline = Date.now() + 4000;
    const tick = () => {
      const status = document.getElementById('catalog-status');
      const loading = status && /đang tải/i.test(status.textContent);
      if (loading && Date.now() < deadline) return setTimeout(tick, 120);
      if (target.brand) {
        const chip = [...document.querySelectorAll('[aria-label="Lọc theo thương hiệu"] button')]
          .find((b) => b.textContent.trim().toLowerCase() === target.brand.toLowerCase());
        if (chip && chip.getAttribute('aria-pressed') !== 'true') chip.click();
      }
      document.getElementById('catalog')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    };
    setTimeout(tick, 150);
  }

  function enhanceCard(card) {
    if (card.dataset.promoUx) return;
    card.dataset.promoUx = '1';

    const title = card.querySelector('h3')?.textContent.trim() || 'ưu đãi';
    const discount = card.querySelector('.discount');
    const codeEl = card.querySelector('code');
    const statusEl = card.querySelector('strong');
    const lines = [...card.querySelectorAll(':scope > p:not(.discount)')];

    let scopeText = '';
    let start = null;
    let end = null;

    lines.forEach((p) => {
      const t = p.textContent.trim();

      if (/^tự động áp dụng$/i.test(t)) {
        p.className = 'promo-auto';
        p.textContent = '⚡ Tự động áp dụng';
        p.title = 'Không cần nhập mã — giảm giá tự trừ khi đặt hàng';
        return;
      }
      if (/^phạm vi/i.test(t)) {
        scopeText = t.replace(/^phạm vi\s*·\s*/i, '');
        const nice = /toàn bộ đơn hàng/i.test(scopeText) ? 'mọi sản phẩm' : scopeText;
        p.textContent = `Áp dụng cho: ${nice}`;
        p.dataset.order = '1';
        return;
      }
      if (/^đơn tối thiểu/i.test(t)) {
        p.textContent = t.replace(/^đơn tối thiểu\s*·\s*/i, 'Đơn từ ');
        p.dataset.order = '2';
        return;
      }
      if (/^giảm tối đa/i.test(t) && discount) {
        const cap = t.replace(/^giảm tối đa\s*·\s*/i, '');
        const capEl = document.createElement('span');
        capEl.className = 'promo-cap';
        capEl.textContent = `tối đa ${cap}`;
        discount.append(' ', capEl);
        p.remove();
        return;
      }
      if (/lượt mỗi tài khoản/i.test(t)) { p.dataset.order = '3'; return; }
      if (/^giới hạn/i.test(t)) {
        p.textContent = t.replace(/^giới hạn\s*(\d[\d.]*)\s*lượt toàn chương trình/i, 'Chỉ $1 lượt cho cả chương trình');
        p.dataset.order = '4';
        return;
      }
      const dates = parseDates(t);
      if (dates.length === 2) {
        [start, end] = dates;
        p.classList.add('promo-dates');
        p.title = t;
        p.textContent = `🗓 ${formatRange(start, end)}`;
        p.dataset.order = '5';
      }
    });

    // Sắp xếp các dòng điều kiện theo thứ tự cố định, gom vào 1 danh sách
    const conds = [...card.querySelectorAll(':scope > p[data-order]')]
      .sort((a, b) => a.dataset.order - b.dataset.order);
    if (conds.length) {
      const box = document.createElement('div');
      box.className = 'promo-conds';
      (card.querySelector('.promo-auto') || codeEl || discount).after(box);
      conds.forEach((p) => box.appendChild(p));
    }

    const expired = statusEl ? /hết hạn/i.test(statusEl.textContent) : (end && end < Date.now());
    card.classList.toggle('is-expired', !!expired);
    if (end) card.dataset.end = String(end.getTime());

    // Mã: biến thành nút sao chép
    if (codeEl) {
      const code = codeEl.textContent.trim();
      if (expired) {
        codeEl.classList.add('promo-code-dead');
        codeEl.setAttribute('aria-label', `Mã ${code} đã hết hạn`);
      } else {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'promo-code';
        btn.setAttribute('aria-label', `Sao chép mã ${code}`);
        btn.innerHTML = '<code></code><span class="promo-copy">Sao chép</span>';
        btn.querySelector('code').textContent = code;
        btn.addEventListener('click', async () => {
          const ok = await copyText(code);
          const lbl = btn.querySelector('.promo-copy');
          btn.classList.toggle('is-copied', ok);
          lbl.textContent = ok ? 'Đã chép ✓' : 'Không chép được';
          announce(ok ? `Đã sao chép mã ${code}` : `Không sao chép được, hãy ghi lại mã ${code}`);
          clearTimeout(btn._t);
          btn._t = setTimeout(() => { lbl.textContent = 'Sao chép'; btn.classList.remove('is-copied'); }, 2000);
        });
        codeEl.replaceWith(btn);
      }
    }

    // Chân thẻ: trạng thái + nút mua
    const foot = document.createElement('div');
    foot.className = 'promo-foot';
    if (statusEl) {
      statusEl.classList.add('promo-status');
      foot.appendChild(statusEl);
    }
    if (!expired) {
      const target = SCOPE_TARGETS.find((x) => x.match.test(scopeText));
      const cta = document.createElement('a');
      cta.className = 'promo-cta';
      cta.href = target.hash;
      cta.textContent = `${target.label} →`;
      cta.setAttribute('aria-label', `${target.label} — ${title}`);
      cta.addEventListener('click', (e) => { e.preventDefault(); goShop(target); });
      foot.appendChild(cta);
    }
    card.appendChild(foot);
  }

  function refreshCountdowns(grid) {
    const now = Date.now();
    grid.querySelectorAll('.promotion-card:not(.is-expired)').forEach((card) => {
      const end = Number(card.dataset.end);
      if (!end) return;
      const left = end - now;
      const status = card.querySelector('.promo-status');
      if (left <= 0) {
        card.classList.add('is-expired');
        card.classList.remove('is-soon');
        if (status) status.textContent = 'Đã hết hạn';
        card.querySelector('.promo-cta')?.remove();
        const btn = card.querySelector('.promo-code');
        if (btn) {
          const code = btn.querySelector('code');
          code.classList.add('promo-code-dead');
          btn.replaceWith(code);
        }
      } else if (left < SOON_MS) {
        card.classList.add('is-soon');
        const txt = `Sắp hết hạn · ${timeLeft(left)}`;
        if (status && status.textContent !== txt) status.textContent = txt;
      }
    });
  }

  function sortCards(grid) {
    const cards = [...grid.querySelectorAll(':scope > .promotion-card')];
    const rank = (c) => (c.classList.contains('is-expired') ? 2 : c.classList.contains('is-soon') ? 0 : 1);
    const sorted = [...cards].sort((a, b) => rank(a) - rank(b)); // sort ổn định: giữ thứ tự gốc trong cùng nhóm
    if (sorted.some((c, i) => c !== cards[i])) sorted.forEach((c) => grid.appendChild(c));
  }

  function enhanceIntro() {
    const section = document.getElementById('promotions');
    if (!section || section.dataset.promoUx) return;
    const sub = section.querySelector('#promotions-title')?.nextElementSibling
      || [...section.querySelectorAll('p')].find((p) => /ưu đãi/i.test(p.textContent));
    if (!sub) return;
    section.dataset.promoUx = '1';
    sub.textContent = sub.textContent.replace(/ưu đãi mẫu/i, 'Ưu đãi đang có');
    const hint = document.createElement('p');
    hint.className = 'promo-hint';
    hint.textContent = 'Sao chép mã rồi dán vào ô “Mã khuyến mãi” ở bước đặt hàng (cần đăng nhập). Ưu đãi “Tự động áp dụng” không cần nhập mã.';
    sub.after(hint);
  }

  let busy = false;
  function run() {
    const grid = document.querySelector('#promotion-list .promotion-grid') || document.querySelector('.promotion-grid');
    if (!grid || busy) return;
    busy = true;
    try {
      enhanceIntro();
      grid.querySelectorAll(':scope > .promotion-card').forEach(enhanceCard);
      refreshCountdowns(grid);
      sortCards(grid);
    } finally {
      // nhả cờ sau khi MutationObserver đã xử lý các thay đổi do chính script tạo ra
      queueMicrotask(() => { busy = false; });
    }
  }

  function start() {
    const root = document.getElementById('promotion-list') || document.getElementById('promotions') || document.body;
    new MutationObserver(run).observe(root, { childList: true, subtree: true });
    run();
    setInterval(run, 60 * 1000); // cập nhật đếm ngược mỗi phút
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
