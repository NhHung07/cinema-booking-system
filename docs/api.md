# Đặc tả REST API (API Reference)

Tài liệu này mô tả hợp đồng REST giữa trình duyệt và **Cinema Booking System API**. Sơ đồ triển khai, các pattern và ranh giới giao dịch nằm trong [tài liệu kiến trúc](./architecture.md).

---

## 🔐 Cơ chế xác thực (Authentication)

- Client gửi access token **JWT** theo cơ chế **HTTP Bearer**. JWT được ký bằng `HS256` theo cấu hình mặc định.
- Cơ sở dữ liệu lưu bản băm mật khẩu bằng **Argon2**.
- Đối với các protected routes, client cần đính kèm header:
  ```http
  Authorization: Bearer <access_token>
  ```
- Nếu token bị thiếu hoặc không hợp lệ, API trả về `401 Unauthorized` kèm header `WWW-Authenticate: Bearer`.

---

## 🚦 Quy ước phản hồi lỗi (Error Format)

Lỗi nghiệp vụ thường có `detail` dạng chuỗi. Một số lỗi thêm `code` để client chọn cách xử lý. Ví dụ khi đã có người giữ ghế:

```json
{
  "detail": "Một hoặc nhiều ghế đã được giữ",
  "code": "seats_unavailable"
}
```

Lỗi kiểm tra schema do FastAPI tạo có `detail` dạng danh sách lỗi. `GET /ready` dùng trường `status` để trả tín hiệu readiness.

### Bảng mã trạng thái HTTP

| HTTP Code | Ý nghĩa | Kịch bản áp dụng |
| :--- | :--- | :--- |
| **`200 OK`** | Thành công | Yêu cầu đọc hoặc thao tác thành công. |
| **`201 Created`** | Tài nguyên đã được tạo | Đăng ký tài khoản, tạo lượt giữ, xác nhận vé hoặc phát lại phản hồi `201` của một yêu cầu đặt vé có key. |
| **`204 No Content`** | Hoàn tất, body rỗng | Nhả lượt giữ ghế. |
| **`400 Bad Request`** | Yêu cầu không hợp lệ | Ví dụ `Idempotency-Key` sai định dạng (`invalid_idempotency_key`). |
| **`401 Unauthorized`** | Chưa xác thực | Thiếu token, token sai hoặc token đã hết hạn. |
| **`403 Forbidden`** | Không có quyền | Không có quyền quản trị hoặc cố gắng xem/hủy đơn đặt vé của người dùng khác. |
| **`404 Not Found`** | Không tìm thấy | Không tồn tại Phim, Suất chiếu, Ghế, Vé hoặc lượt giữ ghế (`SeatHold`). |
| **`409 Conflict`** | Xung đột tài nguyên | Email đã tồn tại khi đăng ký; **ghế đã bị người khác đặt/giữ**; hoặc trùng `Idempotency-Key` nhưng khác payload (`idempotency_key_conflict`). |
| **`422 Unprocessable Entity`** | Dữ liệu sai schema hoặc vi phạm quy tắc nghiệp vụ | Ví dụ danh sách ghế rỗng, ghế sai phòng hoặc suất chiếu đã bắt đầu. |
| **`429 Too Many Requests`** | Vượt giới hạn tần suất (Rate Limiting) | Client gửi quá ngưỡng cho phép trong cửa sổ thời gian (`rate_limit_exceeded`, kèm `Retry-After` và `X-RateLimit-*`). |
| **`503 Service Unavailable`** | Quá tải hoặc chưa sẵn sàng | `POST /bookings` chạm giới hạn của worker (`booking_overloaded`, kèm `Retry-After: 1`) hoặc `/ready` không kết nối được PostgreSQL. |

---

## 📡 Danh sách Endpoints chi tiết

### 1. Hệ thống (System)

#### `GET /health`
- **Mô tả:** Kiểm tra tiến trình API còn phản hồi HTTP.
- **Yêu cầu xác thực:** Không.
- **Phản hồi thành công (`200 OK`):**
  ```json
  {
    "status": "ok"
  }
  ```

