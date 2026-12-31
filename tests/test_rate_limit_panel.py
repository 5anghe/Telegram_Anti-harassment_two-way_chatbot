from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from telegram import MessageId, Update
from telegram.error import NetworkError

from config import config
from database import models as db
from database.rate_limit_settings import (
    TEMPORARY_MINUTES, RateLimitPolicy, get_rate_limit_policy, set_penalty,
)
from database.verification_settings import get_policy
from handlers import user_handler
from handlers.callback_handler import handle_callback
from services.blacklist import unblock_user
from services.rate_limiter import RateLimiter


pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def context(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'ADMIN_IDS', [1])
    monkeypatch.setattr(config, 'BOT_ID', 99)
    monkeypatch.setattr(config, 'MAX_MESSAGES_PER_MINUTE', 1)
    monkeypatch.setattr(config, 'VERIFICATION_ENABLED', True)
    monkeypatch.setattr(db.db_manager, 'db_path', str(tmp_path / 'bot.db'))
    await db.db_manager.initialize()
    await db.add_user(42, 'sender', 'Sender')
    await db.update_user_verification(42, True)
    monkeypatch.setattr(user_handler, 'rate_limiter', RateLimiter())
    monkeypatch.setattr(user_handler, '_forward_verified_messages', AsyncMock(return_value=True))
    return SimpleNamespace(user_data={}, bot=AsyncMock())


async def click(context, data, user_id=1):
    query = SimpleNamespace(data=data, from_user=SimpleNamespace(id=user_id),
                            answer=AsyncMock(), edit_message_text=AsyncMock())
    await handle_callback(SimpleNamespace(callback_query=query), context)
    query.answer.assert_awaited_once()
    return query


async def send(context, number, *, failure=None):
    user = SimpleNamespace(id=42, username='sender', first_name='Sender', last_name=None, language_code='zh')
    reply = AsyncMock(side_effect=failure)
    message = SimpleNamespace(message_id=number, chat_id=42, reply_text=reply)
    update = SimpleNamespace(effective_user=user, effective_message=message)
    await user_handler._handle_new_messages([update], context)
    return reply.await_args.args[0] if reply.await_count else None


async def test_panel_changes_persist_and_reject_stale_or_unauthorized_buttons(context):
    for data in ['panel_rate_limit', 'rl:0:warn']:
        denied = await click(context, data, user_id=42)
        denied.edit_message_text.assert_not_awaited()
        assert denied.answer.await_args.kwargs['show_alert']
    assert await get_rate_limit_policy() == RateLimitPolicy('permanent', 0)
    view = await click(context, 'panel_rate_limit')
    buttons = view.edit_message_text.await_args.kwargs['reply_markup'].inline_keyboard
    assert [b.callback_data for row in buttons for b in row] == [
        'cfg:0:limit:open', 'rl:0:warn', 'rl:0:temp5', 'rl:0:temp15', 'rl:0:temp60', 'rl:0:permanent', 'panel_back',
    ]
    saved = await click(context, 'rl:0:temp15')
    assert '临时限制 15 分钟' in saved.edit_message_text.await_args.args[0]
    for data in ['rl:0:permanent', 'rl:1:temp0', 'rl:bad:warn']:
        failed = await click(context, data)
        assert failed.answer.await_args.kwargs['show_alert']
    await db.db_manager.initialize()
    assert await get_rate_limit_policy() == RateLimitPolicy('temp15', 1)
    assert (await get_policy()).revision == 0


async def test_warning_only_drops_excess_and_resets_on_next_accepted_message(context):
    await click(context, 'rl:0:warn')
    await send(context, 1)
    assert '不再重复提醒' in await send(context, 2)
    assert await send(context, 3) is None
    assert await db.delivery_restrictions(42) == (False, False, 0)
    assert user_handler._forward_verified_messages.await_count == 1
    assert not context.user_data
    user_handler.rate_limiter.user_message_timestamps[42][0] -= 61
    await send(context, 4)
    assert '不再重复提醒' in await send(context, 5)
    assert user_handler._forward_verified_messages.await_count == 2


async def test_change_to_permanent_requires_a_fresh_successfully_delivered_warning(context):
    await set_penalty(0, 'warn')
    await send(context, 1)
    await send(context, 2)
    await click(context, 'rl:1:permanent')
    with pytest.raises(NetworkError):
        await send(context, 3, failure=NetworkError('failed'))
    assert '将被永久封禁' in await send(context, 4)
    assert await db.is_blacklisted(42) == (False, False)
    assert '已被永久封禁' in await send(context, 5)
    await set_penalty(2, 'warn')
    assert await db.is_blacklisted(42) == (True, True)
    assert (await db.get_user(42))['blacklist_strikes'] == 99
    assert user_handler._forward_verified_messages.await_count == 1
    await unblock_user(42)
    await send(context, 6)
    assert user_handler._forward_verified_messages.await_count == 2


