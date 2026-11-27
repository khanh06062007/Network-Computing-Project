# Checklist nghiệm thu: đối chiếu từng tiêu chí của đề với code và test

Ký hiệu:
- ✅ có test tự động (`.venv\Scripts\python -m pytest -q`)
- 🟡 chỉ kiểm thủ công (bước demo)
- ⏳ đang làm (WP-F: TLS/ghim chứng chỉ, AES-GCM, DPAPI; WP-H: đóng gói `OGK.exe`)
- ❌ không làm

Tên test có dạng `tệp::hàm`, nằm trong `tests/`. Chạy riêng một test: `-k tên_hàm`.

## 0. Chuẩn bị demo (một máy Windows, 3 cửa sổ PowerShell)

```powershell
# (1) Server — HTTP trong lab nên tắt cờ Secure của cookie
$env:OGK_COOKIE_SECURE="false"
.venv\Scripts\python -m uvicorn --factory ogk.server.main:make_app --host 0.0.0.0 --port 8000

# (2) Dữ liệu demo: phụ huynh phuhuynh@example.com / matkhau-demo-123, trẻ "Bé An", quota 3 phút, lịch mở cả ngày
.venv\Scripts\python scripts\demo_setup.py --quota 3

# (3) Agent console, dữ liệu riêng (không đụng %ProgramData%), DNS proxy ở cổng thử 5353
$env:OGK_AGENT_DATA="$PWD\demo-agent"
.venv\Scripts\python -m ogk.agent enroll --server http://localhost:8000 --code <MÃ_IN_RA> --pubkey certs\policy_signing.pub.pem
.venv\Scripts\python -m ogk.agent run --no-lock --dns-port 5353
```

- Dashboard: <http://localhost:8000/web/login>. Trang của trẻ: <http://localhost:8000/web/child-login>. Phụ huynh đặt mật khẩu xem cho trẻ ở trang chi tiết trẻ trước.
- `--no-lock` in `>>> KHÓA MÁY` thay vì khóa thật.
- Muốn đổi DNS hệ thống thật (kiểm bằng trình duyệt) thì chạy PowerShell Admin với `run --no-lock --dns`.

Xem sự kiện đã lên server:

```powershell
.venv\Scripts\python -c "import sqlite3; [print(r) for r in sqlite3.connect('ogk.db').execute('select ts,type,subject,duration_sec from events order by id desc limit 15')]"
```

## F1. Quản lý thời gian sử dụng

