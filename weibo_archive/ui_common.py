"""Tk primitives shared by the text, image and offline windows."""
from __future__ import annotations

import os
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import ttk

from .network import Cancelled
from .security import redact_text, save_detailed_error


def format_elapsed_time(seconds: float) -> str:
    total_seconds = max(0, int(seconds))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02}:{seconds:02}"
    return f"{minutes:02}:{seconds:02}"


def ui_scale(widget) -> float:
    """Real pixels per 96-DPI design pixel; 1.0 unless Tk runs DPI-aware on a scaled display."""
    try:
        return max(1.0, round(widget.winfo_fpixels("1i") / 96.0, 2))
    except tk.TclError:
        return 1.0


def launch_with_system(
    path: Path,
    launcher=None,
) -> tuple[bool, str]:
    """Open an existing output path without shell commands or import-time OS assumptions."""
    target = Path(path)
    if not target.exists():
        return False, "目标已经不存在，可能已被移动或删除。"

    selected_launcher = launcher if launcher is not None else getattr(os, "startfile", None)
    if selected_launcher is None:
        return False, "当前系统不支持此打开方式。"

    try:
        selected_launcher(str(target))
    except OSError:
        return False, "Windows 无法打开该目标；请检查文件关联或访问权限。"
    return True, ""


class ActivityIndicator(tk.Canvas):
    """Small indeterminate data-eater indicator driven only by Tk's event loop."""

    _INTERVAL_MS = 45
    _PASS_FRAMES = 56
    _LAST_FRAME = _PASS_FRAMES * 2
    _DOT_X = (46, 72, 98, 124, 150, 176, 202)

    def __init__(self, master):
        background = ttk.Style(master).lookup("TFrame", "background") or "#f0f0f0"
        self._scale = ui_scale(master)
        super().__init__(
            master,
            width=round(240 * self._scale),
            height=round(16 * self._scale),
            background=background,
            borderwidth=0,
            highlightthickness=0,
        )
        self._after_id: str | None = None
        self._frame = 0
        self._running = False
        self.bind("<Destroy>", self._on_destroy, add="+")

    def start(self) -> None:
        if self._running:
            return
        try:
            if not self.winfo_exists():
                return
            self._running = True
            self._frame = 0
            self._draw_frame()
            self._schedule()
        except tk.TclError:
            self._running = False
            self._after_id = None

    def stop(self) -> None:
        self._running = False
        after_id, self._after_id = self._after_id, None
        if after_id is not None:
            try:
                self.after_cancel(after_id)
            except tk.TclError:
                pass
        try:
            self.delete("activity_item")
        except tk.TclError:
            pass

    def _schedule(self) -> None:
        if self._running and self._after_id is None:
            self._after_id = self.after(self._INTERVAL_MS, self._tick)

    def _tick(self) -> None:
        self._after_id = None
        if not self._running:
            return
        try:
            self._frame = (self._frame + 1) % self._LAST_FRAME
            self._draw_frame()
            self._schedule()
        except tk.TclError:
            self._running = False
            self._after_id = None

    def _draw_frame(self) -> None:
        pass_frame = self._frame % self._PASS_FRAMES
        moving_right = self._frame < self._PASS_FRAMES
        progress = pass_frame / (self._PASS_FRAMES - 1)
        character_x = round(12 + 216 * progress) if moving_right else round(228 - 216 * progress)
        center_y = 8
        radius = 5
        background = self.cget("background")

        self.delete("activity_item")
        visible_dots = (
            (x for x in self._DOT_X if x > character_x + radius)
            if moving_right
            else (x for x in self._DOT_X if x < character_x - radius)
        )
        for x in visible_dots:
            self.create_oval(
                x - 2,
                center_y - 2,
                x + 2,
                center_y + 2,
                fill="#9ebfbf",
                outline="",
                tags="activity_item",
            )

        self.create_oval(
            character_x - radius,
            center_y - radius,
            character_x + radius,
            center_y + radius,
            fill="#087c79",
            outline="",
            tags="activity_item",
        )
        mouth_direction = 1 if moving_right else -1
        if (self._frame // 3) % 2 == 0:
            mouth_edge = character_x + mouth_direction * (radius + 1)
            self.create_polygon(
                character_x,
                center_y,
                mouth_edge,
                center_y - 4,
                mouth_edge,
                center_y + 4,
                fill=background,
                outline=background,
                tags="activity_item",
            )
        else:
            self.create_line(
                character_x,
                center_y,
                character_x + mouth_direction * (radius + 1),
                center_y,
                fill=background,
                width=1,
                tags="activity_item",
            )
        if self._scale != 1.0:
            self.scale("activity_item", 0, 0, self._scale, self._scale)

    def _on_destroy(self, event) -> None:
        if event.widget is self:
            self.stop()


def grab_modal(window: tk.Toplevel) -> None:
    """Restore the parent dialog's input grab after a nested dialog closes."""
    previous = window.grab_current()
    if previous is not None:
        def restore(event):
            if event.widget is window and previous.winfo_exists():
                previous.grab_set()

        window.bind("<Destroy>", restore, add="+")
    window.grab_set()


class DialogTask:
    """One background operation per dialog. Only Tk's event loop delivers its result."""

    def __init__(self, window: tk.Toplevel, set_busy):
        self.window = window
        self.set_busy = set_busy
        self.running = False
        self._cancel = threading.Event()
        self._poll_id = None
        window.bind("<Destroy>", self._destroyed, add="+")

    def _destroyed(self, event):
        if event.widget is self.window:
            self._cancel.set()
            if self._poll_id is not None:
                self.window.after_cancel(self._poll_id)
                self._poll_id = None

    def start(self, work, done, failed):
        if self.running:
            return
        self.running = True
        self.set_busy(True)
        cancel = self._cancel
        results = queue.SimpleQueue()

        def check_cancelled():
            if cancel.is_set():
                raise Cancelled("窗口已关闭，后续操作已取消。")

        def worker():
            try:
                check_cancelled()
                result = work(check_cancelled)
            except Exception as exc:
                detail = redact_text(exc)
                if not isinstance(exc, (Cancelled, OSError, ValueError)):
                    detail += "\n详细错误日志：\n" + save_detailed_error("本地归档", exc)
                results.put((False, detail))
            else:
                results.put((True, result))

        def poll():
            try:
                ok, value = results.get_nowait()
            except queue.Empty:
                self._poll_id = self.window.after(60, poll)
                return
            self._poll_id = None
            self.running = False
            self.set_busy(False)
            if ok:
                done(value)
            else:
                failed(value)

        # A non-daemon writer can clean up its staging file after Tk shuts down.
        try:
            threading.Thread(target=worker, daemon=False).start()
        except RuntimeError as exc:
            results.put((False, redact_text(exc)))
        self._poll_id = self.window.after(60, poll)


class ScrollableBody(ttk.Frame):
    """Scroll the form while keeping its sibling action bar in view."""

    def __init__(self, parent):
        super().__init__(parent)
        self.canvas = tk.Canvas(
            self, highlightthickness=0, borderwidth=0,
            background=ttk.Style(self).lookup("TFrame", "background"),
        )
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.content = ttk.Frame(self.canvas)
        self._item = self.canvas.create_window(0, 0, window=self.content, anchor="nw")
        self.canvas.bind("<Configure>", self._sync)
        self.content.bind("<Configure>", self._sync)
        window = self.winfo_toplevel()
        window.bind("<MouseWheel>", self._wheel, add="+")
        window.bind("<FocusIn>", self._reveal, add="+")

    def _sync(self, _event):
        width = self.canvas.winfo_width()
        height = self.content.winfo_reqheight()
        self.canvas.itemconfigure(self._item, width=width)
        self.canvas.configure(
            width=self.content.winfo_reqwidth(), height=height, scrollregion=(0, 0, width, height),
        )
        if height > self.canvas.winfo_height():
            if not self.bar.winfo_manager():
                self.bar.pack(side="right", fill="y", before=self.canvas)
        elif self.bar.winfo_manager():
            self.bar.pack_forget()
            self.canvas.yview_moveto(0)

    def _wheel(self, event):
        if self.bar.winfo_manager() and str(event.widget).startswith(str(self.canvas)):
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def _reveal(self, event):
        if not self.bar.winfo_manager() or not str(event.widget).startswith(str(self.content)):
            return
        widget = event.widget
        y = widget.winfo_rooty() - self.content.winfo_rooty()
        bottom = y + widget.winfo_height()
        height = self.content.winfo_height()
        first, last = self.canvas.yview()
        if y < first * height:
            self.canvas.yview_moveto(y / height)
        elif bottom > last * height:
            self.canvas.yview_moveto((bottom - self.canvas.winfo_height()) / height)
