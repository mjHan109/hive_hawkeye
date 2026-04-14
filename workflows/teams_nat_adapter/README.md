# Teams ↔ NAT 어댑터

Microsoft Teams(Azure Bot)가 호출하는 **Bot Framework** 엔드포인트(`POST /api/messages`)를 제공하고, 수신한 사용자 메시지를 **`nat serve`의 OpenAI 호환 API**(`POST /v1/chat/completions`)로 넘깁니다.

## 사전 조건

1. **단일 테넌트 봇**이면 `.env`에 **`MicrosoftAppTenantId`** 를 넣는다 (Azure Bot 구성의 **앱 테넌트 ID**). 없으면 `AADSTS700016` / `unauthorized_client` 로 **답장을 못 보낼 수 있음**.
2. 같은 머신(또는 네트워크)에서 NAT가 떠 있어야 합니다.

   ```bash
   nat serve --config_file workflows/nms_alarm_query/configs/config.yml --host 127.0.0.1 --port 8080
   ```

3. Azure Portal에서 봇 **앱 ID**, **클라이언트 시크릿**, (단일 테넌트면) **앱 테넌트 ID**를 확보합니다.

## 설치

저장소 루트 `nemo-smart-notification-agent` 기준:

```bash
cd workflows/teams_nat_adapter
pip install -e .
cp .env.example .env
# .env 에 MicrosoftAppId, MicrosoftAppPassword, NAT_BASE_URL 수정 (단일 테넌트면 MicrosoftAppTenantId)
```

## 실행

```bash
teams-nat-adapter
# 또는
python -m teams_nat_adapter
```

기본으로 `http://0.0.0.0:3978/api/messages` 에서 수신합니다.

## Azure 구성

**메시징 엔드포인트**에 공개 **HTTPS** URL을 등록해야 합니다. 로컬만 테스트할 때는 **ngrok** 등으로 `https://xxxx.ngrok.io/api/messages` 형태를 넣습니다.

운영에서는 리버스 프록시(Nginx 등) 뒤에 어댑터를 두고 TLS를 종료합니다.

## 엔드포인트

| 경로 | 설명 |
|------|------|
| `GET /` | 헬스 체크 |
| `POST /api/messages` | Azure Bot Framework → 이 서비스 |

NAT 쪽은 `NAT_BASE_URL` + `NAT_CHAT_PATH`(기본 `/v1/chat/completions`)로 POST 합니다.
