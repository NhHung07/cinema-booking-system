# Kiến trúc hệ thống Cinema Booking System

## 1. Bối cảnh và phạm vi

Người dùng xem phim, chọn suất, giữ ghế và xác nhận hoặc hủy vé của mình. Quản trị viên quản lý phim, lịch chiếu và xem thống kê. Khi nhiều khách chọn cùng một ghế, hệ thống phải duy trì tính đúng đắn của giao dịch ngay cả khi API chạy nhiều worker. Khi khách mất phản hồi sau khi gửi yêu cầu, họ cần biết giao dịch đã thành công hay có thể thực hiện lại.

Đây là ứng dụng web client–server với **một backend phân tầng theo Clean Architecture**. Mỗi worker chạy cùng mã FastAPI và dùng chung PostgreSQL. Các chức năng đặt vé, giữ ghế, danh mục, tài khoản và thống kê nằm trong các module của backend. Xác nhận vé ghi nhận đơn và giá vé trong hệ thống. Thanh toán, gửi thông báo và triển khai đa máy nằm ngoài phạm vi bản hiện tại.

## 2. Yêu cầu ảnh hưởng đến kiến trúc

| Thuộc tính chất lượng | Tình huống cần xử lý | Kết quả có thể kiểm tra |
| --- | --- | --- |
| Tính nhất quán | Hai khách trên hai worker cùng tranh một ghế hoặc một nhóm ghế giao nhau. | Tối đa một đơn chiếm từng cặp suất–ghế. Thao tác đặt nhiều ghế thành công toàn bộ hoặc rollback toàn bộ. |
| Khả năng phục hồi | Client mất phản hồi sau khi cơ sở dữ liệu đã commit. | Gửi lại cùng key trên API đặt trực tiếp hoặc kiểm tra cùng mã giữ ghế trả đúng đơn đã tạo. |
| Hiệu năng | Nhiều khách đọc lặp danh mục trong khi các khách khác đang đặt vé. | Đo p95, số truy vấn SQL, số phản hồi/giây và số vé thành công/giây. Các ngưỡng p95 dùng trong bài đánh giá được nêu ở tài liệu Pha 2. |
| Khả năng vận hành | PostgreSQL ngừng trả lời hoặc worker đang xử lý hết suất nhận yêu cầu đặt trực tiếp. | `/ready` báo `503` khi kiểm tra PostgreSQL thất bại. Khi giới hạn tải được bật, `POST /bookings` trả `503 booking_overloaded` và `Retry-After: 1` nếu worker đã đạt giới hạn. |
| Bảo mật | Khách thử truy cập trang quản trị hoặc sửa vé của tài khoản khác. | Backend kiểm tra vai trò và quyền sở hữu trên tài nguyên tương ứng. Token thiếu hoặc không hợp lệ trả `401`. |

Bằng chứng kiểm chứng nằm trong [kiểm thử API](../tests/integration/test_api.py), [kiểm thử giữ ghế](../tests/integration/test_seat_holds.py), [kiểm thử PostgreSQL](../tests/phase2/test_postgres.py) và [đánh giá Pha 2](./phase2-evaluation.md).

## 3. Góc nhìn triển khai

```mermaid
flowchart LR
    Browser["Trình duyệt<br/>Người dùng và quản trị viên"]
    subgraph Compose["Docker Compose mặc định"]
        Nginx["Nginx Gateway :5173<br/>Static SPA · /api/* · /static/*"]
        API["Uvicorn / FastAPI :8000"]
        PG[("PostgreSQL 16")]
        Redis[("Redis 7")]
        Upload[("Thư mục poster")]
    end

    Browser -->|SPA · /api/* · /static/*| Nginx
    Nginx -->|Proxy qua loopback /api/* và /static/*| API
    API -->|SQL / giao dịch| PG
    API -->|Lưu và phục vụ ảnh| Upload
    API -.->|Cache-Aside · Rate Limit| Redis
```

