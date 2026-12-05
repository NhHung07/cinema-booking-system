# Mô hình dữ liệu và tính nhất quán

PostgreSQL lưu trạng thái có thẩm quyền của suất chiếu, lượt giữ và vé. `room_name` liên kết ghế với phòng của suất chiếu ở cấp nghiệp vụ. API phòng nhóm ghế theo trường này. [Truy vấn phòng](../app/infrastructure/repositories/sqlalchemy_seat_repository.py)

## ERD

Sơ đồ tập trung vào các khóa và trường chi phối luồng giữ ghế, xác nhận và hủy vé. Định nghĩa đầy đủ của các cột nằm trong [model SQLAlchemy](../app/infrastructure/database/models) và [migration Alembic](../migrations/versions).

```mermaid
erDiagram
    USERS ||..o{ BOOKINGS : "đặt vé"
    MOVIES ||..o{ SHOWTIMES : "có suất chiếu"
    SHOWTIMES ||..o{ BOOKINGS : "nhận đơn"
    BOOKINGS ||..o{ BOOKING_SEATS : "gồm ghế"
    SHOWTIMES ||..o{ BOOKING_SEATS : "phân bổ"
    SEATS ||..o{ BOOKING_SEATS : "được đặt"
    USERS ||..o{ SEAT_HOLDS : "giữ chỗ"
    SHOWTIMES ||..o{ SEAT_HOLDS : "nhận lượt giữ"
    SEAT_HOLDS ||--o{ SEAT_HOLD_ITEMS : "gồm ghế"
    SEATS ||--o{ SEAT_HOLD_ITEMS : "được giữ"
    BOOKINGS |o..o| SEAT_HOLDS : "xác nhận từ"
    USERS ||--o{ BOOKING_IDEMPOTENCY : "sở hữu key"
    BOOKINGS |o..o{ BOOKING_IDEMPOTENCY : "liên kết"

    USERS {
        int id PK
        string email UK
        string role
    }
    MOVIES {
        int id PK
        string title
        int duration_minutes
    }
    SHOWTIMES {
        int id PK
        int movie_id FK
        datetime start_time
        string room_name
    }
    SEATS {
        int id PK
        string room_name
        string row
        int number
    }
    BOOKINGS {
        int id PK
        int user_id FK
        int showtime_id FK
        string status
    }
    BOOKING_SEATS {
        int id PK
        int booking_id FK
        int showtime_id FK
        int seat_id FK
    }
    SEAT_HOLDS {
        uuid id PK
        int user_id FK
        int showtime_id FK
        datetime expires_at
        string status
        int booking_id FK, UK
    }
    SEAT_HOLD_ITEMS {
        uuid hold_id PK, FK
        int seat_id PK, FK
    }
    BOOKING_IDEMPOTENCY {
        int user_id PK, FK
        string key PK
        string fingerprint
        int booking_id FK
        json response_body
    }
```

## Bảng và constraint

| Bảng | Primary key | Foreign key | Constraint / mục đích |
| --- | --- | --- | --- |
| `users` | `id` | — | Email duy nhất, mật khẩu băm Argon2 và vai trò `user` hoặc `admin`. |
| `movies` | `id` | — | Danh mục phim. `poster_url` chứa URL hoặc đường dẫn ảnh, tối đa 2048 ký tự. |
| `showtimes` | `id` | `movie_id → movies.id` | Mỗi suất gắn với một phim và tên phòng. |
| `seats` | `id` | — | `UNIQUE(room_name, row, number)` bảo đảm nhãn ghế duy nhất trong từng phòng. |
| `bookings` | `id` | `user_id → users.id`, `showtime_id → showtimes.id` | Đơn `CONFIRMED` hoặc `CANCELLED` cùng `seat_labels_snapshot`, `seats_count_snapshot` và `total_amount_snapshot`. |
| `booking_seats` | `id` | `booking_id → bookings.id`, `showtime_id → showtimes.id`, `seat_id → seats.id` | `UNIQUE(showtime_id, seat_id)` bảo đảm mỗi ghế chỉ được đặt một lần trong một suất tại một thời điểm. |
| `seat_holds` | `id` | `user_id → users.id`, `showtime_id → showtimes.id`, `booking_id → bookings.id` | Lưu hạn giữ và trạng thái. Chỉ lượt `CONFIRMED` có `booking_id`, và một đơn liên kết tối đa một lượt giữ. |
| `seat_hold_items` | `(hold_id, seat_id)` | `hold_id → seat_holds.id`, `seat_id → seats.id` | Liệt kê các ghế của một lượt giữ. |
| `booking_idempotency` | `(user_id, key)` | `user_id → users.id`, `booking_id → bookings.id` | Giữ dấu vân tay yêu cầu và bản chụp phản hồi tạo đơn thành công. |

## Ranh giới giao dịch và cạnh tranh

