"""User edit history: real SQLite, no live Telegram requests."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram import Bot, MessageId, TextQuote, Update
from telegram.error import BadRequest, NetworkError

from database import models as db
from handlers import callback_handler, user_handler
from services import message_relay as relay
from test_thread_manager import FORUM, bind, save_mapping, topic_db


pytestmark = pytest.mark.asyncio


def edit(update_id, **fields):
    return Update.de_json({
        'update_id': update_id,
        'edited_message': {
            'message_id': 10, 'date': 1000, 'edit_date': 1001,
            'chat': {'type': 'private', 'id': 42},
            'from': {'id': 42, 'first_name': 'Sender', 'is_bot': False}, **fields,
        },
    }, None)


async def test_legacy_mapping_concurrent_claims_restart_and_cascade(topic_db):
    await save_mapping(42, 77)
    async with topic_db.get_connection() as conn:
        await conn.execute('DROP TABLE message_edit_events')
    await topic_db.initialize()
    mapping = await db.get_message_mapping_by_user_endpoint(42, 10)
    fingerprint = relay.edit_fingerprint(edit(1, text='private content').edited_message)
    claims = await asyncio.gather(*(db.observe_user_edit(mapping, 1, fingerprint) for _ in range(3)))
    assert sum(claims) == 1
    assert await db.reserve_edit_number(mapping['id'], 1) == 1
    await db.finish_user_edit(mapping['id'], 1, 511)
    await topic_db.initialize()
    assert not await db.observe_user_edit(mapping, 2, fingerprint)
    assert await db.observe_user_edit(mapping, 3, b'other')
    assert not await db.observe_user_edit(mapping, 2, fingerprint)
    assert await db.reserve_edit_number(mapping['id'], 3) == 2
    assert (await db.get_message_mapping_by_admin_endpoint(FORUM, 511))['user_message_id'] == 10
    await db.delete_message_mappings_for_user(42)
    async with topic_db.get_connection() as conn:
        assert not await conn.execute_fetchall('SELECT * FROM message_edit_events')


async def test_buffered_baseline_preview_refresh_moderation_and_revert(topic_db, monkeypatch):
    await bind(77)
    bot = AsyncMock(spec=Bot)
    bot.copy_message.return_value = MessageId(510)
    bot.send_message.side_effect = [MessageId(511), MessageId(512), MessageId(513)]
    context = SimpleNamespace(user_data={}, bot=bot)
    moderation = AsyncMock(side_effect=[False, True, True])
    limit = AsyncMock(return_value=(False, None))
    monkeypatch.setattr(user_handler, '_message_passes_moderation', moderation)
    monkeypatch.setattr(user_handler.rate_limiter, 'check_user_rate_limit', limit)
    original = edit(1, text='abc')
    await relay.relay_message(bot, original.edited_message, FORUM, 42, 'user', 77, {10: 1})
    bold = [{'offset': 0, 'length': 3, 'type': 'bold'}]
    for update in [edit(2, text='abc', link_preview_options={'is_disabled': True}),
                   edit(3, text='blocked'), edit(3, text='blocked'),
                   edit(4, text='abc', entities=bold), original, edit(5, text='abc')]:
        await user_handler._handle_edited_message_now(update, context)
    assert moderation.await_count == limit.await_count == 3
    warning, first, second = [call.kwargs for call in bot.send_message.await_args_list]
    assert '未通过' in warning['text']
    assert first['text'] == 'abc [E1]' and first['entities'][0].type == 'bold'
    assert second['text'] == 'abc [E2]'
    assert all(call['reply_parameters'].message_id == 510 for call in (warning, first, second))
    assert bot.copy_message.await_count == 1
    bot.edit_message_text.assert_not_called()


async def test_reply_keeps_only_quotes_matching_the_current_body(topic_db):
    bot = AsyncMock(spec=Bot)
    bot.copy_message.return_value = MessageId(510)
    original = edit(1, text='before').edited_message
    await relay.relay_message(bot, original, FORUM, 42, 'user', 77)
    mapping = await db.get_message_mapping_by_user_endpoint(42, 10)

    async def quote_for(message_id, text, fragment, offset):
        target = SimpleNamespace(chat_id=FORUM, message_id=message_id, text=text)
        reply = SimpleNamespace(chat_id=FORUM, message_thread_id=77, reply_to_message=target,
                                quote=TextQuote(text=fragment, position=offset))
        params = await relay._build_reply_parameters(reply, 42, 'admin', 42, None)
        assert params.message_id == 10
        return params.quote

    assert not await db.observe_user_edit(mapping, 2, relay.edit_fingerprint(original))
    assert await quote_for(510, 'before', 'before', 0) == 'before'
    changed = edit(3, text='🙂after').edited_message
    assert await db.observe_user_edit(mapping, 3, relay.edit_fingerprint(changed))
    bot.send_message.return_value = MessageId(511)
    assert await relay.append_user_edit(bot, changed, mapping, 3)
    assert await quote_for(510, 'before', 'before', 0) is None
    assert await quote_for(511, '🙂after [E1]', 'after', 2) == 'after'
    assert await quote_for(511, '🙂after [E1]', '[E1]', 8) is None
    assert await quote_for(511, '🙂after [E1]', 'after [E1]', 2) is None
    assert await db.observe_user_edit(mapping, 4, relay.edit_fingerprint(original))
    assert await quote_for(511, '🙂after [E1]', 'after', 2) is None


@pytest.mark.parametrize(('failure', 'next_number'), [
    (BadRequest('Message to be replied not found'), 1), (NetworkError('unknown delivery'), 2),
])
async def test_send_failure_never_retries_or_changes_target(topic_db, failure, next_number):
    await save_mapping(42, 77)
    mapping = await db.get_message_mapping_by_user_endpoint(42, 10)
    bot = AsyncMock(spec=Bot)
    bot.send_message.side_effect = failure
    assert await db.observe_user_edit(mapping, 1, b'first')
    assert not await relay.append_user_edit(bot, edit(1, text='first').edited_message, mapping, 1)
    bot.send_message.assert_awaited_once()
    reply = bot.send_message.await_args.kwargs['reply_parameters']
    assert reply.message_id == 510 and reply.allow_sending_without_reply is False
    assert not await db.observe_user_edit(mapping, 1, b'first')
    assert await db.observe_user_edit(mapping, 2, b'next')
    assert await db.reserve_edit_number(mapping['id'], 2) == next_number


async def test_failed_sqlite_save_deletes_only_new_message_and_releases_number(topic_db):
    await save_mapping(42, 77)
    mapping = await db.get_message_mapping_by_user_endpoint(42, 10)
    async with topic_db.get_connection() as conn:
        await conn.execute('''CREATE TRIGGER reject_edit BEFORE UPDATE ON message_edit_events
                              WHEN NEW.admin_message_id IS NOT NULL
                              BEGIN SELECT RAISE(ABORT, 'test write failure'); END''')
    bot = AsyncMock(spec=Bot)
    bot.send_message.return_value = MessageId(511)
    assert await db.observe_user_edit(mapping, 1, b'first')
    assert not await relay.append_user_edit(bot, edit(1, text='first').edited_message, mapping, 1)
    bot.delete_message.assert_awaited_once_with(FORUM, 511)
    assert (await db.get_message_mapping_by_user_endpoint(42, 10))['admin_message_id'] == 510
    assert await db.observe_user_edit(mapping, 2, b'next')
    assert await db.reserve_edit_number(mapping['id'], 2) == 1


@pytest.mark.parametrize('kind', ['photo', 'animation', 'audio', 'document', 'video', 'voice'])
async def test_media_snapshot_replacement_and_empty_caption(kind):
    media = {'file_id': 'new', 'file_unique_id': 'unique', 'width': 16, 'height': 16, 'duration': 10}
    if kind == 'video':
        media['start_timestamp'] = 5
    def message():
        return edit(1, media_group_id='album', **{kind: [media] if kind == 'photo' else media}).edited_message
    snapshot = message()
    media['file_id'] = 'refreshed'
    assert relay.edit_fingerprint(snapshot) == relay.edit_fingerprint(message())
    media['file_unique_id'] = 'different'
    assert relay.edit_fingerprint(snapshot) != relay.edit_fingerprint(message())
    bot = AsyncMock(spec=Bot)
    await relay._send_edit_snapshot(bot, snapshot, dict(admin_chat_id=FORUM, thread_id=77, admin_message_id=510), 1)
    params = getattr(bot, f'send_{kind}').await_args.kwargs
    assert params[kind] == 'new' and params['caption'] == '[E1]'
    assert params['message_thread_id'] == 77
    bot.send_media_group.assert_not_called()
    bot.copy_message.assert_not_called()


@pytest.mark.parametrize('limit', [1024, 4096])
async def test_full_body_uses_clickable_label_without_truncation(limit):
    body = '字' * limit
    entities = [{'offset': 0, 'length': limit, 'type': 'bold'}]
    fields = dict(text=body, entities=entities) if limit == 4096 else dict(
        document={'file_id': 'file', 'file_unique_id': 'unique'}, caption=body, caption_entities=entities,
    )
    bot = AsyncMock(spec=Bot)
    await relay._send_edit_snapshot(bot, edit(1, **fields).edited_message,
                                    dict(admin_chat_id=FORUM, thread_id=77, admin_message_id=510), 10)
    params = (bot.send_message if limit == 4096 else bot.send_document).await_args.kwargs
    assert params['text' if limit == 4096 else 'caption'] == body
    assert params['entities' if limit == 4096 else 'caption_entities'][0].length == limit
    label = params['reply_markup'].inline_keyboard[0][0]
    assert label.text == '[E10]'
    query = SimpleNamespace(data=label.callback_data, answer=AsyncMock())
    await callback_handler.handle_callback(SimpleNamespace(callback_query=query), None)
    assert '10' in query.answer.await_args.args[0]
