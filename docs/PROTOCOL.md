# Đặc tả giao thức OGK (mục 2.3 của đề)

Tài liệu mô tả **đúng code hiện tại** (`ogk/server/routes_*.py`, `ogk/agent/*.py`, `ogk/tray/*.py`, 28/11/2026). Mục ghi **(đang hoàn thiện)** thuộc WP-F/WP-G, chưa có trong code. Mọi thời gian trên dây là ISO 8601 UTC. "Ngày" để tính quota là ngày theo `Asia/Ho_Chi_Minh`.

## 1. Kiến trúc

```
        MÁY CỦA TRẺ (Windows 10/11)                                 MÁY CHỦ (LAN / VPS lab)
+-------------------------------------------------+          +--------------------------------------+
| OGK Agent — Windows Service "OGKAgent" (SYSTEM) |  HTTP(S) | OGK Server — FastAPI + Uvicorn       |
|  Limiter (quota + lịch 7x48)  TrustedClock      |  REST    |  /enroll /token/refresh /heartbeat   |
|  AppController (psutil + SHA-256, kill)         |--------->|  /policy /events /device/*           |
|  DnsProxy 127.0.0.1:53 + [::1]:53 (UDP+TCP)     |  60 s    |  /children/* /requests/* /auth/*     |
|  PolicyCache (kiểm chữ ký Ed25519)              |          |  /ws/device (WebSocket)              |
|  LocalStore SQLite %ProgramData%\OGK\agent.db   |<========>|  SQLite WAL + SQLAlchemy             |
|  IpcServer 127.0.0.1:47800 (token)              |   WS     |  Khóa bí mật Ed25519 ký chính sách   |
+----------------^--------------------------------+  lệnh    |  Luồng nền xóa dữ liệu > 90 ngày     |
                 | HTTP JSON + X-OGK-Token                   +-----------------^--------------------+
+----------------+--------------------------------+                            | HTTP(S) + cookie
| Tray UI (python -m ogk.tray, quyền của trẻ)     |                  +---------+-----------------+
|  icon + tooltip còn lại, toast 10/5/1 phút      |                  | Dashboard (Jinja2 + HTMX) |
|  cửa sổ "Còn 60 giây", cửa sổ giải thích chặn   |                  | /web/login  (phụ huynh)   |
|  "Xin thêm giờ", "Con nghĩ trang này bị chặn    |                  | /web/child/{id} (trẻ)     |
|   nhầm", "Hôm nay em đã dùng gì", nhật ký luật  |                  +---------------------------+
+-------------------------------------------------+
   Trình duyệt / ứng dụng của trẻ --DNS--> 127.0.0.1:53 --(cho phép)--> DNS gốc của máy
```

Ba kênh tin cậy:
- **Agent ↔ server:** JWT thiết bị + chữ ký Ed25519 trên chính sách. TLS 1.2+, CA riêng và ghim SHA-256 của chứng chỉ server.
- **Phụ huynh ↔ server:** cookie phiên HttpOnly + CSRF.
- **Tray ↔ agent:** chỉ loopback + token cục bộ.

## 2. Xác thực

| Bên gọi | Cơ chế | Chi tiết |
|---|---|---|
| Phụ huynh / trẻ (child-view) / admin | Cookie `ogk_session` | HttpOnly, Secure (`OGK_COOKIE_SECURE`), SameSite=Lax, 12 h. Server lưu SHA-256 của token trong `web_sessions`. Mọi thao tác ghi cần header `X-CSRF-Token` (hoặc field `csrf_token` trong form) khớp token của phiên. `POST /auth/logout` xóa phiên phía server |
| Agent | `Authorization: Bearer <JWT>` | HS256, `{"sub": device_id, "child_id", "role": "device", "exp"}`, hạn 15 phút. Thiết bị bị gỡ (`revoked_at`) → 401 ngay ở request kế tiếp |
| Agent (gia hạn) | `POST /token/refresh` | Refresh token 32 byte ngẫu nhiên. Server chỉ lưu SHA-256. **Xoay vòng** mỗi lần dùng, cập nhật có điều kiện nên hai lần refresh song song chỉ một lần thắng |
| Tray | `X-OGK-Token` | Nội dung tệp `%ProgramData%\OGK\tray\token`, tạo mới mỗi lần agent khởi động. So sánh bằng `hmac.compare_digest` |