- **Giữ, xác nhận và sửa lịch.** Các luồng ghi lấy khóa hàng chia sẻ trên suất chiếu. Khi sửa hoặc xóa suất, quản trị dùng khóa hàng độc quyền để phối hợp với luồng ghi vé. Tạo lượt giữ hoặc xác nhận lấy thêm advisory lock theo `(suất chiếu, người dùng)` và theo từng cặp `(suất chiếu, ghế)`. Khóa ghế được lấy theo thứ tự nhất quán. Hai yêu cầu chọn ghế khác nhau trong cùng suất có thể tiến hành đồng thời. [Repository suất chiếu](../app/infrastructure/repositories/sqlalchemy_showtime_repository.py) · [Repository giữ ghế](../app/infrastructure/repositories/sqlalchemy_seat_hold_repository.py)
- **Hạn giữ và đọc sơ đồ ghế.** Lượt giữ hết hạn tự ngừng chiếm ghế theo điều kiện `expires_at > now`. API suy ra `EXPIRED` khi đọc một lượt `ACTIVE` đã quá hạn. Truy vấn trạng thái ghế đọc cả lượt giữ và ghế đã đặt trong cùng một câu SQL, nên thấy trạng thái trước hoặc sau khi giao dịch xác nhận commit. [Xử lý hạn giữ](../app/application/services/seat_hold_service.py) · [Truy vấn trạng thái](../app/infrastructure/repositories/sqlalchemy_seat_hold_repository.py)
- **Tạo và hủy vé.** Xác nhận ghi đơn, ghế và trạng thái lượt giữ trong một giao dịch. Đặt trực tiếp có key ghi thêm `booking_idempotency` cùng giao dịch. Khi hủy, trạng thái đơn và việc xóa các dòng chiếm ghế cũng thay đổi cùng nhau. [BookingService](../app/application/services/booking_service.py) · [SeatHoldService](../app/application/services/seat_hold_service.py)
- **Phản hồi khi gửi lại.** Khóa chính ghép `(user_id, key)` điều phối các yêu cầu đặt trực tiếp cùng key. Khi bản ghi của yêu cầu thắng đã commit, yêu cầu đến sau đọc bản ghi đó bằng một câu `SELECT` riêng ở mức cô lập `READ COMMITTED` để tái sử dụng phản hồi nếu fingerprint khớp. [Repository idempotency](../app/infrastructure/repositories/sqlalchemy_booking_idempotency_repository.py)

## Migration và tương thích dữ liệu

- `0004_booking_idempotency` tạo bảng lưu key và phản hồi đã commit. [Migration 0004](../migrations/versions/0004_booking_idempotency.py)
- `0005_seat_holds` tạo bảng lượt giữ và chi tiết các ghế trong lượt. [Migration 0005](../migrations/versions/0005_seat_holds.py)
- `0006_booking_snapshots` tăng độ dài `movies.poster_url` và thêm ba cột bản chụp có thể nhận `NULL`. Đơn cũ còn dữ liệu ghế có thể suy ra nhãn và tổng tiền từ các dòng ghế. Đơn cũ đã hủy, mất dòng ghế và thiếu bản chụp có thể hiển thị danh sách ghế rỗng và tổng tiền bằng `0`. [Migration 0006](../migrations/versions/0006_booking_snapshots.py) · [Đọc lịch sử vé](../app/infrastructure/repositories/sqlalchemy_booking_repository.py)

Cập nhật schema và toàn bộ worker trước khi client dựa vào giữ ghế hoặc gửi lại bằng key. Các bản ghi idempotency được giữ lâu dài theo triển khai hiện tại, do đó phép đo của Pha 2 ghi cả kích thước bảng và index. [Đo chi phí idempotency](./phase2-evaluation.md#đo-chi-phí-idempotency-của-api-đặt-vé)

## Vì sao booking unique constraint quan trọng

Sơ đồ ghế là ảnh chụp tại thời điểm đọc. Ràng buộc `UNIQUE(showtime_id, seat_id)` bảo vệ bước ghi cuối cùng khi hai thao tác tranh cùng một ghế. PostgreSQL chỉ cho phép một giao dịch commit dòng chiếm ghế đó. Repository chuyển lỗi trùng thành `SeatAlreadyBookedError` và API trả `409 Conflict`. [Repository đặt vé](../app/infrastructure/repositories/sqlalchemy_booking_repository.py) · [Kiểm thử tranh chấp](../tests/phase2/test_postgres.py)

## Indexes

| Index | Query được hỗ trợ | Lý do |
| --- | --- | --- |
| `ix_users_email` | Login và duplicate-email lookup | Email được tìm khi login/registration. Unique constraint cũng bảo vệ correctness. |
| `ix_showtimes_movie_id`, `ix_showtimes_start_time`, `ix_showtimes_movie_id_start_time` | `GET /showtimes?movie_id=&date=` | Hỗ trợ filter theo movie, date range và tổ hợp phổ biến của chúng. |
| `ix_showtimes_room_name`, `ix_seats_room_name` | Lịch theo phòng và sơ đồ ghế | Tìm suất chiếu hoặc ghế theo `room_name`. |
| `ix_bookings_user_id` | `GET /bookings/me` | Liệt kê booking history của user không cần scan toàn bộ bookings. |
| `ix_bookings_showtime_id` | Screening-level booking query | Hỗ trợ cinema administration feature về sau. |
| `ix_booking_seats_booking_id` | Xóa theo booking khi cancellation | Giải phóng allocation của booking hiệu quả. |
| `ix_booking_seats_showtime_id`, `ix_booking_seats_seat_id` | Seat availability và allocation inspection | Tìm allocation theo showtime hoặc physical seat. Unique pair vẫn bảo đảm correctness. |
| `ix_seat_holds_showtime_status_expiry`, `ix_seat_holds_owner_showtime` | Trạng thái ghế và lượt giữ hiện tại | Tìm lượt còn hạn theo suất, hoặc theo người dùng và suất. |

Indexes được giới hạn theo access path đã biết; Phase 1 không thêm speculative index.

---

> Trở về trang chính: [README.md](../README.md) | Xem mục lục tài liệu: [docs/README.md](./README.md)

