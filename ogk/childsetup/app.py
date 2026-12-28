"""Cửa sổ của bộ cài/bộ gỡ trên máy của con (tkinter, cùng màu với biểu tượng khay và trang quản lý)."""
from __future__ import annotations

import contextlib
import ctypes
import queue
import sys
import threading
import tkinter as tk
from tkinter import ttk

from ogk.childsetup.installer import STEPS, EnrollError, InstallError

# Chép từ ogk/tray/windows.py: import thẳng sẽ kéo httpx + pydantic vào bộ cài
BG, SURFACE, INK, MUTED, LINE, BORDER = "#f5f7f6", "#ffffff", "#0f172a", "#475569", "#e2e8f0", "#94a3b8"
BRAND, BRAND_DARK, BRAND_SOFT, DANGER, WARN_BG, WARN_LINE = "#0f766e", "#115e59", "#d1fae5", "#b91c1c", "#fffbeb", "#fcd34d"
FONT = "Segoe UI"

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LEN = 8
WIDTH = 560  # bề ngang nội dung ở mức phóng 100%
FULL_HEIGHT = 640  # chiều cao trang dài nhất ở mức phóng 100%

_WILL_DO = (
    "Đếm giờ con dùng máy và nhắc con lưu bài trước khi hết giờ",
    "Chặn trang web và ứng dụng theo luật bố mẹ đặt",
    "Luôn hiện biểu tượng ở góc màn hình để con biết",
    "Không đọc tin nhắn, không chụp màn hình, không ghi phím gõ",
)
_BEFORE = (
    "Hãy nói cho con biết trước khi cài. Con cũng xem được luật và giờ của mình.",
    "Tài khoản Windows của con phải là loại thường (Standard). Nếu có quyền quản trị, con có thể tự gỡ phần mềm.",
)


def clean_code(text: str) -> str:
    """Viết hoa, bỏ khoảng trắng/gạch và ký tự không có trong mã ghép."""
    return "".join(c for c in text.upper() if c in ALPHABET)[:CODE_LEN]


