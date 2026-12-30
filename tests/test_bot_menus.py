from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram.ext import CommandHandler

from config import config
from database import models as db
from handlers import register_handlers
from handlers.callback_handler import _build_ai_model_selection_view, handle_callback
from handlers.command_handler import main_panel
from services.telegram_commands import get_group_chat_commands, get_private_chat_commands


@pytest.mark.parametrize('configured', [False, True])
def test_commands_match_handlers_and_chat_scope(configured, monkeypatch):
    monkeypatch.setattr(config, 'FORUM_GROUP_ID', -100123 if configured else 0)
    monkeypatch.setattr(config, 'ADMIN_IDS', [1] if configured else [])
    handlers = []
    register_handlers(SimpleNamespace(add_handler=handlers.append))
    registered = [
        command for handler in handlers if isinstance(handler, CommandHandler)
        for command in handler.commands
    ]
    shared = ['block', 'unblock', 'panel', 'blacklist', 'stats', 'view_filtered',
              'autoreply', 'exempt'] if configured else []
    private = ['start', 'getid'] + (['help'] if configured else []) + shared
    assert [item.command for item in get_private_chat_commands()] == private
    topic_commands = ['topics', 'bind'] if configured else []
    assert [item.command for item in get_group_chat_commands()] == ['getid', *shared, *topic_commands]
    assert sorted(registered) == sorted(private + topic_commands)


@pytest.mark.asyncio
async def test_panel_and_model_selection_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'ADMIN_IDS', [1])
    monkeypatch.setattr(db.db_manager, 'db_path', str(tmp_path / 'bot.db'))
    await db.db_manager.initialize()
    _, panel = await main_panel()
    assert [button.callback_data for row in panel.inline_keyboard for button in row] == [
        'panel_blacklist_page_1', 'panel_stats', 'panel_filtered_page_1', 'panel_autoreply',
        'panel_exemptions_page_1', 'panel_ai_settings', 'panel_verification', 'panel_rate_limit',
        'panel_moderation', 'panel_welcome',
    ]

    app = SimpleNamespace(bot_data={})
    model = 'model-' + 'a' * 80
    _, choices = _build_ai_model_selection_view(app, 'openai', 'verification', [model])
    data = choices.inline_keyboard[0][0].callback_data
    assert len(data.encode()) <= 64
    query = SimpleNamespace(data=data, from_user=SimpleNamespace(id=1),
                            answer=AsyncMock(), edit_message_text=AsyncMock())
    await handle_callback(SimpleNamespace(callback_query=query), SimpleNamespace(application=app))
    async with db.db_manager.get_connection() as conn:
        async with conn.execute("SELECT value FROM settings WHERE key='openai_model_verification'") as cursor:
            assert (await cursor.fetchone())[0] == model
