---
name: crypto-project-development
description: Triển khai và sửa chức năng trong đồ án phân tích giá crypto theo BRD, kèm kiểm chứng và cập nhật tiến độ. Dùng cho nhiệm vụ phát triển trong repository này.
---

# Triển khai một nhiệm vụ của đồ án

Áp dụng quy tắc trong `AGENTS.md` tại gốc repository. Các đường dẫn dưới đây tính từ gốc; không lặp lại bất biến nghiệp vụ trong skill.

## Xác định nhiệm vụ

- Đọc trạng thái hiện tại và mục liên quan trong `PLAN.md` nếu có; kiểm tra code và thay đổi đang tồn tại.
- Xác định đầu ra, mã FR/BR/AT liên quan và điều kiện hoàn thành từ BRD. Chỉ trích phần cần dùng; không mặc định tải toàn bộ tài liệu.
- Khi PLAN chưa có, làm theo phạm vi người dùng giao; không tự tạo file hoặc mở rộng sang chức năng kế tiếp.
- Với việc có nhiều bước, nêu ngắn phạm vi và giả định. Nếu thiếu quyết định nghiệp vụ quan trọng, trình bày lựa chọn cụ thể; tiếp tục phần không phụ thuộc quyết định đó.

## Thiết kế và triển khai

- Xác định dữ liệu vào/ra, trạng thái lỗi và tác động đến schema/API/worker trước khi sửa. Giữ thiết kế ở mức cần cho nhiệm vụ.
- Chọn một luồng hoàn chỉnh đủ nhỏ để kiểm chứng. Không dựng nhiều module rỗng hoặc thêm abstraction chỉ cho nhu cầu tương lai.
- Khi sửa schema, xét migration, unique key và dữ liệu hiện có. Khi sửa hợp đồng API, cập nhật nơi gọi tương ứng.
- Khi sửa pipeline, đối chiếu identity nến, biên thời gian, tính liên tục và retry; khi sửa backtest, đối chiếu dữ liệu được biết tại mỗi thời điểm.
- Khi sửa giao diện/chat, kiểm tra symbol/interval/as_of và nguồn tham chiếu; xử lý response cũ, thiếu dữ liệu và lỗi phụ thuộc.

## Kiểm chứng và bàn giao

- Chọn bằng chứng tương ứng với tiêu chí hoàn thành: fixture có đáp án cho domain, PostgreSQL cho ràng buộc/transaction, request cho quyền/API, kiểm tra giao diện cho hiển thị và context.
- Kiểm tra đường đi chính và trường hợp biên có khả năng làm sai dữ liệu hoặc kết luận. Với lỗi đã phát hiện, bổ sung kiểm tra hồi quy khi hữu ích.
- Dùng lệnh đã được xác minh trong README hoặc cấu hình repository; nếu chưa có, xác định từ môi trường thực tế. Không ghi lệnh chưa chạy như hướng dẫn đã xác nhận.
- Nếu kiểm tra lỗi, tìm nguyên nhân và sửa trong phạm vi; không làm yếu tiêu chí để báo pass. Nếu bị chặn, ghi rõ bằng chứng còn thiếu.
- Khi PLAN đã tồn tại, cập nhật checklist, quyết định đáng kể và việc tiếp theo bằng vài dòng; chỉ sửa README khi cách chạy hoặc cấu trúc thay đổi. Không cập nhật rule/skill sau mỗi nhiệm vụ nếu quy trình không đổi.
- Kết thúc bằng kết quả, kiểm tra đã chạy và giới hạn còn lại. Chỉ đánh dấu hoàn thành khi có bằng chứng đáp ứng tiêu chí đã chọn.