| Tiêu chí nghiệm thu | Hiện thực | Test tự động | Demo thủ công | |
|---|---|---|---|---|
| Quota ngày thường/cuối tuần; **đặt quota 3 phút → khóa đúng hạn** | `ogk/agent/limiter.py` (`Limiter.step`), `ogk/common/policy.py` (`weekday/weekend_quota_min`) | `agent/test_limiter.py::test_quota_3_minutes_locks_on_time`, `::test_weekend_quota`, `agent/test_runner.py::test_quota_3min_end_to_end` | Bước 0. Sau khoảng 3 phút + 60 s ân hạn, console in `[locked] … lý do: quota` và `>>> KHÓA MÁY` | ✅ |
| Lịch tuần 7×48 (30 phút); **ngoài khung giờ → khóa trong 5 s** | `limiter.py::_remaining`, `is_allowed_slot`; `runner.py` khóa lại mỗi `RELOCK_EVERY_SEC = 3` s nếu trẻ mở khóa | `test_limiter.py::test_outside_schedule_locks_immediately`, `::test_policy_blocking_current_slot_locks_without_grace`, `test_runner.py::test_lock_called_when_locked_and_session_unlocked`; `common/test_policy.py::test_schedule_validation` | Dashboard → Chính sách → bỏ chọn ô giờ hiện tại trên lưới → Lưu. Trong ≤ 60 s (heartbeat) console khóa ngay, không có ân hạn | ✅ |
| Đếm giờ thực: không tính khi máy khóa hoặc không thao tác > 5 phút; **sai số ≤ ±30 s/giờ** | `runner.py::tick` (`IDLE_LIMIT_SEC = 300`, `winsys.session_locked`, idle từ tray qua IPC); tick > 5 s (ngủ máy) bị bỏ; đếm bằng `time.monotonic()` | `test_runner.py::test_tick_counts_only_when_active`, `::test_sleep_not_counted`, `::test_ipc_idle_overrides_local_idle_within_15s`, `test_limiter.py::test_not_counting_does_not_use_quota` | Đặt quota 90, dùng máy 60 phút kèm đồng hồ bấm tay, rồi so với `python -m ogk.agent status`. Để yên > 5 phút: số phút đứng yên. Sai số chỉ đo được thủ công | ✅ logic / 🟡 sai số |
| **Cảnh báo 10, 5, 1 phút; ân hạn 60 s** (demo D1) | `limiter.py` (`WARN_SEC`, `GRACE_SEC`); `runner.py` đẩy notice `warning`/`grace`; tray: toast + cửa sổ "Còn 60 giây để lưu bài" (`ogk/tray/windows.py`) | `test_limiter.py::test_warnings_10_5_1`, `::test_schedule_end_gives_grace`, `::test_add_time_unlocks_and_rewarns`, `test_runner.py::test_notices_warning_grace_locked_and_request_retry_on_sync_error`, `tray/test_tray_logic.py::test_classify_notice` | `demo_setup.py --quota 11`: quan sát toast ở phút 10, 5, 1, sau đó cửa sổ 60 s, rồi khóa | ✅ |
| Chống chỉnh đồng hồ; **lùi 3 giờ: quota không tăng, sự kiện được ghi** | `ogk/agent/clock.py` (`TrustedClock`: monotonic, `last_trusted`, `sync(server_time)`); sự kiện `clock_tamper` | `agent/test_clock.py::test_wall_back_3h_detected_once`, `::test_reboot_after_clock_rollback`, `::test_forward_jump_while_off_detected_at_first_sync`, `::test_server_sync_reanchors`; `server/test_events.py::test_clock_tamper_type_accepted` | PowerShell Admin: `Set-Date (Get-Date).AddHours(-3)`. Console vẫn đếm tiếp, không về đầu ngày. Lệnh truy vấn ở bước 0 thấy `clock_tamper  system_clock  10800`. Trả giờ lại: `w32tm /resync` | ✅ |
| NÊN CÓ: ngân sách theo nhóm; **hai bộ đếm độc lập** | `ogk/agent/budgets.py` (kv `cat:{ngày}:{nhóm}`), `decide_app`/`decide_domain` với `exhausted` | `agent/test_budgets.py::test_step_accumulates_only_when_counting_and_positive`, `::test_exhausted_respects_limit_action_and_budget`, `agent/test_integration.py::test_integration_c_category_budget_exhausted_blocks_games_only` | Đặt `games` = limit 1 phút và thêm luật app `game.exe` nhóm games. Chạy app quá 1 phút → bị chặn "hết thời gian của nhóm games", quota chung vẫn còn | ✅ |
| CÓ THÌ TỐT: thưởng giờ theo nhiệm vụ | không làm (chỉ có duyệt "xin thêm giờ") | — | — | ❌ |

## F2. Lọc và kiểm soát ứng dụng/website

