import asyncio
import logging
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout, web
from telegram.error import TelegramError
from telegram.ext import Application

from config import config
from database.verification_settings import get_policy
from handlers.user_handler import finish_verification
from services.media_group_buffer import enqueue_serialized
from services.verification import (
    TURNSTILE_ACTION,
    VerificationSession,
    new_session,
    session_prompt,
    set_session,
    get_verification_session,
    telegram_user_id,
    valid_session_id,
    verification_configured,
    verification_hostname,
)


logger = logging.getLogger(__name__)
_SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
_ASSETS = Path(__file__).resolve().parent.parent / "web"
_RUNNER_KEY = "turnstile_web_runner"
_EXPIRED = "验证已失效。请回到聊天中重新发送消息，获取新的验证按钮。"
_RETRY = "验证服务暂时不可用，请稍后重试。"
_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self' https://telegram.org https://challenges.cloudflare.com; "
        "style-src 'unsafe-inline'; frame-src https://challenges.cloudflare.com; "
        "connect-src 'self' https://challenges.cloudflare.com; base-uri 'none'; form-action 'none'"
    ),
}


def _reply(status: int, message: str, *, retry: bool = False) -> web.Response:
    return web.json_response({"message": message, "retry": retry}, status=status, headers=_HEADERS)


async def _check_turnstile(client: ClientSession, token: str, session_id: str, hostname: str) -> bool:
    async with client.post(
        _SITEVERIFY_URL,
        json={"secret": config.TURNSTILE_SECRET_KEY, "response": token},
        allow_redirects=False,
    ) as response:
        response.raise_for_status()
        result = await response.json()
    if not isinstance(result, dict):
        raise ValueError("Cloudflare Siteverify returned an invalid response")
    if {"invalid-input-secret", "missing-input-secret", "internal-error"}.intersection(
        result.get("error-codes") or ()
    ):
        raise ValueError("Cloudflare Siteverify could not validate the token")
    return (
        result.get("success") is True
        and result.get("hostname") == hostname
        and result.get("action") == TURNSTILE_ACTION
        and result.get("cdata") == session_id
    )


async def _complete(context, user_id: int, session: VerificationSession) -> web.Response:
    success, message = await finish_verification(context, user_id, session)
    return _reply(200 if success else 409, message)


async def _fallback(context, user_id: int, session: VerificationSession) -> web.Response:
    # Only authoritative server-side outages trigger fallback, never a rejected token.
    policy = await get_policy()
    if get_verification_session(context.user_data) != session or not session.matches(policy, session.unblock):
        return _reply(409, _EXPIRED)
    alternate = await new_session(
        policy, unblock=session.unblock, start=policy.methods.index("turnstile") + 1,
        attempts=session.attempts,
    )
    if alternate is None:
        return _reply(503, _RETRY, retry=True)
    if get_verification_session(context.user_data) != session or (await get_policy()) != policy:
        return _reply(409, _EXPIRED)
    prompt, keyboard = session_prompt(alternate)
    await context.bot.send_message(chat_id=user_id, text=prompt, reply_markup=keyboard)
    set_session(context.user_data, alternate)
    return _reply(503, "网页验证暂不可用。请返回 Telegram 聊天，完成新发来的验证题。")


def create_turnstile_app(application: Application) -> web.Application:
    hostname = verification_hostname()
    public_url = urlsplit(config.TURNSTILE_WEBAPP_URL)
    origin = f"{public_url.scheme}://{public_url.netloc}"
    html = (_ASSETS / "verify.html").read_text(encoding="utf-8").replace(
        "__TURNSTILE_SITE_KEY__", escape(config.TURNSTILE_SITE_KEY, quote=True)
    )
    javascript = (_ASSETS / "verify.js").read_text(encoding="utf-8")
    client = web.AppKey("siteverify_client", ClientSession)
    in_flight: set[int] = set()

    async def siteverify_client(app):
        async with ClientSession(timeout=ClientTimeout(total=8)) as session:
            app[client] = session
            yield

    async def page(_request):
        return web.Response(text=html, content_type="text/html", headers=_HEADERS)

    async def script(_request):
        return web.Response(text=javascript, content_type="text/javascript", headers=_HEADERS)

    async def submit(request):
        if request.headers.get("Origin") not in (None, origin):
            return _reply(403, "请从 Telegram 中打开验证页面。")
        if request.content_type != "application/json":
            return _reply(415, "验证请求格式无效。")
        try:
            data = await request.json()
            init_data = data["initData"]
            session_id = data["session"]
            token = data["token"]
        except (KeyError, ValueError, TypeError):
            return _reply(400, "验证请求格式无效。")
        if not (
            isinstance(init_data, str) and isinstance(session_id, str) and valid_session_id(session_id)
            and isinstance(token, str) and 0 < len(token) <= 2048
        ):
            return _reply(400, "验证请求格式无效。")
        user_id = telegram_user_id(init_data, application.bot.token)
        if user_id is None:
            return _reply(401, "Telegram 会话无效或已过期。请从聊天中重新打开验证页面。")

        user_data = application.user_data.get(user_id)
        session = get_verification_session(user_data) if user_data is not None else None
        if session is None or session.method != "turnstile" or session.id != session_id:
            return _reply(409, _EXPIRED)
        if not application.running or user_id in in_flight:
            return _reply(503, _RETRY, retry=True)

        in_flight.add(user_id)
        try:
            try:
                accepted = await _check_turnstile(request.app[client], token, session_id, hostname)
            except (ClientError, TimeoutError, ValueError):
                logger.warning("Turnstile 校验服务暂不可用，检查备用验证方式")
                callback = _fallback
            else:
                if not accepted:
                    return _reply(422, "验证未通过，请重试。", retry=True)
                callback = _complete
            if not application.running:
                return _reply(503, _RETRY, retry=True)
            context = application.context_types.context(application, chat_id=user_id, user_id=user_id)
            future = enqueue_serialized(context, user_id, lambda: callback(context, user_id, session), wait=True)
            return await asyncio.shield(future)
        except (RuntimeError, TelegramError):
            logger.warning("用户 %s 的验证处理暂时失败", user_id)
            return _reply(503, _RETRY, retry=True)
        finally:
            in_flight.discard(user_id)

    app = web.Application(client_max_size=16 * 1024)
    app.cleanup_ctx.append(siteverify_client)
    app.router.add_get("/verify", page)
    app.router.add_get("/verify/app.js", script)
    app.router.add_post("/verify", submit)
    return app


async def start_turnstile_web(application: Application) -> None:
    # Keep the web endpoint ready for live switches from the admin panel.
    if not verification_configured():
        logger.warning("Turnstile 配置不完整。请设置验证页 HTTPS 地址、站点密钥和服务端密钥。")
        return

    runner = web.AppRunner(create_turnstile_app(application), access_log=None)
    try:
        await runner.setup()
        await web.TCPSite(runner, config.TURNSTILE_BIND_HOST, config.TURNSTILE_BIND_PORT).start()
    except BaseException:
        await runner.cleanup()
        raise
    application.bot_data[_RUNNER_KEY] = runner
    logger.info("Turnstile 验证服务已启动")


async def stop_turnstile_web(application: Application) -> None:
    runner = application.bot_data.pop(_RUNNER_KEY, None)
    if runner is not None:
        await runner.cleanup()
