# Pocket — Website bán điện thoại

Website bán điện thoại kèm trợ lý bán hàng AI (LangGraph), chạy bằng Docker Compose.

```
Front-end :8080 ─► Gateway FastAPI :8000 ─► REST ─────────► Back-end :8001 ─► PostgreSQL
                                         └─► HTTP POST ────► Agent LangGraph :8002 (bộ nhớ hội thoại trong RAM)
                                         ◄── SSE (stream) ──┘
Agent ─► Back-end: API nội bộ /internal/* (header X-Internal-Token) cho tool: catalog, khuyến mãi, đơn hàng, chính sách
Back-end ─► Agent: RabbitMQ (exchange fanout "policies") khi một chính sách đổi
```

| Service | Vai trò |
| --- | --- |
| `front-end` | HTML, CSS và JavaScript thuần. Nginx phục vụ website, chuyển mọi yêu cầu API tới gateway và giới hạn chat 10 tin/phút mỗi IP. |
| `gateway` | FastAPI :8000, cổng duy nhất front-end gọi: `/api/*` và `/docs` tới back-end, `POST /chat/stream` tới agent và stream SSE về, `POST /chat/session` tới `/session` của agent (luôn gửi body rỗng). Không chuyển tiếp `/internal/*`, `/order` hay `/session`. |
| `back-end` | FastAPI :8001 xử lý tài khoản, danh mục, chính sách, giỏ hàng, đơn hàng, và API nội bộ cho agent. Service duy nhất kết nối PostgreSQL. |
| `agent` | Trợ lý bán hàng LangGraph :8002. Không có quyền vào database: mọi dữ liệu lấy qua API nội bộ của back-end. Chính sách được tìm trong Qdrant. |
| `postgres` | PostgreSQL trong volume `postgres_data`, chỉ nằm ở mạng `data` cùng back-end. |
| `rabbitmq` | Back-end báo agent khi chính sách đổi. Trang quản lý: http://127.0.0.1:15672 (guest/guest, chỉ dùng trên máy). |
| `qdrant` | Vector của chính sách (agent tự nạp lại từ back-end khi khởi động, nên xóa volume `qdrant_data` an toàn). |
| `mailpit` | Nhận email xác nhận đơn hàng khi chạy trên máy: http://127.0.0.1:8025. |

## Khởi động

1. Tạo file `.env` từ mẫu và điền giá trị (file này không đưa lên git):

   ```powershell
   Copy-Item .env.example .env
   ```

   - `INTERNAL_TOKEN` và `PII_KEY` bắt buộc; lệnh tạo nằm trong `.env.example`. Thiếu `INTERNAL_TOKEN` thì API nội bộ trả 503 và agent không đọc được sản phẩm. `PII_KEY` mã hóa số điện thoại, email của khách đặt qua chat; mất khóa là không đọc lại được dữ liệu đó.
   - Key LLM (9Router, OpenRouter, NVIDIA, Gemini, Groq) và `TAVILY_API_KEY`: agent đọc khi khởi động. Key sai hoặc trống thì chatbot tự chuyển sang trả lời theo từ khóa.

2. Từ thư mục gốc, chạy:

   ```powershell
   docker compose up --build --remove-orphans
   ```

- Cửa hàng — http://localhost:8080
- Swagger UI, gồm API giỏ hàng — http://localhost:8080/docs (không liệt kê API nội bộ)

Lần đầu khởi động, agent tải model embedding (~540 MB) nên mất vài phút mới sẵn sàng; trong lúc đó chatbot trả lời theo từ khóa. Backend tự tạo các bảng, nạp chính sách và khuyến mãi mẫu khi khởi động. Để mở database trong container, chạy `docker compose exec postgres psql -U pocket -d pocket` rồi dùng `\dt` để xem bảng.

### Chạy trực tiếp bằng Python

