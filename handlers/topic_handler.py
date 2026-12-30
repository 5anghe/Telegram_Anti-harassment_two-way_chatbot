import logging
import time
from dataclasses import dataclass
from datetime import timezone
from secrets import token_hex

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest

from config import config
from database import models as db, topics
from services.thread_manager import is_forum_topic, is_topic_unchanged, topic_error, topic_link


logger = logging.getLogger(__name__)
_CONFIRM_SECONDS = 120
_PAGE_SIZE = 6
_STATES = {"unknown": "状态未确认", "open": "开启", "closed": "关闭", "missing": "已失效"}


def _id(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 0 < number < (1 << 63) else None


async def _admin_in_forum(user, message):
    return bool(user and not user.is_bot and message and getattr(message, "is_accessible", True) and getattr(message, "date", None)
                and message.chat_id == config.FORUM_GROUP_ID and not getattr(message, "sender_chat", None)
                and await db.is_admin(user.id))


def _topic_label(topic):
    return f"话题 #{topic.thread_id}（{_STATES[topic.state]}，群 {topic.chat_id}）"


async def _show_history(message, user_id, page=0):
    chat_id = message.chat_id
    snapshot, records = await topics.history(chat_id, user_id, _PAGE_SIZE + 1, page * _PAGE_SIZE)
    current = _topic_label(snapshot.current) if snapshot.current else "暂无"
    lines = [f"用户 {user_id} 的话题历史 · 第 {page + 1} 页", f"当前主话题：{current}"]
    if snapshot.legacy_thread:
        lines.append(f"待确认旧话题 #{snapshot.legacy_thread}。确认归属后，可在目标话题内使用 /bind {user_id}。")
    if snapshot.pending_creation:
        thread_id, started_at = snapshot.pending_creation
        target = f"话题 #{thread_id}" if thread_id else "话题 ID 未确认"
        lines.append(f"建话题结果待确认 · {target} · {started_at} UTC")
    if not records:
        lines.append("本页没有已确认归属的话题。")
    keyboard = []
    for topic in records[:_PAGE_SIZE]:
        state = "主话题" if topic.is_current and topic.chat_id == chat_id else "历史话题"
        lines.append(f"{_topic_label(topic)} · {state} · {topic.updated_at} UTC")
        buttons = []
        link = topic_link(topic.chat_id, topic.thread_id) if topic.state != "missing" else None
        if link:
            buttons.append(InlineKeyboardButton(f"打开 #{topic.thread_id}", url=link))
        if topic.chat_id == chat_id and not topic.is_current and topic.state != "missing":
            buttons.append(InlineKeyboardButton("设为主话题", callback_data=f"topic:bind:{user_id}:{topic.thread_id}"))
            if topic.state != "closed":
                buttons.append(InlineKeyboardButton("关闭", callback_data=f"topic:close:{user_id}:{topic.thread_id}"))
        if buttons:
            keyboard.append(buttons)
    pages = []
    if page:
        pages.append(InlineKeyboardButton("上一页", callback_data=f"topic:list:{user_id}:{page - 1}"))
    if len(records) > _PAGE_SIZE:
        pages.append(InlineKeyboardButton("下一页", callback_data=f"topic:list:{user_id}:{page + 1}"))
    if pages:
        keyboard.append(pages)
    await message.reply_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(keyboard) if keyboard else None)


async def topics_command(update, context):
    message = update.message
    if not await _admin_in_forum(update.effective_user, message):
        return
    if context.args:
        user_id = _id(context.args[0]) if len(context.args) == 1 else None
    else:
        topic = await topics.get_topic(message.chat_id, message.message_thread_id)
        user_id = topic.user_id if topic else None
    if not user_id or not await db.get_user(user_id):
        await message.reply_text("请使用 /topics 用户ID 查询话题历史。")
        return
    await _show_history(message, user_id)


async def bind_command(update, context):
    message = update.message
    if not await _admin_in_forum(update.effective_user, message):
        return
    user_id = _id(context.args[0]) if len(context.args) == 1 else None
    if not user_id or not is_forum_topic(message):
        await message.reply_text("请在要保留的普通话题内使用 /bind 用户ID。")
        return
    await _prompt(message, update.effective_user.id, context, "bind", user_id, message.message_thread_id)


@dataclass(frozen=True)
class _Confirmation:
    actor_id: int
    user_id: int
    chat_id: int
    prompt_thread: int | None
    prompt_id: int
    target_thread: int
    action: str
    version: int
    expires_at: float


