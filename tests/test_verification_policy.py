import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from config import config
from database import models as db
from database.verification_settings import VerificationPolicy, change_policy, get_policy
from handlers import user_handler
from handlers.callback_handler import handle_callback
from handlers.command_handler import main_panel
from services import verification
from services.ai_service import ai_service
from services.media_group_buffer import run_serialized
from services.verification_questions import LOCAL_VERIFICATION_QUESTIONS

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def context(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'ADMIN_IDS', [1])
    monkeypatch.setattr(config, "GEMINI_API_KEY", "configured")
    monkeypatch.setattr(config, 'VERIFICATION_ENABLED', True)
    monkeypatch.setattr(config, 'AUTO_UNBLOCK_ENABLED', True)
    monkeypatch.setattr(config, 'TURNSTILE_WEBAPP_URL', 'https://bot.example.com/verify')
    monkeypatch.setattr(config, 'TURNSTILE_SITE_KEY', 'site')
    monkeypatch.setattr(config, 'TURNSTILE_SECRET_KEY', 'secret')
    monkeypatch.setattr(config, 'MAX_VERIFICATION_ATTEMPTS', 3)
    monkeypatch.setattr(db.db_manager, 'db_path', str(tmp_path / 'bot.db'))
    await db.db_manager.initialize()
    await db.add_user(42, 'sender', 'Sender')
    return SimpleNamespace(
        user_data={}, bot_data={}, application=SimpleNamespace(create_task=asyncio.create_task),
    )


async def click(context, data, user_id=1):
    query = SimpleNamespace(
        data=data, from_user=SimpleNamespace(id=user_id), answer=AsyncMock(),
        edit_message_text=AsyncMock(), message=SimpleNamespace(chat_id=user_id, reply_text=AsyncMock()),
    )
    await handle_callback(SimpleNamespace(callback_query=query), context)
    if data.startswith('quiz:'):
        await run_serialized(context, user_id, AsyncMock())
    query.answer.assert_awaited_once()
    return query


def buttons(markup):
    return [button.callback_data for row in markup.inline_keyboard for button in row]


async def test_panel_switches_and_order_persist(context, monkeypatch):
    _, main = await main_panel()
    assert 'panel_verification' in buttons(main)
    assert (await get_policy()).methods == ('turnstile',)
    query = await click(context, 'panel_verification')
    actions = ['toggle:ai', 'toggle:local', 'up:local', 'down:turnstile', 'toggle:first']
    for revision, action in enumerate(actions):
        data = f'vp:{revision}:{action}'
        assert data in buttons(query.edit_message_text.await_args.kwargs['reply_markup'])
        query = await click(context, data)
        query.answer.assert_awaited_once_with('已保存')
    assert '本地题库 → Turnstile → AI 出题' in query.edit_message_text.await_args.args[0]
    monkeypatch.setattr(config, 'AUTO_UNBLOCK_ENABLED', False)
    await db.db_manager.initialize()
    policy = await get_policy()
    assert policy.methods == ('local', 'turnstile', 'ai')
    assert not policy.first and policy.unblock
    assert await verification.new_session(policy, unblock=False) is None
    assert (await verification.new_session(policy, unblock=True)).method == 'local'


async def test_panel_only_accepts_current_admin_buttons(context):
    for data in ['panel_verification', 'vp:0:toggle:first']:
        query = await click(context, data, user_id=42)
        query.edit_message_text.assert_not_awaited()
        assert query.answer.await_args.kwargs['show_alert']
    assert (await get_policy()).revision == 0
    query = await click(context, 'vp:0:toggle:turnstile')
    assert query.answer.await_args.kwargs['show_alert']
    await click(context, 'vp:0:toggle:local')
    stale = await click(context, 'vp:0:toggle:local')
    assert stale.answer.await_args.kwargs['show_alert']
    assert 'vp:1:toggle:local' in buttons(stale.edit_message_text.await_args.kwargs['reply_markup'])
    assert (await get_policy()).methods == ('turnstile', 'local')


