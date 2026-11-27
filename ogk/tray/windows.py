"""Các cửa sổ giao diện tkinter cho trẻ em."""
import queue
import threading
import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox, ttk

from ogk.tray.app import format_block_details, format_rule_log, format_today_summary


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

    def _make_top(self, title: str, width: int = 440, height: int = 300) -> tk.Toplevel:
        win = tk.Toplevel(self._root)
        win.title(title)
        win.geometry(f"{width}x{height}")
        win.attributes("-topmost", True)
        return win

    def _open_grace(self, notice: dict) -> None:
        win = self._make_top("Còn 60 giây để lưu bài", 400, 180)
        msg = notice.get("message") or "Sắp hết giờ dùng máy rồi, con hãy lưu bài đang làm nhé!"
        ttk.Label(win, text="⏳ Còn 60 giây để lưu bài", font=("Segoe UI", 12, "bold")).pack(pady=(16, 8))
        ttk.Label(win, text=msg, wraplength=360, justify="center").pack(padx=16, pady=6)
        ttk.Button(win, text="Đã hiểu", command=win.destroy).pack(pady=14)

    def _open_block(self, notice: dict) -> None:
        details = format_block_details(notice)
        subj_key = (details["subject"] or "").strip().lower()
        with self._block_lock:
            if subj_key in self._open_block_subjects:
                return
            self._open_block_subjects.add(subj_key)

        win = self._make_top(details["title"], 460, 260)

        def on_destroy(event: tk.Event) -> None:
            if event.widget is win:
                with self._block_lock:
                    self._open_block_subjects.discard(subj_key)

        win.bind("<Destroy>", on_destroy)

        ttk.Label(win, text=f"🛡️ {details['title']}", font=("Segoe UI", 12, "bold")).pack(pady=(14, 8))

        frame = ttk.Frame(win, padding=10)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=f"Mục bị chặn: {details['subject'] or 'Không rõ'}", wraplength=420).pack(anchor="w", pady=2)
        ttk.Label(frame, text=f"Lý do: {details['reason']}", wraplength=420).pack(anchor="w", pady=2)
        ttk.Label(frame, text=f"Người đặt luật: {details['rule_by']}", wraplength=420).pack(anchor="w", pady=2)

        btns = ttk.Frame(win, padding=10)
        btns.pack(fill="x")
        if details["can_request"] and details["buttons"]:
            ttk.Button(
                btns,
                text=details["buttons"][0],
                command=lambda: (win.destroy(), self._open_request("more_time", "")),
            ).pack(side="left", padx=4)
            ttk.Button(
                btns,
                text=details["buttons"][1],
                command=lambda: (win.destroy(), self._open_request("unblock", details["subject"])),
            ).pack(side="left", padx=4)
        ttk.Button(btns, text="Đóng", command=win.destroy).pack(side="right", padx=4)

    def _open_request(self, kind: str, subject: str) -> None:
        if kind == "more_time":
            title = "Xin thêm giờ"
        elif subject.strip().lower().endswith(".exe"):
            title = "Con nghĩ ứng dụng này bị chặn nhầm"
        else:
            title = "Con nghĩ trang này bị chặn nhầm"
        win = self._make_top(title, 430, 240)
        ttk.Label(win, text=f"🙋 {title}", font=("Segoe UI", 11, "bold")).pack(pady=(12, 6))

        subj_var = tk.StringVar(value=subject)
        if kind == "unblock":
            ttk.Label(win, text="Ứng dụng / trang web:").pack(anchor="w", padx=16)
            ttk.Entry(win, textvariable=subj_var, width=52).pack(padx=16, pady=(2, 8))

        ttk.Label(win, text="Lời nhắn gửi phụ huynh (tối đa 500 ký tự):").pack(anchor="w", padx=16)
        note_entry = tk.Text(win, height=4, width=48)
        note_entry.pack(padx=16, pady=4)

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

        btns = ttk.Frame(win, padding=8)
        btns.pack(fill="x")
        ttk.Button(btns, text="Gửi yêu cầu", command=on_send).pack(side="left", padx=8)
        ttk.Button(btns, text="Hủy", command=win.destroy).pack(side="right", padx=8)

    def _open_summary(self) -> None:
        win = self._make_top("Hôm nay em đã dùng gì", 500, 420)
        header = ttk.Label(win, text="📊 Hôm nay em đã dùng gì", font=("Segoe UI", 12, "bold"))
        header.pack(pady=(12, 6))

        headline_lbl = ttk.Label(win, text="Đang tải...", wraplength=460)
        headline_lbl.pack(padx=16, pady=4)

        bar = ttk.Progressbar(win, orient="horizontal", length=420, mode="determinate", maximum=100)
        bar.pack(padx=16, pady=6)

        body = tk.Text(win, height=14, width=58, state="disabled", wrap="word")
        body.pack(padx=16, pady=6, fill="both", expand=True)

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

        btns = ttk.Frame(win, padding=8)
        btns.pack(fill="x")
        ttk.Button(btns, text="Làm mới", command=refresh).pack(side="left", padx=8)
        ttk.Button(btns, text="Đóng", command=win.destroy).pack(side="right", padx=8)
        refresh()

    def _open_rule_log(self) -> None:
        win = self._make_top("Nhật ký thay đổi luật", 520, 380)
        ttk.Label(win, text="📜 Nhật ký thay đổi luật", font=("Segoe UI", 12, "bold")).pack(pady=(12, 6))

        body = tk.Text(win, height=15, width=60, state="disabled", wrap="word")
        body.pack(padx=16, pady=6, fill="both", expand=True)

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

        btns = ttk.Frame(win, padding=8)
        btns.pack(fill="x")
        ttk.Button(btns, text="Làm mới", command=refresh).pack(side="left", padx=8)
        ttk.Button(btns, text="Đóng", command=win.destroy).pack(side="right", padx=8)
        refresh()
