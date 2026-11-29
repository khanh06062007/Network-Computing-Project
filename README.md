# OGK — Ứng dụng hỗ trợ quản lý việc sử dụng máy tính của trẻ em

> "Công cụ đồng hành, không phải phần mềm theo dõi lén."

Đồ án môn Mạng máy tính: agent Windows (đếm giờ, chặn ứng dụng, lọc DNS) + server FastAPI + dashboard phụ huynh. Trẻ luôn biết mình đang được hỗ trợ, xem được cùng báo cáo và nhật ký thay đổi luật như phụ huynh. Đề bài: [docs/spec.md](docs/spec.md) · Lộ trình: [docs/superpowers/plans/2026-11-25-00-roadmap.md](docs/superpowers/plans/2026-11-25-00-roadmap.md).

**Trạng thái:** đủ các phần của đề (server, agent, lọc DNS, chặn ứng dụng, tray, dashboard, TLS + ghim chứng chỉ, AES-GCM, DPAPI). Thử nhanh: `dist\OGK\OGK.exe demo` — xem [packaging/README-TEST.md](packaging/README-TEST.md). Đối chiếu tiêu chí: [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md). **Hướng dẫn sử dụng có hình ảnh: [docs/HUONG-DAN.md](docs/HUONG-DAN.md).**

## Cài đặt (Windows, CPython 3.11)

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python scripts\gen_signing_key.py certs\policy_signing.pem
copy .env.example .env   # rồi sửa OGK_JWT_SECRET
```

Python của msys/MinGW không dùng được (pywin32 cho agent cần CPython bản Windows).

## Chạy

```powershell
.venv\Scripts\python -m uvicorn --factory ogk.server.main:make_app --port 8000
```

Mở <http://localhost:8000/docs> để thử API bằng Swagger.

### Chạy với TLS (lab)

```powershell
.venv\Scripts\python scripts\gen_tls.py --out certs --host localhost --host 127.0.0.1 --host 192.168.1.10
.venv\Scripts\python -m ogk.server --host 0.0.0.0 --port 8443 --tls-dir certs
```

`gen_tls.py` tạo CA tự ký (`ca.pem`/`ca.key`, 10 năm) và chứng chỉ server (`server.pem`/`server.key`, 825 ngày, SAN cho mọi `--host`), rồi in SHA-256 của `server.pem` để agent ghim. Server chỉ nhận TLS ≥ 1.2. Chép `ca.pem` sang máy của trẻ; không chép `*.key`. Thêm `--host` cho IP LAN của server, sinh lại khi IP đổi. `--no-tls` chạy HTTP thường (khi đó đặt `OGK_COOKIE_SECURE=false`).

Trường nhạy cảm trong CSDL (tên trẻ, lời nhắn/phản hồi yêu cầu, nội dung nhật ký kiểm toán) được mã hóa AES-GCM. Khóa lấy từ `OGK_DATA_KEY`; nếu không đặt, trên Windows server tự tạo khóa và bọc bằng DPAPI vào `certs\data_key.dpapi` (cạnh khóa ký). Mất khóa là mất dữ liệu đã mã hóa.

```powershell
.venv\Scripts\python -m pytest -q
```

## Cài agent trên máy của trẻ

1. Chép cả thư mục dự án ra ổ thường (ví dụ `C:\OGK`). Service chạy bằng tài khoản SYSTEM có thể không đọc được file trong OneDrive.
2. Tạo venv và cài như trên, rồi chép `certs\policy_signing.pub.pem` từ server sang.
3. Phụ huynh tạo mã ghép trên server, rồi ghép đôi trong PowerShell **Administrator**:

   ```powershell
   .venv\Scripts\python -m ogk.agent enroll --server http://IP-SERVER:8000 --code MA8KYTU --pubkey certs\policy_signing.pub.pem
   powershell -ExecutionPolicy Bypass -File scripts\install_agent.ps1
   ```

4. Kiểm tra: `sc query OGKAgent` báo RUNNING; `.venv\Scripts\python -m ogk.agent status`; log ở `%ProgramData%\OGK\agent.log`.
5. Gỡ: `scripts\install_agent.ps1 -Uninstall` (thêm `-Purge` để xóa luôn dữ liệu).

Thử nhanh không cần service: `scripts\demo_setup.py` tạo sẵn phụ huynh + trẻ + quota + mã ghép, rồi `.venv\Scripts\python -m ogk.agent run --no-lock` (chỉ in "KHÓA MÁY" thay vì khóa thật; đặt `OGK_AGENT_DATA` sang thư mục khác để không đụng `%ProgramData%`).

**Tài khoản của trẻ phải là Standard User**, không thuộc nhóm Administrators. Thư mục `%ProgramData%\OGK` (chứa token thiết bị) chỉ SYSTEM và Administrators truy cập được. Service chạy bằng `python.exe` gốc nên nên cài Python 3.11 "for all users" (vào `Program Files`) và đặt dự án ở thư mục trẻ không ghi được.

## Biến môi trường

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `OGK_JWT_SECRET` | *(bắt buộc, ≥ 32 ký tự)* | Khóa ký token truy cập của thiết bị |
| `OGK_DB_URL` | `sqlite:///./ogk.db` | CSDL (SQLite, chế độ WAL) |
| `OGK_SIGNING_KEY_PATH` | `certs/policy_signing.pem` | Khóa bí mật Ed25519 ký chính sách; `*.pub.pem` cài kèm agent |
| `OGK_COOKIE_SECURE` | `true` | Đặt `false` khi chạy HTTP cục bộ (`--no-tls`) |
| `OGK_DATA_KEY` | *(không đặt → DPAPI trên Windows)* | Khóa AES-GCM mã hóa trường nhạy cảm, base64 của 32 byte |
| `OGK_AGENT_DATA` | `%ProgramData%\OGK` | (agent) thư mục dữ liệu cục bộ |
| `OGK_AGENT_SERVER_URL` | `http://localhost:8000` | (agent) địa chỉ server, thường lấy từ lúc `enroll` |

