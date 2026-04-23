# 웹 ↔ NAT 채팅

> **User-facing path — does not call Hive.**  
> This package is the default browser entry point for end-user NMS Q&A.  
> It talks **only** to NAT (`nat serve`, OpenAI-compatible HTTP via `NAT_BASE_URL`) — it never contacts Hive (port 8787) or any Hive API.  
> See `docs/architecture-user-vs-ops-paths.md` for the full traffic-split rationale.

브라우저에서 **`nat serve`의 OpenAI 호환 API**(`POST /v1/chat/completions`)로 질문을 보냅니다. Microsoft Teams 조직 정책과 무관하게 동작합니다.

**포트:** 이 패키지를 **로컬에서 `pip install -e` 후 `web-nat-chat`** 로 띄울 때 기본 웹 포트는 **8766**입니다. **`docker compose`의 `noti-web` 서비스는 8765**를 쓰므로, 두 웹을 동시에 띄울 때 포트가 겹치지 않게 하려는 구분입니다. 포트는 `.env`의 `WEB_PORT`로 바꿀 수 있습니다.

## 사전 조건

1. **`nat serve`** 가 떠 있어야 합니다 (예: `nms_alarm_query` 워크플로).
2. 같은 머신에서 쓸 경우 기본값 `NAT_BASE_URL=http://127.0.0.1:8080` 그대로 두면 됩니다.

## 설치

저장소 루트 `nemo-smart-notification-agent` 기준:

```bash
cd workflows/web_nat_chat
pip install -e .
cp .env.example .env
```

## 실행

```bash
web-nat-chat
```

### 브라우저에 넣는 주소 (중요)

| 구분 | 주소 예시 |
|------|-----------|
| **같은 PC**에서 연 경우 | `http://127.0.0.1:8766/` 또는 `http://localhost:8766/` |
| **다른 PC·폰**(같은 망) | `http://<웹_서버_실행_중인_머신_IP>:8766/` (예: 리눅스면 그 서버의 `10.x.x.x`) |

- **`http://0.0.0.0:8766/` 는 브라우저에서 쓰면 안 됩니다.** `0.0.0.0`은 서버가 “모든 네트워크 인터페이스에 바인드”할 때 쓰는 값이지, 접속 URL이 아닙니다 → `ERR_ADDRESS_INVALID`.
- 서버는 기본으로 **모든 인터페이스(`0.0.0.0`)**에 바인드합니다(`WEB_HOST` 환경 변수는 **사용하지 않음**). 브라우저 주소는 항상 **`127.0.0.1` / `localhost` / 실제 IP** 중 하나를 넣습니다.
- **`10.60.1.24:8766` 가 거부**되면: (1) `web-nat-chat`가 **그 IP를 가진 PC**에서 돌고 있는지, (2) `netstat`에 **`0.0.0.0:8766` LISTENING** 인지 확인하세요. 웹이 **다른 서버(리눅스)** 에만 떠 있으면 **그 서버 IP**로 접속해야 합니다.

다른 터미널에서 `nat serve` 가 8080에서 떠 있는지 확인하세요.

### 외부(같은 사내망 등)에서 접속

1. **Listen 주소** — 기본은 **`0.0.0.0`**(같은 망에서 다른 PC 접속 가능). **이 PC에서만** 열려면 `.env`에 `WEB_BIND_LOCAL_ONLY=1` 후 재시작. 확인: `netstat -an | findstr 8766`(Windows) → `0.0.0.0:8766` 또는 `[::]:8766` 가 `LISTENING`이면 정상(로컬 전용이면 `127.0.0.1:8766`).
2. **방화벽(인바운드)** — 웹 UI(8766)만 같은 망에 엽니다. NAT API(8080)는 보통 `127.0.0.1`만 쓰므로 외부에 열지 않는 것을 권장합니다.

**운영체제를 구분할 것:** `firewall-cmd` / `sudo` 는 **Linux(RHEL 등)** 전용입니다. **Windows PowerShell에서는 실행되지 않습니다.** Windows는 아래 PowerShell/`netsh`만 사용합니다.

