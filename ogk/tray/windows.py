"""Các cửa sổ giao diện tkinter cho trẻ em."""
import contextlib
import queue
import sys
import threading
import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox, ttk

from ogk.tray.app import format_block_details, format_rule_log, format_today_summary

# Bảng màu đồng bộ với dashboard web
BG = "#f5f7f6"
SURFACE = "#ffffff"
SURFACE_ALT = "#f8faf9"
INK = "#0f172a"
MUTED = "#64748b"
LINE = "#e2e8f0"
BORDER = "#cbd5e1"
BRAND = "#0f766e"
BRAND_DARK = "#115e59"
ACCENT = "#10b981"
WARN = "#d97706"
DANGER = "#dc2626"
FONT = "Segoe UI"


def _apply_style(root: tk.Tk) -> None:
    st = ttk.Style(root)
    st.theme_use("clam")
    st.configure(".", background=BG, foreground=INK, font=(FONT, 10))
    st.configure("TFrame", background=BG)
    st.configure("Card.TFrame", background=SURFACE)
    st.configure("TLabel", background=BG, foreground=INK)
    st.configure("Card.TLabel", background=SURFACE, foreground=INK)
    st.configure("Muted.TLabel", background=SURFACE, foreground=MUTED, font=(FONT, 8, "bold"))
    st.configure("Big.TLabel", background=SURFACE, foreground=INK, font=(FONT, 14, "bold"))
    st.configure("TButton", background=SURFACE, foreground=INK, bordercolor=BORDER,
                 lightcolor=SURFACE, darkcolor=SURFACE, padding=(14, 8), font=(FONT, 10, "bold"))
    st.map("TButton", background=[("active", SURFACE_ALT)])
    st.configure("Primary.TButton", background=BRAND, foreground="#ffffff", bordercolor=BRAND,
                 lightcolor=BRAND, darkcolor=BRAND)
    st.map("Primary.TButton", background=[("active", BRAND_DARK)])
    st.configure("TEntry", fieldbackground=SURFACE, bordercolor=BORDER, padding=7)
    st.configure("Horizontal.TProgressbar", troughcolor=LINE, background=ACCENT,
                 bordercolor=LINE, lightcolor=ACCENT, darkcolor=ACCENT, thickness=12)


