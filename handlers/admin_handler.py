import logging
from functools import partial

from telegram import ReplyParameters, Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import TelegramError
from telegram.ext import ContextTypes
from database import models as db, topics
from services.media_group_buffer import enqueue_message, replace_buffered_update
from services.message_relay import UncopyableSource, relay_media_group, relay_message, sync_edited_message
from services.thread_manager import is_forum_topic, topic_link


logger = logging.getLogger(__name__)


async def _authorized(update):
    message = update.effective_message
    user = update.effective_user
    return bool(is_forum_topic(message) and user and not user.is_bot and not message.sender_chat
                and await db.is_admin(user.id))


async def _warn_undelivered(message, context, topic, text):
    if topic:
        current = await topics.current_topic(topic.chat_id, topic.user_id)
        if current and current.thread_id != topic.thread_id:
            link = topic_link(current.chat_id, current.thread_id)
            if link:
                text += f"\n当前主话题：{link}"
    try:
        await message.reply_text(text, reply_parameters=ReplyParameters(
            message_id=message.message_id, allow_sending_without_reply=True,
        ))
    except TelegramError:
        # A deleted/closed topic may also reject the warning. Keep it within the admin group.
        try:
            await context.bot.send_message(chat_id=message.chat_id,
                                           text=f"话题 #{message.message_thread_id}：{text}")
        except TelegramError:
            logger.exception("无法发出话题 %s 的未送达通知", message.message_thread_id)


def _same_binding(topic, expected):
    return bool(topic and topic.is_current and topic.user_id == expected.user_id
                and topic.generation == expected.generation)


def _reply_scope(topic):
    return f"admin:{topic.chat_id}:{topic.thread_id}:{topic.generation}"


async def _enqueue_admin(update, context, *, edited):
    if not await _authorized(update):
        return
    message = update.effective_message
    topic = await topics.get_topic(message.chat_id, message.message_thread_id)
    if not topic or not topic.is_current:
        await _warn_undelivered(message, context, topic, "未送达：此话题没有可用的主绑定。可用 /topics 查询历史。")
        return

    scope = _reply_scope(topic)
    if edited and replace_buffered_update(update, context, scope=scope, conversation_id=topic.user_id):
        return
    callback = partial(_deliver_admin_messages, expected=topic, edited=edited)
    if not await enqueue_message(update, context, scope=f"{scope}:edit" if edited else scope,
                                 callback=callback, conversation_id=topic.user_id):
        await _warn_undelivered(message, context, topic, "未送达：消息队列繁忙，请稍后重试。")


async def handle_admin_reply(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _enqueue_admin(update, context, edited=False)


async def handle_admin_edit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _enqueue_admin(update, context, edited=True)


async def _deliver_admin_messages(updates, context, *, expected, edited):
    first = updates[0].effective_message
    try:
        async with topics.operation(expected.chat_id, expected.user_id) as operation:
            for update in updates:
                message = update.effective_message
                if not await _authorized(update) or (message.chat_id, message.message_thread_id) != (
                    expected.chat_id, expected.thread_id,
                ):
                    raise topics.TopicError("账号权限或话题已变化。")
            current = await topics.get_topic(expected.chat_id, expected.thread_id)
            if not _same_binding(current, expected):
                raise topics.TopicError("话题绑定已变化，请在当前主话题重新发送。")
            await operation.ensure()
            if edited:
                if not await sync_edited_message(context.bot, first, expected.user_id, source_side="admin"):
                    raise topics.TopicError("编辑未同步，请稍后重试或重新发送。")
                return
            relay_args = dict(bot=context.bot, destination_chat_id=expected.user_id,
                              user_id=expected.user_id, source_side="admin")
            if len(updates) == 1:
                await relay_message(message=first, **relay_args)
            else:
                await relay_media_group(messages=[update.effective_message for update in updates], **relay_args)
    except UncopyableSource as error:
        await _warn_undelivered(first, context, expected, str(error))
    except topics.TopicError as error:
        await _warn_undelivered(first, context, expected, f"未送达：{error}")
    except Exception:
        logger.exception("向用户 %s 转发管理群消息失败", expected.user_id)
        await _warn_undelivered(first, context, expected, "未能确认消息送达，请稍后重试。")


async def _format_filtered_messages(messages, page: int, total_pages: int):
    response = f"被过滤的消息 (第 {page}/{total_pages} 页):\n\n"
    
    for idx, msg in enumerate(messages, 1):
        first_name = msg.get('first_name') or 'N/A'
        username = msg.get('username') or 'N/A'
        reason = msg.get('reason') or 'N/A'
        content = msg.get('content') or 'N/A'
        filtered_at = msg.get('filtered_at') or 'N/A'

        if content and len(content) > 100:
            content = content[:100] + "..."
        
        response += (
            f"【{idx}】\n"
            f"用户: {first_name} (@{username})\n"
            f"原因: {reason}\n"
            f"内容: {content}\n"
            f"时间: {filtered_at}\n\n"
        )
    
    return response

async def _get_filtered_messages_keyboard(page: int, total_pages: int, callback_prefix: str = "filtered_page_"):
    keyboard = []
    
    if total_pages <= 1:
        return None
    
    buttons = []
    
    if page > 1:
        buttons.append(InlineKeyboardButton("上一页", callback_data=f"{callback_prefix}{page - 1}"))
    
    if page < total_pages:
        buttons.append(InlineKeyboardButton("下一页", callback_data=f"{callback_prefix}{page + 1}"))
    
    if buttons:
        keyboard.append(buttons)
    
    return InlineKeyboardMarkup(keyboard) if keyboard else None

async def view_filtered(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await db.is_admin(update.effective_user.id):
        await update.message.reply_text("您没有权限执行此操作。")
        return

    MESSAGES_PER_PAGE = 5
    page = 1

    total_count = await db.get_filtered_messages_count()
    
    if total_count == 0:
        await update.message.reply_text("没有找到被过滤的消息。")
        return
    
    total_pages = (total_count + MESSAGES_PER_PAGE - 1) // MESSAGES_PER_PAGE

    offset = (page - 1) * MESSAGES_PER_PAGE

    messages = await db.get_filtered_messages(MESSAGES_PER_PAGE, offset)
    
    if not messages:
        await update.message.reply_text("没有找到被过滤的消息。")
        return

    response = await _format_filtered_messages(messages, page, total_pages)

    keyboard = await _get_filtered_messages_keyboard(page, total_pages)

    if keyboard:
        await update.message.reply_text(response, reply_markup=keyboard)
    else:
        await update.message.reply_text(response)
