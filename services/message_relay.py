import asyncio
import hashlib
import json
import logging
from typing import Literal, Optional, Sequence

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaAnimation,
    InputMediaAudio,
    InputMediaDocument,
    InputMediaPhoto,
    InputMediaVideo,
    Message,
    MessageId,
    ReplyParameters,
)
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter

from database import models as db


logger = logging.getLogger(__name__)
_EDIT_RETRY_DELAYS = (0.25, 0.75)
_MAX_RETRY_AFTER_SECONDS = 5.0

RelaySide = Literal["user", "admin"]


class UncopyableSource(Exception):
    """Telegram reported a permanent failure to copy the source messages."""


class SourceMessageMissing(UncopyableSource):
    """Telegram explicitly rejected a copy because its source no longer exists."""

    def __init__(self):
        super().__init__("消息未送达：Telegram 已找不到原消息，请重新发送。")


class IncompleteAlbumCopy(UncopyableSource):
    """Telegram skipped at least one source item during copyMessages."""

    def __init__(self):
        super().__init__("相册未完整送达：Telegram 跳过了部分或全部原消息，请重新发送整个相册。")


def _source_message_missing(error: BadRequest) -> bool:
    return error.message.strip().casefold() in {"message to copy not found", "message to forward not found"}


async def _get_mapping(message: Message, user_id: int, source_side: RelaySide):
    if source_side == "user":
        return await db.get_message_mapping_by_user_endpoint(
            message.chat_id,
            message.message_id,
        )
    return await db.get_message_mapping_by_admin_endpoint(
        message.chat_id,
        message.message_id,
    )


async def _mappings_are_persisted(mappings: Sequence[dict]) -> bool:
    try:
        for expected in mappings:
            by_user = await db.get_message_mapping_by_user_endpoint(
                expected["user_chat_id"],
                expected["user_message_id"],
            )
            if not by_user:
                return False
            by_admin = await db.get_message_mapping_by_admin_endpoint(
                expected["admin_chat_id"],
                expected["admin_message_id"],
            )
            if not (
                by_user == by_admin
                and all(by_user.get(key) == value for key, value in expected.items()
                        if key not in {"fingerprint", "source_update_id"})
            ):
                return False
        return True
    except Exception as error:
        logger.warning("无法确认消息映射是否已经保存: %s", error)
        return False


def _counterpart_id(mapping: dict, source_side: RelaySide) -> int:
    if source_side == "user":
        return mapping["admin_message_id"]
    return mapping["user_message_id"]


async def _build_reply_parameters(
    message: Message,
    user_id: int,
    source_side: RelaySide,
    destination_chat_id: int,
    destination_thread_id: int | None,
) -> Optional[ReplyParameters]:
    replied_message = message.reply_to_message
    if not replied_message:
        external_reply = message.external_reply
        if not (
            external_reply
            and external_reply.chat
            and external_reply.message_id
            and not getattr(external_reply.chat, "is_forum", False)
            and external_reply.chat.id != (destination_chat_id if source_side == "user" else message.chat_id)
        ):
            return None

        if external_reply.chat.type == "supergroup" and await db.get_message_mapping_by_admin_endpoint(
            external_reply.chat.id, external_reply.message_id,
        ):
            return None
        quote = message.quote
        return ReplyParameters(
            message_id=external_reply.message_id,
            chat_id=external_reply.chat.id,
            quote=quote.text if quote else None,
            quote_entities=quote.entities if quote else None,
            quote_position=quote.position if quote else None,
        )

    mapping = await _get_mapping(replied_message, user_id, source_side)
    admin_endpoint = (destination_chat_id, destination_thread_id) if source_side == "user" else (
        message.chat_id, message.message_thread_id,
    )
    user_chat = message.chat_id if source_side == "user" else destination_chat_id
    if not mapping or mapping["user_id"] != user_id or mapping["user_chat_id"] != user_chat or (
        mapping["admin_chat_id"], mapping["thread_id"]
    ) != admin_endpoint:
        return None

    # A historical version may no longer match the user's message. For a
    # current version, allow only a quote within the original body, not its label.
    quote = None if mapping.get("snapshot_changed") else message.quote
    if quote and mapping.get("edit_number"):
        label = f"[E{mapping['edit_number']}]"
        body = replied_message.text or replied_message.caption or ""
        body = "" if body == label else body.removesuffix(f" {label}")
        # Telegram's quote positions count UTF-16 code units, not Python characters.
        if not body.encode("utf-16-le").startswith(quote.text.encode("utf-16-le"), 2 * quote.position):
            quote = None
    return ReplyParameters(
        message_id=_counterpart_id(mapping, source_side),
        allow_sending_without_reply=True,
        quote=quote.text if quote else None,
        quote_entities=quote.entities if quote else None,
        quote_position=quote.position if quote else None,
    )


