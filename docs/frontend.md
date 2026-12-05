# Tài liệu Ứng dụng Giao diện (Frontend Architecture & Guide)

Ứng dụng Frontend của **Cinema Booking System** là một Single Page Application (SPA) được xây dựng bằng **React 19**, **Vite 7** và **TypeScript**, cung cấp luồng đặt vé xem phim theo cơ chế giữ ghế tạm thời và cổng quản trị cho Admin.

## Ranh giới giữa frontend và backend

Các trang React điều phối thao tác và hiển thị trạng thái. Module `src/api/` đóng gói hợp đồng REST qua Axios, còn `AuthContext` cung cấp thông tin phiên đăng nhập cho định tuyến. Vai trò trên frontend phục vụ điều hướng và hiển thị. FastAPI kiểm tra quyền và quyết định trạng thái ghế, giá vé, việc xác nhận và hủy đơn. [Sơ đồ thành phần](./architecture.md#4-góc-nhìn-thành-phần-và-phụ-thuộc) · [Hợp đồng REST](./api.md)

---

## 🛠️ Ngăn xếp công nghệ (Tech Stack)

- **Framework & Core:** React 19 (`react` `^19.1.0`), TypeScript (`^5.8.3`), Vite (`^7.0.0`).
- **Routing:** React Router DOM v7 (`react-router-dom` `^7.6.2`) với route công khai, `ProtectedRoute` (khách hàng / người dùng đã đăng nhập) và `AdminRoute` (chỉ Admin).
- **HTTP Client:** Axios (`^1.10.0`) với request & response interceptors tự động quản lý Bearer Token.
- **Biểu tượng (Icons):** Lucide React (`^1.48.0`).
- **Kiểm thử (Testing):** Vitest (`^3.2.7`), `jsdom`, `@testing-library/react` và `@testing-library/jest-dom`.
- **Styling:** CSS thuần thiết kế Responsive thích ứng máy tính và điện thoại.
- **Containerization:** Docker đa tầng kết hợp với Nginx Alpine phục vụ static bundle.

---

## 📂 Cấu trúc thư mục

```text
frontend/
├── src/
│   ├── api/                        # Tầng giao tiếp HTTP qua Axios
│   │   ├── axios.ts                # Axios instance, cấu hình BaseURL & Interceptors
│   │   ├── retry.ts                # Chính sách Retry (exponential backoff, jitter & Retry-After)
│   │   ├── analyticsApi.ts         # Lấy số liệu thống kê cho Admin Dashboard
│   │   ├── authApi.ts              # Đăng ký, đăng nhập & lấy thông tin tài khoản
│   │   ├── bookingApi.ts           # Đặt vé trực tiếp (gửi Idempotency-Key), xem vé & hủy vé
│   │   ├── errors.ts               # Chuẩn hóa mã lỗi (429 rate_limit_exceeded, 503 booking_overloaded, idempotency, 409...)
│   │   ├── movieApi.ts             # CRUD phim & upload poster
│   │   ├── seatHoldApi.ts          # Giữ ghế tạm thời, kiểm tra hold đang hoạt động, xác nhận & nhả ghế
│   │   └── showtimeApi.ts          # CRUD suất chiếu & lấy sơ đồ ghế thời gian thực
│   ├── components/                 # Các UI components tái sử dụng
│   │   ├── BookingTicketModal.tsx  # Modal vé điện tử sau khi đặt thành công
│   │   ├── ConfirmModal.tsx        # Modal xác nhận các thao tác xóa / hủy
│   │   ├── ErrorMessage.tsx        # Hiển thị thông báo lỗi kèm nút thử lại
│   │   ├── Loading.tsx             # Trạng thái đang tải dữ liệu
│   │   ├── MovieCard.tsx           # Card hiển thị poster, tên và thời lượng phim
│   │   ├── Navbar.tsx              # Thanh điều hướng trên cùng theo trạng thái đăng nhập & vai trò
│   │   └── SeatButton.tsx          # Nút hiển thị trạng thái ghế (AVAILABLE, HELD, BOOKED, đang chọn)
│   ├── context/                    # Quản lý State toàn cục
│   │   └── AuthContext.tsx         # Cung cấp token, thông tin user, login & logout
│   ├── pages/                      # Các trang giao diện chính
│   │   ├── AdminDashboardPage.tsx  # Bảng điều khiển thống kê doanh thu, lấp đầy & vé gần đây
│   │   ├── CreateMoviePage.tsx     # Trang tạo mới phim (Admin)
│   │   ├── EditMoviePage.tsx       # Trang chỉnh sửa thông tin phim (Admin)
│   │   ├── LoginPage.tsx           # Trang đăng nhập
│   │   ├── MovieDetailPage.tsx     # Chi tiết phim, lịch suất chiếu & quản lý suất chiếu (Admin)
│   │   ├── MoviesPage.tsx          # Danh mục phim đang chiếu
│   │   ├── MyBookingsPage.tsx      # Danh sách vé của tôi & nút hủy vé
│   │   ├── NotFoundPage.tsx        # Trang 404
│   │   ├── RegisterPage.tsx        # Trang đăng ký tài khoản
│   │   └── ShowtimeSeatsPage.tsx   # Sơ đồ chọn ghế, đếm ngược giữ ghế & chế độ giám sát (Admin)
│   ├── routes/
│   │   ├── AdminRoute.tsx          # Guard chỉ cho phép tài khoản có vai trò admin
│   │   └── ProtectedRoute.tsx      # Guard bảo vệ các trang yêu cầu đăng nhập
│   ├── test/
│   │   └── setup.ts                # Cấu hình môi trường kiểm thử Vitest & jest-dom
│   ├── types/                      # TypeScript interfaces (analytics, auth, booking, movie, showtime)
│   ├── utils/                      # Tiện ích (date.ts, movieMeta.ts)
│   ├── App.tsx                     # Component gốc và cấu hình React Router v7
│   ├── main.tsx                    # Entrypoint gắn React vào DOM
│   ├── styles.css                  # Toàn bộ CSS hệ thống giao diện
│   └── vite-env.d.ts               # Định nghĩa type cho biến môi trường Vite
├── index.html
├── nginx.conf                      # Cấu hình Nginx phục vụ SPA trong Docker
├── package.json
├── package-lock.json
├── tsconfig.json
├── vite.config.ts
└── vitest.config.ts
```

---

## 🧭 Phân quyền định tuyến (Routes)

Được định nghĩa tại `frontend/src/App.tsx`:

- **Công khai (Public):**
  - `/` (chuyển hướng sang `/movies`)
  - `/movies`, `/movies/:movieId`
  - `/login`, `/register`
  - `*` (`NotFoundPage`)
- **Yêu cầu đăng nhập (`ProtectedRoute`):**
  - `/showtimes/:showtimeId/seats` (`ShowtimeSeatsPage`)
  - `/my-bookings` (`MyBookingsPage`)
- **Chỉ dành cho Quản trị viên (`AdminRoute`):**
  - `/admin/dashboard` (`AdminDashboardPage`)
  - `/admin/movies/new` (`CreateMoviePage`)
  - `/admin/movies/:movieId/edit` (`EditMoviePage`)

---

## 🔑 Cơ chế xác thực & Axios Interceptors

1. **Quản lý Token (`frontend/src/api/axios.ts` & `AuthContext.tsx`):**
   - Access token được lưu trong `localStorage` dưới khóa `cinema_access_token` (`TOKEN_STORAGE_KEY`) cùng thông tin người dùng (`cinema_user_email`, `cinema_user_role`, `cinema_user_name`).
   - Trạng thái đăng nhập và vai trò (`user` hoặc `admin`) được cung cấp toàn cục qua `AuthContext`. Context có thể đồng bộ thông tin tài khoản qua `/auth/me`.

2. **Request Interceptor:**
   - Mọi request đi qua Axios instance trong `axios.ts` tự động gắn header:
     ```http
     Authorization: Bearer <access_token>
     ```

3. **Response Interceptors (`retry.ts` & `axios.ts`):**
   - **Retry Interceptor (`retry.ts`)** thử lại tối đa hai lần khi gặp lỗi mạng hoặc HTTP `429`/`502`/`503`/`504`. Các thao tác đủ điều kiện gồm `GET`/`HEAD`/`OPTIONS`/`PUT`/`DELETE`, `POST /bookings` có `Idempotency-Key` và `POST /seat-holds/{id}/confirm`. Interceptor chờ đúng `Retry-After` trong ngân sách 5 giây và chuyển lỗi về giao diện nếu thời gian chờ dài hơn. Khi thiếu header, interceptor dùng exponential backoff có jitter. Nếu mất phản hồi lúc tạo lượt giữ, giao diện cho phép đọc lại trạng thái trước khi gửi thao tác mới.
   - **Auth Interceptor (`axios.ts`):** Khi nhận `401 Unauthorized` (trừ yêu cầu gửi tới `/auth/login`), interceptor tự động xóa `cinema_access_token` và thông tin phiên khỏi `localStorage`, rồi điều hướng về `/login` nếu chưa ở sẵn trang đăng nhập.

---

## 🎟️ Luồng đặt vé & Giao diện Quản trị

### Luồng khách hàng (Customer Flow)

```text
Xem danh sách Phim (MoviesPage)
        ↓
Xem chi tiết phim & chọn ngày / suất chiếu sắp tới (MovieDetailPage)
        ↓
[Yêu cầu đăng nhập qua ProtectedRoute]
        ↓
Chọn ghế & giữ ghế tạm thời (ShowtimeSeatsPage → POST /seat-holds)
  ├── Giữ thành công (200/201): Đếm ngược thời gian giữ ghế, cho phép đổi ghế (DELETE /seat-holds/{id})
  ├── Ghế vừa bị người khác giữ/đặt (seats_unavailable): Tải lại sơ đồ ghế và báo chọn lại
  └── Mất phản hồi: Kiểm tra lượt giữ hiện tại trước khi gửi lại
        ↓
Xác nhận đặt vé (POST /seat-holds/{id}/confirm)
  ├── Thành công (200/201): Hiển thị BookingTicketModal
  └── Mất kết nối / timeout: Kiểm tra chính lượt giữ qua GET /seat-holds/{id}
        ↓
Xem lịch sử & hủy vé (MyBookingsPage)
```

- **Xử lý lỗi, Idempotency & Quy tắc đồng bộ từ Backend:**
  - `ShowtimeSeatsPage` lưu `hold_id` trong `sessionStorage` theo tài khoản và suất chiếu để khôi phục sau khi tải lại trang. Nếu lần giữ đầu chưa trả ID, trang có thể tìm lượt còn hiệu lực qua `GET /seat-holds/active`. Đồng hồ đếm ngược hiển thị theo `expires_at` và server xác nhận hạn giữ tại thời điểm xử lý giao dịch.
  - `errors.ts` ánh xạ mã lỗi backend (`booking_overloaded`, `idempotency_key_conflict`, `invalid_idempotency_key`) và các mã HTTP phổ biến (`400`, `401`, `404`, `409`, `422`, `500`, `503`) sang thông báo tiếng Việt thân thiện.
  - `bookingApi.ts` cung cấp hàm đặt trực tiếp với `Idempotency-Key` tuỳ chọn do caller truyền vào hoặc do hàm sinh. Màn hình chọn ghế xác nhận theo `hold_id`. Giới hạn tải `booking_overloaded` ở FastAPI áp dụng cho `POST /bookings` trực tiếp.
  - `showtimeApi.ts` cung cấp `getRooms()` (`GET /rooms`) để `CreateMoviePage`, `MovieDetailPage` và `AdminDashboardPage` tải danh sách phòng động; `SeatButton` và `ShowtimeSeatsPage` ưu tiên sử dụng `seat_type` và `price` từ `GET /showtimes/{id}/seats`.
  - `MyBookingsPage` chỉ gọi 1 request `GET /bookings/me` (đã bao gồm thông tin phim, suất chiếu, nhãn ghế, tổng tiền kể cả đơn đã hủy) và vô hiệu hóa nút hủy khi suất chiếu đã bắt đầu.
  - `movieMeta.ts` cung cấp `resolveAssetUrl()` dùng chung cho poster `/static/uploads/...` trên các trang khách hàng lẫn Admin (`EditMoviePage`, `AdminDashboardPage`).

### Luồng quản trị viên (Admin Flow)
- Sau khi đăng nhập qua `LoginPage`, Admin được điều hướng thống nhất về `/admin/dashboard` (`AdminDashboardPage`), khách hàng về `/movies` (trừ khi có `state.from`).
- Hỗ trợ tạo/sửa/xóa phim (`CreateMoviePage`, `EditMoviePage`, upload poster qua `POST /movies/upload-image`) và quản lý suất chiếu trực tiếp trên `MovieDetailPage`; nếu tạo phim thành công nhưng tạo suất chiếu đầu tiên lỗi, thông báo lỗi được truyền qua router state để hiển thị rõ trên `MovieDetailPage`.
- Trên `ShowtimeSeatsPage`, tài khoản `admin` chỉ hiển thị chế độ giám sát sơ đồ ghế (không thực hiện giữ/đặt vé).

---

## 🚀 Hướng dẫn khởi chạy & Kiểm thử Frontend

### 1. Chạy ở môi trường phát triển (Dev Mode)

Yêu cầu Node.js 20 trở lên.

```bash
cd frontend

# Tạo file cấu hình môi trường
cp .env.example .env

# Cài đặt gói phụ thuộc
npm ci

# Khởi chạy Vite dev server với Hot Reload
npm run dev
```

Ứng dụng chạy tại **<http://localhost:5173>**, trỏ API qua biến môi trường:
```env
VITE_API_BASE_URL=http://localhost:8000
```

### 2. Chạy Unit Test & Kiểm tra TypeScript / Build

```bash
# Chạy toàn bộ unit test với Vitest
npm test

# Kiểm tra TypeScript (tsc --noEmit) và đóng gói Production vào thư mục dist/
npm run build
```

### 3. Phục vụ qua Nginx Gateway

Frontend chạy trong container Nginx bằng `frontend/nginx.conf`:
- Lắng nghe cổng `5173`.
- Hỗ trợ định tuyến SPA với directive `try_files $uri $uri/ /index.html;`, cache bất biến cho `/assets/`.
- Chuyển tiếp nguyên đường dẫn `/api/*` và `/static/*` tới FastAPI qua loopback dùng chung với container API. Nginx cũng xử lý gzip, giới hạn body `15m` và security headers tại biên.
- Trong Docker Compose, `VITE_API_BASE_URL` mặc định là `/api` (giao tiếp same-origin qua Nginx Gateway). Khi chạy `npm run dev` cục bộ, `vite.config.ts` cũng hỗ trợ proxy `/api` và `/static` nếu cấu hình `/api`.

---

> Trở về trang chính: [README.md](../README.md) | Xem mục lục tài liệu: [docs/README.md](./README.md)
