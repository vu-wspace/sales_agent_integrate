# Pocket — Website bán điện thoại

Dự án có một frontend, một backend và một service PostgreSQL trong Docker Compose.

| Service | Vai trò |
| --- | --- |
| `front-end` | HTML, CSS và JavaScript thuần. Nginx phục vụ website và chuyển tiếp yêu cầu API. |
| `back-end` | Một ứng dụng FastAPI xử lý tài khoản, hồ sơ, danh mục, chính sách, giỏ hàng và đơn hàng COD mẫu. |
| `postgres` | PostgreSQL lưu dữ liệu của backend trong volume `postgres_data`. |

## Khởi động

Từ thư mục gốc, chạy:

```powershell
docker compose up --build --remove-orphans
```

- Cửa hàng — http://localhost:8080
- Swagger UI, gồm API giỏ hàng — http://localhost:8080/docs

Backend tự tạo các bảng và nạp khuyến mãi mẫu khi khởi động. Để mở database trong container, chạy `docker compose exec postgres psql -U pocket -d pocket` rồi dùng `\dt` để xem bảng.

### Chạy trực tiếp bằng Python

```powershell
docker compose up -d --wait postgres
Set-Location back-end
python -m pip install -r requirements.txt
$env:DATABASE_URL = 'postgresql://pocket:pocket-dev@127.0.0.1:5433/pocket'
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Mở http://localhost:8000 cho cửa hàng và http://localhost:8000/docs cho Swagger.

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
- Mục Chính sách đọc tài liệu Markdown từ `back-end/data/source/policies`. Nội dung là chính sách mẫu trong bộ dữ liệu.
- Backend nạp `back-end/data/source/promotions_sample.sql` vào PostgreSQL khi khởi động. Giao diện hiển thị thời gian và điều kiện theo dữ liệu nguồn. Khi đặt hàng, backend xác thực mã, phạm vi, giá trị đơn tối thiểu và số lượt sử dụng. Mỗi đơn áp dụng một ưu đãi. Nếu để trống mã, hệ thống chọn ưu đãi tự động đủ điều kiện có mức giảm cao nhất.
- Người mua có thể tìm theo tên, lọc theo hãng, chọn phiên bản và chỉnh số lượng trong giỏ.
- Sau khi đăng nhập thành công, website đưa người mua về trang chủ `/` và giữ giỏ hàng trong tab hiện tại. Trình duyệt lưu mã truy cập giỏ trong `sessionStorage`, còn backend lưu sản phẩm và số lượng trong PostgreSQL. Giỏ được làm trống sau khi đặt hàng thành công. Phiên đăng nhập có hạn một giờ.
- Thanh menu đầu trang hiển thị các liên kết điều hướng và ghim ở mép trên khi cuộn. Biểu tượng chatbot ở góc dưới bên phải mở hoặc đóng khung hội thoại. Chatbot trả lời theo từ khóa và gợi ý liên kết trong cửa hàng.
- Backend kiểm tra tồn kho và tính tổng theo giá trong dữ liệu nguồn. Đơn COD và lượt dùng ưu đãi được lưu vào PostgreSQL. Ngày hiệu lực của ưu đãi được giữ theo dữ liệu mẫu.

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