| Tiêu chí nghiệm thu | Hiện thực | Test tự động | Demo thủ công | |
|---|---|---|---|---|
| Danh sách cho phép/chặn theo tên + SHA-256; **đổi tên notepad.exe → game.exe vẫn bị nhận ra** | `ogk/agent/appcontrol.py` (`decide_app`: vị trí được bảo vệ → luật sha256 → luật tên → danh mục; `HashCache`) | `agent/test_appcontrol.py::test_decide_app_sha256_beats_name_rule`, `::test_b5_renamed_copy_outside_protected_still_blocked_and_multi_agent_dir`, `agent/test_integration.py::test_integration_b_renamed_exe_blocked_by_hash` | `Copy-Item C:\Windows\System32\notepad.exe $env:TEMP\game.exe`, lấy hash bằng `Get-FileHash C:\Windows\System32\notepad.exe`. Dashboard → Chính sách → luật app `notepad.exe` + sha256 + block. Chạy `$env:TEMP\game.exe` → bị kill trong ≤ 2 s | ✅ |
| **Khi chặn: kết thúc tiến trình + cửa sổ giải thích** | `AppController.scan` → `kill` + `blocked_app` + `Agent.notify_app_block`; tray `show_block` (cái gì, vì sao, ai đặt luật, nút yêu cầu) | `test_appcontrol.py::test_controller_blocks_new_process_and_emits_events`, `::test_b2_blocked_process_not_reemitted_and_retried_every_10s`, `tray/test_tray_logic.py::test_format_block_details_app_and_no_request`, `::test_tray_controller_block_dedup_and_cooldown` | Như dòng trên: thấy cửa sổ "Đã chặn game.exe", có lý do và "Bố/mẹ" | ✅ logic / 🟡 cửa sổ |
| DNS proxy 127.0.0.1:53, chặn miền + mọi miền con; **≥ 95 % trên 50 miền, 0 dương tính giả / 20 miền giáo dục** | `ogk/agent/dnsproxy.py` (UDP+TCP, A `0.0.0.0` / AAAA `::`), `dnsfilter.py::decide_domain` (khớp hậu tố theo nhãn); `data/test_domains/{block_expected,education}.txt` | `agent/test_dnsproxy.py::test_proxy_block_a_and_aaaa`, `::test_proxy_allow_forwards_and_tcp_fallback`, `::test_proxy_ipv6_udp_and_tcp`, `agent/test_dnsfilter.py::test_decide_domain_parent_rules_most_specific_wins`, `::test_decide_domain_doh_and_categories_and_budget`, `agent/test_integration.py::test_integration_a_social_domain_blocked_event_and_notice` | `.venv\Scripts\python scripts\eval_dns.py` in tỷ lệ chặn và dương tính giả (mã thoát 0 khi đạt). Với agent ở bước 0: `nslookup -port=5353 m.facebook.com 127.0.0.1` → `0.0.0.0`; `nslookup -port=5353 hcmus.edu.vn 127.0.0.1` → IP thật | ✅ proxy / 🟡 số liệu 95 % (script, không nằm trong pytest) |
| 6 nhóm + chính sách mặc định 6–11 tuổi; **bảng phân loại ≥ 200 mục** | `CATEGORIES`, `default_policy_body()` (`ogk/common/policy.py`); `data/categories.csv` = 242 mục (education 57, entertainment 45, games 40, inappropriate 50 miền giả `*.ogk-test.example`, social 35, uncategorized 15) | `common/test_policy.py::test_default_policy_values`, `agent/test_dnsfilter.py::test_category_db_lookup_and_specificity` | Nộp kèm `data/categories.csv`. Không có test đếm ≥ 200 | ✅ mặc định / 🟡 số mục |
| SafeSearch bằng DNS; **kiểm bằng nslookup và trình duyệt** | `dnsfilter.py` (`_SAFESEARCH_EXACT`, `_GOOGLE_SEARCH_RE`), `dnsproxy.py` trả CNAME + A của đích | `test_dnsproxy.py::test_proxy_safesearch_cname_and_upstream_a`, `test_dnsfilter.py::test_decide_domain_safesearch_variants_and_disabled`, `::test_safesearch_excludes_non_search_google_tlds`, `::test_safesearch_includes_youtube_nocookie_and_googleapis` | `nslookup -port=5353 www.google.com 127.0.0.1` → `canonical name = forcesafesearch.google.com`; tương tự `www.bing.com` → `strict.bing.com`. Trình duyệt: chạy `run --no-lock --dns` (Admin), mở google.com → không tắt được SafeSearch | ✅ / 🟡 trình duyệt |

## F3. Ghi nhận và báo cáo (bắt buộc)

