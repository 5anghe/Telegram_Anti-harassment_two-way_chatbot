"""Administrator settings, with explicit private replies for free-form input."""

import re
import secrets
import time
from dataclasses import replace

from telegram import ForceReply, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest
from telegram.ext import filters

from config import config
from database import models as db
from database.live_settings import DEFAULT_WELCOME, MAX_WELCOME, chat_settings, clean_welcome
from database.rate_limit_settings import rate_settings, set_message_limit
from database.verification_settings import change_policy, get_policy
from handlers.rate_limit_panel import rate_limit_panel
from handlers.verification_panel import verification_panel

NUMBERS = {
    'limit': ('每分钟消息上限', '条', '1 至 600', (5, 10, 15, 30, 60, 120), 'panel_rate_limit'),
    'timeout': ('验证有效期', '秒', '30 至 3600', (60, 120, 180, 300, 600, 900), 'panel_verification'),
    'attempts': ('问答错误上限', '次', '1 至 20', (1, 2, 3, 4, 5, 10), 'panel_verification'),
}
PROMPT_PREFIX = '⚙️ 管理面板输入 · '
_INPUT = 'settings_input'
_DRAFT = 'settings_welcome_draft'
_TTL = 600
_STALE = '设置已更新，请按最新面板重新操作。'


class SettingsReply(filters.MessageFilter):
    def filter(self, message):
        # Also intercept expired prompts and edits so they cannot fall through to the relay.
        original = message.reply_to_message
        return bool(original and original.from_user and original.from_user.id == config.BOT_ID
                    and (original.text or '').startswith(PROMPT_PREFIX))


def _button(label, data):
    return InlineKeyboardButton(label, callback_data=data)


def _welcome_panel():
    state = chat_settings.current
    template = state.welcome or DEFAULT_WELCOME
    text = ('欢迎语设置\n\n' + template + '\n\n'
            '用于 /start 和未注册用户的首次私聊。{name} 会替换为用户的名字。')
    if state.welcome is None:
        text += '\n默认模式下，/start 还会附上 /help 提示。'
    rows = [[_button('编辑欢迎语', f'cfg:{state.revision}:welcome:edit')]]
    if state.welcome is not None:
        rows.append([_button('恢复默认欢迎语', f'cfg:{state.revision}:welcome:reset')])
    rows.append([_button('返回主面板', 'panel_back')])
    return text, InlineKeyboardMarkup(rows)


async def _provider():
    async with db.db_manager.get_connection() as conn:
        async with conn.execute("SELECT value FROM settings WHERE key='ai_provider'") as cursor:
            row = await cursor.fetchone()
    name = row[0] if row else 'gemini'
    if name == 'openai':
        return 'OpenAI', bool(config.OPENAI_API_KEY)
    return 'Gemini', name == 'gemini' and bool(config.GEMINI_API_KEY)


async def _moderation_panel():
    state = chat_settings.current
    provider, configured = await _provider()
    text = (f"AI 内容审查 · {'已开启' if state.ai_enabled else '已关闭'}\n\n"
            f"当前提供商为 {provider}。开启后，待审查的消息内容和支持的图片会发送给模型，可能产生费用。\n"
            '关闭后跳过审查和相关图片处理，不影响 AI 出题或自动回复。')
    if not configured:
        text += '\n\n当前提供商未配置密钥，无法执行审查。请切换至已配置的提供商。'
    action = 'off' if state.ai_enabled else 'on'
    label = '关闭审查' if state.ai_enabled else '开启审查'
    return text, InlineKeyboardMarkup([
        [_button(label, f'cfg:{state.revision}:moderation:{action}')],
        [_button('AI 模型设置', 'panel_ai_settings'), _button('返回主面板', 'panel_back')],
    ])


async def _parent(field):
    if field == 'limit':
        return rate_limit_panel(rate_settings.current)
    if field in ('timeout', 'attempts'):
        return await verification_panel(await get_policy())
    if field == 'moderation':
        return await _moderation_panel()
    return _welcome_panel()


async def _current(field):
    if field == 'limit':
        return rate_settings.current.revision, rate_settings.current.per_minute
    if field in ('timeout', 'attempts'):
        policy = await get_policy()
        return policy.revision, getattr(policy, field)
    return chat_settings.current.revision, None


def _numbers_panel(field, revision, current):
    title, unit, bounds, presets, back = NUMBERS[field]
    prefix = f'cfg:{revision}:{field}:'
    text = f'{title} · 当前 {current} {unit}\n\n可设置 {bounds} {unit}。点选即保存。'
    if field == 'timeout':
        text += '\n同时用于问答达到错误上限后的暂停时间。更改会使未完成的验证失效。'
    elif field == 'attempts':
        text += '\n仅适用于 AI 出题和本地题库。更改会使未完成的验证失效。'
    else:
        text += '\n保留最近 60 秒的发送记录。修改后再次超限会先警告。'
    buttons = [_button(('✅ ' if n == current else '') + f'{n} {unit}', prefix + str(n)) for n in presets]
    return text, InlineKeyboardMarkup([
        buttons[:3], buttons[3:], [_button('自定义数值', prefix + 'edit'), _button('返回', back)],
    ])


async def _save_number(field, revision, value):
    if not re.fullmatch('[0-9]{1,4}', value):
        raise ValueError('请输入范围内的整数。')
    if field == 'limit':
        await set_message_limit(revision, int(value))
    else:
        await change_policy(revision, field, value)


