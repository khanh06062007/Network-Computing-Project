"""Cửa sổ trạng thái và biểu tượng khay của app phụ huynh."""
import ctypes
import logging
import os
import queue
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import ImageTk

from ogk.parent import core
from ogk.tray.__main__ import build_tray_icon
from ogk.tray.windows import (ACCENT, BG, BRAND, DANGER, FONT, INK, LINE, MUTED, SURFACE, WARN, _apply_style)

log = logging.getLogger("ogk.parent")

TITLE = "OGK - Quản lý máy của con"
KIT_DIR = "Bộ cài OGK cho máy của con"
_REFRESH_MS = 15000
_WARN_BG = "#fffbeb"
_WARN_LINE = "#fcd34d"


def enable_dpi() -> None:
    """Gọi trước khi tạo Tk để chữ sắc nét khi Windows phóng to; đã đặt rồi thì Windows bỏ qua."""
    ctypes.windll.shcore.SetProcessDpiAwareness(1)


def error_text(exc: BaseException) -> str:
    """Thông điệp cho phụ huynh; chi tiết kỹ thuật nằm trong nhật ký."""
    if isinstance(exc, core.DataError):
        return str(exc)
    if isinstance(exc, core.PortBusy):
        return ("Một chương trình khác trên máy này đang chiếm chỗ mà OGK cần. "
                f"Hãy tắt chương trình đó hoặc khởi động lại máy, rồi bấm Thử lại. (Mã hỗ trợ: {exc.port})")
    if isinstance(exc, PermissionError):
        return "Windows không cho ghi vào thư mục này, hoặc tệp đang được mở. Hãy chọn nơi khác hoặc đóng tệp rồi thử lại."
    if isinstance(exc, OSError):
        return "Không ghi được tệp. Hãy kiểm tra ổ đĩa hoặc USB còn chỗ trống và chưa bị rút ra."
    return "Có lỗi ngoài dự kiến. Hãy thử lại; nếu vẫn lỗi, hãy khởi động lại máy."


