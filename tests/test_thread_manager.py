import asyncio
import sqlite3
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from telegram import MessageId
from telegram.error import BadRequest, Forbidden, NetworkError

from config import config
from database import models as db, topics
from handlers import user_handler
from services import thread_manager


FORUM = -100900
OTHER_FORUM = -100901


@pytest_asyncio.fixture
async def topic_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "FORUM_GROUP_ID", FORUM)
    monkeypatch.setattr(config, "BOT_ID", 99)
    monkeypatch.delenv("LEGACY_FORUM_GROUP_ID", raising=False)
    monkeypatch.setattr(db.db_manager, "db_path", str(tmp_path / "topics.db"))
    await db.db_manager.initialize()
    await db.add_user(42, "sender", "Sender")
    await db.update_user_verification(42, True)
    return db.db_manager


async def bind(thread_id, user_id=42, chat_id=FORUM):
    async with topics.operation(chat_id, user_id) as operation:
        before = await topics.snapshot(chat_id, user_id)
        return await operation.activate(thread_id, actor_id=9001, expected_version=before.version,
                                        expires_at=time.monotonic() + 60)


async def save_mapping(user_id, thread_id, *, chat_id=FORUM, message_id=10):
    await db.save_message_mapping(user_id=user_id, user_chat_id=user_id, user_message_id=message_id,
                                  admin_chat_id=chat_id, admin_message_id=message_id + 500,
                                  thread_id=thread_id, origin_side="user")


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy_group", [None, FORUM])
async def test_legacy_migration_is_scoped_safe_and_idempotent(topic_db, monkeypatch, legacy_group):
    # Emulate a pre-upgrade database using the app's prior schema and SQLite data.
    with sqlite3.connect(topic_db.db_path) as conn:
        for table in ("forum_topics", "forum_legacy_topics", "forum_topic_events", "forum_topic_operations", "forum_topic_creations"):
            conn.execute(f"DROP TABLE {table}")
        conn.executemany("INSERT INTO users (user_id, first_name, thread_id) VALUES (?, 'Test', ?)", [
            (43, 78), (44, 79), (45, 79), (46, 80), (47, 81), (48, 82), (49, 83), (50, 84),
        ])
        conn.execute("UPDATE users SET thread_id = 77 WHERE user_id = 42")
        conn.execute("UPDATE settings SET value = 'retained' WHERE key = 'welcome_message'")
    await db.add_exemption(42, is_permanent=True, exempted_by=1, reason="retained")
    await save_mapping(42, 77)
    await save_mapping(42, 76, message_id=11)
    await save_mapping(46, 80, chat_id=OTHER_FORUM, message_id=12)
    await save_mapping(47, 81, chat_id=OTHER_FORUM, message_id=13)
    await save_mapping(47, 81, message_id=14)
    await save_mapping(48, 85, chat_id=OTHER_FORUM, message_id=15)
    await save_mapping(42, 83, message_id=16)
    await save_mapping(50, 84, chat_id=OTHER_FORUM, message_id=17)
    await save_mapping(42, 86, message_id=18)
    await save_mapping(44, 86, message_id=19)
    if legacy_group is not None:
        monkeypatch.setenv("LEGACY_FORUM_GROUP_ID", str(legacy_group))
    await topic_db.initialize()

    assert (await topics.current_topic(FORUM, 42)).thread_id == 77
    assert (await topics.get_topic(FORUM, 76)).user_id == 42
    assert (await topics.current_topic(OTHER_FORUM, 46)).thread_id == 80
    assert await topics.current_topic(FORUM, 46) is None
    assert (await topics.current_topic(OTHER_FORUM, 50)).thread_id == 84
    assert await topics.get_topic(FORUM, 79) is None
    assert await topics.get_topic(FORUM, 83) is None
    assert await topics.get_topic(FORUM, 86) is None
    assert await topics.current_topic(FORUM, 47) is None
    assert await topics.current_topic(FORUM, 48) is None
    assert (await topics.snapshot(FORUM, 48)).legacy_thread == 82
    if legacy_group:
        assert (await topics.current_topic(FORUM, 43)).thread_id == 78
    else:
        assert (await topics.snapshot(FORUM, 43)).legacy_thread == 78
        async with topics.operation(FORUM, 43) as operation:
            with pytest.raises(topics.TopicError, match="归属"):
                await operation.begin_creation()
    for thread_id in (79, 83, 86):
        with pytest.raises(topics.TopicError, match="冲突"):
            await topics.check_target(FORUM, thread_id, 42)
    user = await db.get_user(42)
    assert user["thread_id"] == 77 and user["is_verified"]
    assert await db.is_exempted(42)
    assert (await db.get_message_mapping_by_user_endpoint(42, 11))["thread_id"] == 76

    with sqlite3.connect(topic_db.db_path) as conn:
        previous = conn.execute("SELECT * FROM forum_topic_events").fetchall()
        assert conn.execute("SELECT value FROM settings WHERE key = 'welcome_message'").fetchone() == ("retained",)
    monkeypatch.setenv("LEGACY_FORUM_GROUP_ID", str(OTHER_FORUM))
    monkeypatch.setattr(config, "FORUM_GROUP_ID", OTHER_FORUM)
    await topic_db.initialize()
    assert await topics.current_topic(OTHER_FORUM, 43) is None
    with sqlite3.connect(topic_db.db_path) as conn:
        assert conn.execute("SELECT * FROM forum_topic_events").fetchall() == previous


