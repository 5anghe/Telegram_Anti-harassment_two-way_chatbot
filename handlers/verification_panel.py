import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest

from config import config
from database import models as db
from database.verification_settings import METHOD_NAMES, VerificationPolicy, change_policy, get_policy
from services.verification import verification_configured


async def verification_panel(policy: VerificationPolicy):
    async with db.db_manager.get_connection() as conn:
        async with conn.execute("SELECT value FROM settings WHERE key='ai_provider'") as cursor:
            row = await cursor.fetchone()
    provider = row[0] if row else "gemini"
    available = {
        "turnstile": verification_configured(),
        "ai": bool({"gemini": config.GEMINI_API_KEY, "openai": config.OPENAI_API_KEY}.get(provider)),
        "local": True,
    }
    methods = [METHOD_NAMES[m] for m in policy.methods if available[m]]
    lines = [
        "人机验证管理",
        "",
        "验证顺序  " + (" → ".join(methods) or "暂无已配置的验证方式"),
        "AI 提供商  " + ("OpenAI" if provider == "openai" else "Gemini"),
    ]
    for key in policy.methods:
        if not available[key]:
            lines.append(f"⚠️ {METHOD_NAMES[key]} 配置不完整，已跳过。")
    if not methods and (policy.first or policy.unblock):
        lines.append("当前无法完成验证，建议启用本地题库。")
    lines.extend([
        "",
        "🟢 开启　⚪ 关闭",
        "点击名称切换开关，用 ↑ ↓ 调整优先级。",
        "仅在服务不可用时尝试下一项，答错不会切换。",
        "更改后旧验证入口失效，已通过的用户无需重验。",
        f"问答连续答错 {policy.attempts} 次后暂停 {policy.timeout} 秒。",
    ])

    def button(label, action, target):
        return InlineKeyboardButton(label, callback_data=f"vp:{policy.revision}:{action}:{target}")

    def switch(name, key, enabled):
        return button(f"{'🟢' if enabled else '⚪'} {name}", "toggle", key)

    rows = [[switch("首次验证", "first", policy.first), switch("自助解封", "unblock", policy.unblock)]]
    for index, key in enumerate(policy.order):
        row = [switch(METHOD_NAMES[key], key, key in policy.enabled)]
        if index:
            row.append(button("↑ 上移", "up", key))
        if index < len(policy.order) - 1:
            row.append(button("↓ 下移", "down", key))
        rows.append(row)
    rows.append([
        InlineKeyboardButton(f"有效期 {policy.timeout} 秒", callback_data=f"cfg:{policy.revision}:timeout:open"),
        InlineKeyboardButton(f"答错上限 {policy.attempts} 次", callback_data=f"cfg:{policy.revision}:attempts:open"),
    ])
    rows.append([
        InlineKeyboardButton("AI 模型设置", callback_data="panel_ai_settings"),
        InlineKeyboardButton("返回主面板", callback_data="panel_back"),
    ])
    return "\n".join(lines), InlineKeyboardMarkup(rows)


async def handle_verification_panel(query):
    if not await db.is_admin(query.from_user.id):
        await query.answer("仅管理员可更改人机验证设置。", show_alert=True)
        return
    if query.data == "panel_verification":
        policy = await get_policy()
        await query.answer()
    else:
        match = re.fullmatch(r"vp:(\d{1,12}):(toggle|up|down):(first|unblock|turnstile|ai|local)", query.data)
        if not match:
            await query.answer("无效操作，请重新打开面板。", show_alert=True)
            return
        try:
            policy = await change_policy(int(match[1]), match[2], match[3])
        except ValueError as error:
            await query.answer(str(error), show_alert=True)
            policy = await get_policy()
        else:
            await query.answer("已保存")
    message, keyboard = await verification_panel(policy)
    try:
        await query.edit_message_text(message, reply_markup=keyboard)
    except BadRequest as error:
        if "message is not modified" not in str(error).lower():
            raise