#### `GET /ready`
- **Mô tả:** Kiểm tra PostgreSQL bằng `SELECT 1`. Docker Compose dùng endpoint này làm healthcheck của API. Redis là phụ thuộc tuỳ chọn có đường đọc dự phòng từ PostgreSQL.
- **Yêu cầu xác thực:** Không.
- **Phản hồi thành công (`200 OK`):**
  ```json
  {
    "status": "ready"
  }
  ```
- **Lỗi thường gặp:** `503 Service Unavailable` với nội dung `{"status": "not_ready"}` nếu kiểm tra PostgreSQL thất bại.

#### `GET /metrics`
- **Mô tả:** Xuất các chỉ số giám sát (metrics) theo định dạng Prometheus.
- **Yêu cầu xác thực:** Không (chỉ khả dụng khi cấu hình `metrics_enabled=true`).
- **Phản hồi thành công (`200 OK`):** Nội dung text chuẩn Prometheus (`text/plain; version=0.0.4; charset=utf-8`).
- **Lỗi thường gặp:** `404 Not Found` nếu `metrics_enabled=false`.

---

### 2. Xác thực tài khoản (Authentication)

#### `POST /auth/register`
- **Mô tả:** Đăng ký tài khoản người dùng mới.
- **Yêu cầu xác thực:** Không.
- **Request Body:**
  ```json
  {
    "email": "user@example.com",
    "password": "strongpassword123",
    "full_name": "Nguyễn Văn A"
  }
  ```
- **Phản hồi thành công (`201 Created`):**
  ```json
  {
    "id": 1,
    "email": "user@example.com",
    "full_name": "Nguyễn Văn A",
    "role": "customer",
    "created_at": "2026-10-05T12:00:00Z"
  }
  ```
- **Lỗi thường gặp:** `409 Conflict` nếu email đã được đăng ký.

#### `POST /auth/login`
- **Mô tả:** Đăng nhập và nhận JWT access token.
- **Yêu cầu xác thực:** Không.
- **Request Body:**
  ```json
  {
    "email": "user@example.com",
    "password": "strongpassword123"
  }
  ```
- **Phản hồi thành công (`200 OK`):**
  ```json
  {
    "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6...",
    "token_type": "bearer",
    "role": "customer"
  }
  ```
- **Lỗi thường gặp:** `401 Unauthorized` nếu sai email hoặc mật khẩu.

#### `GET /auth/me`
- **Mô tả:** Lấy thông tin tài khoản và vai trò (`role`) của người dùng đang đăng nhập.
- **Yêu cầu xác thực:** **Bắt buộc** (`Bearer <token>`).
- **Phản hồi thành công (`200 OK`):**
  ```json
  {
    "id": 1,
    "email": "admin@cinema.com",
    "full_name": "Quản Trị Viên",
    "role": "admin",
    "created_at": "2026-10-10T12:00:00Z"
  }
  ```

---

### 3. Danh mục Phim (Movies)

#### `GET /movies`
- **Mô tả:** Lấy danh mục phim. Client dùng API suất chiếu để kiểm tra lịch chiếu tương ứng.
- **Yêu cầu xác thực:** Không.
- **Phản hồi thành công (`200 OK`):**
  ```json
  [
    {
      "id": 1,
      "title": "Inception",
      "description": "A thief who steals corporate secrets through the use of dream-sharing technology...",
      "duration_minutes": 148,
      "release_date": "2010-07-16",
      "poster_url": "https://example.com/inception.jpg",
      "created_at": "2026-10-05T12:00:00Z"
    }
  ]
  ```

#### `POST /movies`
- **Mô tả:** Tạo bộ phim mới vào danh mục hệ thống rạp (Chỉ dành cho Quản trị viên).
- **Yêu cầu xác thực:** **Bắt buộc có quyền Admin** (`Bearer <token>`).
- **Request Body:**
  ```json
  {
    "title": "Avatar 3",
    "description": "Hành trình tiếp theo của người Na'vi trên hành tinh Pandora.",
    "duration_minutes": 190,
    "release_date": "2025-12-19",
    "poster_url": "/static/uploads/avatar3.jpg"
  }
  ```
