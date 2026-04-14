"""aiohttp 앱: Bot Framework ``POST /api/messages``."""

from __future__ import annotations

import json
import logging

from aiohttp import web
from botbuilder.core import BotFrameworkAdapter
from botbuilder.core import BotFrameworkAdapterSettings
from botbuilder.core.bot import Bot

from teams_nat_adapter.bot import NatProxyBot
from teams_nat_adapter.config import microsoft_app_id
from teams_nat_adapter.config import microsoft_app_password
from teams_nat_adapter.config import microsoft_app_tenant_id

logger = logging.getLogger(__name__)


def create_app() -> web.Application:
    app_id = microsoft_app_id()
    app_pwd = microsoft_app_password()
    tenant = microsoft_app_tenant_id()
    # 단일 테넌트 봇: 토큰 발급 시 홈 테넌트 지정 (미설정 시 AADSTS700016 등)
    settings = BotFrameworkAdapterSettings(
        app_id,
        app_pwd,
        channel_auth_tenant=tenant or None,
    )
    adapter = BotFrameworkAdapter(settings)
    bot: Bot = NatProxyBot()

    async def messages(req: web.Request) -> web.Response:
        if req.method != "POST":
            return web.Response(status=405)
        auth_header = req.headers.get("Authorization", "")
        try:
            invoke_response = await adapter.process_activity(req, auth_header, bot.on_turn)
        except Exception:
            logger.exception("process_activity 실패")
            return web.Response(status=500, text="Bot 처리 실패")
        if invoke_response is None:
            return web.Response(status=200)
        body = invoke_response.body
        if body is None:
            return web.Response(status=invoke_response.status)
        if isinstance(body, (bytes, bytearray)):
            body_bytes = bytes(body)
        elif isinstance(body, str):
            body_bytes = body.encode("utf-8")
        else:
            body_bytes = json.dumps(body).encode("utf-8")
        return web.Response(status=invoke_response.status, body=body_bytes, content_type="application/json")

    async def health(_: web.Request) -> web.Response:
        return web.Response(text="teams-nat-adapter ok\n")

    aiohttp_app = web.Application()
    aiohttp_app.router.add_post("/api/messages", messages)
    aiohttp_app.router.add_get("/", health)
    return aiohttp_app


def run_server() -> None:
    from teams_nat_adapter.config import adapter_host
    from teams_nat_adapter.config import adapter_port

    logging.basicConfig(level=logging.INFO)
    web.run_app(create_app(), host=adapter_host(), port=adapter_port())