`ServerClient.request()` (`ogk/agent/sync.py`):
- Gặp 401 thì tự refresh rồi gửi lại một lần.
- Refresh trả 403 (thiết bị đã bị gỡ) thì ném `DeviceRevoked`, agent dừng.

## 3. Ghép đôi (enrollment), điểm ghi nhận sự đồng ý

1. **Phụ huynh tạo mã.** `POST /children/{child_id}/enroll-codes` (cookie + CSRF) → `201`:
   ```json
   {"code": "K7M2QXPA", "expires_at": "2026-11-28T03:10:00Z"}
   ```
   - Mã gồm 8 ký tự từ `ABCDEFGHJKLMNPQRSTUVWXYZ23456789` (bỏ 0/O/1/I), hạn **10 phút**, dùng một lần.
   - Chỉ tạo được cho trẻ của chính mình (IDOR → 404).
2. **Agent gửi mã.** `POST /enroll` (không cần xác thực, giới hạn 10 lần/60 s/IP):
   ```json
   {"code": "k7m2qxpa", "fingerprint": "<MachineGuid>"}
   ```
   → `201`:
   ```json
   {"device_id": 3, "child_id": 1, "access_token": "eyJhbGciOi...", "refresh_token": "Yq3...", "expires_in": 900}
   ```
   - Mã được chuẩn hóa (`strip().upper()`).
   - Server giành mã nguyên tử: `UPDATE enroll_codes SET used_at=now WHERE code=? AND used_at IS NULL AND expires_at>now`. Nếu `rowcount ≠ 1` → `400 "Mã ghép không hợp lệ hoặc đã hết hạn"`.
   - Server lưu `sha256(fingerprint)` và `sha256(refresh)`.
   - Server ghi audit `device_enrolled` (actor `device`, IP, `device_id`). Đây là bằng chứng phụ huynh đồng ý theo Nghị định 13/2023.
3. **Agent lưu kết quả.** `device_id`, `child_id`, các token và `server_url` được lưu vào kho cục bộ. Khóa công khai `policy_signing.pub.pem` được chép vào `%ProgramData%\OGK` (`--pubkey`).

```mermaid
sequenceDiagram
    actor P as Phụ huynh (dashboard)
    participant S as OGK Server
    participant A as Agent (Admin, máy trẻ)
    P->>S: POST /children/1/enroll-codes (cookie, X-CSRF-Token)
    S-->>P: 201 {code: "K7M2QXPA", expires_at: +10'}
    Note over P,A: Phụ huynh nhập mã trên máy của trẻ
    A->>S: POST /enroll {code, fingerprint=MachineGuid}
    S->>S: UPDATE ... used_at (nguyên tử), lưu sha256(fp), sha256(refresh), audit device_enrolled
    S-->>A: 201 {device_id, child_id, access_token(15'), refresh_token}
    A->>S: POST /heartbeat (Bearer)
    S-->>A: {policy_version: 1, commands: [], server_time}
    A->>S: GET /policy
    S-->>A: {policy, signature}  → kiểm Ed25519 rồi mới áp
```

### 3.1. Gói ghép đôi và tìm lại server khi đổi IP

Áp dụng cho máy cài bằng `CaiDat-OGK.exe`. Danh tính của server không phải là địa chỉ IP mà gồm ba thứ: CA riêng, SHA-256 của chứng chỉ, và tên cố định `ogk-server` trong SAN.

`ghep-doi.json` (`ogk/common/pairing.py`) chỉ chứa thông tin công khai:

| Trường | Ý nghĩa |
|---|---|
| `urls` | Mọi địa chỉ IPv4 của máy phụ huynh lúc tạo bộ cài |
| `pin` | SHA-256 của chứng chỉ server |
| `ca_pem`, `pubkey_pem` | Chứng chỉ CA và khóa công khai kiểm chữ ký chính sách |
| `tls_name` | `ogk-server`, tên dùng cho SNI và kiểm SAN thay cho IP trong URL |

Tìm server, cổng UDP **8444**:

```text
Agent  → broadcast   OGK? <pin>
Server → agent       OGK! <pin> <cổng HTTPS>     (chỉ trả lời khi pin đúng là của mình)
```