- **Phản hồi thành công (`201 Created`):** Đối tượng `Movie` vừa tạo kèm `id` và `poster_url`.
- **Lỗi thường gặp:**
  - `401 Unauthorized`: Chưa đăng nhập hoặc token không hợp lệ.
  - `403 Forbidden`: Người dùng không có vai trò `admin`.
  - `422 Unprocessable Entity`: Dữ liệu phim không hợp lệ (thời lượng <= 0, thiếu tiêu đề).

#### `POST /movies/upload-image`
- **Mô tả:** Tải ảnh poster phim lên máy chủ (Chỉ dành cho Quản trị viên).
- **Yêu cầu xác thực:** **Bắt buộc có quyền Admin** (`Bearer <token>`).
- **Request Body:**
  ```json
  {
    "filename": "poster.png",
    "image_data": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAA..."
  }
  ```
- **Phản hồi thành công (`200 OK`):**
  ```json
  {
    "image_url": "/static/uploads/a1b2c3d4e5f6.png"
  }
  ```
- **Lỗi thường gặp:**
  - `403 Forbidden`: Người dùng không có vai trò `admin`.
  - `422 Unprocessable Entity`: Dữ liệu ảnh không hợp lệ hoặc vượt quá 10MB.

#### `GET /movies/{id}`
- **Mô tả:** Lấy thông tin chi tiết một bộ phim cụ thể theo ID.
- **Yêu cầu xác thực:** Không.
- **Phản hồi thành công (`200 OK`):** Đối tượng `Movie` (`id`, `title`, `description`, `duration_minutes`, `release_date`, `poster_url`, `created_at`).
- **Lỗi thường gặp:** `404 Not Found` nếu không tìm thấy phim.

#### `PUT /movies/{id}`
- **Mô tả:** Cập nhật thông tin bộ phim theo ID (Chỉ dành cho Quản trị viên).
- **Yêu cầu xác thực:** **Bắt buộc có quyền Admin** (`Bearer <token>`).
- **Request Body:**
  ```json
  {
    "title": "Inception (Updated)",
    "description": "Updated description...",
    "duration_minutes": 148,
    "release_date": "2010-07-16",
    "poster_url": "https://example.com/inception.jpg"
  }
  ```
- **Phản hồi thành công (`200 OK`):** Đối tượng `Movie` sau khi cập nhật.
- **Lỗi thường gặp:**
  - `401 Unauthorized`: Chưa đăng nhập hoặc token không hợp lệ.
  - `403 Forbidden`: Người dùng không có vai trò `admin`.
  - `404 Not Found`: Không tìm thấy phim.
  - `422 Unprocessable Entity`: Dữ liệu đầu vào không hợp lệ hoặc tăng thời lượng làm trùng lịch trong cùng phòng.

#### `DELETE /movies/{id}`
- **Mô tả:** Xóa phim và các suất chiếu chưa có vé đặt của phim đó (Chỉ dành cho Quản trị viên).
- **Yêu cầu xác thực:** **Bắt buộc có quyền Admin** (`Bearer <token>`).
- **Phản hồi thành công (`200 OK`):**
  ```json
  {
    "message": "Đã xóa phim thành công"
  }
  ```
- **Lỗi thường gặp:**
  - `401 Unauthorized`: Chưa đăng nhập hoặc token không hợp lệ.
  - `403 Forbidden`: Người dùng không có vai trò `admin`.
  - `404 Not Found`: Không tìm thấy phim.
  - `409 Conflict`: Có suất chiếu của phim đang có người giữ ghế tạm thời.
  - `422 Unprocessable Entity`: Phim đã có suất chiếu từng phát sinh giao dịch đặt vé (kể cả vé đã hủy).

---

### 4. Phòng chiếu, Suất chiếu & Sơ đồ Ghế (Rooms, Showtimes & Seats)