@pytest.mark.parametrize('key,minutes', TEMPORARY_MINUTES.items())
async def test_timeout_survives_restart_and_does_not_extend_or_become_a_blacklist(context, key, minutes):
    await set_penalty(0, key)
    await send(context, 1)
    assert f'将被限制发言 {minutes} 分钟' in await send(context, 2)
    assert await db.delivery_restrictions(42) == (False, False, 0)
    assert f'已限制发言 {minutes} 分钟' in await send(context, 3)
    await db.db_manager.initialize()
    await set_penalty(1, 'permanent')
    blocked, permanent, seconds = await db.delivery_restrictions(42)
    assert not blocked and not permanent
    assert minutes * 60 - 5 <= seconds <= minutes * 60
    assert '还剩' in await send(context, 4)
    assert '还剩' in await send(context, 5)
    assert (await db.delivery_restrictions(42))[2] <= seconds
    assert await db.is_blacklisted(42) == (False, False)
    assert not await db.complete_verification(42, unblock=False, revision=0, method='turnstile')
    assert user_handler._forward_verified_messages.await_count == 1
    async with db.db_manager.get_connection() as conn:
        await conn.execute('UPDATE rate_limit_timeouts SET expires_at=0 WHERE user_id=42')
        await conn.commit()
    await send(context, 6)
    assert user_handler._forward_verified_messages.await_count == 2


async def test_timeout_prevents_edit_sync_and_admin_can_clear_it(context, monkeypatch):
    monkeypatch.setattr(config, 'FORUM_GROUP_ID', -100900)
    await db.save_message_mapping(42, 42, 1, config.FORUM_GROUP_ID, 510, 77, 'user')
    await db.limit_user_temporarily(42, 5)
    monkeypatch.setattr(user_handler.topics, 'current_topic', AsyncMock(return_value=SimpleNamespace(chat_id=config.FORUM_GROUP_ID, thread_id=77)))
    monkeypatch.setattr(config, 'ENABLE_AI_FILTER', False)
    context.bot.send_message.return_value = MessageId(511)
    update = Update.de_json({
        'update_id': 11, 'edited_message': {
            'chat': {'id': 42, 'type': 'private'}, 'message_id': 1, 'date': 1000, 'text': 'changed',
            'from': {'id': 42, 'first_name': 'Sender', 'is_bot': False},
        },
    }, None)
    await user_handler._handle_edited_message_now(update, context)
    context.bot.send_message.assert_not_awaited()
    await unblock_user(42)
    assert await db.delivery_restrictions(42) == (False, False, 0)
    await user_handler._handle_edited_message_now(update, context)
    context.bot.send_message.assert_awaited_once()
    sent = context.bot.send_message.await_args.kwargs
    assert sent['text'] == 'changed [E1]' and sent['reply_parameters'].message_id == 510
    context.bot.edit_message_text.assert_not_awaited()


@pytest.mark.parametrize('kind', ['photo', 'sticker', 'text'])
async def test_disabled_moderation_skips_all_preparation(context, monkeypatch, kind):
    monkeypatch.setattr(config, 'ENABLE_AI_FILTER', False)
    monkeypatch.setattr(db, 'is_exempted', AsyncMock(return_value=False))
    monkeypatch.setattr(user_handler.gemini_service, 'analyze_message', AsyncMock())
    monkeypatch.setattr(user_handler, 'sticker_to_image', AsyncMock())
    media = SimpleNamespace(get_file=AsyncMock(), is_animated=False, is_video=False)
    message = SimpleNamespace(photo=[media] if kind == 'photo' else None,
                              sticker=media if kind == 'sticker' else None)
    assert await user_handler._message_passes_moderation(message, context, 42)
    db.is_exempted.assert_not_awaited()
    media.get_file.assert_not_awaited()
    user_handler.sticker_to_image.assert_not_awaited()
    context.bot.send_message.assert_not_awaited()
    user_handler.gemini_service.analyze_message.assert_not_awaited()


async def test_enabled_moderation_still_filters_photos_and_respects_exemptions(context, monkeypatch):
    monkeypatch.setattr(config, 'ENABLE_AI_FILTER', True)
    monkeypatch.setattr(db, 'is_exempted', AsyncMock(side_effect=[True, False]))
    service = AsyncMock(return_value={'is_spam': True, 'reason': 'spam'})
    monkeypatch.setattr(user_handler.gemini_service, 'analyze_message', service)
    download = AsyncMock(return_value=b'image')
    media = SimpleNamespace(file_id='file', get_file=AsyncMock(return_value=SimpleNamespace(download_as_bytearray=download)))
    message = SimpleNamespace(chat_id=42, message_id=1, text=None, caption='test', photo=[media], sticker=None)
    assert await user_handler._message_passes_moderation(message, context, 42)
    download.assert_not_awaited()
    assert not await user_handler._message_passes_moderation(message, context, 42)
    service.assert_awaited_once_with(message, b'image')
    context.bot.send_message.return_value.edit_text.assert_awaited_once()
    assert len(await db.db_manager.get_filtered_messages_by_user(42)) == 1
