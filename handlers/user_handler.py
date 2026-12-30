import logging

from telegram import ReplyParameters, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes
from database.live_settings import chat_settings
from database import models as db
from database.verification_settings import get_policy
from database.rate_limit_settings import TEMPORARY_MINUTES, get_rate_limit_policy
from services.verification import (
    VerificationSession, clear_verification_session, get_verification_session, verification_prompt,
)
from services.thread_manager import get_or_create_thread
from services.gemini_service import gemini_service
from services.media_group_buffer import (
    enqueue_message,
    has_active_queue,
    replace_buffered_update,
)
from services.message_relay import relay_media_group, relay_message, sync_edited_message
from utils.media_converter import sticker_to_image
from services.rate_limiter import rate_limiter
from config import config


logger = logging.getLogger(__name__)


async def handle_invalid_thread(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    pending_updates=None,
):
    await db.reset_user_relay_state(user_id)
    context.user_data['pending_updates'] = [pending_updates or [update]]
    policy = await get_policy()
    if not policy.first:
        await update.effective_message.reply_text("您的话题需要重新创建。请再发送一条消息以重试。")
        return
    prompt, keyboard = await verification_prompt(context.user_data, policy)
    await update.effective_message.reply_text(
        f"您的话题需要重新创建。\n\n{prompt}", reply_markup=keyboard
    )

async def _resend_message(update: Update, context: ContextTypes.DEFAULT_TYPE, thread_id: int):
    return await relay_message(
        bot=context.bot,
        message=update.effective_message,
        destination_chat_id=config.FORUM_GROUP_ID,
        destination_thread_id=thread_id,
        user_id=update.effective_user.id,
        source_side="user",
    )


async def _message_passes_moderation(
    message,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    rejection_action: str = "转发",
) -> bool:
    if not chat_settings.current.ai_enabled or await db.is_exempted(user_id):
        return True

    image_bytes = None
    if message.photo:
        photo_file = await message.photo[-1].get_file()
        image_bytes = await photo_file.download_as_bytearray()
    elif message.sticker and not message.sticker.is_animated and not message.sticker.is_video:
        sticker_file = await message.sticker.get_file()
        sticker_bytes = await sticker_file.download_as_bytearray()
        image_bytes = await sticker_to_image(sticker_bytes)

    analyzing_message = await context.bot.send_message(
        chat_id=message.chat_id,
        text="正在通过AI分析内容是否包含垃圾信息...",
        reply_to_message_id=message.message_id,
    )
    analysis_result = await gemini_service.analyze_message(message, image_bytes)
    if analysis_result.get("is_spam"):
        await db.save_filtered_message(
            user_id=user_id,
            message_id=message.message_id,
            content=message.text or message.caption,
            reason=analysis_result.get("reason"),
            media_type=message.photo and "photo" or message.sticker and "sticker",
            media_file_id=(
                message.photo and message.photo[-1].file_id
                or message.sticker and message.sticker.file_id
            ),
        )
        reason = analysis_result.get("reason", "未提供原因")
        await analyzing_message.edit_text(
            f"您的消息已被系统拦截，因此未{rejection_action}\n\n原因：{reason}"
        )
        return False

    try:
        await analyzing_message.delete()
    except Exception:
        logger.exception("清理内容审查状态消息失败，继续转发原消息")
    return True

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.effective_user:
        return
    accepted = await enqueue_message(
        update,
        context,
        scope="user",
        callback=_handle_new_messages,
        conversation_id=update.effective_user.id,
    )
    if not accepted:
        await update.message.reply_text(
            "当前消息队列繁忙，这条消息尚未传递，请稍后重新发送。"
        )


async def _handle_excess_message(message, context, user_id: int, warned_revision: int | None):
    policy = await get_rate_limit_policy()
    minutes = TEMPORARY_MINUTES.get(policy.penalty)
    if warned_revision != policy.revision:
        if policy.penalty == "permanent":
            consequence = "继续超限将被永久封禁。"
        elif minutes:
            consequence = f"继续超限将被限制发言 {minutes} 分钟。"
        else:
            consequence = "恢复前，超限消息不会转发，也不再重复提醒。"
        await message.reply_text(
            f"发送过于频繁，每分钟最多 {policy.per_minute} 条消息。\n"
            f"本次消息未转发，请稍后重新发送。{consequence}"
        )
        # Only escalate after Telegram accepted the warning for this exact policy.
        await rate_limiter.mark_user_warned(user_id, policy.revision)
        return

    if policy.penalty == "permanent":
        await db.add_to_blacklist(
            user_id, reason="忽略速率限制警告，多次超出限制",
            blocked_by=config.BOT_ID, permanent=True,
        )
        await db.set_user_blacklist_strikes(user_id, 99)
        notice = "您在收到警告后仍然超限，已被永久封禁。如有疑问请联系管理员。"
    elif minutes:
        await db.limit_user_temporarily(user_id, minutes)
        notice = f"您在收到警告后仍然超限，已限制发言 {minutes} 分钟。到期后请重新发送消息。"
    else:
        return
    clear_verification_session(context.user_data)
    await rate_limiter.clear_user_warning(user_id)
    await message.reply_text(notice)


