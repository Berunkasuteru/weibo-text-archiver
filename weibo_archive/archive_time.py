"""A shared calendar for AI files, offline browsing and incremental updates."""
from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

from .models import Post, TimestampProvenance


def offset_text(value: datetime) -> str:
    raw = value.strftime("%z")
    return f"{raw[:3]}:{raw[3:]}" if raw else ""


def archive_offset(posts: Sequence[Post]) -> str:
    offsets = Counter(
        offset_text(post.created_at)
        for post in posts
        if post.created_at is not None
        and post.created_at_provenance is TimestampProvenance.SOURCE_OFFSET
    )
    if not offsets:
        return ""
    return min(offsets, key=lambda offset: (-offsets[offset], offset))


def calendar_time(post: Post, default_offset: str) -> datetime | None:
    """Sorting/grouping clock only; never modify the source timestamp or provenance."""
    value = post.created_at
    if value is None:
        return None
    if value.utcoffset() is not None:
        offset = timedelta()
        if default_offset:
            sign = -1 if default_offset.startswith("-") else 1
            offset = sign * timedelta(
                hours=int(default_offset[1:3]), minutes=int(default_offset[4:6])
            )
        value = value.astimezone(timezone(offset))
    return value.replace(tzinfo=None)


def post_id_key(post: Post) -> tuple:
    # Decimal IDs sort numerically without int's input-length limit.
    if post.id.isascii() and post.id.isdigit():
        digits = post.id.lstrip("0")
        return (1, len(digits), digits)
    return (0, post.id)
