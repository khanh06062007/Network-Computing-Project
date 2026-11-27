# PRIVACY — dữ liệu OGK lưu những gì, để làm gì, giữ bao lâu, ai xem

> "Công cụ đồng hành, không phải phần mềm theo dõi lén." Tài liệu này là bảng bắt buộc của đề bài (F3). Trường nào không giải thích được mục đích thì không có trong lược đồ.

Các mục ghi **(đang hoàn thiện)** chưa có trong code ở thời điểm viết (28/11/2026).

## 1. Nguyên tắc

- **Chỉ siêu dữ liệu sử dụng (NT2):** tên ứng dụng (`notepad.exe`), tên miền cấp hai (`youtube.com`, `hcmus.edu.vn`), thời lượng, dấu thời gian. Server từ chối mọi `subject` có ký tự của URL (`/ : ? = &`). Regex: `^[A-Za-z0-9._ -]+$` ở `ogk/server/routes_events.py`. Agent làm sạch trước bằng `safe_subject()`.
- **KHÔNG thu thập:** URL đầy đủ, đường dẫn trang, tiêu đề cửa sổ, nội dung gõ phím, ảnh chụp màn hình, nội dung tin nhắn/email/tài liệu, vị trí, danh bạ, micro/camera.
- **Không chia sẻ cho bên thứ ba.** Dữ liệu chỉ đi từ máy của trẻ tới server của gia đình (LAN hoặc VPS lab). Không có analytics hay CDN: `htmx.min.js` phục vụ từ chính server. DNS upstream là **DNS gốc của máy** (DNS tĩnh đã lưu hoặc DNS do DHCP cấp). Chỉ khi không đọc được gì mới dùng `1.1.1.1`.
- **Minh bạch hai chiều (NT5):** trẻ xem được cùng báo cáo và nhật ký thay đổi luật như phụ huynh (tray và trang `/web/child/{id}`). Chỉ bỏ cột IP.

## 2. Dữ liệu trên server (SQLite, `ogk/server/models.py`)

