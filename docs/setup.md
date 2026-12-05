# Hướng dẫn Cài đặt & Vận hành (Setup & Deployment)

Tài liệu này hướng dẫn chi tiết các phương pháp triển khai dự án **Cinema Booking System**, từ khởi chạy nhanh bằng script tự động đến thiết lập môi trường phát triển cục bộ (Local Development).

---

## 📋 Yêu cầu hệ sinh thái

Tùy vào phương thức khởi chạy bạn chọn, hãy đảm bảo máy tính đã cài đặt các công cụ tương ứng:

| Công cụ | Phiên bản khuyến nghị | Mục đích sử dụng |
| :--- | :--- | :--- |
| **Docker & Docker Compose** | Docker v24+ / Compose v2+ | Khởi chạy toàn bộ hệ thống bằng container (khuyến nghị) |
| **Python** | 3.12 trở lên | Phát triển backend cục bộ |
| **Node.js & npm** | Node 20.19+ trong dòng 20 hoặc 22.12+ | Điều kiện của Vite 7 khi chạy frontend cục bộ |
| **PostgreSQL** | 16 | Phiên bản trong Docker Compose và bộ thí nghiệm |

---

## ⚡ Cách 1: Khởi chạy 1-Click bằng Script (Khuyến nghị cho Linux/macOS)

Dự án cung cấp sẵn hai bash script tiện lợi để quản lý trọn bộ vòng đời container:

### 1. Khởi động toàn bộ hệ thống (`./start.sh`)

Tạo `.env` từ `.env.example` nếu chưa có. Điền `POSTGRES_PASSWORD` và `JWT_SECRET_KEY` bằng hai giá trị ngẫu nhiên riêng, chẳng hạn tạo từng giá trị bằng `openssl rand -hex 32`. Backend Docker yêu cầu khóa JWT dài ít nhất 32 byte.

Script [`start.sh`](../start.sh) dùng dự án Compose `cinema`, chạy Alembic migration và chờ API sẵn sàng. API và frontend lắng nghe trên loopback của máy chủ. PostgreSQL và Redis dùng mạng nội bộ của Compose. Compose mặc định kết nối tới `redis://redis:6379/0` và bật cache danh mục cùng giới hạn tần suất.

Nếu nâng cấp từ script cũ, chạy `./stop.sh` trước. Script mới tiếp tục dùng volume `cinema_postgres_data` và thư mục `static/uploads`. Đặt `POSTGRES_PASSWORD` khớp mật khẩu role hiện có trước khi khởi động. Biến này được PostgreSQL dùng khi khởi tạo volume mới. Muốn đổi mật khẩu trên volume cũ, dùng lệnh tương tác `\password postgres` trong `psql`, rồi cập nhật `.env` và khởi động lại.

Nếu `.env` được sao chép từ mẫu cũ, bỏ các dòng `REDIS_URL=redis://127.0.0.1:6379/0`, `CATALOG_CACHE_ENABLED=false` và `RATE_LIMIT_ENABLED=false` để dùng mặc định Compose. Bỏ `RATE_LIMIT_TRUST_PROXY_HEADERS` nếu từng đặt cờ này. Uvicorn quản lý nguồn proxy tin cậy qua `FORWARDED_ALLOW_IPS`.

```bash
chmod +x start.sh stop.sh
./start.sh
```

Nạp dữ liệu mẫu theo nhu cầu trên môi trường demo:

```bash
docker compose -p cinema exec api python scripts/seed.py
```

Seed bổ sung các phim, tài khoản và suất chiếu còn thiếu. Các suất mẫu được kiểm tra trùng lịch trước khi chèn.

Sau khi hoàn tất, bạn có thể truy cập:
- **Giao diện người dùng (Frontend):** <http://localhost:5173>
- **Tài liệu API tương tác (Swagger UI):** <http://localhost:5173/api/docs> hoặc <http://localhost:8000/docs>
- **Tài liệu API ReDoc:** <http://localhost:5173/api/redoc> hoặc <http://localhost:8000/redoc>

### 2. Dừng hệ thống (`./stop.sh`)

Để dừng toàn bộ các container đang chạy:

```bash
./stop.sh
```

---

## 🐳 Cách 2: Khởi chạy bằng Docker Compose

