import logging
import re

from telegram.error import TelegramError

from database.verification_settings import get_policy
from handlers.user_handler import finish_verification
from services.media_group_buffer import enqueue_serialized
from services.verification import get_verification_session, wrong_answer

logger = logging.getLogger(__name__)


async def _answer(query, context, session_id: str, index: int):
    policy = await get_policy()
    session = get_verification_session(context.user_data)
    if (
        not session or session.id != session_id or not session.question
        or not session.matches(policy, session.unblock)
        or session.attempts >= session.max_attempts
    ):
        await query.message.reply_text("这道题已经失效，请使用最新的验证消息或重新发消息。")
        return
    if index == session.question.correct_index:
        _, text = await finish_verification(context, query.from_user.id, session)
        keyboard = None
    else:
        text, keyboard = await wrong_answer(context.user_data, policy, session)
    try:
        await query.edit_message_text(text=text, reply_markup=keyboard)
    except TelegramError:
        await query.message.reply_text(text, reply_markup=keyboard)


async def handle_quiz(query, context):
    match = re.fullmatch(r"quiz:([A-Za-z0-9_-]{32}):([0-3])", query.data)
    user_id = query.from_user.id
    if not match or not query.message or query.message.chat_id != user_id:
        await query.answer("请在私聊中使用最新的验证题。", show_alert=True)
        return

    async def process():
        try:
            await _answer(query, context, match[1], int(match[2]))
        except Exception:
            logger.exception("处理用户 %s 的验证题失败", user_id)
            await query.message.reply_text("验证暂时失败，请重新发送消息获取验证入口。")

    if enqueue_serialized(context, user_id, process):
        await query.answer()
    else:
        await query.answer("队列繁忙，请稍后再试。", show_alert=True)
