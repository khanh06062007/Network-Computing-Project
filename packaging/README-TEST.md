# Hướng dẫn thử OGK

Bản đóng gói: thư mục `dist\OGK\` (chép **cả thư mục**, không chỉ `OGK.exe`). Thư mục này **không có trên GitHub**
(bị `.gitignore`). Nếu bạn vừa tải mã nguồn về:

1. Nhấp đúp `CHAY-DEMO.bat` một lần để tạo `.venv` và cài thư viện (xem [README](../README.md#chạy-thử-trong-3-bước)).
   Chỉ cần chạy thử thì dừng ở đây: demo từ mã nguồn giống hệt `OGK.exe demo`.
2. Muốn có `OGK.exe` để chép sang máy khác: `powershell -ExecutionPolicy Bypass -File packaging\build.ps1`
   (tự cài PyInstaller, mất khoảng 10 phút) → các file sau trong `dist\`:

   | File | Dùng để |
   |---|---|
   | `OGK-PhuHuynh.exe` | Đưa cho phụ huynh. Một file, đã chứa sẵn bộ cài cho máy của con |
   | `CaiDat-OGK.exe` | Bộ cài máy của con; app phụ huynh tự chép nó ra khi bấm **Tạo bộ cài cho máy của con** |
   | `OGK\OGK.exe` | Bản thư mục, dùng cho demo và các lệnh bên dưới |

   Script in SHA-256 của hai file đầu để người nhận đối chiếu. Cách dùng: [HUONG-DAN.md mục 7.1](../docs/HUONG-DAN.md#71-cách-nhanh-hai-file-nhấp-đúp).

## 1. Thử nhanh (an toàn cho máy thật)

Nhấp đúp `OGK.exe`, hoặc mở PowerShell trong `dist\OGK` rồi chạy:

```powershell
.\OGK.exe demo            # lần sau dùng lại dữ liệu cũ
.\OGK.exe demo --reset    # xóa %LOCALAPPDATA%\OGK-Demo, làm lại từ đầu
```

Demo tự làm các bước sau:

1. Sinh khóa ký chính sách, JWT secret và khóa dữ liệu trong `%LOCALAPPDATA%\OGK-Demo`.
2. Chạy server HTTP ở `127.0.0.1:8770`. Đây là **chế độ demo nên không có TLS**; bản có TLS xem mục 3.
3. Tạo phụ huynh `phuhuynh@example.com` / `matkhau-demo-123` và trẻ "Bé An" (quota 5 phút/ngày, lịch mở cả ngày).
4. Ghép đôi agent, lưu dữ liệu trong cùng thư mục demo.
5. Chạy agent ngay trong cửa sổ này. Khi máy lẽ ra bị khóa, agent chỉ in `KHÓA MÁY (demo)` và hiện thông báo ở khay. Khi một ứng dụng lẽ ra bị tắt, agent chỉ in `CHẶN ỨNG DỤNG (demo)`. Proxy DNS chỉ nghe ở `127.0.0.1:5399` và không đổi DNS của Windows.
6. Mở biểu tượng OGK ở khay hệ thống.
7. Mở trình duyệt tại <http://127.0.0.1:8770/web/login>.

Bấm **Ctrl+C** trong cửa sổ console để dừng tất cả (server, agent, proxy DNS, tray).

Tùy chọn: `--no-browser`, `--no-tray`, `--once` (chạy vài nhịp và một lần đồng bộ, in trạng thái rồi thoát; dùng để kiểm tra bản build).

### Nên kiểm tra gì (đối chiếu tiêu chí trong `docs/spec.md`, chi tiết ở `docs/ACCEPTANCE.md`)

| Thao tác | Kết quả mong đợi | Tiêu chí |
|---|---|---|
| Đợi khoảng 5 phút, dùng máy bình thường | Thông báo ở phút 5 và phút 1, cửa sổ "Còn 60 giây để lưu bài", rồi dòng `KHÓA MÁY (demo)` | F1: quota, cảnh báo 10/5/1 phút, ân hạn 60 s |
| Rời chuột/bàn phím hơn 5 phút | Số phút đã dùng không tăng (`OGK.exe agent status`, xem bên dưới) | F1: chỉ đếm khi có người dùng |
| Dashboard → trẻ → bỏ chọn ô giờ hiện tại trên lưới lịch → Lưu | Trong ≤ 60 s agent khóa (demo), không có ân hạn | F1: lịch tuần, F4: chính sách có hiệu lực ≤ 60 s |
| Dashboard → "Khóa" / "Mở khóa" / "+15 phút" | Console phản ứng trong ≤ 5 s | F4: lệnh khẩn qua WebSocket |
| `OGK.exe dns facebook.com` | `0.0.0.0` (mạng xã hội bị chặn), khay hiện cửa sổ giải thích | F2: DNS proxy, chặn theo nhóm |
| `OGK.exe dns khanacademy.org` | Địa chỉ IP thật | F2: không chặn nhầm trang giáo dục |
| `OGK.exe dns www.google.com` | `forcesafesearch.google.com` | F2: SafeSearch |
| Dashboard → Chính sách → luật app `notepad.exe` + SHA-256 (`Get-FileHash C:\Windows\System32\notepad.exe`) + block; chép notepad thành `%TEMP%\game.exe` rồi chạy | Console in `CHẶN ỨNG DỤNG (demo)` (demo không tắt thật), khay hiện "Đã chặn game.exe" | F2: nhận ra exe đổi tên |
| Chuột phải biểu tượng khay → "Hôm nay em đã dùng gì", "Nhật ký thay đổi luật", "Xin thêm giờ" | Trẻ xem được báo cáo, nhật ký luật; yêu cầu hiện ở trang Yêu cầu của phụ huynh | F3, F4: minh bạch với trẻ, nhật ký kiểm toán |
| Dashboard → Báo cáo, Nhật ký, nút "Xóa toàn bộ dữ liệu của con tôi" | Biểu đồ, top ứng dụng/miền, nhật ký có IP; xóa thì báo cáo trống | F3 |

Xem trạng thái agent từ một cửa sổ khác:

```powershell
$env:OGK_AGENT_DATA = "$env:LOCALAPPDATA\OGK-Demo"
.\OGK.exe agent status
```

## 2. Các lệnh khác của `OGK.exe`

```text
OGK.exe server [--host H] [--port P] [--tls-dir D] [--no-tls]
OGK.exe agent enroll|run|status ...
OGK.exe tray
OGK.exe service install|start|stop|remove
```

`OGK.exe service --startup auto install` cài service OGKAgent chạy thẳng từ bản đóng gói (SCM gọi
`OGK.exe service-run`, không cần `.venv`). Cần PowerShell **Run as Administrator** và phải `agent enroll`
trước (dữ liệu ở `%ProgramData%\OGK`). **Nên dùng máy ảo**: service khóa màn hình thật, tắt ứng dụng bị chặn
và đổi DNS hệ thống. Đặt `dist\OGK` ở chỗ cố định (vd. `C:\OGK`) trước khi cài, vì service ghi đường dẫn tuyệt đối
của `OGK.exe`. Gỡ: `OGK.exe service stop` rồi `OGK.exe service remove`.

## 3. Triển khai đầy đủ (server có TLS + agent dạng service)

Cách dưới dùng mã nguồn và `.venv` như trong `README.md` (`scripts\install_agent.ps1` cài service bằng Python của `.venv`, kèm SCM Recovery); muốn dùng bản đóng gói thì xem `OGK.exe service --startup auto install` ở mục 2. **Nên dùng máy ảo** cho máy của trẻ: service đổi DNS hệ thống, khóa màn hình thật và tắt ứng dụng bị chặn.

**Máy server** (PowerShell thường, trong thư mục dự án):

```powershell
.venv\Scripts\python scripts\gen_signing_key.py certs\policy_signing.pem
.venv\Scripts\python scripts\gen_tls.py --out certs --host localhost --host 127.0.0.1 --host 192.168.1.10
$env:OGK_JWT_SECRET = "<chuỗi ngẫu nhiên ≥ 32 ký tự>"
.venv\Scripts\python -m ogk.server --host 0.0.0.0 --port 8443 --tls-dir certs
```

Thay `192.168.1.10` bằng IP LAN của server. Ghi lại dòng `SHA-256 chứng chỉ server` mà `gen_tls.py` in ra. Mở `https://192.168.1.10:8443/web/register`, tạo tài khoản và hồ sơ trẻ, rồi tạo mã ghép.