def conversation():
    user = SimpleNamespace(id=42, first_name="Sender", username=None)
    message = SimpleNamespace(chat_id=42, message_id=21, text="hello", reply_text=AsyncMock())
    update = SimpleNamespace(effective_user=user, effective_message=message)
    bot = SimpleNamespace(create_forum_topic=AsyncMock(return_value=SimpleNamespace(message_thread_id=88)),
                          reopen_forum_topic=AsyncMock(), close_forum_topic=AsyncMock(),
                          delete_forum_topic=AsyncMock(), copy_message=AsyncMock(return_value=MessageId(611)))
    return update, SimpleNamespace(bot=bot, user_data={})


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["closed", "closed_then_missing", "missing", "bounded", "source", "network", "permissions"])
async def test_user_delivery_recovers_only_from_topic_errors(topic_db, monkeypatch, case):
    await bind(77)
    await save_mapping(42, 77)
    await db.add_exemption(42, is_permanent=True, exempted_by=1, reason="retained")
    update, context = conversation()
    card = AsyncMock()
    monkeypatch.setattr(thread_manager, "send_user_info_card", card)
    monkeypatch.setattr(user_handler, "_message_passes_moderation", AsyncMock(return_value=True))
    monkeypatch.setattr(user_handler, "_send_autoreply_if_enabled", AsyncMock())
    message = update.effective_message
    message.reply_to_message = None
    message.external_reply = None
    message.show_caption_above_media = None
    cases = {
        "closed": BadRequest("TOPIC_CLOSED"), "closed_then_missing": BadRequest("Topic was closed"),
        "missing": BadRequest("Message thread not found"), "bounded": BadRequest("Message thread not found"),
        "source": BadRequest("Message to copy not found"), "network": NetworkError("request timed out"),
        "permissions": Forbidden("not enough rights"),
    }
    context.bot.copy_message.side_effect = [cases[case], cases[case] if case == "bounded" else MessageId(611)]
    if case == "closed_then_missing":
        context.bot.reopen_forum_topic.side_effect = BadRequest("Topic not found")

    sent = await user_handler._forward_verified_messages([update], context, 42)

    current = await topics.current_topic(FORUM, 42)
    old = await topics.get_topic(FORUM, 77)
    if case == "closed":
        assert sent and current.thread_id == 77 and current.state == "open"
        context.bot.reopen_forum_topic.assert_awaited_once()
        assert context.bot.copy_message.await_count == 2
    elif case in {"missing", "closed_then_missing", "bounded"}:
        assert old.state == "missing" and not old.is_current
        context.bot.create_forum_topic.assert_awaited_once()
        assert context.bot.copy_message.await_count == 2
        if case == "bounded":
            assert not sent and current is None
            assert (await topics.get_topic(FORUM, 88)).state == "missing"
        else:
            assert sent and current.thread_id == 88
            assert (await db.get_message_mapping_by_user_endpoint(42, 21))["thread_id"] == 88
    else:
        assert sent == (case == "source") and current == old and current.thread_id == 77
        context.bot.create_forum_topic.assert_not_awaited()
        context.bot.reopen_forum_topic.assert_not_awaited()
        assert context.bot.copy_message.await_count == 1
    if sent and case != "source":
        message.reply_text.assert_not_awaited()
    else:
        message.reply_text.assert_awaited_once()
    assert (await db.get_user(42))["is_verified"]
    assert await db.is_exempted(42)
    assert (await db.get_message_mapping_by_user_endpoint(42, 10))["thread_id"] == 77
    context.bot.delete_forum_topic.assert_not_awaited()


