# Thiết kế database

## ERD

```mermaid
erDiagram
    USERS ||--o{ BOOKINGS : creates
    MOVIES ||--o{ SHOWTIMES : has
    SHOWTIMES ||--o{ BOOKINGS : is_for
    BOOKINGS ||--o{ BOOKING_SEATS : contains
    SHOWTIMES ||--o{ BOOKING_SEATS : allocates
    SEATS ||--o{ BOOKING_SEATS : reserves

    USERS {
        int id PK
        string email UK
        string password_hash
        string full_name
        string role
        datetime created_at
    }
    MOVIES {
        int id PK
        string title
        text description
        int duration_minutes
        date release_date
        string poster_url
        datetime created_at
    }
    SHOWTIMES {
        int id PK
        int movie_id FK
        datetime start_time
        string room_name
        datetime created_at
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
        datetime created_at
    }
    BOOKING_SEATS {
        int id PK
        int booking_id FK
        int showtime_id FK
        int seat_id FK
    }
```

## Bảng và constraint

| Bảng | Primary key | Foreign key | Constraint / mục đích |
| --- | --- | --- | --- |
| `users` | `id` | — | `email` unique: một account cho mỗi email. Chỉ lưu Argon2 password hash. Trường `role` ('user' / 'admin') xác định quyền hạn. |
| `movies` | `id` | — | Movie catalogue. Cột `poster_url` lưu URL/đường dẫn ảnh bìa của phim. |
| `showtimes` | `id` | `movie_id → movies.id` | Một screening thuộc về một movie và có room name. |
| `seats` | `id` | — | `UNIQUE(room_name, row, number)` ngăn hai physical seat có cùng label trong một room. |
| `bookings` | `id` | `user_id → users.id`, `showtime_id → showtimes.id` | Lưu confirmed hoặc cancelled booking. |
| `booking_seats` | `id` | `booking_id → bookings.id`, `showtime_id → showtimes.id`, `seat_id → seats.id` | `UNIQUE(showtime_id, seat_id)` ngăn một seat được allocate hai lần trong cùng screening. |
| `booking_idempotency` | `(user_id, key)` | `user_id → users.id`, `booking_id → bookings.id` | Giữ dấu vân tay yêu cầu và bản chụp phản hồi tạo đơn thành công. |

Migration `0004_booking_idempotency` thêm bảng riêng. API ghi key, booking, ghế và bản chụp trong cùng một transaction. PostgreSQL điều phối yêu cầu cùng key qua khóa chính ghép. Yêu cầu thua đọc lại bản ghi đã commit bằng một câu SELECT riêng ở mức cô lập READ COMMITTED.

Migration `0005_seat_holds` thêm `seat_holds` và `seat_hold_items`. Booking đã xác nhận có quan hệ duy nhất với lượt giữ đã dùng. Các thao tác giữ, nhả, xác nhận, đặt trực tiếp và thay đổi suất dùng khóa hàng PostgreSQL trên cùng suất chiếu. Hạn được so với thời gian database sau khi lấy khóa. Lượt hết hạn tự ngừng chiếm ghế qua điều kiện truy vấn; bản ghi vẫn có thể đọc để xác định trạng thái. Sơ đồ ghế lấy ghế giữ và ghế đã bán trong một truy vấn để tránh hiển thị ghế trống sai lúc một lượt giữ chuyển thành booking.

Khi triển khai, chạy migration trước và cập nhật đồng nhất mọi backend worker trước khi phục vụ giao diện giữ ghế. Worker cũ chưa kiểm tra lượt giữ khi đặt trực tiếp. Cách khóa theo suất cho phép các suất khác chạy song song, nhưng các lượt ghi trong cùng suất phải chờ nhau.

Bản ghi được giữ lâu dài. Theo dõi kích thước bảng và index trước khi mở rộng sử dụng. Khi triển khai, chạy migration trước, cập nhật toàn bộ worker rồi mới để client dựa vào cơ chế gửi lại. Nếu cần hạ phiên bản, giữ bảng và điều hướng hoặc chặn request có key trước khi quay về backend cũ.

## Vì sao booking unique constraint quan trọng

Availability check bằng Python chỉ là một snapshot. Hai transaction đều có thể thấy một seat available trước khi một transaction ghi dữ liệu. `UNIQUE(showtime_id, seat_id)` của PostgreSQL xử lý conflict tại thời điểm write: tối đa chỉ một `booking_seats` insert được commit. Transaction còn lại phát sinh integrity error; repository chuyển thành `SeatAlreadyBookedError`; API trả `409 Conflict`.

## Indexes

| Index | Query được hỗ trợ | Lý do |
| --- | --- | --- |
| `ix_users_email` | Login và duplicate-email lookup | Email được tìm khi login/registration. Unique constraint cũng bảo vệ correctness. |
| `ix_showtimes_movie_id`, `ix_showtimes_start_time`, `ix_showtimes_movie_id_start_time` | `GET /showtimes?movie_id=&date=` | Hỗ trợ filter theo movie, date range và tổ hợp phổ biến của chúng. |
| `ix_showtimes_room_name` | Lấy seat của room / administration query | Lookup trực tiếp theo room name. |
| `ix_bookings_user_id` | `GET /bookings/me` | Liệt kê booking history của user không cần scan toàn bộ bookings. |
| `ix_bookings_showtime_id` | Screening-level booking query | Hỗ trợ cinema administration feature về sau. |
| `ix_booking_seats_booking_id` | Xóa theo booking khi cancellation | Giải phóng allocation của booking hiệu quả. |
| `ix_booking_seats_showtime_id`, `ix_booking_seats_seat_id` | Seat availability và allocation inspection | Tìm allocation theo showtime hoặc physical seat. Unique pair vẫn bảo đảm correctness. |

Indexes được giới hạn theo access path đã biết; Phase 1 không thêm speculative index.

---

> Trở về trang chính: [README.md](../README.md) | Xem mục lục tài liệu: [docs/README.md](./README.md)

