"""Local snapshot management and portable exports. All Tk access stays on the UI thread."""
from __future__ import annotations

from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .credentials import has_saved_login
from .export_pipeline import (
    ExportRequest,
    build_offline_variant_output,
    export_bundle,
    export_summary,
    render_export_selections,
)
from .image_ui import image_task_active
from .models import Archive, FetchRange
from .offline_archive import (
    CachedArchiveInfo,
    list_cached_archives,
    load_normalized_archive_file,
)
from .tasking import TaskState
from .ui_common import DialogTask, ScrollableBody, grab_modal, launch_with_system


class OfflineWindow(tk.Toplevel):
    """Keep only row summaries and the last opened snapshot in memory."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.withdraw()
        self.title("离线缓存")
        self.transient(app)
        self.minsize(app._px(660), app._px(396))
        self.rows: dict[str, CachedArchiveInfo] = {}
        self.loaded: tuple[Path, Archive] | None = None
        self.task = DialogTask(self, self._set_busy)
        self.detail = tk.StringVar(self)
        self.status = tk.StringVar(self)

        body = ttk.Frame(self, padding=18)
        body.pack(fill="both", expand=True)
        header = ttk.Frame(body)
        header.pack(fill="x")
        ttk.Label(header, text="离线缓存", style="DialogTitle.TLabel").pack(side="left")
        self.browse = ttk.Button(
            header, text="打开 JSON 备份…", style="Quiet.TButton", command=self._browse,
        )
        self.browse.pack(side="right")
        ttk.Label(
            body, style="Muted.TLabel",
            text="选择快照即可离线导出。Markdown 和 AI 分卷沿用主窗口的筛选设置，只有增量更新需要联网。",
            wraplength=650,
        ).pack(anchor="w", pady=(5, 12))

        actions = ttk.Frame(body)
        actions.pack(side="bottom", fill="x", pady=(14, 0))
        self.buttons = []
        for text, action, side, style in (
            ("重导 Markdown", self._markdown, "left", "Quiet.TButton"),
            ("AI 分卷 / 精简版…", self._variant, "left", "Quiet.TButton"),
            ("JSON / HTML 图文版…", self._bundle, "left", "Quiet.TButton"),
            ("增量更新 →", self._incremental, "right", "Primary.TButton"),
        ):
            button = ttk.Button(actions, text=text, style=style, command=action)
            button.pack(side=side, padx=(0, 8) if side == "left" else 0)
            self.buttons.append(button)
        ttk.Button(actions, text="关闭", style="Quiet.TButton", command=self.destroy).pack(
            side="right", padx=(0, 8)
        )

        ttk.Label(
            body, textvariable=self.detail, style="Muted.TLabel", wraplength=610, justify="left",
        ).pack(side="bottom", anchor="w", pady=(5, 0))
        ttk.Label(body, textvariable=self.status, style="Section.TLabel").pack(
            side="bottom", anchor="w", pady=(12, 0)
        )
        table = ttk.Frame(body)
        table.pack(fill="both", expand=True)
        columns = (
            ("name", "账号", 147), ("uid", "UID", 116), ("count", "微博数", 80),
            ("time", "快照时间", 156), ("range", "抓取范围", 132),
        )
        self.tree = ttk.Treeview(
            table, show="headings", selectmode="browse", height=7,
            columns=tuple(key for key, _, _ in columns),
        )
        for key, label, width in columns:
            self.tree.heading(key, text=label, anchor="w")
            self.tree.column(key, width=app._px(width), anchor="w")
        scrollbar = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._selected)
        self.bind("<Escape>", lambda _event: self.destroy())
        self.status.set("正在读取本机快照…")
        app._center_child_window(self, minimum_width=720, minimum_height=446)
        grab_modal(self)
        self.task.start(
            lambda check: list_cached_archives(check_cancelled=check), self._populate, self._failed,
        )

    def _set_busy(self, active):
        self.tree.state(["disabled" if active else "!disabled"])
        self.browse.configure(state="disabled" if active else "normal")
        self._selected()

    def _selected(self, _event=None):
        selection = self.tree.selection()
        available = selection and not self.task.running
        for button in self.buttons:
            button.configure(state="normal" if available else "disabled")
        if self.task.running:
            return
        if not selection:
            self.status.set("请选择一条快照" if self.rows else "本机还没有可用的快照")
            self.detail.set("可打开便携 JSON 备份，或先在主窗口完成一次导出。")
            return
        info = self.rows[selection[0]]
        self.status.set(
            f"共 {info.post_count:,} 条  ·  不完整 {info.incomplete_records:,} 条  ·  "
            f"增量更新从 {info.incremental_since:%Y-%m-%d} 开始"
        )
        self.detail.set(str(info.path))

    def _insert(self, info, index):
        iid = self.tree.insert("", index, values=(
            info.screen_name, info.uid, f"{info.post_count:,}",
            f"{info.fetched_at:%Y-%m-%d %H:%M}", info.fetch_range_label,
        ))
        self.rows[iid] = info
        return iid

    def _focus(self, iid):
        self.tree.selection_set(iid)
        self.tree.focus(iid)
        self.tree.see(iid)
        self._selected()

    def _populate(self, rows):
        for info in rows:
            self._insert(info, "end")
        if rows:
            self._focus(next(iter(self.rows)))

    def _failed(self, detail):
        messagebox.showerror("本地归档操作失败", detail, parent=self)

    def _browse(self):
        chosen = filedialog.askopenfilename(
            parent=self, title="打开归档快照",
            filetypes=[("归档 JSON", "*.json"), ("所有文件", "*.*")],
        )
        if not chosen:
            return
        path = Path(chosen)
        self.status.set("正在校验备份…")

        def read_file(check):
            archive = load_normalized_archive_file(path)
            check()
            return CachedArchiveInfo.from_archive(path, archive), archive

        def opened(result):
            info, archive = result
            self.loaded = path, archive
            for iid, row in tuple(self.rows.items()):
                if row.path == path:
                    self.tree.delete(iid)
                    del self.rows[iid]
            self._focus(self._insert(info, 0))

        self.task.start(read_file, opened, self._failed)

    def _run(self, status, operation, complete):
        info = self.rows[self.tree.selection()[0]]
        loaded = self.loaded
        self.status.set(status)

        def work(check):
            if loaded is not None and loaded[0] == info.path:
                archive = loaded[1]
            else:
                archive = load_normalized_archive_file(info.path)
                if archive.profile.id != info.uid or archive.fetched_at != info.fetched_at:
                    raise ValueError("所选快照已被更新，请重新打开离线缓存后再试。")
            check()
            return archive, operation(archive, check)

        def done(result):
            archive, value = result
            self.loaded = info.path, archive
            complete(value)

        self.task.start(work, done, self._failed)

    def _selections(self):
        try:
            return self.app._selected_export_selections()
        except ValueError as exc:
            messagebox.showwarning("导出设置有误", str(exc), parent=self)
            return None

    def _markdown(self):
        selections = self._selections()
        if not selections:
            return
        prepared = self.app._prepare_target_output_dir(parent=self)
        if prepared is None:
            return
        output_dir, fallback = prepared
        logs = []

        def write(archive, check):
            results = render_export_selections(
                archive, selections, output_dir, fallback, before_commit=check, log_fn=logs.append,
            )
            return export_summary(archive, *results)

        def done(summary):
            for line in logs:
                self.app._append_log(line)
            self.app._show_completion(self, summary)

        self._run("正在生成 Markdown…", write, done)

    def _variant(self):
        prepared = self.app._prepare_target_output_dir(parent=self)
        if prepared is None:
            return
        output_dir, _ = prepared
        visibility = self.app._ai_visibility()
        self._run(
            "正在计算筛选后的 AI 文件大小…",
            lambda archive, _check: build_offline_variant_output(archive, output_dir, visibility),
            lambda output: self.app._open_ai_variant_dialog(self, output),
        )

    def _bundle(self):
        self._run(
            "正在打开快照…", lambda archive, _check: archive,
            lambda archive: open_bundle_export_dialog(self.app, self, archive),
        )

    def _incremental(self):
        if image_task_active(self.app) or self.app.tasks.state not in (
            TaskState.IDLE, TaskState.READY, TaskState.CANCELLED,
        ):
            messagebox.showinfo("任务正在运行", "请等待当前任务完成。", parent=self)
            return
        if not has_saved_login():
            messagebox.showwarning("需要登录", "增量更新需要微博登录凭据，请先扫码登录。", parent=self)
            return
        info = self.rows[self.tree.selection()[0]]
        if not messagebox.askyesno(
            "确认增量更新",
            f"将从 {info.incremental_since:%Y-%m-%d} 起读取 {info.screen_name}（UID {info.uid}）的微博，"
            "与所选快照合并去重。起始日已往前留出一天。\n\n"
            "合并结果会替换该账号在本机的缓存。外部 JSON 文件保持不变。确定开始吗？",
            parent=self,
        ):
            return
        selections = self._selections()
        if not selections:
            return
        prepared = self.app._prepare_target_output_dir(parent=self)
        if prepared is None:
            return
        output_dir, fallback = prepared
        self.app._save_preferences()
        request = ExportRequest(
            uid=info.uid,
            fetch_range=FetchRange.since_date(info.incremental_since),
            output_dir=output_dir,
            export_selections=selections,
            fallback_dir=fallback,
            incremental_cache_path=info.path,
        )
        self.destroy()
        self.app._launch_export_request(request)


def open_bundle_export_dialog(app, parent, archive: Archive, *, default_output_dir: Path | None = None):
    win = tk.Toplevel(parent)
    win.withdraw()
    win.title("导出 JSON / HTML 图文版")
    win.transient(parent)
    win.resizable(False, False)
    outer = ttk.Frame(win, padding=18)
    outer.pack(fill="both", expand=True)
    actions = ttk.Frame(outer)
    actions.pack(side="bottom", fill="x", pady=(14, 0))
    form = ScrollableBody(outer)
    form.pack(fill="both", expand=True)
    body = form.content
    ttk.Label(
        body, style="DialogTitle.TLabel", wraplength=510,
        text=f"{archive.profile.screen_name}  ·  UID {archive.profile.id}  ·  {len(archive.posts):,} 条微博",
    ).pack(anchor="w")
    ttk.Label(
        body, style="Warning.TLabel", wraplength=510,
        text="这两种格式包含整个快照，可能含非公开微博。AI 和自定义筛选不适用。",
    ).pack(anchor="w", pady=(5, 12))

    initial = default_output_dir or Path(app.output_var.get().strip() or app.default_output_dir).expanduser()
    json_var = tk.BooleanVar(win, True)
    html_var = tk.BooleanVar(win, True)
    out_dir = tk.StringVar(win, str(initial))
    img_dir = tk.StringVar(win)
    image_status = tk.StringVar(win)
    result = tk.StringVar(win)
    files: dict[str, Path] = {}
    controls = []

    def sync_image(*_args):
        enabled = html_var.get() and not task.running
        for control in image_controls:
            control.configure(state="normal" if enabled else "disabled")
        if not html_var.get():
            image_status.set("只导出 JSON 时无需选择图片目录。")
            return
        folder = img_dir.get().strip()
        base = Path(out_dir.get().strip() or initial)
        candidate = Path(folder) if folder else base / f"WeiboImages_{archive.profile.id}"
        if (candidate / "manifest.json").is_file():
            image_status.set("已找到图片清单，导出时会核对账号和图片文件。")
        else:
            image_status.set("未发现图片清单。HTML 仍会保留文字和图片占位。")

    for variable, label in (
        (json_var, "结构化 JSON  ·  可以重新打开和导出"),
        (html_var, "图文 HTML  ·  支持离线搜索、筛选和大图预览"),
    ):
        button = ttk.Checkbutton(body, text=label, variable=variable, command=sync_image)
        button.pack(anchor="w", pady=3)
        controls.append(button)

    def directory_row(label, variable):
        ttk.Label(body, text=label, style="Section.TLabel").pack(anchor="w", pady=(12, 4))
        row = ttk.Frame(body)
        row.pack(fill="x")
        entry = ttk.Entry(row, textvariable=variable, width=48)
        entry.pack(side="left", fill="x", expand=True)

        def browse():
            chosen = filedialog.askdirectory(
                parent=win, initialdir=variable.get().strip() or out_dir.get().strip() or str(initial),
            )
            if chosen:
                variable.set(chosen)

        button = ttk.Button(row, text="浏览…", style="Quiet.TButton", command=browse)
        button.pack(side="right", padx=(8, 0))
        return entry, button

    controls.extend(directory_row("保存位置", out_dir))
    image_controls = directory_row(f"本地图片目录  ·  留空时查找 WeiboImages_{archive.profile.id}", img_dir)
    ttk.Label(body, textvariable=image_status, style="Muted.TLabel", wraplength=510).pack(
        anchor="w", pady=(5, 0)
    )
    ttk.Label(body, textvariable=result, wraplength=510, justify="left").pack(
        anchor="w", pady=(10, 0)
    )

    def open_file(suffix):
        ok, error = launch_with_system(files[suffix])
        if not ok:
            messagebox.showerror("无法打开", error, parent=win)

    open_buttons = {}
    for suffix, name in ((".html", "HTML"), (".json", "JSON")):
        button = ttk.Button(
            actions, text=f"打开 {name}", style="Quiet.TButton", state="disabled",
            command=lambda ext=suffix: open_file(ext),
        )
        button.pack(side="left", padx=(0, 8))
        open_buttons[suffix] = button

    def set_busy(active):
        for control in controls:
            control.configure(state="disabled" if active else "normal")
        sync_image()
        if active:
            files.clear()
            for button in open_buttons.values():
                button.configure(state="disabled")
            result.set("正在生成…关闭窗口会取消后续写入，已生成文件会保留。")

    def finished(outcome):
        generated, notes, failures = outcome
        for path in generated:
            files[path.suffix] = path
            open_buttons[path.suffix].configure(state="normal")
        result.set("已生成\n" + "\n".join(notes))
        app._center_child_window(win)
        form.canvas.yview_moveto(1)
        if failures:
            messagebox.showwarning("部分输出失败", "\n".join(failures), parent=win)

    def failed(detail):
        result.set("本次导出失败。")
        form.canvas.yview_moveto(1)
        messagebox.showerror("导出失败", detail, parent=win)

    task = DialogTask(win, set_busy)

    def generate():
        html, portable = html_var.get(), json_var.get()
        if not html and not portable:
            messagebox.showwarning("请选择格式", "请至少勾选 JSON 或 HTML 中的一种格式。", parent=win)
            return
        destination = Path(out_dir.get().strip() or initial)
        custom = img_dir.get().strip()
        image_root = Path(custom).expanduser() if html and custom else None

        def work(check):
            return export_bundle(
                archive, destination, html=html, portable_json=portable,
                image_root=image_root, before_commit=check,
            )

        task.start(work, finished, failed)

    start = ttk.Button(actions, text="开始导出", style="Primary.TButton", command=generate)
    start.pack(side="right")
    controls.append(start)
    ttk.Button(actions, text="关闭", style="Quiet.TButton", command=win.destroy).pack(
        side="right", padx=(0, 8)
    )
    out_dir.trace_add("write", sync_image)
    img_dir.trace_add("write", sync_image)
    sync_image()
    win.bind("<Escape>", lambda _event: win.destroy())
    app._center_child_window(win)
    grab_modal(win)
