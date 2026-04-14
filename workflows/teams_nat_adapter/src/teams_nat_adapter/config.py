from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

# 패키지 옆 .env (workflows/teams_nat_adapter/.env)
_ENV_DIR = Path(__file__).resolve().parents[2]
load_dotenv(_ENV_DIR / ".env", override=False)


def nat_base_url() -> str:
    return os.environ.get("NAT_BASE_URL", "http://127.0.0.1:8080").rstrip("/")


def nat_chat_path() -> str:
    return os.environ.get("NAT_CHAT_PATH", "/v1/chat/completions")


def microsoft_app_id() -> str:
    return os.environ.get("MicrosoftAppId", os.environ.get("MICROSOFT_APP_ID", "")).strip()


def microsoft_app_password() -> str:
    return os.environ.get("MicrosoftAppPassword", os.environ.get("MICROSOFT_APP_PASSWORD", "")).strip()


def microsoft_app_tenant_id() -> str:
    """단일 테넌트 봇 필수. Azure Bot 구성의 App Tenant ID(디렉터리 ID)."""
    return os.environ.get("MicrosoftAppTenantId", os.environ.get("MICROSOFT_APP_TENANT_ID", "")).strip()


def nat_chat_temperature() -> float:
    return float(os.environ.get("NAT_CHAT_TEMPERATURE", "0"))


def adapter_host() -> str:
    return os.environ.get("ADAPTER_HOST", "0.0.0.0")


def adapter_port() -> int:
    return int(os.environ.get("ADAPTER_PORT", "3978"))
