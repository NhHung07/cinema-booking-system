# Đánh giá kiến trúc backend Pha 2 trên Kaggle CPU

## Pha 2 giải quyết bài toán gì?

Backend ban đầu đã xử lý đăng ký, đăng nhập, xem phim, xem suất chiếu, đặt vé và hủy vé. Backend được chia thành các tầng API, application, domain và infrastructure; PostgreSQL lưu dữ liệu và dùng ràng buộc duy nhất để ngăn hai đơn cùng chiếm một ghế của một suất chiếu.

Việc luồng nghiệp vụ chạy đúng chưa cho biết hệ thống xử lý được bao nhiêu yêu cầu, chậm ở đâu hoặc dùng bao nhiêu CPU/RAM. Pha 2 bổ sung hai phương án cải tiến có thể đo được:

1. **Cache danh mục bằng Redis:** giảm việc đọc lại cùng dữ liệu phim và suất chiếu từ PostgreSQL.
2. **Chạy hai worker API:** cho phép hai tiến trình backend cùng xử lý yêu cầu trên tài nguyên CPU được cấp.

Kết hợp hai lựa chọn này tạo ra bốn cấu hình A/B/C/D của cùng backend. So sánh B/A hoặc D/C kiểm tra tác động của Cache-Aside. So sánh C/A hoặc D/B kiểm tra tác động của số worker. [Quyết định chọn Cache-Aside](./architecture.md#adr-03--chỉ-cache-danh-mục-có-thể-chịu-độ-trễ-cập-nhật)

Mục tiêu là xác định phương án phù hợp với từng loại tải: xem danh mục, đặt các ghế khác nhau, tranh cùng một ghế và tải kết hợp đọc/ghi. Các đại lượng cần so sánh gồm tốc độ hoàn thành yêu cầu, độ trễ, lỗi, số truy vấn SQL và CPU/RAM.

Ma trận A/B/C/D cố định nghiệp vụ đặt trực tiếp, SQL, schema PostgreSQL và hợp đồng API của phiên bản được đo. Các profile sau dùng phiên bản và kịch bản tương ứng để đo riêng giới hạn tải, idempotency và khóa giữ ghế. [Profile thí nghiệm](../experiments/phase2/config.py)

## Thuật ngữ cần biết

| Thuật ngữ | Ý nghĩa trong hệ thống |
|---|---|
| Worker API | Một tiến trình Python chạy ứng dụng FastAPI qua Uvicorn. Hai worker cùng chạy mã backend và truy cập PostgreSQL chung. |
| Cache | Bản sao dữ liệu để đọc nhanh. Trong Pha 2, Redis chỉ giữ bản sao danh mục; PostgreSQL vẫn lưu dữ liệu chính. |
| Cache hit / miss | Hit: tìm thấy kết quả hợp lệ trong Redis. Miss: chưa có kết quả và phải đọc PostgreSQL. |
| Cache-aside | Ứng dụng tự kiểm tra cache; nếu thiếu thì đọc database, lưu kết quả vào cache và trả cho client. |
| TTL | Thời gian một bản ghi cache được phép tồn tại. TTL hiện tại là 120 giây. |
| Connection pool | Nhóm kết nối database được tái sử dụng. Mỗi worker có pool riêng, nên phải tính tổng kết nối của tất cả worker. |
| Throughput / RPS | Số yêu cầu hoàn thành mỗi giây. Khi đo đặt vé, số vé đặt thành công được thống kê riêng. |
| p95 latency | Mốc độ trễ mà 95% request trong nhóm có thời gian không vượt quá. Ví dụ, p95 = 300 ms nghĩa là 95% request mất tối đa khoảng 300 ms. |
| Concurrency | Số người dùng ảo hoạt động đồng thời. 100 người dùng đồng thời không đồng nghĩa 100 request mỗi giây. |
| Baseline | Cấu hình mốc để so sánh các phương án cải tiến. |
| Metrics | Các thông số đo hoặc đếm của hệ thống, chẳng hạn số request, độ trễ và số truy vấn. |
| Snapshot | Bản trạng thái database dùng để tạo lại cùng dữ liệu trước mỗi lượt đo. |
| Fingerprint | Dấu kiểm tra dùng để phát hiện source, môi trường hoặc dữ liệu đã thay đổi. |
| Warm-up | Giai đoạn làm nóng trước cửa sổ đo, giúp giảm ảnh hưởng của khởi động và lần truy cập đầu. |
| Drain | Giai đoạn ngừng phát request mới và chờ các request đang chạy kết thúc. |

Một worker vẫn có thể xử lý nhiều request đồng thời. Tăng worker không có nghĩa tăng throughput theo đúng tỷ lệ, vì các worker còn chia sẻ CPU, PostgreSQL và các tài nguyên khác.

## A/B/C/D là những kiến trúc nào?

| Ký hiệu | Tên cấu hình | Worker | Redis cache | Thay đổi cần đánh giá |
|---|---|---:|---|---|
| **A** | Backend một worker, không cache — baseline | 1 | Tắt | Hiệu năng của kiến trúc mốc |
| **B** | Backend một worker với Redis cache-aside | 1 | Bật | Tác động của cache so với A |
| **C** | Backend hai worker, không cache | 2 | Tắt | Tác động của số worker so với A |
| **D** | Backend hai worker với Redis cache-aside | 2 | Bật | Tác động khi kết hợp hai phương án |

### A — Một worker và PostgreSQL: cấu hình mốc

```mermaid
flowchart LR
    Client[Client hoặc bộ tạo tải] --> API[Một worker FastAPI]
    API --> PG[(PostgreSQL)]
```

Khi nhận `GET /movies/1`, service đọc phim từ PostgreSQL rồi trả kết quả. Khi client khác yêu cầu cùng phim, service tiếp tục truy vấn PostgreSQL. Với `POST /bookings`, backend kiểm tra dữ liệu và tạo đơn trong transaction như nghiệp vụ hiện có.

A không dùng Redis. Cấu hình này cung cấp mốc để xác định các biến thể sau có giảm truy vấn, giảm độ trễ hoặc tăng throughput hay không.

A dùng mã nghiệp vụ và truy vấn hiện có, nhưng có cấu hình đo, connection pool và cơ chế thu thập metrics chung với các biến thể khác. Vì vậy, kết quả A là baseline của thí nghiệm chuẩn hóa, không phải số đo đã có từ một triển khai production trước đó.

### B — Một worker, Redis và PostgreSQL: giảm đọc lặp

```mermaid
flowchart LR
    Client[Client hoặc bộ tạo tải] --> API[Một worker FastAPI]
    API -->|Kiểm tra bản sao danh mục| Redis[(Redis)]
    API -->|Cache miss hoặc lỗi cache| PG[(PostgreSQL)]
```

Ví dụ hai lần đọc cùng một phim:

1. Lần đầu: Redis chưa có phim → service đọc PostgreSQL → lưu bản sao vào Redis với TTL 120 giây → trả kết quả.
2. Lần tiếp theo khi bản sao còn hạn: service lấy phim từ Redis → trả kết quả mà không truy vấn repository phim.
3. Khi bản sao hết hạn hoặc payload hỏng: service đọc lại PostgreSQL. Nếu Redis không truy cập được, service vẫn có đường đọc từ PostgreSQL.

`CatalogService` điều phối luồng này qua interface `CatalogCache`; `RedisCatalogCache` thực hiện thao tác Redis và mã hóa/khôi phục dữ liệu. Phần điều phối nghiệp vụ không import trực tiếp thư viện Redis.

**Lý do lựa chọn:** nhiều lượt xem có thể yêu cầu cùng một danh mục phim hoặc lịch chiếu. Cache có thể giảm số truy vấn database trong trường hợp này.

**Đánh đổi:** cần thêm bộ nhớ và một dịch vụ Redis; dữ liệu danh mục có thể cũ trong thời gian TTL. Cache không loại bỏ chi phí xử lý và tạo JSON của API, nên giảm SQL chưa đủ để kết luận toàn bộ request sẽ nhanh hơn.

### C — Hai worker và PostgreSQL: tận dụng khả năng xử lý của CPU

```mermaid
flowchart LR
    Client[Client hoặc bộ tạo tải] --> Listener[Cổng HTTP do Uvicorn quản lý]
    Listener --> W1[Worker FastAPI 1]
    Listener --> W2[Worker FastAPI 2]
    W1 --> PG[(PostgreSQL chung)]
    W2 --> PG
```

Uvicorn chạy hai tiến trình trên cùng cổng HTTP. Mỗi worker có instance ứng dụng và pool kết nối riêng; các request được phục vụ bởi những tiến trình này, không được chạy hai lần để tạo hai kết quả.

C không dùng Redis. Cả hai worker đọc và ghi vào cùng PostgreSQL. Đơn được tạo qua worker thứ nhất có thể được đọc qua worker thứ hai sau khi transaction đã commit. Ràng buộc duy nhất trong PostgreSQL vẫn là cơ chế bảo vệ ghế khi hai worker nhận yêu cầu trùng nhau.

Trạng thái đơn không được lưu riêng trong bộ nhớ của một worker làm nguồn dữ liệu chính. Các worker dùng cùng cấu hình xác thực JWT và database chung, nên request tiếp theo không cần quay về đúng worker đã tạo đơn.

**Lý do lựa chọn:** một tiến trình API có thể trở thành giới hạn khi CPU xử lý request bão hòa. Hai tiến trình có thể sử dụng CPU hiệu quả hơn nếu vẫn còn tài nguyên.

**Đánh đổi:** thêm chi phí bộ nhớ cho tiến trình, tăng lượng công việc có thể đổ xuống database và có thể làm tranh chấp tăng lên. Nếu giới hạn nằm ở database hoặc tổng CPU đã hết, thêm worker có thể không cải thiện kết quả.

Đây là cấu hình nhiều tiến trình trên một máy. Phép đo này chưa kiểm chứng mở rộng sang nhiều máy chủ hoặc khả năng phục vụ khi một máy bị hỏng.

### D — Hai worker, Redis và PostgreSQL: kết hợp hai phương án

```mermaid
flowchart LR
    Client[Client hoặc bộ tạo tải] --> Listener[Cổng HTTP do Uvicorn quản lý]
    Listener --> W1[Worker FastAPI 1]
    Listener --> W2[Worker FastAPI 2]
    W1 -->|Cache danh mục| Redis[(Redis chung)]
    W2 -->|Cache danh mục| Redis
    W1 -->|Cache miss hoặc đặt vé| PG[(PostgreSQL chung)]
    W2 -->|Cache miss hoặc đặt vé| PG
```

Hai worker dùng chung Redis và PostgreSQL. Một worker có thể đọc bản sao danh mục do worker còn lại đã lưu vào Redis. Khi đặt vé, cả hai vẫn đi qua transaction và ràng buộc ghế tại PostgreSQL.

**Lý do lựa chọn:** kiểm tra xem việc giảm tải đọc database và tăng khả năng xử lý phía API có hỗ trợ nhau hay không.

**Đánh đổi:** cùng chịu chi phí bộ nhớ và vận hành của Redis lẫn nhiều worker. D không mặc nhiên tốt nhất; khi tải chủ yếu là đặt vé, cache danh mục có thể ít tác dụng. Với giới hạn CPU cố định, các tiến trình bổ sung cũng phải chia sẻ tài nguyên với PostgreSQL và bộ tạo tải.

### Vì sao trạng thái ghế không đi qua Redis?

Ví dụ ghế A1 vừa được đặt thành công nhưng một bản sao cache vẫn ghi ghế trống. Nếu dùng bản sao đó làm căn cứ quyết định đặt vé, hệ thống có thể đưa ra quyết định sai.

Trong phạm vi hiện tại, các API ghế và booking tiếp tục đọc/ghi PostgreSQL. Redis chỉ phục vụ danh mục phim và suất chiếu. Ràng buộc `UNIQUE(showtime_id, seat_id)` và transaction tại PostgreSQL quyết định request đặt ghế nào thành công; Redis không đóng vai trò khóa ghế.

### Vì sao giữ tổng ngân sách kết nối bằng nhau?

| Biến thể | Pool mỗi worker | Số worker | Overflow | Tổng tối đa của API |
|---|---:|---:|---:|---:|
| A/B | 8 | 1 | 0 | 8 |
| C/D | 4 | 2 | 0 | 8 |

Nếu một worker được tám kết nối còn hai worker được mười sáu kết nối, phép so sánh sẽ đồng thời thay đổi số worker và tài nguyên database. Cấu hình hiện tại giữ tổng ở tám để tách tác động của worker rõ hơn. Overflow là số kết nối được phép mở vượt pool; giá trị 0 ngăn việc vượt ngân sách này. Pool timeout là 3 giây; kết nối quan sát và quản trị được ghi nhận riêng.

## Pha 2 đã bổ sung những thành phần nào?

| Thành phần | Nội dung đã triển khai | Vai trò trong đánh giá |
|---|---|---|
| Cache danh mục | Interface `CatalogCache`, adapter Redis, TTL, key theo bộ lọc, khôi phục kiểu dữ liệu và fallback | Thực hiện biến thể B/D và đo tác động giảm đọc database |
| Cấu hình worker và pool | Runner khởi chạy một hoặc hai worker; tổng pool API luôn là tám | Thực hiện A/B/C/D trên ngân sách tài nguyên chung |
| Kiểm tra khả năng phục vụ | `GET /ready` truy vấn kiểm tra PostgreSQL | Chỉ bắt đầu phát tải khi API sẵn sàng |
| Quan sát ứng dụng | Metrics request, thời gian xử lý, SQL, pool, cache và từng worker; hỗ trợ nhiều process | Xác định tác động của cải tiến và dấu hiệu bão hòa |
| Dữ liệu tái lập | Bộ dữ liệu có seed, manifest ghế, snapshot PostgreSQL và fingerprint | Bắt đầu các lượt từ cùng trạng thái |
| Bộ phát tải | Locust với bốn kịch bản R1/R2/R3/R4 | Đánh giá những hành vi sử dụng khác nhau |
| Runner thí nghiệm | Tạo ma trận, khởi chạy/dừng tiến trình, phục hồi dữ liệu, làm nóng, đo, drain và lưu kết quả | Tự động thực hiện phép so sánh có kiểm soát |
| Bảo vệ tính hợp lệ | Phát hiện thay đổi source/môi trường, dịch vụ chết, generator bão hòa, lỗi cleanup và sai lệch dữ liệu | Giữ bằng chứng lỗi và tránh kết luận từ lượt đo không hợp lệ |
| Môi trường Kaggle | Bootstrap, dependency lock và notebook điều phối | Chuẩn bị và chạy thí nghiệm trên CPU cố định |
| Công cụ báo cáo | CSV/JSON, bảng so sánh và biểu đồ throughput, latency, CPU/RAM | Cung cấp dữ liệu để phân tích và viết kết luận |

Các điểm nối chính trong mã nguồn:

- [CatalogService](../app/application/services/catalog_service.py) quyết định đọc cache hoặc repository; [CatalogCache](../app/application/ports/catalog_cache.py) định nghĩa hợp đồng cho cache.
- [RedisCatalogCache](../app/infrastructure/cache/catalog_cache.py) thực hiện hợp đồng bằng Redis; [app/main.py](../app/main.py) khởi tạo và nối dependency theo cấu hình.
- [observability.py](../app/infrastructure/observability.py) thu thập metrics phía API/database.
- [config.py](../experiments/phase2/config.py) định nghĩa A/B/C/D và ma trận; [runner.py](../experiments/phase2/runner.py) tổ chức từng lượt.
- [load.py](../experiments/phase2/load.py) phát request; [collect.py](../experiments/phase2/collect.py) lấy mẫu tài nguyên; [report.py](../experiments/phase2/report.py) tổng hợp kết quả.

## Bằng chứng và kết quả đánh giá

### Phạm vi kết quả hiện có

| Phép đo | Lượt hợp lệ | Trạng thái do bộ tổng hợp ghi nhận | Bằng chứng |
| --- | ---: | --- | --- |
| Ma trận A/B/C/D trên Kaggle CPU | 144/144 | `primary_complete=true` | [Báo cáo](../report/kaggle/cinema-phase-2-cpu/phase2-results-full/report.md) · [Summary](../report/kaggle/cinema-phase-2-cpu/phase2-results-full/summary.json) |
| D0/D1/D2 trên Kaggle CPU | 81/81 | `booking_followup_complete=true` | [Báo cáo](../report/kaggle/cinema-phase-2-booking-followup/booking-followup-results/report.md) · [Summary](../report/kaggle/cinema-phase-2-booking-followup/booking-followup-results/summary.json) |
| Chi phí `Idempotency-Key` trên Kaggle CPU | 12/12 | `idempotency_cost_complete=true` | [Báo cáo](../report/kaggle/cinema-phase-2-booking-idempotency/idempotency-cost-results/report.md) · [Summary](../report/kaggle/cinema-phase-2-booking-idempotency/idempotency-cost-results/summary.json) |
| Khóa theo suất và theo ghế | Chưa có kết quả trong `report/kaggle` | Có kịch bản đo H1–H3 và kiểm thử đồng thời trên PostgreSQL | [Thiết kế phép đo](#so-sánh-khóa-theo-suất-và-khóa-theo-ghế) · [Kiểm thử PostgreSQL](../tests/phase2/test_postgres.py) |

Các đường dẫn kết quả trỏ vào thư mục đầu ra `report/kaggle` của những lần chạy được lưu trong workspace. Có thể đối chiếu từng nhóm ba lần lặp bằng `summary.json`, `summary.csv` hoặc `runs.csv` của bộ tương ứng.

### Đánh đổi quan sát được

| Quyết định | So sánh cùng phép đo | Kết quả trung vị |
| --- | --- | --- |
| Bật Cache-Aside cho tải đọc lặp | A và B, R1, 50 người dùng ảo, một worker | Số phản hồi/giây tăng từ **146,71** lên **260,82**. p95 của phản hồi đọc `200` giảm từ **563,7 ms** xuống **387,3 ms**. [Summary A/B/C/D](../report/kaggle/cinema-phase-2-cpu/phase2-results-full/summary.json) |
| Bật Throttling với ngưỡng 4 yêu cầu mỗi worker | D1 và D2, R2, 100 người dùng ảo, cả hai tách session xác thực | p95 của lần đặt thành công giảm từ **1.507,6 ms** xuống **120,7 ms**. Số vé thành công/giây giảm từ **95,40** xuống **81,71**. D2 từ chối **91,76%** yêu cầu bắt đầu trong cửa sổ đo. [Summary D0/D1/D2](../report/kaggle/cinema-phase-2-booking-followup/booking-followup-results/summary.json) |
| Ghi key để phục hồi sau mất phản hồi | D0 và D-keyed, R2, 50 người dùng ảo | Số đơn commit/giây giảm từ **139,51** xuống **116,09** khi mỗi thao tác gửi key mới. Đây là chi phí quan sát được của đường ghi, còn việc phát lại cùng key được kiểm chứng bằng kiểm thử chức năng. [Summary idempotency](../report/kaggle/cinema-phase-2-booking-idempotency/idempotency-cost-results/summary.json) · [Kiểm thử phát lại sau commit](../tests/phase2/test_postgres.py) |

Kết quả R1 ủng hộ Cache-Aside cho danh mục đọc lặp trong cấu hình đã đo. D2 cho thấy p95 của nhóm thành công cần được đọc cùng tỷ lệ từ chối và số vé thành công. Mỗi so sánh dùng các biến thể trong cùng profile. Ba lần lặp cho phép mô tả trung vị và khoảng dao động. Các số đo trên Kaggle CPU áp dụng cho dải tải, snapshot mã và tài nguyên của lần đo đó.

Sau khi chạy full trên Kaggle, công cụ tự tạo bảng số liệu, các tỷ lệ so sánh và biểu đồ. Phần phân tích vẫn phải giải thích số liệu: cải thiện ở kịch bản nào, tài nguyên nào trở thành giới hạn, sai số giữa các lần lặp và chi phí đánh đổi. Công cụ không tự suy diễn một kết luận kiến trúc khi thiếu dữ liệu.

## Chuẩn bị mã nguồn

Chạy tại thư mục gốc repository:

```bash
uv venv --python 3.12 .venv
uv pip sync --python .venv/bin/python --require-hashes experiments/phase2/requirements.lock.txt
.venv/bin/python -m experiments.phase2.bundle --output /tmp/cinema-phase2-source.tar.gz
```

Lệnh bundle đóng gói backend, migration, kiểm thử, dependency đã khóa và công cụ thí nghiệm. Không đóng gói `.env`, môi trường ảo, frontend hoặc dữ liệu kết quả. Đích bundle phải nằm ngoài repository và chưa tồn tại.

Đưa mã nguồn lên Kaggle theo hai đầu vào riêng:

1. Tạo Kaggle Dataset riêng và tải lên tệp `cinema-phase2-source.tar.gz` vừa đóng gói. Dataset này chứa backend sẽ được chạy.
2. Nhập tệp `experiments/phase2/kaggle_cpu.ipynb` vào Kaggle Notebook. Đây là notebook điều phối, không phải tệp backend cần giải nén thủ công.
3. Thêm Dataset ở bước 1 làm đầu vào của notebook. Chỉ gắn một bộ source. Ô đầu tiên nhận cả tệp `cinema-phase2-source.tar.gz` lẫn các thư mục source đã được Kaggle tự giải nén; không cần nén lại Dataset.

Ô đầu nhận diện thư mục gốc qua `app/main.py`, `alembic.ini`, `requirements.txt`, `experiments/phase2/bootstrap.py` và lock dependency. Source được chép hoặc giải nén sang `/kaggle/working`, vì đầu vào trong `/kaggle/input` chỉ dùng để đọc. Đường dẫn có thêm thư mục chủ Dataset, phiên bản hoặc thư mục bao ngoài vẫn được tìm tự động.

Output hiển thị `Input mode`, `Input source`, `Source checksum` và `Repository`. Với tệp nén, checksum là SHA-256 của tệp; với source đã giải nén, checksum được tính từ đường dẫn và nội dung các tệp, nên không dùng để đối chiếu trực tiếp với SHA-256 của tệp nén. Nếu không tìm thấy source, kiểm tra **Add Input**; nếu có nhiều bộ source, gỡ các Dataset dư.

## Chạy trên Kaggle

1. Chọn **Accelerator: None**, bật Internet cho bước chuẩn bị dependency.
2. Chạy ô chuẩn bị source; kiểm tra `Input source` đúng Dataset và `Repository` nằm trong `/kaggle/working`.
3. Chạy bootstrap. Công cụ chuẩn bị Python 3.12, PostgreSQL 16 và Redis 7. Các gói Python được cài theo lock có checksum.
4. Chạy kiểm chứng chức năng. Công cụ tạo PostgreSQL/Redis cục bộ riêng và chạy toàn bộ kiểm thử, gồm migration và tranh chấp hai worker.
5. Chạy smoke với bộ dữ liệu chuẩn: 16 lượt, 10 người dùng, warm-up 5 giây, đo 10 giây.
6. Nếu smoke đạt, chạy full trong cùng phiên: 144 lượt với ba lần lặp.
7. Chạy tổng hợp và tải archive kết quả trong `/kaggle/working`.

Bootstrap chỉ cho phép cài dịch vụ trong môi trường Kaggle có quyền root và APT. Nó dùng repository chính thức của PostgreSQL và Redis, ngăn package tự khởi động dịch vụ trong lúc cài, rồi khôi phục chính sách khởi động ban đầu. Các dịch vụ đo tải được runner khởi chạy bằng tiến trình riêng, không phụ thuộc Docker daemon.

Phép đo chính yêu cầu tối thiểu bốn CPU hiệu dụng, 8 GiB RAM khả dụng và 4 GiB đĩa trống. Runner dùng chung tập tối đa bốn CPU cho toàn bộ cây tiến trình thí nghiệm. Nếu điều kiện không đạt hoặc không chuẩn bị được đúng PostgreSQL/Redis, phép đo dừng; không thay bằng SQLite hoặc cache trong bộ nhớ.

Không thay source, dependency, giới hạn CPU hoặc cấu hình notebook khi ma trận đang chạy. Runner kiểm tra fingerprint source và môi trường trước từng lượt. Không ghép các lượt từ những phiên Kaggle khác nhau thành một ma trận chính.

Kaggle có thể cung cấp CPU khác nhau giữa các phiên. Thông số thực tế của phiên được lưu trong manifest, thay vì giả định tên CPU cố định. Xem [tài liệu Kaggle](https://www.kaggle.com/docs/notebooks).

## Giao diện dòng lệnh

Các lệnh sau dùng Python của môi trường đã khóa:

```bash
python -m experiments.phase2.verify
python -m experiments.phase2.runner --profile full --dry-run
python -m experiments.phase2.runner --profile smoke --output-root /kaggle/working/phase2-results-smoke
python -m experiments.phase2.runner --profile full --output-root /kaggle/working/phase2-results-full
python -m experiments.phase2.report /kaggle/working/phase2-results-full
```

`--dry-run` chỉ xuất ma trận, không khởi động dịch vụ. Thư mục kết quả phải chưa tồn tại và nằm ngoài repository. Không ghi đè hoặc tự xóa kết quả cũ.

### Đánh giá kiến trúc luồng đặt vé sau Pha 2

Dùng [notebook đặt vé](../experiments/phase2/kaggle_booking_followup.ipynb) và bundle được tạo lại từ nhánh chứa các thay đổi. Gắn Dataset riêng, chọn CPU, bật Internet để cài dependency, rồi chạy **Kiểm chứng chức năng**, **Kiểm tra nhanh**, **Đo chính** và **Tổng hợp và tải kết quả**. Ô chẩn đoán có thể chạy riêng để xem thời gian giữ kết nối của D0 tại 50 và 100 người dùng.

| Biến thể | Xác thực khi đặt vé | Giới hạn yêu cầu đặt vé đang xử lý |
|---|---|---|
| D0 | Dùng chung session với giao dịch đặt vé | Tắt |
| D1 | Session xác thực đóng trước khi bắt đầu giao dịch đặt vé | Tắt |
| D2 | Như D1 | 4 mỗi worker |
| D-limit | Như D0 | 4 mỗi worker |

Các biến thể đều dùng hai worker, Redis cho danh mục và tổng pool tối đa tám kết nối PostgreSQL. Thử nghiệm mặc định đo D0/D1/D2. Đặt `compare_split_auth = False` trước khi chạy smoke để so sánh D0 và D-limit. Các cờ ứng dụng `BOOKING_SPLIT_AUTH` và `BOOKING_MAX_IN_FLIGHT_PER_WORKER` mặc định lần lượt là `false` và `0`. Khi vượt giới hạn, API trả `503` với mã `booking_overloaded` và header `Retry-After: 1`. Giao dịch giữ ràng buộc duy nhất của PostgreSQL để chống bán trùng ghế.

Profile `booking-followup` gồm R2, R3 và R4 với 10/50/100 người dùng, ba lần lặp, tổng cộng 81 lượt hoặc 54 lượt. Dùng một phiên Kaggle CPU để chạy cả mốc đối chứng và biến thể. Tải `booking-followup-results.tar.gz` và kiểm tra `booking_followup_complete=true`. Bộ kết quả 144 lượt của Pha 2 có trạng thái `primary_complete` riêng.

Bộ tạo tải vòng đặt vé áp dụng timeout kết nối và đọc phản hồi 5 giây cùng chu kỳ ít nhất 100 ms cho mỗi người dùng ảo ở mọi biến thể. Chu kỳ này giới hạn nhịp gửi tối đa khoảng 10 yêu cầu/giây mỗi người khi phản hồi nhanh. Ở lượt chẩn đoán không giới hạn nhịp, phản hồi 503 sớm từng làm Locust bão hòa, nên runner vẫn kiểm tra CPU của bộ tạo tải và loại lượt bão hòa. Profile Pha 2 dùng nhịp gửi và timeout mặc định trước đây. So sánh hiệu năng trước/sau dùng D0 trong cùng ma trận đặt vé.

So sánh **vé thành công/giây**, p95 đọc và ghi, timeout và tỷ lệ từ chối. `completed_rps` bao gồm cả phản hồi 409 và 503. Các tỷ lệ lỗi và từ chối dùng cùng mẫu số là số yêu cầu bắt đầu trong cửa sổ đo. `booking-timing.csv` có thời gian lấy kết nối (gồm mở kết nối hoặc pre-ping nếu có), giữ kết nối, truy vấn xác thực, khoảng từ khi xác thực xong đến khi vào handler và thời gian xử lý đặt vé. p95 của các giai đoạn là giới hạn trên của bucket histogram. `result.json` giữ chênh lệch bucket và phân phối quyết định nhận tải theo PID.

### Đo chi phí idempotency của API đặt vé

Gắn bundle từ nhánh idempotency vào [notebook đo chi phí](../experiments/phase2/kaggle_booking_idempotency.ipynb) trên Kaggle CPU. Chạy kiểm chứng chức năng và hai lượt smoke, rồi đo 12 lượt. D0 và D-keyed cùng dùng cấu hình D0 tại R2 với 50 và 100 người dùng, mỗi cấu hình lặp ba lần tại từng mức tải. D-keyed gửi key mới cho từng thao tác. Việc gửi lại cùng key thuộc kiểm thử chức năng.

Xem `summary.csv` và `runs.csv` để đối chiếu p95, lỗi, SQL trên yêu cầu và kích thước bảng gồm index. Chỉ số `committed_booking_rps` đếm đơn qua dấu thời gian ngay sau khi ứng dụng nhận kết quả commit. Runner đối chiếu tổng dấu thời gian với số đơn mới trong database, và cả hai cấu hình chịu cùng chi phí ghi dấu. Chỉ số `successful_booking_rps` đếm phản hồi 201 mà client quan sát được. Số hàng và dung lượng thu sau khi dừng tải gồm cả warm-up và drain. Nếu ở 50 người dùng số đơn commit mỗi giây giảm hơn 5%, kiểm tra chi phí ghi trước khi mở rộng sử dụng. Ma trận chỉ hoàn tất khi báo `idempotency_cost_complete=true`.

### So sánh khóa theo suất và khóa theo ghế

Phép đo dùng cùng luồng giữ ghế rồi xác nhận. **D-showtime** dùng mã nguồn PR #4 với phép đo thời gian lấy khóa. **D-seat** dùng mã nguồn khóa theo từng ghế. Hai biến thể chạy với hai worker, Redis, phiên xác thực riêng và tổng cộng tám kết nối PostgreSQL. Một phiên Kaggle CPU chạy cả hai biến thể theo từng cặp, dùng cùng snapshot dữ liệu cho mỗi lượt.

| Mã | Kịch bản |
| --- | --- |
| H1 | Mỗi khách chọn một ghế riêng. Tất cả ghế của một đợt thuộc cùng một suất. |
| H2 | Tất cả khách tranh cùng một ghế. Mỗi đợt dùng một ghế còn trống mới. |
| H3 | Mỗi khách chọn một ghế ở một suất khác nhau trong cùng đợt. |

Sau khi bootstrap Kaggle, truyền đường dẫn đến mã nguồn D-showtime đã giải nén. D-showtime cần cùng dependency lock với D-seat và phải có phép đo lấy khóa cùng ghi nhận thời điểm commit.

```bash
python -m experiments.phase2.runner --profile seat-hold-compare \
  --seat-hold-baseline-source /tmp/cinema-seat-hold-baseline \
  --output-root /kaggle/working/seat-hold-comparison
```

Ma trận có 54 lượt ở 10, 50 và 100 khách đồng thời. Kiểm tra `seat_hold_comparison_complete=true` trong `summary.json`. Xem `comparisons.csv` để so sánh số đơn commit mỗi giây và `booking-timing.csv` để đối chiếu thời gian thực thi các câu lệnh lấy khóa. `runs.csv` giữ p95 của từng API, các phản hồi 409, lỗi 5xx và timeout. Hai bản mã nguồn được lưu cùng kết quả.

Trên máy phát triển, dùng `seat-hold-smoke --validation-only --small-data` cùng đường dẫn D-showtime để chạy sáu lượt kiểm tra. Kết quả smoke giúp xác minh kịch bản và báo cáo. Kết luận Pha 2 dùng ma trận Kaggle CPU.

### Kiểm tra triển khai trên máy phát triển

Khởi chạy các dịch vụ riêng của bộ kiểm thử:

```bash
docker compose -p cinema-phase2-test -f experiments/phase2/compose.test.yml up -d --wait
```

Thiết lập các biến môi trường sau cho lệnh kiểm chứng hoặc runner:

```bash
export PHASE2_ADMIN_URL=postgresql://phase2:phase2-local-test@127.0.0.1:35439/postgres
export PHASE2_REDIS_URL=redis://127.0.0.1:36389/0
.venv/bin/python -m experiments.phase2.verify
.venv/bin/python -m experiments.phase2.runner --profile smoke --validation-only --output-root /tmp/cinema-phase2-validation
.venv/bin/python -m experiments.phase2.report /tmp/cinema-phase2-validation
```

`--validation-only` chỉ cho phép smoke. Có thể thêm `--small-data` hoặc `--limit-runs N` để kiểm tra nhanh; các tùy chọn này bị từ chối trong thí nghiệm chính. Database/Redis bên ngoài chỉ được dùng ở chế độ validation và phải nằm trên loopback. Thông tin xác thực trên là dữ liệu riêng của compose kiểm thử, không dùng cho triển khai thực tế.

Dừng hạ tầng kiểm thử sau khi sử dụng:

```bash
docker compose -p cinema-phase2-test -f experiments/phase2/compose.test.yml down
```

Kết quả validation được đánh dấu `canonical=false`, `primary_complete=false`. Do PostgreSQL/Redis có thể nằm trong container ngoài cây tiến trình, các cột tài nguyên không quan sát được được để trống. Kết quả này chỉ kiểm tra pipeline, không thay thế số đo Kaggle.

## Dữ liệu và kịch bản

Bộ dữ liệu chuẩn dùng seed `20261025`: 2.000 người dùng, 250 phim, 50 phòng, 200 ghế mỗi phòng, 5.000 suất chiếu và 100.000 đơn nền, mỗi đơn một ghế. Thời điểm suất chiếu bắt đầu năm 2030 theo UTC.

Một database snapshot được tạo qua Alembic và seed, sau đó clone trước mỗi lượt. Fingerprint gồm số hàng và checksum nội dung từng bảng. Runner chỉ tạo/xóa database có prefix `cinema_phase2_`, thuộc owner ngẫu nhiên hiện tại và được chính runner đăng ký tạo. Các database nghiệp vụ không được reset.

| Kịch bản | Nội dung | Kết quả cần phân biệt |
|---|---|---|
| R1 — Đọc danh mục | 20% danh sách phim, 40% chi tiết phim, 30% suất theo phim, 10% suất theo phim/ngày; tập nóng 50 phim | Phản hồi đọc 200 |
| R2 — Đặt ghế khác nhau | Mỗi request đặt một ghế thuộc phân vùng riêng | Vé thành công 201; 409 ngoài dự kiến |
| R3 — Tranh cùng ghế | Tất cả người dùng tranh một ghế theo vòng; mỗi vòng dùng ghế mới | Một 201 và các 409 khi không có lỗi hạ tầng |
| R4 — Đọc và đặt vé | Chu kỳ bốn request đọc và một request đặt ghế riêng | Độ trễ đọc và ghi thống kê riêng |

Full gồm bốn biến thể × bốn kịch bản × ba mức concurrency 10/50/100 × ba lần lặp. Thứ tự biến thể được xáo trộn có seed trong mỗi khối cùng kịch bản, mức tải và lần lặp.

Sau khi tạo đủ người dùng ảo, mỗi lượt full có 15 giây warm-up, 45 giây đo và tối đa 10 giây drain. R1/R4 có bước gọi trước cùng một tập endpoint để làm nóng. Database và cache đều được chuẩn bị lại cho mỗi lượt. Tổng thời gian warm-up, đo và drain tối đa khoảng 2 giờ 48 phút; thời gian khởi động, clone và kiểm tra dữ liệu được ghi riêng, nên tổng dự kiến là 3–4 giờ.

Locust dùng `FastHttpUser` để giảm CPU của bộ tạo tải. Đây là mô hình tải đóng, không có thời gian nghỉ chủ động. Concurrency không phải RPS cố định. Nếu bộ tạo tải dùng từ 90% một CPU trong ít nhất 20% các mẫu đo, lượt bị đánh dấu không hợp lệ.

## Chính sách cache và cấu hình ứng dụng

Cache áp dụng cho danh mục phim và danh sách suất chiếu. Ghế, đơn vé và tài khoản đọc từ PostgreSQL. Key phân biệt toàn bộ bộ lọc và có namespace riêng cho mỗi lượt. TTL mặc định là 120 giây. Runner cấu hình Redis thí nghiệm với giới hạn 128 MB và chính sách `allkeys-lru`. [Cache-Aside trên Microsoft Learn](https://learn.microsoft.com/en-us/azure/architecture/patterns/cache-aside) · [Khởi chạy Redis thí nghiệm](../experiments/phase2/runtime.py)

Redis lỗi, timeout hoặc chứa payload hỏng dẫn tới truy vấn PostgreSQL. Client không retry ngầm. Không cache 404 hoặc lỗi database. Chưa có cơ chế single-flight chống nhiều request cùng nạp lại key; các kết quả chính là kết quả sau warm-up, không đại diện cho cold-start hoặc cache stampede.

| Biến môi trường | Mặc định ứng dụng | Mục đích |
|---|---|---|
| `CATALOG_CACHE_ENABLED` | `false` | Bật Redis cache-aside |
| `REDIS_URL` | `redis://127.0.0.1:6379/0` | Địa chỉ cache |
| `REDIS_TIMEOUT` | `0.1` | Timeout kết nối/đọc, tính bằng giây |
| `CATALOG_CACHE_NAMESPACE` | `default` | Phân vùng key |
| `CATALOG_CACHE_TTL` | `120` | TTL tính bằng giây |
| `DB_POOL_SIZE` | `5` | Pool mỗi process |
| `DB_MAX_OVERFLOW` | `10` | Kết nối vượt pool mỗi process |
| `DB_POOL_TIMEOUT` | `30` | Thời gian chờ lấy kết nối |
| `METRICS_ENABLED` | `false` | Bật endpoint metrics |

Các profile thí nghiệm ghi đè ngân sách pool theo bảng A/B/C/D. Không cần Redis khi cache tắt. Số worker được cấu hình bằng tham số Uvicorn.

`GET /health` báo tiến trình API còn phản hồi. `GET /ready` kiểm tra PostgreSQL bằng `SELECT 1`, trả `200` hoặc `503`. Redis có đường đọc dự phòng qua PostgreSQL nên readiness chỉ phụ thuộc phép kiểm tra database. `GET /metrics` trả `404` khi tắt. [Health Endpoint Monitoring trên Microsoft Learn](https://learn.microsoft.com/en-us/azure/architecture/patterns/health-endpoint-monitoring) · [Endpoints](../app/main.py)

Metrics dùng route mẫu như `/movies/{movie_id}`, không dùng ID thực tế hoặc token làm nhãn. Trong cấu hình nhiều worker, `PROMETHEUS_MULTIPROC_DIR` được thiết lập trước khi Python import ứng dụng và luôn là thư mục mới.

## Đầu ra và cách đánh giá

Các cờ trong JSON có ý nghĩa khác nhau:

| Cờ | Ý nghĩa | Điều không được suy ra |
|---|---|---|
| `valid` của một lượt | Lượt đo vượt qua các kiểm tra tính hợp lệ của runner, tài nguyên và dữ liệu | Không chứng minh độ trễ hoặc tỷ lệ lỗi đã đạt ngưỡng chất lượng |
| `canonical` | Phép chạy dùng chế độ đo chính trên Kaggle và các dịch vụ cục bộ do runner quản lý | Không có nghĩa đã chạy đủ 144 lượt; smoke trên Kaggle cũng có thể mang cờ này |
| `primary_complete` | Có đủ ma trận full hợp lệ và không bị lỗi kết thúc/cleanup ngăn hoàn tất | Không khẳng định D tốt nhất hoặc hệ thống đã đạt SLA production |

Thư mục kết quả chứa:

- `experiment.json`: phiên chạy, profile, ma trận và trạng thái nguồn đo.
- `environment.json`, `requirements.freeze.txt`: tài nguyên, phiên bản dependency và fingerprint môi trường.
- `source.tar.gz`, `source-manifest.json`: mã nguồn thực tế, gồm cả tệp chưa commit cần cho thí nghiệm.
- `dataset.json`, `snapshot.json`: cấu hình seed, danh sách allocation và fingerprint database.
- Mỗi lượt: spec, state, result, load log, API log, metrics trước/sau và CSV tài nguyên.
- Sau tổng hợp: `runs.csv`, `summary.csv`, `comparisons.csv`, `summary.json`, `report.md`, biểu đồ throughput/latency PNG và SVG.
- `resources.png` và `resources.svg`: CPU và tổng RSS theo thời gian cho từng thành phần, bao gồm cả lượt không hợp lệ.

Token và bí mật ký chỉ được chuyển qua bộ nhớ/biến môi trường của tiến trình; không xuất vào manifest hoặc kết quả.

So sánh B/A và D/C để xem tác động cache; C/A và D/B để xem tác động worker; D/A để xem hiệu quả kết hợp. Mỗi nhóm báo cáo median và min–max của ba lần lặp. Không suy luận ý nghĩa thống kê từ riêng ba số đo.

Ví dụ cách lập luận sau khi có số liệu:

- Nếu B có ít SQL/request hơn A và p95 đọc thấp hơn trên cùng mức tải, số liệu hỗ trợ việc dùng cache cho bài toán đọc lặp. Cần báo cáo thêm hit ratio, CPU và bộ nhớ Redis để thấy chi phí đi kèm.
- Nếu C có throughput cao hơn A nhưng p95 ghi hoặc pool timeout tăng, cần kiểm tra database và thời gian chờ; không kết luận thêm worker luôn tốt.
- Nếu D không cải thiện R2/R3 so với C, đây có thể là kết quả phù hợp với thiết kế: cache danh mục không tham gia quyết định đặt ghế.
- Nếu ba lần lặp chênh lệch lớn hoặc bộ tạo tải bão hòa, chưa đủ cơ sở xếp hạng các biến thể từ một con số trung bình.

Các nhận định trên là cách đọc kết quả, không phải kết luận đã được xác nhận. Số liệu thực tế quyết định có giữ hay bác bỏ từng giả thuyết.

Throughput tính theo request hoàn thành trong cửa sổ đo. Phân bố latency gồm request bắt đầu trong cửa sổ và được thu tới hết drain. SQL/request và hit ratio lấy từ khoảng quiescent sau warm-up đến hết drain; khoảng này có thể bao gồm phần hoàn tất vòng R3 ở ranh giới cửa sổ.

SQL/request đếm các statement ứng dụng đi qua sự kiện SQLAlchemy; không bao gồm lệnh nội bộ như pool pre-ping, BEGIN/COMMIT của driver hoặc truy vấn từ bộ quan sát.

Hit ratio tính trên các lần đọc cache, gồm hit, miss và lỗi đọc. Lỗi ghi cache được cộng vào tổng lỗi cache nhưng không được tính thêm như một lần đọc thất bại.

409 hợp lệ ở R3 không tính là lỗi hệ thống và không tính vào successful booking/s. Timeout luôn nằm trong mẫu số tỷ lệ lỗi. Đơn commit nhưng không được client xác nhận được ghi riêng; không tự retry request đặt vé để che kết quả chưa xác định.

Ngưỡng tham chiếu: p95 đọc ≤ 500 ms, p95 đặt ghế riêng ≤ 1.000 ms, lỗi ngoài dự kiến ≤ 1%, không vi phạm tính đúng đắn. Đây là ngưỡng đánh giá đề xuất, không phải SLA production.

CPU được tính theo một CPU logic nên tổng có thể lớn hơn 100%. Bộ nhớ là tổng RSS theo cây tiến trình, có thể tính lặp vùng nhớ dùng chung; giá trị peak chỉ là đỉnh quan sát theo mẫu một giây.

Chỉ `primary_complete=true` khi có đủ 144 lượt hợp lệ của profile full trên nguồn đo chính. Lượt hạ tầng lỗi, source thay đổi, sampler lỗi, generator bão hòa hoặc worker thay đổi được giữ trong dữ liệu gốc, không dùng để vẽ so sánh. Không lựa chọn các lượt đẹp để thay thế lượt lỗi.

Lỗi dịch vụ do runner sở hữu trong warm-up, đo hoặc drain đều được ghi nhận. Kết quả lỗi được lưu trước cleanup; nếu cleanup database hoặc process group thất bại, lỗi cleanup được lưu riêng và thí nghiệm không được đánh dấu hoàn tất. Nhóm tiến trình được thu dọn cả khi tiến trình cha đã thoát.

Thao tác ngắt ô notebook được chuyển tiếp tới process group của runner để thực hiện cleanup. Sau khi ngắt có thể chạy công cụ report trên thư mục đã tạo để xem phần kết quả còn lại. Tắt cưỡng bức runtime không bảo đảm chạy được các khối cleanup; thư mục trạng thái chưa hoàn tất không được dùng như một phép đo đầy đủ.

Nếu 100 người dùng chưa gây bão hòa, kết luận chỉ có giá trị trong dải đo. Phép đo trên một máy không chứng minh horizontal scaling nhiều máy, độ trễ Internet, khả năng chịu lỗi máy chủ hoặc tính sẵn sàng cao.

Đối chiếu kết luận hiệu năng với các artifact ở mục [Bằng chứng và kết quả đánh giá](#bằng-chứng-và-kết-quả-đánh-giá). Dùng [tài liệu kiến trúc](./architecture.md) để xác định pattern và phạm vi hiện thực của từng biến thể.
