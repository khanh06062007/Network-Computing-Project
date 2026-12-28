# Hướng dẫn sử dụng OGK

OGK giúp phụ huynh quản lý việc dùng máy tính của trẻ theo cách minh bạch: trẻ luôn biết mình đang được hỗ trợ, biết vì sao bị chặn và có thể xin thêm giờ.

Ảnh trong tài liệu này chụp từ bản chạy thật (`OGK.exe demo`, ngày 28–29/11/2026). Riêng hai ảnh "60 giây để lưu bài" và "Đã chặn game.exe" dùng đúng cửa sổ thật của tray nhưng với nội dung mẫu, vì trong demo không có game nào bị chặn.

## Mục lục

1. [OGK gồm những gì](#1-ogk-gồm-những-gì)
2. [Thử nhanh trong 1 phút](#2-thử-nhanh-trong-1-phút)
3. [Dành cho phụ huynh: dashboard web](#3-dành-cho-phụ-huynh-dashboard-web)
4. [Dành cho trẻ: biểu tượng khay và trang "Hôm nay em đã dùng gì"](#4-dành-cho-trẻ)
5. [Lọc trang web (DNS)](#5-lọc-trang-web-dns)
6. [Kịch bản demo cho buổi vấn đáp](#6-kịch-bản-demo-cho-buổi-vấn-đáp)
7. [Triển khai thật: server có TLS + agent dạng service](#7-triển-khai-thật)
8. [Xử lý sự cố](#8-xử-lý-sự-cố)

---

## 1. OGK gồm những gì

```text
  MÁY CỦA TRẺ (Windows)                          MÁY CHỦ
 ┌──────────────────────────────┐   HTTPS     ┌───────────────────────┐
 │ Agent (service, quyền SYSTEM)│◄──────────► │ Server (FastAPI)      │
 │  • đếm giờ, quota, lịch      │  heartbeat  │  • tài khoản phụ huynh│
 │  • chặn ứng dụng (SHA-256)   │  WebSocket  │  • chính sách có ký   │
 │  • lọc DNS 127.0.0.1:53      │             │  • báo cáo, nhật ký   │
 ├──────────────────────────────┤             └──────────▲────────────┘
 │ Tray (quyền của trẻ)         │                        │ trình duyệt
 │  • thời gian còn lại         │             ┌──────────┴────────────┐
 │  • giải thích khi chặn       │             │ Dashboard phụ huynh   │
 │  • nút "Xin thêm giờ"        │             │ (máy tính/điện thoại) │
 └──────────────────────────────┘             └───────────────────────┘
```

| Ai dùng | Dùng cái gì | Để làm gì |
|---|---|---|
| Phụ huynh | Dashboard web | Đặt giờ, lịch, luật chặn; duyệt yêu cầu; xem báo cáo; khóa/mở máy từ xa |
| Trẻ | Biểu tượng khay + trang "Góc của trẻ" | Xem thời gian còn lại, lý do bị chặn, xin thêm giờ, xem báo cáo và nhật ký luật |
| Người cài đặt | `OGK.exe` / mã nguồn | Chạy server, ghép đôi máy của trẻ, cài service |

## 2. Thử nhanh trong 1 phút

Có hai cách, chọn cách ứng với thứ bạn đang có:

| Bạn có | Làm gì |
|---|---|
| Mã nguồn tải từ GitHub (chưa có `OGK.exe`) | Cài Python 3.11, rồi **nhấp đúp `CHAY-DEMO.bat`** ở thư mục gốc. Lần đầu script tự cài thư viện (1–3 phút). Các bước có hình: [README](../README.md#chạy-thử-trong-3-bước). |
| Thư mục đóng gói `dist\OGK\` | **Nhấp đúp `OGK.exe`** (hoặc chạy `OGK.exe demo` trong PowerShell). Máy không cần Python. |

Hai cách chạy cùng một chế độ demo, **an toàn cho máy thật**: không khóa màn hình, không tắt ứng dụng, không đổi DNS của máy. Các lệnh `OGK.exe ...` trong tài liệu này, khi chạy từ mã nguồn thì thay bằng `.venv\Scripts\python -m ogk ...` (ví dụ `OGK.exe demo --reset` → `CHAY-DEMO.bat --reset`).

Demo tự làm mọi thứ và in ra:

```text
================ OGK — CHẾ ĐỘ DEMO ================
TLS: tắt (chế độ demo, HTTP cục bộ). Cách bật TLS: xem packaging\README-TEST.md.
Dữ liệu demo: C:\Users\<bạn>\AppData\Local\OGK-Demo
Dashboard phụ huynh: http://127.0.0.1:8770/web/login
  Đăng nhập: phuhuynh@example.com / matkhau-demo-123
Trẻ "Bé An": quota 5 phút/ngày, lịch cho phép cả ngày.
...
Dừng: Ctrl+C (tắt server, agent, proxy DNS và tray).
===================================================
Chính sách v2, trạng thái ok, còn 4 phút, đồng bộ lần cuối ...
```

Trình duyệt tự mở trang đăng nhập, và biểu tượng OGK xuất hiện ở khay hệ thống (góc phải thanh tác vụ). Muốn làm lại từ đầu: `OGK.exe demo --reset`.

---

## 3. Dành cho phụ huynh: dashboard web

### 3.1. Đăng ký và đăng nhập

Lần đầu bấm **Đăng ký phụ huynh**. Mật khẩu tối thiểu 10 ký tự.

![Trang đăng ký](img/web-dang-ky.png)

Đăng nhập bằng email và mật khẩu. Nhập sai 5 lần thì tài khoản bị khóa tạm 15 phút.

![Trang đăng nhập](img/web-dang-nhap.png)

### 3.2. Danh sách con

Sau khi đăng nhập, bạn thấy danh sách các con. Một phụ huynh có thể có nhiều con, mỗi con có thể có nhiều máy. Thêm con ở khung **Thêm hồ sơ trẻ** (tên + năm sinh → **Thêm trẻ**); hồ sơ mới tự nhận chính sách mặc định cho trẻ 6–11 tuổi. Bấm **Quản lý** để vào trang chi tiết.

![Danh sách con](img/web-danh-sach-con.png)

### 3.3. Trang chi tiết của một trẻ

Đây là trang dùng nhiều nhất. Trên màn hình rộng, **thanh bên trái** liệt kê các con (chấm xanh = có máy đang trực tuyến) và các mục quản lý; trên điện thoại thanh này ẩn đi, dùng dải thẻ phía trên. Từ trên xuống:

- **Dải thẻ:** Tổng quan · Chính sách · Yêu cầu (số cam là yêu cầu đang chờ) · Báo cáo · Nhật ký · Góc của trẻ.
- **Trung tâm điều khiển nhanh:** vòng % hạn mức hôm nay, số phút đã dùng, và các nút **Khóa hết**, **Mở hết**, **+15p tất cả** cho mọi máy của con.
- **Bốn ô tóm tắt:** số máy đang hoạt động, thời lượng hôm nay, yêu cầu chờ phản hồi, trạng thái lá chắn (Đang bảo vệ / Cần kiểm tra khi tray bị tắt / Chưa ghép máy).
- **Danh sách thiết bị:** trạng thái trực tuyến, chính sách đang áp, số phút đã dùng hôm nay; nút **Khóa**, **Mở**, **+15 phút**, **Gỡ thiết bị** cho từng máy.
- **Ghép thiết bị mới:** tạo mã 8 ký tự để ghép máy của trẻ (có nút sao chép).
- **Mật khẩu xem cho trẻ:** cho trẻ tự đăng nhập xem báo cáo của mình (chỉ đọc).
- **Vùng dữ liệu riêng tư:** nút xóa toàn bộ dữ liệu của con.

Nút mặt trăng ở góc trên bên phải bật **chế độ tối**; trình duyệt nhớ lựa chọn này.

![Trang chi tiết trẻ](img/web-chi-tiet-tre.png)

**Khóa / Mở / +15 phút** có hiệu lực trên máy của trẻ trong vòng vài giây (qua WebSocket). Nếu tray trên máy của trẻ bị tắt, trang này hiện một cảnh báo đỏ "Tray bị tắt — đang tạm dừng áp luật".

### 3.4. Ghép máy của trẻ

Bấm **Tạo mã ghép 8 ký tự**. Mã chỉ dùng được **một lần** và hết hạn sau **10 phút**.

![Mã ghép](img/web-ma-ghep.png)

Trên máy của trẻ, nhập mã đó vào lệnh ghép đôi (xem [mục 7](#7-triển-khai-thật)). Bước ghép đôi chính là lúc ghi nhận sự đồng ý của cha mẹ.

### 3.5. Sửa chính sách

Bấm **Sửa chính sách**. Mỗi lần lưu tạo ra một phiên bản mới có chữ ký số; máy của trẻ nhận trong vòng 60 giây.

![Trang chính sách](img/web-chinh-sach.png)

| Phần | Ý nghĩa |
|---|---|
| Hạn mức thời gian | Số phút/ngày cho ngày thường và cuối tuần; số ngày tối đa máy được chạy khi mất mạng (quá hạn thì áp chính sách mặc định nghiêm) |
| SafeSearch | Ép Google, Bing, YouTube, DuckDuckGo vào chế độ an toàn |
| Lịch 7×48 | Mỗi ô là 30 phút. Ô xanh = được dùng, ô xám = khóa. Bấm hoặc kéo để đổi; trên điện thoại kéo bằng ngón tay. Nút nhanh: Mặc định (07–21h), Giờ học, Cả ngày, Khóa hết |
| Nhóm nội dung | 6 nhóm (giáo dục, giải trí, mạng xã hội, trò chơi, không phù hợp, chưa phân loại) với Cho phép / Giới hạn / Chặn, và ngân sách phút cho nhóm "Giới hạn" |
| Luật ứng dụng riêng | Tên tiến trình (vd `game.exe`), có thể kèm mã SHA-256 để nhận ra cả khi trẻ đổi tên file |
| Luật tên miền riêng | Chặn hoặc cho phép một tên miền và mọi tên miền con của nó |
| Tên miền trường học | Luôn được phép, không bao giờ bị chặn |

Lấy SHA-256 của một ứng dụng: `Get-FileHash C:\đường\dẫn\game.exe` trong PowerShell.

### 3.6. Duyệt yêu cầu của trẻ

Khi trẻ bấm "Xin thêm giờ" hoặc "Con nghĩ trang này bị chặn nhầm", yêu cầu hiện ở đây kèm lời nhắn của trẻ. Có thể ghi lời phản hồi, chọn số phút, rồi **Duyệt** hoặc **Từ chối**.

![Yêu cầu của trẻ](img/web-yeu-cau.png)

- Duyệt "xin thêm giờ" → máy của trẻ được cộng thêm số phút đã chọn ngay lập tức.
- Duyệt "xin mở chặn" → luật được thêm vào chính sách và máy nhận trong vòng 60 giây.
- Dù duyệt hay từ chối, trẻ đều nhận được thông báo trên tray.

### 3.7. Báo cáo

Chọn khoảng **Hôm nay / 7 ngày / 30 ngày**. Báo cáo gồm tổng thời gian, số lần bị chặn, số yêu cầu chờ, biểu đồ theo ngày và theo tuần, top 10 ứng dụng, top 10 tên miền.

![Báo cáo](img/web-bao-cao.png)

Báo cáo chỉ dùng tên ứng dụng và tên miền cấp hai (vd `facebook.com`), không lưu địa chỉ trang đầy đủ, tiêu đề cửa sổ, phím gõ hay ảnh màn hình.

### 3.8. Nhật ký thay đổi

Ghi lại mọi thay đổi: ai làm, lúc nào, từ IP nào, giá trị cũ và mới. Trẻ cũng xem được nhật ký này (không có địa chỉ IP).

![Nhật ký kiểm toán](img/web-nhat-ky.png)

### 3.9. Xóa toàn bộ dữ liệu của con

Nút đỏ ở cuối trang chi tiết. Trình duyệt hỏi xác nhận trước khi xóa. Thao tác xóa lịch sử hoạt động, yêu cầu và thời lượng trên server, đồng thời gửi lệnh xóa bộ nhớ đệm tới mọi máy của trẻ. Ngoài ra dữ liệu cũ hơn 90 ngày được tự động xóa.

### 3.10. Dùng trên điện thoại

Dashboard tự co theo màn hình điện thoại, mở cùng địa chỉ trong trình duyệt điện thoại (máy chủ phải cùng mạng LAN hoặc có địa chỉ truy cập được).

<img src="img/web-dien-thoai.png" alt="Dashboard trên điện thoại" width="300">

---

## 4. Dành cho trẻ

### 4.1. Biểu tượng khay

<img src="img/tray-icon.png" alt="Biểu tượng OGK" width="48">

Biểu tượng này **luôn hiện** khi OGK đang chạy. Rê chuột lên để xem thời gian còn lại. Chuột phải để mở menu: **Hôm nay em đã dùng gì**, **Nhật ký thay đổi luật**, **Xin thêm giờ**. Khi OGK khởi động, trẻ nhận thông báo "OGK đang hỗ trợ con dùng máy…".

Nếu biểu tượng bị tắt, OGK tự bật lại. Bật lại 3 lần không được thì OGK tạm dừng phần lớn giới hạn (vì trẻ không còn được giải thích), chỉ giữ lệnh khóa của phụ huynh và lịch giờ, và báo cho phụ huynh.

### 4.2. Cảnh báo sắp hết giờ

Trẻ nhận thông báo khi còn **10, 5 và 1 phút**. Hết giờ thì có **60 giây ân hạn** để lưu bài, sau đó máy khóa.

![Còn 60 giây để lưu bài](img/tray-an-han.png)

### 4.3. Khi một trang web bị chặn

OGK không giả vờ lỗi mạng mà mở cửa sổ giải thích: chặn cái gì, vì sao, ai đặt luật. Trẻ có thể bấm **Xin thêm giờ** hoặc **Con nghĩ trang này bị chặn nhầm**.

![Đã chặn facebook.com](img/tray-chan-trang.png)

### 4.4. Khi một ứng dụng bị chặn

Ứng dụng bị tắt và cửa sổ giải thích tương tự hiện ra.

![Đã chặn game.exe](img/tray-chan-ung-dung.png)

### 4.5. Xin thêm giờ

Trẻ ghi lời nhắn rồi gửi. Yêu cầu tới dashboard của phụ huynh (mục 3.6), và trẻ nhận thông báo khi phụ huynh trả lời.

![Xin thêm giờ](img/tray-xin-them-gio.png)

### 4.6. Hôm nay em đã dùng gì

Cùng dữ liệu phụ huynh xem, nhưng viết bằng ngôn ngữ đơn giản, có thanh tiến độ.

![Hôm nay em đã dùng gì](img/tray-hom-nay.png)

### 4.7. Nhật ký thay đổi luật

Trẻ xem được bố mẹ đã đổi luật gì, lúc nào.

![Nhật ký thay đổi luật trên tray](img/tray-nhat-ky.png)

### 4.8. Góc của trẻ trên web

Nếu phụ huynh đã đặt **Mật khẩu xem cho trẻ** (mục 3.3), trẻ vào trang đăng nhập "Góc của trẻ", nhập mã trẻ và mật khẩu đó.

![Đăng nhập góc của trẻ](img/web-tre-dang-nhap.png)

Trang này chỉ đọc: thời gian đã dùng, 7 ngày gần đây, ứng dụng và trang web, số lần được bảo vệ, kèm liên kết tới nhật ký luật và các yêu cầu của mình.

![Hôm nay em đã dùng gì trên web](img/web-tre-hom-nay.png)

---

## 5. Lọc trang web (DNS)

Agent chạy một DNS proxy. Khi cài thật, DNS của máy được trỏ về `127.0.0.1` (cả IPv4 và IPv6). Trong demo, proxy chạy ở cổng `5399` để không đụng DNS thật. Hỏi thử bằng lệnh `OGK.exe dns <tên miền>` (mặc định cổng 5399; chạy từ mã nguồn thì `.venv\Scripts\python -m ogk dns <tên miền>`). Không dùng `nslookup -port=5399`: trên một số bản Windows 11, `nslookup` bỏ qua tùy chọn cổng và báo "No response from server". Khi cài thật (proxy ở cổng 53) thì `nslookup facebook.com` dùng bình thường. Kết quả thật từ demo:

| Lệnh | Kết quả | Vì sao |
|---|---|---|
| `OGK.exe dns facebook.com` | `0.0.0.0` | Mạng xã hội bị chặn với trẻ 6–11 tuổi |
| `OGK.exe dns m.facebook.com` | `0.0.0.0` | Chặn cả tên miền con |
| `OGK.exe dns notfacebook.com` | địa chỉ thật | Tên miền khác, không bị chặn nhầm |
| `OGK.exe dns dns.google` | `0.0.0.0` | Chặn DNS-over-HTTPS để trình duyệt không đi vòng qua bộ lọc |
| `OGK.exe dns www.google.com` | `forcesafesearch.google.com` | SafeSearch bắt buộc |
| `OGK.exe dns khanacademy.org` | địa chỉ thật | Trang giáo dục luôn qua |

Đo tỷ lệ chặn trên bộ 50 + 20 tên miền thử: `.venv\Scripts\python scripts\eval_dns.py` → chặn 50/50, chặn nhầm 0/20.

---

## 6. Kịch bản demo cho buổi vấn đáp

Chạy `OGK.exe demo --reset`, mở dashboard, rồi làm theo thứ tự (mỗi bước ghi tiêu chí của đề):

1. **NT1** — chỉ biểu tượng khay và thông báo khởi động.
2. **F1 quota** — đợi khoảng 5 phút: cảnh báo 5 và 1 phút, cửa sổ 60 giây, dòng `KHÓA MÁY (demo)` trong console.
3. **F4 lệnh khẩn** — dashboard bấm **+15 phút**: console và tray đổi trong vài giây.
4. **F1 lịch** — Sửa chính sách → bấm ô giờ hiện tại thành xám → Lưu: máy khóa trong ≤ 60 s, không có ân hạn.
5. **F2 DNS** — chạy các lệnh `nslookup` ở mục 5; tray hiện cửa sổ giải thích.
6. **F2 ứng dụng** — thêm luật `notepad.exe` kèm SHA-256 → chép notepad thành `game.exe` rồi chạy → console báo chặn (demo không tắt thật).
7. **NT3** — từ tray bấm "Xin thêm giờ" → dashboard **Yêu cầu** → Duyệt → tray báo đã được trả lời.
8. **F3 / NT5** — mở Báo cáo, Nhật ký; mở "Góc của trẻ" để thấy trẻ xem được cùng dữ liệu.
9. **F3 xóa dữ liệu** — bấm nút đỏ, xác nhận, báo cáo trống.

Đối chiếu đầy đủ từng tiêu chí với test tự động: [docs/ACCEPTANCE.md](ACCEPTANCE.md). Giao thức chi tiết: [docs/PROTOCOL.md](PROTOCOL.md). Dữ liệu và quyền riêng tư: [PRIVACY.md](../PRIVACY.md).

---

## 7. Triển khai thật

Phần này khóa màn hình thật, tắt ứng dụng thật và đổi DNS của máy — **nên làm trên máy ảo**. **Hướng dẫn test từng bước trên máy ảo, kèm danh sách 37 bước kiểm tra: [TEST-MAY-TRE.md](TEST-MAY-TRE.md).** Tài khoản Windows của trẻ phải là **Standard User**.

### 7.1. Cách nhanh: hai file nhấp đúp

Không cần Python, không cần gõ lệnh.

**Trên máy của phụ huynh**

1. Tải `OGK-PhuHuynh.exe` ở [trang phát hành](https://github.com/khanh06062007/Network-Computing-Project/releases/latest) rồi nhấp đúp. Cửa sổ trạng thái hiện ra và trình duyệt mở trang quản lý.
2. Lần đầu: đăng ký tài khoản phụ huynh, thêm hồ sơ con, đặt giờ và luật.
3. Trong cửa sổ OGK, bấm **Cho phép máy của con kết nối** (Windows hỏi quyền một lần để mở tường lửa cho mạng trong nhà).
4. Bấm **Tạo bộ cài cho máy của con** rồi chọn chỗ lưu, ví dụ USB. Thư mục nhận được gồm `CaiDat-OGK.exe`, `ghep-doi.json` và `HUONG-DAN.txt`.

**Trên máy của con**

1. Chép **cả thư mục** đó sang (hoặc tải `CaiDat-OGK.exe` ở trang phát hành rồi để `ghep-doi.json` cạnh nó), nhấp đúp `CaiDat-OGK.exe`, bấm **Yes** khi Windows hỏi quyền.
2. Trên trang quản lý, mở trang của con và bấm **Tạo mã ghép 8 ký tự** (mã sống 10 phút, dùng một lần).
3. Nhập mã vào bộ cài, bấm **Cài đặt** và chờ báo xong.

Gỡ: trên máy của con, vào **Settings → Apps → Installed apps → OGK → Uninstall**. Bộ gỡ trả lại DNS gốc trước khi xóa.

**Nên biết trước**

- **Windows có thể báo "Unknown publisher" hoặc "Windows protected your PC".** File chưa có chữ ký số vì chứng thư ký phần mềm phải mua. Hãy so SHA-256 (`Get-FileHash OGK-PhuHuynh.exe`) với mã ở [trang phát hành](https://github.com/khanh06062007/Network-Computing-Project/releases/latest); khớp thì bấm **More info → Run anyway**. Không khớp thì đừng chạy.
- **Máy phụ huynh tắt thì sao?** Máy của con vẫn áp giờ và luật đã lưu, còn báo cáo được gửi bù sau. Riêng lệnh khóa/mở từ xa và duyệt thêm giờ cần máy phụ huynh đang bật. Tích **Tự chạy khi bật máy này** để khỏi phải mở lại OGK mỗi lần bật máy.
- **Đổi mạng Wi-Fi hay router cấp IP khác thì không phải ghép lại.** Máy của con tự tìm lại máy phụ huynh trong cùng mạng và chỉ tin máy có đúng chứng chỉ đã ghép.
- `ghep-doi.json` không chứa mật khẩu hay khóa bí mật. Người khác có file này cũng không ghép được nếu thiếu mã 8 ký tự.
- Dữ liệu của phụ huynh nằm ở `%LOCALAPPDATA%\OGK-PhuHuynh`. Xóa thư mục này là mất tài khoản, báo cáo và phải ghép lại máy của con.

### 7.2. Cách thủ công: máy chủ (có TLS)

```powershell
.venv\Scripts\python scripts\gen_signing_key.py certs\policy_signing.pem
.venv\Scripts\python scripts\gen_tls.py --out certs --host localhost --host 127.0.0.1 --host 192.168.1.10
$env:OGK_JWT_SECRET = "<chuỗi ngẫu nhiên ≥ 32 ký tự>"
.venv\Scripts\python -m ogk.server --host 0.0.0.0 --port 8443 --tls-dir certs
```

- Thay `192.168.1.10` bằng IP LAN của máy chủ. Ghi lại dòng **SHA-256 chứng chỉ server** mà `gen_tls.py` in ra — máy của trẻ sẽ ghim đúng chứng chỉ này.
- Lần đầu chạy, server tạo khóa mã hóa dữ liệu và in một chuỗi base64 vào log. **Lưu chuỗi đó** làm `OGK_DATA_KEY`; mất khóa là không đọc lại được tên trẻ, ghi chú và nhật ký đã mã hóa.
- Mở `https://192.168.1.10:8443/web/register`, tạo tài khoản, hồ sơ trẻ, rồi tạo mã ghép (mục 3.4).

### 7.3. Cách thủ công: máy của trẻ

Chép dự án ra `C:\OGK` (không để trong OneDrive), tạo `.venv`, chép `certs\policy_signing.pub.pem` và `certs\ca.pem` từ máy chủ sang (không chép file `*.key` hay `policy_signing.pem`). Trong PowerShell **Run as Administrator**:

```powershell
cd C:\OGK
.venv\Scripts\python -m ogk.agent enroll --server https://192.168.1.10:8443 --code <MÃ 8 KÝ TỰ> `
    --pubkey certs\policy_signing.pub.pem --ca certs\ca.pem --pin <SHA-256 ở trên>
powershell -ExecutionPolicy Bypass -File scripts\install_agent.ps1
sc.exe query OGKAgent
```

`sc.exe query` phải báo `RUNNING`. Script cài đặt còn: khóa thư mục `%ProgramData%\OGK` chỉ cho SYSTEM và Administrators, đặt Recovery Options để service tự chạy lại khi bị tắt, tắt DNS-over-HTTPS của Chrome/Edge/Firefox.

Hoặc dùng bản đóng gói: đặt `dist\OGK` ở `C:\OGK`, chạy `OGK.exe agent enroll ...` rồi `OGK.exe service --startup auto install`.

Gỡ: `scripts\install_agent.ps1 -Uninstall` (thêm `-Purge` để xóa dữ liệu). Lệnh này khôi phục DNS gốc và gỡ policy DoH.

### 7.4. Các lệnh của `OGK.exe`

```text
OGK.exe demo [--reset] [--no-browser] [--no-tray] [--once]   thử nhanh, an toàn
OGK.exe server [--host H] [--port P] [--tls-dir D] [--no-tls] chạy server
OGK.exe agent enroll|run|status ...                           agent (agent --help)
OGK.exe tray                                                  biểu tượng khay
OGK.exe service install|start|stop|remove                     Windows Service (cần Admin)
```

Xem trạng thái agent: `OGK.exe agent status` (với demo: đặt trước `$env:OGK_AGENT_DATA = "$env:LOCALAPPDATA\OGK-Demo"`).

---

## 8. Xử lý sự cố

| Hiện tượng | Cách xử lý |
|---|---|
| Không mở được `127.0.0.1:8770` | Kiểm tra cửa sổ demo còn chạy; cổng 8770 có bị chương trình khác dùng không |
| Demo báo trùng cổng 47800 | Đang có service OGKAgent thật chạy cùng máy — dừng một trong hai |
| Agent báo "Chưa ghép đôi" | Chạy `agent enroll` với mã còn hạn (10 phút, dùng 1 lần) |
| `enroll` thoát mã 2 khi dùng `https://` | Thiếu `--ca certs\ca.pem`, hoặc `--pin` không khớp SHA-256 của chứng chỉ server |
| Cài bằng `CaiDat-OGK.exe`: báo không tìm thấy máy phụ huynh | Hai máy phải cùng mạng, `OGK-PhuHuynh.exe` đang chạy và đã bấm **Cho phép máy của con kết nối**. Wi-Fi khách (guest) thường chặn các máy thấy nhau |
| `OGK-PhuHuynh.exe` báo "Chưa chạy được" (mã hỗ trợ 8770 hoặc 8443) | Bản demo hoặc server chạy bằng lệnh đang mở. Tắt nó rồi bấm **Thử lại** |
| Vừa cài đè lên bản cũ, thấy hai biểu tượng OGK | Đăng xuất rồi đăng nhập lại tài khoản của con |
| Máy phụ huynh có thêm mạng mới (VPN, máy ảo) sau khi tạo bộ cài | Tạo lại bộ cài để có đủ địa chỉ; máy đã cài xong thì không cần |
| Agent mất kết nối sau khi chạy lại `gen_tls.py` | Chứng chỉ mới có SHA-256 mới — ghép đôi lại máy của trẻ với `--pin` mới |
| Server không khởi động, báo thiếu khóa dữ liệu | Đặt lại `OGK_DATA_KEY` bằng chuỗi base64 đã lưu (mục 7.2) |
| Dashboard hiện "Tray bị tắt — đang tạm dừng áp luật" | Trên máy của trẻ, mở lại tray: `OGK.exe tray` hoặc khởi động lại máy |
| Sau khi gỡ, máy không vào được mạng | Chạy lại `scripts\install_agent.ps1 -Uninstall`; nó khôi phục DNS gốc đã lưu |
| Log ở đâu | Service: `%ProgramData%\OGK\agent.log`. Demo: ngay trong cửa sổ console |