- Agent thử song song các địa chỉ đã biết và địa chỉ vừa trả lời. Câu trả lời UDP **chỉ là gợi ý**: không có chữ ký nên ai trong LAN cũng giả được. Agent chỉ chọn địa chỉ sau khi `GET /health` qua TLS đúng CA, đúng tên và đúng pin.
- Mã ghép và token không bao giờ được gửi trước bước kiểm đó.
- Đang chạy mà mất kết nối thì agent tìm lại, tối đa 30 giây một lần. Trong lúc chờ, agent vẫn áp chính sách đã lưu.
- Broadcast không đi qua router hoặc NAT của máy ảo. Khi đó agent dựa vào danh sách `urls`.
- Thiết bị ghép theo cách cũ (không có `tls_name`) giữ nguyên hành vi: nối đúng một URL.

Sau 15 phút, `POST /token/refresh {"device_id": 3, "refresh_token": "Yq3..."}` → `200 {"access_token", "refresh_token" (mới), "expires_in": 900}`. Refresh token cũ vô hiệu. Sai token → `401`, thiết bị đã gỡ → `403`.

## 4. Nhịp tim (heartbeat) 60 giây

Luồng `ogk-sync` (`Agent.run_forever` → `Syncer.sync_once`) chạy mỗi `SYNC_EVERY_SEC = 60`.

`POST /heartbeat` (Bearer):
```json
{"policy_version": 3, "quota_used_sec": 1520, "status": "active"}
```
`status` ∈ `active | idle | locked | paused`. `paused` là khi tray bị tắt và agent tạm dừng áp luật. Server đã nhận giá trị này; phía agent gửi nó **(đang hoàn thiện)**.

→ `200`:
```json
{"policy_version": 4,
 "commands": [{"id": 12, "kind": "add_time", "arg": 15}],
 "server_time": "2026-11-28T03:15:00.123456Z"}
```

Server xử lý:
- Cập nhật `devices.policy_version`, `quota_used_sec`, `last_status`, `last_seen`.
- Upsert `daily_usage(device_id, ngày VN)`.
- Giành từng lệnh chờ bằng `UPDATE commands SET delivered_at=now WHERE id=? AND delivered_at IS NULL`. Lệnh chỉ được trả nếu `rowcount == 1`, nên không giao hai lần khi WebSocket cùng chạy.

Agent xử lý theo thứ tự:
1. `clock.sync(server_time)`: neo lại đồng hồ tin cậy (§9).
2. `mark_synced`: gia hạn thời gian ân hạn ngoại tuyến.
3. Nếu `policy_version` khác bản đang giữ thì gọi `GET /policy` (§5).
4. Đẩy hàng đợi sự kiện (§7).
5. Đồng bộ yêu cầu của trẻ (§10).
6. Đưa `commands` vào hàng đợi lệnh. Vòng `tick()` 1 s sẽ áp lệnh, khử trùng theo `id` (nhớ 500 id gần nhất).

Thay đổi chính sách trên dashboard có hiệu lực trên máy trẻ chậm nhất **≤ 60 s**, tức một chu kỳ heartbeat.

## 5. Chính sách có ký: `GET /policy`

→ `200`:
```json
{"policy": {"app_rules": [{"action": "block", "category": null, "name": "game.exe", "sha256": "9f86d0...0a08"}],
            "category_actions": {"education": "allow", "entertainment": "limit", "games": "limit",
                                 "inappropriate": "block", "social": "block", "uncategorized": "allow"},
            "category_budgets_min": {"entertainment": 60, "games": 45},
            "child_id": 1, "domain_rules": [{"action": "block", "domain": "example-game.com"}],
            "issued_at": "2026-11-28T03:14:40.000000Z", "offline_grace_days": 7,
            "safesearch": true, "schedule": ["000000000000001111111111111111111111111111000000", "..."],
            "school_domains": ["hcmus.edu.vn"], "version": 4,
            "weekday_quota_min": 90, "weekend_quota_min": 120},
 "signature": "pQ3w...base64 64 byte...=="}
```

**Ký** (`ogk/common/policy.py`):
- Canonical JSON = `json.dumps(policy, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`, mã hóa UTF-8.
- `signature = base64(Ed25519_sign(sk, canonical))`.
- Server giữ khóa bí mật (`OGK_SIGNING_KEY_PATH`). Agent chỉ có khóa công khai.

Vì sao dùng chữ ký thay cho HMAC: HMAC buộc server giữ bí mật đối xứng cho từng thiết bị. Như vậy trái yêu cầu "băm bí mật thiết bị", và ai lấy được bí mật trên máy trẻ là ký được chính sách giả.