class TrayWindows:
    """Quản lý các cửa sổ tkinter trên một luồng UI riêng biệt."""

    def __init__(
        self,
        *,
        fetch_summary: Callable[[], tuple[dict, dict | None]],
        fetch_rule_log: Callable[[], list[dict]],
        submit_request: Callable[[str, str, str], dict],
    ) -> None:
        self._fetch_summary = fetch_summary
        self._fetch_rule_log = fetch_rule_log
        self._submit_request = submit_request
        self._queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._root: tk.Tk | None = None
        self._block_lock = threading.Lock()
        self._open_block_subjects: set[str] = set()

    def is_block_open(self, subject: str) -> bool:
        key = subject.strip().lower()
        with self._block_lock:
            return key in self._open_block_subjects

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run_ui, name="ogk-tray-ui", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=5.0)

    def stop(self) -> None:
        self._queue.put(("quit", None))
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def show_grace(self, notice: dict) -> None:
        self._queue.put(("grace", notice))

    def show_block(self, notice: dict) -> None:
        self._queue.put(("block", notice))

    def show_request_dialog(self, kind: str = "more_time", subject: str = "") -> None:
        self._queue.put(("request", {"kind": kind, "subject": subject}))

    def show_today_summary(self) -> None:
        self._queue.put(("summary", None))

    def show_rule_log(self) -> None:
        self._queue.put(("rule_log", None))

    def _run_ui(self) -> None:
        root = tk.Tk()
        root.withdraw()
        if getattr(sys, "frozen", False):  # icon OGK nhúng trong exe, thay lông vũ mặc định của Tk
            with contextlib.suppress(tk.TclError):
                root.iconbitmap(default=sys.executable)
        _apply_style(root)
        self._root = root
        self._ready.set()

        def poll_queue() -> None:
            while not self._queue.empty():
                kind, payload = self._queue.get_nowait()
                if kind == "quit":
                    root.quit()
                    return
                if kind == "grace":
                    self._open_grace(payload)  # type: ignore[arg-type]
                elif kind == "block":
                    self._open_block(payload)  # type: ignore[arg-type]
                elif kind == "request":
                    data = payload  # type: ignore[assignment]
                    self._open_request(data["kind"], data["subject"])
                elif kind == "summary":
                    self._open_summary()
                elif kind == "rule_log":
                    self._open_rule_log()
            root.after(100, poll_queue)

        root.after(100, poll_queue)
        root.mainloop()
        root.destroy()

    def _make_top(self, title: str, width: int = 460, height: int = 310) -> tk.Toplevel:
        win = tk.Toplevel(self._root)
        win.title(title)
        win.minsize(width, height)  # tự giãn theo nội dung khi màn hình phóng to
        win.configure(bg=BG)
        win.attributes("-topmost", True)
        win.update_idletasks()
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        x = max(0, (sw - width) // 2)
        y = max(0, (sh - height) // 2)
        win.geometry(f"+{x}+{y}")  # chỉ đặt vị trí; kích thước tự giãn (đặt cứng sẽ cắt chữ khi phóng to)
        return win

    @staticmethod
    def _header(win: tk.Toplevel, text: str, color: str = BRAND, sub: str = "") -> None:
        """Dải tiêu đề màu ở đầu cửa sổ."""
        band = tk.Frame(win, bg=color, padx=20, pady=14)
        band.pack(fill="x")
        tk.Label(band, text=text, bg=color, fg="#ffffff", font=(FONT, 13, "bold"), anchor="w").pack(fill="x")
        if sub:
            tk.Label(band, text=sub, bg=color, fg="#d1fae5", font=(FONT, 9), anchor="w").pack(fill="x", pady=(2, 0))

    @staticmethod
    def _card(win: tk.Toplevel) -> ttk.Frame:
        """Khung nội dung nền trắng, viền mảnh."""
        outer = tk.Frame(win, bg=LINE, padx=1, pady=1)
        outer.pack(fill="both", expand=True, padx=16, pady=(14, 0))
        inner = ttk.Frame(outer, style="Card.TFrame", padding=16)
        inner.pack(fill="both", expand=True)
        return inner

    @staticmethod
    def _text(parent: tk.Misc, height: int) -> tk.Text:
        return tk.Text(parent, height=height, width=56, state="disabled", wrap="word", relief="flat", bd=0,
                       bg=SURFACE, fg=INK, font=(FONT, 10), spacing1=2, spacing3=2)

    @staticmethod
    def _buttons(win: tk.Toplevel) -> ttk.Frame:
        btns = ttk.Frame(win, padding=(14, 12))
        btns.pack(fill="x", side="bottom")
        return btns

    def _open_grace(self, notice: dict) -> None:
        win = self._make_top("Còn 60 giây để lưu bài", 420, 230)
        msg = notice.get("message") or "Sắp hết giờ dùng máy rồi, con hãy lưu bài đang làm nhé!"
        self._header(win, "⏳ Còn 60 giây để lưu bài", WARN)
        btns = self._buttons(win)
        ttk.Button(btns, text="Đã hiểu", style="Primary.TButton", command=win.destroy).pack(side="right")
        body = self._card(win)
        ttk.Label(body, text=msg, style="Card.TLabel", wraplength=360, justify="left").pack(anchor="w")

    def _open_block(self, notice: dict) -> None:
        details = format_block_details(notice)
        subj_key = (details["subject"] or "").strip().lower()
        with self._block_lock:
            if subj_key in self._open_block_subjects:
                return
            self._open_block_subjects.add(subj_key)

        win = self._make_top(details["title"], 480, 320)

        def on_destroy(event: tk.Event) -> None:
            if event.widget is win:
                with self._block_lock:
                    self._open_block_subjects.discard(subj_key)

        win.bind("<Destroy>", on_destroy)

        self._header(win, f"🛡️ {details['title']}", DANGER, "OGK đang giúp con dùng máy an toàn")

        btns = self._buttons(win)
        if details["can_request"] and details["buttons"]:
            ttk.Button(
                btns,
                text=details["buttons"][0],
                style="Primary.TButton",
                command=lambda: (win.destroy(), self._open_request("more_time", "")),
            ).pack(side="left", padx=(0, 6))
            ttk.Button(
                btns,
                text=details["buttons"][1],
                command=lambda: (win.destroy(), self._open_request("unblock", details["subject"])),
            ).pack(side="left")
        ttk.Button(btns, text="Đóng", command=win.destroy).pack(side="right")

        frame = self._card(win)
        for label, value in (("Mục bị chặn", details["subject"] or "Không rõ"),
                             ("Lý do", details["reason"]),
                             ("Người đặt luật", details["rule_by"])):
            ttk.Label(frame, text=label.upper(), style="Muted.TLabel").pack(anchor="w")
            ttk.Label(frame, text=value, style="Card.TLabel", wraplength=420).pack(anchor="w", pady=(0, 8))

    def _open_request(self, kind: str, subject: str) -> None:
        if kind == "more_time":
            title = "Xin thêm giờ"
        elif subject.strip().lower().endswith(".exe"):
            title = "Con nghĩ ứng dụng này bị chặn nhầm"
        else:
            title = "Con nghĩ trang này bị chặn nhầm"
        win = self._make_top(title, 450, 350 if kind == "unblock" else 300)
        self._header(win, f"🙋 {title}", BRAND, "Bố/mẹ sẽ nhận được yêu cầu này")
        btns = self._buttons(win)
        body = self._card(win)

        subj_var = tk.StringVar(value=subject)
        if kind == "unblock":
            ttk.Label(body, text="Ứng dụng / trang web:", style="Card.TLabel").pack(anchor="w")
            ttk.Entry(body, textvariable=subj_var, width=52).pack(fill="x", pady=(4, 10))

        ttk.Label(body, text="Lời nhắn gửi phụ huynh (tối đa 500 ký tự):", style="Card.TLabel").pack(anchor="w")
        box = tk.Frame(body, bg="#d6d1c5", padx=1, pady=1)
        box.pack(fill="both", expand=True, pady=(4, 0))
        note_entry = tk.Text(box, height=4, width=48, relief="flat", bd=0, bg=SURFACE, fg=INK,
                             font=(FONT, 10), padx=8, pady=6, insertbackground=INK)
        note_entry.pack(fill="both", expand=True)

        def on_send() -> None:
            note = note_entry.get("1.0", "end").strip()
            if len(note) > 500:
                messagebox.showwarning("Quá dài", "Lời nhắn tối đa 500 ký tự thôi nhé.", parent=win)
                return
            try:
                self._submit_request(kind, subj_var.get().strip()[:253], note)
                messagebox.showinfo("Đã gửi", "Yêu cầu của con đã được gửi tới phụ huynh!", parent=win)
                win.destroy()
            except Exception as exc:
                messagebox.showerror("Chưa gửi được", f"Không kết nối được tới dịch vụ OGK: {exc}", parent=win)

        ttk.Button(btns, text="Gửi yêu cầu", style="Primary.TButton", command=on_send).pack(side="right")
        ttk.Button(btns, text="Hủy", command=win.destroy).pack(side="right", padx=(0, 8))

    def _open_summary(self) -> None:
        win = self._make_top("Hôm nay em đã dùng gì", 520, 480)
        self._header(win, "📊 Hôm nay em đã dùng gì")
        btns = self._buttons(win)
        card = self._card(win)

        headline_lbl = ttk.Label(card, text="Đang tải...", style="Big.TLabel", wraplength=460)
        headline_lbl.pack(anchor="w")

        bar = ttk.Progressbar(card, orient="horizontal", mode="determinate", maximum=100)
        bar.pack(fill="x", pady=(10, 12))

        body = self._text(card, 14)
        body.pack(fill="both", expand=True)

        def refresh() -> None:
            try:
                report, status = self._fetch_summary()
                summary = format_today_summary(report, status)
                headline_lbl.config(text=summary["headline"])
                bar["value"] = summary["progress_pct"]
                lines = [
                    f"⏱️ Đã dùng {summary['progress_pct']}% thời gian hôm nay",
                    "",
                    summary["apps_summary"],
                    *summary["apps_lines"],
                    "",
                    summary["domains_summary"],
                    *summary["domains_lines"],
                    "",
                    summary["blocked_summary"],
                ]
                content = "\n".join(lines)
            except Exception as exc:
                content = f"Chưa lấy được báo cáo hôm nay: {exc}"
            body.config(state="normal")
            body.delete("1.0", "end")
            body.insert("1.0", content)
            body.config(state="disabled")

        ttk.Button(btns, text="Làm mới", command=refresh).pack(side="left")
        ttk.Button(btns, text="Đóng", style="Primary.TButton", command=win.destroy).pack(side="right")
        refresh()

    def _open_rule_log(self) -> None:
        win = self._make_top("Nhật ký thay đổi luật", 540, 440)
        self._header(win, "📜 Nhật ký thay đổi luật", BRAND, "Ai đổi luật và đổi lúc nào")
        btns = self._buttons(win)
        card = self._card(win)

        body = self._text(card, 15)
        body.pack(fill="both", expand=True)

        def refresh() -> None:
            try:
                lines = format_rule_log(self._fetch_rule_log())
                content = "\n".join(lines) if lines else "Chưa có thay đổi luật nào được ghi nhận."
            except Exception as exc:
                content = f"Chưa lấy được nhật ký: {exc}"
            body.config(state="normal")
            body.delete("1.0", "end")
            body.insert("1.0", content)
            body.config(state="disabled")

        ttk.Button(btns, text="Làm mới", command=refresh).pack(side="left")
        ttk.Button(btns, text="Đóng", style="Primary.TButton", command=win.destroy).pack(side="right")
        refresh()