| Tiêu chí | Hiện thực | Test tự động | Demo thủ công | |
|---|---|---|---|---|
| Lược đồ sự kiện 7 trường, `type` thuộc tập của đề, `subject` không phải URL. Thêm `event_id` và `clock_tamper`, giải thích ở `PRIVACY.md` §4 | `ogk/server/models.py::Event`, `routes_events.py::EventIn`, `EVENT_TYPES`, `safe_subject` | `server/test_events.py::test_full_url_rejected`, `::test_unknown_type_rejected`, `::test_batch_idempotent`, `::test_device_id_taken_from_token`, `common/test_policy.py::test_safe_subject`, `::test_store_sanitizes_subject` | Lệnh truy vấn ở bước 0: subject chỉ có `notepad.exe`, `facebook.com`… | ✅ |
| Dashboard: biểu đồ ngày/tuần, top 10 app, top 10 miền, số lần chặn, danh sách yêu cầu | `routes_reports.py::_build_report`, `ogk/server/web/router.py` + `templates/report.html` (SVG), `requests.html` | `server/test_reports.py::test_reports_for_parent_and_device`, `server/test_web.py::test_web_report_svg_audit_pagination_and_delete_data`, `::test_web_requests_approve_and_deny_via_htmx` | `/web/children/{id}/report?days=1/7/30` và `/requests`. **Lưu ý:** biểu đồ là cột theo ngày trên 7 hoặc 30 ngày + tổng, chưa có cột gộp theo từng tuần | ✅ (thiếu biểu đồ gộp tuần) |
| Màn hình "Hôm nay em đã dùng gì" cho trẻ | Web `templates/child_view.html` (`/web/child/{id}`, emoji + thanh tiến độ); tray menu `format_today_summary` | `server/test_web.py::test_web_child_view_and_access_control`, `tray/test_tray_logic.py::test_format_today_summary` | Chuột phải icon khay → "Hôm nay em đã dùng gì"; hoặc đăng nhập `/web/child-login` | ✅ |
| Lưu 90 ngày + tự động xóa; nút "Xóa toàn bộ dữ liệu của con tôi" xóa ở server và agent | `ogk/server/retention.py` (khi khởi động + mỗi 24 h), `routes_reports.py::delete_child_data` + lệnh `wipe`, `store.wipe()`. Giữ quota hôm nay là **(đang hoàn thiện, G11)** | `server/test_retention.py::test_purge_deletes_older_than_90_days`, `::test_startup_purges_and_lifespan_stops_cleanly`, `::test_retention_loop_survives_exception`, `server/test_reports.py::test_delete_child_data_and_wipe_command`, `agent/test_runner.py::test_dedup_commands_and_wipe_resets_limiter`, `agent/test_store.py::test_wipe` | Trang chi tiết trẻ → nút đỏ → xác nhận. Trong ≤ 5 s, `python -m ogk.agent status` báo "Sự kiện chờ gửi: 0"; báo cáo trống | ✅ |
| `PRIVACY.md` dạng bảng trường ↔ mục đích ↔ thời hạn ↔ ai xem | [`PRIVACY.md`](../PRIVACY.md) | — | Đọc tài liệu | 🟡 |

## F4. Agent, dashboard và cấu hình từ xa (bắt buộc)