**Phiên bản:**
- Mỗi lần lưu (`PUT /children/{id}/policy`, form dashboard, hoặc duyệt yêu cầu `unblock`) tạo một bản `version = max+1`, có ràng buộc `UNIQUE(child_id, version)`.
- Hai người lưu cùng lúc → `409`.
- Mỗi lần lưu ghi audit `policy_updated` kèm `old_json` và `new_json`.

**Agent kiểm** (`PolicyCache.accept`). Chính sách chỉ được nhận khi đủ ba điều kiện:
1. Chữ ký đúng trên canonical JSON nhận được.
2. `child_id` trùng trẻ đã ghép.
3. `version ≥` bản đang giữ (**chống hạ cấp / phát lại** bản cũ, nới lỏng hơn).

Agent cũng kiểm lại chữ ký mỗi lần nạp từ `agent.db`. Nếu kho cục bộ bị sửa, agent bỏ bản đó và áp mặc định cho tới lần tải lại.

## 6. Lệnh khẩn qua WebSocket `/ws/device` (< 5 s)

**Phụ huynh gửi lệnh.** `POST /devices/{device_id}/commands` (cookie + CSRF):
```json
{"kind": "add_time", "arg": 15}
```
→ `201 {"id": 12}`.
- `kind` ∈ `lock | unlock | add_time | wipe`.
- `add_time` cần `arg` 1..240. Các lệnh khác cần `arg = 0`, sai → `422`.
- Mỗi lệnh ghi audit `command_<kind>`.

**Kết nối WebSocket:**
- Agent (`ogk/agent/wsclient.py`) gọi `GET /devices/me` trước để token được refresh nếu cần.
- Sau đó agent nối `ws(s)://host/ws/device` với header `Authorization: Bearer <JWT>`. Server cũng nhận `?token=`.
- Token sai, hết hạn hoặc thiết bị đã gỡ → server đóng với mã **1008**.

**Giao lệnh:**
- Server quét mỗi 1 s, giành lệnh nguyên tử (§4), commit từng lệnh rồi mới gửi:
  ```json
  {"type": "command", "id": 12, "kind": "add_time", "arg": 15}
  ```
- Agent đưa lệnh vào hàng đợi; `tick()` áp nó trong ≤ 1 s:
  - `lock`: đặt `parent_lock`, bền qua khởi động lại; khóa phiên bằng `LockWorkStation`.
  - `unlock`: bỏ `parent_lock`.
  - `add_time`: cộng `bonus_sec` cho hôm nay và ghi sự kiện `override_granted`.
  - `wipe`: xem PRIVACY.md §5.
- Mất kết nối → nối lại sau 2, 4, 8 … ≤ 60 s.
- Heartbeat là đường dự phòng (≤ 60 s).

Độ trễ thực tế ≈ 1 s quét + 1 s tick.

## 7. Sự kiện theo lô, có khóa chống trùng

`POST /events` (Bearer, 1..500 sự kiện mỗi lô):
```json
{"events": [
  {"event_id": "0b0c6c1e-3f7a-4c55-9d0e-6a1f7c2b9e11", "ts": "2026-11-28T03:12:05.120000+00:00",
   "type": "blocked_domain", "subject": "facebook.com", "duration_sec": 0, "policy_id": 4},
  {"event_id": "5d2e...", "ts": "2026-11-28T03:13:40+00:00",
   "type": "app_stop", "subject": "notepad.exe", "duration_sec": 312, "policy_id": 4}]}
```
→ `200 {"accepted": 1, "duplicates": 1}`.

- `device_id` và `child_id` **lấy từ token**, không tin body.
- `type` thuộc 9 loại của đề + `clock_tamper`.
- `subject` khớp `^[A-Za-z0-9._ -]+$`: URL bị `422`.
- `ts` phải có múi giờ.
- Server khử trùng theo `event_id` (UNIQUE), cả trong một lô lẫn giữa các lô.
- Agent chỉ `ack_events` (xóa khỏi hàng đợi) sau `200`. Nếu mất phản hồi, agent gửi lại; server báo `duplicates`, không đếm hai lần.

## 8. Ngoại tuyến và fail-closed