**Máy của trẻ (máy ảo)**: chép dự án ra `C:\OGK` (không để trong OneDrive), tạo `.venv`, chép `certs\policy_signing.pub.pem` và `certs\ca.pem` từ server sang (**không** chép `*.key`). Trong PowerShell **Run as Administrator**:

```powershell
cd C:\OGK
.venv\Scripts\python -m ogk.agent enroll --server https://192.168.1.10:8443 --code MA8KYTU `
    --pubkey certs\policy_signing.pub.pem --ca certs\ca.pem --pin <SHA-256 ở trên>
powershell -ExecutionPolicy Bypass -File scripts\install_agent.ps1
sc.exe query OGKAgent
```

Log ở `%ProgramData%\OGK\agent.log`. Gỡ: `scripts\install_agent.ps1 -Uninstall` (thêm `-Purge` để xóa dữ liệu), lệnh này khôi phục DNS gốc. Tài khoản của trẻ phải là Standard User.

## 4. Lưu ý an toàn

- `OGK.exe demo` không khóa màn hình, không tắt tiến trình, không đổi DNS, registry hay tường lửa. Nó chỉ mở cổng `127.0.0.1:8770` (web), `127.0.0.1:5399` / `[::1]:5399` (DNS thử) và `127.0.0.1:47800` (tray). Không cổng nào nghe ra mạng ngoài.
- Không chạy `OGK.exe demo` cùng lúc với service OGKAgent thật (trùng cổng tray 47800).
- Mật khẩu demo là công khai: đừng dùng lại cho server thật.
- `OGK.exe agent run` **không** có `--no-lock` sẽ khóa máy thật; `--dns` đổi DNS hệ thống. Chỉ dùng trên máy ảo.
- Chỉ cài trên máy của con mình, khi cha mẹ đồng ý. Không thử trên trẻ em thật hay máy người khác khi chưa có sự đồng ý.
- Xóa dữ liệu demo: dừng demo rồi xóa thư mục `%LOCALAPPDATA%\OGK-Demo` (hoặc chạy `OGK.exe demo --reset`).