async def _handle_new_messages(updates, context: ContextTypes.DEFAULT_TYPE):
    updates = sorted(updates, key=lambda item: item.effective_message.message_id)
    update = updates[0]
    message = update.effective_message
    user = update.effective_user

    is_blocked, is_permanent, remaining = await db.delivery_restrictions(user.id)
    if remaining and not is_permanent:
        await message.reply_text(f"发言暂时受限，还剩 {remaining} 秒。到期后请重新发送消息。")
        return
    if is_blocked:
        if is_permanent:
            await message.reply_text("你已被永久封禁，如有疑问请联系管理员。")
            return
        policy = await get_policy()
        if not policy.unblock:
            await message.reply_text("自动解封功能已禁用。请联系管理员进行申诉。")
            return

        prompt, keyboard = await verification_prompt(context.user_data, policy, unblock=True)
        await message.reply_text(prompt, reply_markup=keyboard)
        return

    over_limit, warned_revision = await rate_limiter.check_user_rate_limit(user.id)
    if over_limit:
        await _handle_excess_message(message, context, user.id, warned_revision)
        return

    user_data = await db.get_user(user.id)
    if not user_data:
        await db.add_user(
            user_id=user.id,
            username=user.username,
            first_name=user.first_name,
            last_name=user.last_name,
            language_code=user.language_code,
        )
        await message.reply_text(chat_settings.current.greeting(user.first_name))
        user_data = await db.get_user(user.id)
    else:
        await db.update_user_profile(
            user_id=user.id,
            username=user.username,
            first_name=user.first_name,
            last_name=user.last_name,
            language_code=user.language_code,
        )

    if not user_data.get("is_verified"):
        policy = await get_policy()
        if policy.first:
            _append_pending_batch(context, updates)
            prompt, keyboard = await verification_prompt(context.user_data, policy)
            await message.reply_text(prompt, reply_markup=keyboard)
            return
        clear_verification_session(context.user_data)

    if _pending_batches(context):
        _append_pending_batch(context, updates)
        await _forward_pending_batches(context, user.id)
        return

    try:
        outcome = await _forward_verified_messages(updates, context, user.id)
    except Exception:
        if not _pending_batches(context):
            context.user_data["pending_updates"] = [list(updates)]
        raise
    if outcome is False and not _pending_batches(context):
        context.user_data["pending_updates"] = [list(updates)]


def _pending_batches(context: ContextTypes.DEFAULT_TYPE) -> list[list[Update]]:
    pending = context.user_data.get("pending_updates")
    legacy_pending = context.user_data.pop("pending_update", None)
    if not pending:
        batches = [[legacy_pending]] if legacy_pending else []
        if batches:
            context.user_data["pending_updates"] = batches
        return batches
    if isinstance(pending[0], (list, tuple)):
        batches = pending
    else:
        batches = [list(pending)]

    if legacy_pending:
        batches.insert(0, [legacy_pending])
    context.user_data["pending_updates"] = batches
    return batches


def _append_pending_batch(context: ContextTypes.DEFAULT_TYPE, updates) -> None:
    batch = sorted(
        updates,
        key=lambda item: item.effective_message.message_id,
    )
    batches = _pending_batches(context)
    batches.append(batch)
    context.user_data["pending_updates"] = batches


def _is_missing_thread_error(error: BadRequest) -> bool:
    error_text = error.message.lower()
    return any(
        marker in error_text
        for marker in (
            "thread not found",
            "topic not found",
        )
    )


def _is_closed_thread_error(error: BadRequest) -> bool:
    error_text = error.message.lower()
    return any(
        marker in error_text
        for marker in (
            "thread is closed",
            "thread has been closed",
            "topic closed",
            "topic is closed",
            "topic was closed",
            "topic_closed",
        )
    )


