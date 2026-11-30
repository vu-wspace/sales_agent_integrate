# Thông tin cá nhân của khách (số điện thoại, email):
#   - che trước khi gửi LLM / LangSmith / lịch sử hội thoại (redact)
#   - che khi hiển thị trên thẻ xác nhận, tóm tắt đơn (mask_phone, mask_email)
#   - che trong log (RedactFilter)
#   - ký mã khách quen (customer_token); mã hóa khi lưu database do back-end làm (back-end/pii.py)
import hashlib
import hmac
import logging
import re

from phone_sales import config

PHONE_TOKEN = '[SỐ ĐIỆN THOẠI]'
EMAIL_TOKEN = '[EMAIL]'

EMAIL_RE = re.compile(r'(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}(?![\w-])')
# Ứng viên số điện thoại: +84/84/0 rồi 9-10 chữ số, có thể cách bằng dấu cách, chấm, gạch ("0912 345 678").
# Kiểm tra lại bằng _is_phone: giá tiền ("28.999.000đ"), mã đơn không bị che nhầm
PHONE_CANDIDATE_RE = re.compile(r'(?<![\w+.,])(?:\+?84|0)(?:[\s.\-]?\d){8,10}(?![\w.,]?\d)')
# 10 số (giống kiểm tra trên form: 0 + 9 số, kể cả đầu số lạ như 0123456789), số cố định 11 số (02x)
VN_PHONE_RE = re.compile(r'0(?:\d{9}|2\d{9})')


class PiiKeyError(RuntimeError):
    """Thiếu PII_KEY: không ký được mã khách quen."""


def normalize_phone(phone: str) -> str:
    # "+84 912.345.678" -> "0912345678"
    digits = re.sub(r'\D', '', phone)
    return '0' + digits[2:] if digits.startswith('84') and len(digits) in (11, 12) else digits


def _is_phone(text: str) -> bool:
    return bool(VN_PHONE_RE.fullmatch(normalize_phone(text)))


def redact(text: str) -> str:
    """Thay số điện thoại, email trong chữ bằng nhãn ([SỐ ĐIỆN THOẠI], [EMAIL])."""
    if not text:
        return text
    text = EMAIL_RE.sub(EMAIL_TOKEN, text)
    return PHONE_CANDIDATE_RE.sub(lambda m: PHONE_TOKEN if _is_phone(m.group(0)) else m.group(0), text)


def mask_phone(phone: str | None) -> str | None:
    # 0912345678 -> 0912 *** 678: đủ để khách nhận ra số của mình, không lộ cả số
    if not phone:
        return phone
    p = normalize_phone(phone)
    return f'{p[:4]} *** {p[-3:]}' if len(p) >= 9 else '***'


def mask_email(email: str | None) -> str | None:
    # nguyenvana@gmail.com -> ng***@gmail.com (không lộ độ dài tên)
    if not email or '@' not in email:
        return email
    user, domain = email.rsplit('@', 1)
    return f'{user[:2] if len(user) > 2 else user[:1]}***@{domain}'


# ---------------------------------------------------------------- khóa ký (mã hóa trong database: back-end/pii.py)

def _key() -> str:
    if not config.PII_KEY:
        raise PiiKeyError('Chưa đặt PII_KEY trong .env: không ký được mã khách quen')
    return config.PII_KEY


def _blind(value: str) -> str:
    # HMAC theo khóa sinh từ PII_KEY, cùng cách với blind index của back-end/pii.py
    mac_key = hashlib.sha256(b'phone-sales-blind-index:' + _key().encode()).digest()
    return hmac.new(mac_key, value.encode(), hashlib.sha256).hexdigest()


# ---------------------------------------------------------------- mã khách cho phiên chat mới

def customer_token(customer_id: str) -> str:
    """Mã khách kèm chữ ký HMAC, trình duyệt giữ để phiên chat sau nhận ra khách quen (api.py: POST /session).
    Có chữ ký nên không đoán/đổi được mã khách khác để xem tên, đơn cũ của họ."""
    return f"{customer_id}.{_blind('customer:' + customer_id)[:32]}"


def verify_customer_token(token: str | None) -> str | None:
    """Trả mã khách nếu chữ ký đúng, sai/thiếu thì None."""
    customer_id, _, sig = (token or '').rpartition('.')
    if not customer_id or not sig:
        return None
    return customer_id if hmac.compare_digest(sig, customer_token(customer_id).rpartition('.')[2]) else None


# ---------------------------------------------------------------- che trong log

class RedactFilter(logging.Filter):
    """Che số điện thoại, email trong mọi dòng log, kể cả traceback (lỗi psycopg có thể in tham số SQL)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.exc_info:
            record.exc_text = redact(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        # Che từng tham số, giữ nguyên dạng tuple/dict: formatter của uvicorn.access tách args theo vị trí
        # (địa chỉ, method, path, ...), gộp thành chuỗi sẽ làm hỏng log
        if isinstance(record.args, tuple):
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        elif isinstance(record.args, dict):
            record.args = {k: redact(v) if isinstance(v, str) else v for k, v in record.args.items()}
        return True


def install_log_filter() -> None:
    # Gắn vào handler (không phải logger): filter của logger không áp dụng cho log từ logger con truyền lên
    handlers = [h for name in ('', 'uvicorn', 'uvicorn.error', 'uvicorn.access')
                for h in logging.getLogger(name).handlers]
    if logging.lastResort:
        handlers.append(logging.lastResort)  # log của phone_sales.* khi root chưa có handler
    for h in handlers:
        if not any(isinstance(f, RedactFilter) for f in h.filters):
            h.addFilter(RedactFilter())