class ParentApp:
    def __init__(self, root: tk.Tk, server: core.ParentServer):
        self.root, self.server = root, server
        self.icon = None  # biểu tượng khay, gắn trong run()
        self.state = "starting"
        self._open_when_ready = False
        self._told_tray = False
        self._closing = False
        self._queue: queue.Queue = queue.Queue()
        self._scale = root.winfo_fpixels("1i") / 96  # Windows phóng to 125% → 1.25
        self._build()
        self.root.after(50, self._poll)

    # --- dựng giao diện ---

    def _px(self, n: float) -> int:
        return round(n * self._scale)

    def _build(self) -> None:
        root, px = self.root, self._px
        root.title(TITLE)
        root.configure(bg=BG)
        root.resizable(False, False)
        _apply_style(root)
        root.option_add("*Label.borderWidth", 0)  # chữ thẳng mép với nút
        root.option_add("*Label.padX", 0)
        st = ttk.Style(root)
        st.configure("TButton", padding=(px(14), px(8)), focuscolor=BRAND)
        st.configure("Primary.TButton", focuscolor="#ffffff", font=(FONT, 11, "bold"), padding=(px(14), px(10)))
        st.map("TButton", foreground=[("disabled", MUTED)])
        st.map("Primary.TButton", background=[("disabled", "#94a3b8"), ("active", "#115e59")],
               foreground=[("disabled", "#ffffff")])
        st.configure("TCheckbutton", indicatorsize=px(14), indicatormargin=(0, 0, px(8), 0), focuscolor=BRAND)
        st.map("TCheckbutton", background=[("active", BG)], indicatorcolor=[("selected", BRAND)])
        root.bind_class("TButton", "<Return>", lambda e: e.widget.invoke())

        self._images = [ImageTk.PhotoImage(build_tray_icon(n), master=root) for n in (px(40), 32, 16)]
        root.iconphoto(True, self._images[1], self._images[2])

        band = tk.Frame(root, bg=BRAND, padx=px(20), pady=px(12))
        band.pack(fill="x")
        tk.Label(band, image=self._images[0], bg=BRAND).pack(side="left", padx=(0, px(8)))
        words = tk.Frame(band, bg=BRAND)
        words.pack(side="left")
        tk.Label(words, text="OGK cho phụ huynh", bg=BRAND, fg="#ffffff", font=(FONT, 14, "bold")).pack(anchor="w")
        tk.Label(words, text="Quản lý giờ dùng máy tính của con", bg=BRAND, fg="#d1fae5",
                 font=(FONT, 10)).pack(anchor="w")

        body = tk.Frame(root, bg=BG, padx=px(16), pady=px(12))
        body.pack(fill="both", expand=True)

        tk.Frame(body, bg=BG, width=px(464)).pack()  # giữ bề rộng cố định khi nội dung đổi

        card = self._card(body)
        head = tk.Frame(card, bg=SURFACE)
        head.pack(fill="x")
        self._dot = tk.Label(head, text="●", bg=SURFACE, font=(FONT, 12))
        self._dot.pack(side="left", padx=(0, px(6)))
        self.status = tk.Label(head, bg=SURFACE, fg=INK, font=(FONT, 12, "bold"))
        self.status.pack(side="left")
        self.detail = self._para(card)
        self.main_btn = ttk.Button(card, style="Primary.TButton", command=self._main_action)
        self.main_btn.pack(fill="x", pady=(px(10), 0))

        # chỉ hiện khi Windows chưa cho máy của con nối vào
        self.fw_card = self._card(body, bg=_WARN_BG, line=_WARN_LINE)
        tk.Label(self.fw_card, text="Còn một bước: cho phép kết nối", bg=_WARN_BG, fg=INK,
                 font=(FONT, 10, "bold")).pack(anchor="w")
        self._para(self.fw_card, "Windows đang chặn máy của con nối tới máy này. Bấm nút dưới đây rồi chọn Yes. "
                                 "Chỉ các máy trong mạng nhà mới kết nối được.", bg=_WARN_BG, fg=INK)
        self.fw_btn = ttk.Button(self.fw_card, text="Cho phép máy của con kết nối", command=self.allow_firewall)
        self.fw_btn.pack(anchor="w", pady=(px(8), 0))
        self.fw_card.master.pack_forget()

        self._kit_card = self._card(body)
        tk.Label(self._kit_card, text="Cài OGK lên máy của con", bg=SURFACE, fg=INK,
                 font=(FONT, 10, "bold")).pack(anchor="w")
        self.kit_text = self._para(self._kit_card, self._KIT_HELP)
        self.kit_btn = ttk.Button(self._kit_card, text="Tạo bộ cài cho máy của con", command=self.make_kit)
        self.kit_btn.pack(anchor="w", pady=(px(8), 0))

        self.autostart = tk.BooleanVar(root, value=core.autostart_enabled())
        self.auto_box = ttk.Checkbutton(body, text="Tự chạy khi bật máy này", variable=self.autostart,
                                        command=self._toggle_autostart)
        self.auto_box.pack(anchor="w", pady=(px(2), px(4)))
        self._para(body, "Khi máy này tắt, máy của con vẫn áp dụng các luật đã lưu. Thay đổi mới sẽ được gửi "
                         "khi máy này bật lại.", bg=BG, fg="#475569")

        self._show_state("starting")
        root.protocol("WM_DELETE_WINDOW", self.hide)

    _KIT_HELP = "OGK tạo sẵn một thư mục để bạn chép sang máy của con bằng USB, kèm hướng dẫn từng bước."

    def _card(self, parent: tk.Misc, bg: str = SURFACE, line: str = LINE) -> tk.Frame:
        px = self._px
        outer = tk.Frame(parent, bg=line, padx=1, pady=1)
        outer.pack(fill="x", pady=(0, px(10)))
        inner = tk.Frame(outer, bg=bg, padx=px(16), pady=px(12))
        inner.pack(fill="x")
        return inner

    def _para(self, parent: tk.Misc, text: str = "", bg: str = SURFACE, fg: str = MUTED) -> tk.Label:
        lbl = tk.Label(parent, text=text, bg=bg, fg=fg, font=(FONT, 10), justify="left", anchor="w",
                       wraplength=self._px(430))
        lbl.pack(fill="x", pady=(self._px(2), 0))
        return lbl

    # --- trạng thái ---

    def _show_state(self, state: str, detail: str = "") -> None:
        self.state = state
        text, color, btn = {
            "starting": ("Đang khởi động…", WARN, "Mở trang quản lý"),
            "running": ("Đang hoạt động", ACCENT, "Mở trang quản lý"),
            "failed": ("Chưa chạy được", DANGER, "Thử lại"),
        }[state]
        self._dot.config(fg=color)
        self.status.config(text=text)
        self.detail.config(text=detail or "Vui lòng chờ trong giây lát.")
        self.main_btn.config(text=btn)
        self.main_btn.state(["disabled" if state == "starting" else "!disabled"])
        self.kit_btn.state(["!disabled" if state == "running" else "disabled"])

    @staticmethod
    def _network_text(urls: list[str]) -> str:
        if not urls:
            return "Máy này chưa nối mạng nên máy của con chưa liên lạc được."
        return f"Địa chỉ của máy này trong mạng nhà: {urls[0].removeprefix('https://').rsplit(':', 1)[0]}"

    def start_server(self, open_page: bool = False) -> None:
        self._open_when_ready = open_page
        self._show_state("starting")

        def done(urls):
            self._show_state("running", self._network_text(urls))
            self.main_btn.focus_set()
            if self._open_when_ready:
                self.open_dashboard()
            self._refresh()

        def fail(exc):
            self._show_state("failed", error_text(exc))
            self.main_btn.focus_set()
            self.show()

        self._bg(lambda: (self.server.start(), self.server.addresses())[1], done, fail)

    def _refresh(self) -> None:
        """Mạng đổi, tường lửa đổi hoặc server chết: cập nhật cửa sổ."""
        def done(result):
            running, urls, allowed = result
            if self.state != "running":
                return
            if not running:
                self.server.stop()
                self._show_state("failed", error_text(RuntimeError()))
                self.show()
                return
            self.detail.config(text=self._network_text(urls))
            self._show_firewall(not allowed)
            self.root.after(_REFRESH_MS, self._refresh)

        self._bg(lambda: (self.server.running, self.server.addresses(), core.firewall_ok()), done,
                 lambda exc: self.root.after(_REFRESH_MS, self._refresh))

    def _show_firewall(self, needed: bool) -> None:
        outer = self.fw_card.master
        if needed and not outer.winfo_manager():
            outer.pack(fill="x", pady=(0, self._px(10)), before=self._kit_card.master)
        elif not needed:
            outer.pack_forget()

    # --- hành động ---

    def _main_action(self) -> None:
        if self.state == "failed":
            self.start_server(open_page=True)
        else:
            self.open_dashboard()

    def open_dashboard(self) -> None:
        if self.state == "running":
            webbrowser.open(self.server.dashboard_url)
        else:
            self.show()

    def make_kit(self) -> None:
        chosen = filedialog.askdirectory(parent=self.root, title="Chọn nơi lưu bộ cài (ví dụ: USB)",
                                         initialdir=Path.home() / "Desktop", mustexist=True)
        if not chosen:
            return
        dest = Path(chosen)
        if dest.name != KIT_DIR:
            dest = dest / KIT_DIR
        self.kit_btn.state(["disabled"])
        self.kit_text.config(text="Đang tạo bộ cài…", fg=MUTED)

        def done(path):
            self.kit_btn.state(["!disabled"])
            self.kit_text.config(text=f"Đã tạo xong trong thư mục “{KIT_DIR}”. Hãy chép cả thư mục sang máy của con "
                                      "và làm theo tệp HUONG-DAN.", fg=BRAND)
            os.startfile(path)

        def fail(exc):
            self.kit_btn.state(["!disabled"])
            self.kit_text.config(text=self._KIT_HELP, fg=MUTED)
            messagebox.showerror("Chưa tạo được bộ cài", error_text(exc), parent=self.root)

        self._bg(lambda: core.make_child_kit(dest, self.server.paths, core.installer_path(),
                                             self.server.addresses()), done, fail)

    def allow_firewall(self) -> None:
        self.fw_btn.state(["disabled"])

        def finish(allowed):
            self.fw_btn.state(["!disabled"])
            self._show_firewall(not allowed)
            if not allowed:
                messagebox.showwarning("Chưa cho phép được", "Windows chưa nhận thay đổi. Hãy bấm lại nút và chọn Yes "
                                       "khi Windows hỏi.", parent=self.root)

        def fail(_exc):
            finish(False)

        self._bg(core.request_firewall, finish, fail)

    def _toggle_autostart(self) -> None:
        try:
            core.set_autostart(self.autostart.get())
        except OSError:
            log.exception("Không đổi được tự chạy")
            self.autostart.set(core.autostart_enabled())
            messagebox.showerror("Chưa đổi được", "Windows không cho thay đổi mục này.", parent=self.root)

    # --- cửa sổ và khay ---

    def show(self) -> None:
        root = self.root
        if root.state() == "withdrawn":
            root.update_idletasks()
            x = (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2
            y = (root.winfo_screenheight() - root.winfo_reqheight()) // 3
            root.geometry(f"+{max(0, x)}+{max(0, y)}")  # chỉ đặt vị trí; kích thước theo nội dung
        root.deiconify()
        root.lift()
        root.focus_force()

    def hide(self) -> None:
        if self.icon is None:  # không có biểu tượng khay thì không giấu, tránh mất lối quay lại
            self.quit()
            return
        self.root.withdraw()
        if not self._told_tray:
            self._told_tray = True
            self.icon.notify("OGK vẫn chạy để máy của con liên lạc được. Bấm biểu tượng này để mở lại.", "OGK")

    def quit(self) -> None:
        if self._closing:
            return
        self._closing = True
        self.root.withdraw()
        for job in self.root.tk.splitlist(self.root.tk.call("after", "info")):
            self.root.after_cancel(job)
        if self.icon is not None:
            self.icon.stop()
        self.server.stop()
        self.root.destroy()

    def post(self, fn) -> None:
        """Gọi từ luồng khác (biểu tượng khay): chạy fn trên luồng giao diện."""
        self._queue.put(fn)

    def _bg(self, work, done, fail) -> None:
        def run():
            try:
                result = work()
            except Exception as exc:
                log.exception("Việc nền lỗi")
                self.post(lambda e=exc: fail(e))
            else:
                self.post(lambda: done(result))

        threading.Thread(target=run, name="ogk-parent-work", daemon=True).start()

    def _poll(self) -> None:
        while not self._closing:
            try:
                fn = self._queue.get_nowait()
            except queue.Empty:
                self.root.after(50, self._poll)
                return
            try:
                fn()
            except Exception:
                log.exception("Lỗi giao diện")


def run(minimized: bool = False) -> None:
    import pystray

    enable_dpi()
    root = tk.Tk()
    root.withdraw()
    root.report_callback_exception = lambda *exc: log.error("Lỗi giao diện", exc_info=exc)
    app = ParentApp(root, core.ParentServer(core.data_dir()))
    app.icon = pystray.Icon("OGK-PhuHuynh", build_tray_icon(), title=TITLE, menu=pystray.Menu(
        pystray.MenuItem("Mở", lambda *_: app.post(app.show), default=True),
        pystray.MenuItem("Trang quản lý", lambda *_: app.post(app.open_dashboard)),
        pystray.MenuItem("Thoát", lambda *_: app.post(app.quit)),
    ))
    app.icon.run_detached()
    try:
        if not minimized:
            app.show()
        app.start_server(open_page=not minimized)
        root.mainloop()
    except BaseException:
        app.icon.stop()  # luồng khay còn sống thì tiến trình không thoát được
        raise