#### Windows (관리자 PowerShell)

`web-nat-chat`를 **이 PC의 Windows**에서 돌리고, **다른 PC**가 `http://이_PC_IP:8766/` 로 접속하게 할 때 — **관리자 권한**으로 PowerShell을 연 뒤:

```powershell
New-NetFirewallRule -DisplayName "web-nat-chat 8766" -Direction Inbound -LocalPort 8766 -Protocol TCP -Action Allow
```

또는 CMD/관리자 PowerShell에서:

```powershell
netsh advfirewall firewall add rule name="web-nat-chat 8766" dir=in action=allow protocol=TCP localport=8766
```

확인: Windows 방화벽 → 고급 설정 → 인바운드 규칙에 위 이름이 있는지 확인.

#### Windows: `netstat`에 `127.0.0.1:8766`만 보일 때

1. **`web-nat-chat` 실행 직후 콘솔**에 `[web-nat-chat] 버전 0.2.0` 과 `TCP bind '0.0.0.0':8766` 가 나오는지 확인합니다. `0.0.0.0`이 아니면 **`WEB_BIND_LOCAL_ONLY`** 가 켜진 것입니다(사용자/시스템 환경 변수 또는 `.env`).
2. **`pip show web-nat-chat`** → Version이 **0.2.0 미만**이면 저장소에서 `pip install -U -e workflows/web_nat_chat` 로 다시 설치합니다.
3. **8766를 잡는 프로세스가 `web-nat-chat`인지** 확인: 관리자 PowerShell에서 `netstat -ano | findstr :8766` 로 **PID**를 보고, `tasklist /fi "PID eq <PID>"` 로 이름을 확인합니다. 다른 프로그램이면 해당 프로그램을 종료합니다.
4. 진단 줄에 찍힌 **`config:` 경로**가 **예전 site-packages** 를 가리키면, 잘못된 설치본을 쓰는 것입니다. `python -m web_nat_chat` 대신 `where web-nat-chat` 로 어떤 스크립트가 실행되는지 확인합니다.

#### Linux (`firewalld` — RHEL / Rocky / Oracle Linux 등)

```bash
sudo firewall-cmd --permanent --add-port=8766/tcp
sudo firewall-cmd --reload
sudo firewall-cmd --list-ports
```

인터넷 전체 공개는 권장하지 않습니다. VPN·SSH 터널·리버스 프록시·인증을 검토하세요.

### 접속이 안 될 때 (IP를 잘못 고른 경우)

- 브라우저 주소는 **`web-nat-chat`가 실행 중인 머신의 IP**여야 합니다.  
  **Windows `ipconfig`에 나온 `192.168.56.1`(VirtualBox Host-Only)** 는 보통 “가상머신용 사설망” 쪽 주소라, **리눅스 서버에 웹을 띄운 뒤 다른 PC에서 접속할 때 쓰는 주소가 아닙니다**(같은 PC의 VirtualBox 호스트일 뿐인 경우가 많음).
- 사무망 예: PC가 `10.60.1.24`이고 웹·NAT가 **`10.60.1.x` 리눅스 서버**에서 돌면, 브라우저에는 **`http://10.60.1.x:8766/`** 처럼 **그 서버의 이더넷 IP**를 넣습니다. 서버에서 `ip addr` / `hostname -I` 로 확인합니다.
- 서버에서 리슨 확인: `ss -tlnp | grep 8766` → `0.0.0.0:8766` 인지, 로컬 테스트: `curl -sI http://127.0.0.1:8766/`
- **NAT(`8080`)은 웹과 같은 서버**에서 돌고, `.env`의 `NAT_BASE_URL`이 그 서버의 `127.0.0.1:8080`이면 됩니다. 브라우저만 다른 PC인 경우에도 보통 이렇게 둡니다.

### `ERR_CONNECTION_REFUSED` (연결 거부)