| Tiêu chí | Hiện thực | Test tự động | Demo thủ công | |
|---|---|---|---|---|
| Mô hình 1 phụ huynh : n trẻ : m thiết bị | `models.py` (`Parent.children`, `Child.devices`) | `server/test_models.py::test_one_parent_many_children_many_devices`, `server/test_children.py::test_child_detail_lists_devices` | Tạo 2 trẻ; ghép 2 máy (hoặc 2 thư mục `OGK_AGENT_DATA`) vào một trẻ | ✅ |
| Đổi chính sách có hiệu lực ≤ 60 s; lệnh khẩn ≤ 5 s | Heartbeat 60 s (`runner.SYNC_EVERY_SEC`, `sync.py`); WebSocket (`routes_ws.py` quét 1 s, `wsclient.py`) | `agent/test_sync.py::test_policy_update_pulled`, `agent/test_integration.py::test_integration_d_websocket_delivers_command_under_5s`, `server/test_ws.py::test_ws_delivers_queued_and_live_commands`, `::test_atomic_command_claim_prevents_double_delivery` | Trang chi tiết trẻ → "Khóa" → console in `>>> KHÓA MÁY` trong ≤ 5 s; "+15 phút" → còn lại tăng 15'. Đổi quota → console đổi trong ≤ 60 s | ✅ |
| Chính sách có số phiên bản + chữ ký; agent từ chối bản bị sửa | Ed25519 (`ogk/common/policy.py::sign_policy/verify_policy`), `routes_policy.py::publish_policy`, `ogk/agent/policy_cache.py` (chữ ký, `child_id`, chống hạ cấp) | `common/test_policy.py::test_tampered_policy_rejected`, `::test_garbage_signature_rejected`, `agent/test_policy_cache.py::test_rejects_bad_signature`, `::test_rejects_downgrade`, `::test_rejects_other_child`, `::test_tampered_store_ignored`, `server/test_policy_routes.py::test_version_race_returns_409` | (Admin) sửa `policy_json` trong `demo-agent\agent.db` → khởi động lại agent → bản sửa bị bỏ, áp mặc định tới lần tải lại | ✅ |
| Nhật ký kiểm toán: ai, lúc nào, IP, cũ/mới; trẻ xem được | `ogk/server/audit.py::record` (gọi ở mọi route ghi), `routes_children.py::child_audit`, `routes_reports.py::device_audit` (bỏ IP cho trẻ); tray "Nhật ký thay đổi luật" | `server/test_policy_routes.py::test_put_bumps_version_and_audits`, `server/test_heartbeat.py::test_command_is_audited`, `server/test_enroll.py::test_enroll_is_audited`, `server/test_roles.py::test_child_view_audit_omits_ip_while_parent_keeps_ip`, `server/test_reports.py::test_device_audit_omits_ip`, `tray/test_tray_logic.py::test_format_rule_log` | `/web/children/{id}/audit` (phụ huynh có cột IP); menu khay → "Nhật ký thay đổi luật" | ✅ |

## F5. Bảo mật và quyền riêng tư