async def test_concurrent_changes_do_not_overwrite_each_other(context):
    results = await asyncio.gather(
        change_policy(0, 'toggle', 'local'), change_policy(0, 'toggle', 'ai'), return_exceptions=True,
    )
    assert sum(isinstance(item, ValueError) for item in results) == 1
    assert await get_policy() in results


@pytest.mark.parametrize('outcome', ['ok', 'invalid', 'duplicate', 'timeout', 'missing'])
async def test_provider_selection_and_explicit_fallback(context, monkeypatch, outcome):
    data = dict(LOCAL_VERIFICATION_QUESTIONS[0])
    if outcome == 'duplicate':
        data['incorrect_answers'] = [data['correct_answer'], 'A', 'B']
    raw = 'invalid' if outcome == 'invalid' else f'```json\n{json.dumps(data)}\n```'
    generate = AsyncMock(return_value=raw, side_effect=TimeoutError if outcome == 'timeout' else None)
    provider = None if outcome == 'missing' else SimpleNamespace(generate_quiz=generate)
    monkeypatch.setattr(ai_service, 'get_provider', AsyncMock(return_value=provider))
    policy = VerificationPolicy(True, True, enabled=('turnstile', 'ai', 'local'))
    assert (await verification.new_session(policy, unblock=False)).method == 'turnstile'
    generate.assert_not_awaited()
    monkeypatch.setattr(config, 'TURNSTILE_SECRET_KEY', '')
    session = await verification.new_session(policy, unblock=False)
    assert session.method == ('ai' if outcome == 'ok' else 'local')
    assert len(set(session.question.options)) == 4
    if outcome == 'ok':
        assert session.question.options[session.question.correct_index] == data['correct_answer']
    else:
        no_local = policy.change('toggle', 'local')
        assert await verification.new_session(no_local, unblock=False) is None


async def local_session(context):
    await change_policy(0, 'toggle', 'local')
    policy = await change_policy(1, 'toggle', 'turnstile')
    _, markup = await verification.verification_prompt(context.user_data, policy)
    session = verification.get_verification_session(context.user_data)
    assert buttons(markup) == [f'quiz:{session.id}:{i}' for i in range(4)]
    return session


async def test_quiz_forwards_pending_messages_only_once(context, monkeypatch):
    session = await local_session(context)
    callback = f'quiz:{session.id}:{session.question.correct_index}'
    forward = AsyncMock(return_value=True)
    monkeypatch.setattr(user_handler, '_forward_verified_messages', forward)
    context.user_data['pending_updates'] = [[object()], [object()]]
    await click(context, callback, user_id=42)
    assert (await db.get_user(42))['is_verified']
    repeated = await click(context, callback, user_id=42)
    repeated.message.reply_text.assert_awaited_once()
    assert forward.await_count == 2
    assert 'pending_updates' not in context.user_data


async def test_quiz_stale_after_priority_edit(context):
    session = await local_session(context)
    await change_policy(2, 'up', 'local')
    await click(context, f'quiz:{session.id}:{session.question.correct_index}', user_id=42)
    assert not (await db.get_user(42))['is_verified']
    assert not await db.complete_verification(42, unblock=False, revision=2, method='local')
    await verification.verification_prompt(context.user_data, await get_policy())
    assert verification.get_verification_session(context.user_data).id != session.id


async def test_quiz_cooldown_does_not_ban_or_reset_on_resend(context, monkeypatch):
    session = await local_session(context)
    policy = await get_policy()
    for attempts in range(1, 4):
        wrong = (session.question.correct_index + 1) % 4
        await click(context, f'quiz:{session.id}:{wrong}', user_id=42)
        _, keyboard = await verification.verification_prompt(context.user_data, policy)
        session = verification.get_verification_session(context.user_data)
        assert session.attempts == attempts
        assert (keyboard is None) == (attempts == 3)
    await click(context, f'quiz:{session.id}:{session.question.correct_index}', user_id=42)
    assert not (await db.get_user(42))['is_verified']
    assert await db.is_blacklisted(42) == (False, False)
    monkeypatch.setattr(verification, 'time', SimpleNamespace(monotonic=lambda: session.expires_at + 1))
    await verification.verification_prompt(context.user_data, policy)
    assert verification.get_verification_session(context.user_data).attempts == 0
