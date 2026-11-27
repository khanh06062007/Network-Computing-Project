# STATUS — bảng việc chung (Claude Code ↔ Antigravity)

Luật: [AGENTS.md](AGENTS.md). Hợp đồng interface: [kế hoạch 3–6](docs/superpowers/plans/2026-11-27-03-remaining.md). Hạn nộp **thứ Tư 16/12/2026**.

Trạng thái WP: `TODO` → `CLAIMED (ai, khi nào)` → `DONE (chờ review)` → `MERGED` | `CHANGES` (có lỗi cần sửa, xem ghi chú).

## Đã xong (nhánh `features`, từ `agent-core`)

- Kế hoạch 1 server core, kế hoạch 2 agent core — 135 test pass.
- Thay đổi dùng chung cho WP: `AppRule.category`, `PolicyBody.school_domains`, `ALWAYS_ALLOWED_DOMAINS`, `PROTECTED_PROCESSES`, `safe_subject()`; thư viện `dnslib`, `pystray`, `pillow`, `websockets` đã cài.

## Gói việc — đợt 1 (làm song song được)

| WP | Nội dung | Trạng thái | Kết quả / ghi chú |
|---|---|---|---|
| WP-A | Lọc DNS: proxy 127.0.0.1:53, chặn miền + miền con, SafeSearch, chặn DoH, bảng phân loại ≥ 200, bộ test 50 + 20, netconfig | DONE (chờ review) | Files: `ogk/agent/dnsfilter.py`, `ogk/agent/dnsproxy.py`, `ogk/agent/netconfig.py`, `data/categories.csv` (242 mục), `data/test_domains/education.txt` (20), `data/test_domains/block_expected.txt` (50), `scripts/eval_dns.py`, `tests/agent/test_dnsfilter.py`, `tests/agent/test_dnsproxy.py`, `tests/agent/test_netconfig.py`. Test: `.venv\Scripts\python -m pytest -q tests/agent/test_dnsfilter.py tests/agent/test_dnsproxy.py tests/agent/test_netconfig.py` → 26 passed; `.venv\Scripts\python scripts/eval_dns.py` → 50/50 (100.0%), dương tính giả 0/20; toàn bộ `.venv\Scripts\python -m pytest -q` → 207 passed. Lưu ý/lệch nhẹ: kiểm tra chặn/hết ngân sách danh mục trước SafeSearch để `youtube.com` vẫn bị chặn khi hết ngân sách `entertainment`; `DnsProxy` cho `on_query=None` mặc định và khi nhận TCP vẫn thử upstream UDP trước (rồi fallback TCP nếu `tc=1`) để tương thích upstream UDP. |
| WP-B | Kiểm soát ứng dụng SHA-256 + kill + ngân sách theo nhóm | DONE (chờ review) | Files: `ogk/agent/appcontrol.py`, `ogk/agent/budgets.py`, `tests/agent/test_appcontrol.py`, `tests/agent/test_budgets.py`. Test: `.venv\Scripts\python -m pytest -q tests/agent/test_appcontrol.py tests/agent/test_budgets.py` → 13 passed (dùng hàm giả, không kill tiến trình thật); toàn bộ `.venv\Scripts\python -m pytest -q` → 207 passed. Lưu ý: `CategoryBudgets.used(day)` gọi `store._q(...)` do không sửa `ogk/agent/store.py`. |
| WP-C | Server: yêu cầu của trẻ, báo cáo, lưu 90 ngày, xóa dữ liệu, WebSocket lệnh khẩn, vai trò child-view/admin | DONE (chờ review) | Files mới: `ogk/server/routes_requests.py`, `routes_reports.py`, `routes_ws.py`, `retention.py`, `routes_admin.py`, `scripts/create_admin.py`, `tests/server/test_requests.py`, `test_reports.py`, `test_ws.py`, `test_retention.py`, `test_roles.py`. Files sửa: `ogk/server/models.py`, `deps.py`, `routes_devices.py`, `routes_auth.py`, `routes_children.py`, `main.py`. Test: `.venv\Scripts\python -m pytest tests/server -q` → 85 passed; toàn bộ `.venv\Scripts\python -m pytest -q` → 207 passed. Lưu ý: `require_csrf` giữ nguyên kiểm tra `current_parent` (chặn `child-view`/`admin` 403 ở các route ghi phụ huynh gồm `routes_policy.py`), tách `require_session_csrf` cho `POST /auth/logout` để cả 3 vai trò đều đăng xuất được. |
| WP-D | Tray UI (pystray + tkinter) + IPC 127.0.0.1:47800 | DONE (chờ review) | Files: `ogk/agent/ipc.py`, `ogk/tray/__init__.py`, `ogk/tray/__main__.py`, `ogk/tray/app.py`, `ogk/tray/windows.py`, `tests/agent/test_ipc.py`, `tests/tray/test_tray_logic.py`. Test: `.venv\Scripts\python -m pytest -q tests/agent/test_ipc.py tests/tray/test_tray_logic.py` → 14 passed; toàn bộ `.venv\Scripts\python -m pytest -q` → 207 passed. Không có chỗ lệch hợp đồng. |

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

- Khi ghép lệnh `wipe` vào `runner.py` và `ogk/agent/store.py`: cân nhắc cho `LocalStore.wipe()` xóa thêm các khóa `kv` có tiền tố `cat:%` (ngân sách theo nhóm của WP-B) để khi phụ huynh xóa toàn bộ dữ liệu của trẻ thì bộ đếm ngân sách ứng dụng/danh mục cũng được xóa sạch.
- `ogk/agent/budgets.py` (WP-B) hiện gọi `store._q("SELECT key, value FROM kv WHERE key LIKE ?", ...)` để không sửa `ogk/agent/store.py`; khi điều phối viên rà soát có thể bổ sung phương thức công khai trên `LocalStore` nếu muốn.