def _reply_rejected(error: BadRequest) -> bool:
    text = error.message.casefold()
    return any(reason in text for reason in (
        "quote", "reply message", "replied message", "message to be replied", "reply_message_id_invalid",
    ))


def _without_quote(reply_parameters: ReplyParameters) -> ReplyParameters:
    kwargs = {
        "message_id": reply_parameters.message_id,
        "chat_id": reply_parameters.chat_id,
    }
    if reply_parameters.chat_id is None:
        kwargs["allow_sending_without_reply"] = True
    return ReplyParameters(**kwargs)


async def _copy_with_reply_fallback(
    bot,
    message: Message,
    destination_chat_id: int,
    destination_thread_id: Optional[int],
    reply_parameters: Optional[ReplyParameters],
) -> MessageId:
    base_kwargs = {
        "chat_id": destination_chat_id,
        "from_chat_id": message.chat_id,
        "message_id": message.message_id,
        "message_thread_id": destination_thread_id,
        "show_caption_above_media": message.show_caption_above_media,
    }

    attempts = []
    if reply_parameters:
        attempts.append(reply_parameters)
        if reply_parameters.quote is not None:
            attempts.append(_without_quote(reply_parameters))
    attempts.append(None)

    last_error = None
    for parameters in attempts:
        try:
            return await bot.copy_message(
                **base_kwargs,
                reply_parameters=parameters,
            )
        except BadRequest as error:
            if _source_message_missing(error):
                raise SourceMessageMissing from error
            last_error = error
            if parameters is None or not _reply_rejected(error):
                raise
            logger.warning(
                "复制消息时无法保留回复或引用，正在降级重试: %s",
                error,
            )

    raise last_error


async def relay_message(
    bot,
    message: Message,
    destination_chat_id: int,
    user_id: int,
    source_side: RelaySide,
    destination_thread_id: Optional[int] = None,
    source_update_ids: dict[int, int] | None = None,
) -> MessageId:
    existing = await _get_mapping(message, user_id, source_side)
    if existing:
        if existing["user_id"] != user_id:
            raise ValueError("消息端点已属于其他用户")
        return MessageId(_counterpart_id(existing, source_side))

    fingerprint = edit_fingerprint(message) if source_side == "user" else None
    reply_parameters = await _build_reply_parameters(message, user_id, source_side, destination_chat_id, destination_thread_id)
    copied = await _copy_with_reply_fallback(
        bot=bot,
        message=message,
        destination_chat_id=destination_chat_id,
        destination_thread_id=destination_thread_id,
        reply_parameters=reply_parameters,
    )

    mapping = _mapping_for_copy(
        message=message,
        copied_message_id=copied.message_id,
        destination_chat_id=destination_chat_id,
        destination_thread_id=destination_thread_id,
        user_id=user_id,
        source_side=source_side,
        fingerprint=fingerprint,
        source_update_ids=source_update_ids,
    )

    try:
        await db.save_message_mapping(**mapping)
    except Exception:
        if await _mappings_are_persisted([mapping]):
            logger.warning("消息映射保存返回错误，但读回确认已经提交")
            return copied
        try:
            await bot.delete_message(destination_chat_id, copied.message_id)
        except Exception as cleanup_error:
            logger.error(
                "消息映射保存失败后无法删除目标副本 %s:%s: %s",
                destination_chat_id,
                copied.message_id,
                cleanup_error,
            )
        raise
    return copied


