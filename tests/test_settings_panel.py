import asyncio
import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from telegram import Chat, Message, Update, User
from telegram.ext import Application

from config import config
from database import models as db
from database.live_settings import chat_settings
from database.rate_limit_settings import rate_settings, set_message_limit
from database.verification_settings import get_policy
from handlers import register_handlers, settings_panel, user_handler
from handlers.callback_handler import handle_callback
from handlers.command_handler import main_panel, start
from services.rate_limiter import RateLimiter
from services.verification import get_verification_session, new_session, wrong_answer

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def ctx(tmp_path, monkeypatch):
    for key, value in dict(ADMIN_IDS=[1, 2], FORUM_GROUP_ID=-100, BOT_ID=99,
                           MAX_MESSAGES_PER_MINUTE=30, ENABLE_AI_FILTER=False,
                           VERIFICATION_ENABLED=True, VERIFICATION_TIMEOUT=300,
                           MAX_VERIFICATION_ATTEMPTS=3, GEMINI_API_KEY=None,
                           OPENAI_API_KEY=None).items():
        monkeypatch.setattr(config, key, value)
    monkeypatch.setattr(db.db_manager, 'db_path', str(tmp_path / 'bot.db'))
    await db.db_manager.initialize()
    return SimpleNamespace(user_data={}, bot=AsyncMock())


async def click(ctx, data, user=1, chat=None):
    msg = SimpleNamespace(chat_id=user if chat is None else chat,
                          reply_text=AsyncMock(return_value=SimpleNamespace(message_id=36)))
    query = SimpleNamespace(message=msg, from_user=SimpleNamespace(id=user), data=data,
                            answer=AsyncMock(), edit_message_text=AsyncMock())
    await handle_callback(SimpleNamespace(callback_query=query), ctx)
    query.answer.assert_awaited_once()
    return query


async def reply(ctx, value, *, user=1, prompt=36, edited=False):
    msg = SimpleNamespace(chat_id=user, text=value, reply_to_message=SimpleNamespace(message_id=prompt),
                          reply_text=AsyncMock())
    await settings_panel.handle_settings_reply(SimpleNamespace(
        effective_user=SimpleNamespace(id=user, first_name='李'), effective_message=msg,
        edited_message=edited), ctx)
    return msg.reply_text


def buttons(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row]


async def test_entry_points_and_presets(ctx):
    text, menu = await main_panel()
    assert 'AI 内容审查: 已禁用' in text
    assert {'panel_welcome', 'panel_moderation', 'panel_verification', 'panel_rate_limit'} <= set(buttons(menu))
    for menu, field in [('panel_verification', 'timeout'), ('panel_verification', 'attempts'),
                        ('panel_rate_limit', 'limit')]:
        parent = await click(ctx, menu)
        entry = f'cfg:0:{field}:open'
        assert entry in buttons(parent.edit_message_text.await_args.kwargs['reply_markup'])
        view = await click(ctx, entry)
        assert f'cfg:0:{field}:edit' in buttons(view.edit_message_text.await_args.kwargs['reply_markup'])
    assert not chat_settings.current.ai_enabled and chat_settings.current.welcome is None


async def test_limit_live_window_stale_warning_and_new_revision(ctx):
    limiter = RateLimiter()
    assert await limiter.check_user_rate_limit(20) == (False, None)
    await click(ctx, 'cfg:0:limit:1')
    assert await limiter.check_user_rate_limit(20) == (True, None)
    await click(ctx, 'rl:1:temp15')
    stale = await click(ctx, 'cfg:1:limit:120', user=2)
    assert stale.answer.await_args.kwargs['show_alert']
    assert rate_settings.current.per_minute == 1
    await click(ctx, 'cfg:2:limit:edit')
    assert '600' in (await reply(ctx, '601')).await_args.args[0]
    assert '已保存' in (await reply(ctx, '37')).await_args.args[0]
    assert await limiter.check_user_rate_limit(20) == (False, None)
    await db.db_manager.initialize()
    assert (rate_settings.current.per_minute, rate_settings.current.penalty) == (37, 'temp15')


async def test_concurrent_admin_changes_one_wins(ctx):
    results = await asyncio.gather(set_message_limit(0, 20), set_message_limit(0, 45), return_exceptions=True)
    assert sum(isinstance(r, ValueError) for r in results) == 1
    winner = rate_settings.current
    assert winner.revision == 1 and winner.per_minute in (20, 45)
    await db.db_manager.initialize()
    assert winner == rate_settings.current


async def test_quiz_values_govern_new_sessions_and_cooldown(ctx):
    await click(ctx, 'vp:0:toggle:local')
    await click(ctx, 'vp:1:toggle:turnstile')
    old = await new_session(await get_policy(), unblock=False)
    await click(ctx, 'cfg:2:timeout:edit')
    await reply(ctx, '47')
    await click(ctx, 'cfg:3:attempts:1')
    policy = await get_policy()
    assert policy.methods == ('local',) and not old.matches(policy, False)
    for unblock in (False, True):
        session = await new_session(policy, unblock=unblock)
        assert session.max_attempts == 1 and 46 < session.expires_at - time.monotonic() <= 47
        _, markup = await wrong_answer(ctx.user_data, policy, session)
        assert markup is None
        assert 46 < get_verification_session(ctx.user_data).expires_at - time.monotonic() <= 47
    await db.db_manager.initialize()
    assert await get_policy() == policy


