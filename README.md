# OGK — Ứng dụng hỗ trợ quản lý việc sử dụng máy tính của trẻ em

> "Công cụ đồng hành, không phải phần mềm theo dõi lén."

Đồ án môn Mạng máy tính. OGK gồm ba phần: **agent** chạy trên máy Windows của trẻ (đếm giờ, chặn ứng dụng, lọc DNS), **server** FastAPI, và **dashboard** web cho phụ huynh. Trẻ luôn biết mình đang được hỗ trợ, xem được báo cáo và nhật ký thay đổi luật giống như phụ huynh.

<p align="center">
  <img src="docs/img/web-chi-tiet-tre.png" width="68%" alt="Dashboard phụ huynh">
  <img src="docs/img/tray-hom-nay.png" width="29%" alt="Cửa sổ của trẻ trên khay hệ thống">
</p>

---

## Chạy thử trong 3 bước

Không cần biết lập trình. Chế độ demo **an toàn cho máy thật**: không khóa màn hình, không tắt ứng dụng, không đổi DNS của máy.

```mermaid
flowchart LR
    A["1 · Cài Python 3.11"] --> B["2 · Tải mã nguồn<br/>về C:\OGK"] --> C["3 · Nhấp đúp<br/>CHAY-DEMO.bat"] --> D["Trình duyệt mở<br/>dashboard"]
```

### Bước 1 — Cài Python 3.11 (một lần)

1. Vào <https://www.python.org/downloads/windows/>, tải **Python 3.11.x — Windows installer (64-bit)**.
2. Chạy file cài, **tick ô "Add python.exe to PATH"** ở màn hình đầu, rồi bấm **Install Now**.
3. Kiểm tra: mở PowerShell, gõ `py -3.11 --version` → hiện `Python 3.11.x` là được.

> Dùng bản tải từ python.org. Python của MSYS/MinGW/Git Bash không chạy được (thiếu `pywin32` cho Windows).

### Bước 2 — Tải mã nguồn

**Cách A — không cần Git:** trên trang GitHub, bấm nút xanh **Code** → **Download ZIP**. Chuột phải file ZIP → **Extract All…** → giải nén vào `C:\OGK`.

**Cách B — có Git:**

```powershell
git clone https://github.com/khanh06062007/Network-Computing-Project.git C:\OGK
```

Nên để ở thư mục ngắn như `C:\OGK`, không để trong OneDrive (khi cài service thật, tài khoản SYSTEM không đọc được OneDrive).

### Bước 3 — Nhấp đúp `CHAY-DEMO.bat`

Mở thư mục `C:\OGK`, **nhấp đúp `CHAY-DEMO.bat`**. Nếu Windows hỏi *"Do you want to run this file?"* thì bấm **Run** (file tải từ Internet nên Windows hỏi lại).

| Lần chạy | Việc diễn ra | Thời gian |
|---|---|---|
| **Lần đầu** | Tự tạo môi trường `.venv` và cài thư viện (cần Internet), rồi chạy demo | 1–3 phút |
| **Các lần sau** | Vào demo ngay | ~15 giây |

Khi demo chạy:

- Trình duyệt tự mở <http://127.0.0.1:8770/web/login>. Đăng nhập bằng **`phuhuynh@example.com`** / **`matkhau-demo-123`**.
- Biểu tượng OGK xuất hiện ở khay hệ thống (góc phải thanh tác vụ). Chuột phải để xem cửa sổ của trẻ.
- Trẻ mẫu "Bé An" có hạn mức 5 phút/ngày, nên sau khoảng 5 phút bạn sẽ thấy cảnh báo, cửa sổ "Còn 60 giây", rồi dòng `KHÓA MÁY (demo)` trong cửa sổ đen (không khóa thật).
- Dừng: bấm **Ctrl+C** trong cửa sổ đen (Windows hỏi *Terminate batch job* → gõ `Y`).

<p align="center"><img src="docs/img/web-dang-nhap.png" width="80%" alt="Trang đăng nhập phụ huynh"></p>