def _mapping_for_copy(
    message: Message,
    copied_message_id: int,
    destination_chat_id: int,
    destination_thread_id: Optional[int],
    user_id: int,
    source_side: RelaySide,
    fingerprint: bytes | None,
    source_update_ids: dict[int, int] | None = None,
) -> dict:
    if source_side == "user":
        return {
            "user_id": user_id,
            "user_chat_id": message.chat_id,
            "user_message_id": message.message_id,
            "admin_chat_id": destination_chat_id,
            "admin_message_id": copied_message_id,
            "thread_id": destination_thread_id,
            "origin_side": "user",
            "fingerprint": fingerprint,
            "source_update_id": (source_update_ids or {}).get(message.message_id),
        }
    return {
        "user_id": user_id,
        "user_chat_id": destination_chat_id,
        "user_message_id": copied_message_id,
        "admin_chat_id": message.chat_id,
        "admin_message_id": message.message_id,
        "thread_id": message.message_thread_id,
        "origin_side": "admin",
    }


def _media_params(message: Message):
    common = {
        "caption": message.caption,
        "caption_entities": message.caption_entities,
    }

    if message.photo:
        return "photo", dict(
            media=message.photo[-1].file_id,
            has_spoiler=message.has_media_spoiler,
            show_caption_above_media=message.show_caption_above_media,
            **common,
        )
    if message.video:
        cover = message.video.cover
        return "video", dict(
            media=message.video.file_id,
            width=message.video.width,
            height=message.video.height,
            duration=message.video.duration,
            cover=cover[-1].file_id if cover else None,
            start_timestamp=message.video.start_timestamp,
            has_spoiler=message.has_media_spoiler,
            show_caption_above_media=message.show_caption_above_media,
            **common,
        )
    if message.animation:
        return "animation", dict(
            media=message.animation.file_id,
            width=message.animation.width,
            height=message.animation.height,
            duration=message.animation.duration,
            has_spoiler=message.has_media_spoiler,
            show_caption_above_media=message.show_caption_above_media,
            **common,
        )
    if message.audio:
        return "audio", dict(
            media=message.audio.file_id,
            duration=message.audio.duration,
            performer=message.audio.performer,
            title=message.audio.title,
            **common,
        )
    if message.document:
        return "document", dict(
            media=message.document.file_id,
            **common,
        )
    if message.voice:
        return "voice", dict(media=message.voice.file_id, duration=message.voice.duration, **common)
    if message.video_note:
        return "video_note", dict(media=message.video_note.file_id)
    return None, {}


def _editable_media(message: Message):
    kind, params = _media_params(message)
    media_class = {
        "photo": InputMediaPhoto, "video": InputMediaVideo,
        "animation": InputMediaAnimation, "audio": InputMediaAudio, "document": InputMediaDocument,
    }.get(kind)
    return media_class(**params) if media_class else None


def edit_fingerprint(message: Message) -> bytes | None:
    """Ignore preview refreshes and expiring file references, but include formatting."""
    if message.text is not None:
        data = ["text", message.text, [entity.to_dict() for entity in getattr(message, "entities", ())]]
    else:
        kind, _ = _media_params(message)
        if not kind:
            return None
        media = message.photo[-1] if kind == "photo" else getattr(message, kind)
        data = [kind, media.file_unique_id, message.caption or "",
                [entity.to_dict() for entity in message.caption_entities],
                bool(message.has_media_spoiler), bool(message.show_caption_above_media)]
        if kind == "video":
            data.extend([media.cover[-1].file_unique_id if media.cover else None,
                         media.to_dict().get("start_timestamp")])
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).digest()


