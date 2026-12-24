# Kế hoạch triển khai đồ án

## 1. Trạng thái và cách sử dụng

- Căn cứ: BRD/URD v1.1, đặc biệt mục 9–24, 28–29; tuân thủ `AGENTS.md` và skill `crypto-project-development`.
- Hiện trạng: T06 đã có stream BTC 15m, tách nến đang chạy/đã đóng, tự bù gap và hàng đợi phân tích bền vững. PostgreSQL và ứng dụng chạy Docker; web 8080, DBeaver 55432. Chưa có chỉ báo/tín hiệu/auth; key OpenAI có trong .env nhưng chưa gọi API. Hosting chưa kiểm chứng.
- Hạn nộp: 30/01/2027, người dùng đã xác nhận. Giờ/tuần còn mở; không dùng giả định 15–20 giờ/tuần để cam kết tiến độ.
- Trạng thái task: TODO / DOING / BLOCKED / DONE; task chưa ghi trạng thái mặc định là TODO. Khi bắt đầu, thêm trạng thái vào tiêu đề; khi hoàn tất, đánh dấu checklist và thêm bằng chứng ngắn ngay dưới task.
- DONE khi đạt đầu ra và tiêu chí kiểm chứng, không chỉ khi đã viết code. Nếu bị chặn, ghi nguyên nhân và phần còn thiếu; không đổi tiêu chí để báo hoàn thành.
- Mỗi phiên chỉ đọc phần này, task đang làm, quyết định và phần BRD liên quan. Không đọc lại toàn bộ plan/BRD hoặc ghi nhật ký thao tác.
- Chi tiết hóa task sắp làm tại chỗ nếu cần; giữ nguyên mã, cập nhật phụ thuộc. Không tạo file quản lý riêng. Artifact thực nghiệm/test được lưu cùng code hoặc kết quả chạy khi thực sự phát sinh.
- Yêu cầu mẫu: “Thực hiện T01 trong PLAN.md, dùng skill crypto-project-development; kiểm chứng và cập nhật tiến độ.”

**Đã xong:** T01–T06; AI thật vẫn NOT EXECUTED, xử lý ở T19. **Đang làm:** không. **Tiếp theo:** T07 — chốt hợp đồng domain và ngữ nghĩa đánh giá. **Còn mở:** giờ/tuần, OpenAI model/ngân sách; ngưỡng vận hành cần đo ở các task liên quan. **Local:** Docker Compose đang chạy tại http://127.0.0.1:8080; worker tự stream và phục hồi BTC 15m. Git chưa commit/push tự động.

## 2. Phạm vi và quyết định

Phạm vi lập kế hoạch theo BRD: FR-01–13 và FR-17; BTCUSDT/ETHUSDT × 15m/1h, Binance USDⓈ-M perpetual USDT, TREND_V1 và baseline. Không tự đổi sang spot. FR-14–16 và FUTURE chưa nằm trong các task bắt buộc. Việc tạo plan không đồng nghĩa giảng viên đã duyệt phạm vi hoặc mọi đề xuất kỹ thuật đã được người dùng chốt.

| Quyết định | Trạng thái và mốc cần chốt |
|---|---|
| OD-01: yêu cầu học thuật | Người dùng xác nhận không cần huấn luyện ML; triển khai quy tắc + chatbot API. Không suy thành toàn bộ BRD đã được giảng viên duyệt |
| OD-02/03/11: thị trường, khung, định vị | Dùng phạm vi v1.1 để lập kế hoạch; thay đổi phải ghi nhận riêng |
| Stack và môi trường | Đã cài/build ở T04: Python 3.13.17, FastAPI 0.168.4/Pydantic 2, SQLAlchemy 2/Alembic; PostgreSQL 17.12 qua Compose, DBeaver; Angular 21/Node 24. Lock tại backend/requirements.lock và frontend/package-lock.json; local trước |
| OD-04: công thức, nhãn và thống kê | Chốt ở T07; freeze code/tham số/evaluation trước T16; delta=0,001 là ứng viên, không phải chuẩn đã xác nhận |
| OD-05: dataset và split | Chốt khoảng cụ thể, warm-up và biên target ở T14 trước khi xem kết quả test cuối |
| OD-06: AI | Người dùng có OpenAI API; T04 xác nhận key được cấu hình trong .env (không in giá trị). Chưa gọi trả phí; model/ngân sách/quyền dùng và kiểm tra context tiếng Việt cần chốt trước hoặc tại T19 |
| OD-07: tài khoản | Đề xuất seed USER/ADMIN, chưa đăng ký công khai; chốt cơ chế session ở T11 |
| OD-08: hosting | Local/demo trước; chốt nơi chạy trước T21; chưa yêu cầu mở công khai |
| OD-09: ngưỡng vận hành | Warm-up 250 nến, LIVE 30 giây, chờ target 24 giờ, polling 5 giây và các quota là đề xuất; đo/chốt theo T03/T07/T22 |
| OD-10: dữ liệu và retention | Xác minh điều khoản dùng/phân phối, giấy phép và chính sách lưu trước dùng thử ngoài nhóm ở T21 |
| OD-12: kiến thức và người thử | Chọn nguồn ở T18; người dùng trả lời “có” khi hỏi khả năng mời nhóm thử, chưa có danh sách/lịch; xác nhận và thực hiện ở T23. Chưa có chuyên gia xác nhận |
| Deadline và quỹ thời gian | Hạn nộp đã xác nhận 30/01/2027; giờ/tuần còn mở, không chặn T03. Lập lịch sau spike, giữ thời gian cho thực nghiệm, báo cáo và demo |

