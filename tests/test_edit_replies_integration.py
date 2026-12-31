"""Exercise the real queues, SQLite mappings and PTB request serialization, without Telegram."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram import Bot, Update
from telegram.request import BaseRequest

from config import config
from handlers import admin_handler, user_handler
from services.media_group_buffer import run_serialized
from services.message_relay import relay_message
from services.rate_limiter import RateLimiter
from test_thread_manager import FORUM, bind, topic_db


@pytest.mark.asyncio
async def test_rapid_edits_and_admin_reply_across_restart(topic_db, monkeypatch):
    await bind(77)
    monkeypatch.setattr(config, "ADMIN_IDS", [9001])
    monkeypatch.setattr(user_handler, "rate_limiter", RateLimiter())
    moderate = AsyncMock(return_value=True)
    monkeypatch.setattr(user_handler, "_message_passes_moderation", moderate)
    calls = []

    async def post(url, request_data, **kwargs):
        method = url.rsplit("/", 1)[1]
        params = request_data.parameters
        calls.append((method, params))
        chat_id = params["chat_id"]
        return {
            "message_id": 500 + len(calls), "date": 1700000000,
            "chat": {"id": chat_id, "type": "private" if chat_id == 42 else "supergroup"},
            "text": params.get("text"),
        }

    request = AsyncMock(spec=BaseRequest)
    request.post.side_effect = post
    bot = Bot("99:offline", request=request, get_updates_request=request)

    def context():
        return SimpleNamespace(bot=bot, bot_data={}, user_data={}, application=asyncio)

    def update(uid, body, edited=False):
        key = "edited_message" if edited else "message"
        # Distinct edits can share an edit_date, including a change back to the original.
        if edited:
            body = dict(body, edit_date=1700000001)
        return Update.de_json({"update_id": uid, key: body}, bot)

    async def flush():
        await run_serialized(ctx, 42, lambda: asyncio.sleep(0))

    ctx = context()
    original = {
        "chat": {"id": 42, "type": "private"}, "message_id": 10, "date": 1700000000,
        "from": {"id": 42, "first_name": "Sender", "is_bot": False}, "text": "123",
    }
    await relay_message(bot, update(1, original).message, FORUM, 42, "user", 77)
    for uid, text in [(2, "124"), (3, "125")]:
        await user_handler.handle_edited_message(update(uid, dict(original, text=text), True), ctx)
    await flush()
    assert [method for method, _ in calls] == ["copyMessage", "sendMessage", "sendMessage"]

    await topic_db.initialize()
    ctx = context()
    for uid, text in [(2, "124"), (4, "123"), (5, "123")]:
        await user_handler.handle_edited_message(update(uid, dict(original, text=text), True), ctx)
    await flush()
    assert [call.args[0].text for call in moderate.await_args_list] == ["124", "125", "123"]
    assert [params["text"] for _, params in calls[1:]] == ["124 [E1]", "125 [E2]", "123 [E3]"]
    for method, params in calls[1:]:
        assert method == "sendMessage"
        assert (params["chat_id"], params["message_thread_id"]) == (FORUM, 77)
        assert params["reply_parameters"]["message_id"] == 501
        assert not params["reply_parameters"].get("allow_sending_without_reply")

    topic = {
        "chat": {"id": FORUM, "type": "supergroup", "is_forum": True}, "date": 1700000000,
        "is_topic_message": True, "message_thread_id": 77,
    }
    admin = {
        **topic, "message_id": 610, "text": "收到",
        "from": {"id": 9001, "first_name": "Admin", "is_bot": False},
        "reply_to_message": dict(topic, message_id=502, text="124 [E1]"),
        "quote": {"text": "[E1]", "position": 4, "is_manual": True},
    }
    await admin_handler.handle_admin_reply(update(6, admin), ctx)
    await flush()
    method, reply = calls[-1]
    assert method == "copyMessage" and reply["chat_id"] == 42
    assert reply["reply_parameters"]["message_id"] == 10
    assert "quote" not in reply["reply_parameters"]

    await admin_handler.handle_admin_edit(update(7, dict(admin, text="已处理"), True), ctx)
    await flush()
    method, edited = calls[-1]
    assert len(calls) == 6 and method == "editMessageText"
    assert (edited["chat_id"], edited["message_id"], edited["text"]) == (42, 505, "已处理")
