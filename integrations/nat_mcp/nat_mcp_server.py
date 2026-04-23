#!/usr/bin/env python3
"""
NAT MCP Bridge — exposes NAT as an MCP tool for Hive.

Hive agent ──MCP stdio──▶ this server ──HTTP POST──▶ NAT serve (:8080)

Usage:
    # STDIO mode (for Hive mcp_servers.json)
    python nat_mcp_server.py --stdio

    # HTTP mode (standalone testing)
    python nat_mcp_server.py --port 4002

Environment:
    NAT_BASE_URL  — NAT serve base URL (default: http://127.0.0.1:8080)
"""

import argparse
import json
import logging
import os
import sys

logger = logging.getLogger(__name__)


def setup_logger():
    stream = sys.stderr if "--stdio" in sys.argv else sys.stdout
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("[NAT-MCP] %(message)s"))
    handler.setLevel(logging.INFO)
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)


setup_logger()

# Suppress FastMCP banner in STDIO mode
if "--stdio" in sys.argv:
    import rich.console

    _orig = rich.console.Console.__init__

    def _patched(self, *args, **kwargs):
        kwargs["file"] = sys.stderr
        _orig(self, *args, **kwargs)

    rich.console.Console.__init__ = _patched

import httpx  # noqa: E402
from fastmcp import FastMCP  # noqa: E402

NAT_BASE_URL = os.getenv("NAT_BASE_URL", "http://127.0.0.1:8080")
NAT_TIMEOUT = float(os.getenv("NAT_TIMEOUT", "120"))
NAT_TEMPERATURE = float(os.getenv("NAT_TEMPERATURE", "0"))

mcp = FastMCP("nat-bridge")


@mcp.tool()
def nat_chat(message: str, session_id: str = "") -> str:
    """Send a message to the NMS alarm query agent (NAT) and return its response.

    Args:
        message: User or Hive-generated query for NAT (e.g. "최근 24시간 긴급 알람 요약해줘")
        session_id: Optional conversation tracking ID (reserved for multi-turn)

    Returns:
        JSON string with content, usage, and nat_model fields.
    """
    url = f"{NAT_BASE_URL}/v1/chat/completions"
    payload = {
        "messages": [{"role": "user", "content": message}],
        "max_tokens": 4096,
        "temperature": NAT_TEMPERATURE,
    }

    try:
        with httpx.Client(timeout=NAT_TIMEOUT) as client:
            resp = client.post(url, json=payload)
            resp.raise_for_status()
    except httpx.HTTPStatusError as e:
        raise RuntimeError(
            f"NAT returned HTTP {e.response.status_code}: {e.response.text[:500]}"
        ) from e
    except httpx.ConnectError as e:
        raise RuntimeError(
            f"Cannot connect to NAT at {NAT_BASE_URL} — is nat serve running?"
        ) from e
    except httpx.TimeoutException as e:
        raise RuntimeError(
            f"NAT request timed out after {NAT_TIMEOUT}s"
        ) from e

    data = resp.json()
    choice = data.get("choices", [{}])[0]
    content = choice.get("message", {}).get("content", "")
    usage = data.get("usage", {})
    model = data.get("model", "unknown")

    return json.dumps(
        {"content": content, "usage": usage, "nat_model": model},
        ensure_ascii=False,
    )


def main():
    parser = argparse.ArgumentParser(description="NAT MCP Bridge")
    parser.add_argument("--port", type=int, default=4002, help="HTTP port (default: 4002)")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--stdio", action="store_true", help="STDIO transport for Hive")
    args = parser.parse_args()

    logger.info(f"NAT_BASE_URL={NAT_BASE_URL}")

    if args.stdio:
        mcp.run(transport="stdio")
    else:
        logger.info(f"Starting HTTP on {args.host}:{args.port}")
        mcp.run(transport="http", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
