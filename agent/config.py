import os
from pathlib import Path

# Đường dẫn dữ liệu (dự án cài dạng editable nên tính từ vị trí file này: src/phone_sales/config.py)
ROOT = Path(__file__).resolve().parents[2]
# Chính sách (đổi trả, giao hàng, trả góp, bảo hành) lấy từ back-end, nạp vào Qdrant; back-end báo chính sách đổi
# qua RabbitMQ (exchange fanout 'policies', xem policy_events.py)
RABBITMQ_URL = os.getenv('RABBITMQ_URL', 'amqp://guest:guest@localhost:5672/')
CHUNK_MAX_CHARS = 900                            # model bkai cắt ở 256 token, chunk dài hơn sẽ mất phần cuối khi embed

# Agent không kết nối PostgreSQL: sản phẩm, khuyến mãi, đơn hàng, khách hàng đều qua API nội bộ của back-end
# (back-end/internal_api.py), kèm header X-Internal-Token
BACKEND_URL = os.getenv('BACKEND_URL', 'http://localhost:8001')
INTERNAL_TOKEN = os.getenv('INTERNAL_TOKEN', '')

# Vector DB
QDRANT_URL = os.getenv('QDRANT_URL', 'http://localhost:6333')
QDRANT_API_KEY = os.getenv('QDRANT_API_KEY') or None   # Qdrant Cloud; Qdrant trong docker-compose không cần
COLLECTION = 'phone_policies'
EMBEDDING_MODEL = 'bkai-foundation-models/vietnamese-bi-encoder'
VECTOR_SIZE = 768

# Lọc kết quả search_policy (điểm cosine, đo trên 19 câu policy của bộ eval 28/10/2026): câu đúng chủ đề có
# top 1 >= 0.30, câu lạc đề (bitcoin, thơ, thời tiết) 0.10-0.21. Đoạn kém đoạn tốt nhất quá MARGIN thì bỏ để
# tránh lan man. k=3, margin=0.08: vẫn ra đúng file 19/19, trung bình 2.2 đoạn / 1.3 file mỗi câu
# (margin 0.15 thì 2.4 đoạn / 1.3 file; k=4 thì kéo thêm file không liên quan).
POLICY_TOP_K = 3
POLICY_MIN_SCORE = 0.25
POLICY_SCORE_MARGIN = 0.08

# Embedding: 'bkai' (model chạy trên máy, cần torch, ~1 GB RAM) hoặc 'google' (API Gemini, dùng GOOGLE_API_KEY;
# cho FastAPI Cloud gói 500 MiB, xem cloud_app.py). Hai model khác không gian vector nên mỗi loại một collection.
EMBEDDINGS = os.getenv('EMBEDDINGS', 'bkai').lower()
if EMBEDDINGS == 'google':
    COLLECTION = 'phone_policies_google'
    EMBEDDING_MODEL = 'models/gemini-embedding-001'
    # Điểm cosine của Gemini dồn cao hơn bkai (đo 01/12/2026, 10 câu đúng chủ đề + 5 câu lạc đề trên 66 chunk):
    # đúng chủ đề top 1 = 0.74-0.79 và đúng file 10/10, lạc đề 0.55-0.62; 3 đoạn đầu cách nhau 0.01-0.07
    POLICY_MIN_SCORE = 0.68
    POLICY_SCORE_MARGIN = 0.04

# Web app dùng agent nào: 'graph' (graph.py, có trạng thái hội thoại + giỏ hàng) hoặc 'agent' (agent.py)
AGENT_IMPL = os.getenv('AGENT_IMPL', 'graph').lower()

# Web app: collection rỗng thì tự nạp dữ liệu khi khởi động
AUTO_INGEST = os.getenv('AUTO_INGEST', 'true').lower() == 'true'

# Khóa mã hóa số điện thoại, email của khách trong database (Fernet, base64 32 byte). Tạo khóa:
#   uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# Mất khóa là không đọc lại được thông tin khách đã lưu
PII_KEY = os.getenv('PII_KEY', '')

# 9Router (model chính của graph, xem llm.py). Chạy trên máy: http://localhost:20128/v1
ROUTER9_BASE_URL = os.getenv('ROUTER9_BASE_URL', 'http://localhost:20128/v1')
ROUTER9_API_KEY = os.getenv('ROUTER9_API_KEY', '')
ROUTER9_MODEL = os.getenv('ROUTER9_MODEL', 'agy/gemini-3.8-flash-medium')

# Email xác nhận đơn hàng (mailer.py). Chạy trên máy dùng Mailpit trong docker-compose (SMTP localhost:1025, xem email
# tại http://localhost:8025, không gửi ra Internet). Chạy thật thì đổi sang Gmail (App Password), SES, SendGrid...
# SMTP_HOST để trống = tắt gửi email (đơn ghi email_status = 'skipped').
SMTP_HOST = os.getenv('SMTP_HOST', '')
SMTP_PORT = int(os.getenv('SMTP_PORT', '1025'))
SMTP_USER = os.getenv('SMTP_USER', '')
SMTP_PASSWORD = os.getenv('SMTP_PASSWORD', '')
SMTP_STARTTLS = os.getenv('SMTP_STARTTLS', 'false').lower() == 'true'
SMTP_SSL = os.getenv('SMTP_SSL', 'false').lower() == 'true'          # cổng 465
MAIL_FROM = os.getenv('MAIL_FROM', 'PhoneShop Demo <no-reply@phoneshop.example>')