## Luồng API chính

| Bước | Ai gọi | Endpoint |
|---|---|---|
| Đăng ký / đăng nhập | Phụ huynh | `POST /auth/register`, `POST /auth/login` → cookie `ogk_session` + `csrf_token` |
| Tạo hồ sơ trẻ (kèm chính sách mặc định 6–11 tuổi, v1) | Phụ huynh | `POST /children` |
| Tạo mã ghép 8 ký tự, hạn 10 phút | Phụ huynh | `POST /children/{id}/enroll-codes` |
| Ghép đôi máy của trẻ | Agent | `POST /enroll` → `device_id`, access token 15 phút, refresh token |
| Lấy chính sách đã ký | Agent | `GET /policy` |
| Nhịp tim 60 s, nhận phiên bản chính sách + lệnh chờ | Agent | `POST /heartbeat` |
| Gửi sự kiện theo lô (chống trùng theo `event_id`) | Agent | `POST /events` |
| Sửa chính sách / gửi lệnh khóa, mở, cộng giờ | Phụ huynh | `PUT /children/{id}/policy`, `POST /devices/{id}/commands` |
| Xem nhật ký kiểm toán | Phụ huynh (trẻ: kế hoạch 4) | `GET /children/{id}/audit` |
| Gỡ thiết bị (thu hồi token ngay) | Phụ huynh | `DELETE /devices/{id}` |

Mọi thao tác ghi của phụ huynh phải kèm header `X-CSRF-Token`.

## Phạm vi sử dụng hợp pháp

Chỉ cài trên máy của con mình, với sự đồng ý của cha mẹ (ghi nhận tại bước ghép đôi, Nghị định 13/2023). Sản phẩm **không**: đọc nội dung tin nhắn, email, tài liệu; ẩn tiến trình hay chống gỡ kiểu mã độc; gửi dữ liệu tới bên thứ ba; thu thập URL đầy đủ, tiêu đề cửa sổ, phím gõ hay ảnh màn hình. Không thử nghiệm trên trẻ em thật hoặc máy người khác khi chưa có sự đồng ý.
