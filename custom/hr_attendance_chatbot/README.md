# Quyền sử dụng trợ lý chấm công trên web

Từ `19.0.1.2.0`, cần nâng cấp **module** `hr_attendance_chatbot` cùng mã nguồn
để nạp nhóm và quy tắc đọc mới. Khi cài hoặc nâng cấp lần đầu, nhóm trống:
kể cả tài khoản đã dùng trợ lý trước đây cũng mất quyền cho đến khi được cấp.
Không có thao tác chuyển đổi hoặc xoá hội thoại, đề xuất. Thời hạn lưu dữ liệu
và hết hạn đề xuất vẫn áp dụng.

## Cấp và thu hồi

1. Quản trị viên có quyền quản lý phân quyền mở **Cài đặt → Người dùng và
   công ty → Người dùng**, chọn đúng tài khoản, mở **Quyền truy cập**.
2. Trong phần nhân sự, tại **Trợ lý Odoo**, chọn **Sử dụng trợ lý chấm công
   trên web** (`hr_attendance_chatbot.group_web_chat`) và lưu. Để thu hồi,
   bỏ chọn quyền này và lưu. Không thêm nhóm vào vai trò chung hoặc mẫu
   người dùng.
3. Yêu cầu người dùng tải lại trang. Chỉ đội trưởng bộ phận hoặc nhân sự có
   quyền `hr_attendance.group_hr_attendance_officer` **đồng thời** có quyền
   trên mới thấy nút. Nếu thiếu cấu hình Platform, trợ lý báo ngoại tuyến.

Máy chủ kiểm tra lại ở mỗi yêu cầu. Tab đang mở có thể còn hiển thị nội dung
đã tải cho đến khi tải lại hoặc nhận lỗi từ chối ở lần thao tác tiếp theo.
Thu hồi không huỷ yêu cầu đã gửi đi. Quyền này không cấp quyền nhân sự, không
mở rộng phạm vi phòng ban, không thay đổi bridge hay kênh khác.

## Kiểm tra trên dữ liệu tạm

- Chạy `./scripts/agent-verify.sh hr_attendance_chatbot` trên stack test Odoo 19
  có Chrome và `websocket-client` để chạy cả kiểm thử trình duyệt.
- Kiểm tra tài khoản chỉ có vai trò và tài khoản chỉ có quyền trợ lý: không
  hiện nút, không tải lịch sử. Tài khoản có cả hai chỉ thấy dữ liệu của mình.
- Thu hồi khi đang mở tab: lần gọi tiếp theo bị từ chối, không gửi sang
  Platform, không đổi đề xuất hoặc xoá lịch sử. Tải lại để kiểm tra nút đã ẩn.