| Hạng mục | Hiện thực | Test tự động | Demo thủ công | |
|---|---|---|---|---|
| Argon2id, ≥ 10 ký tự, khóa 15 phút sau 5 lần sai, giới hạn tần suất theo IP | `security.py` (passlib argon2 ID), `routes_auth.py` (`MAX_FAILURES`, `LOCK_MINUTES`, tăng nguyên tử), `ratelimit.py` (20/60 s đăng nhập, 10/60 s enroll) | `server/test_auth.py::test_password_stored_as_argon2id`, `::test_password_too_short`, `::test_lockout_after_5_failures`, `::test_rate_limit_login`, `server/test_races.py::test_parallel_wrong_logins_still_lock`, `::test_unknown_email_still_runs_argon2` | Nhập sai mật khẩu 5 lần ở `/web/login` → thông báo khóa 15 phút (423). TOTP (điểm cộng) **không làm** | ✅ |
| Cookie HttpOnly/Secure/SameSite=Lax, 12 h, đăng xuất hủy phiên server, CSRF mọi thao tác ghi | `routes_auth.py`, `deps.py::require_csrf` | `test_auth.py::test_login_cookie_flags`, `::test_session_expires_after_12h`, `::test_logout_kills_server_session`, `::test_write_without_csrf_forbidden`, `server/test_policy_routes.py::test_put_requires_csrf` | DevTools → Application → Cookies: `ogk_session` có HttpOnly, SameSite=Lax | ✅ |
| TLS 1.2+ (CA tự ký), agent ghim chứng chỉ | — (WP-F: `scripts/gen_tls.py`, ghim CA + vân tay). Hiện chạy HTTP; tính toàn vẹn của chính sách đã có nhờ Ed25519 | — | — | ⏳ |
| Token truy cập 15 phút + refresh, gắn `device_id`, thu hồi khi gỡ | `deps.py::issue_access_token/current_device`, `routes_devices.py::refresh_token/revoke_device` | `server/test_enroll.py::test_access_token_expires_15_min`, `::test_refresh_rotates`, `::test_revoke_blocks_immediately`, `server/test_races.py::test_parallel_refresh_same_token_one_wins`, `agent/test_sync.py::test_auto_refresh_on_401`, `::test_revoked_raises` | Dashboard → "Gỡ thiết bị" → console agent báo "Thiết bị đã bị phụ huynh gỡ" và dừng | ✅ |
| Mã hóa trường nhạy cảm AES-GCM (khóa từ env/DPAPI); băm bí mật thiết bị | Băm: `fingerprint_hash`, `refresh_hash`, `token_hash` (SHA-256). AES-GCM cho `Child.name`, `note`/`response` và DPAPI cho token agent thuộc WP-F. Khóa JWT/ký lấy từ env/tệp, không hardcode | `server/test_enroll.py::test_secrets_not_stored_plain`, `server/test_app.py::test_short_jwt_secret_rejected` | — | ✅ băm / ⏳ AES-GCM, DPAPI |
| Ba vai trò parent / child-view / admin; kiểm sở hữu ở tầng truy vấn (IDOR) | `deps.py` (`current_parent`, `current_admin`, `allow_child_or_parent`, `get_owned_child/device` lọc `parent_id` trong SQL), `routes_admin.py` | `server/test_roles.py::test_child_access_and_child_view_permissions`, `::test_admin_create_stats_and_isolation`, `server/test_children.py::test_idor_other_parent_gets_404`, `server/test_enroll.py::test_revoke_idor`, `::test_enroll_code_idor`, `server/test_heartbeat.py::test_command_idor`, `server/test_policy_routes.py::test_put_idor_404`, `server/test_web.py::test_web_idor_prevention` | Đăng nhập phụ huynh B, mở `/web/children/<id của A>` → 404 | ✅ |
| Tài khoản trẻ không phải Admin; thư mục agent ACL chỉ SYSTEM + Administrators ghi | `scripts/install_agent.ps1` (`icacls … /inheritance:r`, `tray` chỉ cho Users RX); README "Standard User" | — | `icacls $env:ProgramData\OGK` chỉ thấy `NT AUTHORITY\SYSTEM:(F)`, `BUILTIN\Administrators:(F)`. Đăng nhập tài khoản trẻ, thử xóa `agent.db` → Access denied | 🟡 |
| Không có chế độ ẩn; không hiện được icon → agent tự dừng; tài liệu nêu phạm vi hợp pháp | Watchdog tray (`runner.py::_update_watchdog`): 3 lần không thấy tray thì **tạm dừng áp luật** (service vẫn sống để khởi chạy lại tray, không đếm/khóa/chặn). Phạm vi hợp pháp: `README.md`, `PRIVACY.md` §6 | `agent/test_runner.py::test_tray_watchdog_pauses_after_3_failures_and_resumes`, `agent/test_integration.py::test_integration_f_missing_tray_heartbeat_pauses_enforcement` | Tắt `pythonw.exe` của tray trong Task Manager → trong 60 s tray hiện lại | ✅ |

## Nguyên tắc NT1–NT6

