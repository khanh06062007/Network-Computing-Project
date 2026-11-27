# AGENTS.md — luật làm việc chung cho Claude Code và Antigravity

Repo này có hai AI làm cùng lúc. **Claude Code** là người điều phối (lên kế hoạch, review, ghép nối, commit). **Antigravity** viết code theo gói việc (WP). Trạng thái chung nằm trong [STATUS.md](STATUS.md).

## Trước khi bắt đầu

1. Đọc `STATUS.md`, chọn một WP có trạng thái `TODO`, đổi thành `CLAIMED (Antigravity)` kèm thời gian.
2. Đọc phần của WP đó trong [docs/superpowers/plans/2026-11-27-03-remaining.md](docs/superpowers/plans/2026-11-27-03-remaining.md) — đó là **hợp đồng interface**: tên file, tên hàm, chữ ký, giá trị. Làm đúng chữ ký đó; WP khác và người điều phối dựa vào nó.
3. Đọc code đã có mà WP dùng tới (`ogk/common/policy.py`, `ogk/agent/*.py`, `ogk/server/*.py`, `tests/conftest.py`). Không viết lại thứ đã có.

## Khi làm

- **Chỉ tạo/sửa các file liệt kê trong WP của mình.** Cần sửa file khác (đặc biệt `ogk/agent/runner.py`, `ogk/agent/__main__.py`, `ogk/agent/service.py`, `pyproject.toml`, `scripts/install_agent.ps1`, `ogk/common/policy.py`) → ghi yêu cầu vào mục "Cần người điều phối" trong `STATUS.md`, không tự sửa.
- **Không chạy git** (không commit, push, checkout, stash, reset). Claude Code commit sau khi review.
- **TDD:** viết test trước, chạy thấy fail, rồi mới hiện thực, chạy lại thấy pass.
- Môi trường: `.venv\Scripts\python` (CPython 3.11 Windows). Test: `.venv\Scripts\python -m pytest -q`. Không cài thư viện mới; cần thì ghi vào `STATUS.md`.
- **Không** thay đổi cấu hình hệ thống thật trong test (netsh, registry, khóa màn hình, kill tiến trình thật). Dùng hàm giả được truyền vào.
- Comment/thông điệp người dùng bằng tiếng Việt, ngắn. Code tối giản, không thêm tính năng ngoài hợp đồng.
- Dữ liệu kiểm thử tên miền: chỉ tên miền công khai an toàn; nhóm "không phù hợp" dùng tên miền giả trung tính (`*.ogk-test.example`). **Cấm** tên miền nội dung người lớn thật.
- Danh mục cấm của đề bài: không đọc nội dung tin nhắn/tài liệu, không ẩn tiến trình, không gửi dữ liệu bên thứ ba.

## Khi xong

Cập nhật WP trong `STATUS.md` thành `DONE (chờ review)` và điền: danh sách file, lệnh test + kết quả (số pass), mọi chỗ lệch khỏi hợp đồng và lý do. Claude Code review → `MERGED` hoặc ghi lỗi cần sửa → `CHANGES`.
