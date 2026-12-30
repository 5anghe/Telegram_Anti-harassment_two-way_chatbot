import asyncio
import logging
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from secrets import token_hex
from weakref import WeakValueDictionary

from .db_manager import db_manager


class TopicError(Exception):
    """A topic operation was refused before routing or changing ownership."""


@dataclass(frozen=True)
class Topic:
    chat_id: int
    thread_id: int
    user_id: int
    state: str
    is_current: int
    generation: int
    updated_at: str
    service_message_id: int


async def _one(db, sql, parameters=()):
    async with db.execute(sql, parameters) as cursor:
        return await cursor.fetchone()


async def _all(db, sql, parameters=()):
    async with db.execute(sql, parameters) as cursor:
        return await cursor.fetchall()


async def migrate(db, legacy_forum_group_id=None):
    if await _one(db, "SELECT 1 FROM sqlite_master WHERE name = 'forum_topics'"):
        return

    try:
        legacy_chat = int(legacy_forum_group_id) if legacy_forum_group_id else None
    except ValueError:
        raise ValueError('LEGACY_FORUM_GROUP_ID 必须是负数群 ID') from None
    if legacy_chat is not None and not -(1 << 63) <= legacy_chat < 0:
        raise ValueError('LEGACY_FORUM_GROUP_ID 必须是负数群 ID')

    # Keep the old users.thread_id values intact. Exact message endpoints take
    # precedence over an operator-supplied group. Unscoped claims guard against takeover.
    await db.execute('''
        CREATE TABLE forum_legacy_topics (
            user_id INTEGER PRIMARY KEY,
            thread_id INTEGER NOT NULL,
            chat_id INTEGER,
            resolved INTEGER NOT NULL DEFAULT 0
        )
    ''')
    await db.execute('CREATE INDEX forum_legacy_thread ON forum_legacy_topics(thread_id)')
    await db.execute('''
        CREATE TABLE forum_topics (
            chat_id INTEGER NOT NULL,
            thread_id INTEGER NOT NULL CHECK (thread_id > 1),
            user_id INTEGER NOT NULL REFERENCES users(user_id),
            state TEXT NOT NULL CHECK (state IN ('unknown', 'open', 'closed', 'missing')),
            is_current INTEGER NOT NULL CHECK (is_current IN (0, 1)),
            generation INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            service_message_id INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (chat_id, thread_id),
            CHECK (state != 'missing' OR is_current = 0)
        )
    ''')
    await db.execute('''
        CREATE UNIQUE INDEX forum_current_user ON forum_topics(chat_id, user_id)
        WHERE is_current = 1
    ''')
    await db.execute('CREATE INDEX forum_user_history ON forum_topics(user_id, chat_id)')
    await db.execute('''
        CREATE TABLE forum_topic_events (
            id INTEGER PRIMARY KEY,
            chat_id INTEGER NOT NULL,
            thread_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            action TEXT NOT NULL,
            reason TEXT NOT NULL,
            actor_id INTEGER,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    await db.execute('CREATE INDEX forum_events_user ON forum_topic_events(user_id, chat_id, id)')
    await db.execute('''
        CREATE TABLE forum_topic_operations (
            user_id INTEGER PRIMARY KEY,
            token TEXT NOT NULL,
            expires_at REAL NOT NULL
        )
    ''')
    await db.execute('''
        CREATE TABLE forum_topic_creations (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            token TEXT NOT NULL,
            thread_id INTEGER,
            started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (chat_id, user_id)
        )
    ''')
    await db.execute('''
        INSERT INTO forum_legacy_topics (user_id, thread_id, chat_id)
        SELECT u.user_id, u.thread_id,
            CASE
                WHEN COUNT(m.thread_id) > 0 THEN
                    CASE WHEN MIN(m.admin_chat_id) = MAX(m.admin_chat_id) AND MIN(m.admin_chat_id) < 0
                         THEN MIN(m.admin_chat_id) END
                WHEN NOT EXISTS (
                    SELECT 1 FROM message_mappings other
                    WHERE other.user_id = u.user_id AND other.admin_chat_id != ?
                ) THEN ?
            END
        FROM users u LEFT JOIN message_mappings m
          ON m.user_id = u.user_id AND m.thread_id = u.thread_id
        WHERE u.thread_id > 1
        GROUP BY u.user_id
    ''', (legacy_chat, legacy_chat))
    await db.execute('''
        WITH claims AS (
            SELECT admin_chat_id AS chat_id, thread_id, user_id, 0 AS is_current
            FROM message_mappings WHERE admin_chat_id < 0 AND thread_id > 1
            UNION ALL
            SELECT chat_id, thread_id, user_id, 1
            FROM forum_legacy_topics WHERE chat_id IS NOT NULL
        ), owners AS (
            SELECT chat_id, thread_id, MIN(user_id) AS user_id, MAX(is_current) AS is_current
            FROM claims GROUP BY chat_id, thread_id HAVING MIN(user_id) = MAX(user_id)
        )
        INSERT INTO forum_topics (chat_id, thread_id, user_id, state, is_current, generation)
        SELECT o.chat_id, o.thread_id, o.user_id, 'unknown', o.is_current, o.is_current
        FROM owners o JOIN users u ON u.user_id = o.user_id
        WHERE NOT EXISTS (
            SELECT 1 FROM forum_legacy_topics l
            WHERE l.thread_id = o.thread_id AND l.user_id != o.user_id AND l.chat_id IS NULL
        )
    ''')
    await db.execute('''
        UPDATE forum_legacy_topics AS l SET resolved = 1
        WHERE EXISTS (SELECT 1 FROM forum_topics t WHERE t.user_id = l.user_id AND t.is_current)
    ''')
    await db.execute('''
        INSERT INTO forum_topic_events (chat_id, thread_id, user_id, action, reason)
        SELECT chat_id, thread_id, user_id, 'imported',
               CASE WHEN is_current THEN 'legacy_current' ELSE 'legacy_message_mappings' END
        FROM forum_topics
    ''')


async def _topic(db, chat_id, *, thread_id=None, user_id=None):
    if thread_id is None:
        row = await _one(db, 'SELECT * FROM forum_topics WHERE chat_id = ? AND user_id = ? AND is_current',
                         (chat_id, user_id))
    else:
        row = await _one(db, 'SELECT * FROM forum_topics WHERE chat_id = ? AND thread_id = ?',
                         (chat_id, thread_id))
    return Topic(*row) if row else None


async def get_topic(chat_id, thread_id):
    if thread_id is None:
        return None
    async with db_manager.get_connection() as db:
        return await _topic(db, chat_id, thread_id=thread_id)


async def current_topic(chat_id, user_id):
    async with db_manager.get_connection() as db:
        return await _topic(db, chat_id, user_id=user_id)


async def _version(db, chat_id, user_id):
    row = await _one(db, 'SELECT COALESCE(MAX(id), 0) FROM forum_topic_events WHERE chat_id = ? AND user_id = ?',
                     (chat_id, user_id))
    return row[0]


async def _legacy_unresolved(db, chat_id, user_id):
    return await _one(db, '''
        SELECT thread_id FROM forum_legacy_topics
        WHERE user_id = ? AND NOT resolved AND (chat_id IS NULL OR chat_id = ?)
    ''', (user_id, chat_id))


@dataclass(frozen=True)
class TopicSnapshot:
    current: Topic | None
    version: int
    legacy_thread: int | None
    pending_creation: tuple[int | None, str] | None


async def _snapshot(db, chat_id, user_id):
    legacy = await _legacy_unresolved(db, chat_id, user_id)
    pending = await _one(db, 'SELECT thread_id, started_at FROM forum_topic_creations WHERE chat_id = ? AND user_id = ?',
                         (chat_id, user_id))
    return TopicSnapshot(await _topic(db, chat_id, user_id=user_id),
                         await _version(db, chat_id, user_id), legacy[0] if legacy else None, pending)


async def snapshot(chat_id, user_id):
    async with db_manager.get_connection() as db:
        await db.execute('BEGIN')
        return await _snapshot(db, chat_id, user_id)


async def history(chat_id, user_id, limit, offset):
    async with db_manager.get_connection() as db:
        await db.execute('BEGIN')
        records = await _all(db, '''
            SELECT * FROM forum_topics WHERE user_id = ?
            ORDER BY (chat_id = ?) DESC, is_current DESC, updated_at DESC, thread_id DESC
            LIMIT ? OFFSET ?
        ''', (user_id, chat_id, limit, offset))
        return await _snapshot(db, chat_id, user_id), [Topic(*row) for row in records]


async def _check_target(db, chat_id, thread_id, user_id):
    if chat_id >= 0 or thread_id <= 1:
        raise TopicError('请选择管理群里的普通话题。')
    if not await _one(db, 'SELECT 1 FROM users WHERE user_id = ?', (user_id,)):
        raise TopicError('找不到该用户，请核对 Telegram ID。')
    if await _one(db, '''
        SELECT 1 FROM forum_topics WHERE chat_id = ? AND thread_id = ? AND user_id != ?
        UNION ALL
        SELECT 1 FROM message_mappings WHERE admin_chat_id = ? AND thread_id = ? AND user_id != ?
        UNION ALL
        SELECT 1 FROM forum_legacy_topics WHERE thread_id = ? AND user_id != ?
            AND (chat_id IS NULL OR chat_id = ?)
        UNION ALL
        SELECT 1 FROM forum_topic_creations WHERE chat_id = ? AND thread_id = ? AND user_id != ?
        LIMIT 1
    ''', (chat_id, thread_id, user_id, chat_id, thread_id, user_id, thread_id, user_id, chat_id,
          chat_id, thread_id, user_id)):
        raise TopicError('该话题已有其他用户的归属记录或归属冲突，无法绑定。')
    target = await _topic(db, chat_id, thread_id=thread_id)
    if target and target.state == 'missing':
        raise TopicError('该话题已确认不存在，请选择另一个话题。')
    return target


async def check_target(chat_id, thread_id, user_id):
    async with db_manager.get_connection() as db:
        await db.execute('BEGIN')
        return await _check_target(db, chat_id, thread_id, user_id)


async def _event(db, chat_id, thread_id, user_id, action, reason, actor_id):
    await db.execute('''
        INSERT INTO forum_topic_events (chat_id, thread_id, user_id, action, reason, actor_id)
        VALUES (?, ?, ?, ?, ?, ?)
    ''', (chat_id, thread_id, user_id, action, reason, actor_id))


logger = logging.getLogger(__name__)


_LEASE_SECONDS = 120
_OPERATION_TIMEOUT = 60
_locks = WeakValueDictionary()


@asynccontextmanager
async def operation(chat_id, user_id):
    # The existing relay queue orders updates in-process. This lock also covers
    # direct callers, and the lease fences other SQLite connections/processes.
    lock = _locks.setdefault(user_id, asyncio.Lock())
    async with lock:
        token = token_hex(16)
        async with db_manager.get_connection() as db:
            now = time.time()
            claimed = await db.execute('''
                INSERT INTO forum_topic_operations VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET token = excluded.token, expires_at = excluded.expires_at
                WHERE forum_topic_operations.expires_at <= ?
            ''', (user_id, token, now + _LEASE_SECONDS, now))
            await db.commit()
        if claimed.rowcount != 1:
            raise TopicError('该用户的话题正在处理，请稍后重试。')
        try:
            async with asyncio.timeout(_OPERATION_TIMEOUT):
                yield TopicOperation(chat_id, user_id, token)
        finally:
            try:
                async with db_manager.get_connection() as db:
                    await db.execute('DELETE FROM forum_topic_operations WHERE user_id = ? AND token = ?',
                                     (user_id, token))
                    await db.commit()
            except Exception:
                logger.exception("释放用户 %s 的话题处理锁失败", user_id)


@dataclass(frozen=True)
class TopicOperation:
    chat_id: int
    user_id: int
    token: str

    async def _ensure(self, db):
        if not await _one(db, '''
            SELECT 1 FROM forum_topic_operations WHERE user_id = ? AND token = ? AND expires_at > ?
        ''', (self.user_id, self.token, time.time())):
            raise TopicError('话题操作已过期，请重试。')

    async def ensure(self):
        async with db_manager.get_connection() as db:
            await self._ensure(db)

    @asynccontextmanager
    async def _write(self):
        async with db_manager.get_connection() as db:
            await db.execute('BEGIN IMMEDIATE')
            await self._ensure(db)
            yield db
            await db.commit()

    async def begin_creation(self):
        async with self._write() as db:
            current = await _topic(db, self.chat_id, user_id=self.user_id)
            if current:
                return current
            if await _legacy_unresolved(db, self.chat_id, self.user_id):
                raise TopicError('旧话题归属需要管理员确认，请联系管理员。')
            if not await _one(db, 'SELECT 1 FROM users WHERE user_id = ?', (self.user_id,)):
                raise TopicError('找不到该用户。')
            started = await db.execute('INSERT OR IGNORE INTO forum_topic_creations (chat_id, user_id, token) VALUES (?, ?, ?)',
                                       (self.chat_id, self.user_id, self.token))
            if started.rowcount != 1:
                raise TopicError('上次建话题的结果待管理员确认，请联系管理员。')
            return None

    async def record_created_thread(self, thread_id, *, actor_id):
        async with self._write() as db:
            saved = await db.execute('UPDATE forum_topic_creations SET thread_id = ? WHERE chat_id = ? AND user_id = ? AND token = ?',
                                     (thread_id, self.chat_id, self.user_id, self.token))
            if saved.rowcount != 1:
                raise TopicError('建话题请求已失效，请检查当前绑定。')
            if await _check_target(db, self.chat_id, thread_id, self.user_id):
                raise TopicError('新话题 ID 与已有话题记录冲突。')
            await db.execute('''
                INSERT INTO forum_topics (chat_id, thread_id, user_id, state, is_current)
                VALUES (?, ?, ?, 'open', 0)
            ''', (self.chat_id, thread_id, self.user_id))
            await _event(db, self.chat_id, thread_id, self.user_id, 'created', 'automatic_creation', actor_id)

    async def cancel_creation(self):
        async with self._write() as db:
            await db.execute('DELETE FROM forum_topic_creations WHERE chat_id = ? AND user_id = ? AND token = ?',
                             (self.chat_id, self.user_id, self.token))

    async def _check_confirmation(self, db, expected_version, expires_at):
        if expires_at <= time.monotonic():
            raise TopicError('确认已过期，请重新发起。')
        if await _version(db, self.chat_id, self.user_id) != expected_version:
            raise TopicError('话题状态已变化，请重新发起操作。')

    async def validate_confirmation(self, expected_version, expires_at):
        async with db_manager.get_connection() as db:
            await db.execute('BEGIN')
            await self._ensure(db)
            await self._check_confirmation(db, expected_version, expires_at)

    async def activate(self, thread_id, *, actor_id, expected_version=None, expires_at=0):
        creating = expected_version is None
        async with self._write() as db:
            if creating:
                if not await _one(db, 'SELECT 1 FROM forum_topic_creations WHERE chat_id = ? AND user_id = ? AND token = ? AND thread_id = ?',
                                  (self.chat_id, self.user_id, self.token, thread_id)):
                    raise TopicError('建话题请求已失效，请检查当前绑定。')
            else:
                await self._check_confirmation(db, expected_version, expires_at)
            current = await _topic(db, self.chat_id, user_id=self.user_id)
            if creating and current:
                raise TopicError('该用户已有主话题。')
            target = await _check_target(db, self.chat_id, thread_id, self.user_id)
            if target and target.is_current:
                raise TopicError('目标已经是当前主话题。')
            if not creating and not target and await _one(db, '''
                SELECT 1 FROM forum_topic_creations c JOIN forum_topic_operations o
                  ON c.user_id = o.user_id AND c.token = o.token
                WHERE c.chat_id = ? AND c.user_id != ? AND o.expires_at > ?
            ''', (self.chat_id, self.user_id, time.time())):
                raise TopicError('群里正在创建新话题，请稍后确认归属后重试。')
            if current:
                await db.execute('UPDATE forum_topics SET is_current = 0, updated_at = CURRENT_TIMESTAMP WHERE chat_id = ? AND thread_id = ?',
                                 (self.chat_id, current.thread_id))
                await _event(db, self.chat_id, current.thread_id, self.user_id, 'unbound', 'manual_switch', actor_id)
            await db.execute('''
                INSERT INTO forum_topics (chat_id, thread_id, user_id, state, is_current, generation)
                VALUES (?, ?, ?, ?, 1, 1)
                ON CONFLICT(chat_id, thread_id) DO UPDATE SET is_current = 1,
                    generation = generation + 1, updated_at = CURRENT_TIMESTAMP
            ''', (self.chat_id, thread_id, self.user_id, 'open' if creating else 'unknown'))
            await _event(db, self.chat_id, thread_id, self.user_id,
                         'bound', 'automatic_creation' if creating else 'manual_bind', actor_id)
            await db.execute('''
                UPDATE forum_legacy_topics SET resolved = 1,
                    chat_id = CASE WHEN thread_id = ? AND chat_id IS NULL THEN ? ELSE chat_id END
                WHERE user_id = ? AND (chat_id IS NULL OR chat_id = ?)
            ''', (thread_id, self.chat_id, self.user_id, self.chat_id))
            await db.execute('DELETE FROM forum_topic_creations WHERE chat_id = ? AND user_id = ?',
                             (self.chat_id, self.user_id))
            return await _topic(db, self.chat_id, thread_id=thread_id)

    async def change_state(self, topic, state, *, action, reason, actor_id):
        async with self._write() as db:
            current = await _topic(db, self.chat_id, thread_id=topic.thread_id)
            if current != topic or topic.user_id != self.user_id or topic.chat_id != self.chat_id:
                raise TopicError('话题状态已变化，请重新发起操作。')
            await db.execute('''
                UPDATE forum_topics SET state = ?, is_current = ?, updated_at = CURRENT_TIMESTAMP
                WHERE chat_id = ? AND thread_id = ?
            ''', (state, topic.is_current if state != 'missing' else 0, self.chat_id, topic.thread_id))
            await _event(db, self.chat_id, topic.thread_id, self.user_id, action, reason, actor_id)
            return await _topic(db, self.chat_id, thread_id=topic.thread_id)

    async def observe_state(self, thread_id, state, actor_id, message_id, message_date):
        async with self._write() as db:
            topic = await _topic(db, self.chat_id, thread_id=thread_id)
            if (not topic or topic.user_id != self.user_id or topic.state == 'missing'
                    or message_id <= topic.service_message_id or message_date < topic.updated_at):
                return
            await db.execute('UPDATE forum_topics SET service_message_id = ? WHERE chat_id = ? AND thread_id = ?',
                             (message_id, self.chat_id, thread_id))
            if state != topic.state:
                await db.execute('UPDATE forum_topics SET state = ?, updated_at = CURRENT_TIMESTAMP WHERE chat_id = ? AND thread_id = ?',
                                 (state, self.chat_id, thread_id))
                await _event(db, self.chat_id, thread_id, self.user_id, 'closed' if state == 'closed' else 'reopened',
                             'telegram_service_message', actor_id)
