# Hive ↔ NAT contract v1

## Transport

Hive invokes NAT through an **MCP bridge** (`integrations/nat_mcp/`).
The bridge exposes MCP tools over **stdio** to Hive and forwards to NAT's OpenAI-compatible HTTP API.

```
Hive agent ──MCP stdio──▶ nat_mcp server ──HTTP POST──▶ NAT serve (:8080)
```

## MCP tool: `nat_chat`

### Request (Hive → MCP bridge)

MCP `tools/call`:

```json
{
  "name": "nat_chat",
  "arguments": {
    "message": "최근 24시간 긴급 알람 요약해줘",
    "session_id": "optional-session-id"
  }
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `message` | string | yes | User or Hive-generated query for NAT |
| `session_id` | string | no | Conversation tracking (reserved for multi-turn) |

### Response (MCP bridge → Hive)

MCP tool result (content array):

```json
[
  {
    "type": "text",
    "text": "{\n  \"content\": \"긴급 알람 3건이 ...\",\n  \"usage\": {\"prompt_tokens\": 120, \"completion_tokens\": 85, \"total_tokens\": 205},\n  \"nat_model\": \"gpt-4o-mini\"\n}"
  }
]
```

Parsed JSON inside `text`:

| Field | Type | Description |
|-------|------|-------------|
| `content` | string | NAT assistant response (Korean) |
| `usage` | object | Token usage from NAT LLM call |
| `nat_model` | string | Model name NAT used |

### Error

MCP `isError: true` with text describing the failure (HTTP status, timeout, etc.).

## Underlying HTTP (MCP bridge → NAT)

```
POST http://{NAT_BASE_URL}/v1/chat/completions
Content-Type: application/json

{
  "messages": [{"role": "user", "content": "<message>"}],
  "max_tokens": 4096
}
```

Response: OpenAI chat completion format (`choices[0].message.content`).

## Environment variables

| Variable | Default | Where |
|----------|---------|-------|
| `NAT_BASE_URL` | `http://127.0.0.1:8080` | MCP bridge reads this |
| `OPENAI_API_KEY` | (required) | NAT serve reads this for LLM calls |
| `NMS_DATABASE_URL` | (required) | NAT tools read this for DB queries |

## Versioning

This is **v1** — single-turn, one tool (`nat_chat`). Future versions may add:
- `nat_tools_list` (expose individual NAT tools to Hive)
- Multi-turn session state
- Streaming responses
