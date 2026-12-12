"""Input rules shared by timeline exports, account lookup and image backups."""
from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass
from datetime import date

from .models import FetchRange, RangeMode


TEST_EXPORT_LIMIT = 20
_PROFILE_TAB_SEGMENTS = frozenset(
    {
        "profile",
        "home",
        "feed",
        "info",
        "about",
        "follow",
        "follows",
        "following",
        "fans",
        "followers",
        "album",
        "photos",
        "photo",
        "video",
        "videos",
        "article",
        "articles",
        "weibo",
        "original",
        "super",
        "manage",
        "all",
        "mine",
    }
)


@dataclass(frozen=True)
class ProfileTarget:
    uid: str = ""
    name: str = ""
    nickname: bool = False
    single_post: bool = False


def parse_profile_url(value: str) -> ProfileTarget:
    raw = value.strip()
    if "://" not in raw:
        raw = "https://" + raw.removeprefix("//")
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError:
        return ProfileTarget()
    host = parsed.hostname or ""
    if (
        parsed.scheme not in ("https", "http")
        or parsed.username is not None
        or not re.fullmatch(r"(?:[a-z0-9-]+\.)*weibo\.(?:com|cn)", host)
    ):
        return ProfileTarget()

    segments = [
        urllib.parse.unquote(segment).strip()
        for segment in parsed.path.split("/") if segment.strip()
    ]
    if any(seg.casefold() in {"detail", "status"} for seg in segments):
        return ProfileTarget(single_post=True)

    if segments:
        first = segments[0].casefold()
        if first in {"u", "profile"} and len(segments) >= 2:
            if re.fullmatch(r"[0-9]{5,}", segments[1]):
                return ProfileTarget(uid=segments[1])
        elif first == "p" and len(segments) >= 2:
            account = re.fullmatch(r"100505([0-9]{5,})", segments[1])
            if account:
                return ProfileTarget(uid=account.group(1))
        elif re.fullmatch(r"[0-9]{5,}", first):
            if len(segments) == 1 or segments[1].casefold() in _PROFILE_TAB_SEGMENTS:
                return ProfileTarget(uid=first)
            second = segments[1]
            if (
                re.fullmatch(r"[0-9]{14,}", second)
                or re.fullmatch(r"[A-Za-z0-9]{8,12}", second)
                or (re.fullmatch(r"[A-Za-z0-9]{7}", second) and any(ch.isdigit() for ch in second))
            ):
                return ProfileTarget(single_post=True)
            return ProfileTarget()

    query = urllib.parse.parse_qs(parsed.query)
    for key in ("uid", "user_id"):
        for item in query.get(key, ()):
            if re.fullmatch(r"[0-9]{5,}", item.strip()):
                return ProfileTarget(uid=item.strip())
    for item in query.get("containerid", ()):
        account = re.fullmatch(r"(?:100505|230413|107603)([0-9]{5,})", item.strip())
        if account:
            return ProfileTarget(uid=account.group(1))

    if len(segments) >= 2 and segments[0].casefold() == "n":
        return ProfileTarget(name=segments[1], nickname=True)
    if len(segments) == 1 and segments[0].casefold() not in {"n", "u", "p", "profile"}:
        return ProfileTarget(name=segments[0])
    return ProfileTarget()


def extract_uid(value: str) -> str:
    raw = (value or "").strip()
    # A pasted URL must establish the account through a supported profile route.
    if "://" in raw or raw.startswith("//") or re.match(r"[^\s/]+\.[^\s/]+/", raw):
        return parse_profile_url(raw).uid
    match = re.search(r"(?<!\d)([0-9]{5,})(?!\d)", raw)
    return match.group(1) if match else ""


def is_obvious_single_post_url(value: str) -> bool:
    return parse_profile_url(value or "").single_post


def is_weibo_url_without_uid(value: str) -> bool:
    return bool(parse_profile_url(value or "").name)


def saved_recent_count(value: object) -> str:
    """Use the normal default when an unfinished entry cannot be restored."""
    if isinstance(value, str):
        raw = value.strip()
        if raw.isdecimal() and len(raw) <= 5 and 1 <= int(raw) <= 50000:
            return raw
    return "1000"


def parse_fetch_range(
    mode_value: str | RangeMode,
    recent_raw: str = "",
    since_raw: str = "",
    *,
    trial: bool = False,
) -> FetchRange:
    if trial:
        return FetchRange.trial(TEST_EXPORT_LIMIT)

    try:
        mode = (
            mode_value
            if isinstance(mode_value, RangeMode)
            else RangeMode(mode_value)
        )
    except ValueError as exc:
        raise ValueError("未知导出范围。") from exc

    if mode is RangeMode.TRIAL:
        return FetchRange.trial(TEST_EXPORT_LIMIT)
    if mode is RangeMode.ALL:
        return FetchRange.all()
    if mode is RangeMode.RECENT:
        try:
            count = int(str(recent_raw).strip())
        except ValueError:
            raise ValueError("“最近 N 条”必须填写整数。") from None
        if not 1 <= count <= 50000:
            raise ValueError("最近条数请输入 1～50000。")
        return FetchRange.recent(count)
    if mode is RangeMode.SINCE:
        raw = str(since_raw).strip()
        try:
            d = date.fromisoformat(raw)
        except ValueError:
            raise ValueError(
                "起始日期请按 YYYY-MM-DD 填写，例如 2024-01-01。"
            ) from None
        if d > date.today():
            raise ValueError("起始日期不能晚于今天。")
        return FetchRange.since_date(d)
    raise ValueError("未知导出范围。")
