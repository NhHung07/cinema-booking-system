# Đặc tả REST API (API Reference)

Tài liệu này cung cấp đặc tả kỹ thuật chi tiết cho toàn bộ các endpoints của **Cinema Booking System API**, bao gồm các tham số đầu vào, cấu trúc phản hồi, cơ chế xác thực và các mã lỗi tương ứng.

---

## 🔐 Cơ chế xác thực (Authentication)

- Hệ thống sử dụng giao thức **HTTP Bearer Authentication** kết hợp với **JWT (JSON Web Token)** được mã hóa bằng thuật toán `HS256`.
- Mật khẩu người dùng được băm bằng thuật toán **Argon2** an toàn cao, không bao giờ lưu trữ mật khẩu gốc dưới dạng plaintext.
- Đối với các protected routes, client cần đính kèm header:
  ```http
  Authorization: Bearer <access_token>
  ```
- Nếu token bị thiếu hoặc không hợp lệ, API trả về `401 Unauthorized` kèm header `WWW-Authenticate: Bearer`.

---

## 🚦 Quy ước phản hồi lỗi (Error Format)

Mọi phản hồi lỗi từ tầng ứng dụng đều tuân thủ cấu trúc JSON đồng nhất:

```json
{
  "detail": "Mô tả nguyên nhân lỗi cụ thể"
}
```

### Bảng mã trạng thái HTTP

| HTTP Code | Ý nghĩa | Kịch bản áp dụng |
| :--- | :--- | :--- |
| **`200 OK`** | Thành công | Yêu cầu đọc hoặc thao tác thành công. |
| **`201 Created`** | Tạo mới thành công | Đăng ký tài khoản hoặc đặt vé thành công. |
| **`400 Bad Request`** | Dữ liệu không hợp lệ | Vi phạm logic đầu vào hoặc cấu trúc request. |
| **`401 Unauthorized`** | Chưa xác thực | Thiếu token, token sai hoặc token đã hết hạn. |
| **`403 Forbidden`** | Không có quyền | Cố gắng xem/hủy đơn đặt vé của người dùng khác. |
| **`404 Not Found`** | Không tìm thấy | Không tồn tại Phim, Suất chiếu, Ghế hoặc Vé. |
| **`409 Conflict`** | Xung đột tài nguyên | Email đã tồn tại khi đăng ký; hoặc **ghế đã bị người khác đặt**. |
| **`422 Unprocessable Entity`** | Thực thể không hợp lệ | Đặt vé không có ghế, ghế không thuộc phòng chiếu của suất đó. |

---

## 📡 Danh sách Endpoints chi tiết

### 1. Hệ thống (System)

