# STATUS — bảng việc chung (Claude Code ↔ Antigravity)

Luật: [AGENTS.md](AGENTS.md). Hợp đồng interface: [kế hoạch 3–6](docs/plans/2026-11-27-03-remaining.md). Hạn nộp **thứ Tư 16/12/2026**.

Trạng thái WP: `TODO` → `CLAIMED (ai, khi nào)` → `DONE (chờ review)` → `MERGED` | `CHANGES` (có lỗi cần sửa, xem danh sách bên dưới).

## Đang làm — kế hoạch 4: đóng gói một-chạm (28/12)

Hợp đồng: [docs/plans/2026-12-28-04-dong-goi.md](docs/plans/2026-12-28-04-dong-goi.md). Hạn nộp mới: **22:00 thứ Ba 29/12/2026**.

| WP | Việc | Trạng thái |
|---|---|---|
| WP-I | Agent tự tìm server khi đổi IP | MERGED (chưa commit) |
| WP-II | App phụ huynh `OGK-PhuHuynh.exe` | MERGED (chưa commit) |
| WP-III | Bộ cài máy của con `CaiDat-OGK.exe` | MERGED (chưa commit) |
| WP-IV | Build, chạy thử bản đóng gói, tài liệu | Build xong, 498 test pass, hai exe tự kiểm đạt. Bản 1.0.1 đã cài và khởi động lại trên máy ảo Windows 11: service tự chạy, lọc DNS và lệnh +15 phút đạt. Chưa thử: đổi Wi-Fi thật, gỡ cài đặt |

## Đã xong (nhánh `features`)

- **28/11: tất cả WP A–H MERGED, 344 test pass, review cuối không còn Critical/Important.** Việc còn lại: người dùng test `OGK.exe`, cài service trên máy ảo, viết báo cáo.

- Kế hoạch 1 + 2 (server core, agent core).
- Đợt 1 bản đầu của WP-A..D đã commit (`7a40ac7`, 207 test pass). Review của Claude Code tìm ra lỗi → các WP chuyển **CHANGES**.

## Đợt 1 — sửa theo review (làm song song được, mỗi WP vẫn chỉ sửa file của nó)

Mỗi lỗi: **viết test tái hiện trước (thấy fail), rồi sửa (thấy pass)**. Xong thì `DONE (chờ review)` + liệt kê tên test mới.

| WP | Trạng thái | Ghi chú |
|---|---|---|
| WP-A | MERGED | A1–A10 đạt (A9/A10 commit sau `be187c9`). |
| WP-B | MERGED | B1–B5 đạt. |
| WP-C | MERGED (`6b72e76`) | C1–C7 đạt. Ghi chú nhỏ: test C4 chưa thật sự tái hiện race (code đúng) — không bắt buộc sửa. |
| WP-D | MERGED (`6b72e76`) | D1–D6 đạt. D7 (tray đọc lại token khi 401) chuyển vào WP-G. |

### Vòng 3 — review `e956a92` (viết test tái hiện trước)