| Nguyên tắc | Hiện thực | Test tự động | Demo thủ công | |
|---|---|---|---|---|
| NT1: icon khay luôn hiện; thông báo khi khởi động | `ogk/tray/__main__.py` (pystray, `ic.notify(STARTUP_NOTICE_TEXT)`), service khởi chạy tray trong phiên người dùng (`winsys.launch_in_user_session`), SCM Recovery (`sc failure … restart`) | `tray/test_tray_logic.py::test_startup_notice_text`, `::test_format_tooltip`, `agent/test_runner.py::test_winsys_launch_in_user_session_mocked` | Chạy agent → toast "OGK đang hỗ trợ con dùng máy..."; di chuột lên icon → "OGK — Còn N phút" | ✅ |
| NT2: chỉ siêu dữ liệu | `safe_subject`, regex `subject` ở server, `registered_domain` cho `domain_query`. `blocked_domain` dùng tên miền cấp hai **(đang hoàn thiện, G6)** | `server/test_events.py::test_full_url_rejected`, `agent/test_dnsfilter.py::test_registered_domain`, `agent/test_runner.py::test_dns_callbacks_throttle_and_notices` | Lệnh truy vấn ở bước 0: không có URL, tiêu đề cửa sổ hay phím gõ | ✅ |
| NT3: "Xin thêm giờ", "Con nghĩ trang này bị chặn nhầm"; mọi yêu cầu được ghi và có phản hồi | IPC `POST /requests` → `routes_requests.py` → duyệt tạo `add_time` hoặc chính sách mới → notice `request_answered` | `agent/test_integration.py::test_integration_e_child_request_via_ipc_approved_by_parent`, `server/test_requests.py::test_decide_more_time_approve_and_deny`, `::test_decide_unblock_updates_policy`, `agent/test_ipc.py::test_ipc_server_requests_full_returns_429` | Menu khay → "Xin thêm giờ" → `/web/children/{id}/requests` → Duyệt 15' → khay báo "đã được đồng ý", còn lại +15' | ✅ |
| NT4: chặn luôn kèm lý do + ai đặt luật | `Agent.notify_app_block`, `on_dns_query` (notice có `rule_by` = "Bố/mẹ (email)"), tray `format_block_details` | `tray/test_tray_logic.py::test_format_block_details`, `agent/test_integration.py::test_integration_a_social_domain_blocked_event_and_notice`, `::test_integration_b_renamed_exe_blocked_by_hash` | Mở `facebook.com` (agent chạy `--dns`) → cửa sổ "Đã chặn …, nhóm social, Bố/mẹ" | ✅ |
| NT5: trẻ xem cùng báo cáo và nhật ký thay đổi luật | `/device/report`, `/device/audit` (không IP), `/web/child/{id}`, tray menu | `server/test_web.py::test_web_child_view_and_access_control`, `server/test_reports.py::test_reports_for_parent_and_device`, `server/test_roles.py::test_child_view_audit_omits_ip_while_parent_keeps_ip` | So sánh `/web/child/{id}` với `/web/children/{id}/report`: cùng số liệu | ✅ |
| NT6: miễn chặn vĩnh viễn (trường học, 111, khẩn cấp); khóa máy không chặn chức năng khẩn cấp của HĐH | `ALWAYS_ALLOWED_DOMAINS` + `school_domains` (bước 1 của `decide_domain`); `PROTECTED_PROCESSES` chỉ được bảo vệ khi nằm trong System32/SysWOW64/thư mục agent; khóa bằng `LockWorkStation` của Windows (không tự vẽ màn hình phủ) nên màn hình khóa HĐH và trợ năng (narrator, osk) giữ nguyên | `agent/test_dnsfilter.py::test_decide_domain_safe_priority`, `agent/test_appcontrol.py::test_decide_app_protected_always_allowed`, `::test_b4_real_system32_protected_even_with_name_rule_but_sha256_beats_protected`, `common/test_policy.py::test_app_rule_category_and_school_domains` | Thêm luật miền block `tongdai111.vn` → `nslookup -port=5353 tongdai111.vn 127.0.0.1` vẫn ra IP thật (miền an toàn xét trước luật phụ huynh). Khi bị khóa, màn hình khóa Windows vẫn mở được trợ năng | ✅ |

## Ngoài checklist

- Tích hợp đầu-cuối (server thật + DNS proxy + WebSocket + IPC): `agent/test_integration.py` (a)–(f).
- Đóng gói `OGK.exe` (PyInstaller) và script demo một lệnh thuộc WP-H ⏳.
