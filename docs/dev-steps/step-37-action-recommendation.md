# Step 37 — 액션 추천 (Action Recommendation)

## Scope

NMS 알람 분석 응답 끝에 `[권장 조치]` 섹션을 자동 출력하도록 시스템 프롬프트 개선.  
서버에서 파싱해 `actions` 필드를 JSON 응답에 추가.

---

## 변경된 파일

| 파일 | 변경 내용 |
|------|-----------|
| `workflows/web_nat_chat/src/web_nat_chat/interpret.py` | `_SYSTEM_PROMPT`에 규칙 9 추가 (`[권장 조치]` 출력 지시); `_ACTIONS_RE` 정규식; `parse_actions()` 함수; `max_tokens` 350→500 |
| `workflows/web_nat_chat/src/web_nat_chat/app.py` | `parse_actions` import; interpret-tier 두 응답 지점에 `"actions"` 필드 추가 |

---

## 응답 예시

### LLM 출력 (reply 텍스트)

```
IDC_CORE_RTR_1(10.1.1.1)에서 긴급 L1 알람 발생. 미복구 상태입니다.
이벤트코드 PORT_DOWN, 발생 시각 14:23.

[권장 조치]
1. IDC_CORE_RTR_1 포트 Gi0/1 링크 상태 즉시 확인
2. 백업 경로 IDC_BACKUP_RTR_1 활성화 여부 점검
3. 네트워크 운영팀 에스컬레이션 및 1시간 간격 모니터링 지속
```

### API 응답 JSON

```json
{
  "reply": "IDC_CORE_RTR_1(10.1.1.1)에서 긴급 L1 알람...\n\n[권장 조치]\n1. ...",
  "actions": [
    "IDC_CORE_RTR_1 포트 Gi0/1 링크 상태 즉시 확인",
    "백업 경로 IDC_BACKUP_RTR_1 활성화 여부 점검",
    "네트워크 운영팀 에스컬레이션 및 1시간 간격 모니터링 지속"
  ],
  "meta": { "elapsed_ms": 4200, "model": "interpret" }
}
```

---

## 사용자 경험

- 채팅 UI: `reply` 텍스트에 `[권장 조치]` 섹션이 마크다운 리스트로 렌더링됨 (UI 변경 없음)
- API 소비자: `actions` 배열로 프로그래밍 방식 처리 가능 (webhook 자동화, 대시보드 표시 등)

---

## 규칙

- 알람이 없으면 LLM이 `[권장 조치]` 생략 → `actions: []` 반환
- 번들에 없는 장비명·조치는 생성 금지 (프롬프트 규칙 9 명시)
- `parse_actions()` 는 `[권장 조치]` 섹션이 없으면 빈 리스트 반환

---

## 제약 및 다음 단계

| 항목 | 상태 |
|------|------|
| EXAONE 2.4B가 규칙을 일부 무시할 수 있음 | eval 시나리오에 액션 검증 추가 권고 |
| webhook 응답에 actions 추가 | 별도 작업 필요 (generate_alarm_message 경로) |
| 대시보드 Actions 패널 | UI 작업 필요 |

## Next → Step 38 — RAG
