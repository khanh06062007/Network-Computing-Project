# STATUS — bảng việc chung (Claude Code ↔ Antigravity)

Luật: [AGENTS.md](AGENTS.md). Hợp đồng interface: [kế hoạch 3–6](docs/superpowers/plans/2026-11-27-03-remaining.md). Hạn nộp **thứ Tư 16/12/2026**.

Trạng thái WP: `TODO` → `CLAIMED (ai, khi nào)` → `DONE (chờ review)` → `MERGED` | `CHANGES` (có lỗi cần sửa, xem danh sách bên dưới).

## Đã xong (nhánh `features`)

- Kế hoạch 1 + 2 (server core, agent core).
- Đợt 1 bản đầu của WP-A..D đã commit (`7a40ac7`, 207 test pass). Review của Claude Code tìm ra lỗi → các WP chuyển **CHANGES**.

## Đợt 1 — sửa theo review (làm song song được, mỗi WP vẫn chỉ sửa file của nó)

Mỗi lỗi: **viết test tái hiện trước (thấy fail), rồi sửa (thấy pass)**. Xong thì `DONE (chờ review)` + liệt kê tên test mới.

| WP | Trạng thái | Ghi chú |
|---|---|---|
| WP-A | DONE (chờ review) | Đã sửa **A7, A8** (A1–A8 xong). File: `ogk/agent/netconfig.py`, `tests/agent/test_netconfig.py`. Test mới: `test_a7_dhcp_adapter_ignores_dhcp_nameserver_and_restores_dhcp`, `test_a7_static_ipv4_ipv6_reads_nameserver_with_unbraced_guid_and_restores_static`, `test_a8_vietnamese_adapter_name_and_utf8_encoding`. `.venv\Scripts\python -m pytest -q tests/agent/test_netconfig.py tests/agent/test_appcontrol.py` → 33 passed; `.venv\Scripts\python scripts/eval_dns.py` → 50/50 (100.0%), dương tính giả 0/20; toàn bộ `.venv\Scripts\python -m pytest -q` → 280 passed. Không lệch hợp đồng (`current_dns` thêm tham số từ khóa `*, reg=winreg` giữ mặc định `winreg`). |
| WP-B | DONE (chờ review) | Đã sửa **B4** (B1–B4 xong). File: `ogk/agent/appcontrol.py`, `tests/agent/test_appcontrol.py`. Test mới: `test_b4_fake_svchost_in_windows_temp_blocked_by_sha256_and_name`, `test_b4_real_system32_protected_even_with_name_rule_but_sha256_beats_protected`, `test_b4_explorer_exact_path_protected_and_temp_explorer_blocked` (và cập nhật `test_b1_renamed_protected_process_outside_system_root_is_blocked`). `.venv\Scripts\python -m pytest -q tests/agent/test_netconfig.py tests/agent/test_appcontrol.py` → 33 passed; toàn bộ `.venv\Scripts\python -m pytest -q` → 280 passed. Không lệch hợp đồng. |
| WP-C | MERGED (`6b72e76`) | C1–C7 đạt. Ghi chú nhỏ: test C4 chưa thật sự tái hiện race (code đúng) — không bắt buộc sửa. |
| WP-D | MERGED (`6b72e76`) | D1–D6 đạt. D7 (tray đọc lại token khi 401) chuyển vào WP-G. |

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
| WP-G | Ghép nối agent: DNS proxy + app control + ngân sách + IPC + WebSocket + tray watchdog + wipe (mục WP-G trong kế hoạch) **+ D7** | interface A/B/D đã chốt → **làm ngay được** (song song với A7/A8/B4) | DONE (chờ review) — Files: `ogk/agent/store.py`, `budgets.py`, `winsys.py`, `wsclient.py`, `runner.py`, `__main__.py`, `service.py`, `ogk/tray/app.py`, `scripts/install_agent.ps1`, `tests/agent/test_runner.py`, `test_wsclient.py`, `test_integration.py`, `tests/tray/test_tray_logic.py`. Test: `.venv\Scripts\python -m pytest tests/agent/ tests/tray/ -v` → 161 passed; toàn bộ `.venv\Scripts\python -m pytest -q` → 280 passed. Lệch/lưu ý: (1) `install_agent.ps1` gọi `set_browser_doh_policy(True)` khi cài và `(False)` khi gỡ (ngược chiều với bản nháp kế hoạch nhưng khớp hiện thực `netconfig.py` nơi `True` là đặt policy tắt DoH); (2) `build_agent` truyền `agent_dir=Path(sys.executable).parent` (thư mục `.venv\Scripts`, lưu ý `sys._base_executable` có thể ở thư mục Python gốc khi chạy trong venv). |
| WP-E | Dashboard web Jinja2 + HTMX (mục WP-E) | C MERGED → **làm ngay được** | DONE (chờ review) — Files: `ogk/server/web/__init__.py`, `ogk/server/web/router.py`, `ogk/server/web/static/htmx.min.js` (cục bộ 50.917 B, không CDN), `ogk/server/templates/*.html` + `partials/*.html`, `ogk/server/main.py`, `tests/server/test_web.py`. Test: `.venv\Scripts\python -m pytest tests/server/test_web.py -q` → 10 passed; `tests/server -q` → 107 passed; toàn bộ `.venv\Scripts\python -m pytest -q` → 280 passed. Không lệch hợp đồng. |
| WP-F | TLS + ghim chứng chỉ, AES-GCM, DPAPI, PRIVACY.md, PROTOCOL.md, ACCEPTANCE.md | E, G MERGED | TODO |
| WP-H | Đóng gói `OGK.exe` (PyInstaller) + script demo để người dùng test | F MERGED | TODO |

- **D7 (thuộc WP-G, Important)** Agent tạo token IPC mới mỗi lần khởi động nhưng `IpcClient` của tray không đọc lại → tray cũ bị 401 mãi. Tray: gặp 401 thì đọc lại `data/tray/token` và thử lại một lần.
- **Lưu ý WP-G:** truyền `agent_dir` (thư mục cài agent) vào AppController để `python.exe`/`pythonw.exe` của agent/tray được bảo vệ; agent khử trùng lệnh theo `id` (WS và heartbeat).

## Cần người điều phối

- (đã xử lý) `store.wipe()` xóa `cat:%` và `store.kv_prefix()` → làm trong WP-G.
