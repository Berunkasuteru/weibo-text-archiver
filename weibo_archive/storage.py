"""Atomic publication for snapshots and user-selected exports."""
from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import fields, is_dataclass
from datetime import date, datetime
from pathlib import Path

from .models import Archive, RangeMode
from .paths import CACHE_DIR


SCHEMA_VERSION = 5
MAX_ARCHIVE_JSON_BYTES = 128 * 1024 * 1024
_MAX_COLLISION_SUFFIX = 50


def range_filename_label(archive: Archive) -> str:
    r = archive.fetch_range
    if r.mode is RangeMode.ALL:
        end = archive.report.newest_reached or archive.fetched_at
        return f"全量快照_截至{end:%Y%m%d}"
    if r.mode is RangeMode.TRIAL:
        return f"测试导出{r.limit or 20}条"
    if r.mode is RangeMode.RECENT:
        return f"近{r.limit or len(archive.posts)}条"
    if r.mode is RangeMode.SINCE and r.since:
        return f"{r.since:%Y%m%d}起"
    return "自定义范围"


def _json_default(value):
    if isinstance(value, date):
        return value.isoformat()
    if is_dataclass(value):
        return {field.name: getattr(value, field.name) for field in fields(value)}
    raise TypeError(type(value).__name__)


def _archive_json(archive: Archive, *, portable: bool) -> Iterator[str]:
    """Serialize one post at a time so a large snapshot never needs a second model tree."""
    metadata = {
        "schema_version": SCHEMA_VERSION,
        "profile": archive.profile,
        "fetch_range": archive.fetch_range,
        "report": archive.report,
        "fetched_at": archive.fetched_at,
        "integrity": archive.integrity,
    }
    if portable:
        metadata["format"] = "weibo-archive-portable-json"
        metadata["exported_at"] = datetime.now().astimezone()
    encode = json.JSONEncoder(ensure_ascii=False, default=_json_default).encode
    yield "{\n"
    for key, value in metadata.items():
        yield f'  "{key}": {encode(value)},\n'
    yield '  "posts": ['
    for index, post in enumerate(archive.posts):
        yield (",\n    " if index else "\n    ") + encode(post)
    yield "\n  ]\n}\n"


@contextmanager
def _staged_file(
    target: Path,
    chunks: Iterable[str],
    before_commit: Callable[[], None] | None,
    *,
    max_bytes: int | None = None,
) -> Iterator[tuple[Path, int]]:
    """Keep the temporary file on the destination volume until publication."""
    staged = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="\n", delete=False,
        prefix=".weibo-export-", suffix=".tmp", dir=target.parent,
    )
    temp = Path(staged.name)
    try:
        with staged:
            chars = sum(staged.write(chunk) for chunk in chunks)
            staged.flush()
            if max_bytes is not None and staged.tell() > max_bytes:
                raise OSError(f"快照超过可重新打开的大小上限（{max_bytes // (1024 * 1024)} MiB），未保存。")
            os.fsync(staged.fileno())
        if before_commit is not None:
            before_commit()
        yield temp, chars
    finally:
        temp.unlink(missing_ok=True)


def _commit_new_file(temp: Path, destination: Path) -> None:
    """Publish without replacing an existing file."""
    if os.name == "nt":
        temp.rename(destination)
    else:
        os.link(temp, destination)


def _publish_export(temp: Path, path: Path) -> Path:
    for index in range(1, _MAX_COLLISION_SUFFIX + 1):
        candidate = path if index == 1 else path.with_name(f"{path.stem}_{index}{path.suffix}")
        try:
            _commit_new_file(temp, candidate)
            return candidate
        except FileExistsError:
            continue
    raise RuntimeError(
        f"无法为导出文件找到可用名称（已尝试 {path.name} 至 "
        f"{path.stem}_{_MAX_COLLISION_SUFFIX}{path.suffix}）。"
    )


def write_new_text(
    path: Path, text: str, before_commit: Callable[[], None] | None = None,
) -> Path:
    with _staged_file(path, (text,), before_commit) as (temp, _):
        return _publish_export(temp, path)


def write_portable_archive(
    archive: Archive, path: Path, before_commit: Callable[[], None] | None,
) -> tuple[Path, int]:
    chunks = _archive_json(archive, portable=True)
    with _staged_file(path, chunks, before_commit, max_bytes=MAX_ARCHIVE_JSON_BYTES) as (temp, chars):
        return _publish_export(temp, path), chars


def save_normalized_archive(
    archive: Archive, *, before_commit: Callable[[], None] | None = None,
) -> Path:
    """Save the normalized archive. A trial only seeds an empty cache."""
    folder = CACHE_DIR / archive.profile.id
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "last_success.json"
    chunks = _archive_json(archive, portable=False)
    with _staged_file(path, chunks, before_commit, max_bytes=MAX_ARCHIVE_JSON_BYTES) as (temp, _):
        if archive.fetch_range.mode is RangeMode.TRIAL:
            try:
                _commit_new_file(temp, path)
            except FileExistsError:
                if not path.is_file():
                    raise
        else:
            temp.replace(path)
    return path