class App:
    def __init__(self, installer, *, uninstall: bool = False, scale: float | None = None):
        with contextlib.suppress(OSError, AttributeError):
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # chữ nét, không bị kéo giãn khi phóng to màn hình
        self.installer, self.uninstall, self.ok, self.page = installer, uninstall, False, ""
        self._events: queue.Queue = queue.Queue()
        self.root = root = tk.Tk()
        root.withdraw()
        # màn hình thấp (vd. 768 điểm ở 125%): thu nhỏ một chút để nút Cài đặt không rơi ra ngoài
        self._scale = scale or min(root.winfo_fpixels("1i") / 96, (root.winfo_screenheight() - 80) / FULL_HEIGHT)
        root.tk.call("tk", "scaling", self._scale * 96 / 72)
        root.title("Gỡ OGK" if uninstall else "Cài OGK cho máy của con")
        root.configure(bg=BG)
        root.resizable(False, False)
        if getattr(sys, "frozen", False):
            with contextlib.suppress(tk.TclError):
                root.iconbitmap(default=sys.executable)
        self._style()
        self.code = tk.StringVar(root)
        self.code.trace_add("write", self._code_changed)
        self.primary: ttk.Button | None = None
        self._body: tk.Frame | None = None
        root.protocol("WM_DELETE_WINDOW", self.request_close)
        root.bind("<Return>", self._enter)
        root.bind("<Escape>", lambda e: self.request_close())
        if uninstall:
            self.show_ask()
        else:
            self.show_start()
            try:
                installer.check_bundle()
            except InstallError as exc:
                self.show_error(str(exc), retry=False)
        root.update_idletasks()
        x = max(0, (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2)
        y = max(0, (root.winfo_screenheight() - root.winfo_reqheight()) // 3)
        root.geometry(f"+{x}+{y}")  # chỉ đặt vị trí; kích thước tự theo nội dung để không cắt chữ
        root.deiconify()
        self._poll()

    def run(self) -> bool:
        """Mở cửa sổ tới khi người dùng đóng. True nếu đã cài/gỡ xong."""
        self.root.lift()
        self.root.focus_force()
        self._focus()
        self.root.mainloop()
        self.close()
        if not self.uninstall:
            self.installer.cleanup()
        return self.ok

    def close(self) -> None:
        with contextlib.suppress(tk.TclError):
            self.root.after_cancel(self._timer)
            self.root.destroy()

    def request_close(self) -> None:
        if self.page == "work":  # đóng giữa chừng sẽ để máy dở dang
            self.note.config(text="Chưa đóng được lúc này. Hãy đợi một chút cho xong.")
            return
        self.root.quit()

    def press_primary(self) -> None:
        if self.primary:
            self.primary.invoke()  # nút đang khóa thì không làm gì

    # --- các trang ---

    def show_start(self, error: str = "") -> None:
        body = self._new_page("start", "Cài OGK cho máy của con", "Giúp con dùng máy tính điều độ và an toàn")
        self._heading(body, "Phần mềm này sẽ làm gì")
        for text in _WILL_DO:
            self._bullet(body, "✓", BRAND, text)

        box = tk.Frame(body, bg=WARN_BG, highlightbackground=WARN_LINE, highlightthickness=1,
                       padx=self._px(14), pady=self._px(10))
        box.pack(fill="x", pady=(self._px(12), 0))
        self._heading(box, "Trước khi cài")
        for text in _BEFORE:
            self._bullet(box, "•", INK, text, narrower=30)

        self._heading(body, "Nhập mã ghép", top=16)
        self._label(body, "Trên trang quản lý của bố mẹ: mở hồ sơ của con, bấm “Tạo mã ghép 8 ký tự”.", MUTED).pack(anchor="w")
        self._entry = ttk.Entry(body, textvariable=self.code, font=("Consolas", 20, "bold"), justify="center",
                                style="Code.TEntry")
        self._entry.pack(fill="x", pady=(self._px(8), self._px(4)))
        self.note = self._label(body, error, DANGER)
        self.note.pack(anchor="w")

        self.primary = self._button("Cài đặt", self._install, primary=True)
        self._button("Thoát", self.request_close)
        self._code_changed(keep_note=True)
        self._focus()

    def show_work(self) -> None:
        title = "Đang gỡ OGK" if self.uninstall else "Đang cài đặt"
        body = self._new_page("work", title, "Có thể mất vài phút. Đừng tắt máy.")
        self._bar = ttk.Progressbar(body, mode="indeterminate" if self.uninstall else "determinate",
                                    maximum=100 if self.uninstall else len(STEPS))
        self._bar.pack(fill="x", pady=(0, self._px(14)))
        self._steps = []
        if self.uninstall:
            self._bar.start(15)
            self._label(body, "Đang dừng phần mềm, trả lại cài đặt mạng và xóa tệp…").pack(anchor="w")
        else:
            self._steps = [self._bullet(body, "○", BORDER, text, MUTED) for text in STEPS]
        self.note = self._label(body, "", DANGER)
        self.note.pack(anchor="w", pady=(self._px(6), 0))

    def show_done(self) -> None:
        self.ok = True
        if self.uninstall:
            body = self._new_page("done", "Đã gỡ OGK", "Máy tính trở lại như trước khi cài")
            self._label(body, "Máy này không còn đếm giờ hay chặn trang web nữa.").pack(anchor="w")
        else:
            body = self._new_page("done", "Đã cài xong", "Máy này đã kết nối với tài khoản của bố mẹ")
            for text in (
                "Khi con đăng nhập, biểu tượng OGK hiện ở góc dưới bên phải màn hình. Con bấm vào đó để xem "
                "còn bao nhiêu giờ hoặc xin thêm giờ.",
                "Bố mẹ đặt giờ và luật ở trang quản lý trên máy của mình.",
                "Muốn gỡ: mở Settings → Apps, tìm “OGK” rồi bấm Uninstall.",
            ):
                self._bullet(body, "✓", BRAND, text)
        self.primary = self._button("Đóng", self.request_close, primary=True)
        self.primary.focus_set()

    def show_error(self, message: str, retry: bool = True) -> None:
        body = self._new_page("error", "Chưa gỡ được" if self.uninstall else "Chưa cài được",
                              "Hãy làm theo hướng dẫn bên dưới", DANGER)
        self._label(body, message).pack(anchor="w")
        log = getattr(self.installer, "data", None)
        if log and retry:
            self._label(body, f"Nếu vẫn lỗi, hãy gửi tệp này cho người hỗ trợ:\n{log / 'install.log'}",
                        MUTED).pack(anchor="w", pady=(self._px(14), 0))
        if retry:
            self.primary = self._button("Thử lại", self.show_ask if self.uninstall else self.show_start, primary=True)
            self._button("Đóng", self.request_close)
        else:
            self.primary = self._button("Đóng", self.request_close, primary=True)
        self.primary.focus_set()

    def show_ask(self) -> None:
        body = self._new_page("ask", "Gỡ OGK khỏi máy này?", "Dành cho bố mẹ")
        for text in ("Máy này sẽ không còn đếm giờ và không chặn trang web, ứng dụng nữa.",
                     "Cài đặt mạng được trả lại như trước.",
                     "Dữ liệu đếm giờ lưu trên máy này bị xóa. Báo cáo trên máy của bố mẹ vẫn còn."):
            self._bullet(body, "•", BRAND, text)
        self.primary = self._button("Gỡ OGK", self._uninstall, primary=True)
        self._button("Không gỡ", self.request_close)
        self.primary.focus_set()

    # --- việc lâu chạy ở luồng nền, kết quả về qua hàng đợi ---

    def _install(self) -> None:
        code = self.code.get()
        if len(code) == CODE_LEN:
            self._work(lambda: self.installer.install(code, lambda i: self._events.put(("step", i))))

    def _uninstall(self) -> None:
        self._work(self.installer.uninstall)

    def _work(self, job) -> None:
        def run():
            try:
                job()
                self._events.put(("done", None))
            except InstallError as exc:
                self._events.put(("error", exc))
            except Exception:
                self._events.put(("error", InstallError("Có lỗi lạ. Hãy khởi động lại máy rồi thử lại.")))
        self.show_work()
        threading.Thread(target=run, daemon=True).start()

    def _poll(self) -> None:
        while not self._events.empty():
            kind, value = self._events.get()
            if kind == "step":
                self._mark_step(value)
            elif kind == "done":
                self.show_done()
            elif isinstance(value, EnrollError) and value.kind != "bundle":
                self.show_start(str(value))
            else:
                self.show_error(str(value))
        self._timer = self.root.after(100, self._poll)

    def _mark_step(self, current: int) -> None:
        self._bar["value"] = current
        for i, (mark, text) in enumerate(self._steps):
            if i < current:
                mark.config(text="✓", fg=BRAND)
                text.config(fg=INK, font=(FONT, 10))
            elif i == current:
                mark.config(text="●", fg=BRAND)
                text.config(fg=INK, font=(FONT, 10, "bold"))

    # --- bàn phím và ô mã ---

    def _enter(self, event) -> None:
        widget = self.root.focus_get()
        if isinstance(widget, ttk.Button):
            widget.invoke()
        elif self.page != "work":
            self.press_primary()

    def _focus(self) -> None:
        if self.page == "start":
            self._entry.focus_set()
            self._entry.selection_range(0, "end")
            self._entry.icursor("end")
        elif self.primary:
            self.primary.focus_set()

    def _code_changed(self, *_, keep_note: bool = False) -> None:
        if self.page != "start":
            return
        raw = self.code.get()
        code = clean_code(raw)
        if code != raw:
            cursor = len(clean_code(raw[:self._entry.index("insert")]))
            self.code.set(code)  # Tcl không gọi lại trace đang chạy
            self._entry.icursor(cursor)
        if any(ord(c) > 127 for c in raw):
            self.note.config(text="Hãy tắt bộ gõ tiếng Việt rồi gõ lại mã.")
        elif any(c in "OI01" for c in raw.upper()):
            self.note.config(text="Mã ghép không có chữ O, chữ I, số 0 và số 1. Hãy xem lại mã.")
        elif not keep_note:
            self.note.config(text="")
        self.primary.state(["!disabled" if len(code) == CODE_LEN else "disabled"])

    # --- mảnh ghép giao diện ---

    def _px(self, n: float) -> int:
        return round(n * self._scale)

    def _style(self) -> None:
        st, px = ttk.Style(self.root), self._px
        st.theme_use("clam")
        st.configure("TButton", background=SURFACE, foreground=INK, bordercolor=BORDER, lightcolor=SURFACE,
                     darkcolor=SURFACE, focuscolor=BRAND, padding=(px(18), px(8)), font=(FONT, 10, "bold"))
        st.map("TButton", background=[("active", BG)])
        st.configure("Primary.TButton", background=BRAND, foreground="#ffffff", bordercolor=BRAND, lightcolor=BRAND,
                     darkcolor=BRAND, focuscolor="#ffffff")
        st.map("Primary.TButton", background=[("disabled", LINE), ("active", BRAND_DARK)],
               foreground=[("disabled", MUTED)], bordercolor=[("disabled", LINE)],
               lightcolor=[("disabled", LINE)], darkcolor=[("disabled", LINE)])
        st.configure("Code.TEntry", fieldbackground=SURFACE, foreground=INK, bordercolor=BORDER, padding=px(6))
        st.map("Code.TEntry", bordercolor=[("focus", BRAND)], lightcolor=[("focus", BRAND)])
        st.configure("Horizontal.TProgressbar", troughcolor=LINE, background=BRAND, bordercolor=LINE,
                     lightcolor=BRAND, darkcolor=BRAND, thickness=px(10))

    def _new_page(self, name: str, title: str, sub: str, color: str = BRAND) -> tk.Frame:
        if self._body:
            self._body.destroy()
        self.page, self.primary = name, None
        self._body = page = tk.Frame(self.root, bg=BG)
        page.pack(fill="both", expand=True)
        band = tk.Frame(page, bg=color, padx=self._px(24), pady=self._px(12))
        band.pack(fill="x")
        tk.Label(band, text=title, bg=color, fg="#ffffff", font=(FONT, 15, "bold")).pack(anchor="w")
        tk.Label(band, text=sub, bg=color, fg="#fee2e2" if color == DANGER else BRAND_SOFT,
                 font=(FONT, 10)).pack(anchor="w")
        self._buttons = tk.Frame(page, bg=BG, padx=self._px(24), pady=self._px(12))
        self._buttons.pack(fill="x", side="bottom")
        body = tk.Frame(page, bg=SURFACE, padx=self._px(24), pady=self._px(14))
        body.pack(fill="both", expand=True)
        tk.Frame(body, bg=SURFACE, width=self._px(WIDTH), height=0).pack()  # giữ bề ngang như nhau ở mọi trang
        return body

    def _label(self, parent, text: str, color: str = INK, narrower: int = 0, font=(FONT, 10)) -> tk.Label:
        return tk.Label(parent, text=text, bg=parent["bg"], fg=color, font=font, justify="left", anchor="w",
                        wraplength=self._px(WIDTH - narrower), padx=0, pady=0)

    def _heading(self, parent, text: str, top: int = 0) -> None:
        self._label(parent, text, font=(FONT, 11, "bold")).pack(anchor="w", pady=(self._px(top), self._px(4)))

    def _bullet(self, parent, mark: str, color: str, text: str, text_color: str = INK, narrower: int = 0):
        row = tk.Frame(parent, bg=parent["bg"])
        row.pack(fill="x", pady=self._px(2))
        sign = tk.Label(row, text=mark, bg=row["bg"], fg=color, font=(FONT, 10, "bold"), width=2, anchor="w",
                        padx=0, pady=0)
        sign.pack(side="left", anchor="n")
        label = self._label(row, text, text_color, narrower + 28)
        label.pack(side="left", anchor="n")
        return sign, label

    def _button(self, text: str, command, primary: bool = False) -> ttk.Button:
        button = ttk.Button(self._buttons, text=text, command=command,
                            style="Primary.TButton" if primary else "TButton")
        button.pack(side="right", padx=(self._px(8), 0))
        return button