async def _forward_verified_messages(
    updates,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
):
    updates = sorted(updates, key=lambda item: item.effective_message.message_id)
    update = updates[0]
    messages = [item.effective_message for item in updates]

    for message in messages:
        if not await _message_passes_moderation(message, context, user_id):
            return True

    is_media_group = len(messages) > 1 and bool(messages[0].media_group_id)
    thread_id, _ = await get_or_create_thread(update, context)
    if not thread_id:
        await messages[0].reply_text("无法创建或找到您的话题，请联系管理员。")
        return False

    forwarded_message_id = None
    for attempt in range(2):
        try:
            if is_media_group:
                copied_messages = await relay_media_group(
                    bot=context.bot,
                    messages=messages,
                    destination_chat_id=config.FORUM_GROUP_ID,
                    destination_thread_id=thread_id,
                    user_id=user_id,
                    source_side="user",
                )
                forwarded_message_id = copied_messages[0].message_id
            else:
                copied = await _resend_message(update, context, thread_id)
                forwarded_message_id = copied.message_id
            break
        except BadRequest as error:
            if attempt == 0 and _is_closed_thread_error(error):
                try:
                    await context.bot.reopen_forum_topic(
                        chat_id=config.FORUM_GROUP_ID,
                        message_thread_id=thread_id,
                    )
                except BadRequest as reopen_error:
                    if "not modified" not in reopen_error.message.lower():
                        logger.warning("重新打开话题 %s 失败: %s", thread_id, reopen_error)
                        await messages[0].reply_text(
                            "您的话题暂时无法重新打开，请稍后再试。"
                        )
                        return False
                except Exception:
                    logger.exception("重新打开话题 %s 时发生错误", thread_id)
                    await messages[0].reply_text(
                        "您的话题暂时无法重新打开，请稍后再试。"
                    )
                    return False
                continue
            if _is_missing_thread_error(error):
                await handle_invalid_thread(
                    update,
                    context,
                    user_id,
                    pending_updates=updates,
                )
            else:
                logger.warning("发送消息时发生 Telegram 错误: %s", error)
                await messages[0].reply_text("发送消息时发生未知错误，请稍后再试。")
            return False
        except Exception:
            logger.exception("发送消息或保存映射失败")
            await messages[0].reply_text("发送消息时发生未知错误，请稍后再试。")
            return False

    if forwarded_message_id is None:
        return False

    try:
        await _send_autoreply_if_enabled(
            update=update,
            context=context,
            user_id=user_id,
            thread_id=thread_id,
            forwarded_message_id=forwarded_message_id,
        )
    except Exception:
        logger.exception("自动回复发送失败，原始消息已成功转发")
    return True


async def finish_verification(context, user_id: int, session: VerificationSession) -> tuple[bool, str]:
    """Called in the same per-user queue as new messages, for all verification methods."""
    if get_verification_session(context.user_data) != session:
        return False, "验证已失效，请重新发送消息。"
    completed = await db.complete_verification(
        user_id, unblock=session.unblock, revision=session.revision, method=session.method,
    )
    clear_verification_session(context.user_data)
    if not completed:
        return False, "账号状态或验证设置已变化，请重新发送消息。"
    if _pending_batches(context):
        try:
            await _forward_pending_batches(context, user_id)
        except Exception:
            logger.exception("用户 %s 验证通过后处理暂存消息失败", user_id)
    if _pending_batches(context):
        return True, "验证已通过。请查看聊天中的发送状态，暂存消息可在下次发消息时重试。"
    if session.unblock:
        return True, "验证已通过，临时限制已解除。请返回聊天重新发送消息。"
    return True, "验证已通过。您可以返回聊天继续发送消息。"


async def _forward_pending_batches(
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
) -> bool:
    batches = [list(batch) for batch in _pending_batches(context)]
    if not batches:
        return False

    context.user_data.pop("pending_update", None)
    context.user_data["pending_updates"] = batches
    while batches:
        active_batches = batches
        outcome = await _forward_verified_messages(
            batches[0],
            context,
            user_id,
        )
        if outcome is False:
            if context.user_data.get("pending_updates") is not active_batches:
                replacement = [
                    list(batch) for batch in _pending_batches(context)
                ]
                context.user_data["pending_updates"] = replacement + batches[1:]
            return False
        batches = batches[1:]
        if batches:
            context.user_data["pending_updates"] = batches
        else:
            context.user_data.pop("pending_updates", None)
    return True


async def _delete_message_safely(bot, chat_id: int, message_id: int):
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception as error:
        logger.warning("清理未配对消息 %s:%s 失败: %s", chat_id, message_id, error)


