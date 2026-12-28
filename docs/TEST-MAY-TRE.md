# Test OGK trên máy của trẻ (cài thật)

Khác với `OGK.exe demo`, cài thật sẽ **khóa màn hình thật, tắt ứng dụng thật và đổi DNS của máy**. Vì vậy máy của trẻ nên là **máy ảo**. Máy của bạn đóng vai máy chủ + phụ huynh.

```text
 Máy của bạn (MÁY CHỦ)                     Máy ảo (MÁY TRẺ)
 ┌─────────────────────────────┐  HTTPS   ┌────────────────────────────────┐
 │ python -m ogk.server :8443  │◄────────►│ OGK.exe service (SYSTEM)       │
 │ Trình duyệt: dashboard      │  WSS     │ tài khoản "BeAn" (Standard User)│
 └─────────────────────────────┘          └────────────────────────────────┘
        IP LAN, vd 192.168.1.10                 cùng mạng LAN (Bridged)
```

Tổng thời gian: khoảng 1 giờ cho phần cài, 1–2 giờ cho toàn bộ danh sách test.

> **Cách cài nhanh (khuyên dùng):** làm Phần A, **chụp snapshot**, rồi dùng `OGK-PhuHuynh.exe` và `CaiDat-OGK.exe` ([tải ở trang phát hành](https://github.com/khanh06062007/Network-Computing-Project/releases/latest)) theo [HUONG-DAN.md mục 7.1](HUONG-DAN.md#71-cách-nhanh-hai-file-nhấp-đúp) thay cho Phần B và C. Xong thì kiểm tra như Phần C bước 5 (`OGK.exe` lúc này nằm ở `C:\Program Files\OGK`) và chuyển sang Phần D. Phần B và C bên dưới là cách thủ công, hữu ích khi muốn hiểu từng bước hoặc tìm lỗi.

---

## Phần A — Chuẩn bị máy ảo

1. Cài **VirtualBox** (miễn phí; Windows 11 Home không có Hyper-V). Tạo máy ảo Windows 10 hoặc Windows 11, 4 GB RAM, 40 GB đĩa.
2. **Mạng:** Settings → Network → Adapter 1 → **Bridged Adapter** (máy ảo nhận IP cùng LAN với máy bạn).
3. Trong máy ảo, đăng nhập tài khoản quản trị (tài khoản tạo lúc cài Windows), mở **PowerShell (Admin)** và tạo tài khoản cho trẻ — mặc định là Standard User, không có quyền Admin:

   ```powershell
   net user BeAn matkhau123 /add
   net localgroup Administrators     # kiểm tra: BeAn KHÔNG có trong danh sách
   ```

4. Tạo thư mục `C:\OGK\certs` trong máy ảo.

## Phần B — Máy chủ (máy của bạn)

Cần có sẵn mã nguồn và môi trường `.venv`: nếu vừa tải từ GitHub, làm 3 bước ở [README](../README.md#chạy-thử-trong-3-bước) (cài Python 3.11, tải mã nguồn, nhấp đúp `CHAY-DEMO.bat` một lần rồi Ctrl+C). Sau đó mở PowerShell trong thư mục dự án.

1. **Lấy IP LAN của máy bạn:**

   ```powershell
   ipconfig    # dòng "IPv4 Address" của card Wi-Fi/Ethernet, vd 192.168.1.10
   ```

2. **Tạo khóa ký chính sách và chứng chỉ TLS** (thay IP cho đúng):

   ```powershell
   .venv\Scripts\python scripts\gen_signing_key.py certs\policy_signing.pem
   .venv\Scripts\python scripts\gen_tls.py --out certs --host localhost --host 127.0.0.1 --host 192.168.1.10
   ```

   **Chép lại dòng `SHA-256`** mà `gen_tls.py` in ra (64 ký tự hex) — đó là `--pin` ở phần C.

3. **Mở cổng 8443 trên tường lửa** (PowerShell **Admin**, một lần). Mạng Wi-Fi của bạn phải đang ở chế độ *Private*:

   ```powershell
   New-NetFirewallRule -DisplayName "OGK server 8443" -Direction Inbound -Protocol TCP -LocalPort 8443 -Action Allow -Profile Private
   ```

4. **Chạy server** (PowerShell thường, giữ cửa sổ mở suốt buổi test):

   ```powershell
   $env:OGK_JWT_SECRET = "doi-thanh-chuoi-ngau-nhien-it-nhat-32-ky-tu-abc"
   .venv\Scripts\python -m ogk.server --host 0.0.0.0 --port 8443 --tls-dir certs
   ```

   Lần đầu server in một chuỗi base64 làm khóa dữ liệu — **lưu lại** (đặt vào `OGK_DATA_KEY` nếu sau này chuyển máy). CSDL nằm ở `ogk.db` trong thư mục dự án.

5. **Mở dashboard:** `https://localhost:8443/web/register`. Trình duyệt cảnh báo chứng chỉ vì CA là tự ký — chọn *Advanced → Continue* (hoặc nhập `certs\ca.pem` vào *Trusted Root Certification Authorities* để hết cảnh báo).
   - Đăng ký tài khoản phụ huynh, thêm trẻ **"Bé An"**.
   - **Sửa chính sách** cho dễ test: ngày thường và cuối tuần **10 phút**, lịch bấm **Cả ngày** → Lưu.
   - Ở trang chi tiết trẻ bấm **Tạo mã ghép 8 ký tự** — mã sống 10 phút, nên làm bước này ngay trước Phần C.

6. **Chép sang máy ảo** (thư mục chia sẻ VirtualBox, USB, hoặc nén zip):
   - cả thư mục `dist\OGK\` → `C:\OGK\`. Trên GitHub không có `dist\` (bị `.gitignore`), nên tự build trên máy bạn: `powershell -ExecutionPolicy Bypass -File packaging\build.ps1` (vài phút). Máy ảo **không cần cài Python**.
   - `certs\ca.pem` và `certs\policy_signing.pub.pem` → `C:\OGK\certs\`
   - **Không** chép `policy_signing.pem`, `ca.key`, `server.key` (khóa bí mật của server).

## Phần C — Cài agent trên máy ảo

Đăng nhập máy ảo bằng **tài khoản quản trị**, mở **PowerShell (Admin)**.

1. **Chụp snapshot** máy ảo trước (VirtualBox → Machine → Take Snapshot) để lỡ kẹt thì quay lại.

2. **Kiểm tra kết nối tới server:**

   ```powershell
   Test-NetConnection 192.168.1.10 -Port 8443     # phải thấy TcpTestSucceeded : True
   ```

3. **Ghép đôi** (thay mã, IP và SHA-256):

   ```powershell
   cd C:\OGK
   .\OGK.exe agent enroll --server https://192.168.1.10:8443 --code ABCD2345 `
       --pubkey C:\OGK\certs\policy_signing.pub.pem --ca C:\OGK\certs\ca.pem --pin <SHA-256 ở Phần B>
   ```

   Thành công thì in `Đã ghép đôi: thiết bị 1, trẻ 1`. Dữ liệu agent nằm ở `C:\ProgramData\OGK`.

4. **Khóa thư mục dữ liệu, tắt DoH của trình duyệt, cài service** — tương đương `scripts\install_agent.ps1` nhưng cho bản `OGK.exe`:

   ```powershell
   # chỉ SYSTEM + Administrators truy cập; thư mục tray cho Users quyền đọc token
   icacls C:\ProgramData\OGK /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F"
   New-Item -ItemType Directory -Force C:\ProgramData\OGK\tray | Out-Null
   icacls C:\ProgramData\OGK\tray /grant "*S-1-5-32-545:(OI)(CI)RX"

   # tắt DNS-over-HTTPS để trình duyệt không đi vòng qua bộ lọc
   reg add "HKLM\SOFTWARE\Policies\Google\Chrome" /v DnsOverHttpsMode /t REG_SZ /d off /f
   reg add "HKLM\SOFTWARE\Policies\Microsoft\Edge" /v DnsOverHttpsMode /t REG_SZ /d off /f
   reg add "HKLM\SOFTWARE\Policies\Mozilla\Firefox\DNSOverHTTPS" /v Enabled /t REG_DWORD /d 0 /f
   reg add "HKLM\SOFTWARE\Policies\Mozilla\Firefox\DNSOverHTTPS" /v Locked /t REG_DWORD /d 1 /f

   # service tự chạy cùng Windows, bị tắt thì SCM khởi động lại
   .\OGK.exe service --startup auto install
   sc.exe failure OGKAgent reset= 86400 actions= restart/5000/restart/5000/restart/30000
   sc.exe start OGKAgent
   ```

5. **Kiểm tra cài đặt:**

   ```powershell
   sc.exe query OGKAgent                                  # STATE: RUNNING
   Get-DnsClientServerAddress | ft InterfaceAlias,ServerAddresses   # card mạng chính: 127.0.0.1 và ::1
   Get-Content C:\ProgramData\OGK\agent.log -Tail 20      # "OGK Agent khởi động (server https://...)"
   .\OGK.exe agent status                                 # đã ghép đôi, chính sách v2
   ```

   Trên dashboard, trang chi tiết trẻ phải thấy thiết bị **#1 — Trực tuyến**, chính sách **v2**.

> **Cách khác (từ mã nguồn):** cài Python 3.11 *for all users* trên máy ảo, chép dự án ra `C:\OGK`, `py -3.11 -m venv .venv` + `.venv\Scripts\python -m pip install -e .`, ghép đôi bằng `.venv\Scripts\python -m ogk.agent enroll ...` rồi chạy `scripts\install_agent.ps1` — script tự làm cả bước 4.

## Phần D — Danh sách test

**Đăng xuất tài khoản quản trị, đăng nhập bằng `BeAn`.** Mỗi dòng: làm gì → kết quả đúng → tiêu chí của đề. Đánh dấu ☐ → ☑ khi đạt.

### D1. Minh bạch & thời gian

| # | Làm gì | Kết quả đúng | Tiêu chí |
|---|---|---|---|
| ☐ 1 | Đăng nhập `BeAn`, chờ ≤ 1 phút | Biểu tượng OGK hiện ở khay, thông báo "OGK đang hỗ trợ con dùng máy…" | NT1 |
| ☐ 2 | Rê chuột lên biểu tượng | Tooltip thời gian còn lại | NT1 |
| ☐ 3 | Dùng máy bình thường, bấm giờ bằng điện thoại | Thông báo còn 5 phút, còn 1 phút; hết 10 phút hiện "Còn 60 giây để lưu bài"; sau 60 s **màn hình khóa thật** | F1 quota, cảnh báo, ân hạn |
| ☐ 4 | Mở khóa lại bằng mật khẩu `BeAn` | Bị khóa lại trong vòng vài giây | F1 |
| ☐ 5 | Dashboard → **+15 phút** (bấm giờ) | Trong ≤ 5 s mở khóa dùng tiếp được; tooltip tray hiện thời gian còn lại mới | F4 lệnh khẩn |
| ☐ 6 | Dashboard → **Khóa** | Máy khóa trong ≤ 5 s. Sau đó bấm **Mở** | F4 lệnh khẩn |
| ☐ 7 | Sửa chính sách: bấm ô giờ hiện tại thành xám → Lưu | Trong ≤ 60 s máy khóa, **không** có 60 s ân hạn. Bật lại ô đó sau khi test | F1 lịch 7×48, F4 ≤ 60 s |
| ☐ 8 | Bấm `Win+L`, để 10 phút, mở lại | Số phút "Đã dùng hôm nay" trên dashboard không tăng thêm | F1 không đếm khi khóa |
| ☐ 9 | Không đụng chuột/phím 15 phút | Chỉ tăng tối đa 5 phút (5 phút đầu của lúc rảnh), sau đó đứng yên | F1 không đếm khi rảnh > 5 phút |
| ☐ 10 | Dùng liên tục 30 phút (đặt quota 60), so số phút trên dashboard với đồng hồ bấm | Lệch ≤ 15 giây (tức ≤ ±30 s/giờ) | F1 sai số |

### D2. Chống lách

| # | Làm gì | Kết quả đúng | Tiêu chí |
|---|---|---|---|
| ☐ 11 | Tài khoản `BeAn` thử đổi giờ hệ thống | Windows không cho (cần quyền Admin) | F5 đặc quyền |
| ☐ 12 | Đăng nhập Admin, PowerShell Admin: `Set-Date (Get-Date).AddHours(-3)`, rồi quay lại `BeAn` | Số phút đã dùng **không giảm**, quota không tăng. Trên máy chủ chạy lệnh ở mục D6 thấy sự kiện `clock_tamper`. Xong thì bật lại *Set time automatically* | F1 chống chỉnh đồng hồ |
| ☐ 13 | `BeAn` mở `C:\ProgramData\OGK` trong Explorer | *Access denied* (không xem được token, không sửa được CSDL) | F5 ACL |
| ☐ 14 | `BeAn` mở Task Manager → Services → OGKAgent → Stop | Không được (không có quyền) | F5 |
| ☐ 15 | Admin: `Stop-Process -Id (Get-CimInstance Win32_Service -Filter "Name='OGKAgent'").ProcessId -Force`, chờ 10 s, `sc.exe query OGKAgent` | Service **tự chạy lại** (RUNNING) | 2.2 Recovery Options |
| ☐ 16 | `BeAn` mở Task Manager → End task tiến trình **OGK** (tray) | Biểu tượng hiện lại trong ~1 phút | NT1 |
| ☐ 17 | `BeAn` mở PowerShell (thường) chạy vòng lặp tắt tray ngay khi nó vừa bật: `while ($true) { Stop-Process -Name OGK -ErrorAction SilentlyContinue; Start-Sleep 1 }` — chỉ tắt được tray (tiến trình của `BeAn`), service chạy bằng SYSTEM không bị ảnh hưởng. Chờ khoảng 4 phút | Sau 3 lần bật lại thất bại, dashboard hiện cảnh báo đỏ "Tray bị tắt — đang tạm dừng áp luật". Lúc này bấm **Khóa** trên dashboard → máy vẫn khóa. Dừng vòng lặp (`Ctrl+C`) → trong ~1 phút tray hiện lại và cảnh báo mất | NT1 (đánh đổi đã ghi trong ACCEPTANCE) |
| ☐ 18 | Edge → Settings → Privacy → *Use secure DNS* | Bị khóa, ghi "managed by your organization" | F2 DoH |

### D3. Lọc web

Trước khi thử: đóng hết trình duyệt. Nếu một trang lẽ ra bị chặn vẫn vào được (do Windows còn nhớ kết quả DNS từ trước khi cài), đăng nhập Admin chạy `ipconfig /flushdns` rồi thử lại.

| # | Làm gì | Kết quả đúng | Tiêu chí |
|---|---|---|---|
| ☐ 19 | Mở `facebook.com`, `tiktok.com` | Trang không tải được; tray hiện cửa sổ "Đã chặn facebook.com" kèm lý do và người đặt luật | F2 chặn theo nhóm, NT4 |
| ☐ 20 | Mở `m.facebook.com` | Cũng bị chặn | F2 tên miền con |
| ☐ 21 | Mở `khanacademy.org`, `vi.wikipedia.org`, `hocmai.vn` | Vào bình thường | F2 không chặn nhầm |
| ☐ 22 | Tìm kiếm trên Google | Có dòng SafeSearch đang bật, không tắt được; `nslookup www.google.com` trả `forcesafesearch.google.com` | F2 SafeSearch |
| ☐ 23 | Mở youtube.com | Chế độ hạn chế (Restricted Mode) bật sẵn | F2 SafeSearch |
| ☐ 24 | `nslookup dns.google` | `0.0.0.0` | F2 DoH |
| ☐ 25 | Trên máy chủ: `.venv\Scripts\python scripts\eval_dns.py` | Chặn ≥ 95 % (50/50), chặn nhầm 0/20 | F2 bộ 50 + 20 |
| ☐ 26 | Trên cửa sổ chặn bấm **Con nghĩ trang này bị chặn nhầm** → phụ huynh **Duyệt** trên dashboard | Trong ≤ 60 s trang đó vào được; tray báo yêu cầu đã được trả lời | NT3, F4 |

### D4. Ứng dụng

| # | Làm gì | Kết quả đúng | Tiêu chí |
|---|---|---|---|
| ☐ 27 | Máy ảo (Admin): `(Get-FileHash C:\Windows\System32\charmap.exe).Hash`. Dashboard → Sửa chính sách → Luật ứng dụng riêng: tên `charmap.exe`, dán SHA-256, **Chặn** → Lưu | — | |
| ☐ 28 | `BeAn` mở *Character Map* (`charmap.exe`) | Bị tắt ngay, tray hiện "Đã chặn charmap.exe" | F2 chặn + giải thích |
| ☐ 29 | `BeAn` chép `charmap.exe` ra Desktop, đổi tên `game.exe`, chạy | Vẫn bị tắt (nhận ra bằng SHA-256) | F2 đổi tên vẫn nhận diện |
| ☐ 30 | Đổi tên bản chép thành `svchost.exe`, chạy | Vẫn bị tắt (chỉ `svchost.exe` thật trong System32 mới được bảo vệ) | F2 |
| ☐ 31 | Mở Notepad, Explorer, Task Manager | Không bị ảnh hưởng | NT6 |

### D5. Báo cáo, yêu cầu, dữ liệu

| # | Làm gì | Kết quả đúng | Tiêu chí |
|---|---|---|---|
| ☐ 32 | Tray → **Xin thêm giờ**, ghi lời nhắn → phụ huynh Duyệt 15 phút | Máy được cộng 15 phút; tray báo đã trả lời | NT3 |
| ☐ 33 | Tray → **Hôm nay em đã dùng gì** và **Nhật ký thay đổi luật** | Thấy cùng số liệu với dashboard, thấy các lần bố mẹ đổi luật | NT5, F3 |
| ☐ 34 | Dashboard → **Báo cáo** | Biểu đồ ngày + tuần, top 10 ứng dụng, top 10 tên miền (chỉ tên miền, không có URL), số lần chặn | F3 |
| ☐ 35 | Dashboard → **Nhật ký** | Mỗi thay đổi có thời gian, IP, giá trị cũ/mới | F4 audit |
| ☐ 36 | Rút mạng máy ảo (VirtualBox → Devices → Network → bỏ *Connect Network Adapter*) 10 phút, dùng máy và mở vài trang bị chặn, rồi cắm lại | Khi mất mạng vẫn đếm giờ và vẫn chặn; cắm lại trong ~1 phút dashboard có đủ sự kiện, không bị đếm trùng | 2.3 ngoại tuyến |
| ☐ 37 | Dashboard → **Xóa toàn bộ dữ liệu của con tôi** → xác nhận | Báo cáo trống; trên máy ảo `.\OGK.exe agent status` (Admin) báo 0 sự kiện chờ gửi | F3 xóa dữ liệu |

### D6. Xem sự kiện trực tiếp trong CSDL máy chủ

Dùng cho bước 12 (và để chụp minh chứng cho báo cáo). Trên máy chủ, thư mục dự án:

```powershell
.venv\Scripts\python -c "import sqlite3; c=sqlite3.connect('ogk.db'); [print(r) for r in c.execute('select ts,type,subject,duration_sec from events order by id desc limit 20')]"
```

## Phần E — Gỡ cài đặt và dọn dẹp

Trên máy ảo, PowerShell **Admin**:

```powershell
cd C:\OGK
.\OGK.exe service stop        # service khôi phục DNS gốc khi dừng
.\OGK.exe service remove
reg delete "HKLM\SOFTWARE\Policies\Google\Chrome" /v DnsOverHttpsMode /f
reg delete "HKLM\SOFTWARE\Policies\Microsoft\Edge" /v DnsOverHttpsMode /f
reg delete "HKLM\SOFTWARE\Policies\Mozilla\Firefox\DNSOverHTTPS" /f
Get-DnsClientServerAddress | ft InterfaceAlias,ServerAddresses   # không còn 127.0.0.1
Remove-Item -Recurse -Force C:\ProgramData\OGK                   # xóa dữ liệu agent
```

Nhanh nhất: **khôi phục snapshot** đã chụp ở Phần C.

## Nếu bị kẹt

| Tình huống | Cách thoát |
|---|---|
| Máy ảo khóa liên tục, không mở được | Dashboard bấm **Mở** hoặc **+15 phút**; hoặc ở màn hình khóa chọn *Other user* → đăng nhập Admin; hoặc khôi phục snapshot |
| Máy ảo mất mạng sau khi cài | Admin: `.\OGK.exe service stop` (trả DNS về như cũ). Nếu vẫn mất: `Set-DnsClientServerAddress -InterfaceAlias "Ethernet" -ResetServerAddresses` |
| `enroll` báo lỗi | `Test-NetConnection` thất bại → kiểm tra Bridged, tường lửa cổng 8443, mạng *Private*. Báo sai pin → copy lại SHA-256 từ `gen_tls.py`. Mã hết hạn → tạo mã mới |
| Dashboard không thấy thiết bị trực tuyến | Xem `C:\ProgramData\OGK\agent.log` trên máy ảo; kiểm tra đồng hồ hai máy không lệch nhiều |
| Tray không hiện | Đợi 1 phút (watchdog bật lại). Xem `agent.log` có dòng khởi chạy tray không |
| Server báo thiếu khóa dữ liệu | Đặt `$env:OGK_DATA_KEY` bằng chuỗi base64 đã lưu ở Phần B bước 4 |

Gửi `agent.log` và ảnh màn hình bước lỗi để sửa.