**WP-G**
- **G1 (Critical)** Trẻ kill tray liên tục → `paused=True` vĩnh viễn (dòng ~256 ngừng khởi chạy lại khi đã paused). Sửa: khi paused vẫn khởi chạy lại tray mỗi 60 s và tự bỏ paused khi thấy heartbeat; chỉ tính 1 lần thất bại khi `launch()` trả True mà tray vẫn không xuất hiện; khi paused: heartbeat gửi `status="paused"` (server cần chấp nhận giá trị này — sửa `HeartbeatIn` trong `routes_devices.py`) và dashboard hiện cảnh báo đỏ "Tray bị tắt — đang tạm dừng áp luật" trên trang chi tiết trẻ. Sửa test `test_runner.py` đang khẳng định hành vi sai.
- **G2 (Important)** Idle giả mạo: process bất kỳ của trẻ đọc token và POST `/heartbeat {"idle_sec": 99999}` → không đếm giờ. Sửa: agent ghi nhớ PID tray do chính nó khởi chạy; IPC chỉ nhận `idle_sec` khi PID của peer TCP (tra bằng `psutil.net_connections(kind="tcp")` theo cổng nguồn) là PID đó hoặc con của nó; khác → bỏ qua `idle_sec` và không tính là tray còn sống, ghi sự kiện `unlock_request` subject `ipc_spoof` (tối đa 1 lần/10 phút). Chế độ console: PID là `Popen.pid`; `--no-tray` thì nhận mọi peer (chỉ dùng để thử).
- **G3 (Important)** Agent mới ghép đôi chưa có chính sách → áp mặc định 07–21 → khóa ngay trước lần đồng bộ đầu (Claude Code thấy khi chạy thật). Sửa: `run_forever` gọi `sync()` một lần (timeout ngắn) **trước** vòng tick.
- **G4 (Important)** Sau khi Windows tắt máy/crash, DNS còn 127.0.0.1; lần start sau `current_dns()` trả `[]` và **ghi đè** `saved_dns` → mất DNS tĩnh gốc. Sửa: cờ `dns_redirected` trong store; khi cờ còn thì dùng lại `saved_dns` cũ; xóa cờ sau khi restore thành công. Service thêm `SvcShutdown` → restore DNS. Console: restore trong `finally`.
- **G5 (Important)** Upstream DNS trên máy DHCP luôn là 1.1.1.1 (gửi truy vấn cho bên thứ ba, hỏng tên miền LAN). Sửa: `upstream_from` ưu tiên DNS DHCP hiện hành (`DhcpNameServer`) — xem **A9**.
- **G6 (Important)** `blocked_domain` dùng tên đầy đủ (`www.facebook.com`) làm subject và khóa throttle → sai ràng buộc "tên miền cấp hai", và một trang mở ra nhiều notice. Dùng `registered_domain` cho cả subject và khóa throttle.
- **G7 (Minor)** `run` không có `--dns` vẫn bind cổng 53 → chỉ bật DNS proxy khi có `--dns` hoặc `--dns-port`.
- **G8 (Minor)** Service: `dns_v4.start()` lỗi (cổng 53 bận) → ghi log + sự kiện, service vẫn chạy phần còn lại (không crash vòng lặp restart).
- **G9 (Minor)** `agent_dir`: thêm cả `Path(sys._base_executable).parent` để python thật của agent/tray được bảo vệ.
- **G10 (Minor)** `child_name` và email phụ huynh: lấy từ `GET /devices/me` (server trả thêm `child_name`, `parent_email` — sửa `routes_devices.py`), lưu store, dùng cho `rule_by` = "Bố/mẹ (email)" và status.
- **G11 (Minor)** Lệnh `wipe` **không** reset bộ đếm quota hôm nay (đó là dữ liệu áp luật, không phải báo cáo; reset sẽ cho trẻ thêm giờ) — chỉ xóa hàng đợi sự kiện và `cat:*` của các ngày trước hôm nay. Thêm `Limiter` không cần sửa field private. Các dict throttle (`_domain_log_at`, `_domain_block_at`, `_known_requests`) giới hạn kích thước (xóa mục cũ > 1 giờ).
- **G12 (Minor)** Firefox DoH policy thêm `Locked=1`; `wsclient` chỉ reset backoff sau khi kết nối sống ≥ 30 s; sửa test vô nghĩa `assert sys.platform == "win32" or True`; test (f) kiểm phản hồi thật của proxy.

**WP-E**
- **E1 (Important)** `child_detail.html`: tên trẻ nhúng vào `confirm('...')` → XSS và tên có dấu `'` làm hộp xác nhận lỗi → **xóa dữ liệu không cần xác nhận**. Dùng `hx-confirm` hoặc `data-name` + JS đọc thuộc tính. Test với tên `O'Neil` và `a');alert(1)//`.
- **E2 (Minor)** Mọi thời gian hiển thị theo giờ Việt Nam (Asia/Ho_Chi_Minh), không phải UTC ("Hoạt động cuối" đang hiện 01:07 thay vì 08:07).
- **E3 (Minor)** Phiên child-view vào trang phụ huynh → chuyển hướng về trang của trẻ thay vì JSON 403; bỏ truy vấn `pending_count` thừa (`router.py:373`); lưới lịch hỗ trợ chạm-kéo trên điện thoại (pointer events).
- **E4 (Minor)** Hiển thị cảnh báo "tray bị tắt / tạm dừng áp luật" (đi cùng G1).

**WP-A**
- **A9 (Important)** `upstream_from`: dùng DNS do DHCP cấp (`DhcpNameServer`, IPv4 trước) làm upstream khi adapter dùng DHCP; `saved` vẫn để `[]` cho DHCP để restore về DHCP. Chỉ fallback `1.1.1.1` khi không có gì.
- **A10 (Minor)** Firefox `DNSOverHTTPS` thêm `Locked=1` (nếu hàm nằm ở netconfig).

**WP-B**
- **B5 (Important — quyết định của người điều phối theo NT6)** Thứ tự: **(1) protected theo vị trí** (System32/SysWOW64/explorer.exe/agent_dir + tên thuộc `PROTECTED_PROCESSES`) → luôn allow, kể cả có luật sha256; **(2)** luật sha256; **(3)** luật tên; **(4)** danh mục. Bản sao đổi tên nằm ngoài các thư mục đó vẫn bị chặn bằng sha256 (B4 giữ nguyên). Sửa test `test_b4_..._sha256_beats_protected` cho đúng thứ tự mới.