```powershell
docker compose up -d --wait postgres
Set-Location back-end
python -m pip install -r requirements.txt
$env:DATABASE_URL = 'postgresql://pocket:pocket-dev@127.0.0.1:5433/pocket'
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Mở http://localhost:8000 cho cửa hàng và http://localhost:8000/docs cho Swagger. Cách này chỉ chạy backend: không có gateway và agent, nên chatbot trả lời theo từ khóa.

### Deploy lên FastAPI Cloud

Deploy một app: backend kèm luôn trang web (backend phục vụ `front-end/public` ở `/`). FastAPI Cloud không có Postgres, nên dùng Postgres bên ngoài, ví dụ Neon. Gateway, RabbitMQ và nginx không đi theo. Agent là app thứ hai (xem mục Agent bên dưới); chưa deploy agent thì chatbot trả lời theo từ khóa.

- `pyproject.toml` ở thư mục gốc khai báo Python 3.14, các thư viện (giữ khớp với `back-end/requirements.txt`) và `entrypoint = "cloud_app:app"`. `cloud_app.py` thêm `back-end/` vào `sys.path` rồi nạp `main:app`. `uv.lock` khóa phiên bản thư viện, `.fastapicloudignore` bỏ agent, gateway, test và file Docker khỏi bản upload.
- Lần đầu, chạy ở **thư mục gốc repo**, không phải `back-end/`. Để trống Root Directory trong dashboard.

```powershell
pip install "fastapi[standard]"
fastapi login
fastapi deploy
```

- Lần deploy đầu tạo app và thư mục `.fastapicloud/` (đã gitignore). Bản đầu khởi động lỗi vì chưa có database. Đặt biến môi trường rồi deploy lại. Chuỗi Neon dùng bản pooled, có `sslmode=require`:

```powershell
fastapi cloud env set --secret DATABASE_URL "postgresql://user:password@host/db?sslmode=require"
fastapi cloud env set --secret PII_KEY "<khóa Fernet, lệnh tạo trong .env.example>"
fastapi cloud env set RATE_LIMIT 1
fastapi deploy
```

- Chưa có agent thì không cần `INTERNAL_TOKEN`; API nội bộ trả 503. Không có `RABBITMQ_URL` thì sửa chính sách vẫn lưu, chỉ trả `"published": false`. Email xác nhận gửi qua SMTP không mã hóa, không đăng nhập (`SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`), nên phần lớn nhà cung cấp email thật sẽ không nhận; đơn vẫn được tạo, lỗi chỉ ghi log.
- **Giới hạn tần suất:** FastAPI Cloud không có nginx, nên `RATE_LIMIT=1` bật cùng giới hạn đó ngay trong backend: đăng nhập và đăng ký 5 yêu cầu/phút, `/api/orders` 10 yêu cầu/phút mỗi IP, cho vượt thêm 5, quá thì trả 429. IP lấy từ mục cuối của `X-Forwarded-For` do proxy của nền tảng thêm vào. Bộ đếm nằm trong RAM của từng replica (gói Hobby tối đa 3), nên hạn mức thực tế có thể gấp tới 3 lần. Docker Compose không đặt biến này vì nginx đã giới hạn. Đừng bật nó ở nơi không có proxy ghi `X-Forwarded-For`: khi đó client tự đặt header để đổi IP.

#### Agent (app thứ hai)

Agent deploy thành một app riêng từ thư mục `agent/`. Back-end chuyển `/chat/stream` và `/chat/session` sang agent (`cloud_app.py` ở gốc repo, giống gateway khi chạy Docker Compose) và giới hạn 10 tin/phút mỗi IP khi `RATE_LIMIT=1`.

- `agent/cloud_app.py` mặc định `EMBEDDINGS=google`: embedding bằng API Gemini (`gemini-embedding-001`, 768 chiều) thay cho model bkai chạy trên máy, nên `agent/pyproject.toml` không cài torch, sentence-transformers, pyvi. Agent dùng khoảng 230 MB RAM, vừa gói Hobby. Chính sách nằm trong collection riêng `phone_policies_google`, ngưỡng lọc `search_policy` đo lại cho Gemini (`agent/config.py`). Docker Compose vẫn dùng bkai.
- Agent chỉ nhận request có `X-Internal-Token` đúng (trừ `/health`), tức chỉ từ back-end: gọi thẳng URL của agent trả 403.
- Không có RabbitMQ: agent đối chiếu chính sách với back-end mỗi lần khởi động. Sửa chính sách thì agent nhận khi khởi động lại.
- Không có 9Router (`ROUTER9_API_KEY` để trống): model chính là model dự phòng đầu tiên trong `agent/llm.py` (OpenRouter), rồi NVIDIA, Gemini, Groq. Đặt key của các hãng muốn dùng.

Cần thêm Qdrant bên ngoài, ví dụ cluster miễn phí của Qdrant Cloud (lấy URL và API key). Chạy trong `agent/`:

```powershell
cd agent
fastapi deploy
fastapi cloud env set --secret INTERNAL_TOKEN "<cùng giá trị với back-end>"
fastapi cloud env set BACKEND_URL "https://<app back-end>.fastapicloud.dev"
fastapi cloud env set QDRANT_URL "https://<cluster>.cloud.qdrant.io:6333"
fastapi cloud env set --secret QDRANT_API_KEY "<key Qdrant>"
fastapi cloud env set --secret GOOGLE_API_KEY "<key Gemini>"
fastapi cloud env set --secret OPENROUTER_API_KEY "<key>"
fastapi cloud env set --secret PII_KEY "<khóa Fernet>"
fastapi deploy
```

`NVIDIA_API_KEY`, `GROQ_API_KEY`, `TAVILY_API_KEY` đặt tương tự nếu có. Sau đó ở **thư mục gốc repo** (app back-end), đặt địa chỉ agent và cùng `INTERNAL_TOKEN` (back-end cũng dùng nó để mở API nội bộ cho agent), rồi deploy lại:

```powershell
cd ..
fastapi cloud env set AGENT_URL "https://<app agent>.fastapicloud.dev"
fastapi cloud env set --secret INTERNAL_TOKEN "<cùng giá trị>"
fastapi deploy
```

Giới hạn:
- Lịch sử hội thoại nằm trong RAM của agent: app ngủ khi không có khách (scale-to-zero) hoặc chạy nhiều replica thì khách có thể mất ngữ cảnh giữa chừng. Lần mở chat đầu sau khi app ngủ chậm vài giây.
- API nội bộ `/internal/*` của back-end giờ nằm trên Internet (chỉ có `INTERNAL_TOKEN` bảo vệ): dùng token dài, ngẫu nhiên.
- Đơn đặt trong chat vẫn đi qua giỏ hàng của website nên chịu các giới hạn đặt hàng ở trên.

### Kết nối Neon trên Vercel

Đặt **Root Directory** của project FastAPI là `back-end`. Kết nối Neon và đặt `DATABASE_URL` trong biến môi trường của project backend. Dùng chuỗi kết nối pooled do Neon cung cấp. Frontend gọi API của backend qua HTTPS. Các file danh mục, chính sách và khuyến mãi nằm trong `back-end/data/source/` để đi cùng mã backend.

### Chuyển dữ liệu từ SQLite

Từ `back-end/`, đặt `DATABASE_URL` trỏ tới database PostgreSQL đích. Dừng ghi vào SQLite rồi chạy lệnh dưới đây với bản sao của file cũ.

```powershell
python migrate_sqlite.py --auth data/auth.sqlite3
```

Nếu có file giỏ hàng, thêm `--cart data/cart.sqlite3`. Script đọc SQLite ở chế độ chỉ đọc và yêu cầu các bảng đích tương ứng còn trống. Hai volume Docker cũ vẫn có thể chứa bản SQLite riêng nếu trước đây chạy qua Compose.

## Dữ liệu và luồng mua hàng

- Danh mục nằm trong PostgreSQL, ở các bảng `products`, `variants` và `compatibility`. Backend nạp ba file JSON từ `back-end/data/source/output` khi bảng `products` trống. API lấy giá và tồn kho từ PostgreSQL. Điện thoại nằm trong `products` với `category = 'phone'`. Củ sạc được lọc theo `accessory_type=charger`. Hình trên giao diện là minh họa.
- Chính sách nằm trong bảng `policies`. Lần đầu khởi động, backend nạp các file Markdown trong `back-end/data/source/policies` (file mới được thêm, chính sách đã sửa qua API được giữ). Sửa chính sách bằng `PUT /internal/policies/{policy_id}` với body `{"markdown": "# Tiêu đề\n..."}` và header `X-Internal-Token`: backend lưu rồi báo agent qua RabbitMQ để nạp lại Qdrant. Nếu lúc đó RabbitMQ không chạy, API trả `"published": false` và agent tự đồng bộ khi kết nối lại RabbitMQ.
- Backend nạp `back-end/data/source/promotions_sample.sql` vào PostgreSQL khi khởi động. Giao diện hiển thị thời gian và điều kiện theo dữ liệu nguồn. Khi đặt hàng, backend xác thực mã, phạm vi, giá trị đơn tối thiểu và số lượt sử dụng. Mỗi đơn áp dụng một ưu đãi. Nếu để trống mã, hệ thống chọn ưu đãi tự động đủ điều kiện có mức giảm cao nhất.
- Người mua có thể tìm theo tên, lọc theo hãng, chọn phiên bản và chỉnh số lượng trong giỏ.
- Sau khi đăng nhập thành công, website đưa người mua về trang chủ `/` và giữ giỏ hàng trong tab hiện tại. Trình duyệt lưu mã truy cập giỏ trong `sessionStorage`, còn backend lưu sản phẩm và số lượng trong PostgreSQL. Giỏ được làm trống sau khi đặt hàng thành công. Phiên đăng nhập có hạn một giờ.
- Thanh menu đầu trang hiển thị các liên kết điều hướng và ghim ở mép trên khi cuộn. Biểu tượng chatbot ở góc dưới bên phải mở hoặc đóng khung hội thoại. Chatbot gửi tin nhắn tới agent và hiện câu trả lời dần theo stream SSE. Khi agent chưa sẵn sàng hoặc lỗi, chatbot trả lời theo từ khóa và gợi ý liên kết trong cửa hàng. Khi khách chốt đơn trong chat, chatbot chép giỏ của agent sang giỏ của website và 3 giây sau tự mở giỏ, kèm bong bóng nhắc điền thông tin nhận hàng (nút "Mở giỏ hàng để đặt" mở ngay). Đặt xong trong giỏ đó, chatbot báo agent (`POST /chat/order-placed` với mã đơn): agent đọc đơn từ back-end qua `GET /internal/shop-orders/{id}`, viết lời cảm ơn vào khung chat (khung chat tự mở khi đóng giỏ) và làm trống giỏ của agent. Tồn kho đã trừ ngay khi đặt, công cụ của agent luôn đọc tồn kho mới. Nút "Hủy đặt hàng" (trong khung chat và trên bong bóng nổi) gọi `POST /chat/order-cancel`: agent cảm ơn và mời tư vấn thêm. Đặt hoặc hủy xong thì hai nút bị khóa.
- Lần đầu mở khung chat, chatbot gọi `POST /chat/session` để lấy lời chào của agent và mở cuộc hội thoại; lỗi thì giữ lời chào sẵn có và thử lại ở lần mở sau. Gateway không chuyển `customer_token`, nên chưa có lời chào khách quen theo tên. Phía trên ô nhập là các gợi ý nhỏ, mỗi chính sách trong `/api/policies` một nút (nhãn gọn như "Bảo hành Apple", bấm thì gửi câu hỏi đầy đủ), cùng nút "Khuyến mãi".
- Nginx gửi `Cache-Control: no-cache` cho file tĩnh, nên trình duyệt luôn kiểm tra lại và nhận bản mới sau mỗi lần sửa front-end. Chat (`/chat/stream`, `/chat/session`) giới hạn 10 yêu cầu/phút mỗi IP.
- Backend kiểm tra tồn kho và tính tổng theo giá trong dữ liệu nguồn. Đơn COD và lượt dùng ưu đãi được lưu vào PostgreSQL. Ngày hiệu lực của ưu đãi được giữ theo dữ liệu mẫu.
- Website và agent dùng chung một số tồn kho (`variants.stock`): đặt hàng ở đâu cũng trừ có điều kiện trong cùng transaction, thiếu hàng thì trả 409 và không ghi gì. Mỗi phiên bản đặt tối đa 20 chiếc mỗi đơn ở cả hai nơi.
- Đặt hàng trên website không cần đăng nhập. Đơn của khách vãng lai gắn với số điện thoại (`account_id` rỗng), chỉ nhận số di động Việt Nam (`0…` hoặc `+84…`, lưu dạng `0…`). Giới hạn, hằng số trong `back-end/main.py` (thông báo trong `app.js` lặp lại các con số):
  - Khách vãng lai: tối đa 3 chiếc mỗi phiên bản và 10 sản phẩm mỗi đơn (`GUEST_MAX_PER_VARIANT`, `GUEST_MAX_PER_ORDER`).
  - Mọi khách: tối đa 20 sản phẩm trong 24 giờ theo cùng tài khoản hoặc cùng số điện thoại (`DAILY_MAX_UNITS`, lỗi `daily_quantity_limit`). Báo giá chỉ đếm theo tài khoản để không lộ lịch sử mua của một số điện thoại; đơn hàng đếm cả hai.
  - Ưu đãi giới hạn lượt mỗi khách đếm theo tài khoản hoặc số điện thoại, nên form gửi số điện thoại khi báo giá lại lúc đặt.
  - Nginx giới hạn mỗi IP: đặt hàng và báo giá (`/api/orders`) 10 yêu cầu/phút, đăng ký và đăng nhập 5 yêu cầu/phút (đăng xuất không giới hạn), vượt thì trả 429. Nginx đếm theo IP kết nối tới nó: đặt sau proxy hoặc CDN thì phải cấu hình `set_real_ip_from` cho proxy đó, nếu không mọi khách dùng chung một hạn mức.
  - Số điện thoại chưa được xác thực, nên số giả vẫn giữ được hàng (mỗi IP khoảng 100 sản phẩm/phút). Đơn đặt qua chat (`/internal/agent-orders`) chưa áp các giới hạn này; hiện chỉ gọi được từ mạng nội bộ.

## Kiểm thử

Test tích hợp của backend chạy trên một PostgreSQL tạm, không bao giờ dùng database của Compose:

```powershell
docker run -d --rm --name pocket-test-db -e POSTGRES_PASSWORD=test -p 127.0.0.1:55432:5432 postgres:17-alpine
Set-Location back-end
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt httpx
$env:TEST_DATABASE_URL = 'postgresql://postgres:test@127.0.0.1:55432/postgres'
.venv\Scripts\python.exe -m unittest -v
```

Dùng `127.0.0.1`, không dùng `localhost` (trên Windows `localhost` thử IPv6 trước và bị treo). Không đặt `TEST_DATABASE_URL` thì các test cần database được bỏ qua. Test gateway chạy trong `gateway/` bằng `python -m unittest -v` (cần `fastapi`, `httpx`); test tool của agent chạy trong image agent, lệnh ở đầu file `agent/test_tools.py`.

Test chatbot (`front-end/test/`) chỉ cần Node, không cài gói nào: `chatbot.js` chạy trong `node:vm` với DOM giả và `fetch` giả. Từ thư mục gốc:

```powershell
node --test front-end/test/
```

| Phương thức | Đường dẫn |
| --- | --- |
| GET | `/api/products` |
| GET | `/api/policies`, `/api/policies/{policy_id}` |
| GET | `/api/promotions` |
| POST | `/api/auth/register` |
| POST | `/api/auth/login` |
| POST | `/api/auth/logout` |
| GET | `/api/users/me` |
| GET | `/api/cart` |
| PUT | `/api/cart` |
| POST | `/api/orders` |
| POST | `/api/orders/quote` |

Trong Swagger, lấy `access_token` từ `POST /api/auth/login`, rồi bấm **Authorize** để gọi các endpoint cần xác thực.

Khi thử API giỏ hàng, dùng cùng một UUID v4 ngẫu nhiên cho header `X-Cart-Key` ở cả hai yêu cầu. `GET` trả số `revision` hiện tại và danh sách `items`. Gửi lại số đó cùng danh sách mới khi gọi `PUT`. Nếu nhận `409`, tải lại giỏ để lấy phiên bản mới nhất.
