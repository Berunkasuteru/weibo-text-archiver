from __future__ import annotations

from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any, Optional

from .htmltext import html_to_text, strip_html
from .models import (
    ContentState,
    Engagement,
    IncompleteReason,
    MediaInfo,
    Post,
    TimestampProvenance,
    UserProfile,
    VisibilityInfo,
    VisibilityState,
    normalize_optional_uid,
)


_TOP_LEVEL_VISIBILITY_TYPES = {
    0: VisibilityState.PUBLIC,
    10: VisibilityState.FOLLOWERS,
    6: VisibilityState.FRIENDS,
    1: VisibilityState.PRIVATE,
}

_PLATFORM_TOMBSTONE_NOTICES = frozenset(
    {
        "抱歉，根据作者设置的微博可见时间范围，此微博已不可见。",
        "抱歉，此微博已被作者删除。查看帮助： 网页链接",
        "该账号因违反相关法律法规和政策，现已无法查看。查看帮助 网页链接",
        "抱歉，由于作者设置，你暂时没有这条微博的查看权限哦。查看帮助： 网页链接",
        "该微博因违反法律法规或《微博社区公约》的相关规定，已被删除。查看帮助： 网页链接",
        "该账号内容存在风险，用户验证之前暂时不能查看。查看帮助 网页链接",
        "该账号因用户自行申请关闭，现已无法查看。",
        "该账号因被投诉违反《微博社区公约》的相关规定，现已无法查看。查看帮助 网页链接",
    }
)


def _normalized_notice(value: str) -> str:
    return " ".join(value.split())


def _is_nested_platform_tombstone(
    *,
    nested_context: bool,
    post_id: str,
    visible_text: str,
    author: str,
    author_id: Optional[str],
    source: str,
    engagement: Engagement,
    created_at: Optional[datetime],
) -> bool:
    """Recognize only cache-proven nested platform notices with tombstone structure."""
    return bool(
        nested_context
        and post_id.strip()
        and _normalized_notice(visible_text) in _PLATFORM_TOMBSTONE_NOTICES
        and not author.strip()
        and author_id is None
        and not source.strip()
        and engagement.reposts is None
        and engagement.comments is None
        and engagement.likes is None
        and created_at is not None
    )


def _parse_visibility(value: Any, *, interpret: bool) -> VisibilityInfo:
    if not isinstance(value, dict):
        return VisibilityInfo()

    raw_type_value = value.get("type")
    raw_list_id_value = value.get("list_id")
    raw_type = raw_type_value if type(raw_type_value) is int else None
    raw_list_id = raw_list_id_value if type(raw_list_id_value) is int else None
    raw_list_idstr_value = value.get("list_idstr")
    raw_list_idstr = (
        raw_list_idstr_value if isinstance(raw_list_idstr_value, str) else None
    )

    structurally_valid = raw_type is not None and raw_list_id is not None
    state = (
        _TOP_LEVEL_VISIBILITY_TYPES.get(raw_type, VisibilityState.UNKNOWN)
        if interpret and structurally_valid
        else VisibilityState.UNKNOWN
    )
    return VisibilityInfo(
        state=state,
        raw_type=raw_type,
        raw_list_id=raw_list_id,
        raw_list_idstr=raw_list_idstr,
    )


def parse_count(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)

    s = str(value).strip().replace(",", "")
    if not s:
        return None
    try:
        if s.endswith("万+"):
            return int(float(s[:-2]) * 10000)
        if s.endswith("万"):
            return int(float(s[:-1]) * 10000)
        if s.endswith("亿"):
            return int(float(s[:-1]) * 100000000)
        return int(float(s))
    except ValueError:
        return None


