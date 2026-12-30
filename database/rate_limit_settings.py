"""Immediate, administrator-controlled limits and penalties for repeated violations."""

from dataclasses import dataclass

from config import config
from database.live_settings import LiveSetting

TEMPORARY_MINUTES = {"temp5": 5, "temp15": 15, "temp60": 60}
PENALTIES = {
    "warn": "仅警告",
    **{key: f"临时限制 {minutes} 分钟" for key, minutes in TEMPORARY_MINUTES.items()},
    "permanent": "永久封禁",
}


@dataclass(frozen=True)
class RateLimitPolicy:
    penalty: str = "permanent"
    revision: int = 0
    limit: int | None = None

    @property
    def per_minute(self) -> int:
        return config.MAX_MESSAGES_PER_MINUTE if self.limit is None else self.limit


rate_settings = LiveSetting('rate_limit_policy', '限流处罚设置', RateLimitPolicy)


async def get_rate_limit_policy() -> RateLimitPolicy:
    return rate_settings.current


async def set_penalty(revision: int, penalty: str) -> RateLimitPolicy:
    if penalty not in PENALTIES:
        raise ValueError('无效的限流设置。')
    return await rate_settings.change(revision, penalty=penalty)


async def set_message_limit(revision: int, limit: int) -> RateLimitPolicy:
    if not 1 <= limit <= 600:
        raise ValueError('每分钟可设置 1 至 600 条消息。')
    return await rate_settings.change(revision, limit=limit)
