# TaskFlow AI: dự án học Backend FastAPI

[![CI](https://github.com/Tynab/backend-fastapi-intro/actions/workflows/ci.yml/badge.svg)](https://github.com/Tynab/backend-fastapi-intro/actions/workflows/ci.yml)

Dự án quản lý công việc cho nhân viên: đăng ký, đăng nhập, tạo và giao việc, cập nhật tiến độ, và hỏi chatbot AI về những công việc mình được phép xem. Có giao diện web đơn giản tại `/` để thử API; trọng tâm học là code backend.

## Chạy nhanh

Yêu cầu Python 3.11 trở lên (CI chạy trên 3.11, 3.12 và 3.13).

```bash
git clone https://github.com/Tynab/backend-fastapi-intro.git
cd backend-fastapi-intro
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
uvicorn app.main:app --reload
```

Mở `http://127.0.0.1:8000/` để dùng ứng dụng và `http://127.0.0.1:8000/docs` để xem hợp đồng API. Database mới ban đầu chỉ có các bảng rỗng; chưa có tài khoản hoặc công việc mẫu.

**Chatbot dùng OpenAI:** điền `OPENAI_API_KEY` vào `.env` và chọn model tài khoản của bạn có quyền truy cập qua `OPENAI_MODEL`. API key chỉ nằm ở backend. Nếu chưa có key, đặt `AI_MODE=demo` rồi khởi động lại server; chatbot sẽ trả lời bằng quy tắc mẫu và hiển thị rõ đây là chế độ demo. Chế độ mặc định `AI_MODE=openai` trả HTTP 503 cho `/api/chat` khi thiếu key, không giả vờ là AI thật. Code gọi [Responses API theo OpenAI Docs](https://developers.openai.com/api/docs/guides/text).

### Chạy bằng Docker Compose

Cách này dựng cả ứng dụng và PostgreSQL 17, không cần cài Python:

```bash
cp .env.example .env
# Mở .env, đặt POSTGRES_PASSWORD (chữ và số), và AI_MODE=demo nếu chưa có OpenAI key
docker compose up --build
```

Mở `http://127.0.0.1:8000/`. Dữ liệu nằm trong volume `db-data`; `docker compose down --volumes` sẽ xóa sạch. Trong Compose, `DATABASE_URL` luôn trỏ tới container `db`, giá trị `DATABASE_URL` trong `.env` không được dùng. Cổng 8000 chỉ mở trên máy của bạn (`127.0.0.1`).

### Biến môi trường

| Biến | Mặc định | Ý nghĩa |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite:///./task_manager.db` | Database SQLAlchemy. Chấp nhận URL `postgresql://` của Supabase |
| `AI_MODE` | `openai` | `openai` gọi OpenAI thật; `demo` trả lời theo quy tắc mẫu |
| `OPENAI_API_KEY` | trống | Bắt buộc khi `AI_MODE=openai` |
| `OPENAI_MODEL` | `gpt-5-mini` | Model tài khoản của bạn được dùng |
| `AI_MAX_REQUESTS_PER_HOUR` | `30` | Số câu hỏi chatbot tối đa mỗi người mỗi giờ |
| `COOKIE_SECURE` | `false` | Đặt `true` khi chạy qua HTTPS |
| `LOGIN_MAX_FAILURES` | `10` | Số lần sai mật khẩu (theo email và IP) trước khi bị chặn 15 phút |
| `POSTGRES_PASSWORD` | trống | Chỉ dùng cho Docker Compose, bắt buộc khi chạy Compose |

Giá trị sai (ví dụ `AI_MODE=gpt` hay `COOKIE_SECURE=maybe`) làm server dừng ngay lúc khởi động với thông báo nói rõ biến nào sai, thay vì chạy với cấu hình ngoài ý muốn.

### Dùng PostgreSQL trên Supabase

Dự án dùng SQLAlchemy nên có thể đổi `DATABASE_URL` từ SQLite sang PostgreSQL của Supabase. Vào **Supabase Dashboard → Connect**, sao chép URL **Direct connection** cho backend có IPv6 (hoặc gói có IPv4 add-on); nếu mạng chỉ có IPv4, chọn **Session pooler** ở cổng 5432. Dán URL vào `.env`, thay mật khẩu mẫu và thêm `sslmode=require`:

```env
DATABASE_URL=postgresql://postgres.<PROJECT_REF>:<PASSWORD>@<POOLER_HOST>:5432/postgres?sslmode=require
```

Đây chỉ là **mẫu hình dạng URL**: lấy hostname, username và port thực tế từ nút Connect của dự án, không tự ghép địa chỉ. Nếu mật khẩu có ký tự đặc biệt như `@`, `#`, `?`, `&` thì cần URL-encode. Dự án tự đổi tiền tố `postgresql://` sang driver `postgresql+psycopg://`. Khởi động lại server để SQLAlchemy tạo các bảng còn thiếu. Giữ `.env` ngoài Git và chỉ dùng URL database tại backend. Supabase khuyên dùng SSL; có thể cấu hình xác thực chứng chỉ mạnh hơn bằng `sslmode=verify-full` và CA của dự án. Xem [hướng dẫn kết nối của Supabase](https://supabase.com/docs/guides/database/connecting-to-postgres).

Việc đổi database **không tự chuyển dữ liệu** từ file SQLite cũ sang Supabase. Đăng nhập vẫn dùng bảng `users` và `login_sessions` của dự án, chưa dùng Supabase Auth. Với ứng dụng thật, hãy thay `create_all()` bằng migration Alembic trước khi thay đổi schema.

## Quy trình đăng ký, đăng nhập và sử dụng

### Trên giao diện web

1. **Tạo tài khoản nhân viên:** mở `http://127.0.0.1:8000/`, chọn **Đăng ký**, nhập họ tên, email và mật khẩu từ 10 ký tự. Sau khi đăng ký thành công, giao diện tự đăng nhập. Email đã tồn tại sẽ bị từ chối.
2. **Đăng nhập lần sau:** chọn **Đăng nhập**, nhập email và mật khẩu. Backend kiểm tra mật khẩu đã hash bằng Argon2 và cấp cookie phiên `task_session` dạng HttpOnly, có hạn 7 ngày. Trình duyệt tự gửi cookie cho các yêu cầu `/api`; không cần nhập lại mật khẩu cho từng thao tác. Khi phiên hết hạn, giao diện tự quay về màn hình đăng nhập.
3. **Tạo và giao công việc:** trong mục **Danh sách công việc**, nhập tên, mô tả, người thực hiện, mức ưu tiên và hạn hoàn thành rồi bấm **Tạo công việc**. Nếu tự làm, chọn tên mình. Danh sách nhân viên chỉ xuất hiện sau khi họ đã đăng ký.
4. **Theo dõi và cập nhật:** cả người tạo và người được giao đều thấy công việc trong danh sách của mình, có thể đổi trạng thái **Cần làm → Đang làm → Hoàn thành**. Chỉ người tạo được sửa tên, mô tả, ưu tiên, hạn, người được giao hoặc xóa công việc.
5. **Hỏi chatbot:** nhập câu hỏi như “Tôi còn việc ưu tiên cao nào?” ở mục **Trợ lý công việc**. Backend lấy các công việc người đang đăng nhập được quyền xem rồi mới gửi context cho OpenAI. Trợ lý chỉ trả lời, không tạo hoặc sửa công việc. Lịch sử chat chỉ hiển thị cho chính tài khoản đó.
6. **Đăng xuất:** bấm **Đăng xuất** để hủy phiên ở database và xóa cookie. Các API công việc và chatbot sẽ trả `401` cho đến khi đăng nhập lại.

Để thử luồng giao việc giữa hai nhân viên, tạo tài khoản Lan và Minh trong **hai trình duyệt hoặc hai hồ sơ trình duyệt riêng**. Hai tab cùng một trình duyệt thường dùng chung cookie đăng nhập nên sẽ không duy trì hai tài khoản độc lập.

### Gọi API trực tiếp để học backend

Các lệnh dưới đây giả sử server đang chạy trên `127.0.0.1:8000`. Đăng ký trước, sau đó đăng nhập và lưu cookie phiên vào file tạm:

```bash
curl -X POST http://127.0.0.1:8000/api/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"name":"Lan","email":"lan@example.com","password":"password1234"}'

curl -X POST http://127.0.0.1:8000/api/auth/login \
  -H 'Content-Type: application/json' \
  -c /tmp/taskflow-cookies.txt \
  -d '{"email":"lan@example.com","password":"password1234"}'
```

Dùng `-b /tmp/taskflow-cookies.txt` cho các yêu cầu cần đăng nhập. Xem ID nhân viên ở `/api/users` trước khi giao việc; bỏ `assignee_id` nếu muốn tự nhận:

```bash
curl -b /tmp/taskflow-cookies.txt http://127.0.0.1:8000/api/users

curl -X POST http://127.0.0.1:8000/api/tasks \
  -H 'Content-Type: application/json' \
  -b /tmp/taskflow-cookies.txt \
  -d '{"title":"Chuẩn bị báo cáo tuần","description":"Tổng hợp tiến độ","priority":"high","due_date":"2026-11-01"}'

curl -b /tmp/taskflow-cookies.txt http://127.0.0.1:8000/api/tasks

curl -X PATCH http://127.0.0.1:8000/api/tasks/1 \
  -H 'Content-Type: application/json' \
  -b /tmp/taskflow-cookies.txt \
  -d '{"status":"doing"}'

curl -X POST http://127.0.0.1:8000/api/chat \
  -H 'Content-Type: application/json' \
  -b /tmp/taskflow-cookies.txt \
  -d '{"message":"Tôi nên ưu tiên công việc nào?"}'

curl -X POST -b /tmp/taskflow-cookies.txt http://127.0.0.1:8000/api/auth/logout
```

Thay `/api/tasks/1` bằng ID công việc nhận được sau khi tạo. Nếu chưa cấu hình OpenAI, đặt `AI_MODE=demo` trong `.env` rồi khởi động lại server trước khi thử `/api/chat`; nếu giữ `AI_MODE=openai` mà không có key, endpoint này trả `503`.


## Chức năng và quyền

| Chức năng | Quyền |
| --- | --- |
| Đăng ký, đăng nhập, đăng xuất | Bất kỳ người dùng nào; đăng ký mở cho mục đích học tập |
| Xem danh sách nhân viên | Người đã đăng nhập; chỉ trả ID và tên |
| Tạo công việc, chọn người được giao | Người đã đăng nhập |
| Xem công việc | Người tạo hoặc người được giao |
| Sửa nội dung, ưu tiên, hạn, người được giao; xóa | Người tạo |
| Đổi trạng thái | Người tạo hoặc người được giao |
| Hỏi chatbot, xem lịch sử chat | Người đã đăng nhập; dữ liệu tách theo tài khoản |

Chatbot chỉ nhận tối đa 50 công việc mới nhất mà người hỏi được quyền xem, 6 tin nhắn gần nhất và tối đa 2.000 ký tự câu hỏi. Chatbot **chỉ đọc và tư vấn**, không tự sửa database. Giới hạn mặc định 30 lượt gọi/người/giờ để kiểm soát chi phí, và mỗi người chỉ có một câu hỏi được xử lý tại một thời điểm, nên không thể gửi dồn nhiều câu cùng lúc để vượt giới hạn. Câu hỏi bị lỗi phía OpenAI không bị tính lượt. Chỉ dùng dữ liệu thử nghiệm khi học.

### Các lớp bảo vệ có sẵn

- **Mật khẩu:** hash bằng Argon2; hash cũ yếu hơn được nâng cấp tự động khi đăng nhập. Email không tồn tại và mật khẩu sai trả cùng một thông báo, và thời gian phản hồi như nhau.
- **Đoán mật khẩu:** sau `LOGIN_MAX_FAILURES` lần sai cho cùng email từ cùng IP, đăng nhập bị chặn 15 phút (`429`, kèm `Retry-After`). Khóa theo cặp email và IP để người khác không thể khóa tài khoản của bạn từ máy họ.
- **Phiên:** token ngẫu nhiên, database chỉ lưu SHA-256 của token. Đăng nhập lại trên cùng trình duyệt thu hồi phiên cũ; phiên hết hạn được dọn khi có người đăng nhập.
- **CSRF:** cookie `SameSite=Lax`, và mọi yêu cầu ghi có header `Origin` khác domain bị chặn `403`.
- **Header bảo mật:** `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, và Content-Security-Policy cho giao diện web.

## API chính

| Method | Endpoint | Ý nghĩa |
| --- | --- | --- |
| `POST` | `/api/auth/register` | Tạo tài khoản |
| `POST` | `/api/auth/login` | Đăng nhập, cấp cookie phiên HttpOnly |
| `POST` | `/api/auth/logout` | Hủy phiên |
| `GET` | `/api/auth/me` | Xem tài khoản hiện tại |
| `GET` | `/api/users` | Lấy danh sách người được giao |
| `GET`, `POST` | `/api/tasks` | Liệt kê, tạo việc |
| `GET`, `PATCH`, `DELETE` | `/api/tasks/{id}` | Xem, sửa, xóa việc |
| `GET` | `/api/chat/history` | Lịch sử chatbot cá nhân |
| `POST` | `/api/chat` | Hỏi chatbot |
| `GET` | `/api/health` | Kiểm tra server và database (trả `503` khi mất kết nối database) |

### Mã lỗi thường gặp

| Mã | Khi nào |
| --- | --- |
| `401` | Chưa đăng nhập, phiên hết hạn, hoặc sai email/mật khẩu |
| `403` | Không có quyền (ví dụ người được giao sửa tên việc), hoặc yêu cầu ghi đến từ trang web khác |
| `404` | Công việc không tồn tại hoặc bạn không được xem |
| `409` | Email đã được đăng ký |
| `422` | Dữ liệu gửi lên không hợp lệ |
| `429` | Sai mật khẩu quá nhiều lần, hết lượt chatbot trong giờ, hoặc câu hỏi trước chưa trả lời xong |
| `502`, `503` | OpenAI lỗi, hoặc chưa cấu hình `OPENAI_API_KEY` |

## Cấu trúc code

```text
app/
  main.py          # Khởi tạo app, database, middleware và gắn router
  routers/
    auth.py        # Đăng ký, đăng nhập, đăng xuất
    tasks.py       # Nhân viên và CRUD công việc
    chat.py        # Chatbot và lịch sử chat
    system.py      # Trang chủ và health check
  schemas.py       # Request/response Pydantic
  models.py        # Bảng SQLAlchemy
  database.py      # Engine và session database
  dependencies.py  # DB session và xác thực người dùng
  security.py      # Hash mật khẩu và quản lý phiên đăng nhập
  task_service.py  # Truy vấn công việc theo quyền
  middleware.py    # Kiểm tra nguồn yêu cầu
  ai_service.py    # Lời gọi OpenAI, prompt, chế độ demo
  config.py        # Đọc và kiểm tra cấu hình môi trường
  static/          # Giao diện để thử API
tests/
  conftest.py      # Fixture: app riêng cho mỗi test, SQLite hoặc PostgreSQL
  test_auth.py     # Đăng ký, đăng nhập, phiên, chặn đoán mật khẩu
  test_tasks.py    # CRUD và phân quyền công việc
  test_chat.py     # Chatbot, giới hạn lượt, adapter OpenAI
  test_system.py   # Trang chủ, header bảo mật, health, cấu hình
scripts/smoke_test.py  # Kiểm tra nhanh một server đang chạy
```

Sơ đồ một yêu cầu: **trình duyệt → router → Pydantic validation → dependency xác thực → service/database → response**. `main.py` chỉ lắp các phần của ứng dụng; khi server khởi động, lifespan tạo những bảng còn thiếu. Riêng `/api/chat` gọi thêm `ai_service.py` sau khi backend đã lọc công việc theo quyền.

## Chạy test

```bash
pip install -r requirements-dev.txt
pytest                 # 50 test, mỗi test dùng một file SQLite tạm
ruff check .           # kiểm tra code
```

Muốn chạy cùng bộ test trên PostgreSQL thật, trỏ `TEST_DATABASE_URL` tới một database **trống dành riêng cho test** (các bảng sẽ bị xóa và tạo lại):

```bash
TEST_DATABASE_URL=postgresql://postgres@localhost:5432/taskflow_test pytest
```

Với một server đang chạy (ở chế độ `AI_MODE=demo`), `python scripts/smoke_test.py http://127.0.0.1:8000` đi hết một vòng đăng ký, đăng nhập, tạo việc và hỏi chatbot.

GitHub Actions chạy mỗi khi push lên `main` và với mọi pull request: lint bằng Ruff, kiểm tra lỗ hổng thư viện bằng pip-audit, test trên Python 3.11–3.13 với SQLite, test trên PostgreSQL 17, và dựng Docker Compose rồi chạy smoke test. Dependabot đề xuất cập nhật thư viện mỗi tuần.

## Phạm vi triển khai

Đây là dự án học tập chạy cục bộ. Trước khi dùng với dữ liệu công ty thật, cần thêm cơ chế mời nhân viên hoặc SSO thay cho đăng ký mở, HTTPS và `COOKIE_SECURE=true`, migration database, quản lý bí mật, audit log, rate limit dùng chung giữa nhiều server, quy trình xử lý dữ liệu gửi sang nhà cung cấp AI và kiểm thử bảo mật. SQLite phù hợp để học và demo; PostgreSQL phù hợp hơn khi nhiều nhân viên truy cập đồng thời.

Giới hạn đăng nhập sai và khóa "một câu hỏi mỗi lúc" nằm trong bộ nhớ của một tiến trình. Nếu chạy nhiều worker hoặc nhiều server, cần chuyển chúng sang Redis hoặc database.

**Khi đặt sau reverse proxy có HTTPS** (Nginx, Caddy, Render, Railway...), server phải biết yêu cầu gốc là `https`, nếu không mọi yêu cầu ghi sẽ bị chặn `403` vì `Origin` không khớp. Chạy uvicorn với `--proxy-headers` và đặt `FORWARDED_ALLOW_IPS` là IP của proxy (image Docker đã bật `--proxy-headers`), đồng thời đặt `COOKIE_SECURE=true`.
