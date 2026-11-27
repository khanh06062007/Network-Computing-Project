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
| WP-A | CHANGES | xem A1–A6 |
| WP-B | CHANGES | xem B1–B3 |
| WP-C | CHANGES | xem C1–C7 |
| WP-D | CHANGES | xem D1–D6 |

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
| WP-G | Ghép nối agent: DNS proxy + app control + ngân sách + IPC + WebSocket + tray watchdog + wipe (mục WP-G trong kế hoạch) | A, B, D MERGED | TODO |
| WP-E | Dashboard web Jinja2 + HTMX (mục WP-E) | C MERGED | TODO |
| WP-F | TLS + ghim chứng chỉ, AES-GCM, DPAPI, PRIVACY.md, PROTOCOL.md, ACCEPTANCE.md | E, G MERGED | TODO |
| WP-H | Đóng gói `OGK.exe` (PyInstaller) + script demo để người dùng test | F MERGED | TODO |

## Cần người điều phối

- (đã xử lý) `store.wipe()` xóa `cat:%` và `store.kv_prefix()` → làm trong WP-G.
