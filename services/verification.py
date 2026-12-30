import asyncio
import logging
import hashlib
import hmac
import json
import re
import secrets
import time
from dataclasses import dataclass, replace
from urllib.parse import parse_qsl, urlencode, urlsplit

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from config import config
from database.verification_settings import VerificationPolicy
from services.verification_questions import Question, ai_question, local_question

logger = logging.getLogger(__name__)


TURNSTILE_ACTION = "telegram_verify"
_SESSION_KEY = "verification_session"
_INIT_DATA_MAX_AGE = 300
_SESSION_ID = re.compile(r"[A-Za-z0-9_-]{32}")


@dataclass(frozen=True)
class VerificationSession:
    id: str
    expires_at: float
    unblock: bool
    revision: int
    method: str
    max_attempts: int
    question: Question | None = None
    attempts: int = 0

    def matches(self, policy: VerificationPolicy, unblock: bool) -> bool:
        return (
            self.unblock == unblock and policy.allows(unblock)
            and self.revision == policy.revision and self.method in policy.methods
        )


def verification_hostname() -> str:
    try:
        url = urlsplit(config.TURNSTILE_WEBAPP_URL)
        if (
            url.scheme == "https" and url.hostname and url.path == "/verify"
            and not (url.username or url.password or url.query or url.fragment)
        ):
            # Reading port also rejects malformed host:port combinations.
            url.port
            return url.hostname
    except ValueError:
        pass
    raise ValueError("TURNSTILE_WEBAPP_URL 必须是以 /verify 结尾的 HTTPS 地址。")


def verification_configured() -> bool:
    if not (config.TURNSTILE_WEBAPP_URL and config.TURNSTILE_SITE_KEY and config.TURNSTILE_SECRET_KEY):
        return False
    try:
        verification_hostname()
    except ValueError:
        return False
    return True


def get_verification_session(user_data: dict) -> VerificationSession | None:
    session = user_data.get(_SESSION_KEY)
    if session and session.expires_at > time.monotonic():
        return session
    user_data.pop(_SESSION_KEY, None)
    return None


def clear_verification_session(user_data: dict) -> None:
    user_data.pop(_SESSION_KEY, None)


async def new_session(policy: VerificationPolicy, *, unblock: bool, start: int = 0, attempts: int = 0):
    if not policy.allows(unblock):
        return None
    for method in policy.methods[start:]:
        question = None
        if method == "turnstile":
            if not verification_configured():
                continue
        elif method == "ai":
            try:
                question = await asyncio.wait_for(ai_question(), timeout=8)
            except Exception as error:
                # Provider errors can contain credentials. Only log the failure class.
                logger.warning("AI 出题不可用 (%s)，尝试下一种验证方式", type(error).__name__)
                continue
        elif method == "local":
            question = local_question()
        else:
            continue
        return VerificationSession(
            id=secrets.token_urlsafe(24),
            expires_at=time.monotonic() + policy.timeout,
            unblock=unblock, revision=policy.revision, method=method,
            question=question, attempts=attempts, max_attempts=policy.attempts,
        )
    return None


def session_prompt(session: VerificationSession):
    if session.attempts >= session.max_attempts:
        return "答错次数已达上限，请稍后再发送消息获取新题。", None
    if session.unblock:
        text = "您的账号受到临时限制，请完成验证以解除限制。"
    else:
        text = "请完成人机验证。通过后，机器人会继续处理您发来的消息。"
    if session.method == "turnstile":
        url = f"{config.TURNSTILE_WEBAPP_URL}?{urlencode({'session': session.id})}"
        button = InlineKeyboardButton("打开验证", web_app=WebAppInfo(url=url))
        return text, InlineKeyboardMarkup([[button]])

    buttons = [
        InlineKeyboardButton(option, callback_data=f"quiz:{session.id}:{i}")
        for i, option in enumerate(session.question.options)
    ]
    return f"{text}\n\n{session.question.text}", InlineKeyboardMarkup([buttons[:2], buttons[2:]])


def set_session(user_data: dict, session: VerificationSession):
    user_data[_SESSION_KEY] = session
    return session_prompt(session)


async def verification_prompt(user_data: dict, policy: VerificationPolicy, *, unblock: bool = False):
    session = get_verification_session(user_data)
    if session and session.matches(policy, unblock):
        return session_prompt(session)
    clear_verification_session(user_data)
    session = await new_session(policy, unblock=unblock)
    if session is None:
        return "验证服务暂不可用，请稍后重试或联系管理员。", None
    return set_session(user_data, session)


async def wrong_answer(user_data: dict, policy: VerificationPolicy, session: VerificationSession):
    attempts = session.attempts + 1
    if attempts >= session.max_attempts:
        locked = replace(session, attempts=attempts, expires_at=time.monotonic() + policy.timeout)
        return set_session(user_data, locked)
    next_session = await new_session(
        policy, unblock=session.unblock, start=policy.methods.index(session.method), attempts=attempts,
    )
    if next_session is None:
        # A temporary provider outage must not reset attempts or discard the current question.
        next_session = replace(session, id=secrets.token_urlsafe(24), attempts=attempts)
    text, keyboard = set_session(user_data, next_session)
    return f"答案错误，还可尝试 {session.max_attempts - attempts} 次。\n\n{text}", keyboard


def valid_session_id(value: str) -> bool:
    return bool(_SESSION_ID.fullmatch(value))


def telegram_user_id(init_data: str, bot_token: str) -> int | None:
    """Authenticate Telegram Mini App initData before trusting its user field."""
    try:
        pairs = parse_qsl(
            init_data, keep_blank_values=True, strict_parsing=True,
            errors="strict", max_num_fields=32,
        )
        fields = dict(pairs)
        if len(fields) != len(pairs):
            return None
        signature = fields.pop("hash")
        if not re.fullmatch(r"[a-f0-9]{64}", signature):
            return None
        data_check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
        secret = hmac.digest(b"WebAppData", bot_token.encode(), hashlib.sha256)
        expected = hmac.digest(secret, data_check.encode(), hashlib.sha256).hex()
        if not hmac.compare_digest(expected, signature):
            return None

        age = int(time.time()) - int(fields["auth_date"])
        if not -30 <= age <= _INIT_DATA_MAX_AGE:
            return None
        user_id = json.loads(fields["user"])["id"]
        if type(user_id) is int and 0 < user_id < 2**52:
            return user_id
    except (KeyError, ValueError, TypeError):
        pass
    return None
