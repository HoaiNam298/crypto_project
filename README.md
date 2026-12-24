# Hệ thống phân tích thị trường crypto tích hợp AI

Web phân tích hướng giá có thời hạn, lưu kết quả kiểm chứng và dùng AI giải thích theo ngữ cảnh. Hạn nộp: 30/01/2027.

## Trạng thái và phạm vi

Đã có ứng dụng Docker, metadata/ticker và nến BTCUSDT 15m; worker cập nhật WebSocket, tách preview/nến đóng và tự backfill sau gián đoạn. Trang chủ hiển thị trạng thái nguồn và độ đầy đủ dữ liệu; bảng/biểu đồ phân tích sẽ tích hợp ở T12. Chưa có chỉ báo, tín hiệu, đăng nhập hoặc chatbot; job phân tích mới chờ handler T09. Chưa gọi OpenAI trả phí. Trạng thái nghiệm thu từng task nằm trong PLAN.

MVP: Binance USDⓈ-M perpetual USDT; BTCUSDT/ETHUSDT × 15m/1h; EMA/RSI/ATR/volume tương đối; TREND_V1 và baseline; tín hiệu bất biến, backtest/thống kê; USER/ADMIN, watchlist, chat và quản trị. Ngoài MVP: đặt lệnh thật, ML tự huấn luyện, Telegram, thanh toán, tin tức/on-chain tự động. Đúng hướng không tương đương lợi nhuận.

## Nền tảng

- Python 3.13; FastAPI/Pydantic 2, SQLAlchemy 2/Alembic; khóa dependency trong `backend/requirements.lock`.
- Angular 21/Node 24; khóa dependency trong `frontend/package-lock.json`.
- PostgreSQL 17.12 qua Docker Compose, volume riêng `khoaluan-crypto_postgres_data`; DBeaver để quản lý.
- API và worker dùng chung `backend/app`. Chỉ worker chạy ingest; PostgreSQL advisory lock giữ một leader, bản chạy thêm ở trạng thái standby. API không tự khởi tạo scheduler.
- API, worker và FE có thể build/chạy cùng PostgreSQL bằng Compose; các cổng công bố chỉ trên loopback. HTTPS và phân quyền hoàn thiện ở các task sau; chưa mở công khai.

## Chạy toàn bộ bằng Docker (cách chính)

Bật Docker Desktop, mở một terminal tại gốc repository. Máy này đã có `.env` với cấu hình riêng; giữ nguyên file đó. Trên máy mới, tạo `.env` từ `.env.example` và điền mật khẩu DB trước khi chạy.

```powershell
docker compose up --build -d --wait
```

Mở **http://127.0.0.1:8080**; Swagger qua **http://127.0.0.1:8080/docs**. Không cần chạy Python/npm riêng hoặc mở ba terminal. Lần đầu tải image và build lâu hơn; code thay đổi thì chạy lại lệnh trên. Muốn đổi cổng, thêm `WEB_PORT` trong `.env`. Cổng 4200 chỉ dành cho chế độ dev thủ công bên dưới.

Compose chờ DB healthy, chạy service `init` một lần cho mỗi lần khởi tạo service (migration + seed), rồi mới mở API/worker/frontend. `init` có trạng thái Exited (0) là bình thường, không phải lỗi. API/worker cùng một backend image; frontend build Angular thành static và được Nginx phục vụ/proxy tới API trong mạng Docker. Key chỉ truyền cho API lúc chạy, không đưa vào image hoặc FE; worker/init không nhận key. Key trong container cần được tạo lại service API bằng `docker compose up -d api` sau khi đổi `.env`.

```powershell
docker compose ps -a
docker compose logs --tail 50 api worker
docker compose stop
docker compose up -d --wait
```

Các lệnh trên lần lượt xem trạng thái, xem log, dừng và mở lại. `docker compose down` cũng giữ volume DB; không thêm `-v` nếu muốn giữ dữ liệu. DBeaver vẫn dùng cổng 55432 như bên dưới. Khi chuyển từ dev thủ công, dừng API/worker/frontend cũ bằng Ctrl+C để không chạy trùng worker.

## Chuẩn bị local thủ công (tùy chọn để debug)

Chạy PowerShell tại gốc repository, bật Docker Desktop. Máy này đã có `.venv`, dependency và `.env`; không cần ghi đè chúng.