@pytest.mark.asyncio
async def test_concurrent_creation_rechecks_and_records_one_current_topic(topic_db, monkeypatch):
    update, context = conversation()
    monkeypatch.setattr(thread_manager, "send_user_info_card", AsyncMock(side_effect=NetworkError("card failed")))
    started = asyncio.Event()
    finish = asyncio.Event()

    async def create(**kwargs):
        started.set()
        await finish.wait()
        return SimpleNamespace(message_thread_id=88)

    async def get():
        async with topics.operation(FORUM, 42) as operation:
            return await thread_manager.get_or_create_thread(update, context, operation)

    context.bot.create_forum_topic.side_effect = create
    first = asyncio.create_task(get())
    await started.wait()
    second = asyncio.create_task(get())
    finish.set()
    topic, repeated = await asyncio.gather(first, second)
    assert topic == repeated and topic.is_current
    context.bot.create_forum_topic.assert_awaited_once()
    with sqlite3.connect(topic_db.db_path) as conn:
        assert conn.execute("SELECT action, actor_id FROM forum_topic_events ORDER BY id").fetchall() == [
            ("created", 99), ("bound", 99),
        ]


@pytest.mark.asyncio
async def test_database_lease_rejects_other_connection_and_fences_expired_writer(topic_db):
    with sqlite3.connect(topic_db.db_path) as conn:
        conn.execute("INSERT INTO forum_topic_operations VALUES (42, 'other-process', ?)", (time.time() + 90,))
    with pytest.raises(topics.TopicError, match="正在处理"):
        async with topics.operation(FORUM, 42):
            pytest.fail("a second process held the lock")
    with sqlite3.connect(topic_db.db_path) as conn:
        conn.execute("UPDATE forum_topic_operations SET expires_at = 0")
    async with topics.operation(FORUM, 42) as operation:
        with sqlite3.connect(topic_db.db_path) as conn:
            conn.execute("UPDATE forum_topic_operations SET expires_at = 0")
        with pytest.raises(topics.TopicError, match="已过期"):
            await operation.begin_creation()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["network", "write", "acknowledgement", "rejected"])
async def test_creation_failure_and_ambiguous_results_are_safe(topic_db, monkeypatch, failure):
    update, context = conversation()
    monkeypatch.setattr(thread_manager, "send_user_info_card", AsyncMock())
    if failure == "network":
        context.bot.create_forum_topic.side_effect = NetworkError("response lost")
    elif failure == "rejected":
        context.bot.create_forum_topic.side_effect = Forbidden("not allowed")
    else:
        original = topics.TopicOperation.activate

        async def fail(operation, thread_id, **kwargs):
            if failure == "acknowledgement":
                await original(operation, thread_id, **kwargs)
            raise sqlite3.OperationalError("binding write failed")

        monkeypatch.setattr(topics.TopicOperation, "activate", fail)

    async with topics.operation(FORUM, 42) as operation:
        if failure == "acknowledgement":
            topic = await thread_manager.get_or_create_thread(update, context, operation)
            assert topic.is_current and topic.thread_id == 88
        else:
            with pytest.raises((NetworkError, Forbidden, sqlite3.OperationalError)):
                await thread_manager.get_or_create_thread(update, context, operation)
    context.bot.delete_forum_topic.assert_not_awaited()
    context.bot.close_forum_topic.assert_not_awaited()
    if failure == "write":
        orphan = await topics.get_topic(FORUM, 88)
        assert orphan.user_id == 42 and not orphan.is_current
    if failure in {"network", "write"}:
        async with topics.operation(FORUM, 42) as operation:
            with pytest.raises(topics.TopicError, match="待管理员确认"):
                await thread_manager.get_or_create_thread(update, context, operation)
        context.bot.create_forum_topic.assert_awaited_once()
    elif failure == "rejected":
        async with topics.operation(FORUM, 42) as operation:
            assert await operation.begin_creation() is None