Khi quyết định thay đổi: cập nhật dòng tương ứng với ngày, lý do, mã yêu cầu/task và tác động. Không giữ hai cấu hình trái nhau trong plan và code.

## 3. Các mốc triển khai

Phụ thuộc chính: M0 → M1 → M2 → M3 → M4 → M5. Một số task có thể bắt đầu sớm theo phụ thuộc ghi riêng; đây không phải chỉ dẫn tạo thêm agent. Hoàn thiện từng luồng chạy được trước khi mở rộng.

### M0 — Xác minh khả năng triển khai

- [x] **T01 — Kiểm tra hiện trạng và môi trường — DONE** · Phụ thuộc: không.
  Kiểm tra repository/Git, Python, Node, Docker và khả năng chạy PostgreSQL; không tự cài hoặc thay cấu hình hệ thống ngoài phạm vi cần thiết. Hoàn thành khi có phiên bản thực tế, công cụ thiếu và trở ngại rõ ràng; phân biệt đã cài với thực sự chạy được. Ghi kết quả ngắn tại task, chưa cần scaffold ứng dụng.
  - Git `2.39.1.windows.1` chạy được; `git rev-parse --show-toplevel` và `git status --short` báo không phải repository. Chưa chạy `git init`.
  - Python `3.10.11` (launcher `py -0p` chỉ liệt kê 3.10); chạy code/import ssl, venv, ensurepip thành công; pip `25.2`. Chưa tạo venv hoặc cài dependency dự án; tương thích stack chốt ở T02.
  - Node `v24.19.0` thực thi JavaScript được; `npm.cmd --version` trả `11.17.0`. Chưa xác minh tương thích Angular hoặc build FE.
  - Docker: sau khi người dùng mở Desktop, kiểm tra lại `docker version` trả Client/Server `28.1.1`; Compose `v2.36.0-desktop.1`. `docker ps` thành công, chưa có container đang chạy. Engine đã sẵn sàng, chưa thử chạy container.
  - PostgreSQL: không có `psql`/`pg_isready` trong PATH; thư mục `PostgreSQL/16` chỉ thấy data và installation_summary.log, không có ba executable psql/pg_isready/postgres ở bin. TCP tới `127.0.0.1:5432` và `[::1]:5432` đều timeout (không kết luận mọi cổng/instance đều vắng). Chưa thể kiểm tra SQL/auth hoặc chạy DB bằng Docker khi Engine chưa sẵn sàng; không đọc dữ liệu DB cũ, không tạo/ghi đè DB.
  - Bổ sung PostgreSQL: người dùng sẽ kết nối bằng DBeaver (client, không thay PostgreSQL server). Kiểm tra lại chưa thấy listener local:5432; chưa xác định server nằm local/container/remote hoặc dùng cổng khác. Chưa có bằng chứng SQL/auth thành công; cần xác định host/port trước khi kết luận thiếu server.
  - Kết luận: T01 hoàn thành việc xác minh và ghi trở ngại. Docker Engine đã sẵn sàng; T02 cần chọn môi trường/phiên bản và đường chạy PostgreSQL; T04 cần khởi tạo Git và kiểm chứng DB/container thực tế. Chỉ cập nhật PLAN trong T01.