React và TypeScript chạy trong trình duyệt. Nginx phục vụ bản dựng Vite trên cổng `5173` và chuyển tiếp `/api/*` và `/static/*` tới FastAPI qua loopback dùng chung. Nó xử lý nén gzip, giới hạn upload `15m` và gắn security headers. FastAPI dùng tiền tố `/api` khi tạo URL cho Swagger, OpenAPI và các phản hồi chuyển hướng qua gateway. Axios dùng `VITE_API_BASE_URL`, mặc định là `/api` trong Compose hoặc `http://localhost:8000` khi phát triển cục bộ. PostgreSQL giữ dữ liệu giao dịch, Redis phục vụ cache danh mục và chia sẻ bộ đếm tần suất giữa các worker, còn poster tải lên nằm ở `static/uploads`. Alembic chạy trước khi Uvicorn khởi động. [Cấu hình triển khai](../docker-compose.yml) · [Khởi động API](../Dockerfile) · [Cấu hình Nginx](../frontend/nginx.conf) · [Hướng dẫn chạy](./setup.md)

## 4. Góc nhìn thành phần và phụ thuộc

```mermaid
flowchart TB
    API["FastAPI routes và dependency injection<br/>app/api · app/main.py"]
    App["Use case và DTO Pydantic<br/>app/application"]
    Domain["Thực thể, giá vé, lịch chiếu<br/>app/domain"]
    Contracts["Repository · Unit of Work<br/>app/domain/repositories"]
    CachePort["CatalogCache<br/>app/application/ports"]
    SQL["SQLAlchemy repositories và Unit of Work"]
    Redis["RedisCatalogCache"]

    API -->|Gọi use case| App
    API -->|Khởi tạo adapter| SQL
    App -->|Dùng quy tắc| Domain
    App --> Contracts
    App --> CachePort
    SQL -.->|Hiện thực| Contracts
    Redis -.->|Hiện thực| CachePort
```

| Thành phần | Trách nhiệm |
| --- | --- |
| API | Nhận HTTP, kiểm tra request, xác thực JWT, phân quyền và ánh xạ lỗi nghiệp vụ thành mã HTTP. |
| Application | Điều phối các use case trong `AuthService`, `CatalogService`, `SeatHoldService`, `BookingService` và `AnalyticsService`. |
| Domain | Định nghĩa thực thể, quy tắc tính giá và phát hiện trùng lịch, cùng các hợp đồng repository và giao dịch. |
| Infrastructure | Hiện thực hợp đồng bằng SQLAlchemy và Redis. Quản lý session, connection pool và thu thập metrics. |

Repository định nghĩa cách use case truy cập dữ liệu. Unit of Work gom các thao tác ghi của một use case vào một giao dịch. Composition root cung cấp hiện thực SQLAlchemy hoặc adapter cache qua các hợp đồng tương ứng. Thiết kế này cho phép kiểm thử use case bằng repository giả. [Dependency injection](../app/api/dependencies.py) · [Unit of Work](../app/domain/repositories/unit_of_work.py) · [Kiểm thử nghiệp vụ đặt vé](../tests/unit/test_booking_service.py)

## 5. Luồng giữ ghế và tạo vé

```mermaid
sequenceDiagram
    participant UI as React
    participant API as FastAPI
    participant DB as PostgreSQL

    UI->>API: GET /showtimes/{id}/seats
    API->>DB: Đọc ghế đã giữ và đã đặt
    API-->>UI: AVAILABLE, HELD hoặc BOOKED
    UI->>API: POST /seat-holds
    API->>DB: Khóa suất, chủ lượt giữ và các ghế
    alt Ghế có thể giữ
        API->>DB: Lưu lượt giữ và hạn giữ
        API-->>UI: hold_id và expires_at
        UI->>API: POST /seat-holds/{id}/confirm
        API->>DB: Khóa và kiểm tra lại lượt giữ
        alt Lượt giữ còn hiệu lực
            API->>DB: Ghi đơn, ghế và xác nhận trong một giao dịch
            API-->>UI: 201 và booking_id
        else Lượt giữ đã được xác nhận
            API-->>UI: 200 và booking_id đã có
        else Lượt giữ hết hạn hoặc đã nhả
            API-->>UI: 409 Conflict
        end
    else Ghế đã bị giữ hoặc đặt
        API-->>UI: 409 Conflict
    end
```

