"""NAT ``nat serve`` OpenAI 호환 채팅 API 호출."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from teams_nat_adapter.config import nat_base_url
from teams_nat_adapter.config import nat_chat_path
from teams_nat_adapter.config import nat_chat_temperature

logger = logging.getLogger(__name__)


async def chat_completion(user_text: str, *, timeout_s: float = 180.0) -> str:
    """``POST /v1/chat/completions`` — 응답 ``choices[0].message.content`` 추출."""
    base = nat_base_url()
    path = nat_chat_path()
    url = f"{base}{path}"
    payload: dict[str, Any] = {
        "messages": [{"role": "user", "content": user_text}],
        "stream": False,
        # API 기본 temperature=1.0 이면 ReAct/툴 경로에서 출력이 불안정해질 수 있음
        "temperature": nat_chat_temperature(),
    }
    async with httpx.AsyncClient(timeout=timeout_s) as client:
        r = await client.post(url, json=payload)
        r.raise_for_status()
        data = r.json()
    try:
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as e:
        logger.warning("Unexpected NAT response shape: %s", data)
        raise RuntimeError(f"NAT 응답 형식을 해석할 수 없습니다: {e}") from e