@pytest.mark.asyncio
@pytest.mark.parametrize("transient", [False, True])
async def test_pending_failure_only_retains_retryable_messages(topic_db, monkeypatch, transient):
    await bind(77)
    update, context = conversation()
    update.effective_message.message_id = 200001
    later, _ = conversation()
    later.effective_message.message_id = 200002
    for item in (update, later):
        item.effective_message.reply_to_message = None
        item.effective_message.external_reply = None
        item.effective_message.show_caption_above_media = None
    context.user_data["pending_updates"] = [[update], [later]]
    monkeypatch.setattr(user_handler, "_message_passes_moderation", AsyncMock(return_value=True))
    monkeypatch.setattr(user_handler, "_send_autoreply_if_enabled", AsyncMock())
    failure = NetworkError("connection interrupted") if transient else BadRequest("Message to copy not found")
    context.bot.copy_message.side_effect = [failure, MessageId(611), MessageId(612)]

    assert await user_handler._forward_pending_batches(context, 42) == (not transient)
    if transient:
        assert context.user_data["pending_updates"] == [[update], [later]]
        assert await user_handler._forward_pending_batches(context, 42)
        expected = [200001, 200001, 200002]
    else:
        assert "找不到原消息" in update.effective_message.reply_text.await_args.args[0]
        assert update.effective_message.reply_text.await_args.kwargs["reply_parameters"].allow_sending_without_reply
        assert await db.get_message_mapping_by_user_endpoint(42, 200001) is None
        expected = [200001, 200002]
    assert "pending_updates" not in context.user_data
    assert [call.kwargs["message_id"] for call in context.bot.copy_message.await_args_list] == expected
    assert (await db.get_message_mapping_by_user_endpoint(42, 200002))["thread_id"] == 77
    assert (await topics.current_topic(FORUM, 42)).thread_id == 77
    context.bot.create_forum_topic.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["partial_copy", "empty_copy", "send_network"])
async def test_incomplete_album_advances_queue_and_send_network_error_retries(topic_db, monkeypatch, failure):
    await bind(77)
    await save_mapping(42, 77)
    first, context = conversation()
    second, _ = conversation()
    later, _ = conversation()
    for number, update in enumerate((first, second, later), start=200001):
        item = update.effective_message
        item.message_id = number
        item.message_thread_id = None
        item.media_group_id = None if update is later else "album"
        item.reply_to_message = None
        item.external_reply = None
        item.show_caption_above_media = None
        item.quote = None
    if failure == "send_network":
        first.effective_message.reply_to_message = SimpleNamespace(chat_id=42, message_id=10)
        context.bot.send_media_group = AsyncMock(side_effect=[NetworkError("send interrupted"), [MessageId(520), MessageId(521)]])
        monkeypatch.setattr("services.message_relay._editable_media", lambda message: object())
    context.bot.copy_messages = AsyncMock(return_value=[MessageId(530)] if failure == "partial_copy" else [])
    context.bot.delete_messages = AsyncMock()
    context.user_data["pending_updates"] = [[first, second], [later]]
    monkeypatch.setattr(user_handler, "_message_passes_moderation", AsyncMock(return_value=True))
    monkeypatch.setattr(user_handler, "_send_autoreply_if_enabled", AsyncMock())

    completed = await user_handler._forward_pending_batches(context, 42)

    assert (await topics.current_topic(FORUM, 42)).thread_id == 77
    context.bot.create_forum_topic.assert_not_awaited()
    context.bot.reopen_forum_topic.assert_not_awaited()
    if failure == "send_network":
        assert not completed and context.user_data["pending_updates"] == [[first, second], [later]]
        context.bot.copy_message.assert_not_awaited()
        assert "相册未完整送达" not in first.effective_message.reply_text.await_args.args[0]
        assert await user_handler._forward_pending_batches(context, 42)
        context.bot.send_media_group.assert_awaited()
        assert context.bot.send_media_group.await_count == 2
        context.bot.copy_messages.assert_not_awaited()
    else:
        assert completed
        context.bot.copy_messages.assert_awaited_once()
        assert "重新发送整个相册" in first.effective_message.reply_text.await_args.args[0]
        assert await db.get_message_mapping_by_user_endpoint(42, 200001) is None
        assert await db.get_message_mapping_by_user_endpoint(42, 200002) is None
    if failure == "partial_copy":
        context.bot.delete_messages.assert_awaited_once_with(FORUM, [530])
    else:
        context.bot.delete_messages.assert_not_awaited()
    assert "pending_updates" not in context.user_data
    context.bot.copy_message.assert_awaited_once()
    assert context.bot.copy_message.await_args.kwargs["message_id"] == 200003
    assert (await db.get_message_mapping_by_user_endpoint(42, 200003))["thread_id"] == 77
