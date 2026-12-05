# Tài liệu bài tập lớn Kiến trúc phần mềm

Cinema Booking System là hệ thống đặt vé rạp phim. Bộ tài liệu mô tả kiến trúc hiện tại, lý do chọn từng giải pháp và bằng chứng kiểm thử hoặc đo hiệu năng.

| Câu hỏi | Tài liệu |
| --- | --- |
| Hệ thống giải quyết bài toán nào, triển khai ra sao và vì sao chọn các pattern này? | [Kiến trúc hệ thống](./architecture.md) |
| Vì sao hai khách không thể đặt cùng một ghế trong cùng suất chiếu? | [Mô hình dữ liệu, khóa và giao dịch](./database.md) |
| Client đọc trạng thái ghế, xác nhận vé và phục hồi khi mất phản hồi như thế nào? | [Hợp đồng REST API](./api.md) · [Kiến trúc frontend](./frontend.md) |
| Chạy demo và kiểm tra trạng thái dịch vụ thế nào? | [Cài đặt và vận hành](./setup.md) |
| Cache, số worker và giới hạn tải tác động ra sao trong các kịch bản đã đo? | [Đánh giá kiến trúc Pha 2](./phase2-evaluation.md) |

Để đọc theo mạch bài tập, bắt đầu từ yêu cầu chất lượng và sơ đồ triển khai trong tài liệu kiến trúc. Sau đó đối chiếu các quyết định về tính nhất quán, hiệu năng và khả năng vận hành với luồng đặt vé, schema PostgreSQL và kết quả Kaggle. Danh mục của môn học là cơ sở đối chiếu tên, bối cảnh và đánh đổi của các cloud design patterns. [Azure Architecture Center](https://learn.microsoft.com/en-us/azure/architecture/patterns/)

[Quay lại README của dự án](../README.md)
