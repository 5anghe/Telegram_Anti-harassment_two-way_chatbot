"""Versioned panel settings read on the single bot process's message path."""

import json
from dataclasses import asdict, dataclass, replace
from typing import Generic, TypeVar

from config import config
from database.db_manager import db_manager


T = TypeVar('T')


class LiveSetting(Generic[T]):
    """Publish immutable snapshots only after SQLite commits. No DB read per message."""

    def __init__(self, key: str, description: str, model: type[T]):
        self.key = key
        self.description = description
        self.model = model
        self._path = None
        self._value = model()

    @property
    def current(self) -> T:
        return self._value if self._path == db_manager.db_path else self.model()

    async def _read(self, conn) -> T:
        async with conn.execute('SELECT value FROM settings WHERE key=?', (self.key,)) as cursor:
            row = await cursor.fetchone()
        return self.model(**json.loads(row[0])) if row else self.model()

    async def load(self, conn):
        self._value = await self._read(conn)
        self._path = db_manager.db_path

    async def change(self, revision: int, **changes) -> T:
        async with db_manager.get_connection() as conn:
            await conn.execute('BEGIN IMMEDIATE')
            current = await self._read(conn)
            if current.revision != revision:
                raise ValueError('设置已更新，请按最新面板重新操作。')
            updated = replace(current, **changes)
            if updated != current:
                updated = replace(updated, revision=revision + 1)
                await conn.execute(
                    '''INSERT INTO settings (key, value, description) VALUES (?, ?, ?)
                       ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=CURRENT_TIMESTAMP''',
                    (self.key, json.dumps(asdict(updated), ensure_ascii=False), self.description),
                )
            await conn.commit()
            self._value = updated
            self._path = db_manager.db_path
            return updated


DEFAULT_WELCOME = (
    '你好, {name}!\n\n欢迎使用双向聊天机器人。\n'
    '你可以直接在这里发送消息，管理员会尽快回复你。'
)
MAX_WELCOME = 1500


@dataclass(frozen=True)
class ChatSettings:
    # Never adopt the legacy, unused ai_filter_enabled=1 or welcome_message seed rows.
    ai_filter: bool | None = None
    welcome: str | None = None
    revision: int = 0

    @property
    def ai_enabled(self) -> bool:
        return config.ENABLE_AI_FILTER if self.ai_filter is None else self.ai_filter

    def greeting(self, name: str, *, start: bool = False) -> str:
        template = self.welcome or DEFAULT_WELCOME
        if start and self.welcome is None:
            template += '\n\n输入 /help 查看更多帮助信息。'
        return template.replace('{name}', name or '朋友')


chat_settings = LiveSetting('chat_settings', '内容审查和欢迎语', ChatSettings)


def clean_welcome(text: str) -> str:
    text = text.strip()
    if not text or len(text) > MAX_WELCOME or text.count('{name}') > 5:
        raise ValueError(f'欢迎语须为 1 至 {MAX_WELCOME} 个字符，最多使用 5 次 {{name}}。')
    return text