#### `GET /health`
- **Mô tả:** Kiểm tra trạng thái hoạt động của API service.
- **Yêu cầu xác thực:** Không.
- **Phản hồi thành công (`200 OK`):**
  ```json
  {
    "status": "ok"
  }
  ```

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
    "token_type": "bearer"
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
- **Mô tả:** Lấy danh sách toàn bộ các bộ phim đang và sắp chiếu.
- **Yêu cầu xác thực:** Không.
- **Phản hồi thành công (`200 OK`):**
  ```json
  [
    {
      "id": 1,
      "title": "Inception",
      "description": "A thief who steals corporate secrets through the use of dream-sharing technology...",
      "duration_minutes": 148,
      "release_date": "2010-07-16"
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
- **Phản hồi thành công (`200 OK`):** Đối tượng `Movie` tương tự trên.
- **Lỗi thường gặp:** `404 Not Found` nếu không tìm thấy phim.

---

### 4. Suất chiếu & Sơ đồ Ghế (Showtimes & Seats)

#### `GET /showtimes`
- **Mô tả:** Lấy danh sách các suất chiếu, hỗ trợ lọc theo phim và ngày chiếu.
- **Yêu cầu xác thực:** Không.
- **Query Parameters:**
  - `movie_id` *(int, tùy chọn)*: Lọc theo mã phim.
  - `date` *(string định dạng YYYY-MM-DD, tùy chọn)*: Lọc theo ngày chiếu.
- **Phản hồi thành công (`200 OK`):**
  ```json
  [
    {
      "id": 10,
      "movie_id": 1,
      "start_time": "2026-10-06T19:30:00Z",
      "room_name": "Cinema Hall 1"
    }
  ]
  ```

#### `POST /showtimes`
- **Mô tả:** Lên lịch suất chiếu mới cho phim (Chỉ dành cho Quản trị viên).
- **Yêu cầu xác thực:** **Bắt buộc có quyền Admin** (`Bearer <token>`).
- **Request Body:**
  ```json
  {
    "movie_id": 1,
    "room_name": "ROOM_1",
    "start_time": "2026-10-15T19:00:00Z"
  }
  ```
- **Phản hồi thành công (`201 Created`):** Đối tượng `Showtime` vừa tạo kèm `id`.
- **Lỗi thường gặp:**
  - `401 Unauthorized`: Chưa đăng nhập hoặc token không hợp lệ.
  - `403 Forbidden`: Người dùng không có vai trò `admin`.
  - `404 Not Found`: Không tìm thấy phim theo `movie_id`.
  - `422 Unprocessable Entity`: Phòng chiếu không tồn tại trong hệ thống.

#### `GET /showtimes/{id}/seats`
- **Mô tả:** Lấy sơ đồ ghế và trạng thái khả dụng thời gian thực của suất chiếu.
- **Yêu cầu xác thực:** Không.
- **Phản hồi thành công (`200 OK`):**
  ```json
  {
    "showtime_id": 10,
    "room_name": "Cinema Hall 1",
    "seats": [
      {
        "id": 101,
        "row": "A",
        "number": 1,
        "is_available": true
      },
      {
        "id": 102,
        "row": "A",
        "number": 2,
        "is_available": false
      }
    ]
  }
  ```

---

### 5. Đặt vé & Quản lý vé (Bookings)

#### `POST /bookings`
- **Mô tả:** Thực hiện đặt vé cho các ghế được chọn trong một suất chiếu (Chỉ dành cho khách hàng / User thông thường).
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
  - `403 Forbidden`: **Tài khoản Quản trị viên (admin) không được phép đặt vé.**
  - `409 Conflict`: Ghế đã có người khác đặt trong cùng thời điểm (xử lý race condition).
  - `422 Unprocessable Entity`: Danh sách `seat_ids` rỗng hoặc chứa ghế không thuộc phòng chiếu của suất này.

Để gửi lại an toàn khi mất phản hồi, tạo một key cho mỗi thao tác mới, ví dụ một UUID, và gửi header `Idempotency-Key: 82852cb0-6de4-45db-9118-eadc8c5bbae4`. Giữ key và nội dung đặt ghế khi gửi lại, kể cả khi lần gọi đầu đã hết thời gian chờ ở client. Cùng tài khoản, key và danh sách ghế sẽ nhận lại `201`, cùng phản hồi ban đầu và header `Idempotency-Replayed: true`. Thứ tự ID ghế có thể khác.

- Key phân biệt hoa thường và nhận từ 1 đến 128 ký tự ASCII thuộc `A-Z a-z 0-9 . _ : -`. Key sai hoặc header xuất hiện nhiều lần trả `400` với mã `invalid_idempotency_key`.
- Key của một đơn đã tạo, khi dùng với suất chiếu hoặc tập ghế khác, trả `409` với mã `idempotency_key_conflict`. Xung đột ghế giữ phản hồi `409` hiện tại.
- Chỉ giữ key của đơn tạo thành công. Nếu đặt vé thất bại và giao dịch rollback, cùng key có thể gửi lại.
- Gửi lại sau khi hủy đơn vẫn trả phản hồi tạo đơn ban đầu. Dùng `GET /bookings/{id}` để xem trạng thái hiện tại.
- Header tùy chọn. Client chưa gửi key tiếp tục dùng hợp đồng hiện tại.

#### `GET /bookings/me`
- **Mô tả:** Lấy danh sách lịch sử tất cả các vé đã đặt của người dùng đang đăng nhập.
- **Yêu cầu xác thực:** **Bắt buộc** (`Bearer <token>`).
- **Phản hồi thành công (`200 OK`):** Danh sách các đối tượng booking.

#### Giữ ghế tạm thời theo suất chiếu

Sau khi khách chọn ghế, gửi `POST /seat-holds` với `showtime_id` và `seat_ids`. Giữ ghế thành công trả `201` với `hold_id`, `expires_at`, `status` và `booking_id` nếu đã xác nhận. Gửi lại đúng tập ghế của lượt đang hoạt động trả `200` với cùng ID và hạn ban đầu. Một lượt mặc định giữ tối đa 6 ghế trong 300 giây, giới hạn thêm bởi giờ bắt đầu suất chiếu.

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
    "status": "CANCELLED"
  }
  ```
- **Lỗi thường gặp:** `403 Forbidden` nếu không phải chủ sở hữu đơn vé.

---

### 5. Thống kê & Báo cáo quản trị (Admin Analytics)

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