#### `GET /rooms`
- **Mô tả:** Lấy danh sách các phòng chiếu hiện có trong hệ thống kèm tên hiển thị, loại phòng (`STANDARD` / `VIP`), mô tả và tổng số ghế.
- **Yêu cầu xác thực:** Không.
- **Phản hồi thành công (`200 OK`):**
  ```json
  [
    {
      "room_name": "ROOM_1",
      "display_name": "Phòng 1 (ROOM_1 - Standard)",
      "room_type": "STANDARD",
      "description": "Phòng chiếu rộng rãi tiêu chuẩn âm thanh vòm",
      "total_seats": 15
    }
  ]
  ```

#### `GET /showtimes`
- **Mô tả:** Lấy danh sách các suất chiếu, hỗ trợ lọc theo phim và ngày chiếu.
- **Yêu cầu xác thực:** Không.
- **Query Parameters:**
  - `movie_id` *(int, tùy chọn)*: Lọc theo mã phim.
  - `date` *(string định dạng YYYY-MM-DD, tùy chọn)*: Lọc theo ngày UTC của thời điểm bắt đầu suất chiếu.
- **Phản hồi thành công (`200 OK`):**
  ```json
  [
    {
      "id": 10,
      "movie_id": 1,
      "start_time": "2026-10-06T19:30:00Z",
      "room_name": "ROOM_1",
      "created_at": "2026-10-05T12:00:00Z"
    }
  ]
  ```

#### `POST /showtimes`
- **Mô tả:** Lên lịch suất chiếu mới cho phim (Chỉ dành cho Quản trị viên).
- **Yêu cầu xác thực:** **Bắt buộc có quyền Admin** (`Bearer <token>`).
- **Request Body:** Dùng `start_time` ở tương lai khi chạy thử. Giá trị dưới đây minh họa định dạng UTC.
  ```json
  {
    "movie_id": 1,
    "room_name": "ROOM_1",
    "start_time": "2026-10-15T19:00:00Z"
  }
  ```
- **Phản hồi thành công (`201 Created`):** Đối tượng `Showtime` (`id`, `movie_id`, `start_time`, `room_name`, `created_at`).
- **Lỗi thường gặp:**
  - `401 Unauthorized`: Chưa đăng nhập hoặc token không hợp lệ.
  - `403 Forbidden`: Người dùng không có vai trò `admin`.
  - `404 Not Found`: Không tìm thấy phim theo `movie_id`.
  - `422 Unprocessable Entity`: Phòng chiếu không tồn tại, `start_time` không nằm ở tương lai, hoặc khung giờ bị trùng với suất chiếu khác trong cùng phòng.

#### `GET /showtimes/{id}`
- **Mô tả:** Lấy thông tin chi tiết một suất chiếu theo ID.
- **Yêu cầu xác thực:** Không.
- **Phản hồi thành công (`200 OK`):** Đối tượng `Showtime` (`id`, `movie_id`, `start_time`, `room_name`, `created_at`).
- **Lỗi thường gặp:** `404 Not Found` nếu không tìm thấy suất chiếu.

#### `PUT /showtimes/{id}`
- **Mô tả:** Cập nhật phòng chiếu hoặc giờ bắt đầu của suất chiếu (Chỉ dành cho Quản trị viên).
- **Yêu cầu xác thực:** **Bắt buộc có quyền Admin** (`Bearer <token>`).
- **Request Body:**
  ```json
  {
    "room_name": "ROOM_2",
    "start_time": "2026-10-15T20:30:00Z"
  }
  ```
- **Phản hồi thành công (`200 OK`):** Đối tượng `Showtime` sau khi cập nhật.
- **Lỗi thường gặp:**
  - `401 Unauthorized`: Chưa đăng nhập hoặc token không hợp lệ.
  - `403 Forbidden`: Người dùng không có vai trò `admin`.
  - `404 Not Found`: Không tìm thấy suất chiếu.
  - `409 Conflict`: Suất chiếu đang có người giữ ghế tạm thời khi thay đổi phòng hoặc giờ chiếu.
  - `422 Unprocessable Entity`: Phòng chiếu không tồn tại, suất chiếu có vé đang hiệu lực nên không thể đổi giờ hoặc phòng, `start_time` ở quá khứ hoặc trùng khung giờ suất chiếu khác trong cùng phòng.

