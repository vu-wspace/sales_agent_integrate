"""Order confirmation email, following front-end/public/order_confirmation.html."""
import logging
import os
import smtplib
from email.message import EmailMessage
from html import escape

log = logging.getLogger("uvicorn.error")
SHOP = "Pocket"


def vnd(amount):
    return f"{amount:,}".replace(",", ".") + " ₫"


def render_confirmation(order):
    e = lambda value: escape(str(value))  # noqa: E731
    rows = "".join(
        f"""
    <tr style="border-bottom:1px solid #eee">
      <td>{e(item["name"])}</td>
      <td align="center">{item["qty"]}</td>
      <td align="right">{vnd(item["unit_price"] * item["qty"])}</td>
    </tr>"""
        for item in order["items"]
    )
    discount = ""
    if order["discount"]:
        promo = f' ({e(order["promo"])})' if order.get("promo") else ""
        discount = f"""
    <tr><td colspan="2">Tạm tính</td><td align="right">{vnd(order["subtotal"])}</td></tr>
    <tr><td colspan="2">Giảm giá{promo}</td>
        <td align="right">-{vnd(order["discount"])}</td></tr>"""
    address = f'<b>Địa chỉ:</b> {e(order["address"])}<br>' if order.get("address") else ""
    subject = f'Xác nhận đơn hàng #{order["order_id"]}'
    return subject, f"""<!doctype html>
<html lang="vi">
<head><meta charset="utf-8"><title>{e(subject)}</title></head>
<body style="font-family:Arial,sans-serif;color:#1f1e1d;max-width:560px;margin:auto;padding:16px">
  <h2 style="color:#185fa5">{e(subject)}</h2>
  <p>Chào {e(order["name"])},</p>
  <p>Cảm ơn anh/chị đã đặt hàng tại {SHOP}. Thông tin đơn hàng:</p>

  <table width="100%" cellpadding="8" style="border-collapse:collapse;font-size:14px">
    <tr style="background:#f5f4ef">
      <th align="left">Sản phẩm</th><th align="center">SL</th><th align="right">Thành tiền</th>
    </tr>{rows}{discount}
    <tr style="font-weight:bold"><td colspan="2">Tổng cộng</td><td align="right">{vnd(order["total"])}</td></tr>
  </table>

  <p><b>Nhận hàng:</b> {e(order["fulfillment"])}<br>{address}<b>Thanh toán:</b> {e(order["payment"])}</p>
  <p>{e(order["note"])} Mọi thắc mắc, anh/chị vui lòng phản hồi email này.</p>
  <p style="color:#888;font-size:12px">Email này xác nhận thông tin đơn hàng, không phải hóa đơn giá trị gia tăng.</p>
</body>
</html>
"""


def send_confirmation(to, order):
    """Runs after the order is committed; a mail failure must never fail the order."""
    try:
        subject, html = render_confirmation(order)
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = os.getenv("SMTP_FROM", f"{SHOP} <no-reply@pocket.test>")
        message["To"] = to
        message.set_content(f"{subject}. Tổng cộng: {vnd(order['total'])}.")
        message.add_alternative(html, subtype="html")
        host = os.getenv("SMTP_HOST", "127.0.0.1")
        with smtplib.SMTP(host, int(os.getenv("SMTP_PORT", "1025")), timeout=10) as smtp:
            smtp.send_message(message)
    except Exception:
        log.exception("Order confirmation email failed for order %s", order.get("order_id"))