Muốn biết nên thử những gì, xem **[Hướng dẫn sử dụng có hình ảnh](docs/HUONG-DAN.md)** (mục 6 có kịch bản demo theo từng tiêu chí của đề).

### Gặp lỗi?

| Hiện tượng | Cách xử lý |
|---|---|
| `[LOI] Khong tim thay Python 3.11 tro len` | Làm lại Bước 1, nhớ tick **Add python.exe to PATH**. Cài xong thì đóng và mở lại thư mục. |
| `[LOI] Cai thu vien that bai` | Kiểm tra mạng rồi nhấp đúp lại; script tự cài lại phần còn thiếu. |
| `Không chạy được server ở cổng 8770 (cổng bận?)` | Đang có một demo khác chạy. Đóng cửa sổ đó (hoặc khởi động lại máy) rồi chạy lại. |
| Trình duyệt không tự mở | Tự mở <http://127.0.0.1:8770/web/login>. |
| Muốn làm lại dữ liệu demo từ đầu | Mở PowerShell trong `C:\OGK`, chạy `.\CHAY-DEMO.bat --reset`. |
| Cài thư viện hỏng, muốn cài lại sạch | Xóa thư mục `C:\OGK\.venv` rồi nhấp đúp `CHAY-DEMO.bat`. |

---

## Bước tiếp theo

| Muốn làm gì | Đọc |
|---|---|
| Xem từng màn hình và cách dùng | [docs/HUONG-DAN.md](docs/HUONG-DAN.md) |
| Đóng gói thành `OGK.exe` để chép sang máy khác (máy đó không cần Python) | Chạy `CHAY-DEMO.bat` một lần, rồi `powershell -ExecutionPolicy Bypass -File packaging\build.ps1` → thư mục `dist\OGK\` (chép **cả thư mục**). Cách dùng: [packaging/README-TEST.md](packaging/README-TEST.md) |
| Cài thật lên máy của trẻ (khóa thật, đổi DNS) — nên dùng máy ảo | [docs/TEST-MAY-TRE.md](docs/TEST-MAY-TRE.md) (37 bước kiểm tra) |
| Đối chiếu tiêu chí chấm của đề | [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md) · đề bài: [docs/spec.md](docs/spec.md) |
| Giao thức agent ↔ server, quyền riêng tư | [docs/PROTOCOL.md](docs/PROTOCOL.md) · [PRIVACY.md](PRIVACY.md) |

### Cấu trúc thư mục

```text
CHAY-DEMO.bat      nhấp đúp để chạy thử
ogk/server/        server FastAPI + dashboard (templates/, web/static/)
ogk/agent/         agent Windows: đếm giờ, chặn ứng dụng, proxy DNS, service
ogk/tray/          biểu tượng khay và các cửa sổ cho trẻ
ogk/common/        chính sách ký Ed25519 dùng chung
scripts/           sinh khóa/TLS, cài agent, đánh giá lọc DNS
packaging/         đóng gói OGK.exe (PyInstaller)
data/              danh mục tên miền theo nhóm
docs/              hướng dẫn, đề bài, tiêu chí, giao thức
docs/plans/        lộ trình và kế hoạch triển khai từng giai đoạn
docs/img/          ảnh chụp màn hình dùng trong hướng dẫn
tests/             348 test (pytest)
```

---

## Dành cho người phát triển

Cài thủ công (thay cho `CHAY-DEMO.bat`) kèm công cụ test và đóng gói:

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m ogk demo          # giống CHAY-DEMO.bat
```

### Chạy server riêng

HTTP cục bộ, xem API qua Swagger tại <http://localhost:8000/docs>:

```powershell
.venv\Scripts\python scripts\gen_signing_key.py certs\policy_signing.pem
copy .env.example .env   # rồi sửa OGK_JWT_SECRET, đặt OGK_COOKIE_SECURE=false
.venv\Scripts\python -m uvicorn --factory ogk.server.main:make_app --port 8000
```

Có TLS (dùng trong LAN):

```powershell
.venv\Scripts\python scripts\gen_tls.py --out certs --host localhost --host 127.0.0.1 --host 192.168.1.10
.venv\Scripts\python -m ogk.server --host 0.0.0.0 --port 8443 --tls-dir certs
```

