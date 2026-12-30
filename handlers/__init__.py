import re

from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, filters
from .command_handler import start, help_command, block, unblock, blacklist, stats, getid, autoreply, panel, exempt
from .user_handler import handle_edited_message, handle_message
from .callback_handler import handle_callback
from .admin_handler import handle_admin_edit, handle_admin_reply, view_filtered
from config import config


def register_handlers(app: Application):
    from .settings_panel import SettingsReply, handle_settings_reply

    # Consume private replies to our prompts before command dispatch or message relay.
    if config.FORUM_GROUP_ID and config.ADMIN_IDS:
        app.add_handler(MessageHandler(filters.ChatType.PRIVATE & SettingsReply(), handle_settings_reply))
    new_message = filters.UpdateType.MESSAGE
    app.add_handler(CommandHandler("getid", getid, filters=new_message))
    app.add_handler(CommandHandler(
        "start",
        start,
        filters=new_message & filters.ChatType.PRIVATE,
    ))

    if config.FORUM_GROUP_ID and config.ADMIN_IDS:
        relayable_content = (
            filters.TEXT
            | filters.ANIMATION
            | filters.AUDIO
            | filters.CONTACT
            | filters.Dice.ALL
            | filters.Document.ALL
            | filters.GAME
            | filters.LOCATION
            | filters.PHOTO
            | filters.POLL
            | filters.Sticker.ALL
            | filters.STORY
            | filters.VENUE
            | filters.VIDEO
            | filters.VIDEO_NOTE
            | filters.VOICE
        )
        topic_command_pattern = re.compile(r"^/(?:bind|topics)(?:@[A-Za-z0-9_]+)?(?=\s|$)", re.IGNORECASE)
        relayable_content &= ~(filters.Regex(topic_command_pattern) | filters.CaptionRegex(topic_command_pattern))
        admin_chat = filters.Chat(chat_id=config.FORUM_GROUP_ID)
        configured_admin = filters.User(user_id=config.ADMIN_IDS)

        app.add_handler(CommandHandler(
            "help",
            help_command,
            filters=new_message & filters.ChatType.PRIVATE,
        ))
        app.add_handler(CommandHandler("block", block, filters=new_message))
        app.add_handler(CommandHandler("unblock", unblock, filters=new_message))
        app.add_handler(CommandHandler("panel", panel, filters=new_message))
        app.add_handler(CommandHandler("blacklist", blacklist, filters=new_message))
        app.add_handler(CommandHandler("stats", stats, filters=new_message))
        app.add_handler(CommandHandler(
            "view_filtered",
            view_filtered,
            filters=new_message,
        ))
        app.add_handler(CommandHandler("autoreply", autoreply, filters=new_message))
        app.add_handler(CommandHandler("exempt", exempt, filters=new_message))
        from .topic_handler import bind_command, handle_topic_status, topics_command
        topic_commands = new_message & admin_chat & configured_admin
        app.add_handler(CommandHandler("bind", bind_command, filters=topic_commands))
        app.add_handler(CommandHandler("topics", topics_command, filters=topic_commands))
        app.add_handler(MessageHandler(
            new_message & admin_chat & (filters.StatusUpdate.FORUM_TOPIC_CLOSED | filters.StatusUpdate.FORUM_TOPIC_REOPENED),
            handle_topic_status,
        ))
        
        app.add_handler(MessageHandler(
            filters.UpdateType.MESSAGE & admin_chat & configured_admin &
            relayable_content,
            handle_admin_reply
        ))

        app.add_handler(MessageHandler(
            filters.UpdateType.EDITED_MESSAGE & admin_chat & configured_admin &
            relayable_content,
            handle_admin_edit
        ))
        
        app.add_handler(MessageHandler(
            filters.UpdateType.MESSAGE & relayable_content &
            filters.ChatType.PRIVATE,
            handle_message
        ))

        app.add_handler(MessageHandler(
            filters.UpdateType.EDITED_MESSAGE & relayable_content &
            filters.ChatType.PRIVATE,
            handle_edited_message
        ))
        
        app.add_handler(CallbackQueryHandler(handle_callback))
    else:
        print("警告: FORUM_GROUP_ID 或 ADMIN_IDS 未设置。已禁用大部分功能。")
