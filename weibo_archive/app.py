from __future__ import annotations

import os
import queue
import threading
import time
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import VERSION_DISPLAY
from .auth import QrCodeExpired, begin_qr_login, poll_qr_login, qr_matrix
from .client import WeiboClient
from .credentials import (
    clear_saved_login,
    has_saved_login,
    legacy_cookie_file,
    load_cookie_header,
    save_cookies,
)
from .export_options import (
    AIVisibilityOptions,
    CustomFilterOptions,
    DateFormat,
    ExportLayout,
    ExportOptions,
    ExportSelection,
    build_export_selections,
    filter_report_notice,
    filter_summary,
    options_summary,
    parse_filter_terms,
)
from .export_pipeline import (
    ExportRequest,
    export_summary,
    render_export_selections,
)
from .exporter import export_ai_variant
from .models import (
    Archive,
    ArchiveIntegrity,
    FetchRange,
    RangeMode,
    Termination,
    VisibilityState,
)
from .network import AuthenticationExpired, Cancelled, NetworkError, RateLimited
from .offline_archive import (
    OfflineArchiveError,
    load_normalized_archive_file,
    merge_incremental_archives,
)
from .offline_ui import OfflineWindow, open_bundle_export_dialog
from .paths import (
    APP_ICON_PNG,
    default_output_dir,
    fallback_output_dir,
    prepare_output_dir,
)
from .security import redact_text, save_detailed_error
from .settings import UiPreferences, load_ui_settings, save_ui_settings
from .storage import save_normalized_archive
from .targets import (
    TEST_EXPORT_LIMIT,
    extract_uid,
    is_obvious_single_post_url,
    is_weibo_url_without_uid,
    parse_fetch_range,
    saved_recent_count,
)
from .tasking import TaskManager, TaskState
from .ui_common import (
    ActivityIndicator,
    DialogTask,
    ScrollableBody,
    format_elapsed_time,
    grab_modal,
    launch_with_system,
    ui_scale,
)
from .update_check import (
    GITHUB_LATEST_RELEASE_PAGE,
    find_newer_github_version,
    launch_official_release_page,
)
from .image_ui import image_task_active, open_image_window


APP_TITLE = "Weibo Text Archiver"
APP_SUBTITLE = "把微博历史整理成便于长期保存与 AI 分析的本地归档"
DEFAULT_WINDOW_WIDTH = 860
DEFAULT_COMPACT_HEIGHT = 650
MIN_WINDOW_HEIGHT = 650
# Tk geometry is the client area; leave room for the title bar and borders.
WINDOW_FRAME_ALLOWANCE = 48
# A full-archive run logs one line per page; keep the widget from growing forever.
MAX_LOG_LINES = 2000


def activity_status_text(read_count: int, elapsed_seconds: float) -> str:
    return f"已读取 {max(0, int(read_count)):,} 条 · 用时 {format_elapsed_time(elapsed_seconds)}"


def _compact_window_height(configured_height: int, requested_height: int) -> int:
    """Honor real Tk font/DPI requirements without arbitrary extra height."""
    return max(configured_height, requested_height)


def _fit_expanded_height(
    current_height: int,
    requested_height: int,
    current_y: int,
    work_top: int,
    work_bottom: int,
) -> tuple[int, int]:
    """Fit an expanded window into the current monitor's usable vertical area."""
    work_height = max(1, work_bottom - work_top)
    height = min(max(current_height, requested_height), work_height)
    y = min(max(current_y, work_top), work_bottom - height)
    return height, y


def _geometry_spec(width: int, height: int, x: int, y: int) -> str:
    x_part = f"+{x}" if x >= 0 else str(x)
    y_part = f"+{y}" if y >= 0 else str(y)
    return f"{width}x{height}{x_part}{y_part}"


def _centered_child_geometry(
    parent_x: int,
    parent_y: int,
    parent_width: int,
    parent_height: int,
    child_width: int,
    child_height: int,
    work_left: int,
    work_top: int,
    work_right: int,
    work_bottom: int,
) -> tuple[int, int, int, int]:
    """Center a child on its parent, then clamp it to the parent's work area."""
    work_width = max(1, work_right - work_left)
    work_height = max(1, work_bottom - work_top)
    width = min(max(1, child_width), work_width)
    height = min(max(1, child_height), work_height)

    x = parent_x + (parent_width - width) // 2
    y = parent_y + (parent_height - height) // 2
    x = min(max(x, work_left), work_right - width)
    y = min(max(y, work_top), work_bottom - height)
    return width, height, x, y


def _enable_system_dpi_awareness() -> None:
    """Render at the display's real DPI instead of being bitmap-stretched by Windows."""
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass


def _scaled_distance(value, factor: float):
    parts = value if isinstance(value, (tuple, list)) else str(value).split()
    if not parts:
        return value
    scaled = tuple(round(float(str(part)) * factor) for part in parts)
    return scaled[0] if len(scaled) == 1 else scaled


def _scale_layout(root, factor: float) -> None:
    """Scale the pixel paddings of a built widget tree; fonts already follow Tk's own scaling.

    Child windows and canvases are left to their owners, and each tree must be scaled once.
    """
    if factor == 1.0:
        return
    pending = [root]
    while pending:
        widget = pending.pop()
        pending.extend(
            child
            for child in widget.winfo_children()
            if not isinstance(child, tk.Toplevel)
        )
        for option in ("padding", "wraplength"):
            try:
                value = widget.cget(option)
                if str(value).strip() not in ("", "0"):
                    widget.configure(**{option: _scaled_distance(value, factor)})
            except (tk.TclError, ValueError):
                pass
        manager = widget.winfo_manager()
        if manager not in ("pack", "grid"):
            continue
        info = widget.pack_info() if manager == "pack" else widget.grid_info()
        pads = {
            name: _scaled_distance(info[name], factor)
            for name in ("padx", "pady", "ipadx", "ipady")
            if name in info
        }
        (widget.pack_configure if manager == "pack" else widget.grid_configure)(**pads)


def _load_app_icon(window, icon_path: Path = APP_ICON_PNG):
    """Set the tracked icon when available; retain Tk's default on failure."""
    try:
        icon = tk.PhotoImage(master=window, file=str(icon_path))
        window.iconphoto(True, icon)
        return icon
    except (OSError, tk.TclError):
        return None


def ai_size_text(stats: dict) -> str:
    """Size of an AI output as a reader will meet it; the token figure is only a rough guide."""
    chars = int(stats["output_chars"])
    tokens = int(stats["estimated_tokens"])
    if chars < 10000:
        return f"约 {chars:,} 字符，粗估 {tokens:,} token"
    return f"约 {chars / 10000:.1f} 万字符，粗估 {tokens / 10000:.1f} 万 token"


def ai_variant_summary(results: list) -> str:
    """Describe freshly written smaller AI files for the variant dialog."""
    if len(results) <= 4:
        return "\n".join(
            f"{path.name}\n    {stats['count']:,} 条 · {ai_size_text(stats)}"
            for path, stats in results
        )
    total = {
        "output_chars": sum(stats["output_chars"] for _, stats in results),
        "estimated_tokens": sum(stats["estimated_tokens"] for _, stats in results),
    }
    largest = max((stats for _, stats in results), key=lambda s: s["output_chars"])
    return (
        f"已生成 {len(results)} 个文件，合计 {ai_size_text(total)}。\n"
        f"其中最大的一个：{ai_size_text(largest)}。\n"
        f"第一个文件：{results[0][0].name}"
    )


def completion_integrity_lines(integrity: ArchiveIntegrity) -> list[str]:
    if not integrity.incomplete_records:
        return []
    return [
        f"完整记录：{integrity.complete_records:,}",
        f"不完整记录：{integrity.incomplete_records:,}",
        (
            f"其中：顶层正文 {integrity.incomplete_top_level:,} · "
            f"转发原文 {integrity.incomplete_retweets:,}"
        ),
        "无法验证的内容已在 Markdown 中明确标记。",
    ]