### Vòng 2 — còn lại (viết test tái hiện trước)
- **A7 (Important)** Bản sửa A4 gây lỗi mới: `Get-DnsClientServerAddress` trả cả DNS do DHCP cấp, nên `restore_dns` ghi chúng thành **static** → laptop sang mạng khác mất DNS. Phải phân biệt static/DHCP: đọc registry `HKLM\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\{GUID}\NameServer` (static; rỗng = DHCP) và `Tcpip6\...` tương ứng, ghép tên adapter qua `Get-NetAdapter | Select Name, InterfaceGuid`; adapter DHCP lưu `[]` → khôi phục `source=dhcp`. Test với adapter DHCP + adapter static.
- **A8 (Minor)** Đọc output PowerShell bằng UTF-8 (`[Console]::OutputEncoding=[Text.Encoding]::UTF8;` ở đầu lệnh + `encoding="utf-8"`) để tên adapter tiếng Việt không bị hỏng.
- **B4 (Important)** B1 mới một phần: `C:\Windows\Temp\svchost.exe` vẫn được coi là protected (người dùng thường ghi được vào `C:\Windows\Temp`, `C:\Windows\Tasks`). Sửa cả hai: (1) luật **sha256 xét trước** protected; (2) protected chỉ khi exe nằm trong `%SystemRoot%\System32`, `%SystemRoot%\SysWOW64`, `%SystemRoot%\explorer.exe` hoặc `agent_dir`. Test: `C:\Windows\Temp\svchost.exe` bị chặn bởi luật sha256 và bởi luật tên; `C:\Windows\System32\svchost.exe` thật không bao giờ bị kill kể cả có luật tên.

### WP-A (DNS)
- **A1 (Important)** `netconfig`: chỉ đổi DNS IPv4 → máy có DNS IPv6 đi vòng qua bộ lọc. Đặt thêm IPv6 về `::1` (`netsh interface ipv6 set dnsservers ... static ::1 primary`) và lưu/khôi phục cả IPv6. `DnsProxy` phải chạy được với `host="::1"` (agent sẽ chạy 2 proxy: `127.0.0.1` và `::1`).
- **A2 (Important)** DNS đã lưu không được chứa loopback (`127.0.0.1`, `::1`); nếu adapter chỉ còn loopback thì lưu rỗng và khôi phục về DHCP (`netsh ... set dnsservers name=... source=dhcp`). Thêm `upstream_from(saved) -> tuple[str, int]`: DNS gốc đầu tiên không phải loopback, mặc định `("1.1.1.1", 53)`.
- **A3 (Important)** Một adapter lỗi không được làm dở dang: tính `saved` trước khi đổi, lỗi từng adapter thì ghi log và đi tiếp (không để `check=True` ném lỗi), luôn trả `saved`.
- **A4 (Important)** Không phụ thuộc chữ tiếng Anh của `netsh`: đọc DNS từ registry `HKLM\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\{GUID}` (`NameServer`, `DhcpNameServer`) + `Tcpip6` tương ứng, hoặc PowerShell `Get-DnsClientServerAddress | ConvertTo-Json`. Không tìm thấy adapter nào → ném lỗi rõ ràng. (Test dùng `run`/`reg` giả.)
- **A5 (Minor)** `google.org` không được bị chuyển SafeSearch (chỉ google.com, google.com.vn, google.<ccTLD tìm kiếm>); thêm `youtube-nocookie.com`, `youtubei.googleapis.com`, `youtube.googleapis.com` vào nhóm YouTube restrict.
- **A6 (Minor)** `decide`/`on_query` ném lỗi → trả SERVFAIL, không để client chờ timeout.
- Hợp đồng: thứ tự "danh mục trước SafeSearch" của bạn được chấp nhận (đúng hơn bản hợp đồng).

### WP-B (app control)
- **B1 (Critical)** Đổi tên game thành `svchost.exe`/`python.exe`/`taskmgr.exe` thì không bị chặn kể cả có luật sha256. Sửa: luật **sha256 xét trước**; "protected" chỉ khi **đường dẫn exe nằm trong `%SystemRoot%`** (hoặc thư mục cài agent truyền vào qua tham số) **và** tên thuộc `PROTECTED_PROCESSES`. Tiến trình thật của System32 vẫn không bao giờ bị kill. `decide_app` nhận thêm `exe_path: str | None`.
- **B2 (Important)** Ghi nhớ pid đã chặn: không phát `blocked_app` + `on_block` lại cho cùng một tiến trình ở mỗi lần quét (kill thất bại → thử kill lại tối đa mỗi 10 s, nhưng chỉ thông báo một lần).
- **B3 (Minor)** Khóa theo `(pid, create_time)` để không nhầm khi pid bị dùng lại; `HashCache` giới hạn 2048 mục. `budgets.py` tạm giữ `store._q` (Claude Code thêm `store.kv_prefix()` trong WP-G).