def parse_created_at_fact(
    value: Any,
    now: Optional[datetime] = None,
) -> tuple[Optional[datetime], TimestampProvenance]:
    if value is None:
        return None, TimestampProvenance.UNKNOWN
    s = str(value).strip()
    if not s:
        return None, TimestampProvenance.UNKNOWN

    try:
        dt = parsedate_to_datetime(s)
        provenance = (
            TimestampProvenance.SOURCE_OFFSET
            if dt.utcoffset() is not None
            else TimestampProvenance.SOURCE_WALL
        )
        return dt, provenance
    except Exception:
        pass

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt), TimestampProvenance.SOURCE_WALL
        except ValueError:
            pass

    now = now or datetime.now()
    if now.utcoffset() is not None:
        # The raw relative value did not provide an offset. Keep only the supplied
        # wall clock and mark the result as unverified rather than inventing one.
        now = now.replace(tzinfo=None)

    if "刚刚" in s:
        return now, TimestampProvenance.RELATIVE_UNVERIFIED

    if "分钟" in s:
        try:
            return (
                now - timedelta(minutes=int(s.split("分钟", 1)[0])),
                TimestampProvenance.RELATIVE_UNVERIFIED,
            )
        except ValueError:
            return None, TimestampProvenance.UNKNOWN

    if "小时" in s:
        try:
            return (
                now - timedelta(hours=int(s.split("小时", 1)[0])),
                TimestampProvenance.RELATIVE_UNVERIFIED,
            )
        except ValueError:
            return None, TimestampProvenance.UNKNOWN

    if s.startswith("昨天"):
        clock = s.replace("昨天", "").strip()
        base = now - timedelta(days=1)
        if clock:
            try:
                h, m = clock.split(":", 1)
                return (
                    base.replace(
                        hour=int(h), minute=int(m), second=0, microsecond=0
                    ),
                    TimestampProvenance.RELATIVE_UNVERIFIED,
                )
            except Exception:
                pass
        return base, TimestampProvenance.RELATIVE_UNVERIFIED

    return None, TimestampProvenance.UNKNOWN


def _media_info(raw: dict, article_from_text: bool) -> MediaInfo:
    pics = raw.get("pics") or []
    image_count = 0
    video_count = 0

    if isinstance(pics, list):
        for pic in pics:
            if not isinstance(pic, dict):
                image_count += 1
                continue
            ptype = str(pic.get("type") or "").lower()
            if ptype == "video":
                video_count += 1
                continue
            image_count += 1
            if ptype == "livephoto" and pic.get("videoSrc"):
                video_count += 1

    pic_num = parse_count(raw.get("pic_num"))
    if pic_num is not None and pic_num > image_count and video_count == 0:
        # The list endpoint may expose only the first nine images.
        image_count = pic_num

    page_info = raw.get("page_info")
    article = article_from_text
    if isinstance(page_info, dict):
        ptype = str(page_info.get("type") or "").lower()
        object_type = str(page_info.get("object_type") or "").lower()
        if ptype == "video" and video_count == 0:
            video_count = 1
        if "article" in ptype or "article" in object_type:
            article = True

    return MediaInfo(images=image_count, videos=video_count, article=article)


def timeline_post_id(raw: dict) -> str:
    return str(raw.get("id") or raw.get("mid") or "").strip()