class App(tk.Tk):
    def __init__(self, *, settings_path: Path | None = None):
        super().__init__()
        self._settings_path = settings_path
        self.ui_scale = ui_scale(self)
        self._app_icon_image = _load_app_icon(self)
        self.title(f"{APP_TITLE} · {VERSION_DISPLAY}")
        self.geometry(
            f"{self._px(DEFAULT_WINDOW_WIDTH)}x{self._px(DEFAULT_COMPACT_HEIGHT)}"
        )
        self.minsize(self._px(780), self._px(MIN_WINDOW_HEIGHT))

        self.events: queue.Queue = queue.Queue()
        self.tasks = TaskManager()
        self.worker: threading.Thread | None = None

        self.qr_window: tk.Toplevel | None = None
        self.qr_canvas: tk.Canvas | None = None
        self.qr_status_var = tk.StringVar(value="正在获取二维码…")

        self.uid_var = tk.StringVar()
        self.default_output_dir = default_output_dir()
        self.fallback_output_dir = fallback_output_dir()
        prefs = load_ui_settings(self._settings_path)
        self.output_var = tk.StringVar(
            value=prefs.output_dir or str(self.default_output_dir)
        )
        self.range_mode_var = tk.StringVar(value=prefs.range_mode)
        self.recent_count_var = tk.StringVar(value=prefs.recent_count)
        self.since_date_var = tk.StringVar(value=prefs.since_date)
        self.full_output_var = tk.BooleanVar(value=prefs.full_output)
        self.ai_output_var = tk.BooleanVar(value=prefs.ai_output)
        self.custom_output_var = tk.BooleanVar(value=prefs.custom_output)
        self.custom_options = prefs.custom_options
        self.custom_filter = prefs.custom_filter
        self.ai_followers_var = tk.BooleanVar(value=prefs.ai_followers)
        self.ai_friends_var = tk.BooleanVar(value=prefs.ai_friends)
        self.ai_private_var = tk.BooleanVar(value=prefs.ai_private)
        self.content_summary_var = tk.StringVar()
        self.login_var = tk.StringVar()
        self._logged_in_uid = ""
        self._logged_in_name = ""
        self.status_var = tk.StringVar(value="就绪")
        self.progress_detail_var = tk.StringVar(value="登录后可抓取微博，也可以直接打开离线缓存。")
        self.activity_status_var = tk.StringVar(value="")
        self.range_hint_var = tk.StringVar()
        self.logs_visible = False
        self._compact_geometry: tuple[int, int, int, int] | None = None
        self._poll_after_id: str | None = None
        self._update_after_id: str | None = None
        self._activity_after_id: str | None = None
        self._activity_started_at: float | None = None
        self._activity_read_count = 0
        self._activity_timer_running = False
        self._pending_export_request: ExportRequest | None = None
        self._update_check_started = False
        self._reporting_callback_error = False

        self._configure_style()
        self._build_ui()
        self._refresh_login_status()
        if self.tasks.state is TaskState.READY:
            self.progress_detail_var.set("已保存登录信息。填写目标账号即可导出。")
        self._update_range_controls()
        self._update_content_controls()
        self.update_idletasks()
        compact_height = _compact_window_height(
            self._px(DEFAULT_COMPACT_HEIGHT),
            self.winfo_reqheight(),
        )
        self._place_initial_window(compact_height)
        self._poll_after_id = self.after(100, self._poll_events)
        self._update_after_id = self.after(500, self._start_update_check)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # -------------------- UI --------------------

    def _px(self, design_pixels: int) -> int:
        return round(design_pixels * self.ui_scale)

    def _configure_style(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        ink, muted = "#18343b", "#526872"
        teal, border = "#087571", "#ccd9dd"
        shell, white = "#f3f6f7", "#ffffff"
        face = "Microsoft YaHei UI"
        self.configure(background=shell)
        self.option_add("*TEntry.font", (face, 10))
        style.configure(".", font=(face, 10), foreground=ink, background=white)
        style.configure("TFrame", background=white)
        style.configure("Shell.TFrame", background=shell)
        style.configure("Card.TFrame", background=white, relief="flat")
        style.configure("Rule.TFrame", background="#e1e9ec")
        style.configure("TLabel", background=white, foreground=ink)
        style.configure("Hero.TLabel", font=("Segoe UI", 19, "bold"), background=shell)
        style.configure("Sub.TLabel", font=(face, 9), foreground=muted, background=shell)
        style.configure("Version.TLabel", font=("Segoe UI", 9), foreground=muted, background=shell)
        style.configure("Section.TLabel", font=(face, 10, "bold"))
        style.configure("DialogTitle.TLabel", font=(face, 14, "bold"))
        style.configure("Status.TLabel", font=(face, 10, "bold"), foreground=teal)
        style.configure("Muted.TLabel", foreground=muted, font=(face, 9))
        style.configure("Hint.TLabel", foreground=muted, background=shell, font=(face, 9))
        style.configure("Warning.TLabel", foreground="#9a481c", font=(face, 9))
        style.configure("Update.TLabel", foreground=teal, background=shell, font=(face, 9, "underline"))

        style.configure(
            "TEntry", fieldbackground=white, bordercolor=border, lightcolor=white,
            darkcolor=white, padding=self._px(5), insertcolor=ink,
        )
        style.map(
            "TEntry", bordercolor=[("focus", teal)], fieldbackground=[("disabled", shell)],
            foreground=[("disabled", "#687b83")],
        )
        for kind in ("TCheckbutton", "TRadiobutton"):
            style.configure(kind, background=white, indicatorbackground=white, padding=self._px(2))
            if "vista" in style.theme_names():
                # Keep the Windows check mark and its disabled/selected states.
                indicator = kind[1:] + ".indicator"
                native = "Native." + indicator
                style.element_create(native, "from", "vista", indicator)
                layout = style.layout(kind)
                layout[0][1]["children"][0] = (native, {"side": "left"})
                style.layout(kind, layout)
            style.map(
                kind, background=[("active", white)], foreground=[("disabled", "#809099")],
                indicatorbackground=[("disabled", "#e3eaed"), ("selected", teal)],
                indicatorforeground=[("selected", white)], bordercolor=[("active", teal)],
            )
        for name, primary in (
            ("Quiet.TButton", False), ("Primary.TButton", True),
        ):
            bg = teal if primary else white
            hover = "#05605e" if primary else "#edf6f6"
            pressed = "#064d4d" if primary else "#d9eeed"
            style.configure(
                name, width=0, relief="raised", borderwidth=1, bordercolor=teal if primary else border,
                font=(face, 10, "bold") if primary else (face, 10),
                foreground=white if primary else ink, focuscolor=white if primary else teal,
                padding=(self._px(15 if primary else 11), self._px(6)),
                **{key: bg for key in ("background", "lightcolor", "darkcolor")},
            )
            fill = [("disabled", "#eef2f3"), ("pressed", pressed), ("active", hover)]
            style.map(
                name, background=fill, lightcolor=fill, darkcolor=fill,
                bordercolor=[("disabled", "#dde6e8"), ("focus", teal), ("active", teal)],
                foreground=[("disabled", "#829198")],
            )
        style.configure("Treeview", rowheight=self._px(30), fieldbackground=white, bordercolor=border)
        style.map("Treeview", background=[("selected", "#dff2f1")], foreground=[("selected", "#095755")])
        style.configure("Treeview.Heading", font=(face, 9, "bold"), padding=self._px(6), background=shell)
        style.configure("Vertical.TScrollbar", arrowsize=self._px(12), troughcolor=shell)

    def _build_ui(self):
        self.root_frame = ttk.Frame(self, style="Shell.TFrame", padding=(22, 16, 22, 16))
        self.root_frame.pack(fill="both", expand=True)

        hero = ttk.Frame(self.root_frame, style="Shell.TFrame")
        hero.pack(fill="x", pady=(0, 15))
        if self._app_icon_image is not None:
            ratio = max(1, round(self._app_icon_image.width() / self._px(45)))
            self._header_icon = self._app_icon_image.subsample(ratio)
            ttk.Label(hero, image=self._header_icon, style="Sub.TLabel").pack(side="left", padx=(0, 12))

        self.image_backup_btn = ttk.Button(
            hero, text="图片备份…", style="Quiet.TButton", command=lambda: open_image_window(self),
        )
        self.image_backup_btn.pack(side="right")
        self.offline_tools_btn = ttk.Button(
            hero, text="离线缓存…", style="Quiet.TButton", command=lambda: OfflineWindow(self),
        )
        self.offline_tools_btn.pack(side="right", padx=(0, 8))

        heading = ttk.Frame(hero, style="Shell.TFrame")
        heading.pack(side="left", fill="x", expand=True)
        title = ttk.Frame(heading, style="Shell.TFrame")
        title.pack(fill="x")
        ttk.Label(title, text=APP_TITLE, style="Hero.TLabel").pack(side="left")
        ttk.Label(title, text=f"v{VERSION_DISPLAY}", style="Version.TLabel").pack(
            side="left", padx=(10, 0), pady=(6, 0)
        )
        self.update_notice_label = ttk.Label(
            title, text="", style="Update.TLabel", cursor="hand2", takefocus=True,
        )

        def open_release_page(_event=None):
            if not launch_official_release_page():
                messagebox.showerror(
                    "无法打开", "Windows 无法打开官方发布页面，请手动访问：\n" + GITHUB_LATEST_RELEASE_PAGE,
                    parent=self,
                )

        for seq in ("<Button-1>", "<Return>", "<space>"):
            self.update_notice_label.bind(seq, open_release_page)
        ttk.Label(heading, text=APP_SUBTITLE, style="Sub.TLabel").pack(anchor="w")

        self.footer_frame = ttk.Frame(self.root_frame, style="Shell.TFrame")
        self.footer_frame.pack(side="bottom", fill="x")
        self.settings_area = ScrollableBody(self.root_frame)
        self.settings_area.pack(fill="both", expand=True)
        self._build_account_rows()
        self._build_range_row()
        self._build_output_rows()
        self._build_footer()
        _scale_layout(self, self.ui_scale)

    def _form_row(self, title):
        form = self.settings_area.content
        if form.winfo_children():
            ttk.Frame(form, height=1, style="Rule.TFrame").pack(fill="x", padx=16)
        row = ttk.Frame(form, padding=(16, 12))
        row.pack(fill="x")
        ttk.Label(row, text=title, style="Section.TLabel", width=10).pack(
            side="left", anchor="n", pady=(5, 0)
        )
        fields = ttk.Frame(row)
        fields.pack(side="left", fill="x", expand=True)
        return fields

    def _build_account_rows(self):
        account = self._form_row("登录账号")
        self.clear_login_btn = ttk.Button(
            account, text="清除登录信息", style="Quiet.TButton", command=self.clear_login,
        )
        self.clear_login_btn.pack(side="right")
        self.login_btn = ttk.Button(
            account, text="扫码登录 / 更新", style="Quiet.TButton", command=self.start_login,
        )
        self.login_btn.pack(side="right", padx=(0, 8))
        self.my_account_btn = ttk.Button(
            account, text="填入我的账号", style="Quiet.TButton", command=self.identify_and_fill_my_account,
        )
        self.my_account_btn.pack(side="right", padx=(0, 8))
        ttk.Label(account, textvariable=self.login_var, wraplength=235, justify="left").pack(
            side="left", fill="x", expand=True, padx=(0, 6)
        )

        target = self._form_row("目标账号")
        self.uid_entry = ttk.Entry(target, textvariable=self.uid_var)
        self.uid_entry.pack(fill="x")
        self.uid_entry.bind("<Return>", lambda _event: self.start_export(trial=False))
        ttk.Label(
            target, text="输入数字 UID，或粘贴微博主页链接。支持昵称和个性域名。", style="Muted.TLabel",
        ).pack(anchor="w", pady=(5, 0))

    def _build_range_row(self):
        fields = self._form_row("导出范围")
        row = ttk.Frame(fields)
        row.pack(fill="x")
        self.range_buttons = []

        def choice(text, mode):
            button = ttk.Radiobutton(
                row, text=text, variable=self.range_mode_var, value=mode.value,
                command=lambda: self._select_range_mode(mode),
            )
            button.pack(side="left", padx=(18 if self.range_buttons else 0, 0))
            self.range_buttons.append(button)

        def field(mode, variable, width, suffix):
            entry = ttk.Entry(row, width=width, textvariable=variable)
            entry.pack(side="left", padx=(6, 5))
            entry.bind(
                "<Button-1>", lambda _event: self._select_range_mode(mode)
                if self.range_mode_var.get() != mode.value else None,
            )
            entry.bind("<Return>", lambda _event: self.start_export(trial=False))
            label = ttk.Label(row, text=suffix)
            label.pack(side="left")
            return entry, label

        choice("全量快照", RangeMode.ALL)
        choice("最近", RangeMode.RECENT)
        self.recent_entry, self.recent_suffix_label = field(RangeMode.RECENT, self.recent_count_var, 7, "条")
        choice("从", RangeMode.SINCE)
        self.since_entry, self.since_suffix_label = field(
            RangeMode.SINCE, self.since_date_var, 12, "起（YYYY-MM-DD）",
        )
        ttk.Label(fields, textvariable=self.range_hint_var, style="Muted.TLabel", wraplength=560).pack(
            anchor="w", pady=(5, 0)
        )

    def _build_output_rows(self):
        fields = self._form_row("导出内容")
        presets = ttk.Frame(fields)
        presets.pack(fill="x")
        self.custom_settings_btn = ttk.Button(
            presets, text="自定义设置…", style="Quiet.TButton", command=self._open_custom_settings,
        )
        self.custom_settings_btn.pack(side="right")

        def choices(row, pairs):
            buttons = []
            for text, variable in pairs:
                button = ttk.Checkbutton(row, text=text, variable=variable, command=self._update_content_controls)
                button.pack(side="left", padx=(0, 16))
                buttons.append(button)
            return buttons

        self.output_buttons = choices(presets, (
            ("AI 分析版", self.ai_output_var),
            ("完整归档", self.full_output_var),
            ("自定义导出", self.custom_output_var),
        ))
        scope = ttk.Frame(fields)
        scope.pack(fill="x", pady=(9, 0))
        ttk.Label(scope, text="AI 分析版默认仅含公开微博，可另选", style="Muted.TLabel").pack(side="left", padx=(0, 10))
        self.ai_visibility_buttons = choices(scope, (
            ("粉丝可见", self.ai_followers_var),
            ("好友圈", self.ai_friends_var),
            ("仅自己可见", self.ai_private_var),
        ))
        self.visibility_warning = ttk.Label(
            fields, style="Warning.TLabel", wraplength=560,
        )
        self.output_hint = ttk.Label(
            fields, textvariable=self.content_summary_var, style="Muted.TLabel", wraplength=560,
            justify="left",
        )
        self.output_hint.pack(anchor="w", pady=(6, 0))

        output = self._form_row("保存位置")
        self.output_choose_btn = ttk.Button(
            output, text="选择文件夹", style="Quiet.TButton", command=self.choose_output,
        )
        self.output_choose_btn.pack(side="right", padx=(8, 0))
        self.output_entry = ttk.Entry(output, textvariable=self.output_var)
        self.output_entry.pack(side="left", fill="x", expand=True)

    def _build_footer(self):
        actions = ttk.Frame(self.footer_frame, style="Shell.TFrame")
        actions.pack(fill="x", pady=(12, 12))
        self.trial_btn = ttk.Button(
            actions, text="测试导出", style="Quiet.TButton",
            command=lambda: self.start_export(trial=True),
        )
        self.trial_btn.pack(side="left")
        self.trial_hint_label = ttk.Label(
            actions, text=f"快速验证 · 最近 {TEST_EXPORT_LIMIT} 条", style="Hint.TLabel",
        )
        self.trial_hint_label.pack(side="left", padx=(10, 0))
        self.export_btn = ttk.Button(
            actions, text="开始导出 →", style="Primary.TButton",
            command=lambda: self.start_export(trial=False),
        )
        self.export_btn.pack(side="right")
        self.stop_btn = ttk.Button(
            actions, text="停止", style="Quiet.TButton", command=self.stop_current, state="disabled",
        )
        self.stop_btn.pack(side="right", padx=(0, 8))

        status = ttk.Frame(self.footer_frame, padding=(16, 11))
        status.pack(fill="x")
        self.details_btn = ttk.Button(
            status, text="运行详情 ›", style="Quiet.TButton", command=self.toggle_logs,
        )
        self.details_btn.pack(side="right", padx=(12, 0))
        left = ttk.Frame(status)
        left.pack(side="left", fill="x", expand=True)
        top = ttk.Frame(left)
        top.pack(fill="x")
        ttk.Label(top, textvariable=self.status_var, style="Status.TLabel").pack(side="left")
        self.activity_row = ttk.Frame(left)
        self.activity = ActivityIndicator(self.activity_row)
        self.activity.pack(side="left")
        self.activity_status_label = ttk.Label(
            self.activity_row, textvariable=self.activity_status_var, style="Muted.TLabel",
        )
        self.activity_status_label.pack(side="left", padx=(12, 0))
        ttk.Label(
            left, textvariable=self.progress_detail_var, style="Muted.TLabel", wraplength=555, justify="left",
        ).pack(anchor="w", pady=(3, 0))

        self.log_frame = ttk.Frame(self.root_frame)
        self.log_text = tk.Text(
            self.log_frame, height=10, wrap="word", font=("Consolas", 9),
            state="disabled", relief="flat", foreground="#29434a", padx=10, pady=6,
        )
        scroll = ttk.Scrollbar(self.log_frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

    def _place_initial_window(self, wanted_height: int) -> None:
        """Fit the first window into the current monitor's usable area."""
        left, top, right, bottom = self._current_monitor_work_area()
        usable_height = max(1, bottom - top - self._px(WINDOW_FRAME_ALLOWANCE))
        height = min(wanted_height, usable_height)
        width = min(self._px(DEFAULT_WINDOW_WIDTH), max(1, right - left))
        self.minsize(
            min(self._px(780), width),
            min(self._px(MIN_WINDOW_HEIGHT), height),
        )
        x = left + (right - left - width) // 2
        y = top + (usable_height - height) // 2
        self.geometry(_geometry_spec(width, height, x, y))

    def toggle_logs(self, force: bool | None = None):
        target = (not self.logs_visible) if force is None else force
        if target == self.logs_visible:
            return
        self.logs_visible = target
        if target:
            self.update_idletasks()
            self._compact_geometry = (
                self.winfo_width(),
                self.winfo_height(),
                self.winfo_x(),
                self.winfo_y(),
            )
            self.settings_area.pack_configure(expand=False)
            self.log_frame.pack(
                side="bottom",
                fill="both",
                expand=True,
                pady=(self._px(10), 0),
                before=self.footer_frame,
            )
            self.details_btn.configure(text="运行详情 ⌄")
            self.update_idletasks()

            width, compact_height, x, y = self._compact_geometry
            requested_height = max(
                self.winfo_reqheight(),
                compact_height + self.log_frame.winfo_reqheight() + self._px(10),
            )
            _, work_top, _, work_bottom = self._current_monitor_work_area()
            height, y = _fit_expanded_height(
                compact_height,
                requested_height,
                y,
                work_top,
                work_bottom - self._px(WINDOW_FRAME_ALLOWANCE),
            )
            self.geometry(_geometry_spec(width, height, x, y))
        else:
            self.log_frame.pack_forget()
            self.settings_area.pack_configure(expand=True)
            self.details_btn.configure(text="运行详情 ›")
            if self._compact_geometry is not None:
                width, height, x, y = self._compact_geometry
                self.geometry(_geometry_spec(width, height, x, y))
                self._compact_geometry = None

    def _current_monitor_work_area(self) -> tuple[int, int, int, int]:
        if os.name == "nt":
            try:
                import ctypes
                from ctypes import wintypes

                class MonitorInfo(ctypes.Structure):
                    _fields_ = (
                        ("cbSize", wintypes.DWORD),
                        ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD),
                    )

                user32 = ctypes.windll.user32
                user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
                user32.MonitorFromWindow.restype = wintypes.HANDLE
                user32.GetMonitorInfoW.argtypes = (
                    wintypes.HANDLE,
                    ctypes.POINTER(MonitorInfo),
                )
                user32.GetMonitorInfoW.restype = wintypes.BOOL

                monitor = user32.MonitorFromWindow(self.winfo_id(), 2)
                info = MonitorInfo()
                info.cbSize = ctypes.sizeof(info)
                if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                    work = info.rcWork
                    return work.left, work.top, work.right, work.bottom
            except (AttributeError, OSError, TypeError, tk.TclError):
                pass

        left = self.winfo_vrootx()
        top = self.winfo_vrooty()
        return (
            left,
            top,
            left + self.winfo_vrootwidth(),
            top + self.winfo_vrootheight(),
        )

    def _center_child_window(
        self,
        child: tk.Toplevel,
        *,
        minimum_width: int = 0,
        minimum_height: int = 0,
    ) -> None:
        self.update_idletasks()
        if not getattr(child, "_layout_scaled", False):
            child._layout_scaled = True
            _scale_layout(child, self.ui_scale)
        child.update_idletasks()
        work_left, work_top, work_right, work_bottom = self._current_monitor_work_area()
        width, height, x, y = _centered_child_geometry(
            child.master.winfo_rootx(),
            child.master.winfo_rooty(),
            child.master.winfo_width(),
            child.master.winfo_height(),
            max(self._px(minimum_width), child.winfo_reqwidth()),
            max(self._px(minimum_height), child.winfo_reqheight()),
            work_left,
            work_top,
            work_right,
            work_bottom - self._px(WINDOW_FRAME_ALLOWANCE),
        )
        child.geometry(_geometry_spec(width, height, x, y))
        child.deiconify()

    def _select_range_mode(self, mode: RangeMode) -> None:
        if self.tasks.state in (
            TaskState.AUTHENTICATING,
            TaskState.FETCHING,
            TaskState.EXPORTING,
        ):
            return
        self.range_mode_var.set(mode.value)
        self._update_range_controls()
        if mode is RangeMode.RECENT:
            self.recent_entry.focus_set()
        elif mode is RangeMode.SINCE:
            self.since_entry.focus_set()

    def _update_range_controls(self):
        mode = self.range_mode_var.get()
        self.recent_entry.configure(
            state="normal" if mode == RangeMode.RECENT.value else "disabled"
        )
        self.since_entry.configure(
            state="normal" if mode == RangeMode.SINCE.value else "disabled"
        )
        if mode == RangeMode.ALL.value:
            self.range_hint_var.set("保存当前登录账号可以访问的全部微博。")
        elif mode == RangeMode.RECENT.value:
            self.range_hint_var.set("从最新微博开始，达到指定条数后停止。")
        else:
            self.range_hint_var.set("包含起始日当天的微博。置顶的旧微博不会提前结束抓取。")

    def _update_content_controls(self):
        ai = self.ai_output_var.get()
        custom = self.custom_output_var.get()
        full = self.full_output_var.get()
        hints = []
        restricted = []
        if ai and len(self._ai_visibility().included_states) > 1:
            restricted.append("AI 分析版")
        if custom and self.custom_options.layout is ExportLayout.AI and (
            not self.custom_filter.visibility_filter_enabled
            or self.custom_filter.visibilities != {VisibilityState.PUBLIC}
        ):
            restricted.append("自定义 AI 排版")
        if restricted:
            self.visibility_warning.configure(text="、".join(restricted) + "可能包含非公开微博，分享前请检查。")
            self.visibility_warning.pack(anchor="w", before=self.output_hint, pady=(self._px(5), 0))
        else:
            self.visibility_warning.pack_forget()
        if custom:
            hints.append(f"自定义 · {options_summary(self.custom_options)} · {filter_summary(self.custom_filter)}")
        elif full:
            hints.append("完整归档保留本次获取的全部记录，不受 AI 范围影响。")
        elif ai:
            hints.append("AI 分析版会分别标记本人文字、转发链和转发原文。")
        if not hints:
            hints.append("请至少选择一种输出。")
        self.content_summary_var.set("\n".join(hints))
        self.output_hint.configure(style="Muted.TLabel" if ai or full or custom else "Warning.TLabel")

        running = self.tasks.state in (
            TaskState.AUTHENTICATING, TaskState.FETCHING, TaskState.EXPORTING,
        )
        self.custom_settings_btn.configure(state="normal" if custom and not running else "disabled")
        for button in self.ai_visibility_buttons:
            button.configure(state="normal" if ai and not running else "disabled")

    def _open_custom_settings(self):
        current = self.custom_options
        current_filter = self.custom_filter
        win = tk.Toplevel(self)
        win.withdraw()
        win.title("自定义导出内容")
        win.transient(self)
        win.resizable(False, False)

        outer = ttk.Frame(win, padding=18)
        outer.pack(fill="both", expand=True)

        actions = ttk.Frame(outer)
        actions.pack(side="bottom", fill="x", pady=(16, 0))

        form = ScrollableBody(outer)
        form.pack(fill="both", expand=True)
        body = form.content

        layout_var = tk.StringVar(value=current.layout.value)
        source_var = tk.BooleanVar(value=current.include_source)
        location_var = tk.BooleanVar(value=current.include_location)
        engagement_var = tk.BooleanVar(value=current.include_engagement)
        date_var = tk.StringVar(value=current.date_format.value)
        original_var = tk.BooleanVar(value=current_filter.include_original)
        repost_var = tk.BooleanVar(value=current_filter.include_reposts)
        visibility_enabled_var = tk.BooleanVar(
            value=current_filter.visibility_filter_enabled
        )
        visibility_vars = {
            state: tk.BooleanVar(value=state in current_filter.visibilities)
            for state in (
                VisibilityState.PUBLIC,
                VisibilityState.FOLLOWERS,
                VisibilityState.FRIENDS,
                VisibilityState.PRIVATE,
                VisibilityState.UNKNOWN,
            )
        }
        filter_start_var = tk.StringVar(
            value=current_filter.start_date.isoformat() if current_filter.start_date else ""
        )
        filter_end_var = tk.StringVar(
            value=current_filter.end_date.isoformat() if current_filter.end_date else ""
        )

        top = ttk.Frame(body)
        top.pack(fill="x")
        layout = ttk.Frame(top)
        layout.pack(side="left", fill="x", expand=True)
        ttk.Label(layout, text="排版", style="Section.TLabel").pack(anchor="w")
        layout_row = ttk.Frame(layout)
        layout_row.pack(fill="x", pady=(4, 0))
        for label, value in (("完整", ExportLayout.FULL), ("AI 分析版", ExportLayout.AI)):
            ttk.Radiobutton(layout_row, text=label, variable=layout_var, value=value.value).pack(
                side="left", padx=(0, 16)
            )

        types = ttk.Frame(top)
        types.pack(side="left", fill="x", expand=True)
        ttk.Label(types, text="内容类型", style="Section.TLabel").pack(anchor="w")
        type_row = ttk.Frame(types)
        type_row.pack(fill="x", pady=(4, 0))
        ttk.Checkbutton(type_row, text="原创", variable=original_var).pack(side="left")
        ttk.Checkbutton(type_row, text="转发", variable=repost_var).pack(side="left", padx=(16, 0))

        ttk.Frame(body, height=1, style="Rule.TFrame").pack(fill="x", pady=(12, 10))
        visibility_enable = ttk.Checkbutton(body, text="按可见范围筛选", variable=visibility_enabled_var)
        visibility_enable.pack(anchor="w")
        visibility_row = ttk.Frame(body)
        visibility_row.pack(fill="x", pady=(4, 0))
        visibility_buttons = []
        for state, text in (
            (VisibilityState.PUBLIC, "公开"),
            (VisibilityState.FOLLOWERS, "粉丝可见"),
            (VisibilityState.FRIENDS, "好友圈"),
            (VisibilityState.PRIVATE, "仅自己可见"),
            (VisibilityState.UNKNOWN, "未知"),
        ):
            button = ttk.Checkbutton(
                visibility_row,
                text=text,
                variable=visibility_vars[state],
            )
            button.pack(side="left", padx=(0, 12))
            visibility_buttons.append(button)

        def update_visibility_controls():
            state = "normal" if visibility_enabled_var.get() else "disabled"
            for button in visibility_buttons:
                button.configure(state=state)

        visibility_enable.configure(command=update_visibility_controls)
        update_visibility_controls()
        ttk.Label(
            body, text="自定义筛选独立生效。未勾选时，各种排版都保留全部可见范围。",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(4, 0))

        ttk.Label(body, text="关键词（可选）", style="Section.TLabel").pack(
            anchor="w", pady=(12, 0)
        )
        keyword_text = tk.Text(
            body,
            height=2,
            width=52,
            wrap="word",
            font=("Microsoft YaHei UI", 9),
            relief="flat",
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=ttk.Style(win).lookup("TEntry", "bordercolor"),
            highlightcolor=ttk.Style(win).lookup("TEntry", "bordercolor", ("focus",)),
            padx=self._px(6), pady=self._px(4),
        )
        keyword_text.pack(fill="x", pady=(4, 0))
        keyword_text.insert("1.0", "，".join(current_filter.keywords))
        ttk.Label(
            body,
            text="可输入 #话题#，多个关键词用中英文逗号或换行分隔。",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(4, 0))

        ttk.Label(body, text="日期范围（可选）", style="Section.TLabel").pack(
            anchor="w", pady=(12, 0)
        )
        filter_date_row = ttk.Frame(body)
        filter_date_row.pack(fill="x", pady=(4, 0))
        ttk.Label(filter_date_row, text="开始").pack(side="left")
        ttk.Entry(
            filter_date_row,
            width=12,
            textvariable=filter_start_var,
        ).pack(side="left", padx=(6, 14))
        ttk.Label(filter_date_row, text="结束").pack(side="left")
        ttk.Entry(
            filter_date_row,
            width=12,
            textvariable=filter_end_var,
        ).pack(side="left", padx=(6, 0))
        ttk.Label(
            body,
            text="格式 YYYY-MM-DD，留空不限。仅筛选已获取的记录。",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(4, 0))

        ttk.Frame(body, height=1, style="Rule.TFrame").pack(fill="x", pady=(12, 10))
        ttk.Label(body, text="附加信息", style="Section.TLabel").pack(anchor="w")
        metadata = ttk.Frame(body)
        metadata.pack(fill="x", pady=(4, 0))
        for label, variable in (
            ("来源 / 设备", source_var), ("发布位置", location_var), ("转发 / 评论 / 点赞数量", engagement_var),
        ):
            ttk.Checkbutton(metadata, text=label, variable=variable).pack(side="left", padx=(0, 12))

        ttk.Label(body, text="日期格式", style="Section.TLabel").pack(anchor="w", pady=(12, 0))
        date_row = ttk.Frame(body)
        date_row.pack(fill="x", pady=(4, 0))
        for label, value in (("YYYY-MM-DD HH:mm", DateFormat.DATE_TIME_MINUTE), ("YYYY-MM-DD", DateFormat.DATE_ONLY)):
            ttk.Radiobutton(date_row, text=label, variable=date_var, value=value.value).pack(
                side="left", padx=(0, 18)
            )

        def save():
            def optional_date(raw: str, label: str) -> date | None:
                value = raw.strip()
                if not value:
                    return None
                try:
                    return date.fromisoformat(value)
                except ValueError as exc:
                    raise ValueError(f"{label}请按 YYYY-MM-DD 填写。") from exc

            try:
                custom_options = ExportOptions(
                    layout=ExportLayout(layout_var.get()),
                    include_source=source_var.get(),
                    include_location=location_var.get(),
                    include_engagement=engagement_var.get(),
                    date_format=DateFormat(date_var.get()),
                )
                custom_filter = CustomFilterOptions(
                    include_original=original_var.get(),
                    include_reposts=repost_var.get(),
                    keywords=parse_filter_terms(keyword_text.get("1.0", "end")),
                    start_date=optional_date(filter_start_var.get(), "开始日期"),
                    end_date=optional_date(filter_end_var.get(), "结束日期"),
                    visibility_filter_enabled=visibility_enabled_var.get(),
                    visibilities=frozenset(
                        state
                        for state, variable in visibility_vars.items()
                        if variable.get()
                    ),
                )
            except (TypeError, ValueError) as exc:
                messagebox.showwarning("自定义设置有误", str(exc), parent=win)
                return

            self.custom_options = custom_options
            self.custom_filter = custom_filter
            self.custom_output_var.set(True)
            self._update_content_controls()
            self._save_preferences()
            win.destroy()

        ttk.Label(actions, text="始终保留正文和日期。", style="Muted.TLabel").pack(side="left")
        ttk.Button(actions, text="保存设置", style="Primary.TButton", command=save).pack(side="right")
        ttk.Button(actions, text="取消", style="Quiet.TButton", command=win.destroy).pack(
            side="right", padx=(0, 8)
        )
        win.bind("<Escape>", lambda _event: win.destroy(), add="+")
        self._center_child_window(win, minimum_width=500)
        grab_modal(win)

    def _set_running(self, running: bool):
        for widget in (
            self.uid_entry,
            self.output_entry,
            self.output_choose_btn,
            self.recent_entry,
            self.since_entry,
            self.trial_btn,
            self.export_btn,
            self.image_backup_btn,
            self.offline_tools_btn,
            self.login_btn,
            self.my_account_btn,
            self.clear_login_btn,
            *self.range_buttons,
            *self.output_buttons,
        ):
            try:
                widget.configure(state="disabled" if running else "normal")
            except tk.TclError:
                pass

        if not running:
            self._update_range_controls()
        self._update_content_controls()

        self.stop_btn.configure(state="normal" if running else "disabled")
        if running:
            self.activity_row.pack(fill="x", pady=(self._px(6), 0))
            self.activity.start()
        else:
            self.activity_row.pack_forget()
            self.activity.stop()
            self._stop_activity_timer()

    def _start_activity_timer(self) -> None:
        if self._activity_timer_running:
            return
        self._activity_started_at = time.monotonic()
        self._activity_read_count = 0
        self._activity_timer_running = True
        self._render_activity_status()
        self._schedule_activity_timer()

    def _schedule_activity_timer(self) -> None:
        if self._activity_timer_running and self._activity_after_id is None:
            self._activity_after_id = self.after(500, self._activity_timer_tick)

    def _activity_timer_tick(self) -> None:
        self._activity_after_id = None
        if not self._activity_timer_running:
            return
        try:
            self._render_activity_status()
            self._schedule_activity_timer()
        except tk.TclError:
            self._activity_timer_running = False
            self._activity_after_id = None

    def _render_activity_status(self) -> None:
        if self._activity_started_at is None:
            return
        elapsed = time.monotonic() - self._activity_started_at
        self.activity_status_var.set(
            activity_status_text(self._activity_read_count, elapsed)
        )

    def _set_activity_read_count(self, count: object) -> None:
        if self._activity_started_at is None:
            return
        try:
            value = max(0, int(count))
        except (TypeError, ValueError):
            return
        self._activity_read_count = max(self._activity_read_count, value)
        self._render_activity_status()

    def _stop_activity_timer(self) -> None:
        if self._activity_started_at is not None:
            self._render_activity_status()
        self._activity_timer_running = False
        after_id, self._activity_after_id = self._activity_after_id, None
        if after_id is not None:
            try:
                self.after_cancel(after_id)
            except tk.TclError:
                pass

    # -------------------- Event channel --------------------

    def _start_update_check(self) -> None:
        self._update_after_id = None
        if self._update_check_started:
            return
        self._update_check_started = True
        threading.Thread(
            target=self._update_check_worker,
            daemon=True,
        ).start()

    def _update_check_worker(self) -> None:
        latest = find_newer_github_version(VERSION_DISPLAY)
        if latest is not None:
            self.events.put((None, "update_available", latest))

    def _emit(self, generation: int, kind: str, payload=None):
        self.events.put((generation, kind, payload))

    def _worker_log(self, generation: int, text: object):
        self._emit(generation, "log", redact_text(text))

    def _append_log(self, text: str):
        if text and not text.endswith("\n"):
            text += "\n"
        self.log_text.configure(state="normal")
        self.log_text.insert("end", text)
        # Tk reports a phantom trailing line, so subtract it before counting.
        lines = int(self.log_text.index("end-1c").split(".")[0]) - 1
        excess = lines - MAX_LOG_LINES
        if excess > 0:
            self.log_text.delete("1.0", f"{excess + 1}.0")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _poll_events(self):
        if self._poll_after_id is not None:
            try:
                self.after_cancel(self._poll_after_id)
            except tk.TclError:
                pass
            self._poll_after_id = None
        try:
            while True:
                generation, kind, payload = self.events.get_nowait()

                if kind == "update_available":
                    self.update_notice_label.configure(text=f"发现新版本 {payload}")
                    self.update_notice_label.pack(side="left", padx=(self._px(10), 0))
                    continue

                # The central invariant: stale worker generations cannot mutate UI.
                if not self.tasks.accepts(generation):
                    continue

                if kind == "log":
                    self._append_log(payload)

                elif kind == "status":
                    self.status_var.set(payload)

                elif kind == "progress":
                    message, data = payload
                    self.progress_detail_var.set(message)
                    if data and data.get("posts") is not None:
                        self._set_activity_read_count(data["posts"])
                        count_label = data.get("count_label") or "条"
                        bits = [f"{data['posts']:,} {count_label}"]
                        if data.get("page"):
                            bits.append(f"{data['page']} 页")
                        if data.get("frontier"):
                            try:
                                d = datetime.fromisoformat(data["frontier"])
                                bits.append(f"推进至 {d:%Y-%m-%d}")
                            except Exception:
                                pass
                        self.status_var.set("正在读取 · " + " · ".join(bits))

                elif kind == "qr_matrix":
                    self._draw_qr(payload)
                    if getattr(self, "qr_refresh_btn", None) is not None:
                        try:
                            self.qr_refresh_btn.configure(state="disabled")
                        except tk.TclError:
                            pass

                elif kind == "qr_status":
                    self.qr_status_var.set(payload)

                elif kind == "qr_expired":
                    self.tasks.terminal(generation, TaskState.ERROR)
                    self._set_running(False)
                    self.activity_status_var.set("")
                    self.status_var.set("二维码已过期")
                    self.progress_detail_var.set(
                        payload or "二维码已过期，请重新获取。"
                    )
                    self.qr_status_var.set("二维码已过期，请点击“重新获取”刷新。")
                    if getattr(self, "qr_refresh_btn", None) is not None:
                        try:
                            self.qr_refresh_btn.configure(state="normal")
                        except tk.TclError:
                            pass
                    self.tasks.transition(
                        TaskState.READY if has_saved_login() else TaskState.IDLE
                    )

                elif kind == "phase_export":
                    self.tasks.transition(TaskState.EXPORTING)
                    self.status_var.set("正在生成归档")
                    self.progress_detail_var.set("正在生成 Markdown 并验证输出…")

                elif kind == "ready":
                    self.tasks.terminal(generation, TaskState.READY)
                    self._close_qr_window()
                    self._set_running(False)
                    account_uid = str((payload or {}).get("uid") or "").strip()
                    account_name = str((payload or {}).get("screen_name") or "").strip()
                    recovery = bool(payload and payload.get("recovery"))
                    if account_uid:
                        self._logged_in_uid = account_uid
                        self._logged_in_name = account_name
                        if not recovery and not self.uid_var.get().strip():
                            self.uid_var.set(account_uid)
                    self._refresh_login_status()
                    self.activity_status_var.set("")
                    pending = self._pending_export_request if recovery else None
                    if pending is not None:
                        self._pending_export_request = None
                        resumed = replace(
                            pending,
                            auth_retry_count=pending.auth_retry_count + 1,
                        )
                        self.status_var.set("正在重新开始")
                        self.progress_detail_var.set(
                            "登录已更新，正在重新开始刚才的导出…"
                        )
                        self._launch_export_request(resumed)
                    else:
                        self.status_var.set("就绪")
                        self.progress_detail_var.set("登录成功，可以开始导出。")
                        messagebox.showinfo("登录成功", "微博登录状态已保存到本机。")

                elif kind == "account_identified":
                    self.tasks.terminal(generation, TaskState.READY)
                    self._set_running(False)
                    self.activity_status_var.set("")
                    account_uid = str((payload or {}).get("uid") or "").strip()
                    account_name = str((payload or {}).get("screen_name") or "").strip()
                    if account_uid:
                        self._logged_in_uid = account_uid
                        self._logged_in_name = account_name
                        self.uid_var.set(account_uid)
                    self._refresh_login_status()
                    self.status_var.set("就绪")
                    desc = (
                        f"{account_name} (UID {account_uid})"
                        if account_name
                        else f"UID {account_uid}"
                    )
                    self.progress_detail_var.set(f"已填入当前登录账号：{desc}")

                elif kind == "account_auth_expired":
                    self.tasks.terminal(generation, TaskState.ERROR)
                    self._stop_activity_timer()
                    self._set_running(False)
                    self._logged_in_uid = ""
                    self._logged_in_name = ""
                    self.login_var.set("○ 登录已过期，请重新扫码")
                    self.status_var.set("登录已过期")
                    self.progress_detail_var.set("当前会话已失效，请重新扫码登录。")
                    messagebox.showwarning(
                        "登录已过期",
                        "微博登录已过期，无法识别当前账号。请重新扫码登录。",
                    )
                    self.tasks.transition(TaskState.READY if has_saved_login() else TaskState.IDLE)

                elif kind == "resolved_uid":
                    resolved_uid = str(payload or "").strip()
                    if resolved_uid:
                        self.uid_var.set(resolved_uid)

                elif kind == "auth_expired":
                    self.tasks.terminal(generation, TaskState.ERROR)
                    self._stop_activity_timer()
                    self._set_running(False)
                    self._pending_export_request = payload
                    self.login_var.set("○ 登录已过期，请重新扫码")
                    self.status_var.set("登录已过期")
                    self.progress_detail_var.set("需要重新扫码；完成后将从头重新导出。")
                    messagebox.showinfo(
                        "登录已过期",
                        "微博登录已过期，需要重新扫码。\n\n"
                        "完成登录后，将自动重新开始刚才的导出。\n"
                        "已读取但尚未完成的内容不会被当作成功结果。",
                    )
                    self.tasks.transition(TaskState.READY)
                    self.start_login(recovery=True)

                elif kind == "auth_retry_failed":
                    self.tasks.terminal(generation, TaskState.ERROR)
                    self._pending_export_request = None
                    self._set_running(False)
                    self.status_var.set("登录更新失败")
                    self.progress_detail_var.set("重新登录后会话仍未被接受；本次导出已停止。")
                    messagebox.showerror(
                        "导出已停止",
                        "重新登录后微博仍未接受当前会话，本次导出已停止。\n"
                        "请稍后再试。",
                    )
                    self.tasks.transition(
                        TaskState.READY if has_saved_login() else TaskState.IDLE
                    )

                elif kind == "done":
                    self.tasks.terminal(generation, TaskState.DONE)
                    self._set_running(False)
                    if payload.get("output_dir"):
                        self.output_var.set(str(payload["output_dir"]))
                    integrity = payload["integrity"]
                    if payload["failures"]:
                        self.status_var.set("导出完成 · 输出提醒")
                        self.progress_detail_var.set(
                            f"已生成 {len(payload['outputs'])} 个文件；"
                            f"{len(payload['failures'])} 个本地输出失败。"
                        )
                    elif integrity.incomplete_records:
                        self.status_var.set("导出完成 · 完整性提醒")
                        self.progress_detail_var.set(
                            "导出已完成；"
                            f"其中 {integrity.incomplete_records:,} 条记录"
                            "含无法验证的历史内容。"
                        )
                    else:
                        self.status_var.set("导出完成")
                        self.progress_detail_var.set("本次导出已完成并写入 Markdown。")
                    self._show_completion(self, payload)
                    self.tasks.transition(TaskState.READY if has_saved_login() else TaskState.IDLE)

                elif kind == "error":
                    self.tasks.terminal(generation, TaskState.ERROR)
                    self._pending_export_request = None
                    self._close_qr_window()
                    self._set_running(False)
                    self.status_var.set("失败")
                    if self._activity_started_at is None:
                        self.activity_status_var.set("")
                    self.progress_detail_var.set(
                        "本次导出未完成，没有生成不完整的成功结果。"
                    )
                    self.toggle_logs(True)
                    friendly, detail_path = payload
                    messagebox.showerror(
                        "任务失败",
                        friendly
                        + "\n\n详细错误日志：\n"
                        + detail_path
                        + "\n\n请不要发送本机保存的登录凭据文件。",
                    )
                    self.tasks.transition(TaskState.READY if has_saved_login() else TaskState.IDLE)

                elif kind == "cancelled":
                    self.tasks.terminal(generation, TaskState.CANCELLED)
                    self._pending_export_request = None
                    self._close_qr_window()
                    self._set_running(False)
                    self.status_var.set("已取消")
                    if self._activity_started_at is None:
                        self.activity_status_var.set("")
                    self.progress_detail_var.set(
                        "任务已取消；未完成内容不会保存为成功归档。"
                    )
                    self.tasks.transition(TaskState.READY if has_saved_login() else TaskState.IDLE)

        except queue.Empty:
            pass
        finally:
            # A failing handler must not end polling: the window would look frozen.
            try:
                self._poll_after_id = self.after(100, self._poll_events)
            except tk.TclError:
                self._poll_after_id = None

    def report_callback_exception(self, exc_type, exc, tb):
        """A windowed build has no console: record callback failures and say so."""
        detail = save_detailed_error("界面回调", exc)
        if self._reporting_callback_error:
            return
        self._reporting_callback_error = True
        try:
            messagebox.showerror(
                "程序内部错误",
                "界面处理出现意外错误，当前任务状态可能不准确，建议重新启动程序。"
                "\n\n详细错误日志：\n" + detail,
            )
        except tk.TclError:
            pass
        finally:
            self._reporting_callback_error = False

    # -------------------- Login --------------------

    def _refresh_login_status(self):
        if has_saved_login():
            if self._logged_in_uid:
                display_name = self._logged_in_name or self._logged_in_uid
                self.login_var.set(f"● 已登录：{display_name} (UID {self._logged_in_uid})")
            else:
                self.login_var.set("● 已保存登录信息")
            if self.tasks.state is TaskState.IDLE:
                self.tasks.transition(TaskState.READY)
        else:
            self._logged_in_uid = ""
            self._logged_in_name = ""
            self.login_var.set("○ 未登录")

    def _open_qr_window(self):
        self._close_qr_window()
        win = tk.Toplevel(self)
        win.withdraw()
        self.qr_window = win
        win.title("扫码登录微博")
        win.resizable(False, False)
        win.transient(self)
        win.protocol("WM_DELETE_WINDOW", self.stop_current)

        ttk.Label(
            win,
            text="请使用微博 App 扫码",
            font=("Microsoft YaHei UI", 15, "bold"),
        ).pack(pady=(18, 6))
        ttk.Label(win, text="微博 App → 我的 → 扫一扫").pack()

        frame = ttk.Frame(win, padding=10)
        frame.pack(pady=(10, 4))
        self.qr_canvas = tk.Canvas(
            frame,
            width=self._px(300),
            height=self._px(300),
            bg="white",
            highlightthickness=1,
            highlightbackground="#cccccc",
        )
        self.qr_canvas.pack()

        self.qr_status_var.set("正在获取二维码…")
        ttk.Label(
            win,
            textvariable=self.qr_status_var,
            wraplength=340,
            justify="center",
        ).pack(pady=(4, 12))
        qr_actions = ttk.Frame(win)
        qr_actions.pack(pady=(0, 8))
        self.qr_refresh_btn = ttk.Button(
            qr_actions,
            text="重新获取",
            style="Primary.TButton",
            state="disabled",
            command=lambda: self.start_login(
                recovery=self._pending_export_request is not None
            ),
        )
        self.qr_refresh_btn.pack(side="left", padx=(0, 8))
        ttk.Button(
            qr_actions,
            text="取消",
            style="Quiet.TButton",
            command=self.stop_current,
        ).pack(side="left")
        win.bind("<Escape>", lambda _event: self.stop_current(), add="+")
        self._center_child_window(win, minimum_width=390, minimum_height=470)
        win.grab_set()

    def _draw_qr(self, matrix):
        canvas = self.qr_canvas
        if canvas is None or not canvas.winfo_exists():
            return

        canvas.delete("all")
        size = len(matrix)
        if not size:
            return

        total = self._px(284)
        cell = max(1, total // size)
        qr_px = cell * size
        offset = (self._px(300) - qr_px) // 2

        for y, row in enumerate(matrix):
            for x, dark in enumerate(row):
                if dark:
                    x1 = offset + x * cell
                    y1 = offset + y * cell
                    canvas.create_rectangle(
                        x1, y1, x1 + cell, y1 + cell,
                        fill="black", outline="black",
                    )

    def _close_qr_window(self):
        win = self.qr_window
        self.qr_window = None
        self.qr_canvas = None
        self.qr_refresh_btn = None
        if win is None:
            return
        try:
            win.grab_release()
        except Exception:
            pass
        try:
            win.destroy()
        except Exception:
            pass

    def start_login(self, *, recovery: bool = False):
        if image_task_active(self):
            messagebox.showinfo("任务正在运行", "图片备份正在运行，请完成或取消后再开始其他微博任务。")
            return
        if not recovery:
            self._pending_export_request = None
        try:
            generation, cancel = self.tasks.start(TaskState.AUTHENTICATING)
        except RuntimeError:
            return

        self._open_qr_window()
        self._stop_activity_timer()
        self._activity_started_at = None
        self._activity_read_count = 0
        self.activity_status_var.set("登录处理中")
        self._set_running(True)
        self.status_var.set("正在登录")
        self.progress_detail_var.set("正在连接微博登录服务…")
        self._append_log("\n=== WEIBO TEXT ARCHIVER QR AUTH ===\n")

        self.worker = threading.Thread(
            target=self._login_worker,
            args=(generation, cancel, recovery),
            daemon=True,
        )
        self.worker.start()

    def _login_worker(
        self,
        generation: int,
        cancel: threading.Event,
        recovery: bool = False,
    ):
        terminal_sent = False
        try:
            self._worker_log(generation, "开始微博二维码登录。")
            opener, jar, qrid, scan_url, csrf_headers = begin_qr_login()
            if cancel.is_set():
                raise Cancelled("任务已取消。")

            self._emit(generation, "qr_matrix", qr_matrix(scan_url))
            self._emit(generation, "qr_status", "等待扫码…")

            cookies = poll_qr_login(
                opener,
                jar,
                qrid,
                csrf_headers,
                cancel,
                lambda s: self._emit(generation, "qr_status", s),
            )
            if cancel.is_set():
                raise Cancelled("任务已取消。")

            legacy_retired = save_cookies(cookies)
            self._worker_log(generation, "扫码登录成功；凭据已保存。")
            if not legacy_retired:
                self._worker_log(
                    generation,
                    f"警告：旧版明文登录文件 {legacy_cookie_file()} 无法清除，请手动删除。",
                )
            account_uid = ""
            account_name = ""
            try:
                identify_client = WeiboClient(
                    cookie_header=load_cookie_header(),
                    cancel_event=cancel,
                )
                account_uid, account_name = identify_client.identify_current_account()
                if account_uid:
                    self._worker_log(
                        generation,
                        f"已识别当前登录账号：{account_name} (UID {account_uid})"
                        if account_name
                        else f"已识别当前登录账号 UID：{account_uid}",
                    )
            except Exception:
                account_uid, account_name = "", ""
            self._emit(
                generation,
                "ready",
                {
                    "recovery": recovery,
                    "uid": account_uid,
                    "screen_name": account_name,
                },
            )
            terminal_sent = True

        except Cancelled:
            self._emit(generation, "cancelled", None)
            terminal_sent = True

        except QrCodeExpired as exc:
            self._worker_log(generation, str(exc))
            self._emit(generation, "qr_expired", str(exc))
            terminal_sent = True

        except Exception as exc:
            detail = save_detailed_error("扫码登录", exc)
            friendly = "微博扫码登录没有完成。\n\n" + redact_text(exc)
            self._emit(generation, "error", (friendly, detail))
            terminal_sent = True

        finally:
            if not terminal_sent and self.tasks.accepts(generation):
                exc = RuntimeError("登录任务异常结束，未产生终态。")
                detail = save_detailed_error("登录终态保护", exc)
                self._emit(generation, "error", (str(exc), detail))

    def identify_and_fill_my_account(self):
        if image_task_active(self):
            messagebox.showinfo("任务正在运行", "图片备份正在运行，请完成或取消后再试。")
            return
        if not has_saved_login():
            messagebox.showwarning("需要登录", "请先扫码登录，再识别当前登录账号。")
            return
        if self._logged_in_uid:
            self.uid_var.set(self._logged_in_uid)
            desc = (
                f"{self._logged_in_name} (UID {self._logged_in_uid})"
                if self._logged_in_name
                else f"UID {self._logged_in_uid}"
            )
            self.progress_detail_var.set(f"已填入当前登录账号：{desc}")
            return
        try:
            generation, cancel = self.tasks.start(TaskState.AUTHENTICATING)
        except RuntimeError:
            messagebox.showinfo("任务正在运行", "已有任务正在运行，请等待完成。")
            return

        self._stop_activity_timer()
        self._activity_started_at = None
        self._activity_read_count = 0
        self.activity_status_var.set("账号识别中")
        self._set_running(True)
        self.status_var.set("正在识别当前登录账号")
        self.progress_detail_var.set("正在查询已保存 Cookie 对应的微博账号…")
        self._append_log("\n=== 识别当前登录账号 ===\n")

        self.worker = threading.Thread(
            target=self._identify_account_worker,
            args=(generation, cancel),
            daemon=True,
        )
        self.worker.start()

    def _identify_account_worker(self, generation: int, cancel: threading.Event):
        terminal_sent = False
        try:
            cookie = load_cookie_header()
            client = WeiboClient(cookie_header=cookie, cancel_event=cancel)
            uid, screen_name = client.identify_current_account()
            self._worker_log(
                generation,
                f"已识别当前登录账号：{screen_name} (UID {uid})"
                if screen_name
                else f"已识别当前登录账号 UID：{uid}",
            )
            self._emit(
                generation,
                "account_identified",
                {"uid": uid, "screen_name": screen_name},
            )
            terminal_sent = True
        except Cancelled:
            self._emit(generation, "cancelled", None)
            terminal_sent = True
        except AuthenticationExpired:
            self._emit(generation, "account_auth_expired", None)
            terminal_sent = True
        except Exception as exc:
            detail = save_detailed_error("识别当前登录账号", exc)
            friendly = "未能识别当前登录账号。\n\n" + redact_text(exc)
            self._emit(generation, "error", (friendly, detail))
            terminal_sent = True
        finally:
            if not terminal_sent and self.tasks.accepts(generation):
                exc = RuntimeError("账号识别任务异常结束，未产生终态。")
                detail = save_detailed_error("账号识别终态保护", exc)
                self._emit(generation, "error", (str(exc), detail))

    def clear_login(self):
        if image_task_active(self):
            messagebox.showinfo("任务正在运行", "请先完成或取消图片备份，再清除登录信息。")
            return
        if not messagebox.askyesno(
            "清除登录信息",
            "删除本工具保存的微博登录状态？\n\n不会影响手机微博或浏览器登录。",
        ):
            return
        try:
            clear_saved_login()
            self._logged_in_uid = ""
            self._logged_in_name = ""
            if self.tasks.state is TaskState.READY:
                self.tasks.transition(TaskState.IDLE)
            self._refresh_login_status()
            messagebox.showinfo("完成", "登录状态已清除。")
        except Exception as exc:
            messagebox.showerror("清除失败", str(exc))

    # -------------------- Export --------------------

    def _selected_range(self, trial: bool) -> FetchRange:
        if trial:
            return parse_fetch_range(RangeMode.TRIAL, trial=True)

        mode = self.range_mode_var.get()
        recent_raw = (
            self.recent_count_var.get() if mode == RangeMode.RECENT.value else ""
        )
        since_raw = (
            self.since_date_var.get() if mode == RangeMode.SINCE.value else ""
        )
        return parse_fetch_range(mode, recent_raw, since_raw)

    def _current_preferences(self) -> UiPreferences:
        raw_output = self.output_var.get().strip()
        if not raw_output or raw_output == str(self.default_output_dir):
            saved_output = None
        else:
            saved_output = raw_output
        since_raw = self.since_date_var.get().strip()
        try:
            since_date = date.fromisoformat(since_raw).isoformat() if since_raw else ""
        except ValueError:
            since_date = ""
        return UiPreferences(
            output_dir=saved_output,
            range_mode=self.range_mode_var.get(),
            recent_count=saved_recent_count(self.recent_count_var.get()),
            since_date=since_date,
            full_output=self.full_output_var.get(),
            ai_output=self.ai_output_var.get(),
            custom_output=self.custom_output_var.get(),
            ai_followers=self.ai_followers_var.get(),
            ai_friends=self.ai_friends_var.get(),
            ai_private=self.ai_private_var.get(),
            custom_options=self.custom_options,
            custom_filter=self.custom_filter,
        )

    def _save_preferences(self) -> None:
        save_ui_settings(self._current_preferences(), self._settings_path)

    def choose_output(self):
        folder = filedialog.askdirectory(
            title="选择 Markdown 保存位置",
            initialdir=self.output_var.get() or str(self.default_output_dir),
        )
        if folder:
            self.output_var.set(folder)
            self._save_preferences()

    def _ai_visibility(self) -> AIVisibilityOptions:
        return AIVisibilityOptions(
            include_followers=self.ai_followers_var.get(),
            include_friends=self.ai_friends_var.get(),
            include_private=self.ai_private_var.get(),
        )

    def _selected_export_selections(self) -> tuple[ExportSelection, ...]:
        return build_export_selections(
            include_full=self.full_output_var.get(),
            include_ai=self.ai_output_var.get(),
            include_custom=self.custom_output_var.get(),
            custom_options=self.custom_options,
            custom_filter=self.custom_filter,
            ai_visibility=self._ai_visibility(),
        )

    def _prepare_target_output_dir(self, *, parent=None) -> tuple[Path, Path | None] | None:
        requested_output_dir = Path(
            self.output_var.get().strip() or self.default_output_dir
        ).expanduser()
        is_default_output = requested_output_dir == self.default_output_dir
        fallback_dir = self.fallback_output_dir if is_default_output else None
        try:
            output_dir = prepare_output_dir(
                requested_output_dir,
                fallback=fallback_dir,
            )
        except OSError as exc:
            messagebox.showerror("保存位置不可用", str(exc), parent=parent)
            return None
        if output_dir != requested_output_dir:
            self.output_var.set(str(output_dir))
            fallback_dir = None
        return output_dir, fallback_dir

    def start_export(self, *, trial: bool):
        if image_task_active(self):
            messagebox.showinfo("任务正在运行", "图片备份正在运行，请完成或取消后再开始其他微博任务。")
            return
        target_value = self.uid_var.get()
        if is_obvious_single_post_url(target_value):
            messagebox.showwarning(
                "需要账号主页",
                "这里需要微博账号的数字 UID 或账号主页链接，\n"
                "不是单条微博链接。",
            )
            return
        uid = extract_uid(target_value)
        target_url: str | None = None
        if not uid:
            if is_weibo_url_without_uid(target_value):
                target_url = target_value.strip()
            else:
                messagebox.showwarning(
                    "请输入 UID",
                    "请输入微博数字 UID，或粘贴微博账号主页链接。",
                )
                return

        if not has_saved_login():
            messagebox.showwarning("需要登录", "本工具不再匿名尝试抓取。请先扫码登录。")
            return

        try:
            fetch_range = self._selected_range(trial)
            export_selections = self._selected_export_selections()
        except ValueError as exc:
            messagebox.showwarning("导出设置有误", str(exc))
            return

        prepared = self._prepare_target_output_dir()
        if prepared is None:
            return
        output_dir, fallback_dir = prepared

        request = ExportRequest(
            uid=uid,
            fetch_range=fetch_range,
            output_dir=output_dir,
            export_selections=export_selections,
            fallback_dir=fallback_dir,
            target_url=target_url,
        )
        self._save_preferences()
        self._launch_export_request(request)

    def _launch_export_request(self, request: ExportRequest) -> None:
        if image_task_active(self):
            return
        try:
            generation, cancel = self.tasks.start(TaskState.FETCHING)
        except RuntimeError:
            return

        if request.uid:
            self.uid_var.set(request.uid)
        self._start_activity_timer()
        self._set_running(True)
        mode_note = "（基于本地缓存增量更新）" if request.incremental_cache_path else ""
        if request.auth_retry_count:
            self.status_var.set("正在重新开始")
            self.progress_detail_var.set("登录已更新，正在重新开始刚才的导出…")
        elif not request.uid and request.target_url:
            self.status_var.set("正在解析账号链接")
            self.progress_detail_var.set(
                f"{request.fetch_range.label()} · 正在从个性主页链接识别 UID…"
            )
        else:
            self.status_var.set("正在读取")
            self.progress_detail_var.set(
                f"{request.fetch_range.label()}{mode_note} · 正在开始读取微博…"
            )
        target_desc = f"UID {request.uid}" if request.uid else (request.target_url or "")
        self._append_log(
            f"\n=== WEIBO TEXT ARCHIVER · {target_desc} · "
            f"{request.fetch_range.label()}{mode_note} ===\n"
        )

        self.worker = threading.Thread(
            target=self._export_worker,
            args=(generation, cancel, request),
            daemon=True,
        )
        self.worker.start()

    def _export_worker(
        self,
        generation: int,
        cancel: threading.Event,
        request: ExportRequest,
    ):
        terminal_sent = False
        output_dir = request.output_dir
        fallback_dir = request.fallback_dir
        try:
            existing_archive: Archive | None = None
            if request.incremental_cache_path is not None:
                existing_archive = load_normalized_archive_file(
                    request.incremental_cache_path
                )

            cookie = load_cookie_header()

            def progress(message: str, data=None):
                self._worker_log(generation, message)
                self._emit(generation, "progress", (message, data or {}))

            client = WeiboClient(
                cookie_header=cookie,
                cancel_event=cancel,
                progress=progress,
            )
            target_uid = request.uid
            if not target_uid and request.target_url:
                target_uid, resolved_name = client.resolve_profile_url(request.target_url)
                self._worker_log(
                    generation,
                    f"已从主页链接识别账号：{resolved_name} (UID {target_uid})"
                    if resolved_name
                    else f"已从主页链接识别 UID：{target_uid}",
                )
                self._emit(generation, "resolved_uid", target_uid)
                if cancel.is_set():
                    raise Cancelled("任务已取消。")

            if (
                existing_archive is not None
                and existing_archive.profile.id != target_uid
            ):
                raise OfflineArchiveError(
                    f"增量更新账号不一致：缓存为 {existing_archive.profile.id}，"
                    f"目标为 {target_uid}。"
                )

            try:
                fetched_archive = client.fetch(target_uid, request.fetch_range)
            finally:
                # Timing and restriction counters matter most when the fetch failed.
                performance = getattr(client, "performance", None)
                if performance is not None:
                    self._worker_log(generation, "\n" + performance.render())

            if cancel.is_set():
                raise Cancelled("任务已取消。")

            if existing_archive is not None:
                archive = merge_incremental_archives(existing_archive, fetched_archive)
                self._worker_log(
                    generation,
                    f"增量拉取完成（新扫 {len(fetched_archive.posts):,} 条）；"
                    f"已与本地缓存合并，共 {len(archive.posts):,} 条微博。",
                )
            else:
                archive = fetched_archive

            def before_commit():
                if cancel.is_set():
                    raise Cancelled("任务已取消。")

            before_commit()
            self._emit(generation, "phase_export", None)
            if archive.fetch_range.mode is RangeMode.TRIAL:
                self._worker_log(generation, "测试导出仅在该账号没有缓存时创建快照，已有缓存会保留。")
            cache_error = None
            try:
                save_normalized_archive(archive, before_commit=before_commit)
            except OSError as exc:
                cache_error = redact_text(exc)
                self._worker_log(generation, f"离线缓存保存失败，继续导出 Markdown：{cache_error}")
            before_commit()

            outputs, failures, output_dir = render_export_selections(
                archive,
                request.export_selections,
                output_dir,
                fallback_dir,
                before_commit=before_commit,
                log_fn=lambda msg: self._worker_log(generation, msg),
            )

            if cache_error is not None:
                failures.insert(0, {"label": "离线缓存", "error": cache_error})
            summary = export_summary(archive, outputs, failures, output_dir)
            self._emit(generation, "done", summary)
            terminal_sent = True

        except AuthenticationExpired:
            if request.auth_retry_count == 0:
                self._emit(generation, "auth_expired", request)
            else:
                self._emit(generation, "auth_retry_failed", None)
            terminal_sent = True

        except Cancelled:
            self._emit(generation, "cancelled", None)
            terminal_sent = True

        except RateLimited as exc:
            detail = save_detailed_error("微博访问限制", exc)
            safe_error = redact_text(exc)
            self._emit(
                generation,
                "error",
                (
                    safe_error
                    + "\n\n本工具不会在这种情况下生成“看起来完整”的导出文件。",
                    detail,
                ),
            )
            terminal_sent = True

        except NetworkError as exc:
            detail = save_detailed_error("网络请求", exc)
            safe_error = redact_text(exc)
            self._emit(
                generation,
                "error",
                (safe_error + "\n\n请检查网络或稍后重试。", detail),
            )
            terminal_sent = True

        except Exception as exc:
            detail = save_detailed_error("导出", exc)
            self._emit(
                generation,
                "error",
                ("导出没有完成。\n\n" + redact_text(exc), detail),
            )
            terminal_sent = True

        finally:
            if not terminal_sent and self.tasks.accepts(generation):
                exc = RuntimeError("导出任务异常结束，未产生终态。")
                detail = save_detailed_error("导出终态保护", exc)
                self._emit(generation, "error", (str(exc), detail))

    def stop_current(self):
        if self.tasks.state not in (
            TaskState.AUTHENTICATING,
            TaskState.FETCHING,
            TaskState.EXPORTING,
        ):
            if self.qr_window is not None:
                self._pending_export_request = None
                self._close_qr_window()
                self.status_var.set("已取消")
                self.progress_detail_var.set(
                    "任务已取消；未完成内容不会保存为成功归档。"
                )
            return

        # Invalidate the current generation immediately. Any later HTTP/worker
        # event is structurally incapable of touching the new UI state.
        draining = [w for w in getattr(self, "_image_text_draining", ()) if w.is_alive()]
        if getattr(self, "worker", None) is not None:
            draining.append(self.worker)
        self._image_text_draining = draining
        self.tasks.cancel()
        self._pending_export_request = None
        self._close_qr_window()
        self._set_running(False)
        self.status_var.set("已取消")
        self.progress_detail_var.set(
            "任务已取消；正在结束当前操作，未完成内容不会保存。"
        )
        self.tasks.transition(TaskState.READY if has_saved_login() else TaskState.IDLE)

    # -------------------- Completion / exit --------------------

    def _show_completion(self, parent, result: dict):
        archive = result["archive"]
        profile, report, integrity = archive.profile, archive.report, archive.integrity
        outputs, failures = result["outputs"], result["failures"]
        win = tk.Toplevel(parent)
        win.withdraw()
        win.title("导出完成")
        win.transient(parent)
        body = ttk.Frame(win, padding=18)
        body.pack(fill="both", expand=True)
        header = ttk.Frame(body)
        header.pack(fill="x")
        title = "导出完成"
        if failures:
            title += " · 部分输出失败"
        elif integrity.incomplete_records:
            title += " · 有不完整记录"
        ttk.Label(header, text=title, style="DialogTitle.TLabel").pack(side="left")
        ttk.Label(
            header, text=f"{len(archive.posts):,} 条微博  ·  已生成 {len(outputs)} 个文件",
            style="Status.TLabel",
        ).pack(side="right")

        footer = ttk.Frame(body)
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        details = ScrollableBody(body)
        details.pack(fill="both", expand=True)
        content = details.content
        account = f"{profile.screen_name}  ·  UID {profile.id}"
        if report.oldest_reached and report.newest_reached:
            account += f"  ·  {report.oldest_reached:%Y-%m-%d} 至 {report.newest_reached:%Y-%m-%d}"
        ttk.Label(content, text=account, wraplength=570).pack(anchor="w", pady=(8, 2))
        history = (
            f"{report.termination.label()}  ·  {report.pages_fetched:,} 页"
            f"  ·  {report.requests_made:,} 次 HTTP 请求"
        )
        if report.termination is Termination.NATURAL and report.profile_statuses_count is not None:
            history += f"\n账号资料显示 {report.profile_statuses_count:,} 条微博，仅供参考。"
        ttk.Label(content, text=history, style="Muted.TLabel", wraplength=570).pack(anchor="w")

        warnings = [f"{item['label']}未保存  ·  {item['error']}" for item in failures]
        warnings.extend(completion_integrity_lines(integrity))
        if warnings:
            ttk.Label(
                content, text="\n".join(warnings), style="Warning.TLabel", wraplength=570, justify="left",
            ).pack(anchor="w", pady=(8, 0))

        def launch(target: Path):
            ok, error = launch_with_system(target)
            if not ok:
                messagebox.showerror("无法打开", error, parent=win)

        for output in outputs:
            path, stats = output["path"], output["stats"]
            ttk.Frame(content, height=1, style="Rule.TFrame").pack(fill="x", pady=(12, 10))
            row = ttk.Frame(content)
            row.pack(fill="x")
            ttk.Button(
                row, text="打开文件", style="Quiet.TButton",
                command=lambda target=path: launch(target),
            ).pack(side="right", padx=(10, 0))
            summary = f"{output['label']}  ·  {stats['count']:,} 条  ·  {stats['output_bytes'] / 1024:.1f} KB"
            ttk.Label(row, text=summary, style="Section.TLabel").pack(anchor="w")
            notes = [path.name]
            if "estimated_tokens" in stats:
                notes.append(ai_size_text(stats))
            if output["filter_report"] is not None:
                notes.append(filter_report_notice(output["filter_report"]))
            visibility = output["visibility_report"]
            if visibility is not None and visibility.matched_count < visibility.fetched_count:
                scope = f"可见范围匹配 {visibility.matched_count:,} / {visibility.fetched_count:,} 条"
                if visibility.unknown_excluded_count:
                    scope += f"，已排除 {visibility.unknown_excluded_count:,} 条可见范围未知的记录"
                notes.append(scope)
            ttk.Label(
                row, text="\n".join(notes), style="Muted.TLabel", wraplength=460, justify="left",
            ).pack(anchor="w", pady=(2, 0))

        variants = [item for item in outputs if item["variant_source"]]
        if variants:
            ttk.Button(
                footer, text="生成更小的 AI 版…", style="Quiet.TButton",
                command=lambda: self._open_ai_variant_dialog(win, variants),
            ).pack(side="left", padx=(0, 8))
        ttk.Button(
            footer, text="导出 JSON / HTML 图文版…", style="Quiet.TButton",
            command=lambda: open_bundle_export_dialog(self, win, archive, default_output_dir=result["output_dir"]),
        ).pack(side="left")
        ttk.Button(footer, text="关闭", style="Quiet.TButton", command=win.destroy).pack(side="right")
        ttk.Button(
            footer, text="打开归档文件夹", style="Primary.TButton",
            command=lambda: launch(result["output_dir"]),
        ).pack(side="right", padx=(12, 8))
        win.bind("<Escape>", lambda _event: win.destroy(), add="+")
        self._center_child_window(win, minimum_width=650)
        win.minsize(footer.winfo_reqwidth() + self._px(36), self._px(225))

    def _open_ai_variant_dialog(self, parent, output: dict | list[dict]) -> None:
        candidates = list(output) if isinstance(output, (list, tuple)) else [output]
        selected_index_var = tk.IntVar(value=0)
        current_output = candidates[0]
        win = tk.Toplevel(parent)
        win.withdraw()
        win.title("AI 分卷与精简")
        win.transient(parent)
        win.resizable(False, False)

        outer = ttk.Frame(win, padding=18)
        outer.pack(fill="both", expand=True)
        actions = ttk.Frame(outer)
        actions.pack(side="bottom", fill="x", pady=(14, 0))
        form = ScrollableBody(outer)
        form.pack(fill="both", expand=True)
        body = form.content
        choices = []
        size_label = ttk.Label(body, style="Section.TLabel", wraplength=440)

        def output_folder(item):
            return item["output_dir"] if "output_dir" in item else item["path"].parent

        def clear_result(*_args):
            latest_generated_paths.clear()
            result_var.set("")
            open_file_btn.configure(text="打开文件", state="disabled")

        def select_candidate():
            nonlocal current_output
            current_output = candidates[selected_index_var.get()]
            size_label.configure(text=f"{current_output['label']} · {ai_size_text(current_output['stats'])}")
            clear_result()

        if len(candidates) > 1:
            ttk.Label(body, text="基于以下输出生成", style="Section.TLabel").pack(
                anchor="w"
            )
            source_row = ttk.Frame(body)
            source_row.pack(fill="x", pady=(4, 10))
            for idx, item in enumerate(candidates):
                btn = ttk.Radiobutton(
                    source_row,
                    text=item["label"],
                    variable=selected_index_var,
                    value=idx,
                    command=select_candidate,
                )
                btn.pack(side="left", padx=(0, 16))
                choices.append(btn)

        size_label.pack(anchor="w")
        ttk.Label(
            body,
            text="不同模型的实际 token 数会有差异。",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(2, 0))

        limit_var = tk.StringVar(value="full")
        ttk.Label(body, text="转发原文（已确认的本人原文除外）", style="Section.TLabel").pack(
            anchor="w", pady=(14, 0)
        )
        for value, text in (
            ("full", "完整保留"),
            ("400", "每条最多保留前 400 字"),
            ("150", "每条最多保留前 150 字"),
            ("0", "不收录完整正文（未验证预览保留）"),
        ):
            button = ttk.Radiobutton(body, text=text, variable=limit_var, value=value)
            button.pack(anchor="w", pady=(3, 0))
            choices.append(button)

        part_var = tk.StringVar(value="none")
        custom_part_var = tk.StringVar(value="80000")
        ttk.Label(body, text="拆分成多个文件", style="Section.TLabel").pack(
            anchor="w", pady=(14, 0)
        )
        part_choices = []
        for value, text in (
            ("none", "不拆分"),
            ("200000", "每个文件约 20 万字符"),
            ("100000", "每个文件约 10 万字符"),
            ("50000", "每个文件约 5 万字符"),
        ):
            button = ttk.Radiobutton(body, text=text, variable=part_var, value=value)
            button.pack(anchor="w", pady=(3, 0))
            choices.append(button)
            part_choices.append(button)
        custom_part_row = ttk.Frame(body)
        custom_part_row.pack(anchor="w", pady=(3, 0))
        custom_part_radio = ttk.Radiobutton(
            custom_part_row,
            text="自定义字符上限",
            variable=part_var,
            value="custom",
        )
        custom_part_radio.pack(side="left")
        choices.append(custom_part_radio)
        part_choices.append(custom_part_radio)
        custom_part_entry = ttk.Entry(
            custom_part_row,
            textvariable=custom_part_var,
            width=10,
            state="disabled",
        )
        custom_part_entry.pack(side="left", padx=(8, 4))
        ttk.Label(custom_part_row, text="字/卷").pack(side="left")
        ttk.Label(
            body,
            text=(
                "完整保留微博正文、转发时的评论、转发链和经 UID 确认的本人原文。身份未知的原文按所选方式处理。"
                "分卷优先按月。每卷的说明和统计也占字符，上限过小可能一条一卷。单条超限会保留并标注。"
            ),
            style="Muted.TLabel",
            wraplength=440,
            justify="left",
        ).pack(anchor="w", pady=(12, 0))

        result_var = tk.StringVar(value="")
        ttk.Label(
            body,
            textvariable=result_var,
            wraplength=440,
            justify="left",
        ).pack(anchor="w", pady=(12, 0))

        latest_generated_paths: list[Path] = []

        def sync_custom_part_state(*_args):
            if not task.running and part_var.get() == "custom":
                custom_part_entry.configure(state="normal")
            else:
                custom_part_entry.configure(state="disabled")

        for btn in part_choices:
            btn.configure(command=sync_custom_part_state)
        custom_part_entry.bind(
            "<Button-1>",
            lambda _event: (part_var.set("custom"), sync_custom_part_state())
            if not task.running
            else None,
            add="+",
        )

        def set_busy(active):
            state = "disabled" if active else "normal"
            for button in [generate_btn, open_btn, *choices]:
                button.configure(state=state)
            sync_custom_part_state()

        task = DialogTask(win, set_busy)

        def generated(results):
            latest_generated_paths[:] = [path for path, _ in results]
            result_var.set("已生成：\n" + ai_variant_summary(results))
            open_file_btn.configure(
                text="打开第 1 卷" if len(results) > 1 else "打开文件", state="normal",
            )
            self._center_child_window(win)
            form.canvas.yview_moveto(1)

        def failed(detail):
            result_var.set("生成失败。已生成的文件会保留在归档文件夹。")
            self._center_child_window(win)
            form.canvas.yview_moveto(1)
            messagebox.showerror("生成失败", detail, parent=win)

        def generate():
            limit = None if limit_var.get() == "full" else int(limit_var.get())
            if part_var.get() == "none":
                part_chars = None
            elif part_var.get() == "custom":
                raw_part = custom_part_var.get().strip()
                try:
                    part_chars = int(raw_part) if raw_part.isdecimal() else 0
                except ValueError:
                    part_chars = 0
                if part_chars < 2000:
                    messagebox.showwarning(
                        "拆分数设置有误",
                        "请输入不少于 2000 的整数字符上限。",
                        parent=win,
                    )
                    return
            else:
                part_chars = int(part_var.get())
            if limit is None and part_chars is None and "path" in current_output:
                messagebox.showinfo(
                    "无需生成",
                    "当前选择与已经导出的文件相同。",
                    parent=win,
                )
                return
            clear_result()
            result_var.set("正在生成…关闭窗口会取消后续写入，已生成文件会保留。")
            target = current_output
            source = target["variant_source"]
            folder = output_folder(target)

            def work(check_cancelled):
                return export_ai_variant(
                    source["archive"], folder, target["options"], source["filename_suffix"],
                    source_body_limit=limit, max_part_chars=part_chars,
                    selection_notice=source["selection_notice"],
                    visibility_scope=source["visibility_scope"],
                    unknown_visibility_excluded_count=source["unknown_visibility_excluded_count"],
                    before_commit=check_cancelled,
                )

            task.start(work, generated, failed)

        generate_btn = ttk.Button(
            actions,
            text="生成",
            style="Primary.TButton",
            command=generate,
        )
        generate_btn.pack(side="right")
        ttk.Button(
            actions,
            text="关闭",
            style="Quiet.TButton",
            command=win.destroy,
        ).pack(side="right", padx=(0, 8))

        def open_output_dir():
            ok, error = launch_with_system(output_folder(current_output))
            if not ok:
                messagebox.showerror("无法打开", error, parent=win)

        def open_first_file():
            if not latest_generated_paths:
                return
            ok, error = launch_with_system(latest_generated_paths[0])
            if not ok:
                messagebox.showerror("无法打开", error, parent=win)

        open_btn = ttk.Button(
            actions,
            text="打开归档文件夹",
            style="Quiet.TButton",
            state="disabled",
            command=open_output_dir,
        )
        open_btn.pack(side="left")
        open_file_btn = ttk.Button(
            actions,
            text="打开文件",
            style="Quiet.TButton",
            state="disabled",
            command=open_first_file,
        )
        open_file_btn.pack(side="left", padx=(8, 0))
        select_candidate()
        for setting in (limit_var, part_var, custom_part_var):
            setting.trace_add("write", clear_result)
        win.bind("<Escape>", lambda _event: win.destroy(), add="+")
        self._center_child_window(win)

    def _on_close(self):
        if image_task_active(self):
            self._image_window.request_close(close_app=True)
            return
        if self.tasks.state in (
            TaskState.AUTHENTICATING,
            TaskState.FETCHING,
            TaskState.EXPORTING,
        ):
            if not messagebox.askyesno(
                "退出",
                "当前任务仍在运行。退出后本次任务将被取消，确定吗？",
            ):
                return
            self.tasks.cancel()
        self._save_preferences()
        self.destroy()

    def destroy(self):
        image_window = getattr(self, "_image_window", None)
        if image_window is not None:
            image_window.shutdown()
        if hasattr(self, "activity"):
            self.activity.stop()
        self._stop_activity_timer()
        after_id, self._poll_after_id = self._poll_after_id, None
        if after_id is not None:
            try:
                self.after_cancel(after_id)
            except tk.TclError:
                pass
        update_after_id, self._update_after_id = self._update_after_id, None
        if update_after_id is not None:
            try:
                self.after_cancel(update_after_id)
            except tk.TclError:
                pass
        self._header_icon = self._app_icon_image = None
        super().destroy()
        for value in self.__dict__.values():
            if isinstance(value, tk.Variable):
                value._tk = None


def main():
    _enable_system_dpi_awareness()
    App().mainloop()


if __name__ == "__main__":
    main()
