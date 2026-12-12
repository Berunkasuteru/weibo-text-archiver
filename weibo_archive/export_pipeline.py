"""Offline and online output selection from a single immutable archive."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .ai_format import estimate_tokens
from .export_options import (
    AI_COMPACT_OPTIONS,
    AIVisibilityOptions,
    ExportLayout,
    ExportPreset,
    ExportSelection,
    filename_suffix_for_selection,
    filter_archive,
    filter_archive_visibility,
    filter_report_notice,
    visibility_scope_text,
)
from .exporter import export_markdown, render_ai_export
from .models import Archive, FetchRange
from .network import Cancelled
from .offline_archive import export_offline_html, export_portable_json
from .paths import prepare_output_dir
from .security import redact_text


@dataclass(frozen=True)
class ExportRequest:
    uid: str
    fetch_range: FetchRange
    output_dir: Path
    export_selections: tuple[ExportSelection, ...]
    fallback_dir: Path | None = None
    auth_retry_count: int = 0
    target_url: str | None = None
    incremental_cache_path: Path | None = None


def _prepare_output(archive: Archive, selection: ExportSelection):
    """Keep the filter, its provenance and the input for smaller copies together."""
    filter_report = visibility_report = notice = None
    unknown_excluded = 0
    if selection.preset is ExportPreset.AI_COMPACT:
        archive, visibility_report = filter_archive_visibility(archive, selection.visibility_states)
        unknown_excluded = visibility_report.unknown_excluded_count
    elif selection.preset is ExportPreset.CUSTOM:
        archive, filter_report = filter_archive(archive, selection.custom_filter)
        notice = filter_report_notice(filter_report, english=selection.options.layout is ExportLayout.AI)
        unknown_excluded = filter_report.unknown_visibility_count

    provenance = {
        "selection_notice": notice,
        "visibility_scope": visibility_scope_text(selection.visibility_states),
        "unknown_visibility_excluded_count": unknown_excluded,
    }
    source = None
    if selection.options.layout is ExportLayout.AI:
        source = {"archive": archive, "filename_suffix": selection.filename_suffix, **provenance}
    output = {
        "label": selection.label,
        "options": selection.options,
        "filter_report": filter_report,
        "visibility_report": visibility_report,
        "variant_source": source,
    }
    return archive, provenance, output


def build_offline_variant_output(
    archive: Archive, output_dir: Path, visibility: AIVisibilityOptions,
) -> dict:
    selection = ExportSelection(
        preset=ExportPreset.AI_COMPACT,
        options=AI_COMPACT_OPTIONS,
        filename_suffix=filename_suffix_for_selection(ExportPreset.AI_COMPACT, AI_COMPACT_OPTIONS),
        visibility_states=visibility.included_states,
    )
    filtered, provenance, output = _prepare_output(archive, selection)
    text, _, stats = render_ai_export(filtered, selection.options, **provenance)
    stats.update(output_chars=len(text), estimated_tokens=estimate_tokens(text))
    return {
        **output,
        "label": "AI 分析版（缓存）",
        "output_dir": output_dir,
        "stats": stats,
    }


def render_export_selections(
    archive: Archive,
    export_selections: tuple[ExportSelection, ...],
    output_dir: Path,
    fallback_dir: Path | None,
    *,
    before_commit=None,
    log_fn=None,
) -> tuple[list[dict], list[dict], Path]:
    """Filter and write all requested Markdown export selections for an Archive."""
    outputs: list[dict] = []
    failures: list[dict] = []
    current_dir = output_dir
    current_fallback = fallback_dir

    for selection in export_selections:
        if before_commit is not None:
            before_commit()

        render_archive, provenance, output = _prepare_output(archive, selection)

        def write_selection(target_dir: Path):
            return export_markdown(
                render_archive, target_dir, selection.options, selection.filename_suffix,
                before_commit=before_commit, **provenance,
            )

        try:
            try:
                output_path, stats = write_selection(current_dir)
            except PermissionError:
                if current_fallback is None:
                    raise
                current_dir = prepare_output_dir(current_fallback)
                current_fallback = None
                if log_fn is not None:
                    log_fn(f"应用目录不可写，改用备用保存位置：{current_dir}")
                output_path, stats = write_selection(current_dir)
        except Cancelled:
            raise
        except Exception as exc:
            safe_error = redact_text(exc)
            failures.append({"label": selection.label, "error": safe_error})
            if log_fn is not None:
                log_fn(f"{selection.label} 本地输出失败：{safe_error}")
            continue

        current_fallback = None
        outputs.append({**output, "path": output_path, "stats": stats})
        if log_fn is not None:
            log_fn(f"已生成 {selection.label}：{output_path.name}")

    if not outputs:
        errors = "\n".join(f"{item['label']}：{item['error']}" for item in failures)
        raise RuntimeError(f"所有本地输出均失败。\n{errors}")
    return outputs, failures, current_dir


def export_summary(archive: Archive, outputs: list[dict], failures: list[dict], output_dir: Path) -> dict:
    return {
        "archive": archive,
        "profile": archive.profile,
        "report": archive.report,
        "integrity": archive.integrity,
        "count": len(archive.posts),
        "outputs": outputs,
        "failures": failures,
        "output_dir": output_dir,
    }


def export_bundle(
    archive: Archive, output_dir: Path, *, html: bool, portable_json: bool,
    image_root: Path | None, before_commit,
) -> tuple[list[Path], list[str], list[str]]:
    """A failed viewer must not prevent the independent JSON backup, or vice versa."""
    target = prepare_output_dir(output_dir)
    generated, notes, failures = [], [], []
    for enabled, label, writer, kwargs in (
        (html, "HTML 图文版", export_offline_html, {"image_root": image_root}),
        (portable_json, "结构化 JSON", export_portable_json, {}),
    ):
        if not enabled:
            continue
        before_commit()
        try:
            path, stats = writer(archive, target, before_commit=before_commit, **kwargs)
        except Cancelled:
            raise
        except Exception as exc:
            failures.append(f"{label}：{redact_text(exc)}")
            continue
        generated.append(path)
        note = f"{label}：{path.name}"
        if "linked_images" in stats:
            note += f"（关联图片 {stats['linked_images']:,} 张）"
        notes.append(note)
    if not generated:
        raise OSError("\n".join(failures))
    return generated, notes, failures