| Bảng · Trường | Mục đích | Thời hạn lưu | Ai xem được |
|---|---|---|---|
| `parents.email` | Đăng nhập, hiển thị "luật do Bố/mẹ (email) đặt" cho trẻ (NT4) | Đến khi phụ huynh yêu cầu xóa tài khoản (chưa có nút tự xóa, admin xóa tay) | Chính phụ huynh; trẻ thấy trong lý do chặn |
| `parents.password_hash` | Xác thực, Argon2id, không lưu mật khẩu gốc | Như trên | Không ai (chỉ để so khớp) |
| `parents.role`, `failed_logins`, `locked_until` | Phân quyền parent/admin; khóa tạm 15 phút sau 5 lần sai | Như trên; bộ đếm về 0 khi đăng nhập đúng | Hệ thống |
| `web_sessions.token_hash`, `csrf_token`, `role`, `child_id`, `expires_at` | Phiên đăng nhập web phía server (cookie chỉ chứa token ngẫu nhiên, DB lưu SHA-256), chống CSRF | Hết hiệu lực sau 12 h; xóa khi đăng xuất hoặc khi đặt lại mật khẩu child-view | Hệ thống |
| `children.name` | Hiển thị trên dashboard và tray | Đến khi phụ huynh xóa hồ sơ | Phụ huynh của trẻ, chính trẻ. Mã hóa AES-GCM (xem "Mã hóa và sao lưu khóa") |
| `children.birth_year` | Chỉ lưu năm sinh, không lưu ngày, để chọn chính sách theo độ tuổi (mặc định 6–11) | Như trên | Phụ huynh |
| `children.child_password_hash` | Mật khẩu xem của trẻ (vai trò `child-view`), Argon2id | Như trên | Không ai |
| `devices.fingerprint_hash` | SHA-256 của MachineGuid, nhận diện máy đã ghép, không lưu giá trị gốc | Đến khi gỡ thiết bị (giữ bản ghi `revoked_at` để thu hồi token) | Hệ thống |
| `devices.refresh_hash` | SHA-256 của refresh token (đề yêu cầu "băm bí mật thiết bị") | Xoay vòng mỗi lần refresh | Hệ thống |
| `devices.revoked_at`, `last_seen`, `policy_version`, `quota_used_sec`, `last_status` | Danh sách thu hồi; phụ huynh biết máy còn hoạt động, đang ở phiên bản luật nào, đã dùng bao nhiêu phút, tray có bị tắt không (`paused`) | Ghi đè ở mỗi heartbeat | Phụ huynh |
| `enroll_codes.code`, `expires_at`, `used_at` | Mã ghép 8 ký tự, hạn 10 phút, dùng một lần. Đây là bằng chứng phụ huynh đồng ý | Vô hiệu sau 10 phút hoặc sau khi dùng | Phụ huynh tạo mã |
| `policies.body_json`, `signature`, `version` | Luật phụ huynh đặt, có số phiên bản và chữ ký Ed25519 | Giữ mọi phiên bản (là cấu hình, không phải dữ liệu sử dụng). Phục vụ đối chiếu nhật ký | Phụ huynh, agent của trẻ |
| `events.ts, device_id, child_id, type, subject, duration_sec, policy_id` | Lược đồ sự kiện F3: báo cáo thời lượng, top 10 app/miền, số lần chặn | **90 ngày**, xóa tự động | Phụ huynh, trẻ (dạng báo cáo tổng hợp) |
| `events.event_id` *(thêm ngoài đề)* | Xem §4 | 90 ngày | Hệ thống |
| `commands.kind`, `arg`, `delivered_at` | Lệnh khẩn: khóa, mở, cộng giờ, xóa dữ liệu. Giao đúng một lần | Chưa có tác vụ tự xóa (bản ghi chỉ có loại lệnh và số phút) | Hệ thống; hành động được ghi vào `audit_log` |
| `child_requests.kind`, `subject`, `note`, `status`, `response` | "Xin thêm giờ" / "Con nghĩ trang này bị chặn nhầm" (NT3) và phản hồi của phụ huynh | **90 ngày** | Phụ huynh và trẻ. Mã hóa AES-GCM `note`/`response` |
| `daily_usage.day`, `used_sec` | Biểu đồ thời lượng theo ngày/tuần | **90 ngày** | Phụ huynh, trẻ |
| `audit_log.actor, action, ts, ip, old_json, new_json` | Nhật ký kiểm toán F4: ai, lúc nào, từ IP nào, giá trị cũ/mới | **90 ngày** | Phụ huynh (có IP); trẻ xem được nhưng **không có IP** (`/device/audit`, `/children/{id}/audit` với child-view) |

Admin (`GET /admin/stats`) chỉ thấy **số lượng** phụ huynh/trẻ/thiết bị/sự kiện, không đọc dữ liệu của trẻ.

**Mã hóa và sao lưu khóa.** `children.name`, `child_requests.note`/`response` và `audit_log.old_json`/`new_json` được
mã hóa AES-GCM (`ogk/server/crypto.py`, giá trị bắt đầu bằng `v1:`). Khóa 32 byte lấy từ biến `OGK_DATA_KEY` (base64);
nếu không đặt, server tạo khóa ngẫu nhiên và bọc DPAPI vào `data_key.dpapi` cạnh khóa ký. Lần tạo đó server ghi
**một lần** vào log chuỗi base64 của khóa: hãy chép chuỗi này ra nơi an toàn (trình quản lý mật khẩu), rồi xóa dòng log
nếu cần. File DPAPI chỉ mở được trên đúng máy đã tạo nó. Mất file hoặc chuyển máy thì đặt `OGK_DATA_KEY` bằng chuỗi đã
sao lưu. Nếu DB đã có dữ liệu `v1:` mà không tìm thấy khóa, server **từ chối khởi động** thay vì tạo khóa mới (khóa mới
sẽ làm mất toàn bộ dữ liệu cũ).

