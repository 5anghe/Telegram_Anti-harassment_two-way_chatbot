import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest

from database import models as db
from database.rate_limit_settings import (
    PENALTIES, TEMPORARY_MINUTES, RateLimitPolicy, get_rate_limit_policy, set_penalty,
)


def rate_limit_panel(policy: RateLimitPolicy):
    message = (
        "限流处罚设置\n\n"
        f"每位用户在 60 秒内最多发送 {policy.per_minute} 条消息，相册按一条计算。\n"
        f"首次超限会收到警告。继续超限时的处理方式为「{PENALTIES[policy.penalty]}」。\n\n"
        "超限消息均不转发，恢复后需重新发送。\n"
        "仅警告不会封禁用户。临时限制到期自动解除，永久封禁需管理员解封。\n\n"
        "点选即保存。更改后再次超限会先按新规则警告，已生效的处罚保持不变。"
    )

    def button(key, label):
        prefix = "✅ " if policy.penalty == key else ""
        return InlineKeyboardButton(prefix + label, callback_data=f"rl:{policy.revision}:{key}")

    rows = [
        [InlineKeyboardButton(f"每分钟上限 · {policy.per_minute} 条", callback_data=f"cfg:{policy.revision}:limit:open")],
        [button("warn", "仅警告")],
        [button(key, f"限制 {minutes} 分钟") for key, minutes in TEMPORARY_MINUTES.items()],
        [button("permanent", "永久封禁")],
        [InlineKeyboardButton("返回主面板", callback_data="panel_back")],
    ]
    return message, InlineKeyboardMarkup(rows)


async def handle_rate_limit_panel(query):
    if not await db.is_admin(query.from_user.id):
        await query.answer("仅管理员可更改限流设置。", show_alert=True)
        return
    if query.data == "panel_rate_limit":
        policy = await get_rate_limit_policy()
        await query.answer()
    else:
        match = re.fullmatch(r"rl:([0-9]{1,12}):([a-z0-9]+)", query.data)
        if not match:
            await query.answer("无效操作，请重新打开面板。", show_alert=True)
            return
        try:
            policy = await set_penalty(int(match[1]), match[2])
        except ValueError as error:
            await query.answer(str(error), show_alert=True)
            policy = await get_rate_limit_policy()
        else:
            await query.answer(f"当前选择为{PENALTIES[policy.penalty]}")
    message, keyboard = rate_limit_panel(policy)
    try:
        await query.edit_message_text(message, reply_markup=keyboard)
    except BadRequest as error:
        if "message is not modified" not in str(error).lower():
            raise
