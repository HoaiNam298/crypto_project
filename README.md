# Hệ thống phân tích thị trường crypto tích hợp AI

Đồ án xây dựng website phân tích BTC/ETH từ dữ liệu Binance, sử dụng các chỉ báo kỹ thuật để đưa ra nhận định hướng giá, lưu lịch sử và đối chiếu với kết quả thực tế. AI hỗ trợ giải thích dữ liệu và nhận định theo ngữ cảnh.

Dự án sử dụng Angular, FastAPI và PostgreSQL. Phạm vi và tiến độ triển khai xem tại [PLAN.md](PLAN.md).

## Yêu cầu

- Docker Desktop đang chạy.
- Git để tải mã nguồn.

## Cấu hình ban đầu

Trên máy mới, mở PowerShell tại thư mục dự án và tạo file cấu hình:

```powershell
Copy-Item .env.example .env
```

Điền `POSTGRES_PASSWORD` và hai mật khẩu tài khoản `AUTH_SEED_ADMIN_PASSWORD`, `AUTH_SEED_USER_PASSWORD` (tối thiểu 12 ký tự). `OPENAI_API_KEY` có thể để trống khi chưa sử dụng AI.

Máy đã có `.env` thì giữ nguyên file hiện tại. Không đưa `.env` lên Git.

## Chạy dự án

```powershell
docker compose up --build -d --wait
```

Lệnh này chạy database, backend, worker và frontend; không cần mở nhiều terminal.

- Website: http://127.0.0.1:8080
- Tài liệu API: http://127.0.0.1:8080/docs

Xem trạng thái và log:

```powershell
docker compose ps -a
docker compose logs --tail 50 api worker
```

## Dừng và chạy lại

```powershell
docker compose stop
docker compose up -d --wait
```

Không dùng `docker compose down -v` nếu muốn giữ dữ liệu database.

## Tài khoản local

Email và mật khẩu USER/ADMIN nằm trong các biến `AUTH_SEED_*` của `.env`. Tài khoản được tạo trong lần khởi tạo; chạy lại không tự đổi mật khẩu đã lưu.

## Kết nối PostgreSQL bằng DBeaver

- Host: `127.0.0.1`
- Port: `55432`
- Database: `khoaluan_crypto`
- Username: `khoaluan`
- Password: giá trị `POSTGRES_PASSWORD` trong `.env`.