Trên máy mới: tạo `.env` từ `.env.example` nếu chưa có, điền `POSTGRES_PASSWORD` riêng trước khi tạo volume. Không commit `.env` hoặc gửi key qua chat. `OPENAI_API_KEY` có thể để trống cho tới bước AI; chỉ backend đọc, không đưa vào FE. Việc đổi password trong `.env` không tự đổi password của database đã có volume.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.lock
docker compose up -d --wait db
$env:PYTHONPATH = 'backend'
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m app.seed
```

Seed chạy lặp an toàn; chỉ thêm metadata khởi tạo, chưa tạo tài khoản hoặc giá thị trường. Không tự chạy migration trong mỗi API/worker. Cấu hình local nằm trong `.env`; password và API key không được in ra log. Cài frontend bằng `npm.cmd ci --prefix frontend --no-audit --no-fund` (hoặc chạy `npm.cmd ci` trong `frontend`). Không chạy thêm worker local cùng worker Docker trừ khi đang thử standby.

## Chạy từng tiến trình (chỉ khi debug ngoài Docker)

Mở ba terminal riêng, bắt đầu tại gốc repository; giữ chúng chạy khi xem web.

Terminal 1 — API:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:application --factory --app-dir backend --host 127.0.0.1 --port 8000
```

Terminal 2 — worker:

```powershell
$env:PYTHONPATH = 'backend'
.\.venv\Scripts\python.exe -m app.worker
```

Terminal 3 — frontend:

```powershell
cd frontend
npm.cmd start
```

Mở http://127.0.0.1:4200; Swagger tại http://127.0.0.1:8000/docs. FE proxy `/api` và `/health` tới API để cùng origin, không cần CORS wildcard. Trang kiểm tra mỗi 5 giây; worker mất heartbeat quá 30 giây sẽ hiện chờ. Đây là heartbeat vận hành, chưa phải kiểm tra độ mới thị trường.

Dừng từng terminal bằng Ctrl+C. Dừng DB bằng `docker compose stop db`, mở lại bằng `docker compose up -d --wait db`. Không dùng `down -v` nếu muốn giữ dữ liệu. Nếu gặp EADDRINUSE, kiểm tra terminal cũ đang chạy; không mở thêm server cùng cổng hoặc tắt tiến trình không rõ nguồn.

## Kết nối DBeaver

Tạo kết nối PostgreSQL: host `127.0.0.1`, port `55432`, database `khoaluan_crypto`, username `khoaluan`; password lấy từ `POSTGRES_PASSWORD` trong `.env`. Nếu tự đổi cấu hình thì dùng giá trị tương ứng. Refresh schema sau migration: có `market_symbols`, `market_ticker_snapshots`, `candles`, `candle_corrections`, `sync_states`, `current_candles`, `stream_connections`, `jobs` ngoài các bảng T04. Chưa có tài khoản đăng nhập web (T11).

## Nhập dữ liệu thị trường T05

Bộ Docker cần đang chạy. Đã nhập thử 1.200 nến đóng; để lấy lại dữ liệu mới từ Binance Futures:

```powershell
docker compose exec -T worker python -m app.market.sync --bars 1200 --page-size 499
```

Lệnh lấy metadata và ticker toàn thị trường hợp lệ, rồi tải BTCUSDT 15m qua nhiều trang. Xếp hạng chỉ dùng PERPETUAL/USDT/TRADING và underlyingType=COIN; symbol Unicode hợp lệ vẫn được giữ. Có thể cấu hình `MARKET_UNDERLYING_TYPES`, `MARKET_EXCLUDED_SYMBOLS` trong `.env`, sau đó tạo lại service bằng Compose. Thêm watchlist không tự bật ingest cặp khác.

Giá/volume dùng Decimal và NUMERIC(38,18); tick/step của metadata phải biểu diễn được, số vượt khả năng lưu bị từ chối, không làm tròn âm thầm. Chỉ lưu nến đóng; kiểm tra OHLCV/thời gian, unique key và khoảng thiếu. Tải lại giữ nguyên nến đã có; dữ liệu khác cùng identity được lưu ở `candle_corrections` chờ xem xét. Không tự tạo nến để lấp gap, không tạo tín hiệu LIVE. Giới hạn `--bars`: 1..20000, `--page-size`: 1..1500; 1.200 nến chỉ là mẫu triển khai, chưa phải thực nghiệm chiến lược.

API đọc DB, không gọi Binance theo từng người dùng:

