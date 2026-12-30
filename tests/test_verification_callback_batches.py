import asyncio
import time
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from telegram.ext import Application

from database import models as db
from database.verification_settings import change_policy, get_policy
from handlers import user_handler
from services import turnstile_web, verification
from services.media_group_buffer import enqueue_serialized
from test_verification_challenges import signed_init_data


@pytest_asyncio.fixture
async def turnstile(monkeypatch, tmp_path):
    monkeypatch.setattr(verification.config, "TURNSTILE_WEBAPP_URL", "https://bot.example.com/verify")
    monkeypatch.setattr(verification.config, "TURNSTILE_SITE_KEY", "site-key")
    monkeypatch.setattr(verification.config, "TURNSTILE_SECRET_KEY", "secret-key")
    monkeypatch.setattr(db.db_manager, "db_path", str(tmp_path / "bot.db"))
    await db.db_manager.initialize()
    await db.add_user(42, "sender", "Sender")

    app = Application.builder().token("123:test-token").build()
    monkeypatch.setattr(app, "_running", True)
    context = app.context_types.context(app, chat_id=42, user_id=42)
    await verification.verification_prompt(context.user_data, await get_policy())
    session = verification.get_verification_session(context.user_data)
    payload = {
        "initData": signed_init_data(app.bot.token, 42, int(time.time())),
        "session": session.id,
        "token": "turnstile-token",
    }
    siteverify = AsyncMock(return_value={
        "success": True,
        "hostname": "bot.example.com",
        "action": verification.TURNSTILE_ACTION,
        "cdata": session.id,
    })

    async def check(request):
        return web.json_response(await siteverify(await request.json()))

    mock_cloudflare = web.Application()
    mock_cloudflare.router.add_post("/siteverify", check)
    async with TestServer(mock_cloudflare) as cloudflare:
        monkeypatch.setattr(turnstile_web, "_SITEVERIFY_URL", str(cloudflare.make_url("/siteverify")))
        async with TestClient(TestServer(turnstile_web.create_turnstile_app(app))) as client:
            yield client, context, payload, siteverify


@pytest.mark.asyncio
async def test_turnstile_forwards_all_pending_batches_in_order(turnstile, monkeypatch):
    client, context, payload, siteverify = turnstile
    batches = [[object()], [object(), object()], [object()]]
    context.user_data["pending_updates"] = batches
    forward = AsyncMock(return_value=True)
    monkeypatch.setattr(user_handler, "_forward_verified_messages", forward)

    response = await client.post("/verify", json=payload)

    assert response.status == 200
    siteverify.assert_awaited_once_with({"secret": "secret-key", "response": payload["token"]})
    assert [args.args[0] for args in forward.await_args_list] == batches
    for args in forward.await_args_list:
        _, forwarded_context, user_id = args.args
        assert forwarded_context.user_data is context.user_data
        assert user_id == 42
    assert (await db.get_user(42))["is_verified"]
    assert "pending_updates" not in context.user_data
    assert (await client.post("/verify", json=payload)).status == 409
    assert siteverify.await_count == 1


@pytest.mark.asyncio
async def test_forwarding_failure_keeps_requeued_batch_and_unprocessed_tail(turnstile, monkeypatch):
    client, context, payload, _ = turnstile
    current, second, third, requeued = ([object()] for _ in range(4))
    context.user_data["pending_updates"] = [current, second, third]

    async def fail_after_requeue(batch, forwarded_context, user_id):
        assert batch == current
        assert user_id == 42
        forwarded_context.user_data["pending_updates"] = [requeued]
        return False

    monkeypatch.setattr(user_handler, "_forward_verified_messages", fail_after_requeue)

    assert (await client.post("/verify", json=payload)).status == 200
    assert (await db.get_user(42))["is_verified"]
    assert context.user_data["pending_updates"] == [requeued, second, third]


@pytest.mark.asyncio
async def test_completion_waits_for_existing_work_for_the_same_user(turnstile):
    client, context, payload, siteverify = turnstile
    started = asyncio.Event()
    release = asyncio.Event()
    checked = asyncio.Event()
    result = siteverify.return_value

    async def hold_queue():
        started.set()
        await release.wait()

    async def check(_payload):
        checked.set()
        return result

    siteverify.side_effect = check
    earlier = enqueue_serialized(context, 42, hold_queue, wait=True)
    await started.wait()
    request = asyncio.create_task(client.post("/verify", json=payload))
    try:
        await asyncio.wait_for(checked.wait(), timeout=1)
        assert not (await db.get_user(42))["is_verified"]
        assert not request.done()
    finally:
        release.set()
        await earlier
        response = await request
    assert response.status == 200
    assert (await db.get_user(42))["is_verified"]


@pytest.mark.asyncio
async def test_turnstile_rejects_invalid_session_and_result(turnstile):
    client, _, payload, siteverify = turnstile
    assert (await client.post("/verify", json={**payload, "initData": "bad"})).status == 401
    assert (await client.post("/verify", json={**payload, "session": "x" * 32})).status == 409
    siteverify.assert_not_awaited()

    valid_result = siteverify.return_value
    for field, bad in {"success": False, "hostname": "wrong.example.com", "action": "wrong", "cdata": "wrong"}.items():
        siteverify.return_value = {**valid_result, field: bad}
        response = await client.post("/verify", json=payload)
        assert response.status == 422
        assert (await response.json())["retry"] is True
    assert not (await db.get_user(42))["is_verified"]
    assert await db.is_blacklisted(42) == (False, False)


@pytest.mark.asyncio
@pytest.mark.parametrize("permanent", [False, True])
async def test_turnstile_unblocks_only_temporary_bans(turnstile, permanent):
    client, context, payload, siteverify = turnstile
    await db.add_to_blacklist(42, "test", 1, permanent=permanent)
    await verification.verification_prompt(context.user_data, await get_policy(), unblock=True)
    session = verification.get_verification_session(context.user_data)
    payload["session"] = session.id
    siteverify.return_value["cdata"] = session.id

    response = await client.post("/verify", json=payload)
    assert response.status == (409 if permanent else 200)
    assert await db.is_blacklisted(42) == (permanent, permanent)
    assert bool((await db.get_user(42))["is_verified"]) is not permanent


@pytest.mark.asyncio
@pytest.mark.parametrize('error,expected', [('invalid-input-response', 422), ('internal-error', 503)])
async def test_turnstile_fallback_only_for_service_outage(turnstile, monkeypatch, error, expected):
    client, context, payload, siteverify = turnstile
    send = AsyncMock()
    monkeypatch.setattr(type(context.bot), 'send_message', send)
    policy = await change_policy(0, 'toggle', 'local')
    await verification.verification_prompt(context.user_data, policy)
    session = verification.get_verification_session(context.user_data)
    payload['session'] = session.id
    siteverify.return_value = {'success': False, 'error-codes': [error]}
    response = await client.post('/verify', json=payload)
    assert response.status == expected
    assert not (await db.get_user(42))['is_verified']
    current = verification.get_verification_session(context.user_data)
    if expected == 422:
        assert current == session
        send.assert_not_awaited()
        assert (await response.json())['retry']
    else:
        assert current.method == 'local' and current.id != session.id
        send.assert_awaited_once()
        assert send.await_args.kwargs['chat_id'] == 42
        assert not (await response.json())['retry']
        assert (await client.post('/verify', json=payload)).status == 409
        assert siteverify.await_count == 1
