from datetime import datetime, timezone, timedelta
from .db_manager import db_manager
from .verification_settings import read_policy
from config import config

async def get_user(user_id: int):
    async with db_manager.get_connection() as db:
        async with db.execute(
            'SELECT * FROM users WHERE user_id = ?',
            (user_id,)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                return dict(zip([col[0] for col in cursor.description], row))
            return None

async def add_user(user_id: int, username: str, first_name: str, last_name: str = None, language_code: str = None):
    async with db_manager.get_connection() as db:
        await db.execute('''
            INSERT INTO users
            (user_id, username, first_name, last_name, language_code, last_active)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                first_name = excluded.first_name,
                last_name = excluded.last_name,
                language_code = excluded.language_code,
                last_active = excluded.last_active
        ''', (user_id, username, first_name, last_name, language_code, datetime.now()))
        await db.commit()

async def update_user_profile(user_id: int, username: str, first_name: str, last_name: str = None, language_code: str = None):
    async with db_manager.get_connection() as db:
        await db.execute(
            '''
            UPDATE users
            SET username = ?, first_name = ?, last_name = ?, language_code = ?, last_active = ?
            WHERE user_id = ?
            ''',
            (username, first_name, last_name, language_code, datetime.now(), user_id)
        )
        await db.commit()

async def update_user_verification(user_id: int, is_verified: bool):
    async with db_manager.get_connection() as db:
        await db.execute(
            'UPDATE users SET is_verified = ? WHERE user_id = ?',
            (1 if is_verified else 0, user_id)
        )
        await db.commit()


async def complete_verification(user_id: int, *, unblock: bool, revision: int, method: str) -> bool:
    async with db_manager.get_connection() as db:
        # A concurrent admin edit must not authorize an old challenge.
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            "SELECT 1 FROM rate_limit_timeouts WHERE user_id = ? AND expires_at > CAST(strftime('%s', 'now') AS INTEGER)",
            (user_id,),
        ) as cursor:
            if await cursor.fetchone():
                return False
        policy = await read_policy(db)
        if revision != policy.revision or not policy.allows(unblock) or method not in policy.methods:
            return False
        if unblock:
            changed = await db.execute('''
                UPDATE users SET is_verified = 1, is_blacklisted = 0, blacklist_strikes = 0
                WHERE user_id = ? AND EXISTS (
                    SELECT 1 FROM blacklist WHERE user_id = users.user_id AND permanent = 0
                )
            ''', (user_id,))
            if changed.rowcount != 1:
                return False
            await db.execute('DELETE FROM blacklist WHERE user_id = ? AND permanent = 0', (user_id,))
        else:
            changed = await db.execute('''
                UPDATE users SET is_verified = 1
                WHERE user_id = ? AND NOT EXISTS (
                    SELECT 1 FROM blacklist WHERE user_id = users.user_id
                )
            ''', (user_id,))
            if changed.rowcount != 1:
                return False
        await db.commit()
        return True

async def update_user_thread_id(user_id: int, thread_id: int):
    async with db_manager.get_connection() as db:
        await db.execute(
            'UPDATE users SET thread_id = ? WHERE user_id = ?',
            (thread_id, user_id)
        )
        await db.commit()

