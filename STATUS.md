# STATUS — bảng việc chung (Claude Code ↔ Antigravity)

Luật: [AGENTS.md](AGENTS.md). Hợp đồng interface: [kế hoạch 3–6](docs/superpowers/plans/2026-11-27-03-remaining.md). Hạn nộp **thứ Tư 16/12/2026**.

Trạng thái WP: `TODO` → `CLAIMED (ai, khi nào)` → `DONE (chờ review)` → `MERGED` | `CHANGES` (có lỗi cần sửa, xem ghi chú).

## Đã xong (nhánh `features`, từ `agent-core`)

- Kế hoạch 1 server core, kế hoạch 2 agent core — 135 test pass.
- Thay đổi dùng chung cho WP: `AppRule.category`, `PolicyBody.school_domains`, `ALWAYS_ALLOWED_DOMAINS`, `PROTECTED_PROCESSES`, `safe_subject()`; thư viện `dnslib`, `pystray`, `pillow`, `websockets` đã cài.

## Gói việc — đợt 1 (làm song song được)

| WP | Nội dung | Trạng thái | Kết quả / ghi chú |
|---|---|---|---|
| WP-A | Lọc DNS: proxy 127.0.0.1:53, chặn miền + miền con, SafeSearch, chặn DoH, bảng phân loại ≥ 200, bộ test 50 + 20, netconfig | TODO | |
| WP-B | Kiểm soát ứng dụng SHA-256 + kill + ngân sách theo nhóm | TODO | |
| WP-C | Server: yêu cầu của trẻ, báo cáo, lưu 90 ngày, xóa dữ liệu, WebSocket lệnh khẩn, vai trò child-view/admin | TODO | |
| WP-D | Tray UI (pystray + tkinter) + IPC 127.0.0.1:47800 | TODO | |

## Đợt 2 (bắt đầu khi WP-C MERGED)

| WP | Nội dung | Trạng thái | Kết quả / ghi chú |
|---|---|---|---|
| WP-E | Dashboard web Jinja2 + HTMX | TODO (chờ WP-C) | |
| WP-F | TLS + ghim chứng chỉ, AES-GCM, DPAPI, PRIVACY.md, PROTOCOL.md, ACCEPTANCE.md | TODO (chờ đợt 1) | |

## Người điều phối (Claude Code)

| Việc | Trạng thái |
|---|---|
| Ghép WP-A/B/D vào `runner.py` (DNS proxy, app control, IPC, WebSocket, tray watchdog, lệnh `wipe`) | chờ đợt 1 |
| Service đổi DNS khi start/stop; `install_agent.ps1` đặt policy tắt DoH trình duyệt | chờ WP-A |
| Đóng gói `OGK.exe` (PyInstaller) để người dùng test | cuối cùng |

## Cần người điều phối

_(Antigravity ghi vào đây nếu cần sửa file ngoài WP, cần thư viện mới, hoặc hợp đồng mâu thuẫn.)_