#### `DELETE /showtimes/{id}`
- **Mô tả:** Xóa một suất chiếu (Chỉ dành cho Quản trị viên).
- **Yêu cầu xác thực:** **Bắt buộc có quyền Admin** (`Bearer <token>`).
- **Phản hồi thành công (`200 OK`):**
  ```json
  {
    "message": "Đã xóa suất chiếu thành công"
  }
  ```
- **Lỗi thường gặp:**
  - `401 Unauthorized`: Chưa đăng nhập hoặc token không hợp lệ.
  - `403 Forbidden`: Người dùng không có vai trò `admin`.
  - `404 Not Found`: Không tìm thấy suất chiếu.
  - `409 Conflict`: Suất chiếu đang có người giữ ghế tạm thời.
  - `422 Unprocessable Entity`: Suất chiếu đã từng phát sinh giao dịch đặt vé (kể cả vé đã hủy).

#### `GET /showtimes/{id}/seats`
- **Mô tả:** Lấy sơ đồ ghế, trạng thái khả dụng và giới hạn số ghế mỗi lượt giữ (`seat_hold_max_seats`).
- **Yêu cầu xác thực:** Không.
- **Phản hồi thành công (`200 OK`):**
  ```json
  {
    "showtime_id": 10,
    "seat_hold_max_seats": 6,
    "seats": [
      {
        "seat_id": 101,
        "seat_number": "A1",
        "available": true,
        "status": "AVAILABLE",
        "seat_type": "STANDARD",
        "price": 90000
      },
      {
        "seat_id": 102,
        "seat_number": "B2",
        "available": false,
        "status": "BOOKED",
        "seat_type": "VIP",
        "price": 110000
      }
    ]
  }
  ```

---

### 5. Đặt vé & Quản lý vé (Bookings)

#### `POST /bookings`
- **Mô tả:** Đặt trực tiếp các ghế trong một suất chiếu. Tài khoản khách gọi endpoint này để tạo ngay đơn xác nhận. Giao diện chọn ghế hiện dùng các endpoint giữ và xác nhận bên dưới.
- **Yêu cầu xác thực:** **Bắt buộc** (`Bearer <token>`).
- **Request Body:**
  ```json
  {
    "showtime_id": 10,
    "seat_ids": [101, 103]
  }
  ```
- **Phản hồi thành công (`201 Created`):**
  ```json
  {
    "id": 501,
    "user_id": 1,
    "showtime_id": 10,
    "status": "CONFIRMED",
    "created_at": "2026-10-05T12:30:00Z",
    "seat_ids": [101, 103]
  }
  ```
- **Lỗi thường gặp:**
  - `400 Bad Request`: Header `Idempotency-Key` không hợp lệ (`"code": "invalid_idempotency_key"`).
  - `403 Forbidden`: **Tài khoản Quản trị viên (admin) không được phép đặt vé.**
  - `409 Conflict`: Ghế đã được đặt, đang có lượt giữ hợp lệ (`"code": "seats_unavailable"`) hoặc key bị dùng lại cho payload khác (`"code": "idempotency_key_conflict"`).
  - `422 Unprocessable Entity`: Danh sách `seat_ids` rỗng hoặc chứa ghế không thuộc phòng chiếu của suất này.
  - `503 Service Unavailable`: Worker đã đạt giới hạn yêu cầu đang xử lý, nếu bật cấu hình giới hạn tải (`"code": "booking_overloaded"`, kèm `Retry-After: 1`).

Để gửi lại an toàn khi mất phản hồi, tạo một key cho mỗi thao tác mới, ví dụ một UUID, và gửi header `Idempotency-Key: 82852cb0-6de4-45db-9118-eadc8c5bbae4`. Giữ key và nội dung khi gửi lại. Nếu lần đầu đã commit, cùng tài khoản, key, suất chiếu và tập ghế sẽ nhận lại `201`, cùng phản hồi ban đầu và header `Idempotency-Replayed: true`. Client có thể gửi các ID ghế theo thứ tự khác.