- `/api/v1/markets?ranking=gainers|losers|volume&limit=20&offset=0` — chọn một giá trị ranking; giá, quote volume, phần trăm là chuỗi số, window là rolling_24h; chưa có tên “phổ biến”.
- `/api/v1/symbols/BTCUSDT/candles?interval=15m&limit=100` — nến đóng và preview hợp lệ theo thứ tự tăng dần; `closed=false` là nến chưa đóng. `include_current=false` để chỉ lấy canonical. Tổng số dòng không vượt limit (tối đa 1000); `from` bao gồm, `to` loại trừ, timestamp phải có múi giờ.

Xem/thử API tại http://127.0.0.1:8080/docs. T05 chỉ bật lịch sử BTC 15m; cặp/khung khác bị từ chối, không tự kích hoạt thu thập. Đây là API local đọc dữ liệu dùng chung; xác thực/phân quyền hoàn thiện ở T11 trước khi mở dùng nhiều người.

Nguồn lỗi giữ snapshot thành công gần nhất và thời điểm nguồn cũ, đánh STALE; không dùng thời điểm mở trang thay cho thời điểm dữ liệu. Ngưỡng ticker là 120 giây trên batch/từng dòng; worker refresh mặc định mỗi 30 giây. Continuity chỉ mô tả khoảng đã kiểm tra; watermark là open_time của nến đóng liên tục cuối từ đầu khoảng, hoặc null nếu thiếu ngay đầu.

## Cập nhật và phục hồi T06

Chỉ cần lệnh Compose ở trên. Worker tự chuẩn bị BTC 15m nếu DB chưa có dữ liệu, mở `wss://fstream.binance.com/market/ws/btcusdt@kline_15m`, backfill gap trước khi xử lý stream và kiểm tra lại định kỳ. REST backfill luôn là REPLAY; không tạo nến giả hoặc ghi đè correction. Mỗi đợt recovery tối đa 10 trang; nếu gap lớn sẽ tiếp tục ở đợt sau, trạng thái vẫn INCOMPLETE cho tới khi đủ.

- `current_candles` chứa preview dùng chung giữa các tiến trình; ghi tối đa một lần/giây, ưu tiên source event time/trade ID. Preview cũ không thể tái tạo hoặc ghi đè nến đã đóng.
- Nến đóng và job `ANALYZE_CANDLE` commit cùng transaction, xóa preview tương ứng. Job key duy nhất; retry/replay không nhân job. Watermark có thể cập nhật sau transaction này; restart quét lại dữ liệu và lấp gap nên không mất công việc nếu dừng giữa hai bước.
- Primitive claim dùng `FOR UPDATE SKIP LOCKED`, lease/token và attempt; token cũ không thể hoàn tất job đã được claim lại. Runtime chưa claim phân tích vì handler/chiến lược chưa được triển khai; QUEUED là đúng, không đánh SUCCESS giả. `execution_mode=LIVE` trong payload chỉ là ứng viên theo thời điểm nhận; T09 phải kiểm tra lại deadline lúc tạo signal, không biến backlog cũ thành LIVE.
- Heartbeat worker và nguồn độc lập. `/api/v1/system/status` trả `market.connection_state`, `last_event_at`, `missing_candles`, `quality_status` và backlog. Worker sống không đồng nghĩa nguồn FRESH; gap/correction là INCOMPLETE, thiếu kết nối/sự kiện mới là STALE.

Các mặc định vận hành có thể cấu hình ở `.env.example`: `MAX_LIVE_DELAY_SECONDS=30` (cũng là grace chờ nến đóng), `SOURCE_STALE_SECONDS=30`, `MARKET_REFRESH_SECONDS=30`, `RECOVERY_INTERVAL_SECONDS=60`, `PREVIEW_FLUSH_SECONDS=1`. Có dung sai clock nguồn 5 giây; không suy thành nến tương lai hợp lệ. Đây là mặc định kỹ thuật cần đo lại ở T22, chưa phải SLA hoặc tham số chiến lược đã chứng minh. Kết nối DB có timeout/keepalive để khóa leader không bị giữ vô hạn sau gián đoạn mạng.

Xem `docker compose logs --tail 50 worker`. `python -m app.worker --once` chỉ kiểm tra heartbeat một lần, không chạy ingest; `--check` kiểm tra độ mới heartbeat. Các chức năng hiện vẫn giới hạn BTC 15m; mở đủ hai coin/hai khung ở T13.