### WP-C (server)
- **C1 (Important)** Duyệt `unblock`: luật app allow phải bỏ `category` (đặt `None`) và **thay** mọi luật block cùng tên hoặc cùng sha256; luật miền allow thay luật block cùng miền.
- **C2 (Important)** `POST /device/requests` kiểm tra `subject` khi `kind=unblock`: phải là tên miền hợp lệ (pattern của `DomainRule`) hoặc tên `.exe` → không thì 422. Duyệt không bao giờ được trả 500.
- **C3 (Important)** child-view đọc `/children/{own}/audit` không được thấy `ip` (bỏ trường, giống `/device/audit`).
- **C4 (Important)** Lệnh có thể giao 2 lần (WS + heartbeat). Giành lệnh nguyên tử: `UPDATE commands SET delivered_at=:now WHERE id=:id AND delivered_at IS NULL`, chỉ gửi khi `rowcount == 1`; WS commit từng lệnh trước khi gửi. (Agent cũng sẽ khử trùng theo `id`.)
- **C5 (Minor)** Luồng retention: bọc try/except + log, không chết im lặng.
- **C6 (Minor)** Đặt lại mật khẩu child-access → xóa các phiên child-view cũ của trẻ đó.
- **C7 (Minor)** `test_reports.py` test xóa dữ liệu: kiểm rằng sự kiện/yêu cầu **có tồn tại trước** khi xóa.

### WP-D (tray + IPC)
- **D1 (Important)** Tray khởi động lại (watchdog sẽ làm thế) thì phát lại tới 100 notice cũ. Lần poll đầu: chỉ đặt `last_id` = id mới nhất, không hiển thị.
- **D2 (Important)** Agent khởi động lại thì id reset → tray bỏ sót notice. Thêm `boot_id` (ngẫu nhiên mỗi lần tạo `IpcState`) vào `/status`; tray thấy `boot_id` đổi thì đặt `last_id = 0`.
- **D3 (Important)** Cửa sổ chặn không được mở dồn dập: tray gộp theo `(kind, subject)` — tối đa 1 cửa sổ/60 s/subject, không mở cửa sổ mới khi cửa sổ cùng subject đang mở.
- **D4 (Minor)** Cửa sổ chặn tôn trọng `can_request`; nhãn "ứng dụng" khi subject kết thúc `.exe`, "trang" khi là tên miền.
- **D5 (Minor)** `format_rule_log` đọc dữ liệu thật của server: trường `new_json`/`old_json` (chuỗi JSON) và action `command_add_time`, `command_lock`, `command_unlock`, `policy_updated`, `request_decided`… Test dùng dữ liệu đúng dạng `GET /device/audit` trả về.
- **D6 (Minor)** `POST /requests` giới hạn hàng đợi 20, đầy → 429. `ensure_tray_token` tạo token **mới mỗi lần agent khởi động** (ghi đè file).

## Đợt 2 (bắt đầu khi các WP phụ thuộc MERGED)

| WP | Nội dung | Phụ thuộc | Trạng thái |
|---|---|---|---|
| WP-G | Ghép nối agent + D7 | — | **MERGED** — G1–G12 (Claude Code làm tiếp khi Antigravity đứng im). |
| WP-E | Dashboard + phần server G1/G10 | — | **MERGED** — E1–E4 + biểu đồ theo tuần + dọn dữ liệu cũ. |
| WP-F | TLS + ghim chứng chỉ, AES-GCM, DPAPI, PRIVACY/PROTOCOL/ACCEPTANCE | — | **MERGED** |
| WP-H | Đóng gói `OGK.exe` + demo | — | **MERGED** — `packaging/build.ps1` → `dist/OGK/OGK.exe`; hướng dẫn `packaging/README-TEST.md`. |

- **D7 (thuộc WP-G, Important)** Agent tạo token IPC mới mỗi lần khởi động nhưng `IpcClient` của tray không đọc lại → tray cũ bị 401 mãi. Tray: gặp 401 thì đọc lại `data/tray/token` và thử lại một lần.
- **Lưu ý WP-G:** truyền `agent_dir` (thư mục cài agent) vào AppController để `python.exe`/`pythonw.exe` của agent/tray được bảo vệ; agent khử trùng lệnh theo `id` (WS và heartbeat).

## Cần người điều phối

- (đã xử lý) `store.wipe()` xóa `cat:%` và `store.kv_prefix()` → làm trong WP-G.
