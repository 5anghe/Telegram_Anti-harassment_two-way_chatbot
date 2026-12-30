import asyncio
import time
from collections import defaultdict, deque

from database.rate_limit_settings import rate_settings


class RateLimiter:
    def __init__(self):
        self.user_message_timestamps = defaultdict(deque)
        self.user_warnings: dict[int, int] = {}
        self.lock = asyncio.Lock()

    async def check_user_rate_limit(self, user_id: int) -> tuple[bool, int | None]:
        """Return whether this batch is rejected and the policy revision last warned about."""
        async with self.lock:
            now = time.monotonic()
            timestamps = self.user_message_timestamps[user_id]
            while timestamps and timestamps[0] <= now - 60.0:
                timestamps.popleft()
            if len(timestamps) >= rate_settings.current.per_minute:
                return True, self.user_warnings.get(user_id)
            timestamps.append(now)
            self.user_warnings.pop(user_id, None)
            return False, None

    async def mark_user_warned(self, user_id: int, revision: int):
        async with self.lock:
            self.user_warnings[user_id] = revision

    async def clear_user_warning(self, user_id: int):
        async with self.lock:
            self.user_warnings.pop(user_id, None)
            self.user_message_timestamps.pop(user_id, None)


rate_limiter = RateLimiter()