Khi mất mạng, heartbeat lỗi và `sync_once` trả `[]`. Vòng `tick()` vẫn chạy mỗi giây:
- Đếm giờ theo đồng hồ tin cậy.
- Áp bản chính sách đã ký trong kho.
- Ghi sự kiện vào hàng đợi SQLite.

Khi có mạng lại, agent gửi lô 500 sự kiện cho tới khi hết hàng đợi.

**Fail-closed** (`PolicyCache.effective`): nếu `now − last_sync > offline_grace_days` (mặc định **7 ngày**, phụ huynh chỉnh được 1–30), hoặc chưa từng có chính sách, agent áp **chính sách mặc định 6–11 tuổi**:
- 90/120 phút; khung 07:00–21:00.
- Chặn mạng xã hội và nhóm không phù hợp.
- Games 45 phút, giải trí 60 phút.
- SafeSearch bật.

Danh sách an toàn NT6 vẫn luôn được phép. Lý do bảo vệ: fail-open sẽ thưởng cho hành vi rút dây mạng để lách luật.

## 9. Chống chỉnh đồng hồ

`TrustedClock` (`ogk/agent/clock.py`):
- Giờ tin cậy = `anchor + (monotonic() − anchor_mono)`, không đọc giờ hệ thống khi đang chạy.
- Khởi động: `anchor = max(giờ hệ thống, last_trusted đã lưu)`. Agent lưu `last_trusted` mỗi 10 s, nên lùi giờ rồi khởi động lại cũng không quay về được.
- `check()` mỗi tick: nếu độ lệch giờ hệ thống − giờ tin cậy thay đổi > **120 s** → ghi sự kiện `clock_tamper` (subject `system_clock`, `duration_sec` = độ lệch). Mỗi lần chỉnh chỉ ghi một lần.
- Mỗi heartbeat: `sync(server_time)` neo lại theo giờ server. Nếu giờ tin cậy chạy trước server > 120 s (chỉnh tiến khi tắt máy) → ghi `clock_tamper` và ngày quay về đúng.
- Quota tính theo ngày của giờ tin cậy. Lùi đồng hồ 3 giờ **không** đổi ngày, không tạo quota mới.
- Máy ngủ (một tick > 5 s) không được tính là thời gian sử dụng.

## 10. Yêu cầu của trẻ: "Xin thêm giờ" → duyệt → `add_time`

| Bước | Kênh | Endpoint | Body / kết quả |
|---|---|---|---|
| 1 | Tray → agent | `POST http://127.0.0.1:47800/requests` | `{"kind":"more_time","subject":"","note":"Con làm nốt bài toán"}` → `201 {"queued":true}` (hàng đợi tối đa 20, đầy → `429`) |
| 2 | Agent → server (luồng sync) | `POST /device/requests` | → `201 {"id": 7}`; audit `child_request`. Lỗi mạng thì giữ lại để gửi lần sau |
| 3 | Phụ huynh | `GET /children/1/requests?status=pending` hoặc trang `/web/children/1/requests` | danh sách kèm `note` |
| 4 | Phụ huynh | `POST /requests/7/decide` | `{"approve":true,"response":"Được 15 phút nhé","minutes":15}` → `{"id":7,"status":"approved","response":"..."}`. Đã xử lý → `409` |
| 5 | Server | — | Tạo `Command(add_time, 15)` cho đúng thiết bị đã gửi; audit `request_decided` |
| 6 | Server → agent | WS (< 5 s) hoặc heartbeat | `{"type":"command","id":13,"kind":"add_time","arg":15}` → quota +15', sự kiện `override_granted` |
| 7 | Agent → tray | `GET /device/requests` ở lần sync sau (≤ 60 s) | `pending → approved`, agent đẩy notice `request_answered` "Yêu cầu xin thêm giờ đã được đồng ý. Lời nhắn: …" |

```mermaid
sequenceDiagram
    actor C as Trẻ (Tray)
    participant A as Agent
    participant S as Server
    actor P as Phụ huynh
    C->>A: POST /requests {kind: more_time, note} (X-OGK-Token)
    A-->>C: 201 queued
    A->>S: POST /device/requests (Bearer)
    S-->>A: 201 {id: 7}
    P->>S: POST /requests/7/decide {approve: true, minutes: 15} (CSRF)
    S->>S: status=approved, Command add_time(15), audit request_decided
    S-->>A: WS {type: command, id: 13, kind: add_time, arg: 15}  (< 5 s)
    A->>A: limiter.add_time(15), event override_granted
    A->>S: GET /device/requests (lần sync kế tiếp)
    S-->>A: [{id: 7, status: approved, response: "..."}]
    A-->>C: notice request_answered → toast
```