async def _prompt(message, actor_id, context, action, user_id, thread_id, *, require_known=False):
    chat_id = message.chat_id
    snapshot = await topics.snapshot(chat_id, user_id)
    try:
        target = await topics.check_target(chat_id, thread_id, user_id)
        if require_known and not target:
            raise topics.TopicError("此话题没有已确认的归属。")
        if target and target.is_current:
            raise topics.TopicError("目标已是当前主话题。")
    except topics.TopicError as error:
        await message.reply_text(str(error))
        return

    token = token_hex(12)
    cache = context.bot_data.setdefault("topic_confirmations", {})
    now = time.monotonic()
    for key in [key for key, saved in cache.items() if saved.expires_at <= now]:
        cache.pop(key, None)
    if len(cache) >= 500:
        cache.pop(next(iter(cache)))
    current = _topic_label(snapshot.current) if snapshot.current else "暂无"
    if snapshot.legacy_thread:
        current += f"（待确认旧话题 #{snapshot.legacy_thread}）"
    target_label = _topic_label(target) if target else f"话题 #{thread_id}（群 {chat_id}，归属待确认）"
    if action == "close":
        question = "确认关闭这条历史话题？"
    elif target:
        question = "确认设为主话题？此后的双向转发将使用该话题。"
    else:
        question = "请核对聊天内容和用户 ID。确认此话题确实属于该用户，并设为主话题？"
    prompt = await message.reply_text(
        f"用户 {user_id}\n当前主话题：{current}\n目标：{target_label}\n\n{question}\n请在 2 分钟内确认。",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("确认", callback_data=f"topic:confirm:{token}"),
            InlineKeyboardButton("取消", callback_data=f"topic:cancel:{token}"),
        ]]),
    )
    cache[token] = _Confirmation(actor_id, user_id, chat_id, prompt.message_thread_id, prompt.message_id,
                                 thread_id, action, snapshot.version, time.monotonic() + _CONFIRM_SECONDS)


async def _confirm(query, context, action, token):
    message = query.message
    cache = context.bot_data.get("topic_confirmations", {})
    request = cache.get(token)
    if not request or (request.actor_id, request.chat_id, request.prompt_thread, request.prompt_id) != (
        query.from_user.id, message.chat_id, message.message_thread_id, message.message_id,
    ):
        await query.answer("按钮已失效，或此操作由另一位管理员发起。", show_alert=True)
        return
    cache.pop(token)
    if request.expires_at <= time.monotonic():
        await query.answer("确认已过期，请重新发起。", show_alert=True)
        return
    await query.answer()
    if action == "cancel":
        await query.edit_message_text("已取消话题操作。")
        return
    try:
        async with topics.operation(request.chat_id, request.user_id) as operation:
            if not await _admin_in_forum(query.from_user, message):
                raise topics.TopicError("管理员权限或管理群已变化。")
            await operation.validate_confirmation(request.version, request.expires_at)
            if request.action == "bind":
                await operation.activate(request.target_thread, actor_id=request.actor_id,
                                         expected_version=request.version, expires_at=request.expires_at)
                result = f"已将话题 #{request.target_thread} 设为用户 {request.user_id} 的主话题。"
            else:
                result = await _close_history_topic(context, operation, request)
    except topics.TopicError as error:
        result = str(error)
    except Exception:
        logger.exception("话题操作处理失败")
        result = "未能确认操作结果，请用 /topics 查看话题状态。"
    await query.edit_message_text(result)


async def _close_history_topic(context, operation, request):
    target = await topics.check_target(request.chat_id, request.target_thread, request.user_id)
    if not target or target.is_current or target.state == "closed":
        raise topics.TopicError("目标已变化，请重新查询话题历史。")
    await operation.validate_confirmation(request.version, request.expires_at)
    try:
        await context.bot.close_forum_topic(chat_id=target.chat_id, message_thread_id=target.thread_id)
    except BadRequest as error:
        if topic_error(error) == "missing":
            await operation.change_state(target, "missing", action="invalidated",
                                         reason="telegram_topic_not_found", actor_id=request.actor_id)
            return "Telegram 确认该历史话题已不存在。"
        if topic_error(error) != "closed" and not is_topic_unchanged(error):
            raise
    await operation.change_state(target, "closed", action="closed", reason="admin_confirmed", actor_id=request.actor_id)
    return f"已关闭历史话题 #{target.thread_id}。"


async def handle_topic_callback(query, context):
    message = query.message
    if not await _admin_in_forum(query.from_user, message):
        await query.answer("请在指定管理群以管理员个人账号操作。", show_alert=True)
        return
    _, action, *args = query.data.split(":")
    if action in ("confirm", "cancel") and len(args) == 1:
        await _confirm(query, context, action, args[0])
        return
    if action == "history" and is_forum_topic(message):
        topic = await topics.get_topic(message.chat_id, message.message_thread_id)
        if topic:
            await query.answer()
            await _show_history(message, topic.user_id)
            return
    if len(args) == 2 and (user_id := _id(args[0])):
        if action == "list" and args[1].isascii() and args[1].isdigit() and len(args[1]) <= 8:
            await query.answer()
            await _show_history(message, user_id, int(args[1]))
            return
        if action in ("bind", "close") and (thread_id := _id(args[1])):
            await query.answer()
            await _prompt(message, query.from_user.id, context, action, user_id, thread_id, require_known=True)
            return
    await query.answer("入口已失效，请使用 /topics。", show_alert=True)


async def handle_topic_status(update, context):
    message = update.message
    if not is_forum_topic(message):
        return
    topic = await topics.get_topic(message.chat_id, message.message_thread_id)
    if not topic:
        return
    try:
        async with topics.operation(topic.chat_id, topic.user_id) as operation:
            sender = update.effective_user
            await operation.observe_state(
                topic.thread_id, "closed" if message.forum_topic_closed else "open",
                sender.id if sender and not message.sender_chat else None,
                message.message_id, message.date.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            )
    except topics.TopicError:
        logger.warning("暂时无法记录话题 %s 的 Telegram 状态变更", topic.thread_id)