Trong DBeaver có thể kiểm tra:

```sql
SELECT s.symbol, c.interval, c.open_time, c.close, c.volume
FROM candles c JOIN market_symbols s ON s.id = c.symbol_id
ORDER BY c.open_time DESC LIMIT 20;
```

## Kiểm tra

DB cần chạy trước khi chạy kiểm thử tích hợp. Test tạo database riêng tên `t04_test_<uuid>` rồi xóa đúng database đó; không xóa dữ liệu dev. User DB local cần quyền tạo database (user container local hiện có quyền); không dùng cấu hình production để chạy test.

```powershell
.\.venv\Scripts\ruff.exe check backend
.\.venv\Scripts\ruff.exe format --check backend
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest -q
cd frontend
npm.cmd run build
```

Health `/health/live` chỉ xác nhận API sống. `/health/ready` kiểm tra DB/schema/metadata seed; worker hoặc nguồn lỗi không làm API đọc dữ liệu ngừng phục vụ. 24 kiểm thử bao phủ migration, seed/heartbeat, xếp hạng/precision, gap/preview/correction, retry, rollback nến+job, sự kiện cũ, claim đồng thời, lease fencing và leader. Fixture mất mạng 5 phút dùng clock giả để luôn đi qua biên nến; không đồng nghĩa 5 phút thời gian thực. Chạy trong Docker: `docker compose exec -T api python -m pytest -q -p no:cacheprovider`.

Kiểm tra mạng thật tùy chọn: `python scripts/smoke_network_outage.py` khi bộ Docker đang FRESH. Script chỉ ngắt mạng worker của project này 300 giây, luôn thử nối lại trong finally; API/DB vẫn chạy. Không chạy đồng thời với deploy/recreate worker. Nếu chạy gần biên nến còn kiểm tra được bù nến bị lỡ; báo cáo ghi rõ có qua biên hay không tại `.artifacts/t06/network-outage.json`. Lần chạy ngày 24/12/2026 đã ngắt 300,27 giây qua biên nến, tự bù 1 nến và trở lại FRESH (PASS). Bằng chứng Chrome/API ở `.artifacts/t04/`, `.artifacts/t05/`, `.artifacts/t06/` được Git bỏ qua; đây chưa phải kiểm thử tải hoặc nhóm người dùng.

CI cơ bản ở `.github/workflows/ci.yml` chạy lint/format/test PostgreSQL và build FE khi có push/PR; đã kiểm tra lệnh tương ứng trên Windows, chưa chạy workflow trên GitHub. T04 chưa đạt toàn bộ NFR hoặc chứng minh khả năng tải/recovery.

## Spike T03

Trong `spikes/t03`, chạy `npm.cmd ci --ignore-scripts --no-audit --no-fund` rồi `npm.cmd run probe`. Cần Chrome cài sẵn và mạng tới Binance. Probe kiểm tra mẫu công khai, render biểu đồ và tự đóng; kết quả trong `artifacts/report.json`, `artifacts/chart.png`. Không có lệnh demo giữ server hoặc AI call. Xem giới hạn mẫu trong báo cáo.

## Tài liệu và cấu trúc

- [BRD/URD v1.1](BRD_URD_Crypto_Analysis_AI_v1.1.docx): nguồn yêu cầu; tham số đề xuất cần chốt trước thực nghiệm.
- [AGENTS.md](AGENTS.md): rule; [skill triển khai](.agents/skills/crypto-project-development/SKILL.md): quy trình nhiệm vụ.
- [PLAN.md](PLAN.md): trạng thái, quyết định, task và bằng chứng nghiệm thu.
- `backend/app`, `backend/migrations`, `backend/tests`: API/worker chung package, schema và kiểm thử.
- `frontend`: Angular; `compose.yaml`: PostgreSQL local; `spikes/t03`: thử nghiệm tách biệt.

Chỉ cập nhật tài liệu có thay đổi, không tạo thêm file quản lý tiến độ. T04 dùng tài liệu chính thức [Angular](https://angular.dev/installation), [Pydantic Settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/), [Alembic](https://alembic.sqlalchemy.org/en/latest/tutorial.html), [PostgreSQL image](https://hub.docker.com/_/postgres); kiểm tra ngày 24/12/2026. Chưa kiểm chứng hosting hoặc tích hợp OpenAI thật.
