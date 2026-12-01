# Đơn đặt hàng từ form trên khung chat. Lưu đơn, khách hàng, khuyến mãi do back-end làm (back-end/agent_orders.py,
# gọi qua API nội bộ); ở đây giữ tóm tắt đơn bằng template, chỉ dùng LLM cho 1-2 câu cảm ơn cuối.
import logging
from textwrap import dedent

from langchain_core.messages import HumanMessage, SystemMessage

from phone_sales import backend, llm, pii
from phone_sales.fallback import FallbackMiddleware
from phone_sales.textnorm import clean_answer, keep_name

log = logging.getLogger(__name__)

FULFILLMENT = {'delivery': 'Giao tận nơi', 'pickup': 'Nhận tại cửa hàng'}
PAYMENT = {'cod': 'Thanh toán khi nhận hàng', 'bank_transfer': 'Chuyển khoản', 'installment': 'Trả góp'}
CALLBACK_NOTE = 'Nhân viên cửa hàng sẽ gọi điện xác nhận đơn trước khi giao.'
CANCEL_MESSAGE = ('Dạ, em đã hủy yêu cầu đặt hàng của anh/chị rồi nha. Em cảm ơn anh/chị đã quan tâm đến sản phẩm '
                  'bên em. Anh/chị cần em tư vấn thêm máy khác, so sánh giá hay hỏi về bảo hành, trả góp thì cứ '
                  'nhắn em nha.')
THANKS_FALLBACK = 'Dạ, em cảm ơn anh/chị đã tin tưởng chọn bên em nha. Chúc anh/chị một ngày vui vẻ!'
THANKS_PROMPT = dedent("""
    Bạn là nhân viên bán hàng của cửa hàng điện thoại. Khách vừa đặt hàng xong, phần tóm tắt đơn đã gửi cho khách.
    Viết 1-2 câu tiếng Việt cảm ơn khách đã lựa chọn cửa hàng, xưng "em", gọi khách là "anh/chị" kèm tên.
    Giọng miền Nam lịch sự, thân thiện (có thể dùng "Dạ", "nha", "bên em"); không dùng chữ "ạ", không suồng sã.
    Không nhắc lại sản phẩm, giá, mã đơn; không nói về phí, thời gian giao, khuyến mãi hay bảo hành; không đặt câu hỏi.
""").strip()

class OrderError(Exception):
    """Lỗi khách cần biết (hết hàng, giỏ trống, mã khuyến mãi không dùng được...): api.py trả nguyên văn cho giao diện."""

def _cart(cart: list[dict]) -> list[dict]:
    # Chỉ gửi các trường back-end cần (giỏ trong state còn thêm thông tin cho model)
    return [{k: i.get(k) for k in ('variant_id', 'quantity', 'price', 'name', 'storage', 'color')} for i in cart]

def _call(method, path: str, *args):
    try:
        return method(path, *args)
    except backend.Conflict as e:
        raise OrderError(str(e)) from e

def quote(cart: list[dict], promo_code: str | None = None) -> dict:
    """Tạm tính, giảm giá, tổng tiền cho form đặt hàng: subtotal, discount, total, promo_label, promo_text.
    Mã không dùng được thì OrderError kèm lý do."""
    if not cart:
        raise OrderError('Giỏ hàng đang trống, anh/chị chọn sản phẩm trước khi đặt hàng giúp em nha.')
    return _call(backend.post, '/internal/agent-orders/quote', {'cart': _cart(cart), 'promo_code': promo_code})

def create_order(cart: list[dict], name: str, phone: str, address: str, fulfillment_type: str,
                 payment: str, thread_id: str | None = None, email: str | None = None,
                 promo_code: str | None = None) -> str:
    """Back-end lưu đơn trong 1 transaction (trừ tồn kho, ghi khách theo số điện thoại, mã hóa số điện thoại/email,
    ghi lượt dùng mã). Thiếu hàng, mã không dùng được thì OrderError, không ghi gì cả. Trả về mã đơn."""
    if not cart:
        raise OrderError('Giỏ hàng đang trống, anh/chị chọn sản phẩm trước khi đặt hàng giúp em nha.')
    return _call(backend.post, '/internal/agent-orders', {
        'cart': _cart(cart), 'name': name, 'phone': phone, 'address': address, 'fulfillment_type': fulfillment_type,
        'payment': payment, 'thread_id': thread_id, 'email': email, 'promo_code': promo_code})['order_id']

def get_order(order_id: str) -> dict:
    # Số điện thoại, email đã giải mã; summary/view tự che khi hiển thị
    return backend.get(f'/internal/agent-orders/{order_id}')

def customer_profile(customer_id: str) -> dict | None:
    """Khách quen cho phiên chat mới (api.py: POST /session): tên, số đơn, đơn gần nhất (mã, ngày, tên món).
    Không có số điện thoại, email, địa chỉ. Khách không tồn tại hoặc chưa có đơn thì None."""
    return backend.get(f'/internal/customers/{customer_id}/profile')