async def test_legacy_rows_use_defaults_without_enabling_ai_or_overwriting_policy(ctx):
    async with db.db_manager.get_connection() as conn:
        for key, obj in [('rate_limit_policy', {'revision': 4, 'penalty': 'warn'}),
                         ('verification_policy', dict(revision=7, first=True, unblock=False,
                                                      enabled=['local'], order=['ai', 'turnstile', 'local']))]:
            await conn.execute('INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)', (key, json.dumps(obj)))
        await conn.commit()
    await db.db_manager.initialize()
    assert (rate_settings.current.penalty, rate_settings.current.per_minute) == ('warn', 30)
    policy = await get_policy()
    assert (policy.methods, policy.unblock, policy.timeout, policy.attempts) == (('local',), False, 300, 3)
    await click(ctx, 'cfg:7:timeout:120')
    assert (await get_policy()).revision == 8
    assert not chat_settings.current.ai_enabled and not chat_settings.current.welcome


async def test_input_is_private_bound_to_prompt_and_admin(ctx, monkeypatch):
    for data in ['panel_welcome', 'panel_moderation', 'cfg:0:timeout:60', 'cfg:0:limit:1',
                 'cfg:0:welcome:edit', 'cfg:0:moderation:on', 'cfg:0:attempts:10']:
        denied = await click(ctx, data, user=12)
        assert denied.answer.await_args.kwargs['show_alert']
        denied.edit_message_text.assert_not_awaited()
    group = await click(ctx, 'cfg:0:limit:edit', chat=-100)
    group.message.reply_text.assert_not_awaited()
    await click(ctx, 'cfg:0:limit:edit')
    await reply(ctx, '9', user=12)
    await reply(ctx, '9', prompt=99)
    await reply(ctx, '9', edited=True)
    monkeypatch.setattr(config, 'ADMIN_IDS', [2])
    await reply(ctx, '9')
    assert rate_settings.current.revision == 0
    monkeypatch.setattr(config, 'ADMIN_IDS', [1])
    await reply(ctx, '取消')
    assert not ctx.user_data


async def test_force_reply_filter_precedes_relay_for_new_and_edited_messages(ctx):
    app = Application.builder().token('99:dummy').build()
    register_handlers(app)
    now = datetime.now(timezone.utc)
    chat = Chat(1, Chat.PRIVATE)
    prompt = Message(36, now, chat, from_user=User(99, 'Bot', True), text=settings_panel.PROMPT_PREFIX + '欢迎语')
    for target in (prompt, None):
        msg = Message(37, now, chat, from_user=User(1, '李', False), text='草稿', reply_to_message=target)
        for update in (Update(1, message=msg), Update(2, edited_message=msg)):
            first = next(handler for handler in app.handlers[0] if handler.check_update(update))
            assert (first.callback is settings_panel.handle_settings_reply) == bool(target)


async def test_welcome_preview_cancel_confirm_reset_and_new_users(ctx, monkeypatch):
    template = '你好 {name}，请留言！\n{other} 保留'
    for action in ['cancel', 'save']:
        await click(ctx, 'cfg:0:welcome:edit')
        assert '1500' in (await reply(ctx, 'a' * 1501)).await_args.args[0]
        preview = await reply(ctx, template)
        assert '你好 李' in preview.await_args.args[0]
        assert chat_settings.current.welcome is None
        command = next(b for b in buttons(preview.await_args.kwargs['reply_markup']) if action + '-' in b)
        await click(ctx, command)
        assert (chat_settings.current.welcome == template) == (action == 'save')
    assert not chat_settings.current.ai_enabled
    await db.db_manager.initialize()
    for uid in [21, 22]:
        user = SimpleNamespace(id=uid, first_name='小王', username=None, last_name=None, language_code='zh')
        msg = SimpleNamespace(message_id=1, chat_id=uid, reply_text=AsyncMock())
        update = SimpleNamespace(effective_user=user, message=msg, effective_message=msg)
        if uid == 21:
            await start(update, ctx)
        else:
            monkeypatch.setattr(user_handler, 'rate_limiter', RateLimiter())
            await user_handler._handle_new_messages([update], ctx)
        assert msg.reply_text.await_args_list[0].args[0] == template.replace('{name}', '小王')
    await click(ctx, 'cfg:1:welcome:reset')
    assert '/help' in chat_settings.current.greeting('test', start=True)


async def test_ai_toggle_key_check_and_live_processing(ctx, monkeypatch):
    query = await click(ctx, 'cfg:0:moderation:on')
    assert '密钥' in query.answer.await_args.args[0]
    assert not chat_settings.current.ai_enabled
    monkeypatch.setattr(config, 'GEMINI_API_KEY', 'dummy')
    monkeypatch.setattr(config, 'OPENAI_API_KEY', 'dummy')
    analyze = AsyncMock(return_value={'is_spam': False})
    monkeypatch.setattr(user_handler.gemini_service, 'analyze_message', analyze)
    msg = SimpleNamespace(chat_id=45, message_id=3, photo=None, sticker=None)
    await click(ctx, 'cfg:0:moderation:on')
    assert await user_handler._message_passes_moderation(msg, ctx, 45)
    assert '已启用' in (await main_panel())[0]
    await db.db_manager.initialize()
    assert chat_settings.current.ai_enabled
    await click(ctx, 'cfg:1:moderation:off')
    assert await user_handler._message_passes_moderation(msg, ctx, 45)
    analyze.assert_awaited_once()
    ctx.bot.send_message.assert_awaited_once()
    assert (await get_policy()).revision == 0


async def test_invalid_buttons_do_not_persist(ctx):
    for item in ['timeout:29', 'timeout:3601', 'attempts:0', 'attempts:21', 'limit:0', 'limit:601',
                 'welcome:save-123', 'limit:1e2', 'moderation:yes']:
        query = await click(ctx, 'cfg:0:' + item)
        assert query.answer.await_args.kwargs['show_alert']
    assert (await get_policy()).revision == chat_settings.current.revision == rate_settings.current.revision == 0
