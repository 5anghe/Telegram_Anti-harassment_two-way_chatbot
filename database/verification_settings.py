"""One versioned policy for both first contact and temporary unblocking."""

import json
from dataclasses import asdict, dataclass, field, replace

from config import config
from database.db_manager import db_manager

METHOD_NAMES = {"turnstile": "Turnstile", "ai": "AI 出题", "local": "本地题库"}


@dataclass(frozen=True)
class VerificationPolicy:
    first: bool
    unblock: bool
    order: tuple[str, ...] = tuple(METHOD_NAMES)
    enabled: tuple[str, ...] = ("turnstile",)
    revision: int = 0
    timeout: int = field(default_factory=lambda: config.VERIFICATION_TIMEOUT)
    attempts: int = field(default_factory=lambda: config.MAX_VERIFICATION_ATTEMPTS)

    @property
    def methods(self) -> tuple[str, ...]:
        return tuple(method for method in self.order if method in self.enabled)

    def allows(self, unblock: bool) -> bool:
        return self.unblock if unblock else self.first

    def change(self, action: str, target: str):
        if action in ("timeout", "attempts"):
            if not target.isascii() or not target.isdecimal() or len(target) > 4:
                raise ValueError("请输入整数。")
            value = int(target)
            if action == "timeout" and not 30 <= value <= 3600:
                raise ValueError("验证有效期可设置为 30 至 3600 秒。")
            if action == "attempts" and not 1 <= value <= 20:
                raise ValueError("答错上限可设置为 1 至 20 次。")
            if value == getattr(self, action):
                return self
            updated = replace(self, **{action: value})
        elif action == "toggle" and target in ("first", "unblock"):
            updated = replace(self, **{target: not getattr(self, target)})
        elif action == "toggle" and target in METHOD_NAMES:
            enabled = set(self.enabled) ^ {target}
            updated = replace(self, enabled=tuple(m for m in METHOD_NAMES if m in enabled))
        elif action in ("up", "down") and target in METHOD_NAMES:
            order = list(self.order)
            index = order.index(target)
            dest = index + (-1 if action == "up" else 1)
            if not 0 <= dest < len(order):
                raise ValueError("已经在最上方或最下方。")
            order[index], order[dest] = order[dest], order[index]
            updated = replace(self, order=tuple(order))
        else:
            raise ValueError("操作无效，请重新打开面板。")
        if (updated.first or updated.unblock) and not updated.methods:
            raise ValueError("请先启用另一种验证方式，或关闭首次验证和自助解封。")
        return replace(updated, revision=self.revision + 1)


async def read_policy(conn) -> VerificationPolicy:
    async with conn.execute("SELECT value FROM settings WHERE key='verification_policy'") as cursor:
        row = await cursor.fetchone()
    if not row:
        return VerificationPolicy(config.VERIFICATION_ENABLED, config.AUTO_UNBLOCK_ENABLED)
    data = json.loads(row[0])
    data["order"] = tuple(data["order"])
    data["enabled"] = tuple(data["enabled"])
    return VerificationPolicy(**data)


async def get_policy() -> VerificationPolicy:
    async with db_manager.get_connection() as conn:
        return await read_policy(conn)


async def change_policy(revision: int, action: str, target: str) -> VerificationPolicy:
    async with db_manager.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        current = await read_policy(conn)
        if current.revision != revision:
            raise ValueError("设置已更新，已刷新面板，请重新操作。")
        updated = current.change(action, target)
        await conn.execute(
            """INSERT INTO settings (key, value, description) VALUES ('verification_policy', ?, '人机验证设置')
               ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=CURRENT_TIMESTAMP""",
            (json.dumps(asdict(updated)),),
        )
        await conn.commit()
        return updated