**Yêu cầu mở chặn** (`kind: "unblock"`): `subject` phải là tên miền hợp lệ hoặc tên `.exe`, sai → `422`. Khi phụ huynh duyệt, server phát hành **chính sách mới** đã ký:
- Tên miền: thay mọi luật block cùng miền bằng `DomainRule(allow)`.
- Ứng dụng: thay luật block cùng tên/SHA-256 bằng `AppRule(allow, category=None)`.

Agent nhận chính sách mới qua heartbeat (§4–5).

## 11. IPC tray ↔ agent (`127.0.0.1:47800`)

HTTP/1.1 JSON (`ogk/agent/ipc.py`). Mọi request cần `X-OGK-Token`, sai → `401`. Body > 64 KB hoặc JSON hỏng → `422`.

| Endpoint | Ý nghĩa | Phản hồi |
|---|---|---|
| `GET /status` | Tooltip, thời gian còn lại | `{"state":"ok|grace|locked","remaining_sec":1260,"reason":null|"quota"|"schedule"|"parent","used_sec":4140,"policy_version":4,"online":true,"child_name":"Bé An","boot_id":"9c1f..."}` |
| `GET /notices?after=N` | Thông báo mới (giữ 100 bản) | `[{"id":5,"kind":"blocked_domain","title":"Đã chặn facebook.com","message":"Trang web thuộc nhóm social đang bị chặn.","subject":"facebook.com","rule_by":"Bố/mẹ (ph@example.com)","can_request":true}]` |
| `POST /heartbeat` | Tray còn sống + `idle_sec` (GetLastInputInfo), mỗi 5 s | `{"ok":true}` |
| `POST /requests` | Xem §10 | `201` / `429` |
| `GET /report` | Agent chuyển tiếp `GET /device/report?days=1` | báo cáo, lỗi mạng → `{"offline":true}` |
| `GET /rule-log` | Agent chuyển tiếp `GET /device/audit` (không có IP) | danh sách audit |

Các `kind` của notice: `started, warning, grace, locked, blocked_app, blocked_domain, request_answered`.

Vì sao agent cần tray:
- Service chạy ở session 0 nên không đo được thời gian không thao tác. Agent dùng `idle_sec` của tray khi tray heartbeat trong 15 s gần nhất.
- Khi đổi `boot_id`, tray đặt lại `last_id`. Khi gặp `401`, tray đọc lại token một lần.

**Watchdog (NT1):**
- Tray không heartbeat > 60 s thì service khởi chạy lại tray trong phiên người dùng.
- 3 lần liên tiếp vẫn không thấy tray → **tạm dừng áp luật**: không đếm giờ, không khóa, không kill, DNS cho qua.
- Tray xuất hiện lại → agent áp luật tiếp.

## 12. DNS proxy (`ogk/agent/dnsproxy.py`, `dnsfilter.py`)

- **Lắng nghe:** `127.0.0.1:53` và `[::1]:53`, UDP + TCP (dnslib). Service đổi DNS của mọi adapter (IPv4 và IPv6) về loopback khi start. Khi dừng, service khôi phục DNS gốc (tĩnh, hoặc DHCP nếu adapter dùng DHCP).
- **Upstream:** DNS gốc đầu tiên không phải loopback (ưu tiên IPv4, kể cả DNS do DHCP cấp). Chỉ khi không có gì mới dùng `1.1.1.1:53`. Timeout 3 s; trả lời bị cắt (TC) thì hỏi lại bằng TCP.

