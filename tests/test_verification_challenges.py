import hmac
import json
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from services import verification
from database.verification_settings import VerificationPolicy

POLICY = VerificationPolicy(True, True)


def signed_init_data(bot_token, user_id, auth_date):
    fields = {"auth_date": str(auth_date), "user": json.dumps({"id": user_id})}
    payload = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.digest(b"WebAppData", bot_token.encode(), "sha256")
    signature = hmac.digest(secret, payload.encode(), "sha256").hex()
    return urlencode({**fields, "hash": signature})


def test_telegram_init_data_checks_signature_and_freshness():
    token = "123:test-token"
    now = int(time.time())
    valid = signed_init_data(token, 42, now)

    assert verification.telegram_user_id(valid, token) == 42
    assert verification.telegram_user_id(valid.replace("42%7D", "43%7D"), token) is None
    assert verification.telegram_user_id(valid + "&auth_date=1", token) is None
    assert verification.telegram_user_id(signed_init_data(token, 42, now - 301), token) is None
    assert verification.telegram_user_id(signed_init_data(token, 42, now + 31), token) is None


@pytest.mark.asyncio
async def test_verification_button_reuses_session_until_it_expires(monkeypatch):
    monkeypatch.setattr(verification.config, "TURNSTILE_WEBAPP_URL", "https://bot.example.com/verify")
    monkeypatch.setattr(verification.config, "TURNSTILE_SITE_KEY", "site-key")
    monkeypatch.setattr(verification.config, "TURNSTILE_SECRET_KEY", "secret-key")
    monkeypatch.setattr(verification.config, "VERIFICATION_TIMEOUT", 300)
    user_data = {}
    _, keyboard = await verification.verification_prompt(user_data, POLICY)
    link = urlsplit(keyboard.inline_keyboard[0][0].web_app.url)
    session = verification.get_verification_session(user_data)

    assert link.hostname == "bot.example.com"
    assert parse_qs(link.query) == {"session": [session.id]}
    await verification.verification_prompt(user_data, POLICY)
    assert verification.get_verification_session(user_data) == session

    monkeypatch.setattr(verification, "time", SimpleNamespace(monotonic=lambda: session.expires_at + 1))
    assert verification.get_verification_session(user_data) is None
    await verification.verification_prompt(user_data, POLICY)
    assert verification.get_verification_session(user_data).id != session.id


@pytest.mark.parametrize("url", ["http://bot.example.com/verify", "https://bot.example.com/other"])
@pytest.mark.asyncio
async def test_verification_button_requires_https_verify_url(monkeypatch, url):
    monkeypatch.setattr(verification.config, "TURNSTILE_WEBAPP_URL", url)
    monkeypatch.setattr(verification.config, "TURNSTILE_SITE_KEY", "site-key")
    monkeypatch.setattr(verification.config, "TURNSTILE_SECRET_KEY", "secret-key")
    assert (await verification.verification_prompt({}, POLICY))[1] is None