## 3. Dữ liệu trên máy của trẻ (`%ProgramData%\OGK`, ACL chỉ SYSTEM + Administrators được ghi)

| Khóa / bảng (`agent.db`) | Mục đích | Thời hạn lưu | Ai xem được |
|---|---|---|---|
| kv `device_id`, `child_id`, `server_url` | Định danh thiết bị sau khi ghép đôi | Đến khi gỡ agent (`install_agent.ps1 -Uninstall -Purge`) | SYSTEM/Admin |
| kv `access_token` (JWT 15 phút), `refresh_token` | Xác thực với server | Xoay vòng liên tục | SYSTEM/Admin. Bọc DPAPI machine scope |
| kv `policy_json`, `policy_sig` | Bản sao chính sách đã ký để áp luật khi mất mạng; kiểm lại chữ ký mỗi lần nạp | Đến khi có phiên bản mới | SYSTEM/Admin; trẻ xem nội dung luật qua "Nhật ký thay đổi luật" |
| kv `last_sync`, `last_trusted` | Mốc đồng bộ cuối (fail-closed sau 7 ngày) và mốc giờ tin cậy (chống chỉnh đồng hồ) | Ghi đè liên tục | SYSTEM/Admin |
| kv `parent_lock` | Lệnh "khóa ngay" vẫn còn sau khi khởi động lại | Đến lệnh mở khóa | SYSTEM/Admin |
| kv `saved_dns` | DNS gốc của từng adapter để khôi phục khi dừng/gỡ agent | Đến khi gỡ | SYSTEM/Admin |
| kv `child_name`, `parent_email` | Hiện "Bố/mẹ (email)" trong lý do chặn và tên trẻ trên tray | Đến khi gỡ | Trẻ (trên tray) |
| kv `cat:{ngày}:{nhóm}` | Bộ đếm ngân sách theo nhóm (games, entertainment…) | Theo ngày; bị xóa khi wipe | Trẻ (thanh tiến độ "Hôm nay em đã dùng gì") |
| bảng `usage(day, used_sec, bonus_sec)` | Bộ đếm quota ngày + giờ được cộng thêm | Theo ngày | Trẻ (tray), phụ huynh (qua heartbeat) |
| bảng `events` | Hàng đợi sự kiện khi mất mạng (cùng lược đồ server) | Xóa ngay sau khi server trả 200 | SYSTEM/Admin |
| tệp `tray\token` | Token ngẫu nhiên cho IPC tray ↔ agent (127.0.0.1:47800), tạo mới mỗi lần agent khởi động | Một phiên chạy của agent | Users chỉ có quyền đọc (tray chạy dưới quyền trẻ) |
| `agent.log` | Lỗi vận hành (khi xử lý DNS lỗi có ghi tên miền gây lỗi); không ghi lịch sử truy vấn | Xoay vòng 3 × 1 MB | SYSTEM/Admin |

Tray (`ogk/tray`) không lưu gì xuống đĩa. Nó chỉ đọc token và gọi IPC.

## 4. Hai trường thêm ngoài lược đồ sự kiện của đề

| Trường | Vì sao cần | Có làm lộ thêm thông tin không? |
|---|---|---|
| `event_id` (UUID4 do agent sinh) | **Khóa chống trùng (idempotency key)** theo yêu cầu "đồng bộ theo lô… sự kiện không bị đếm hai lần" (mục 2.3). Agent chỉ xóa sự kiện sau khi server trả 200. Nếu mất phản hồi, agent gửi lại; server bỏ các `event_id` đã có (`UNIQUE`) | Không. Đây là số ngẫu nhiên, không gắn với người hay máy |
| `type = clock_tamper` | F1 đòi "lùi đồng hồ 3 giờ… **sự kiện bị ghi nhận**", nhưng tập `type` của đề không có loại phù hợp. `subject="system_clock"`, `duration_sec` = độ lệch (giây) | Không. Chỉ ghi độ lệch đồng hồ |