def parse_post(
    raw: dict,
    *,
    allow_retweet: bool = True,
    incomplete_reason: IncompleteReason | None = None,
    retweet_incomplete_reason: IncompleteReason | None = None,
    interpret_visibility: bool = True,
    _nested_context: bool = False,
) -> Post:
    if not isinstance(raw, dict):
        raise ValueError("post payload is not an object")

    text = raw.get("text")
    if incomplete_reason is None and not isinstance(text, str):
        raise ValueError("微博缺少有效正文，无法确认内容完整。")
    visible_text, location_from_html, article_from_text = html_to_text(text)

    user = raw.get("user") or {}
    author = str(user.get("screen_name") or "") if isinstance(user, dict) else ""
    raw_author_id = user.get("id") if isinstance(user, dict) else None
    author_id = normalize_optional_uid(raw_author_id)
    post_id = timeline_post_id(raw)
    source = strip_html(raw.get("source") or "")
    engagement = Engagement(
        reposts=parse_count(raw.get("reposts_count")),
        comments=parse_count(raw.get("comments_count")),
        likes=parse_count(raw.get("attitudes_count")),
    )
    created_at, created_at_provenance = parse_created_at_fact(raw.get("created_at"))

    platform_tombstone = _is_nested_platform_tombstone(
        nested_context=_nested_context,
        post_id=post_id,
        visible_text=visible_text,
        author=author,
        author_id=author_id,
        source=source,
        engagement=engagement,
        created_at=created_at,
    )
    effective_incomplete_reason = (
        IncompleteReason.PLATFORM_TOMBSTONE
        if platform_tombstone
        else incomplete_reason
    )

    location = str(
        raw.get("region_name")
        or raw.get("location")
        or location_from_html
        or ""
    ).strip()

    retweet = None
    retweeted_status = raw.get("retweeted_status")
    if allow_retweet and retweeted_status is not None:
        if not isinstance(retweeted_status, dict) or not timeline_post_id(retweeted_status):
            raise ValueError("转发原文缺少有效微博 ID。")
        # One explicit retweet layer is enough for the archive model. If Weibo ever
        # starts returning nested retweets again, the raw-parser contract test should fail.
        retweet = parse_post(
            retweeted_status,
            allow_retweet=False,
            incomplete_reason=retweet_incomplete_reason,
            interpret_visibility=False,
            _nested_context=True,
        )

    edit_count = parse_count(raw.get("edit_count")) or 0

    return Post(
        id=post_id,
        bid=str(raw.get("bid") or ""),
        created_at=created_at,
        created_at_provenance=created_at_provenance,
        text=None if effective_incomplete_reason is not None else visible_text,
        source=source,
        location=location,
        # Kept beside the IP region, which otherwise takes over `location`.
        checkin=str(location_from_html or "").strip(),
        author=author,
        author_id=author_id,
        engagement=engagement,
        media=_media_info(raw, article_from_text),
        retweet=retweet,
        edited=edit_count > 0,
        edit_count=edit_count,
        content_state=(
            ContentState.INCOMPLETE
            if effective_incomplete_reason is not None
            else ContentState.COMPLETE
        ),
        text_preview=(
            visible_text
            if effective_incomplete_reason is IncompleteReason.CONTENT_UNAVAILABLE
            else None
        ),
        incomplete_reason=effective_incomplete_reason,
        visibility=_parse_visibility(
            raw.get("visible"),
            interpret=interpret_visibility,
        ),
    )


_PROFILE_LABELS = {
    "生日": "birthday",
    "所在地": "location",
    "IP属地": "ip_location",
    "小学": "education",
    "初中": "education",
    "高中": "education",
    "大学": "education",
    "公司": "company",
    "注册时间": "registration_time",
    "阳光信用": "sunshine",
}


def _walk_cards(cards):
    if not isinstance(cards, list):
        return
    for card in cards:
        if not isinstance(card, dict):
            continue
        yield card
        group = card.get("card_group")
        if isinstance(group, list):
            yield from _walk_cards(group)


def parse_profile(uid: str, basic_json: dict, detail_json: Optional[dict] = None) -> UserProfile:
    data = basic_json.get("data") or {}
    info = data.get("userInfo") or {}
    if not isinstance(info, dict):
        raise ValueError("用户资料响应中没有 userInfo")

    extras: dict[str, str] = {}
    education: list[str] = []

    if isinstance(detail_json, dict):
        detail_data = detail_json.get("data") or {}
        for card in _walk_cards(detail_data.get("cards") or []):
            label = str(card.get("item_name") or "")
            value = str(card.get("item_content") or "").strip()
            key = _PROFILE_LABELS.get(label)
            if not key or not value:
                continue
            if key == "education":
                education.append(value)
            else:
                extras[key] = value

    return UserProfile(
        id=str(uid),
        screen_name=str(info.get("screen_name") or uid),
        description=str(info.get("description") or ""),
        followers_count=parse_count(info.get("followers_count")),
        follow_count=parse_count(info.get("follow_count")),
        statuses_count=parse_count(info.get("statuses_count")),
        location=extras.get("location", ""),
        verified=info.get("verified") if isinstance(info.get("verified"), bool) else None,
        verified_reason=str(info.get("verified_reason") or ""),
        registration_time=extras.get("registration_time", ""),
        gender=str(info.get("gender") or ""),
        birthday=extras.get("birthday", ""),
        company=extras.get("company", ""),
        education="；".join(education),
        ip_location=extras.get("ip_location", ""),
    )


def extract_mblogs(cards) -> list[dict]:
    result: list[dict] = []
    for card in _walk_cards(cards or []):
        if "mblog" not in card:
            continue
        mblog = card["mblog"]
        if not isinstance(mblog, dict) or not timeline_post_id(mblog):
            raise ValueError("微博列表中有记录缺少有效 ID。")
        result.append(mblog)
    return result