def welcome_back(profile: dict) -> str:
    """Lời chào khách quen (template, không gọi LLM): tên, máy/món đơn gần nhất."""
    items = profile['last_order']['items']
    bought = f" Lần trước anh/chị đã đặt {items[0]}{' và ' + str(len(items) - 1) + ' món khác' if len(items) > 1 else ''}." if items else ''
    return (f"Dạ, em chào anh/chị {profile['name']}, rất vui được gặp lại anh/chị nha.{bought} "
            'Hôm nay anh/chị cần em tư vấn thêm điện thoại, phụ kiện hay chính sách gì cứ nói em nha.')

def set_email_status(order_id: str, status: str) -> None:
    backend.put(f'/internal/agent-orders/{order_id}/email-status', {'status': status})

def _price(v: int) -> str:
    return f'{v:,}'.replace(',', '.') + 'đ'

def _item_name(i: dict) -> str:
    return ' '.join(filter(None, [i['name'], i.get('storage'), i.get('color')]))

def summary(order: dict) -> str:
    """Tóm tắt đơn dạng chữ (ghi vào lịch sử hội thoại), cùng bố cục thẻ xác nhận .receipt trên giao diện.
    Số điện thoại, email đã che: tóm tắt nằm trong lịch sử, lượt sau sẽ được gửi cho LLM."""
    items = [f"- {i['qty']} x {_item_name(i)}: {_price(i['unit_price'] * i['qty'])}" for i in order['items']]
    return '\n'.join([
        f"Đặt hàng thành công. Mã đơn: **#{order['order_id']}**",
        '',
        'Thông tin nhận hàng:',
        f"- Người nhận: {order['name']}",
        f"- Điện thoại: {pii.mask_phone(order['phone'])}",
        *([f"- Email: {pii.mask_email(order['email'])}"] if order.get('email') else []),
        f"- Địa chỉ: {order['address']}",
        f"- Nhận hàng: {FULFILLMENT.get(order['fulfillment_type'], order['fulfillment_type'])}",
        f"- Thanh toán: {PAYMENT.get(order['payment'], order['payment'])}",
        '',
        f"Sản phẩm ({len(order['items'])}):",
        *items,
        '',
        *_discount_lines(order),
        f"Tổng cộng: **{_price(order['total'])}**",
        CALLBACK_NOTE,
    ])

def _promo_label(order: dict) -> str | None:
    return order.get('promo_code') or order.get('promo_description')

def _discount_lines(order: dict) -> list[str]:
    # Đơn có giảm giá: tạm tính + dòng giảm; đơn cũ (trước khi có khuyến mãi) hay không giảm thì chỉ có tổng
    if not order.get('discount_amount'):
        return []
    return [f"Tạm tính: {_price(order['subtotal'])}",
            f"Giảm giá ({_promo_label(order)}): -{_price(order['discount_amount'])}"]

def view(order: dict) -> dict:
    """Dữ liệu đơn cho thẻ xác nhận trên giao diện (cùng nguồn database với summary), số điện thoại, email đã che."""
    return {
        'order_id': order['order_id'], 'name': order['name'], 'phone': pii.mask_phone(order['phone']),
        'email': pii.mask_email(order.get('email')),
        'address': order['address'],
        'fulfillment': FULFILLMENT.get(order['fulfillment_type'], order['fulfillment_type']),
        'payment': PAYMENT.get(order['payment'], order['payment']),
        'items': [{'name': i['name'], 'variant': ' · '.join(filter(None, [i['storage'], i['color']])),
                   'qty': i['qty'], 'unit_price': i['unit_price']} for i in order['items']],
        'subtotal': order.get('subtotal') or order['total'],
        'discount': order.get('discount_amount') or 0,
        'promo': _promo_label(order) if order.get('discount_amount') else None,
        'total': order['total'],
        'note': CALLBACK_NOTE,
    }

_chain = FallbackMiddleware(*(m for m in llm.FALLBACK_LLMS if m is not llm.open_llm))

def thank_you(name: str) -> str:
    # Chỉ đưa tên khách cho LLM: thông tin đơn đã có trong phần tóm tắt, không để LLM viết lại số liệu
    messages = [SystemMessage(THANKS_PROMPT), HumanMessage(f'Tên khách: {name}')]
    try:
        text = _chain.call(llm.open_llm, lambda m: m.invoke(messages)).text.strip()
    except Exception as e:
        log.warning('Không tạo được lời cảm ơn bằng LLM (%s), dùng câu mặc định', type(e).__name__)
        return THANKS_FALLBACK
    return keep_name(clean_answer(text), name) if text else THANKS_FALLBACK