- Key phân biệt hoa thường và nhận từ 1 đến 128 ký tự ASCII thuộc `A-Z a-z 0-9 . _ : -`. Key sai hoặc header xuất hiện nhiều lần trả `400` với mã `invalid_idempotency_key`.
- Key của một đơn đã tạo, khi dùng với suất chiếu hoặc tập ghế khác, trả `409` với mã `idempotency_key_conflict`. Xung đột ghế giữ phản hồi `409` hiện tại.
- Chỉ giữ key của đơn tạo thành công. Nếu đặt vé thất bại và giao dịch rollback, cùng key có thể gửi lại.
- Gửi lại sau khi hủy đơn vẫn trả phản hồi tạo đơn ban đầu. Dùng `GET /bookings/{id}` để xem trạng thái hiện tại.
- Header tùy chọn. Client chưa gửi key tiếp tục dùng hợp đồng hiện tại.

#### `GET /bookings/me`
- **Mô tả:** Lấy danh sách lịch sử tất cả các vé đã đặt của người dùng đang đăng nhập (kèm thông tin phim, suất chiếu, nhãn ghế và tổng tiền được chụp lại ngay cả khi vé đã hủy).
- **Yêu cầu xác thực:** **Bắt buộc** (`Bearer <token>`).
- **Phản hồi thành công (`200 OK`):**
  ```json
  [
    {
      "id": 501,
      "user_id": 1,
      "showtime_id": 10,
      "status": "CONFIRMED",
      "created_at": "2026-10-05T12:30:00Z",
      "seat_ids": [101, 103],
      "movie_id": 1,
      "movie_title": "Inception",
      "poster_url": "https://example.com/inception.jpg",
      "room_name": "ROOM_1",
      "start_time": "2026-10-15T19:00:00Z",
      "seat_labels": ["A1", "B2"],
      "total_amount": 200000
    }
  ]
  ```

#### Giữ ghế tạm thời theo suất chiếu

Sau khi khách chọn ghế, gửi `POST /seat-holds` với `showtime_id` và `seat_ids`. Lượt giữ mới trả `201` với `hold_id`, `showtime_id`, `seat_ids`, `expires_at`, `status` và `booking_id: null`. Khi lượt được xác nhận, `booking_id` chứa mã đơn. Gửi lại đúng tập ghế của lượt đang hoạt động trả `200` với cùng ID và hạn ban đầu. Một lượt mặc định giữ tối đa 6 ghế trong 300 giây, giới hạn thêm bởi giờ bắt đầu suất chiếu.

| API | Hành vi |
|---|---|
| `GET /seat-holds/active?showtime_id=10` | Trả lượt đang giữ của tài khoản hoặc `null`. Dùng khi chưa nhận được `hold_id` sau lần giữ đầu tiên. |
| `GET /seat-holds/{hold_id}` | Trả `ACTIVE`, `EXPIRED`, `RELEASED` hoặc `CONFIRMED`. Lượt đã xác nhận có `booking_id`. |
| `POST /seat-holds/{hold_id}/confirm` | Tạo booking và trả `201`. Gửi lại sau khi đơn đã tạo trả `200` với cùng mã đơn, kể cả khi hết hạn ban đầu. |
| `DELETE /seat-holds/{hold_id}` | Nhả lượt chưa xác nhận và trả `204`. Đơn đã xác nhận được hủy qua API booking. |

Các endpoint yêu cầu tài khoản khách. Lượt giữ của tài khoản khác trả `404`. Các lỗi `409` có mã riêng, gồm `seats_unavailable`, `active_hold_exists`, `hold_expired`, `hold_released` và `hold_already_confirmed`.

Sau khi mất phản hồi xác nhận, dùng `GET` theo `hold_id` để đọc lại mã đơn. Xác nhận theo `hold_id` đã hỗ trợ gửi lại. `Idempotency-Key` vẫn là header tùy chọn của API đặt trực tiếp. Sơ đồ ghế trả thêm `status` là `AVAILABLE`, `HELD` hoặc `BOOKED`. Ghế giữ hợp lệ có `available=false`; mọi đề nghị giữ hoặc đặt vé vẫn được kiểm tra lại khi ghi.