Dùng cùng cách cấu hình `.env` ở trên. Khi chạy Compose trực tiếp, tên dự án mặc định lấy theo thư mục nên có thể dùng volume khác với `./start.sh`.

```bash
# 1. Khởi chạy toàn bộ hệ thống (PostgreSQL, FastAPI backend, React Frontend)
docker compose up --build -d --wait

# 2. Kiểm tra log các dịch vụ
docker compose logs -f

# 3. Nạp dữ liệu mẫu nếu cần demo
docker compose exec api python scripts/seed.py
```

Khi muốn dừng:
```bash
docker compose down
```

---

## 💻 Cách 3: Thiết lập môi trường phát triển cục bộ (Local Development)

Phương pháp này phù hợp khi bạn cần debug code backend hoặc chỉnh sửa giao diện frontend trực tiếp với tính năng Hot Reload.

### Bước 1: Khởi động cơ sở dữ liệu PostgreSQL

Đặt `POSTGRES_PASSWORD` trong môi trường shell trước khi khởi tạo container. Nếu volume đã tồn tại, dùng mật khẩu hiện tại của role `postgres`.

```bash
docker run -d \
  --name cinema-postgres \
  -e POSTGRES_DB=cinema \
  -e POSTGRES_USER=postgres \
  -e POSTGRES_PASSWORD \
  -p 127.0.0.1:5432:5432 \
  -v cinema_postgres_data:/var/lib/postgresql/data \
  postgres:16-alpine
```

### Bước 2: Cài đặt và cấu hình Backend (FastAPI)

1. Tạo môi trường ảo Python và kích hoạt:
   - **Linux / macOS:**
     ```bash
     python3 -m venv .venv
     source .venv/bin/activate
     ```
   - **Windows (PowerShell):**
     ```powershell
     python -m venv .venv
     .\.venv\Scripts\Activate.ps1
     ```

2. Cài đặt các thư viện phụ thuộc:
   ```bash
   pip install -r requirements.txt
   ```

3. Cấu hình biến môi trường:
   Sao chép file mẫu `.env.example` thành `.env`:
   ```bash
   cp .env.example .env
   ```
   Kiểm tra các biến môi trường chính trong `.env`:
   ```env
   DATABASE_URL=postgresql+psycopg://postgres@localhost:5432/cinema
   POSTGRES_PASSWORD=<mật khẩu đã dùng khi khởi tạo PostgreSQL>
   JWT_SECRET_KEY=<khóa ngẫu nhiên riêng dài ít nhất 32 byte>
   JWT_ALGORITHM=HS256
   ACCESS_TOKEN_EXPIRE_MINUTES=60
   CORS_ALLOWED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
   ```

4. Đồng bộ hóa Schema cơ sở dữ liệu với Alembic:
   ```bash
   alembic upgrade head
   ```

5. Nạp dữ liệu mẫu nếu cần demo (phim, phòng chiếu, suất chiếu, ghế):
   ```bash
   python scripts/seed.py
   ```

6. Khởi chạy máy chủ Backend:
   ```bash
   uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
   ```
   Truy cập Swagger UI tại <http://localhost:8000/docs>.

### Bước 3: Cài đặt và chạy Frontend (React + Vite)

Mở một cửa sổ dòng lệnh (terminal) mới:

1. Di chuyển vào thư mục frontend:
   ```bash
   cd frontend
   ```

2. Tạo file cấu hình biến môi trường `.env`:
   ```bash
   cp .env.example .env
   ```
   Nội dung `.env`:
   ```env
   VITE_API_BASE_URL=http://localhost:8000
   ```

3. Cài đặt các node packages:
   ```bash
   npm ci
   ```

4. Chạy Frontend ở chế độ dev:
   ```bash
   npm run dev
   ```
   Ứng dụng sẽ khả dụng tại <http://localhost:5173>.

---

## Kiểm tra triển khai và cấu hình tuỳ chọn

Kiểm tra tiến trình API và PostgreSQL sau khi khởi động:

```bash
curl -i http://localhost:8000/health
curl -i http://localhost:8000/ready
```

`/health` trả `200` khi tiến trình API còn phản hồi. `/ready` kiểm tra PostgreSQL và trả `200` hoặc `503`. Compose gọi `/ready` trong healthcheck của API và chờ kết quả healthy trước khi khởi động frontend. [Healthcheck trong Compose](../docker-compose.yml) · [Mã endpoint](../app/main.py)