async def get_user_by_thread_id(thread_id: int):
    async with db_manager.get_connection() as db:
        async with db.execute(
            'SELECT * FROM users WHERE thread_id = ?',
            (thread_id,)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                return dict(zip([col[0] for col in cursor.description], row))
            return None

async def save_message(user_id: int, message_id: int, content: str, direction: str, media_type: str = None, media_file_id: str = None):
    async with db_manager.get_connection() as db:
        await db.execute('''
            INSERT INTO messages
            (user_id, message_id, content, direction, media_type, media_file_id)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (user_id, message_id, content, direction, media_type, media_file_id))
        await db.commit()


_MESSAGE_MAPPING_FIELDS = (
    'user_id',
    'user_chat_id',
    'user_message_id',
    'admin_chat_id',
    'admin_message_id',
    'thread_id',
    'origin_side',
)


def _message_mapping_from_row(cursor, row):
    if row is None:
        return None
    return dict(zip([column[0] for column in cursor.description], row))


async def _get_message_mapping_by_endpoint(db, side: str, chat_id: int, message_id: int):
    if side not in {'user', 'admin'}:
        raise ValueError(f"Unsupported message mapping side: {side}")

    async with db.execute(
        f'''
            SELECT m.*, (
                SELECT fingerprint FROM message_edit_events
                WHERE mapping_id = m.id ORDER BY id DESC LIMIT 1
            ) IS NOT (
                SELECT fingerprint FROM message_edit_events
                WHERE mapping_id = m.id AND edit_number = 0
            ) AS snapshot_changed
            FROM message_mappings m
            WHERE {side}_chat_id = ? AND {side}_message_id = ?
        ''',
        (chat_id, message_id)
    ) as cursor:
        return _message_mapping_from_row(cursor, await cursor.fetchone())


async def save_message_mapping(
    user_id: int,
    user_chat_id: int,
    user_message_id: int,
    admin_chat_id: int,
    admin_message_id: int,
    thread_id: int,
    origin_side: str,
    fingerprint: bytes | None = None,
    source_update_id: int | None = None,
):
    mappings = await save_message_mappings([{
        'user_id': user_id,
        'user_chat_id': user_chat_id,
        'user_message_id': user_message_id,
        'admin_chat_id': admin_chat_id,
        'admin_message_id': admin_message_id,
        'thread_id': thread_id,
        'origin_side': origin_side,
        'fingerprint': fingerprint,
        'source_update_id': source_update_id,
    }])
    return mappings[0]


async def save_message_mappings(mappings: list[dict]):
    if not mappings:
        return []

    expected_mappings = []
    for mapping in mappings:
        expected = {field: mapping[field] for field in _MESSAGE_MAPPING_FIELDS}
        if expected['origin_side'] not in {'user', 'admin'}:
            raise ValueError("origin_side must be either 'user' or 'admin'")
        expected_mappings.append(expected)

    async with db_manager.get_connection() as db:
        try:
            for expected in expected_mappings:
                await db.execute('''
                    INSERT INTO message_mappings (
                        user_id,
                        user_chat_id,
                        user_message_id,
                        admin_chat_id,
                        admin_message_id,
                        thread_id,
                        origin_side
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT DO NOTHING
                ''', tuple(expected[field] for field in _MESSAGE_MAPPING_FIELDS))

            saved_mappings = []
            for expected, source in zip(expected_mappings, mappings):
                user_mapping = await _get_message_mapping_by_endpoint(
                    db,
                    'user',
                    expected['user_chat_id'],
                    expected['user_message_id'],
                )
                admin_mapping = await _get_message_mapping_by_endpoint(
                    db,
                    'admin',
                    expected['admin_chat_id'],
                    expected['admin_message_id'],
                )

                if not (
                    user_mapping
                    and user_mapping == admin_mapping
                    and all(
                        user_mapping[field] == value
                        for field, value in expected.items()
                    )
                ):
                    raise ValueError(
                        'Message endpoint is already associated with a different mapping'
                    )
                if source.get('fingerprint') is not None:
                    await db.execute('''
                        INSERT INTO message_edit_events
                            (mapping_id, update_id, fingerprint, edit_number, admin_chat_id)
                        VALUES (?, ?, ?, 0, ?) ON CONFLICT DO NOTHING
                    ''', (user_mapping['id'], source.get('source_update_id'),
                          source['fingerprint'], user_mapping['admin_chat_id']))
                saved_mappings.append(user_mapping)

            await db.commit()
            return saved_mappings
        except Exception:
            await db.rollback()
            raise


async def get_message_mapping_by_user_endpoint(chat_id: int, message_id: int):
    async with db_manager.get_connection() as db:
        return await _get_message_mapping_by_endpoint(
            db, 'user', chat_id, message_id
        )


async def get_message_mapping_by_admin_endpoint(chat_id: int, message_id: int):
    async with db_manager.get_connection() as db:
        mapping = await _get_message_mapping_by_endpoint(db, 'admin', chat_id, message_id)
        if mapping:
            return mapping
        async with db.execute('''
            SELECT m.*, e.edit_number, e.fingerprint IS NOT (
                SELECT fingerprint FROM message_edit_events
                WHERE mapping_id = e.mapping_id ORDER BY id DESC LIMIT 1
            ) AS snapshot_changed
            FROM message_edit_events e
            JOIN message_mappings m ON m.id = e.mapping_id AND m.admin_chat_id = e.admin_chat_id
            WHERE e.admin_chat_id = ? AND e.admin_message_id = ?
        ''', (chat_id, message_id)) as cursor:
            return _message_mapping_from_row(cursor, await cursor.fetchone())


async def observe_user_edit(mapping: dict, update_id: int, fingerprint: bytes) -> bool:
    """Claim the update before moderation. Compare only adjacent snapshots, not all history."""
    async with db_manager.get_connection() as db:
        await db.execute('BEGIN IMMEDIATE')
        async with db.execute('''
            SELECT fingerprint FROM message_edit_events
            WHERE mapping_id = ? ORDER BY id DESC LIMIT 1
        ''', (mapping['id'],)) as cursor:
            previous = await cursor.fetchone()
        cursor = await db.execute('''
            INSERT INTO message_edit_events (mapping_id, update_id, fingerprint, admin_chat_id)
            VALUES (?, ?, ?, ?) ON CONFLICT (mapping_id, update_id) DO NOTHING
        ''', (mapping['id'], update_id, fingerprint, mapping['admin_chat_id']))
        await db.commit()
        return cursor.rowcount == 1 and (not previous or previous[0] != fingerprint)


async def reserve_edit_number(mapping_id: int, update_id: int) -> int:
    async with db_manager.get_connection() as db:
        cursor = await db.execute('''
            UPDATE message_edit_events SET edit_number = (
                SELECT COALESCE(MAX(edit_number), 0) + 1 FROM message_edit_events WHERE mapping_id = ?
            ) WHERE mapping_id = ? AND update_id = ? AND edit_number IS NULL
        ''', (mapping_id, mapping_id, update_id))
        if cursor.rowcount != 1:
            raise ValueError('编辑事件不存在或已处理')
        async with db.execute('''
            SELECT edit_number FROM message_edit_events WHERE mapping_id = ? AND update_id = ?
        ''', (mapping_id, update_id)) as cursor:
            number, = await cursor.fetchone()
        await db.commit()
        return number


async def finish_user_edit(mapping_id: int, update_id: int, admin_message_id: int | None):
    """Release the number only when the send definitely failed or was rolled back."""
    async with db_manager.get_connection() as db:
        cursor = await db.execute('''
            UPDATE message_edit_events
            SET admin_message_id = ?, edit_number = CASE WHEN ? IS NULL THEN NULL ELSE edit_number END
            WHERE mapping_id = ? AND update_id = ? AND admin_message_id IS NULL AND edit_number > 0
        ''', (admin_message_id, admin_message_id, mapping_id, update_id))
        if cursor.rowcount != 1:
            raise ValueError('编辑事件不存在或状态已变更')
        await db.commit()


async def delete_message_mappings_for_user(user_id: int) -> int:
    async with db_manager.get_connection() as db:
        cursor = await db.execute(
            'DELETE FROM message_mappings WHERE user_id = ?',
            (user_id,)
        )
        await db.commit()
        return cursor.rowcount


async def reset_user_relay_state(user_id: int) -> int:
    async with db_manager.get_connection() as db:
        try:
            cursor = await db.execute(
                'DELETE FROM message_mappings WHERE user_id = ?',
                (user_id,)
            )
            await db.execute(
                'UPDATE users SET thread_id = NULL, is_verified = 0 WHERE user_id = ?',
                (user_id,)
            )
            await db.commit()
            return cursor.rowcount
        except Exception:
            await db.rollback()
            raise

async def save_filtered_message(user_id: int, message_id: int, content: str, reason: str, media_type: str = None, media_file_id: str = None):
    async with db_manager.get_connection() as db:
        await db.execute('''
            INSERT INTO filtered_messages
            (user_id, message_id, content, reason, media_type, media_file_id)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (user_id, message_id, content, reason, media_type, media_file_id))
        await db.commit()

async def get_filtered_messages(limit: int = 20, offset: int = 0):
    async with db_manager.get_connection() as db:
        async with db.execute('''
            SELECT fm.*, u.first_name, u.username
            FROM filtered_messages fm
            JOIN users u ON fm.user_id = u.user_id
            ORDER BY fm.filtered_at DESC
            LIMIT ? OFFSET ?
        ''', (limit, offset)) as cursor:
            rows = await cursor.fetchall()
            if not rows:
                return []
            cols = [description[0] for description in cursor.description]
            return [dict(zip(cols, row)) for row in rows]

async def get_filtered_messages_count() -> int:
    async with db_manager.get_connection() as db:
        async with db.execute('SELECT COUNT(*) FROM filtered_messages') as cursor:
            row = await cursor.fetchone()
            return row[0] if row else 0

async def delivery_restrictions(user_id: int) -> tuple[bool, bool, int]:
    """Read both restrictions in one query, including users without a profile."""
    async with db_manager.get_connection() as db:
        async with db.execute('''
            SELECT (SELECT COALESCE(permanent, 0) FROM blacklist WHERE user_id = ?),
                   (SELECT expires_at - CAST(strftime('%s', 'now') AS INTEGER)
                      FROM rate_limit_timeouts WHERE user_id = ?)
        ''', (user_id, user_id)) as cursor:
            permanent, remaining = await cursor.fetchone()
            return permanent is not None, bool(permanent), max(0, remaining or 0)


async def limit_user_temporarily(user_id: int, minutes: int):
    async with db_manager.get_connection() as db:
        await db.execute('''
            INSERT INTO rate_limit_timeouts (user_id, expires_at)
            VALUES (?, CAST(strftime('%s', 'now') AS INTEGER) + ?)
            ON CONFLICT(user_id) DO UPDATE SET expires_at = excluded.expires_at
        ''', (user_id, minutes * 60))
        await db.commit()


async def is_blacklisted(user_id: int):
    async with db_manager.get_connection() as db:
        async with db.execute(
            'SELECT permanent FROM blacklist WHERE user_id = ?',
            (user_id,)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                return True, bool(row[0])
            return False, False

async def add_to_blacklist(user_id: int, reason: str, blocked_by: int, permanent: bool = False):
    async with db_manager.get_connection() as db:
        await db.execute(
            'INSERT OR IGNORE INTO users (user_id, first_name) VALUES (?, ?)',
            (user_id, f"User_{user_id}")
        )
        await db.execute(
            'UPDATE users SET is_blacklisted = 1, blacklist_strikes = blacklist_strikes + 1 WHERE user_id = ?',
            (user_id,)
        )
        await db.execute('''
            INSERT OR REPLACE INTO blacklist (user_id, reason, blocked_by, permanent)
            VALUES (?, ?, ?, ?)
        ''', (user_id, reason, blocked_by, 1 if permanent else 0))
        await db.commit()

async def remove_from_blacklist(user_id: int):
    async with db_manager.get_connection() as db:
        await db.execute(
            'UPDATE users SET is_blacklisted = 0 WHERE user_id = ?',
            (user_id,)
        )
        await db.execute('DELETE FROM blacklist WHERE user_id = ?', (user_id,))
        await db.execute('DELETE FROM rate_limit_timeouts WHERE user_id = ?', (user_id,))
        await db.commit()

async def get_blacklist():
    async with db_manager.get_connection() as db:
        async with db.execute('''
            SELECT b.user_id, u.first_name, u.username, b.reason, b.blocked_at
            FROM blacklist b
            LEFT JOIN users u ON b.user_id = u.user_id
            ORDER BY b.blocked_at DESC
        ''') as cursor:
            rows = await cursor.fetchall()
            if not rows:
                return []
            cols = [description[0] for description in cursor.description]
            return [dict(zip(cols, row)) for row in rows]

async def get_blacklist_paginated(limit: int = 5, offset: int = 0):
    async with db_manager.get_connection() as db:
        async with db.execute('''
            SELECT b.user_id, u.first_name, u.username, b.reason, b.blocked_at
            FROM blacklist b
            LEFT JOIN users u ON b.user_id = u.user_id
            ORDER BY b.blocked_at DESC
            LIMIT ? OFFSET ?
        ''', (limit, offset)) as cursor:
            rows = await cursor.fetchall()
            if not rows:
                return []
            cols = [description[0] for description in cursor.description]
            return [dict(zip(cols, row)) for row in rows]

async def get_blacklist_count() -> int:
    async with db_manager.get_connection() as db:
        async with db.execute('SELECT COUNT(*) FROM blacklist') as cursor:
            row = await cursor.fetchone()
            return row[0] if row else 0

async def set_user_blacklist_strikes(user_id: int, strikes: int):
    async with db_manager.get_connection() as db:
        await db.execute(
            'INSERT OR IGNORE INTO users (user_id, first_name) VALUES (?, ?)',
            (user_id, f"User_{user_id}")
        )
        await db.execute(
            'UPDATE users SET blacklist_strikes = ? WHERE user_id = ?',
            (strikes, user_id)
        )
        await db.commit()

async def is_admin(user_id: int) -> bool:
    return user_id in config.ADMIN_IDS

async def get_total_users_count() -> int:
    async with db_manager.get_connection() as db:
        async with db.execute('SELECT COUNT(*) FROM users') as cursor:
            row = await cursor.fetchone()
            return row[0] if row else 0

async def get_blocked_users_count() -> int:
    async with db_manager.get_connection() as db:
        async with db.execute('SELECT COUNT(*) FROM blacklist') as cursor:
            row = await cursor.fetchone()
            return row[0] if row else 0

async def get_user_spam_count(user_id: int) -> int:
    async with db_manager.get_connection() as db:
        async with db.execute('SELECT COUNT(*) FROM filtered_messages WHERE user_id = ?', (user_id,)) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else 0

async def get_all_users_paginated(limit: int = 5, offset: int = 0):
    async with db_manager.get_connection() as db:
        async with db.execute('''
            SELECT 
                u.user_id,
                u.first_name,
                u.username,
                u.is_blacklisted,
                COALESCE(spam_count.count, 0) as spam_count
            FROM users u
            LEFT JOIN (
                SELECT user_id, COUNT(*) as count
                FROM filtered_messages
                GROUP BY user_id
            ) spam_count ON u.user_id = spam_count.user_id
            ORDER BY u.created_at DESC
            LIMIT ? OFFSET ?
        ''', (limit, offset)) as cursor:
            rows = await cursor.fetchall()
            if not rows:
                return []
            cols = [description[0] for description in cursor.description]
            return [dict(zip(cols, row)) for row in rows]

async def get_blacklist_user_details(user_id: int):
    async with db_manager.get_connection() as db:
        async with db.execute('''
            SELECT 
                b.user_id,
                u.first_name,
                u.username,
                u.last_name,
                u.language_code,
                u.is_blacklisted,
                u.blacklist_strikes,
                b.reason,
                b.blocked_by,
                b.blocked_at,
                b.permanent,
                COALESCE(spam_count.count, 0) as spam_count
            FROM blacklist b
            LEFT JOIN users u ON b.user_id = u.user_id
            LEFT JOIN (
                SELECT user_id, COUNT(*) as count
                FROM filtered_messages
                GROUP BY user_id
            ) spam_count ON b.user_id = spam_count.user_id
            WHERE b.user_id = ?
        ''', (user_id,)) as cursor:
            row = await cursor.fetchone()
            if row:
                cols = [description[0] for description in cursor.description]
                return dict(zip(cols, row))
            return None

async def add_knowledge_entry(title: str, content: str):
    async with db_manager.get_connection() as db:
        await db.execute('''
            INSERT INTO knowledge_base (title, content, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
        ''', (title, content))
        await db.commit()

async def get_all_knowledge_entries():
    async with db_manager.get_connection() as db:
        async with db.execute('''
            SELECT id, title, content, created_at, updated_at
            FROM knowledge_base
            ORDER BY updated_at DESC
        ''') as cursor:
            rows = await cursor.fetchall()
            if not rows:
                return []
            cols = [description[0] for description in cursor.description]
            return [dict(zip(cols, row)) for row in rows]

async def get_knowledge_entry(knowledge_id: int):
    async with db_manager.get_connection() as db:
        async with db.execute('''
            SELECT id, title, content, created_at, updated_at
            FROM knowledge_base
            WHERE id = ?
        ''', (knowledge_id,)) as cursor:
            row = await cursor.fetchone()
            if row:
                cols = [description[0] for description in cursor.description]
                return dict(zip(cols, row))
            return None

async def update_knowledge_entry(knowledge_id: int, title: str, content: str):
    async with db_manager.get_connection() as db:
        await db.execute('''
            UPDATE knowledge_base
            SET title = ?, content = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (title, content, knowledge_id))
        await db.commit()

async def delete_knowledge_entry(knowledge_id: int):
    async with db_manager.get_connection() as db:
        await db.execute('DELETE FROM knowledge_base WHERE id = ?', (knowledge_id,))
        await db.commit()

async def get_all_knowledge_content() -> str:
    entries = await get_all_knowledge_entries()
    if not entries:
        return ""
    
    knowledge_text = "知识库内容：\n\n"
    for entry in entries:
        knowledge_text += f"标题：{entry['title']}\n"
        knowledge_text += f"内容：{entry['content']}\n\n"
    
    return knowledge_text

async def get_autoreply_enabled() -> bool:
    async with db_manager.get_connection() as db:
        async with db.execute(
            'SELECT value FROM settings WHERE key = ?',
            ('autoreply_enabled',)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                return row[0] == '1'
            return False

async def set_autoreply_enabled(enabled: bool):
    async with db_manager.get_connection() as db:
        await db.execute(
            'UPDATE settings SET value = ?, updated_at = CURRENT_TIMESTAMP WHERE key = ?',
            ('1' if enabled else '0', 'autoreply_enabled')
        )
        await db.commit()

async def is_exempted(user_id: int) -> bool:
    async with db_manager.get_connection() as db:
        async with db.execute('''
            SELECT is_permanent, expires_at 
            FROM exemptions 
            WHERE user_id = ?
        ''', (user_id,)) as cursor:
            row = await cursor.fetchone()
            if not row:
                return False
            
            is_permanent = bool(row[0])
            expires_at = row[1]
            
            if is_permanent:
                return True
            
            if expires_at:
                try:
                    expires_datetime = datetime.fromisoformat(expires_at.replace('Z', '+00:00'))
                    if expires_datetime.tzinfo is None:
                        expires_datetime = expires_datetime.replace(tzinfo=timezone.utc)
                    now = datetime.now(timezone.utc)
                    return expires_datetime > now
                except Exception as e:
                    print(f"解析豁免过期时间失败: {e}")
                    return False
            
            return False

async def add_exemption(user_id: int, is_permanent: bool, exempted_by: int, reason: str = None, expires_at: str = None):
    async with db_manager.get_connection() as db:
        await db.execute(
            'INSERT OR IGNORE INTO users (user_id, first_name) VALUES (?, ?)',
            (user_id, f"User_{user_id}")
        )
        await db.execute('''
            INSERT OR REPLACE INTO exemptions 
            (user_id, is_permanent, expires_at, exempted_by, reason, created_at)
            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ''', (user_id, 1 if is_permanent else 0, expires_at, exempted_by, reason))
        await db.commit()

async def remove_exemption(user_id: int):
    async with db_manager.get_connection() as db:
        await db.execute('DELETE FROM exemptions WHERE user_id = ?', (user_id,))
        await db.commit()

async def get_exemption(user_id: int):
    async with db_manager.get_connection() as db:
        async with db.execute('''
            SELECT user_id, is_permanent, expires_at, exempted_by, reason, created_at
            FROM exemptions
            WHERE user_id = ?
        ''', (user_id,)) as cursor:
            row = await cursor.fetchone()
            if row:
                cols = [description[0] for description in cursor.description]
                return dict(zip(cols, row))
            return None

async def get_all_exemptions():
    async with db_manager.get_connection() as db:
        async with db.execute('''
            SELECT e.user_id, u.first_name, u.username, e.is_permanent, e.expires_at, 
                   e.exempted_by, e.reason, e.created_at
            FROM exemptions e
            LEFT JOIN users u ON e.user_id = u.user_id
            ORDER BY e.created_at DESC
        ''') as cursor:
            rows = await cursor.fetchall()
            if not rows:
                return []
            cols = [description[0] for description in cursor.description]
            return [dict(zip(cols, row)) for row in rows]

async def get_exemptions_paginated(limit: int = 5, offset: int = 0):
    async with db_manager.get_connection() as db:
        async with db.execute('''
            SELECT e.user_id, u.first_name, u.username, e.is_permanent, e.expires_at, 
                   e.exempted_by, e.reason, e.created_at
            FROM exemptions e
            LEFT JOIN users u ON e.user_id = u.user_id
            ORDER BY e.created_at DESC
            LIMIT ? OFFSET ?
        ''', (limit, offset)) as cursor:
            rows = await cursor.fetchall()
            if not rows:
                return []
            cols = [description[0] for description in cursor.description]
            return [dict(zip(cols, row)) for row in rows]

async def get_exemptions_count() -> int:
    async with db_manager.get_connection() as db:
        async with db.execute('SELECT COUNT(*) FROM exemptions') as cursor:
            row = await cursor.fetchone()
            return row[0] if row else 0