`gen_tls.py` tạo CA tự ký (`ca.pem`/`ca.key`, 10 năm) và chứng chỉ server (`server.pem`/`server.key`, 825 ngày, SAN cho mọi `--host`), rồi in SHA-256 của `server.pem` để agent ghim. Server chỉ nhận TLS ≥ 1.2. Chép `ca.pem` sang máy của trẻ, **không** chép `*.key`. Sinh lại khi IP LAN của server đổi.

Trường nhạy cảm trong CSDL (tên trẻ, lời nhắn/phản hồi yêu cầu, nội dung nhật ký kiểm toán) được mã hóa AES-GCM. Khóa lấy từ `OGK_DATA_KEY`; nếu không đặt, trên Windows server tự tạo khóa và bọc bằng DPAPI vào `certs\data_key.dpapi`. Mất khóa là mất dữ liệu đã mã hóa.

### Cài agent dạng service từ mã nguồn

Các bước đầy đủ (ghép đôi có TLS + ghim chứng chỉ, khóa thư mục dữ liệu, tắt DoH, cài service, gỡ cài): [packaging/README-TEST.md](packaging/README-TEST.md) mục 3 và [docs/TEST-MAY-TRE.md](docs/TEST-MAY-TRE.md). Tóm tắt, trong PowerShell **Run as Administrator** trên máy của trẻ:

```powershell
.venv\Scripts\python -m ogk.agent enroll --server https://IP-SERVER:8443 --code MA8KYTU `
    --pubkey certs\policy_signing.pub.pem --ca certs\ca.pem --pin <SHA-256>
powershell -ExecutionPolicy Bypass -File scripts\install_agent.ps1        # gỡ: thêm -Uninstall
```

**Tài khoản của trẻ phải là Standard User.** Thư mục `%ProgramData%\OGK` (chứa token thiết bị) chỉ SYSTEM và Administrators truy cập được. Log ở `%ProgramData%\OGK\agent.log`.

### Biến môi trường

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `OGK_JWT_SECRET` | *(bắt buộc, ≥ 32 ký tự)* | Khóa ký token truy cập của thiết bị |
| `OGK_DB_URL` | `sqlite:///./ogk.db` | CSDL (SQLite, chế độ WAL) |
| `OGK_SIGNING_KEY_PATH` | `certs/policy_signing.pem` | Khóa bí mật Ed25519 ký chính sách; `*.pub.pem` cài kèm agent |
| `OGK_COOKIE_SECURE` | `true` | Đặt `false` khi chạy HTTP cục bộ (`--no-tls`) |
| `OGK_DATA_KEY` | *(không đặt → DPAPI trên Windows)* | Khóa AES-GCM mã hóa trường nhạy cảm, base64 của 32 byte |
| `OGK_AGENT_DATA` | `%ProgramData%\OGK` | (agent) thư mục dữ liệu cục bộ |
| `OGK_AGENT_SERVER_URL` | `http://localhost:8000` | (agent) địa chỉ server, thường lấy từ lúc `enroll` |

### Luồng API chính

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
| Xem nhật ký kiểm toán | Phụ huynh, trẻ | `GET /children/{id}/audit` |
| Gỡ thiết bị (thu hồi token ngay) | Phụ huynh | `DELETE /devices/{id}` |

Mọi thao tác ghi của phụ huynh phải kèm header `X-CSRF-Token`. Lệnh khẩn (khóa/mở/cộng giờ) tới máy qua WebSocket trong vài giây.

---

## Phạm vi sử dụng hợp pháp

Chỉ cài trên máy của con mình, với sự đồng ý của cha mẹ (ghi nhận tại bước ghép đôi, Nghị định 13/2023). Sản phẩm **không**: đọc nội dung tin nhắn, email, tài liệu; ẩn tiến trình hay chống gỡ kiểu mã độc; gửi dữ liệu tới bên thứ ba; thu thập URL đầy đủ, tiêu đề cửa sổ, phím gõ hay ảnh màn hình. Không thử nghiệm trên trẻ em thật hoặc máy người khác khi chưa có sự đồng ý.