| Tuỳ chọn backend | Mặc định ứng dụng | Cách bật |
| --- | --- | --- |
| Cache-Aside | Tắt (`true` trong Compose) | Đặt `CATALOG_CACHE_ENABLED=true` và `REDIS_URL` trỏ đến Redis mà API truy cập được. |
| Cache Circuit Breaker | Bật (`true`) | Tự ngắt mạch khi Redis lỗi kết nối liên tiếp (`CACHE_CIRCUIT_BREAKER_FAILURE_THRESHOLD=5`, `CACHE_CIRCUIT_BREAKER_RECOVERY_SECONDS=15`). |
| Giới hạn tần suất | Tắt (bật trong Compose) | Đặt `RATE_LIMIT_ENABLED=true` và cấu hình `RATE_LIMIT_AUTH_REQUESTS`, `RATE_LIMIT_BOOKING_REQUESTS`, `RATE_LIMIT_READ_REQUESTS`. |
| Prometheus metrics | Tắt | Đặt `METRICS_ENABLED=true` rồi đọc `/metrics`. |
| Giới hạn yêu cầu đang xử lý | Tắt | Đặt `BOOKING_MAX_IN_FLIGHT_PER_WORKER` lớn hơn 0 để giới hạn `POST /bookings` trên mỗi worker. |

Khi chạy trực tiếp, đặt các tùy chọn trong môi trường hoặc `.env` của backend. Khi chạy Compose, các biến đã khai báo trong `docker-compose.yml` được lấy tự động từ `.env`. Các biến khác có thể được truyền vào container `api` bằng file override. Nginx dùng chung không gian mạng với API, ghi đè `X-Forwarded-For` bằng địa chỉ kết nối và chuyển tiếp qua loopback tin cậy của Uvicorn. Các cấu hình benchmark cùng cách chọn worker và pool được mô tả trong [đánh giá Pha 2](./phase2-evaluation.md#chính-sách-cache-và-cấu-hình-ứng-dụng).

## 🧪 Chạy Kiểm thử (Testing)

Dự án trang bị bộ test tự động sử dụng **pytest**:

```bash
# Kích hoạt virtualenv trước
source .venv/bin/activate

# Chạy toàn bộ test suite
pytest

# Chạy kèm báo cáo chi tiết
pytest -v -s
```

- **Unit tests (`tests/unit/`).** Kiểm thử use case với repository giả hoặc dữ liệu trong bộ nhớ.
- **Integration tests (`tests/integration/`).** Kiểm thử hợp đồng HTTP bằng FastAPI `TestClient` và SQLite in-memory.
- **Kiểm thử PostgreSQL và Redis.** Dùng dịch vụ riêng để kiểm chứng khóa giao dịch, worker đồng thời và cache theo [hướng dẫn Pha 2](./phase2-evaluation.md#kiểm-tra-triển-khai-trên-máy-phát-triển).
- **Frontend.** Chạy `npm test` và `npm run build` trong thư mục `frontend` để kiểm tra Vitest, TypeScript và bước build Vite.

---

## 🛠️ Xử lý sự cố thường gặp (Troubleshooting)

1. **Lỗi cổng bị chiếm dụng (Port Conflict):**
   - Lỗi: `address already in use 0.0.0.0:5432` hoặc `8000`, `5173`.
   - Khắc phục: Kiểm tra các tiến trình đang chiếm cổng bằng `lsof -i :<port>` (Linux/macOS) hoặc `netstat -ano | findstr :<port>` (Windows) và tắt chúng trước khi chạy.

2. **Lỗi CORS khi gọi API từ Frontend:**
   - Đảm bảo biến `CORS_ALLOWED_ORIGINS` trong `.env` backend có chứa origin của frontend (`http://localhost:5173`).

3. **Lỗi `alembic upgrade head` thất bại:**
   - Kiểm tra xem chuỗi kết nối `DATABASE_URL` trong `.env` đã trỏ đúng vào PostgreSQL container đang chạy chưa và cổng kết nối có chính xác không.

---

> Trở về trang chính: [README.md](../README.md) | Xem mục lục tài liệu: [docs/README.md](./README.md)