#### `GET /bookings/{id}`
- **Mô tả:** Xem chi tiết một đơn đặt vé cụ thể.
- **Yêu cầu xác thực:** **Bắt buộc** (`Bearer <token>`).
- **Lỗi thường gặp:**
  - `403 Forbidden`: Người dùng không có quyền truy cập đơn vé của tài khoản khác.
  - `404 Not Found`: Không tìm thấy mã đơn vé.

#### `DELETE /bookings/{id}`
- **Mô tả:** Hủy vé đã đặt. Hệ thống sẽ giải phóng ghế để người khác có thể đặt, đồng thời cập nhật trạng thái đơn vé thành `CANCELLED`.
- **Yêu cầu xác thực:** **Bắt buộc** (`Bearer <token>`).
- **Phản hồi thành công (`200 OK`):**
  ```json
  {
    "id": 501,
    "user_id": 1,
    "showtime_id": 10,
    "status": "CANCELLED",
    "created_at": "2026-10-05T15:30:00Z",
    "seat_ids": []
  }
  ```
- **Lỗi thường gặp:**
  - `403 Forbidden`: Nếu không phải chủ sở hữu đơn vé.
  - `422 Unprocessable Entity`: Suất chiếu đã bắt đầu hoặc đã kết thúc, không cho phép hủy vé.

---

### 6. Thống kê & Báo cáo quản trị (Admin Analytics)

#### `GET /admin/analytics/overview`
- **Mô tả:** Lấy toàn bộ dữ liệu thống kê doanh thu, tỷ lệ lấp đầy phòng chiếu, danh sách phim ăn khách và các giao dịch đặt vé gần nhất phục vụ Dashboard Quản trị.
- **Yêu cầu xác thực:** **Bắt buộc** (Tài khoản có quyền `admin`).
- **Tham số truy vấn (Query Parameters):**
  - `days` (integer, tùy chọn, mặc định `7`): Số ngày cần thống kê (`7`, `30`, `90` hoặc `0`/bỏ trống để lấy toàn thời gian).
- **Phản hồi thành công (`200 OK`):**
  ```json
  {
    "summary": {
      "total_revenue": 1850000,
      "total_tickets": 19,
      "total_bookings": 9,
      "total_customers": 5,
      "average_occupancy_rate": 42.5
    },
    "revenue_timeline": [
      {
        "date": "2026-10-07",
        "revenue": 180000,
        "tickets": 2
      }
    ],
    "top_movies": [
      {
        "movie_id": 1,
        "title": "Dune: Part Two",
        "poster_url": "https://example.com/poster.jpg",
        "tickets_sold": 8,
        "total_revenue": 820000
      }
    ],
    "room_occupancy": [
      {
        "room_name": "ROOM_1",
        "total_seats": 15,
        "booked_seats": 9,
        "total_capacity": 60,
        "occupancy_rate": 15.0
      },
      {
        "room_name": "ROOM_2",
        "total_seats": 15,
        "booked_seats": 10,
        "total_capacity": 60,
        "occupancy_rate": 16.7
      }
    ],
    "recent_bookings": [
      {
        "booking_id": 12,
        "customer_name": "Nguyễn Văn A",
        "customer_email": "nguyenvana@gmail.com",
        "movie_title": "Dune: Part Two",
        "showtime_start": "2026-10-13T17:00:00Z",
        "room_name": "ROOM_2",
        "seats_count": 2,
        "seat_labels": ["B2", "B3"],
        "total_amount": 220000,
        "status": "CONFIRMED",
        "created_at": "2026-10-13T14:00:00Z"
      }
    ]
  }
  ```
- **Lỗi thường gặp:**
  - `401 Unauthorized`: Chưa đăng nhập hoặc token không hợp lệ.
  - `403 Forbidden`: Người dùng thông thường không có quyền truy cập endpoint quản trị viên.

---

> Trở về trang chính: [README.md](../README.md) | Xem mục lục tài liệu: [docs/README.md](./README.md)