async def _send_autoreply_if_enabled(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    thread_id: int,
    forwarded_message_id: int,
):
    message = update.effective_message
    if not message.text or not await db.get_autoreply_enabled():
        return

    knowledge_base_content = await db.get_all_knowledge_content()
    if not knowledge_base_content:
        return
    autoreply_text = await gemini_service.generate_autoreply(
        message.text,
        knowledge_base_content,
    )
    if not autoreply_text:
        return

    reply_parameters = ReplyParameters(
        message_id=message.message_id,
        allow_sending_without_reply=True,
    )
    try:
        user_autoreply = await message.reply_text(
            autoreply_text,
            parse_mode="Markdown",
            reply_parameters=reply_parameters,
        )
    except BadRequest as error:
        error_text = error.message.lower()
        if not any(
            marker in error_text
            for marker in (
                "can't parse entities",
                "can't find end",
                "unsupported start tag",
                "unsupported end tag",
            )
        ):
            raise
        logger.warning("自动回复 Markdown 解析失败，使用纯文本: %s", error)
        user_autoreply = await message.reply_text(
            autoreply_text,
            reply_parameters=reply_parameters,
        )

    try:
        admin_autoreply = await context.bot.send_message(
            chat_id=config.FORUM_GROUP_ID,
            text=user_autoreply.text,
            entities=user_autoreply.entities,
            message_thread_id=thread_id,
            reply_parameters=ReplyParameters(
                message_id=forwarded_message_id,
                allow_sending_without_reply=True,
            ),
        )
    except Exception as error:
        logger.warning("管理员侧自动回复发送失败，撤销用户侧消息: %s", error)
        await _delete_message_safely(
            context.bot,
            message.chat_id,
            user_autoreply.message_id,
        )
        return

    try:
        await db.save_message_mapping(
            user_id=user_id,
            user_chat_id=message.chat_id,
            user_message_id=user_autoreply.message_id,
            admin_chat_id=config.FORUM_GROUP_ID,
            admin_message_id=admin_autoreply.message_id,
            thread_id=thread_id,
            origin_side="admin",
        )
    except Exception:
        logger.exception("自动回复映射保存失败，撤销两侧消息")
        await _delete_message_safely(
            context.bot,
            message.chat_id,
            user_autoreply.message_id,
        )
        await _delete_message_safely(
            context.bot,
            config.FORUM_GROUP_ID,
            admin_autoreply.message_id,
        )


def _replace_pending_update(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    message = update.edited_message
    if not message:
        return False

    for batch in _pending_batches(context):
        for index, pending_update in enumerate(batch):
            pending_message = pending_update.effective_message
            if (
                pending_message
                and pending_message.chat_id == message.chat_id
                and pending_message.message_id == message.message_id
            ):
                batch[index] = update
                batch.sort(
                    key=lambda item: item.effective_message.message_id
                )
                return True

    legacy_pending = context.user_data.get("pending_update")
    legacy_message = legacy_pending and legacy_pending.effective_message
    if (
        legacy_message
        and legacy_message.chat_id == message.chat_id
        and legacy_message.message_id == message.message_id
    ):
        context.user_data["pending_update"] = update
        return True

    return False


async def handle_edited_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.edited_message
    user = update.effective_user
    if not message or not user:
        return

    if (
        not has_active_queue(context, user.id)
        and _replace_pending_update(update, context)
    ):
        return

    if replace_buffered_update(
        update,
        context,
        scope="user",
        conversation_id=user.id,
    ):
        return

    accepted = await enqueue_message(
        update,
        context,
        scope="user-edit",
        callback=_handle_user_edit_batch,
        conversation_id=user.id,
    )
    if not accepted:
        await message.reply_text(
            "当前消息队列繁忙，这次编辑尚未同步，请稍后再次编辑。",
            reply_parameters=ReplyParameters(
                message_id=message.message_id,
                allow_sending_without_reply=True,
            ),
        )


async def _handle_user_edit_batch(updates, context: ContextTypes.DEFAULT_TYPE):
    await _handle_edited_message_now(updates[-1], context)


async def _handle_edited_message_now(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    message = update.edited_message
    user = update.effective_user
    if not message or not user:
        return

    if _replace_pending_update(update, context):
        return

    mapping = await db.get_message_mapping_by_user_endpoint(
        message.chat_id,
        message.message_id,
    )
    if not mapping or mapping["user_id"] != user.id:
        return

    is_blocked, _, remaining = await db.delivery_restrictions(user.id)
    if is_blocked or remaining:
        return

    if not await _message_passes_moderation(
        message,
        context,
        user.id,
        rejection_action="同步编辑",
    ):
        try:
            await context.bot.send_message(
                chat_id=mapping["admin_chat_id"],
                message_thread_id=mapping["thread_id"],
                text="用户对这条消息的编辑未通过内容审查，当前仍保留上一版本。",
                reply_parameters=ReplyParameters(
                    message_id=mapping["admin_message_id"],
                    allow_sending_without_reply=True,
                ),
            )
        except Exception:
            logger.exception("发送用户编辑拦截通知失败")
        return

    synced = await sync_edited_message(
        bot=context.bot,
        message=message,
        user_id=user.id,
        source_side="user",
    )
    if not synced:
        await message.reply_text(
            "这次编辑未能同步到管理员侧，请稍后再次编辑或重新发送。",
            reply_parameters=ReplyParameters(
                message_id=message.message_id,
                allow_sending_without_reply=True,
            ),
        )
