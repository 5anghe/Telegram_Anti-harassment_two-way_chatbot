import logging
from collections.abc import Awaitable, Callable
from datetime import datetime

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, ChatMigrated, Forbidden, RetryAfter
from telegram.ext import ContextTypes
from telegram.helpers import escape_markdown

from config import config
from database import models as db, topics


logger = logging.getLogger(__name__)


def build_direct_contact_url(username: str | None) -> str | None:
    if not username:
        return None
    return f"tg://resolve?domain={username}"


def build_user_info_markdown(user) -> str:
    name_parts = [part.strip() for part in [user.first_name or "", user.last_name or ""] if part and part.strip()]
    display_name = " ".join(name_parts) if name_parts else str(user.id)
    username = f"@{user.username}" if user.username else "未设置"
    first_contact = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    escaped_display_name = escape_markdown(display_name, version=2)
    escaped_username = escape_markdown(username, version=2)
    escaped_first_contact = escape_markdown(first_contact, version=2)

    return (
        "*用户信息*\n\n"
        f"*名称:* {escaped_display_name}\n"
        f"*TG ID:* `{user.id}`\n"
        f"*用户名:* {escaped_username}\n"
        f"*首次联系:* {escaped_first_contact}"
    )


def topic_error(error: BadRequest) -> str | None:
    message = error.message.strip().casefold()
    if message in {"message thread not found", "thread not found", "topic not found", "topic_id_invalid"}:
        return "missing"
    if message in {
        "message thread is closed", "thread is closed", "thread has been closed",
        "topic closed", "topic is closed", "topic was closed", "topic_closed",
    }:
        return "closed"
    return None


def topic_link(chat_id: int, thread_id: int) -> str | None:
    group = str(chat_id)
    if group.startswith("-100") and group[4:].isdigit() and thread_id > 1:
        return f"https://t.me/c/{group[4:]}/{thread_id}"
    return None


def is_forum_topic(message) -> bool:
    return bool(message and config.FORUM_GROUP_ID and message.chat_id == config.FORUM_GROUP_ID
                and getattr(message, "is_topic_message", False) and (message.message_thread_id or 0) > 1)


async def get_or_create_thread(update: Update, context: ContextTypes.DEFAULT_TYPE, operation):
    topic = await operation.begin_creation()
    if topic:
        return topic

    user = update.effective_user
    try:
        created = await context.bot.create_forum_topic(
            chat_id=operation.chat_id, name=f"{user.first_name} (ID: {user.id})"[:128],
        )
    except (BadRequest, ChatMigrated, Forbidden, RetryAfter):
        # Telegram explicitly refused the request. Transport errors leave its result unknown.
        await operation.cancel_creation()
        raise

    thread_id = created.message_thread_id
    try:
        await operation.record_created_thread(thread_id, actor_id=config.BOT_ID)
        topic = await operation.activate(thread_id, actor_id=config.BOT_ID)
    except Exception:
        logger.exception("建话题后保存绑定失败 (群 %s，话题 %s，用户 %s)", operation.chat_id, thread_id, user.id)
        topic = await topics.current_topic(operation.chat_id, user.id)
        if not topic or topic.thread_id != thread_id:
            raise

    try:
        await send_user_info_card(update, context, topic.thread_id, topic.generation)
    except Exception:
        logger.exception("发送用户 %s 的信息卡片失败", user.id)
    return topic


async def deliver_to_topic(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    operation: topics.TopicOperation,
    send: Callable[[int], Awaitable[int]],
) -> tuple[topics.Topic, int]:
    topic = await get_or_create_thread(update, context, operation)
    reopened = replaced = False
    while True:
        await operation.ensure()
        if topic.state == "closed" and not reopened:
            reopened = True
            try:
                topic = await _reopen_topic(context, operation, topic)
            except BadRequest as error:
                if topic_error(error) != "missing":
                    raise
                topic = await _record_missing(operation, topic)
        if topic.state == "missing":
            if replaced:
                raise topics.TopicError("替代话题也已失效，请稍后重试。")
            replaced = True
            topic = await get_or_create_thread(update, context, operation)
            continue
        try:
            return topic, await send(topic.thread_id)
        except BadRequest as error:
            state = topic_error(error)
            if state == "closed":
                topic = await _record_closed(operation, topic)
                if not reopened:
                    continue
            elif state == "missing":
                topic = await _record_missing(operation, topic)
                continue
            raise


def is_topic_unchanged(error: BadRequest) -> bool:
    return error.message.strip().casefold() in {"topic_not_modified", "topic not modified", "topic is not modified",
                                                "message is not modified"}


async def _reopen_topic(context, operation, topic):
    try:
        await context.bot.reopen_forum_topic(chat_id=topic.chat_id, message_thread_id=topic.thread_id)
    except BadRequest as error:
        if not is_topic_unchanged(error):
            raise
    return await operation.change_state(topic, "open", action="reopened",
                                        reason="delivery_closed_topic", actor_id=config.BOT_ID)


async def _record_missing(operation, topic):
    return await operation.change_state(topic, "missing", action="invalidated",
                                        reason="telegram_topic_not_found", actor_id=config.BOT_ID)


async def _record_closed(operation, topic):
    if topic.state == "closed":
        return topic
    return await operation.change_state(topic, "closed", action="closed",
                                        reason="telegram_topic_closed", actor_id=config.BOT_ID)


async def build_user_info_card_keyboard(
    user_id: int,
    *,
    generation: int,
    username: str | None = None,
) -> InlineKeyboardMarkup:
    is_blocked, _ = await db.is_blacklisted(user_id)
    is_exempted = await db.is_exempted(user_id)

    if username is None:
        user_data = await db.get_user(user_id)
        username = user_data.get("username") if user_data else None

    suffix = f"{user_id}_{generation}"
    row = [
        InlineKeyboardButton(
            "解除封禁" if is_blocked else "封禁",
            callback_data=f"usercard_block_{suffix}"
        ),
        InlineKeyboardButton(
            "取消豁免" if is_exempted else "豁免",
            callback_data=f"usercard_exempt_{suffix}"
        ),
    ]

    direct_contact_url = build_direct_contact_url(username)
    if direct_contact_url:
        row.append(InlineKeyboardButton("直接联系", url=direct_contact_url))

    return InlineKeyboardMarkup([row, [InlineKeyboardButton("话题历史", callback_data="topic:history")]])


async def send_user_info_card(update: Update, context: ContextTypes.DEFAULT_TYPE, thread_id: int, generation: int):
    user = update.effective_user
    reply_markup = await build_user_info_card_keyboard(user.id, username=user.username, generation=generation)
    info_text = build_user_info_markdown(user)

    photos = None
    try:
        photos = await context.bot.get_user_profile_photos(user.id, limit=1)
    except Exception as e:
        print(f"获取用户头像失败: {e}")

    if photos and photos.total_count > 0:
        try:
            await context.bot.send_photo(
                chat_id=config.FORUM_GROUP_ID,
                photo=photos.photos[0][0].file_id,
                caption=info_text,
                message_thread_id=thread_id,
                parse_mode=ParseMode.MARKDOWN_V2,
                reply_markup=reply_markup
            )
            return
        except Exception as e:
            print(f"发送头像卡片失败，改用文本卡片: {e}")

    await context.bot.send_message(
        chat_id=config.FORUM_GROUP_ID,
        text=info_text,
        message_thread_id=thread_id,
        parse_mode=ParseMode.MARKDOWN_V2,
        reply_markup=reply_markup
    )
