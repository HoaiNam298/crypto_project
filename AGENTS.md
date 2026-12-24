# Quy tắc làm việc trong repository

## Nguồn yêu cầu và phạm vi

- Tuân thủ yêu cầu hiện tại của người dùng. BRD/URD v1.1 là căn cứ nghiệp vụ; README là tổng quan, PLAN là kế hoạch và trạng thái, không tự thay thế BRD.
- Chỉ triển khai phạm vi nhiệm vụ được giao. Không tự thêm SHOULD/FUTURE, dịch vụ, dependency hoặc tài liệu nếu chưa có nhu cầu cụ thể.
- Lựa chọn kỹ thuật nhỏ, dễ đảo ngược có thể tự quyết. Thay đổi phạm vi, công thức, nhãn hoặc tiêu chí đánh giá phải được người dùng quyết định; tiếp tục phần độc lập trong khi chờ.
- Các công nghệ, ngưỡng và tham số ghi là đề xuất trong BRD không được tuyên bố là đã phê duyệt. Ghi trạng thái quyết định trong PLAN khi file đó được tạo.

## Đọc và cập nhật tiết kiệm ngữ cảnh

- Đầu phiên đọc file này và phần trạng thái/việc tiếp theo của PLAN nếu có. Chỉ đọc README khi cần tổng quan hoặc lệnh chạy.
- Khi triển khai chức năng, dùng `.agents/skills/crypto-project-development/SKILL.md`; không đọc lại tài liệu đã có đủ trong ngữ cảnh hiện tại.
- Tra đúng mục/mã FR, BR, AT liên quan trong BRD; không đọc lại toàn bộ theo mặc định. Với DOCX, trích nội dung liên quan, gồm bảng và định nghĩa cần thiết; chỉ xem bố cục khi ảnh hưởng cách hiểu.
- Chỉ cập nhật tài liệu khi thông tin thay đổi. PLAN gộp mốc, checklist, quyết định còn mở, trạng thái và việc tiếp theo; không ghi nhật ký từng thao tác.
- Không chép lại BRD vào README, rule, skill hoặc plan. Không tự tạo PROGRESS, DECISIONS, BACKLOG riêng. Đặc tả bổ sung chỉ tạo khi thực sự cần.

## Bất biến nghiệp vụ

- Tín hiệu xác nhận chỉ dùng chuỗi nến đóng đủ chất lượng. Bối cảnh khung lớn chỉ lấy dữ liệu đã đóng tại thời điểm tham chiếu; không dùng tương lai hoặc tự tạo nến để che gap.
- Phân biệt bối cảnh hiện tại với dự báo kỳ tiếp theo; ABSTAIN với nhãn thực tế FLAT; direction với quality_status và evaluation_status.
- Lưu riêng LIVE/BACKTEST/REPLAY. Không biến backfill thành LIVE, sửa đè tín hiệu đã phát hoặc loại tín hiệu sai khỏi báo cáo; correction phải truy vết được.
- Chống trùng nến, decision và evaluation ở tầng lưu trữ; retry/restart không làm tăng thống kê. Dữ liệu thiếu, trễ, pending và invalid phải được công khai.
- Dùng chung công thức domain cho live/backtest; phiên bản hóa công thức, tham số và đánh giá. Chốt trước tập test cuối; không điều chỉnh bằng kết quả test rồi gọi đó là đánh giá độc lập.
- Tỷ lệ phải có mẫu số và số mẫu; mẫu số 0 là N/A. Hit rate không phải xác suất tương lai hoặc lợi nhuận.
- Backend quyết định hướng; AI chỉ giải thích từ nguồn có thể truy vết, không bịa giá, nguồn hoặc xác suất. Lỗi AI không chặn pipeline thị trường.
- Lưu thời gian UTC, hiển thị mặc định UTC+7. Không đánh dấu dữ liệu mới chỉ vì request vừa hoàn tất.
- Kiểm tra quyền tại backend cho mọi tài nguyên riêng; không đưa secret vào repository, frontend hoặc log.

## Cách triển khai và xác nhận

- Đọc code liên quan trước khi sửa; giữ thay đổi của người dùng. Ưu tiên kiến trúc module đơn giản, API và worker dùng chung domain; không tự thêm microservice.
- Kiểm tra tài liệu nhà cung cấp hiện hành khi tích hợp; không giả định endpoint, phiên bản hoặc giới hạn API từ trí nhớ.
- Kiểm chứng theo rủi ro: fixture cho chỉ báo/nhãn, kiểm tra thời gian và look-ahead, chống trùng/recovery, quyền sở hữu và context AI. Không viết test hình thức cho chỉnh sửa ít tác động.
- Chỉ báo đã chạy/pass khi có kết quả thực tế. Phân biệt dữ liệu giả, replay và tích hợp thật; ghi rõ kiểm tra chưa chạy và trở ngại.
- Bàn giao ngắn: thay đổi gì, kiểm tra gì, phần còn thiếu. Không tự tạo plan hoặc bắt đầu code khi người dùng chỉ yêu cầu chuẩn bị tài liệu.
