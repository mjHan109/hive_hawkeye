# Step 30 — Webhook 번들 DB 보강

## Scope

webhook 번들을 NC_NOTI 페이로드(payload-only)에서 **장비별 실시간 DB 컨텍스트**로 보강.
`machine_ip` 기준으로 미복구 알람(EVENT_STATE) + 최근 24h 이력(EVENT_HIST)을 조회해
LLM에 추가 컨텍스트를 제공한다.

---

## Design

```
NC_NOTI payload
  └─ machine_ip, machine_name, event_name, ...
       │
       ▼
  bundle (payload 기반)
       │
       ▼ enrich_bundle_for_webhook(bundle, machine_ip)
  _fetch_device_context_sync(machine_ip)
       ├─ EVENT_STATE WHERE MCH_IP = :ip → [장비Active]
       └─ EVENT_HIST  WHERE MCH_IP = :ip AND OCCUR_DT >= 24h ago → [장비이력24h]
       │
       ▼
  enriched bundle → generate_alarm_message() → LLM
```

DB 조회 실패 시 빈 문자열 반환 → 원본 페이로드 번들 그대로 사용 (에러 전파 없음).

---

## Code changes

| File | Symbol | Description |
|------|--------|-------------|
| `interpret.py` | `_fetch_device_context_sync(machine_ip)` | 동기 DB 조회; EVENT_STATE + EVENT_HIST 각 3건 제한 |
| `interpret.py` | `enrich_bundle_for_webhook(bundle, machine_ip)` | run_in_executor 비동기 래퍼 |
| `app.py` | `handle_webhook_alarm()` | bundle 조합 직후 `await enrich_bundle_for_webhook()` 호출 |

---

## Bundle 형식 (보강 후)

```
[알람발생] 2026-05-21 09:00:00
장비: 104번서버 (10.110.1.104)
이벤트: 서버 이상 (코드:0999) 긴급(L1)
[장비Active] L1 InterfaceDown(0102) 05-08 23:59 | L2 HighCPU(0301) 05-21 08:55
[장비이력24h 2건] L1 InterfaceDown(0102) 05-21 08:59 | L2 HighCPU(0301) 05-21 08:55
```

---

## Verification (2026-05-21)

| Test | Expected | Actual |
|------|----------|--------|
| 없는 IP (`10.110.1.1`) | DB 보강 없이 LLM 정상 생성 | ✅ fallback=False |
| 실 DB 장비 (`10.110.1.104`) | 메시지에 DB 컨텍스트 반영 | ✅ `L1 인터페이스 다운(0102)` 포함 |
| DB 조회 실패 | 에러 전파 없이 payload 번들로 폴백 | ✅ |

---

## Known Limits

- MySQL 방언 한정 SQL (`LIMIT` 절). Oracle 환경에서는 `ROWNUM` 변환 필요.
- `machine_ip` 없으면 DB 보강 건너뜀.
- EVENT_STATE 스키마가 `NMC_DB`, EVENT_HIST가 `NMC_DB`로 하드코딩
  (`NMS_EVENT_SCHEMA` env 미반영).

## Next Step → Step 31: Hive 연동