async def _prompt(query, context, field, revision):
    if query.message.chat_id != query.from_user.id:
        await query.answer('请私聊机器人发送 /panel，再打开此设置进行编辑。', show_alert=True)
        return
    if field == 'welcome':
        instructions = (f'欢迎语\n请输入不超过 {MAX_WELCOME} 个字符的纯文本，可使用 {{name}}。'
                        '回复后先预览，确认后才会保存。')
        context.user_data.pop(_DRAFT, None)
    else:
        title, unit, bounds, *_ = NUMBERS[field]
        instructions = f'{title}\n请输入 {bounds} 之间的整数，单位为{unit}。回复即保存。'
    await query.answer()
    prompt = await query.message.reply_text(
        PROMPT_PREFIX + instructions + '\n请在 10 分钟内直接回复这条消息，回复「取消」退出。',
        reply_markup=ForceReply(input_field_placeholder='回复此消息，或输入取消'),
    )
    context.user_data[_INPUT] = (prompt.message_id, time.monotonic() + _TTL, field, revision)


async def handle_settings_reply(update, context):
    message = update.effective_message
    user = update.effective_user
    if (update.edited_message or not user or message.chat_id != user.id
            or not await db.is_admin(user.id)):
        return
    pending = context.user_data.get(_INPUT)
    if not pending or pending[0] != message.reply_to_message.message_id or time.monotonic() >= pending[1]:
        await message.reply_text('该输入已失效，请重新打开 /panel。')
        return
    _, _, field, revision = pending
    value = (message.text or '').strip()
    saved = False
    try:
        if value in ('取消', '/cancel'):
            pass
        elif revision != (await _current(field))[0]:
            raise ValueError(_STALE)
        elif field == 'welcome':
            template = clean_welcome(value)
            nonce = secrets.token_hex(6)
            context.user_data[_DRAFT] = (nonce, time.monotonic() + _TTL, revision, template)
            preview = replace(chat_settings.current, welcome=template).greeting(user.first_name)
            prefix = f'cfg:{revision}:welcome:'
            await message.reply_text('欢迎语预览（尚未保存）\n\n' + preview, reply_markup=InlineKeyboardMarkup([[
                _button('确认保存', prefix + 'save-' + nonce), _button('取消', prefix + 'cancel-' + nonce),
            ]]), disable_web_page_preview=True)
            context.user_data.pop(_INPUT, None)
            return
        else:
            await _save_number(field, revision, value)
            saved = True
    except ValueError as error:
        if revision != (await _current(field))[0]:
            context.user_data.pop(_INPUT, None)
            await message.reply_text('设置已更新，请重新打开 /panel。')
        else:
            await message.reply_text(f'{error}请重新回复原输入提示。')
        return
    context.user_data.pop(_INPUT, None)
    text, keyboard = await _parent(field)
    await message.reply_text(('已保存' if saved else '已取消') + '\n\n' + text, reply_markup=keyboard)


async def handle_settings_panel(query, context):
    if not await db.is_admin(query.from_user.id):
        await query.answer('仅管理员可操作。', show_alert=True)
        return
    if query.data in ('panel_welcome', 'panel_moderation'):
        field = query.data.removeprefix('panel_')
        await query.answer()
    else:
        match = re.fullmatch(r'cfg:([0-9]{1,12}):(limit|timeout|attempts|welcome|moderation):([a-z0-9-]{1,20})', query.data)
        if not match:
            await query.answer('操作无效，请重新打开面板。', show_alert=True)
            return
        revision, field, action = int(match[1]), match[2], match[3]
        current_revision, current = await _current(field)
        try:
            if revision != current_revision:
                raise ValueError(_STALE)
            if action == 'edit' and field != 'moderation':
                return await _prompt(query, context, field, revision)
            if field in NUMBERS and action == 'open':
                await query.answer()
                return await _render(query, _numbers_panel(field, revision, current))
            status = '已保存'
            if field in NUMBERS:
                await _save_number(field, revision, action)
            elif field == 'moderation' and action in ('on', 'off'):
                if action == 'on' and not (await _provider())[1]:
                    raise ValueError('当前提供商未配置密钥，请先切换提供商。')
                await chat_settings.change(revision, ai_filter=action == 'on')
            elif field == 'welcome' and action == 'reset':
                await chat_settings.change(revision, welcome=None)
            elif field == 'welcome' and action.startswith(('save-', 'cancel-')):
                draft = context.user_data.get(_DRAFT)
                if (not draft or draft[0] != action.split('-', 1)[1] or time.monotonic() >= draft[1]
                        or draft[2] != revision or query.message.chat_id != query.from_user.id):
                    raise ValueError('预览已失效，请重新编辑。')
                if action.startswith('save-'):
                    await chat_settings.change(revision, welcome=draft[3])
                else:
                    status = '已取消'
                context.user_data.pop(_DRAFT, None)
            else:
                raise ValueError('操作无效，请重新打开面板。')
        except ValueError as error:
            await query.answer(str(error), show_alert=True)
        else:
            await query.answer(status)
    await _render(query, await _parent(field))


async def _render(query, view):
    text, keyboard = view
    try:
        await query.edit_message_text(text, reply_markup=keyboard, disable_web_page_preview=True)
    except BadRequest as error:
        if 'message is not modified' not in str(error).lower():
            raise