1. **웹이 떠 있는 호스트의 IP:포트**인지 확인합니다. 브라우저를 띄운 PC의 IP(`10.60.1.24`)에 접속하면, **그 PC에서 8766를 듣고 있을 때만** 열립니다. 웹이 **다른 리눅스**에서 돌면 그 **리눅스 IP**를 써야 합니다.
2. 최신 `web-nat-chat`는 **별도 `WEB_HOST` 설정 없이** `0.0.0.0`에 바인드합니다. `web-nat-chat`를 **재시작**한 뒤 `netstat`으로 다시 확인하세요.
3. 서버에서 `ss -tlnp | grep 8766` — `127.0.0.1:8766`만 보이면 외부에서 거부됩니다. `0.0.0.0:8766`가 되어야 합니다.
4. **Windows 방화벽**: 웹을 **Windows에서** 직접 띄운 경우, 인바운드 규칙으로 TCP 8766를 허용해야 다른 PC에서 접속할 수 있습니다.
5. **Linux 방화벽**: `firewalld` 등에서 8766/tcp 허용(위 절 참고).

`POST /api/chat` → NAT 로 넘길 때는 **httpx**를 쓴다. 일부 환경에서 NAT 응답에 `Content-Type` 이 중복되면 **aiohttp 클라이언트가 파싱 오류**(`Duplicate 'Content-Type' header`)를 낼 수 있어 그렇게 했다.

요청 본문은 **`messages`** 배열( OpenAI 스타일 `role` / `content` )을 권장한다. 이렇게 해야 **「다음 10개 보여줘」** 같은 후속 질문에서 이전 조회 맥락이 NAT에 전달된다. 하위 호환으로 `message` 문자열만 보내는 방식도 지원한다.

### `POST /api/chat` 응답 형식

성공 시:

```json
{
  "reply": "에이전트 답변 (한국어 마크다운)",
  "meta": {
    "elapsed_ms": 4321,
    "usage": {
      "prompt_tokens": 512,
      "completion_tokens": 148,
      "total_tokens": 660
    }
  }
}
```

- **`reply`**: 에이전트 최종 답변. 기존 클라이언트가 `reply` 만 읽으면 그대로 동작한다 (하위 호환).
- **`meta.elapsed_ms`**: 게이트웨이 → NAT 왕복 시간(ms). `time.perf_counter()` 기준이며 항상 포함된다.
- **`meta.usage`**: NAT 응답 body의 `usage` 필드. NIM 엔드포인트가 반환하지 않으면 `meta`에 포함되지 않는다.

> **주의:** `meta.elapsed_ms` 는 **게이트웨이 왕복** 시간이다. NMS DB 조회 시간이나 NC_WriteLog 스캔 시간(에이전트 내부 도구 호출)은 이 수치에 포함되지 않는다. UI에서 "이번 요청 (게이트웨이 왕복)"으로 표시하며, NMS 로그 타임라인(`get_nms_log_pseudo_trace` 결과)과 혼동하지 않도록 한다.

오류 시 (`4xx` / `5xx`): 기존 형식 그대로 `{"error": "...", "detail": "...", "status": N}` — `meta` 없음.

## 기능 범위 (NMS 알람 PoC)

에이전트는 **툴 3종**을 사용합니다. 웹 UI 상단과 예시 칩 문구를 참고하면 됩니다.

| 툴 | 용도 |
|----|------|
| `get_recent_critical_alarms` | 최근 N시간(1~24) 긴급 이벤트 이력(기본 10건·`pagination`으로 이어 보기) |
| `list_unrecovered_critical_alarms` | 현재 미복구 긴급 알람 |
| `count_critical_alarms_by_equipment_type` | 장비 타입별 긴급 알람 건수 |

자연어 한 가지 예시만 되는 것이 아니라, 위 범위 안에서 **질문을 바꿔** 물어보면 됩니다.

## 보안

인터넷에 직접 노출할 때는 리버스 프록시·인증·HTTPS를 별도로 두세요. **이 PC에서만** 쓰려면 `.env`에 `WEB_BIND_LOCAL_ONLY=1` 을 넣고, 방화벽에서 8766 규칙을 제거해도 됩니다.