Mặc định một khách giữ tối đa sáu ghế trong năm phút, giới hạn thêm bởi giờ bắt đầu suất chiếu. Khi xác nhận bị mất phản hồi, giao diện có thể đọc lại bằng `hold_id`. Gửi lại xác nhận cho một lượt đã thành công trả `200` cùng mã đơn. API đặt trực tiếp `POST /bookings` dùng `Idempotency-Key` tuỳ chọn. Khi chủ vé hủy trước giờ chiếu, hệ thống giải phóng ghế trong cùng giao dịch chuyển đơn sang `CANCELLED`. Bản chụp nhãn ghế, số lượng và tổng tiền phục vụ lịch sử. [Nghiệp vụ giữ ghế](../app/application/services/seat_hold_service.py) · [Hợp đồng REST](./api.md#5-đặt-vé--quản-lý-vé-bookings) · [Mô hình dữ liệu](./database.md)

## 6. Cloud design patterns đối chiếu học liệu

Dự án áp dụng **Cache-Aside**, **Circuit Breaker**, **Health Endpoint Monitoring**, **Throttling**, **Retry**, **Gateway Routing** và **Gateway Offloading**. Giới hạn tần suất ở phía server và phục vụ nội dung tĩnh bằng Nginx bổ sung hai cơ chế vận hành cho cấu hình Compose. [Cloud design patterns](https://learn.microsoft.com/en-us/azure/architecture/patterns/)

| Pattern | Vấn đề trong dự án | Hiện thực và đánh đổi |
| --- | --- | --- |
| **Cache-Aside** | Danh mục phim và suất chiếu có nhiều lượt đọc lặp. | `CatalogService` đọc Redis trước. Khi thiếu dữ liệu hoặc lỗi cache, service đọc PostgreSQL rồi thử đưa kết quả vào cache. Các thao tác cập nhật liên quan xóa mục cache sau khi commit. TTL mặc định 120 giây. Trạng thái ghế và đơn vé đi qua PostgreSQL. [Microsoft Learn](https://learn.microsoft.com/en-us/azure/architecture/patterns/cache-aside) · [CatalogService](../app/application/services/catalog_service.py) |
| **Circuit Breaker** | Sự cố Redis có thể làm chậm yêu cầu đọc danh mục và kiểm tra tần suất. | Cache và bộ giới hạn tần suất có mạch riêng trên mỗi worker. Mặc định, sau 5 lần gọi Redis thất bại liên tiếp, mạch mở trong 15 giây. Cache đọc dự phòng từ PostgreSQL và bộ giới hạn cho phép request đi tiếp. Sau thời gian chờ, chỉ một yêu cầu thăm dò được cấp phép. Kết quả của yêu cầu đó quyết định mạch đóng hay mở lại. [Microsoft Learn](https://learn.microsoft.com/en-us/azure/architecture/patterns/circuit-breaker) · [CircuitBreaker](../app/infrastructure/cache/circuit_breaker.py) |
| **Health Endpoint Monitoring** | Một tiến trình vẫn trả HTTP dù kết nối PostgreSQL đã hỏng. | `/health` kiểm tra API còn phản hồi, `/ready` chạy `SELECT 1` trên PostgreSQL. Compose kiểm tra `/ready` định kỳ để xác định trạng thái healthy và dùng tín hiệu đó trong thứ tự khởi động; Nginx cũng có `/gateway-health`. Readiness phản ánh khả năng kết nối DB và phát sinh một truy vấn mỗi lần probe. [Microsoft Learn](https://learn.microsoft.com/en-us/azure/architecture/patterns/health-endpoint-monitoring) · [Endpoints](../app/main.py) · [Probe Compose](../docker-compose.yml) |
| **Throttling theo số yêu cầu đồng thời** | Một đợt `POST /bookings` có thể làm đầy pool hoặc tăng tranh chấp khóa. | `BookingAdmissionMiddleware` giới hạn số yêu cầu đang xử lý đồng thời trên **mỗi worker** và từ chối sớm với `503` (`Retry-After: 1`). `BOOKING_MAX_IN_FLIGHT_PER_WORKER=0` tắt cơ chế theo mặc định. Quyết định bật cần cân bằng p95 và khả năng nhận đơn với tỷ lệ yêu cầu bị từ chối. [Microsoft Learn](https://learn.microsoft.com/en-us/azure/architecture/patterns/throttling) · [Middleware](../app/api/booking_admission.py) · [Kết quả đo](./phase2-evaluation.md#bằng-chứng-và-kết-quả-đánh-giá) |
| **Giới hạn tần suất phía server** | Kiểm soát số yêu cầu đến API theo IP hoặc tài khoản qua nhiều worker. | Lua trên Redis cập nhật bộ đếm theo cửa sổ trượt và trả `429` kèm `Retry-After` khi hết hạn mức. Nhóm xác thực đếm theo IP, nhóm đặt vé và đọc ưu tiên `user_id` từ JWT hợp lệ. Nginx ghi đè `X-Forwarded-For` bằng địa chỉ kết nối và Uvicorn chỉ nhận header proxy từ loopback. Azure mô tả Rate Limiting cho chiều gửi request đến dịch vụ có giới hạn riêng. [RateLimitMiddleware](../app/api/rate_limit.py) · [Microsoft Learn](https://learn.microsoft.com/en-us/azure/architecture/patterns/rate-limiting-pattern) |
| **Retry** | Lỗi mạng tạm thời hoặc quá tải làm gián đoạn yêu cầu có thể gửi lại an toàn. | Axios thử lại tối đa 2 lần với lỗi mạng hoặc HTTP `429`/`502`/`503`/`504`. Axios chờ đúng `Retry-After` nếu thời gian chờ tối đa 5 giây và trả lỗi về giao diện nếu vượt mức đó. Khi thiếu header, Axios dùng exponential backoff với jitter. Retry áp dụng cho `GET`/`HEAD`/`OPTIONS`/`PUT`/`DELETE`, đặt vé trực tiếp có key và xác nhận theo `hold_id`. Khi chưa biết kết quả tạo lượt giữ, người dùng kiểm tra trạng thái trước khi tạo lại. [Microsoft Learn](https://learn.microsoft.com/en-us/azure/architecture/patterns/retry) · [Retry](../frontend/src/api/retry.ts) |
| **Gateway Routing & Gateway Offloading** | Phục vụ SPA và API từ cùng origin, đồng thời xử lý nén, kích thước upload và security headers tại biên. | Nginx chuyển tiếp nguyên đường dẫn `/api/*` và `/static/*` qua loopback tới FastAPI. Swagger lấy schema ở `/api/openapi.json`. Nginx xử lý gzip, giới hạn body `15m` và các header bảo mật. [Gateway Routing](https://learn.microsoft.com/en-us/azure/architecture/patterns/gateway-routing) · [Gateway Offloading](https://learn.microsoft.com/en-us/azure/architecture/patterns/gateway-offloading) · [Cấu hình Nginx](../frontend/nginx.conf) |
| **Phục vụ nội dung tĩnh bằng Nginx** | Đưa việc phục vụ HTML, JavaScript và CSS ra khỏi worker FastAPI. | Nginx phục vụ bản dựng Vite với `immutable` cho `/assets/` và `no-store` cho `index.html`. Pattern Static Content Hosting của Azure dùng dịch vụ lưu trữ đám mây để phân phối trực tiếp. [Frontend Dockerfile](../frontend/Dockerfile) · [Microsoft Learn](https://learn.microsoft.com/en-us/azure/architecture/patterns/static-content-hosting) |

## 7. Các quyết định kiến trúc (ADR)

### ADR-01 — Một backend phân tầng, một nguồn dữ liệu giao dịch

- **Bối cảnh.** Phạm vi bài tập dùng một API phục vụ cả khách và quản trị viên. Các thao tác giữ, xác nhận và hủy cùng sửa dữ liệu đặt vé.
- **Quyết định.** Tổ chức nghiệp vụ thành module và dùng một PostgreSQL với Repository và Unit of Work. Khi xác nhận, đơn, ghế và trạng thái lượt giữ được commit cùng nhau.
- **Phương án và hệ quả.** Tách thành các dịch vụ sở hữu database riêng sẽ cần điều phối nhất quán liên dịch vụ. Saga là một lựa chọn khi xuất hiện ranh giới giao dịch phân tán. Phương án hiện tại đơn giản hóa triển khai và tính nhất quán. Tất cả worker vẫn chia sẻ năng lực và sự cố của PostgreSQL. [Saga](https://learn.microsoft.com/en-us/azure/architecture/patterns/saga) · [SQLAlchemy Unit of Work](../app/infrastructure/repositories/sqlalchemy_unit_of_work.py)

### ADR-02 — Cơ sở dữ liệu quyết định quyền chiếm ghế

- **Bối cảnh.** Sơ đồ ghế người dùng đang nhìn có thể cũ khi hai yêu cầu đến gần nhau.
- **Quyết định.** Kiểm tra lại trong giao dịch, dùng khóa hàng trên suất chiếu và advisory lock theo chủ lượt giữ hoặc cặp suất–ghế khi cần. Ràng buộc duy nhất tại `booking_seats` bảo vệ trạng thái đã đặt.
- **Phương án và hệ quả.** Khóa độc quyền cả suất dễ điều phối nhưng buộc các giao dịch chọn ghế rời nhau chờ nhau. Khóa theo ghế cho phép các nhóm ghế rời nhau tiến hành đồng thời và cần thứ tự lấy khóa nhất quán. Chi phí chờ cần đo riêng ở kịch bản tranh cùng ghế. [Repository giữ ghế](../app/infrastructure/repositories/sqlalchemy_seat_hold_repository.py) · [Kịch bản H1–H3](./phase2-evaluation.md#so-sánh-khóa-theo-suất-và-khóa-theo-ghế)

### ADR-03 — Chỉ cache danh mục có thể chịu độ trễ cập nhật

- **Bối cảnh.** Truy vấn lặp tạo tải cho PostgreSQL. Danh mục có thể chịu khoảng trễ cập nhật ngắn, còn quyền chiếm ghế phải đúng tại thời điểm ghi.
- **Quyết định.** Dùng Cache-Aside cho danh mục khi bật cấu hình. Đọc trạng thái ghế từ PostgreSQL và kiểm tra lại khi ghi.
- **Phương án và hệ quả.** Cấu hình đọc thẳng PostgreSQL ít phụ thuộc hơn và là đối chứng A/C. So sánh B/A và D/C giúp đánh giá lợi ích của Redis theo từng loại tải. [Kết quả Cache-Aside](./phase2-evaluation.md#bằng-chứng-và-kết-quả-đánh-giá)

### ADR-04 — Từ chối sớm khi API đặt vé trực tiếp quá tải

- **Bối cảnh.** Khi pool hoặc cơ sở dữ liệu bão hòa, chờ lâu làm tăng độ trễ và số yêu cầu thất bại.
- **Quyết định.** Giữ hợp đồng HTTP đồng bộ và cung cấp giới hạn số yêu cầu đang xử lý trên mỗi worker. Mặc định vẫn tắt giới hạn.
- **Phương án và hệ quả.** Queue-Based Load Leveling có thể hấp thụ đợt tải, nhưng đưa thời gian chờ vào hàng đợi và cần hợp đồng trả trạng thái xử lý sau. Từ chối sớm giữ phản hồi ngắn khi quá tải và chuyển việc quyết định gửi lại sang client. Cần đọc số vé thành công cùng tỷ lệ từ chối trước khi chọn ngưỡng. [Queue-Based Load Leveling](https://learn.microsoft.com/en-us/azure/architecture/patterns/queue-based-load-leveling) · [Đánh giá D0/D1/D2](./phase2-evaluation.md#đánh-giá-kiến-trúc-luồng-đặt-vé-sau-pha-2)

## 8. Phạm vi bằng chứng

Kiểm thử API với SQLite xác nhận hợp đồng và các luồng chức năng. Kiểm thử PostgreSQL riêng xác nhận các tình huống có khóa, cạnh tranh giao dịch và gửi lại sau commit. Pha 2 lưu kết quả Kaggle CPU của ma trận A/B/C/D, đánh giá giới hạn tải và chi phí idempotency. Mỗi kết luận hiệu năng giới hạn trong phiên bản mã, môi trường và kịch bản đã đo. [Fixture tích hợp](../tests/integration/conftest.py) · [Kiểm thử PostgreSQL](../tests/phase2/test_postgres.py) · [Phương pháp và kết quả](./phase2-evaluation.md)

[Quay lại mục lục tài liệu](./README.md)