**Thứ tự quyết định** (`decide_domain`). Mọi khớp là **khớp theo nhãn hậu tố**, tức một tên miền và toàn bộ tên miền con: `a.b.facebook.com` khớp `facebook.com`, nhưng `notfacebook.com` thì không.
1. **An toàn (NT6):** `ALWAYS_ALLOWED_DOMAINS` (`tongdai111.vn`, `moet.gov.vn`, `chinhphu.vn`, `dichvucong.gov.vn`, cập nhật Windows) + `school_domains` + đích SafeSearch → luôn allow.
2. **Luật miền của phụ huynh:** luật cụ thể nhất thắng.
3. **Điểm cuối DoH** (`dns.google`, `cloudflare-dns.com`, `mozilla.cloudflare-dns.com`, `dns.quad9.net`, `doh.opendns.com`, `dns.adguard.com`, `doh.cleanbrowsing.org`, `dns.nextdns.io`, … 22 mục) → block.
4. **Danh mục** (`data/categories.csv`, 242 mục, 6 nhóm): `block` → chặn; `limit` mà đã hết ngân sách nhóm → chặn.
5. **SafeSearch** (khi `safesearch=true`) → trả CNAME tới đích an toàn:

   | Tên miền | CNAME |
   |---|---|
   | `google.com`, `google.com.vn`, `google.<ccTLD>` (không gồm `google.org`) | `forcesafesearch.google.com` |
   | `bing.com` | `strict.bing.com` |
   | `youtube.com`, `m.`/`www.youtube.com`, `youtube-nocookie.com`, `youtubei.googleapis.com` | `restrict.youtube.com` |
   | `duckduckgo.com` | `safe.duckduckgo.com` |

6. Còn lại: allow, chuyển tiếp nguyên văn.

**Kết quả trả về:**
- **Chặn:** `NOERROR` với `A 0.0.0.0` / `AAAA ::`, TTL 10 s. Trình duyệt không kết nối được, và tray hiện **cửa sổ giải thích** ngay: cái gì bị chặn, vì sao, ai đặt luật, nút "Con nghĩ trang này bị chặn nhầm" (NT4, không giả lỗi mạng im lặng).
- **SafeSearch:** CNAME (TTL 60) + bản ghi A/AAAA của đích (hỏi upstream).
- **Lỗi:** `decide` lỗi, upstream lỗi hoặc timeout → `SERVFAIL`, client không phải chờ.

**Sự kiện:**
- `domain_query` với **tên miền cấp hai** (`registered_domain`, hiểu hậu tố 2 cấp `com.vn`, `edu.vn`, `co.uk`…), tối đa 1 lần/10 phút/miền.
- `blocked_domain`, tối đa 1 lần/60 s/miền. Hiện ghi tên đầy đủ đã làm sạch; đổi sang tên miền cấp hai là việc **đang hoàn thiện** (G6).

**Chặn DoH 3 lớp:**
- DNS chặn các điểm cuối DoH.
- Policy registry của trình duyệt (`install_agent.ps1`): Chrome/Edge `DnsOverHttpsMode=off`, Firefox `DNSOverHTTPS Enabled=0, Locked=1`.
- Tray thông báo lý do khi một điểm cuối DoH bị chặn.

## 13. Mã lỗi

| Mã | Khi nào (ví dụ) |
|---|---|
| `400` | `POST /enroll`: mã sai, đã dùng, hoặc hết 10 phút |
| `401` | Chưa đăng nhập, phiên hết 12 h; sai email/mật khẩu; Bearer thiếu, sai hoặc hết 15 phút; thiết bị đã gỡ; refresh token sai; IPC sai `X-OGK-Token` |
| `403` | Thiếu hoặc sai CSRF; vai trò không đủ (child-view gọi route phụ huynh, không phải admin); child-view xem trẻ khác; `/token/refresh` của thiết bị đã gỡ (agent dừng) |
| `404` | Tài nguyên không thuộc người gọi: chống IDOR, kiểm `parent_id` ngay trong câu truy vấn, trả 404 thay vì 403 để không lộ sự tồn tại |
| `409` | Email đã đăng ký; đua phiên bản chính sách; yêu cầu đã được duyệt/từ chối |
| `422` | Dữ liệu sai lược đồ: `subject` dạng URL, `type` lạ, `ts` không múi giờ, lịch không phải 7×48 ký tự 0/1, `add_time` ngoài 1..240, `unblock` với subject không phải miền/.exe, mật khẩu < 10 ký tự |
| `423` | Tài khoản tạm khóa 15 phút sau 5 lần đăng nhập sai |
| `429` | Vượt giới hạn tần suất theo IP (đăng nhập/đăng ký/child-login: 20 lần/60 s; `/enroll`: 10 lần/60 s); hàng đợi yêu cầu IPC đầy (20) |
| WS `1008` | WebSocket bị từ chối do token sai, hết hạn hoặc thiết bị đã gỡ |
