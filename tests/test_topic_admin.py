import asyncio
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from config import config
from database import models as db, topics
from handlers import admin_handler, topic_handler, user_handler
from handlers.callback_handler import handle_callback
from test_thread_manager import FORUM, OTHER_FORUM, bind, save_mapping, topic_db


pytestmark = pytest.mark.asyncio
ADMIN = 9001


@pytest.fixture(autouse=True)
def configured_admins(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_IDS", [ADMIN, ADMIN + 1])


def message(thread_id=77, *, chat_id=FORUM, message_id=201):
    prompt = SimpleNamespace(message_id=message_id + 100, message_thread_id=thread_id)
    return SimpleNamespace(chat_id=chat_id, message_thread_id=thread_id, message_id=message_id,
                           is_topic_message=thread_id is not None, sender_chat=None,
                           date=datetime.now(timezone.utc), reply_text=AsyncMock(return_value=prompt))


def actor(user_id=ADMIN):
    return SimpleNamespace(id=user_id, is_bot=False)


def update_for(item, sender=None, *, edited=False):
    return SimpleNamespace(message=None if edited else item, edited_message=item if edited else None,
                           effective_message=item, effective_user=sender or actor())


def context():
    return SimpleNamespace(args=["42"], bot_data={}, user_data={}, bot=AsyncMock())


def buttons(item):
    rows = item.reply_text.await_args.kwargs["reply_markup"].inline_keyboard
    return {button.text: button.callback_data for row in rows for button in row if button.callback_data}


def callback(data, item, sender=None):
    return SimpleNamespace(data=data, message=item, from_user=sender or actor(), answer=AsyncMock(),
                           edit_message_text=AsyncMock(), edit_message_reply_markup=AsyncMock())


async def click(query, ctx):
    await handle_callback(SimpleNamespace(callback_query=query), ctx)


async def begin_bind(thread_id, ctx, *, message_id=201):
    source = message(thread_id, message_id=message_id)
    await topic_handler.bind_command(update_for(source), ctx)
    result = source.reply_text.await_args.args[0]
    assert "当前主话题" in result and f"目标：话题 #{thread_id}" in result
    prompt = message(thread_id, message_id=message_id + 100)
    return prompt, buttons(source)


async def test_bind_confirmation_is_scoped_cancellable_expiring_and_single_use(topic_db, monkeypatch):
    await bind(77)
    ctx = context()
    prompt, choices = await begin_bind(88, ctx)
    wrong_scope = message(88, chat_id=OTHER_FORUM, message_id=prompt.message_id)
    for item, sender in [(wrong_scope, actor()), (prompt, actor(99)), (prompt, actor(ADMIN + 1)),
                         (message(88, message_id=8), actor()), (message(99, message_id=prompt.message_id), actor())]:
        forged = callback(choices["确认"], item, sender)
        await click(forged, ctx)
        assert forged.answer.await_args.kwargs["show_alert"] is True
        forged.edit_message_text.assert_not_awaited()
    await click(callback(choices["取消"], prompt), ctx)
    replay = callback(choices["确认"], prompt)
    await click(replay, ctx)
    assert replay.answer.await_args.kwargs["show_alert"]

    monkeypatch.setattr(topic_handler, "_CONFIRM_SECONDS", -1)
    prompt, choices = await begin_bind(88, ctx)
    expired = callback(choices["确认"], prompt)
    await click(expired, ctx)
    assert "过期" in expired.answer.await_args.args[0]
    assert (await topics.current_topic(FORUM, 42)).thread_id == 77

    monkeypatch.setattr(topic_handler, "_CONFIRM_SECONDS", 120)
    prompt, choices = await begin_bind(88, ctx)
    admin = callback(choices["确认"], prompt)
    await click(admin, ctx)
    assert "已将话题 #88" in admin.edit_message_text.await_args.args[0]
    assert (await topics.current_topic(FORUM, 42)).thread_id == 88
    await click(callback(choices["确认"], prompt), ctx)
    assert (await topics.current_topic(FORUM, 42)).generation == 1


async def test_confirmations_fail_on_state_change_and_cannot_take_historical_topic(topic_db):
    await bind(77)
    ctx = context()
    prompt, choices = await begin_bind(88, ctx)
    await bind(99)
    stale = callback(choices["确认"], prompt)
    await click(stale, ctx)
    assert "已变化" in stale.edit_message_text.await_args.args[0]
    await db.add_user(43, None, "Another")
    ctx.args = ["43"]
    source = message(77)
    await topic_handler.bind_command(update_for(source), ctx)
    assert "其他用户" in source.reply_text.await_args.args[0]
    assert (await topics.get_topic(FORUM, 77)).user_id == 42
    assert await topics.current_topic(FORUM, 43) is None


async def test_history_can_switch_and_close_only_non_current_topic(topic_db):
    await bind(77)
    await bind(88)
    item = message(88)
    ctx = context()
    ctx.args = []
    await topic_handler.topics_command(update_for(item), ctx)
    assert "当前主话题：话题 #88" in item.reply_text.await_args.args[0]
    history = buttons(item)
    assert history["关闭"] == "topic:close:42:77"
    assert history["设为主话题"] == "topic:bind:42:77"
    await click(callback(history["关闭"], item), ctx)
    confirm_data = buttons(item)["确认"]
    prompt = message(88, message_id=item.message_id + 100)
    ctx.bot.close_forum_topic.assert_not_awaited()
    await click(callback(confirm_data, prompt), ctx)
    ctx.bot.close_forum_topic.assert_awaited_once_with(chat_id=FORUM, message_thread_id=77)
    assert (await topics.get_topic(FORUM, 77)).state == "closed"
    await click(callback(history["设为主话题"], item), ctx)
    await click(callback(buttons(item)["确认"], prompt), ctx)
    assert (await topics.current_topic(FORUM, 42)).thread_id == 77
    assert (await topics.current_topic(FORUM, 42)).state == "closed"
    await click(callback(history["关闭"], item), ctx)
    assert "当前主话题" in item.reply_text.await_args.args[0]
    assert ctx.bot.close_forum_topic.await_count == 1
    ctx.bot.delete_forum_topic.assert_not_awaited()


@pytest.mark.parametrize("edited", [False, True])
async def test_status_warning_and_old_queued_generation_never_send(topic_db, monkeypatch, edited):
    await bind(77)
    await bind(88)
    item = message(77)
    ctx = context()
    handler = admin_handler.handle_admin_edit if edited else admin_handler.handle_admin_reply
    await handler(update_for(item, edited=edited), ctx)
    notice = item.reply_text.await_args.args[0]
    assert "未送达" in notice and "https://t.me/c/900/88" in notice
    unknown = message(99)
    await handler(update_for(unknown, edited=edited), ctx)
    assert "未送达" in unknown.reply_text.await_args.args[0]
    assert "https://" not in unknown.reply_text.await_args.args[0]
    enqueue = AsyncMock(return_value=True)
    monkeypatch.setattr(admin_handler, "enqueue_message", enqueue)
    foreign = message(88, chat_id=OTHER_FORUM)
    anonymous = message(88)
    anonymous.sender_chat = SimpleNamespace(id=FORUM)
    for denied in (update_for(foreign, edited=edited), update_for(anonymous, edited=edited),
                   update_for(message(88), actor(99), edited=edited)):
        await handler(denied, ctx)
    enqueue.assert_not_awaited()

    active = message(88)
    queued_update = update_for(active, edited=edited)
    await handler(queued_update, ctx)
    dispatch = enqueue.await_args.kwargs["callback"]
    await bind(77)
    await bind(88)
    await dispatch([queued_update], ctx)
    assert "绑定已变化" in active.reply_text.await_args.args[0]
    ctx.bot.copy_message.assert_not_awaited()
    ctx.bot.edit_message_text.assert_not_awaited()


async def test_queued_admin_permission_and_topic_service_versions(topic_db, monkeypatch):
    topic = await bind(77)
    ctx = context()
    item = message(77)
    pending = update_for(item)
    enqueue = AsyncMock(return_value=True)
    monkeypatch.setattr(admin_handler, "enqueue_message", enqueue)
    await admin_handler.handle_admin_reply(pending, ctx)
    monkeypatch.setattr(config, "ADMIN_IDS", [])
    await enqueue.await_args.kwargs["callback"]([pending], ctx)
    assert "权限" in item.reply_text.await_args.args[0]
    ctx.bot.copy_message.assert_not_awaited()
    latest = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    async with topics.operation(FORUM, 42) as operation:
        await operation.observe_state(77, "closed", ADMIN, 205, latest)
        await operation.observe_state(77, "open", ADMIN, 204, latest)
    assert (await topics.current_topic(FORUM, 42)).state == "closed"
    assert (await topics.current_topic(FORUM, 42)).generation == topic.generation


async def test_usercard_buttons_stale_after_rebinding_and_domained_to_current_topic(topic_db):
    first = await bind(77)
    await bind(88)
    latest = await bind(77)
    assert latest.generation != first.generation
    ctx = context()
    for data, item, sender in [
        ("usercard_exempt_42", message(77), actor()),
        (f"usercard_exempt_42_{first.generation}", message(77), actor()),
        (f"usercard_exempt_42_{latest.generation}", message(88), actor()),
        (f"usercard_exempt_42_{latest.generation}", message(77, chat_id=OTHER_FORUM), actor()),
        (f"usercard_exempt_42_{latest.generation}", message(77), actor(99)),
    ]:
        query = callback(data, item, sender)
        await click(query, ctx)
        assert query.answer.await_args.kwargs["show_alert"] is True
        assert not await db.is_exempted(42)
    await click(callback(f"usercard_exempt_42_{latest.generation}", message(77)), ctx)
    assert await db.is_exempted(42)


async def test_old_topic_user_edits_are_not_synced(topic_db, monkeypatch):
    await bind(77)
    await save_mapping(42, 77)
    await bind(88)
    ctx = context()
    source = SimpleNamespace(chat_id=42, message_id=10, reply_text=AsyncMock())
    sync = AsyncMock()
    monkeypatch.setattr(user_handler, "sync_edited_message", sync)
    await user_handler._handle_edited_message_now(update_for(source, sender=actor(42), edited=True), ctx)
    sync.assert_not_awaited()
    assert "未同步" in source.reply_text.await_args.args[0]


async def test_expires_while_waiting_for_operation(topic_db):
    await bind(77)
    snapshot = await topics.snapshot(FORUM, 42)
    async with topics.operation(FORUM, 42) as operation:
        with pytest.raises(topics.TopicError, match="过期"):
            await operation.activate(88, actor_id=ADMIN, expected_version=snapshot.version,
                                     expires_at=time.monotonic() - 1)
    assert (await topics.current_topic(FORUM, 42)).thread_id == 77


async def test_current_admin_reply_uses_bound_user(topic_db, monkeypatch):
    await bind(77)
    await bind(88)
    ctx = context()
    current = update_for(message(88))
    foreign = update_for(message(88, chat_id=OTHER_FORUM))
    copy = AsyncMock()
    monkeypatch.setattr(admin_handler, "relay_message", copy)
    enqueue = AsyncMock(return_value=True)
    monkeypatch.setattr(admin_handler, "enqueue_message", enqueue)
    await admin_handler.handle_admin_reply(current, ctx)
    assert enqueue.await_args.kwargs["conversation_id"] == 42
    await enqueue.await_args.kwargs["callback"]([current], ctx)
    copy.assert_awaited_once_with(message=current.effective_message, bot=ctx.bot,
                                destination_chat_id=42, user_id=42, source_side="admin")
    await enqueue.await_args.kwargs["callback"]([foreign], ctx)
    assert copy.await_count == 1


async def test_simultaneous_confirmations_cannot_share_a_target(topic_db):
    await db.add_user(43, None, "Another")
    first_state = await topics.snapshot(FORUM, 42)
    second_state = await topics.snapshot(FORUM, 43)
    async with topics.operation(FORUM, 42) as first, topics.operation(FORUM, 43) as second:
        expiration = time.monotonic() + 60
        results = await asyncio.gather(
            first.activate(88, actor_id=ADMIN, expected_version=first_state.version, expires_at=expiration),
            second.activate(88, actor_id=ADMIN + 1, expected_version=second_state.version, expires_at=expiration),
            return_exceptions=True,
        )
    assert sum(isinstance(result, topics.TopicError) for result in results) == 1
    binding = await topics.get_topic(FORUM, 88)
    assert binding.is_current
    other_user = 43 if binding.user_id == 42 else 42
    assert await topics.current_topic(FORUM, other_user) is None