def _marked_body(body: str, limit: int, number: int, params: dict) -> str:
    label = f"[E{number}]"
    marked = f"{body} {label}" if body else label
    if len(marked) <= limit:
        return marked
    params["reply_markup"] = InlineKeyboardMarkup([[
        InlineKeyboardButton(label, callback_data=f"edit_label:{number}"),
    ]])
    return body


async def _send_edit_snapshot(bot, message: Message, mapping: dict, number: int):
    params = dict(
        chat_id=mapping["admin_chat_id"], message_thread_id=mapping["thread_id"],
        reply_parameters=ReplyParameters(
            message_id=mapping["admin_message_id"], allow_sending_without_reply=False,
        ),
    )
    if message.text is not None:
        text = _marked_body(message.text, 4096, number, params)
        return await bot.send_message(
            text=text, entities=message.entities, link_preview_options=message.link_preview_options, **params,
        )
    kind, media = _media_params(message)
    media[kind] = media.pop("media")
    caption = _marked_body(message.caption or "", 0 if kind == "video_note" else 1024, number, params)
    if kind != "video_note":
        media["caption"] = caption
    return await getattr(bot, f"send_{kind}")(**media, **params)


async def append_user_edit(bot, message: Message, mapping: dict, update_id: int) -> bool:
    """Non-idempotent send: never retry an ambiguous network error or fall back to another target."""
    mapping_id = mapping["id"]
    number = await db.reserve_edit_number(mapping_id, update_id)
    try:
        sent = await _send_edit_snapshot(bot, message, mapping, number)
    except (BadRequest, Forbidden, RetryAfter) as error:
        logger.warning("Telegram 拒绝编辑记录 %s:%s: %s", mapping_id, number, error)
        await db.finish_user_edit(mapping_id, update_id, None)
        return False
    except Exception:
        logger.exception("无法确认编辑记录 %s:%s 是否送达，不自动重发", mapping_id, number)
        return False

    try:
        await db.finish_user_edit(mapping_id, update_id, sent.message_id)
        return True
    except Exception:
        logger.exception("编辑记录 %s:%s 保存失败，检查提交状态", mapping_id, number)
        chat_id = mapping["admin_chat_id"]
        try:
            saved = await db.get_message_mapping_by_admin_endpoint(chat_id, sent.message_id)
            if saved:
                return saved["id"] == mapping_id and saved.get("edit_number") == number
        except Exception:
            logger.exception("无法读取编辑记录提交状态")
        if sent.message_id != mapping["admin_message_id"]:
            try:
                await bot.delete_message(chat_id, sent.message_id)
                await db.finish_user_edit(mapping_id, update_id, None)
            except Exception:
                logger.exception("编辑记录 %s:%s 回滚失败", mapping_id, number)
        return False


async def _send_media_group_with_reply_fallback(
    bot,
    media: Sequence,
    destination_chat_id: int,
    destination_thread_id: Optional[int],
    reply_parameters: ReplyParameters,
):
    attempts = [reply_parameters]
    if reply_parameters.quote is not None:
        attempts.append(_without_quote(reply_parameters))
    attempts.append(None)

    for parameters in attempts:
        try:
            return await bot.send_media_group(
                chat_id=destination_chat_id,
                media=media,
                message_thread_id=destination_thread_id,
                reply_parameters=parameters,
            )
        except BadRequest as error:
            if parameters is None or not _reply_rejected(error):
                raise
            logger.warning("发送相册时无法保留回复或引用，正在降级重试")


