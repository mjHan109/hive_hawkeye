"""Teams 메시지 → NAT 프록시 봇."""

from __future__ import annotations

import logging

from botbuilder.core import ActivityHandler
from botbuilder.core import MessageFactory
from botbuilder.core import TurnContext

from teams_nat_adapter.nat_client import chat_completion

logger = logging.getLogger(__name__)


class NatProxyBot(ActivityHandler):
    async def on_message_activity(self, turn_context: TurnContext) -> None:
        text = (turn_context.activity.text or "").strip()
        if not text:
            await turn_context.send_activity(MessageFactory.text("질문을 입력해 주세요."))
            return
        try:
            reply = await chat_completion(text)
        except Exception:
            logger.exception("NAT 호출 실패")
            await turn_context.send_activity(
                MessageFactory.text("알람 에이전트 호출에 실패했습니다. NAT 서버 로그를 확인하세요.")
            )
            return
        await turn_context.send_activity(MessageFactory.text(reply))

    async def on_members_added_activity(self, members_added, turn_context: TurnContext) -> None:
        for member in members_added:
            if member.id == turn_context.activity.recipient.id:
                await turn_context.send_activity(
                    MessageFactory.text(
                        "NMS 알람 봇입니다. 예: 「최근 6시간 긴급 알람 보여줘」"
                    )
                )