Ngoài ra, khi tray bị tắt liên tục và agent tạm dừng áp luật, agent ghi một sự kiện `unlock_request` với `subject="tray_watchdog_paused"`. Loại này có sẵn trong tập của đề nên không thêm `type` mới.

## 5. Lưu trữ 90 ngày và nút "Xóa toàn bộ dữ liệu của con tôi"

- **Tự động:** `ogk/server/retention.py` xóa `events`, `child_requests`, `daily_usage`, `audit_log` cũ hơn 90 ngày. Tác vụ chạy khi server khởi động và mỗi 24 h trong luồng nền.
- **Theo yêu cầu:** nút trên trang chi tiết trẻ gọi `DELETE /children/{id}/data`:
  1. Server xóa `events`, `child_requests`, `daily_usage` của trẻ và đặt `quota_used_sec = 0`.
  2. Server tạo lệnh `wipe` cho mọi thiết bị còn hiệu lực (giao qua WebSocket < 5 s hoặc heartbeat).
  3. Agent xóa hàng đợi sự kiện và các bộ đếm theo nhóm của các ngày trước.
  4. Server ghi audit `child_data_deleted`. Dòng audit này cho trẻ biết phụ huynh đã xóa, nên không xóa nó.
- **Giữ lại bộ đếm quota hôm nay** **(đang hoàn thiện, G11)**. Bộ đếm này là dữ liệu áp luật, không phải báo cáo: xóa nó sẽ cho trẻ thêm giờ. Bản hiện tại vẫn xóa cả bảng `usage`. Bản sửa chỉ xóa sự kiện và `cat:*` của các ngày trước hôm nay.
- Chính sách (`policies`) và token ghép đôi được giữ để máy tiếp tục được bảo vệ.

## 6. Phạm vi sử dụng hợp pháp

- Chỉ cài trên máy **của con mình**, do cha mẹ hoặc người giám hộ thực hiện. **Sự đồng ý của cha mẹ (Nghị định 13/2023/NĐ-CP về bảo vệ dữ liệu cá nhân, dữ liệu của trẻ em)** được ghi nhận tại bước ghép đôi:
  - Phụ huynh đăng nhập và tự tạo mã 8 ký tự (hạn 10 phút).
  - Mã được nhập trên máy của trẻ bằng quyền Administrator.
  - Server ghi audit `device_enrolled` (thời điểm, IP, thiết bị, trẻ).
- Trẻ luôn biết mình đang được hỗ trợ:
  - Biểu tượng khay luôn hiện và có thông báo khi khởi động.
  - Nếu biểu tượng khay không hiện được sau 3 lần khởi chạy, agent **tạm dừng áp luật**: không đếm giờ, không tắt ứng dụng, không chặn DNS. Chỉ còn lệnh "Khóa" của phụ huynh và lịch tuần (ngoài khung giờ thì khóa) vẫn áp dụng. Dashboard báo đỏ cho phụ huynh khi heartbeat gửi `status="paused"` (xem "Đánh đổi NT1" trong `docs/ACCEPTANCE.md`).
- Sản phẩm **không**: đọc nội dung tin nhắn, email, tài liệu; ẩn tiến trình, ẩn service hay chống gỡ kiểu mã độc (service hiện tên "OGK" trong `services.msc`, gỡ bằng script công khai); gửi dữ liệu tới bên thứ ba. Không dùng để giám sát người lớn hoặc máy của người khác. Không thử nghiệm trên trẻ em thật khi chưa có sự đồng ý.
- **Kênh truyền:** TLS 1.2+ với CA tự ký (`scripts/gen_tls.py`), agent chỉ tin CA đó và ghim vân tay SHA-256 chứng chỉ server. Chế độ demo (`OGK.exe demo`) chạy HTTP trên 127.0.0.1. Chính sách còn được bảo vệ toàn vẹn bằng chữ ký Ed25519.