async def relay_media_group(
    bot,
    messages: Sequence[Message],
    destination_chat_id: int,
    user_id: int,
    source_side: RelaySide,
    destination_thread_id: Optional[int] = None,
    source_update_ids: dict[int, int] | None = None,
) -> tuple[MessageId, ...]:
    ordered_messages = sorted(messages, key=lambda item: item.message_id)
    if not ordered_messages:
        raise ValueError("相册消息不能为空")
    if len(ordered_messages) < 2:
        copied = await relay_message(
            bot=bot,
            message=ordered_messages[0],
            destination_chat_id=destination_chat_id,
            destination_thread_id=destination_thread_id,
            user_id=user_id,
            source_update_ids=source_update_ids,
            source_side=source_side,
        )
        return (copied,)

    source_chat_id = ordered_messages[0].chat_id
    media_group_id = ordered_messages[0].media_group_id
    source_thread = ordered_messages[0].message_thread_id
    if not media_group_id or any(
        message.chat_id != source_chat_id
        or message.media_group_id != media_group_id
        or message.message_thread_id != source_thread
        for message in ordered_messages
    ):
        raise ValueError("相册消息必须来自同一聊天和 media_group_id")

    existing_mappings = [
        await _get_mapping(message, user_id, source_side)
        for message in ordered_messages
    ]
    if any(existing_mappings):
        if not all(existing_mappings) or any(
            mapping["user_id"] != user_id for mapping in existing_mappings
        ):
            raise ValueError("相册仅有部分消息已建立映射")
        return tuple(
            MessageId(_counterpart_id(mapping, source_side))
            for mapping in existing_mappings
        )

    fingerprints = [edit_fingerprint(item) if source_side == "user" else None for item in ordered_messages]
    reply_parameters = await _build_reply_parameters(
        ordered_messages[0],
        user_id,
        source_side,
        destination_chat_id,
        destination_thread_id,
    )
    if reply_parameters:
        media = [_editable_media(message) for message in ordered_messages]
        if any(
            item is None or isinstance(item, InputMediaAnimation)
            for item in media
        ):
            raise ValueError("该媒体组合不支持以相册回复格式发送")
        sent_messages = await _send_media_group_with_reply_fallback(
            bot=bot,
            media=media,
            destination_chat_id=destination_chat_id,
            destination_thread_id=destination_thread_id,
            reply_parameters=reply_parameters,
        )
        copied_messages = tuple(
            MessageId(message.message_id) for message in sent_messages
        )
    else:
        try:
            copied_messages = await bot.copy_messages(
                chat_id=destination_chat_id,
                from_chat_id=source_chat_id,
                message_ids=[message.message_id for message in ordered_messages],
                message_thread_id=destination_thread_id,
            )
        except BadRequest as error:
            if _source_message_missing(error):
                raise SourceMessageMissing from error
            raise

    copied_messages = tuple(copied_messages)
    if len(copied_messages) != len(ordered_messages):
        if copied_messages:
            try:
                await bot.delete_messages(
                    destination_chat_id,
                    [message.message_id for message in copied_messages],
                )
            except Exception as cleanup_error:
                logger.error(
                    "相册返回数量异常后无法删除目标副本 %s: %s",
                    destination_chat_id,
                    cleanup_error,
                )
        if reply_parameters is None and len(copied_messages) < len(ordered_messages):
            raise IncompleteAlbumCopy
        raise RuntimeError("Telegram 返回的相册消息数量与源消息不一致")

    mappings = [
        _mapping_for_copy(
            message=message,
            copied_message_id=copied.message_id,
            destination_chat_id=destination_chat_id,
            destination_thread_id=destination_thread_id,
            user_id=user_id,
            source_side=source_side,
            fingerprint=fingerprint,
            source_update_ids=source_update_ids,
        )
        for message, copied, fingerprint in zip(ordered_messages, copied_messages, fingerprints)
    ]
    try:
        await db.save_message_mappings(mappings)
    except Exception:
        if await _mappings_are_persisted(mappings):
            logger.warning("相册映射保存返回错误，但读回确认已经提交")
            return tuple(copied_messages)
        try:
            await bot.delete_messages(
                destination_chat_id,
                [message.message_id for message in copied_messages],
            )
        except Exception as cleanup_error:
            logger.error(
                "相册映射保存失败后无法删除目标副本 %s: %s",
                destination_chat_id,
                cleanup_error,
            )
        raise

    return tuple(copied_messages)