- [x] **T02 — Chốt nền tảng và phạm vi thực hiện — DONE** · Phụ thuộc: T01.
  Xác nhận OD-01, stack, môi trường local, deadline và thời gian có thể dành; lựa chọn kỹ thuật nhỏ được tự xử lý theo rule. Hoàn thành khi các quyết định ảnh hưởng scaffold đã rõ; mục chưa có câu trả lời vẫn ghi mở, chặn đúng task phụ thuộc thay vì giả định đã được duyệt.
  - Phần cứng xác minh qua CIM/Get-Volume: Intel i7-10870H, 8 core/16 thread; RAM 15,84 GiB (trống 3,21 GiB tại lúc đo), Windows 10 x64 build 19045; ổ C 443,58 GiB, còn 131,08 GiB. Docker Linux báo 16 CPU/8.242.151.424 byte RAM (~7,68 GiB); đây là tài nguyên VM, không phải toàn bộ đang được dùng. Đủ cơ sở thử MVP nhỏ, chưa phải bằng chứng đạt NFR/tải; chú ý RAM khi mở đồng thời IDE/browser/build/backtest. Không đổi cấu hình máy.
  - Đối chiếu nguồn chính thức: [Python lifecycle](https://devguide.python.org/versions/) ghi 3.10 hết hỗ trợ; chọn ứng viên Python 3.13 thay 3.10 cho dự án. [Angular compatibility](https://angular.dev/reference/versions) cho Angular 21 dùng Node ^24.0.0, TypeScript >=5.9 <6; Node 24.19.0 hiện có nằm trong dải. [PostgreSQL support](https://www.postgresql.org/support/versioning/) xác nhận major 17 còn hỗ trợ. Chưa cài/nâng runtime hoặc thử dependency/build; các phiên bản này là đề xuất kỹ thuật, không phải môi trường đã kiểm chứng.
  - Đề xuất local: API/worker Python cùng code domain; FE Angular chạy dev trên máy; PostgreSQL container riêng có volume của đồ án, DBeaver kết nối qua cổng local được kiểm tra lúc dựng. Không dùng lại volume/data dự án cũ; Compose đóng gói toàn bộ ở mốc triển khai. Một repo, chưa Redis/Celery/microservice; chưa chọn nhà cung cấp AI.
  - Theo yêu cầu người dùng, đã cài Python 3.13.17 x64 bằng winget (Python.Python.3.13, scope user); bộ cài từ python.org được kiểm tra hash. `py -3.13 --version`, pip 26.2.2, import ssl/sqlite3/venv/ensurepip đều thành công. Sau đó đã gỡ Python 3.10 bằng winget và bỏ đúng hai mục Python310/Scripts, Python310 khỏi user PATH, giữ Launcher. Kiểm tra với PATH nạp lại: `python`, `pip`, `py` đều gọi bản 3.13; `py -0p` chỉ còn 3.13, winget không còn gói 3.10. Interpreter tại `%LOCALAPPDATA%/Programs/Python/Python313/python.exe`; T04 tạo venv bằng `py -3.13 -m venv .venv`. Chưa tạo venv dự án; IDE/terminal cũ cần khởi động lại để nhận PATH mới. Venv dự án cũ phụ thuộc 3.10 cần được tạo lại khi dùng.
  - Bằng chứng quyết định: người dùng xác nhận “Đồng ý stack; không cần huấn luyện ML, hạn nộp là 30/01/2027”. Chốt stack/local và OD-01 như bảng trên; Python sau restart IDE đã trả 3.13.17. T02 DONE vì quyết định ảnh hưởng scaffold đã rõ; giờ/tuần còn mở chỉ ảnh hưởng lịch. Chưa bắt đầu T03.
- [x] **T03 — Thử nguồn, biểu đồ và AI ở mức nhỏ — DONE (AI NOT EXECUTED)** · Phụ thuộc: T01; quyết định liên quan của T02.
  Đối chiếu tài liệu hiện hành; thử lấy metadata/nến futures và kết nối cập nhật, thử vẽ nến, kiểm tra khả năng dùng AI tiếng Việt/context có cấu trúc khi có quyền truy cập. Không commit secret hoặc đầu tư UI hoàn chỉnh. Hoàn thành khi rủi ro nguồn/chart có bằng chứng; AI thiếu khóa ghi chưa kiểm chứng và chỉ chặn tích hợp thật. Bắt đầu tìm nhóm thử mới; sau spike ghi thứ tự ưu tiên/lịch khả thi tại đây.
  - Bằng chứng 24/12/2026: `cd spikes/t03; npm.cmd install --ignore-scripts --no-audit --no-fund`, sau đó `npm.cmd run probe` exit 0. Source và lock ở `spikes/t03/`, báo cáo `artifacts/report.json` có timestamp; lưu bốn mẫu REST và ảnh `artifacts/chart.png`. Đây là spike riêng, không phải ứng dụng/pipeline production.
  - REST `https://fapi.binance.com`: time/exchangeInfo/klines/ticker hoạt động; metadata BTCUSDT/ETHUSDT đúng PERPETUAL/USDT/TRADING. Mỗi coin/khung 15m/1h nhận 301 nến: 300 đóng theo server time và 1 preview; kiểm tra thứ tự, khoảng thời gian và OHLCV hợp lệ, không gap trong mẫu. Chưa chứng minh warm-up hội tụ, phân trang lịch sử hoặc SLA.
  - WebSocket `wss://fstream.binance.com/market/ws/btcusdt@kline_15m` nhận 3 sự kiện nến thực, đúng symbol/interval/biên timestamp. Chưa gặp `x=true`; kiểm chứng tại biên đóng nến và recovery thuộc T06/T09. Endpoint căn cứ [Binance market streams](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/ws-streams/market), REST căn cứ [market data](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data). Kết quả chỉ áp dụng mạng/máy phát triển, chưa kiểm tra hosting.
  - Lightweight Charts 5.4.0 render 300 nến bằng Chrome headless/Playwright 1.66.1, không page error; đã xem ảnh, hiển thị nguồn, thời điểm, UTC và notice/link TradingView. Notice gốc lưu `TRADINGVIEW_NOTICE` từ tag v5.4.0; xem [hướng dẫn attribution](https://tradingview.github.io/lightweight-charts/docs/5.0). Chọn thư viện này cho spike và ứng viên T04, chưa kiểm chứng tích hợp Angular/build.
  - AI NOT EXECUTED: người dùng có OpenAI API nhưng chưa cấu hình key trong các biến môi trường đã kiểm tra, chưa chọn model/ngân sách; không đọc credential ngoài dự án, không gọi trả phí, không giả lập kết quả AI. T19 phải kiểm chứng tiếng Việt/context thật khi đủ cấu hình; không chặn T04. Không gửi key qua chat.
  - Ưu tiên sau spike: T04 → T05/T06 → T07–10 để thu LIVE sớm; auth/UI và thực nghiệm theo phụ thuộc. Chưa gán lịch tuần vì giờ/tuần chưa rõ; giữ phần freeze và báo cáo/demo trước hạn 30/01/2027, không cam kết lịch từ số giờ chưa có. Nhóm thử: người dùng cho biết có thể, chưa tuyển/đặt lịch thay người dùng.

**Qua M0:** biết cách triển khai nền tảng và trạng thái tích hợp thực tế; không tuyên bố AI/provider đã hoạt động nếu chỉ dùng mock.

### M1 — Nền tảng và dữ liệu tin cậy

- [x] **T04 — Khởi tạo ứng dụng và đường chạy local — DONE** · Phụ thuộc: T02 và kết quả nguồn/chart của T03. Tham chiếu: NFR-07/12, mục 22/25.
  Tạo cấu trúc vừa đủ cho API, worker, FE, PostgreSQL; dependency lock, migration đầu, `.env.example`, health cơ bản và seed cần thiết. Hoàn thành khi chạy được API/FE/DB, migration từ DB rỗng thành công và README có lệnh đã chạy; chưa tạo toàn bộ module rỗng. Thêm kiểm tra tự động tối thiểu để dùng xuyên suốt các mốc.
  - Đã init Git (chưa commit/push), tạo .venv Python 3.13; backend/app dùng chung API/worker, migration 0001_scaffold và seed metadata idempotent. Worker chỉ heartbeat, chưa ingest hoặc phát tín hiệu; chưa tạo user demo trước T11. Pydantic đọc .env riêng, SecretStr/hide_input_in_errors; giữ key có sẵn, không gọi OpenAI.
  - PostgreSQL image 17.12-bookworm, volume riêng khoaluan-crypto_postgres_data, bind 127.0.0.1:55432; Compose healthy. DB khoaluan_crypto/user khoaluan, mật khẩu riêng trong .env; README có kết nối DBeaver. Không dùng hoặc sửa data dự án cũ. Migration từ DB rỗng, seed hai lần và worker --once đã chạy thật.
  - Kiểm chứng: `python -m pip install -r backend/requirements.lock` và `pip check` pass; `ruff check backend`, `ruff format --check backend` pass; `python -m pytest -q`: 3 passed. Test dùng PostgreSQL thật với DB t04_test_<uuid> riêng, kiểm tra uninitialized/unreachable→503, migration upgrade lặp/downgrade/upgrade, seed không trùng, heartbeat mới/cũ; không dùng SQLite thay thế.
  - Angular standalone, proxy cùng origin, polling trạng thái 5s và trang empty minh bạch. Đã chạy `npm.cmd run build`, `npm.cmd start`; Chrome desktop/mobile kiểm tra API qua proxy 200, DB/worker ready, không page error/tràn ngang; mô phỏng 503 rồi gỡ mô phỏng thì UI tự phục hồi. Ảnh local `.artifacts/t04/desktop.png`, `mobile.png` (Git ignore), không phải kiểm thử tải/usability.
  - Đã thêm CI lint/format/PostgreSQL tests/build FE; chỉ các lệnh local được xác minh, chưa chạy trên GitHub. `git check-ignore` xác nhận .env/.venv/node_modules bị bỏ qua; scan giá trị key/password không thấy trong file text có thể được Git theo dõi. Dev servers đã dừng sau kiểm tra, DB giữ chạy; README ghi đủ lệnh và cách dừng để tránh EADDRINUSE.
  - Bổ sung theo yêu cầu người dùng 24/12/2026: chuyển cách chạy chính sang Compose toàn bộ để không cần ba terminal. Thêm Dockerfile backend/FE, .dockerignore và Nginx proxy; giữ volume DB/cổng DBeaver 55432. Chạy `docker compose up --build -d --wait`: DB/API/worker/frontend healthy, init migration+seed Exited(0) đúng thiết kế; không phát sinh chức năng nghiệp vụ mới hoặc chi phí AI.
  - Kiểm chứng Docker/Linux: 3 test PostgreSQL pass trong container, worker --check phân biệt heartbeat mới/cũ; Chrome qua cổng 8080 không page error; /api/v1/system/status, health/docs/openapi HTTP 200, /.env 404. Đã stop rồi up lại, metadata còn nguyên và dịch vụ ready; ảnh `.artifacts/t04/docker.png`. Không có .env trong image; key chỉ truyền API runtime, worker không nhận key. Đã dừng đúng các tiến trình local cũ của repository, giữ bộ Docker chạy.
- [x] **T05 — Metadata, ticker và lịch sử BTC 15m — DONE** · Phụ thuộc: T04. Tham chiếu: FR-02/03/04, BR-01–05, AT-01/02.
  Adapter nguồn, schema symbol/ticker/candle/sync, tải lịch sử có phân trang; kiểm tra OHLCV, thứ tự, numeric precision và unique key. Xếp hạng đúng số/quoteVolume/cửa sổ 24h, loại tài sản không hợp lệ. Hoàn thành khi có dữ liệu BTC 15m liên tục và fixture chứng minh lọc, sắp xếp, nhận lặp không trùng.
  - Migration 0002_market_data: market_symbols, market_ticker_snapshots, candles, candle_corrections, sync_states. Decimal/NUMERIC(38,18), unique identity và OHLCV constraints; canonical closed candles bất biến khi tải lại, correction riêng; không tạo decision hoặc LIVE giả.
  - Adapter REST công khai theo tài liệu Binance đã đối chiếu; timeout và retry có giới hạn/backoff/jitter, tôn trọng Retry-After trong phạm vi chờ cho phép, HTTP 418 không retry. Import CLI có phân trang/range cố định và kiểm tra gap; state ghi timestamp nguồn, lần thử/thành công và watermark, không tự nội suy. Catalog hỗ trợ Unicode, lọc PERPETUAL/USDT/TRADING/COIN cho ranking và cấu hình loại trừ.
  - Bằng chứng thật 24/12/2026: `docker compose exec -T worker python -m app.market.sync --bars 1200 --page-size 499` COMPLETE: 983 metadata, 515 eligible/ticker; 1200 nến đóng BTC 15m qua 3 trang, không gap/correction. Tải lặp cùng khoảng: inserted=0; SQL đối chiếu total=distinct identity=1200. Mẫu phủ 11/12 19:30 UTC đến 24/12 07:30 UTC, chỉ là dữ liệu triển khai. Báo cáo `.artifacts/t05/import.json`, `reimport.json`; không coi là báo cáo đánh giá chiến lược.
  - API GET /api/v1/markets và /symbols/BTCUSDT/candles đọc DB; query có giới hạn, thứ tự số và tie-break symbol, giá/volume gốc là chuỗi chính xác. Snapshot lỗi giữ source time/batch cũ và STALE; ticker dùng ngưỡng hiển thị tạm 120s trên cả batch và từng dòng (rà lại T06), không phải SLA đã chốt. Lịch sử BTC 15m được bật, tổ hợp khác trả lỗi chứ không tự ingest; auth chờ T11, chỉ mở loopback.
  - `ruff check`, `ruff format --check` pass; 17 test pass cả Windows và Docker/PostgreSQL thật: lọc/sort 9/100, precision/NaN, phân trang/sai thứ tự/nhận trùng, preview/gap, correction bất biến, lỗi nguồn và timestamp cũ, retry/ban; migration check/downgrade/upgrade vẫn pass. Docker build/health pass; Chrome báo đã nhập lịch sử, không page error; 3 ranking/candle API HTTP 200 qua Nginx. Bằng chứng `.artifacts/t05/http.json`, `status.png`. AT-02 mới kiểm tra phần nến; decision, WebSocket recovery và job bền vững chưa thực hiện (T06/T09).
- [x] **T06 — Cập nhật nến và phục hồi bền vững — DONE** · Phụ thuộc: T05. Tham chiếu: FR-04/13, BR-06–10, AT-02/03/04/12.
  Tách current/closed candles; watermark, reconnect/backoff/backfill; lưu nến đóng và công việc phân tích bền vững. Claim job nguyên tử, lease/attempt/recovery; scheduler không nhân theo API process. Hoàn thành khi restart/gián đoạn 5 phút có bù gap, không nhân job; draft cũ không ghi đè nến đóng; trạng thái nguồn và thiếu dữ liệu truy vấn được. Decision chưa được tính cho tới T09.
  - WebSocket BTC 15m, reconnect/backoff và REST recovery; advisory lock chỉ cho một worker điều phối. Nến đóng + job commit nguyên tử, unique key chống trùng; claim đồng thời, lease/token và giới hạn retry. Nến preview riêng, watermark không lùi; API/UI công khai FRESH/STALE/INCOMPLETE, gap và backlog độc lập heartbeat.
  - Bằng chứng 24/12/2026: ngắt mạng worker thật 300,27 giây qua biên đóng nến; API/DB vẫn phục vụ, worker tự lấy lại quyền điều phối và bù 1 nến, missing=0, nguồn trở lại FRESH. SQL: 1202 nến/1202 identity, 3 job/3 key, không preview chồng nến đóng. Báo cáo `.artifacts/t06/network-outage.json`; script tái hiện `scripts/smoke_network_outage.py`.
  - 24 test pass trên Windows và Docker/PostgreSQL; kiểm tra rollback, sự kiện muộn, gap/recovery, job claim/lease và leader. Ruff/format, migration và Docker build/health pass; Chrome desktop/mobile không lỗi, không tràn ngang. Bằng chứng `.artifacts/t06/`.
  - Job phân tích vẫn QUEUED, chưa có decision hoặc SUCCESS giả; backfill luôn REPLAY. T09 phải kiểm tra lại deadline LIVE khi xử lý backlog. Các mặc định 30 giây/chu kỳ recovery 60 giây là cấu hình kỹ thuật tạm, chưa chốt SLA; nghiệm thu decision của AT-02/03/04 còn ở T09, tải/hosting ở T21/T22.

**Qua M1:** có pipeline BTC 15m dùng được sau restart; nhận lặp, gap và dữ liệu chưa đóng được xử lý có bằng chứng.

### M2 — Một vòng nhận định và đánh giá hoàn chỉnh

- [ ] **T07 — Chốt hợp đồng domain và ngữ nghĩa đánh giá** · Phụ thuộc: T05. Tham chiếu: BR-11–15/18–20, mục 14–16.
  Chốt công thức/seed/dung sai, timeline reference→target, trạng thái, eligible và mẫu số khi pending/invalid/late. Làm rõ thiếu dữ liệu được lưu decision thế nào nhưng không thành tín hiệu hợp lệ; liên kết version snapshot/strategy/evaluation và cách giữ input khi correction. Hoàn thành khi có quyết định cùng ví dụ biên để T08/T10/T15 triển khai nhất quán; không tự đổi nghiệp vụ BRD.
- [ ] **T08 — Chỉ báo, TREND_V1 và baseline thuần** · Phụ thuộc: T07. Tham chiếu: FR-06, BR-19/20, AT-05/06.
  EMA/RSI/ATR/relative volume, bối cảnh hiện tại, UP/DOWN/ABSTAIN và reasons cấu trúc; ATR và khung 1h chưa là bộ lọc TREND_V1. Hoàn thành khi fixture có đáp án kiểm tra seed, RSI biên, volume=0 và điều kiện ngưỡng; domain không gọi HTTP/DB, baseline dùng chung đầu vào.
- [ ] **T09 — Lưu snapshot và phát decision có phiên bản** · Phụ thuộc: T06/T08. Tham chiếu: FR-06/07/12, AT-02/03/04/08/16.
  Strategy version bất biến, active pointer, input reference/hash, snapshot/reasons; worker xử lý job idempotent. Tách LIVE/REPLAY/BACKTEST, ghi độ trễ và late; không hồi tố phiên bản hoặc đổi hướng đã phát. Hoàn thành khi cùng nến nhận lại chỉ có một decision/version/mode thích hợp; correction giữ lịch sử và evidence_status ban đầu là EXPERIMENTAL.
- [ ] **T10 — Evaluator và vòng đời kết quả** · Phụ thuộc: T09. Tham chiếu: FR-07, BR-12–15, AT-07/08.
  Lấy đúng target candle, đánh giá return/actual, xử lý pending/missing/invalid và quét phục hồi. Hoàn thành khi ±delta đều FLAT, ABSTAIN không có thắng/thua hướng, chưa đến target không có kết quả; retry không trùng và direction gốc không đổi. Bắt đầu ghi nhận LIVE liên tục để tích lũy bằng chứng; replay chỉ phục vụ lịch sử/demo.
- [ ] **T11 — Xác thực và quyền nền tảng** · Phụ thuộc: T04; có thể làm sớm, phải xong trước mở API ứng dụng cho nhiều tài khoản. Tham chiếu: FR-01, NFR-05–08, AT-10.
  Seed USER/ADMIN, hash mật khẩu, login/logout/me, session thu hồi, CSRF nếu cookie, CORS và rate limit login. Hoàn thành khi logout vô hiệu phiên, USER không gọi ADMIN, lỗi đăng nhập không lộ tài khoản và có mẫu kiểm tra quyền tài nguyên để các module sau dùng lại.
- [ ] **T12 — API đọc và giao diện phân tích đầu tiên** · Phụ thuộc: T10/T11. Tham chiếu: FR-03/05/06/07/17, UI-01–04, AT-04/06/12.
  Login, thị trường, nến/snapshot, nhận định và lịch sử cơ bản; contract data/meta/request_id, phân trang/allowlist. Polling có trạng thái loading/empty/error/stale; preview, context, reference/target và lý do rõ ràng. Hoàn thành khi BTC 15m đi trọn từ nguồn tới kết quả trên UI, số khớp DB/API; đổi context không nhận response cũ. Tooltip có nguồn hoàn thiện ở T18/T20.

**Qua M2:** một luồng end-to-end có quyền truy cập, có tín hiệu LIVE được ghi trước kết quả, có thể giải thích và đánh giá lại từ input đã lưu.

### M3 — Đủ phạm vi và thực nghiệm tái hiện được

- [ ] **T13 — Mở đủ BTC/ETH × 15m/1h** · Phụ thuộc: T12. Tham chiếu: BO-02, FR-04/05/06, AT-06.
  Mở bằng cấu hình pipeline chung, warm-up và kiểm tra hội tụ; ghép bối cảnh 1h theo thời điểm đã đóng. Hoàn thành khi cả bốn tổ hợp có dữ liệu/decision/evaluation và fixture chứng minh 15m không đọc nến 1h tương lai; UI phân biệt xu hướng hiện tại và dự báo.
- [ ] **T14 — Chốt dataset và quy trình thực nghiệm** · Phụ thuộc: T07 và kiểm tra nguồn T03; làm trước khi đánh giá test cuối.
  Chọn khoảng lịch sử cụ thể, split theo thời gian, warm-up ngoài vùng chấm điểm, xử lý target vượt biên, thiếu dữ liệu và tập so sánh baseline. Hoàn thành khi có manifest/config version lưu được phạm vi, data/code version và quy tắc freeze; ghi quyết định ngắn tại task. Không chọn split/delta bằng kết quả test cuối.
- [ ] **T15 — Backtest job và metrics** · Phụ thuộc: T10/T11/T13/T14. Tham chiếu: FR-08/09, UC-06, AT-07/09/10/14.
  Tạo/query job có owner, idempotency và quota; trạng thái QUEUED/RUNNING/SUCCESS/FAILED/CANCELED, giới hạn tài nguyên không chặn ingest. Dùng chung domain, lưu run/config/input/version; tính coverage, hit rate, precision/recall, confusion và loại mẫu. Hoàn thành khi dữ liệu nhỏ cho đúng đáp án, mẫu số 0 là N/A và chạy lặp cho cùng kết quả; so baseline trên tập chung và tập có tín hiệu.
- [ ] **T16 — Freeze v1 và chạy đánh giá độc lập** · Phụ thuộc: T15 và quyết định T07/T14 đã chốt. Tham chiếu: BR-20, BO-03, AT-09/16.
  Đóng băng code/tham số/evaluation rồi chạy test cuối; lưu kết quả theo coin/khung/giai đoạn/mode, số mẫu và hạn chế. Hoàn thành khi tái hiện được báo cáo baseline/TREND_V1, giữ cả kết quả kém và mẫu bị loại. Chỉ chuyển EVALUATED khi có báo cáo truy vết; không suy thành hiệu quả hoặc lợi nhuận. Thử nghiệm điều chỉnh sau đó phải mang phiên bản mới và nêu giới hạn độc lập.
- [ ] **T17 — Trang hiệu quả và quản trị cá nhân** · Phụ thuộc: T15. Tham chiếu: FR-08/09/10/12/13, UI-04/05/07/08, AT-10/12/14.
  Hoàn thiện filter lịch sử/thống kê, backtest form/job, watchlist và admin cặp/version/job/audit. Hoàn thành khi watchlist không trùng/không tự bật ingest; chặn owner khác đọc chat/job/watchlist; admin đổi version không sửa quá khứ, retry không trùng; khởi tạo cặp thể hiện đúng trạng thái. Mở đủ UI, API và backend cho các thao tác; không coi bảng endpoint sơ bộ là danh sách đầy đủ.

**Qua M3:** đủ bốn tổ hợp, có thực nghiệm độc lập và baseline, các chức năng tài khoản/quản trị cốt lõi chạy được.

### M4 — Giải thích và trợ lý AI

- [ ] **T18 — Kho kiến thức có nguồn và nội dung tại chỗ** · Phụ thuộc: T08; có thể bắt đầu trước M3. Tham chiếu: FR-17, BR-21, AT-16.
  Nội dung EMA/RSI/ATR/volume với source_url/publisher/verified_at/content_version, vai trò và giới hạn; không cần vector DB. Hoàn thành khi nguồn đã đối chiếu, nội dung dự thảo chưa được công bố như xác nhận; tooltip lấy cùng định nghĩa với domain và có context giá trị thực tế.
- [ ] **T19 — Backend chat có context và hạn mức** · Phụ thuộc: T11/T13/T18; OD-06 đã chốt, có quyền truy cập provider. Tham chiếu: FR-11, BR-16/17/21, AT-10/11/16.
  Hội thoại riêng/xóa, ba intent MUST, whitelist tool có schema/quyền; dẫn chiếu knowledge/snapshot/signal, ưu tiên coin được hỏi rõ. Timeout/quota/budget, usage log không lộ secret, fallback khi thiếu hoặc không xác minh được. Hoàn thành khi tích hợp thật phân biệt kiến thức/phân tích/nhận định, không tự đổi direction hoặc bịa số/nguồn; lỗi chat không ảnh hưởng worker.
- [ ] **T20 — Tích hợp chat và nghiệm thu trải nghiệm phân tích** · Phụ thuộc: T12/T17/T19. Tham chiếu: FR-11/17, UI-03/06, AT-11/16.
  Chat theo ngữ cảnh trên trang phân tích, nguồn có thể truy vết, trạng thái quota/lỗi, giao diện nhỏ và màu kèm chữ. Chạy bộ ít nhất 30 câu gồm dữ liệu, xung đột, thiếu, ngoài phạm vi và injection, lưu câu trả lời/rubric/kết quả. Hoàn thành khi đạt tiêu chí dữ liệu/nguồn trong bộ kiểm thử, đổi cách hỏi không đổi nhận định; ghi hạn chế, không khẳng định mọi câu tương lai đều đúng.

**Qua M4:** đủ ba intent AI, có kiến thức nguồn/version, giải thích tại chỗ và kết quả bộ câu hỏi cố định.

### M5 — Vận hành, nghiệm thu và bàn giao

- [ ] **T21 — Đóng gói demo và backup/restore** · Phụ thuộc: T17; có thể dựng sớm, tích hợp lại sau T20. Tham chiếu: NFR-07/10–12, AT-13.
  Compose/reverse proxy/HTTPS phù hợp nơi chạy, env/secret, retention, backup lịch và restore DB mới; migration triển khai một lần, health và rollback có hướng dẫn. Hoàn thành khi seed/migration/restore chạy thực tế, đối chiếu dữ liệu, ghi cấu hình đo; chốt OD-08/10 trước dùng ngoài nhóm. Hoàn thiện CI cho lint/domain/DB migration/build FE/image và kiểm tra secret theo công cụ đã chọn.
- [ ] **T22 — Kiểm tra recovery, tải và giới hạn** · Phụ thuộc: T20/T21. Tham chiếu: NFR-01–12, AT-02/03/08/10/12/14.
  Chạy mất nguồn/dừng worker/restart, backlog/lease, truy cập chéo và quota; đo API p95 (đề xuất ≤1s/20 user/≤1.000 nến), xử lý nến p95 (≤10s), LIVE late, timeout AI và thời gian restore. Hoàn thành khi có điều kiện đo/kết quả, cảnh báo UI đúng và không nhân dữ liệu; mục chưa đạt phải có xử lý hoặc hạn chế công khai, không tự hạ mục tiêu rồi coi pass.
- [ ] **T23 — Thử mức hiểu với người mới** · Phụ thuộc: T20; nhóm được chuẩn bị từ T03. Tham chiếu: BO-07, NFR-13, AT-15.
  Thử thăm dò 5 người nếu tiếp cận được; lưu câu trả lời về quan sát/dự báo/kết quả, thời hạn, ABSTAIN, lý do và lịch sử; mục tiêu 4/5 hiểu đúng theo BRD. Hoàn thành khi có bằng chứng hoặc ghi NOT EXECUTED/lý do/hạn chế nếu chưa tuyển được; không dùng tác giả thay cả nhóm hoặc suy thành hiệu quả dự báo. Ghi kết quả usability tách khỏi test thuật toán.
- [ ] **T24 — Rà nghiệm thu và đóng gói khóa luận** · Phụ thuộc: T16/T20/T21/T22 và trạng thái T23 được ghi trung thực. Tham chiếu: mục 21/28.
  Rà toàn bộ MUST, NFR và AT-01–16 bằng đường dẫn test/artifact có thật; sửa lỗi nghiêm trọng trước bàn giao. Hoàn thiện README local/deploy/restore, ERD/OpenAPI, báo cáo thực nghiệm và hạn chế, slide/video, tag source và demo replay khi mất mạng. Hoàn thành khi có demo end-to-end trên môi trường sạch và hồ sơ có bằng chứng; không tuyên bố nghiệm thu đầy đủ khi còn mục thiếu hoặc sai dữ liệu/quyền/lịch sử.

**Qua M5:** bản bàn giao chạy lại được, có kết quả thực nghiệm và trạng thái nghiệm thu trung thực. Viết phần báo cáo liên quan và lưu bằng chứng ngay khi xong từng mốc, không chờ T24 mới bắt đầu.

## 4. Kiểm soát độ bao phủ và tiến độ

| Yêu cầu | Task chính |
|---|---|
| FR-01 | T11, kiểm tra quyền tiếp tục ở T15/T17/T19/T22 |
| FR-02/03/04 | T05/T06/T12/T13 |
| FR-05/06/07 | T07–10/T12/T13 |
| FR-08/09 | T14–17 |
| FR-10 | T17 |
| FR-11 | T18–20 |
| FR-12/13 | T06/T09/T17/T21/T22 |
| FR-17 | T12/T13/T18/T20/T23 |
| AT-01–06 | T05/T06/T08/T09/T12/T13 |
| AT-07–10 | T10/T11/T15/T16/T17 |
| AT-11–16 | T19–24; AT-16 có chuẩn bị từ T09/T18 |

- Ưu tiên đưa T09/T10 vào chạy LIVE sớm; dữ liệu LIVE phải ghi trước kết quả, không thể dựng bù bằng backtest.
- Khi thiếu thời gian, bỏ SHOULD/FUTURE trước; thu gọn hình thức UI, giữ đủ hành vi MUST. Cắt intent chat hoặc MUST khác là thay đổi phạm vi phải ghi nhận, không tự đánh dấu hoàn thành.
- Sau T03 mới gán lịch theo thời gian thực tế; chừa mốc freeze tính năng và khoảng riêng cho sửa lỗi/báo cáo/rehearsal. Không cam kết ngày hoàn thành từ kế hoạch chưa có số đo.
- Bằng chứng task ghi gọn: lệnh kiểm tra + kết quả + đường dẫn artifact/test nếu có. Không lưu output dài, secret hoặc toàn bộ hội thoại vào file này.