def _is_message_not_modified(error: BadRequest) -> bool:
    return "message is not modified" in str(error).lower()


async def sync_edited_message(
    bot,
    message: Message,
    user_id: int,
    source_side: RelaySide,
) -> bool:
    """Only admin replies and live locations can still be changed in place."""
    if source_side == "user" and not message.location:
        return False
    mapping = await _get_mapping(message, user_id, source_side)
    if not mapping or mapping["user_id"] != user_id or mapping["origin_side"] != source_side:
        return False

    if source_side == "admin" and (mapping["thread_id"] != message.message_thread_id
                                   or mapping["user_chat_id"] != user_id):
        return False

    destination_chat_id = (
        mapping["admin_chat_id"] if source_side == "user" else mapping["user_chat_id"]
    )
    destination_message_id = _counterpart_id(mapping, source_side)

    for attempt in range(len(_EDIT_RETRY_DELAYS) + 1):
        try:
            if message.text is not None:
                await bot.edit_message_text(
                    chat_id=destination_chat_id,
                    message_id=destination_message_id,
                    text=message.text,
                    entities=message.entities,
                    link_preview_options=message.link_preview_options,
                )
            else:
                media = _editable_media(message)
                if media:
                    await bot.edit_message_media(
                        chat_id=destination_chat_id,
                        message_id=destination_message_id,
                        media=media,
                    )
                elif message.voice or message.video_note:
                    await bot.edit_message_caption(
                        chat_id=destination_chat_id,
                        message_id=destination_message_id,
                        caption=message.caption,
                        caption_entities=message.caption_entities,
                        show_caption_above_media=message.show_caption_above_media,
                    )
                elif message.location:
                    location = message.location
                    if location.live_period is None:
                        await bot.stop_message_live_location(
                            chat_id=destination_chat_id,
                            message_id=destination_message_id,
                        )
                    else:
                        await bot.edit_message_live_location(
                            chat_id=destination_chat_id,
                            message_id=destination_message_id,
                            location=location,
                            horizontal_accuracy=location.horizontal_accuracy,
                            heading=location.heading,
                            proximity_alert_radius=location.proximity_alert_radius,
                            live_period=location.live_period,
                        )
                else:
                    return False
            return True
        except BadRequest as error:
            if _is_message_not_modified(error):
                return True
            logger.warning(
                "同步编辑失败 (%s:%s -> %s:%s): %s",
                message.chat_id,
                message.message_id,
                destination_chat_id,
                destination_message_id,
                error,
            )
            return False
        except RetryAfter as error:
            retry_after = error.retry_after
            retry_seconds = (
                retry_after.total_seconds()
                if hasattr(retry_after, "total_seconds")
                else float(retry_after)
            )
            if (
                attempt >= len(_EDIT_RETRY_DELAYS)
                or retry_seconds > _MAX_RETRY_AFTER_SECONDS
            ):
                logger.warning(
                    "同步编辑受到限流且无法及时重试 (%s:%s): %s",
                    message.chat_id,
                    message.message_id,
                    error,
                )
                return False
            await asyncio.sleep(max(0.0, retry_seconds))
        except NetworkError as error:
            if attempt >= len(_EDIT_RETRY_DELAYS):
                logger.warning(
                    "同步编辑在重试后仍失败 (%s:%s -> %s:%s): %s",
                    message.chat_id,
                    message.message_id,
                    destination_chat_id,
                    destination_message_id,
                    error,
                )
                return False
            await asyncio.sleep(_EDIT_RETRY_DELAYS[attempt])

    return False
