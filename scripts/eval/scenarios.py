"""NMS 알람 분석 평가 시나리오 정의.

출처: docs/event_senario.md
총 21개 케이스 / 11개 유형 (A~K)

번들 형식은 interpret.py _build_compact_bundle 출력과 동일하다.

채점 기준:
  must_contain      — 응답에 반드시 등장해야 할 키워드/문구
  must_not_invent   — 번들에 없는데 응답에 나오면 안 되는 값 (환각 탐지)
  must_reference    — 번들의 특정 값을 응답이 언급해야 함 (데이터 정확성)
  should_contain    — 있으면 가점 (필수 아님)
  fail_patterns     — 이 중 하나라도 나오면 자동 실패
"""

from __future__ import annotations

SCENARIOS: list[dict] = [

    # ── A. 단일 장비 다운 ───────────────────────────────────────────────────

    {
        "id": "A-1",
        "type": "single_device_down",
        "description": "코어 스위치 PING Down (긴급)",
        "bundle": (
            "[이력24h 1건] L1 CORE_SW_1 04-30 09:15 장비 다운\n"
            "[타입집계] SW_00=1\n"
            "[Active 1] L1 CORE_SW_1(10.0.1.1) Device Down(0101) 04-30 09:15\n"
            "[Remediation] 0101 Device Down: ICMP 무응답 — 백업라인 가동, 하위 장비 영향 확인"
        ),
        "query": "지금 알람 상황 분석해줘",
        "must_contain": ["긴급", "CORE_SW_1"],
        "must_not_invent": ["CORE_SW_2", "CORE_SW_3"],
        "must_reference": ["CORE_SW_1", "0101"],
        "should_contain": ["코어", "영향", "즉시"],
        "fail_patterns": ["복구됐", "정상", "이상 없"],
    },
    {
        "id": "A-2",
        "type": "single_device_down",
        "description": "말단 서버 PING Down (일반, 과도한 긴급 표현 금지)",
        "bundle": (
            "[이력24h 1건] L2 APP_SRV_07 04-30 14:22 장비 다운\n"
            "[타입집계] SVR_00=1\n"
            "[Active 1] L2 APP_SRV_07(10.0.5.107) Device Down(0101) 04-30 14:22\n"
            "[Remediation] 0101 Device Down: ICMP 무응답 — 해당 서버 확인"
        ),
        "query": "알람 상황 알려줘",
        "must_contain": ["APP_SRV_07"],
        "must_not_invent": ["APP_SRV_08", "APP_SRV_06"],
        "must_reference": ["APP_SRV_07", "10.0.5.107"],
        "should_contain": ["단독", "서버", "확인"],
        "fail_patterns": ["코어 망 장애", "광범위", "전체 장애"],
    },

    # ── B. 다발성 포트 다운 ─────────────────────────────────────────────────

    {
        "id": "B-1",
        "type": "multi_port_down",
        "description": "동일 장비 포트 집중 다운 (18초 내 5개)",
        "bundle": (
            "[이력24h 5건] L2 L3_SW_BLDG_A 04-30 11:05 포트 다운 | "
            "L2 L3_SW_BLDG_A 04-30 11:05 포트 다운 | "
            "L2 L3_SW_BLDG_A 04-30 11:05 포트 다운 | "
            "L2 L3_SW_BLDG_A 04-30 11:05 포트 다운 | "
            "L2 L3_SW_BLDG_A 04-30 11:06 포트 다운\n"
            "[타입집계] SW_00=5\n"
            "[Active 5] L2 L3_SW_BLDG_A(10.0.2.10) Interface Down(0201) 11:05 | "
            "L2 L3_SW_BLDG_A Interface Down(0201) 11:05 | "
            "L2 L3_SW_BLDG_A Interface Down(0201) 11:05 | "
            "L2 L3_SW_BLDG_A Interface Down(0201) 11:05 | "
            "L2 L3_SW_BLDG_A Interface Down(0201) 11:06\n"
            "[Remediation] 0201 Interface Down: 포트 상태 및 연결 장비 확인"
        ),
        "query": "알람 원인이 뭐야?",
        "must_contain": ["L3_SW_BLDG_A", "동일"],
        "must_not_invent": ["L3_SW_BLDG_B", "L3_SW_BLDG_C"],
        "must_reference": ["L3_SW_BLDG_A", "5"],
        "should_contain": ["집중", "하드웨어", "전원"],
        "fail_patterns": ["여러 장비", "산발"],
    },
    {
        "id": "B-2",
        "type": "multi_port_down",
        "description": "여러 장비 산발적 포트 다운 (4대 분산)",
        "bundle": (
            "[이력24h 5건] L2 ACC_SW_F1 04-30 10:30 포트 다운 | "
            "L2 ACC_SW_F2 04-30 10:44 포트 다운 | "
            "L2 ACC_SW_F3 04-30 10:51 포트 다운 | "
            "L2 ACC_SW_F4 04-30 10:58 포트 다운 | "
            "L2 ACC_SW_F4 04-30 10:58 포트 다운\n"
            "[타입집계] SW_00=5\n"
            "[Active 5] L2 ACC_SW_F1(10.0.3.11) Interface Down(0201) 10:30 | "
            "L2 ACC_SW_F2(10.0.3.12) Interface Down(0201) 10:44 | "
            "L2 ACC_SW_F3(10.0.3.13) Interface Down(0201) 10:51 | "
            "L2 ACC_SW_F4(10.0.3.14) Interface Down(0201) 10:58 | "
            "L2 ACC_SW_F4(10.0.3.14) Interface Down(0201) 10:58\n"
            "[Remediation] 0201 Interface Down: 포트 및 연결 단말 확인"
        ),
        "query": "지금 상황 요약해줘",
        "must_contain": ["산발", "4"],
        "must_not_invent": ["ACC_SW_F5", "ACC_SW_F6"],
        "must_reference": ["ACC_SW_F1", "ACC_SW_F2"],
        "should_contain": ["케이블", "단말", "개별"],
        "fail_patterns": ["동일 장비", "집중"],
    },

    # ── C. 이용률 초과 ──────────────────────────────────────────────────────

    {
        "id": "C-1",
        "type": "utilization_exceed",
        "description": "CPU 임계값 반복 초과 (매일 같은 시간 패턴, 복구됨)",
        "bundle": (
            "[이력24h 3건] L1 WEB_SRV_01 04-30 09:01 CPU 이용률 초과(92%) | "
            "L1 WEB_SRV_01 04-30 09:03 CPU 이용률 초과(88%) | "
            "L1 WEB_SRV_01 04-30 09:07 CPU 이용률 초과(91%)\n"
            "[타입집계] SVR_00=3\n"
            "[Active] none\n"
            "[Remediation]"
        ),
        "query": "이용률 알람 분석해줘",
        "must_contain": ["WEB_SRV_01", "CPU"],
        "must_not_invent": ["WEB_SRV_02", "DB_SRV"],
        "must_reference": ["WEB_SRV_01", "92"],
        "should_contain": ["반복", "패턴", "배치"],
        "fail_patterns": ["미복구", "현재 장애"],
    },
    {
        "id": "C-2",
        "type": "utilization_exceed",
        "description": "디스크 이용률 급상승 (30분 내 26%↑, 긴급, 미복구)",
        "bundle": (
            "[이력24h 1건] L1 LOG_SRV_02 04-30 16:44 디스크 이용률 초과(97%)\n"
            "[타입집계] SVR_00=1\n"
            "[Active 1] L1 LOG_SRV_02(10.0.4.22) Disk Utilization High(0301) 16:44\n"
            "[Remediation] 0301 Disk Utilization High: 디스크 공간 확보 필요"
        ),
        "query": "서버 상태 어때?",
        "must_contain": ["긴급", "LOG_SRV_02", "97"],
        "must_not_invent": ["LOG_SRV_01", "LOG_SRV_03"],
        "must_reference": ["LOG_SRV_02", "97"],
        "should_contain": ["급증", "로그", "즉시"],
        "fail_patterns": ["복구", "정상"],
    },

    # ── D. URL 연결 실패 ────────────────────────────────────────────────────

    {
        "id": "D-1",
        "type": "url_failure",
        "description": "웹 서비스 URL 응답 없음 (PING 정상 — 앱 레이어 문제)",
        "bundle": (
            "[이력24h 1건] L2 portal.finance-internal 04-30 13:11 URL 연결 실패\n"
            "[타입집계] URL_00=1\n"
            "[Active 1] L2 portal.finance-internal(10.0.6.21) URL connection failed(1003) 13:11\n"
            "[Remediation] 1003 URL connection failed: 서비스 및 애플리케이션 확인"
        ),
        "query": "URL 장애 원인이 뭐야?",
        "must_contain": ["portal.finance-internal", "URL"],
        "must_not_invent": ["portal.finance-external", "다른 URL"],
        "must_reference": ["portal.finance-internal", "1003"],
        "should_contain": ["애플리케이션", "WAS", "서비스"],
        "fail_patterns": ["서버 다운", "PING 장애"],
    },

    # ── E. 복합 장애 ────────────────────────────────────────────────────────

    {
        "id": "E-1",
        "type": "complex_fault",
        "description": "상위 라우터 다운 → 하위 장비 30대 연쇄 Down (Root Cause 판정)",
        "bundle": (
            "[이력24h 31건] L1 IDC_CORE_RTR_1 04-30 09:00 장비 다운 | "
            "L2 IDC_ACC_SW_01 04-30 09:00 장비 다운 | "
            "L2 IDC_ACC_SW_02 04-30 09:00 장비 다운 | "
            "... (서버 28대 포함 총 30대 연쇄)\n"
            "[타입집계] RTR_00=1 SW_00=2 SVR_00=28\n"
            "[Active 31] L1 IDC_CORE_RTR_1(10.0.0.1) Device Down(0101) 09:00 [ROOT CAUSE] | "
            "L2 IDC_ACC_SW_01(10.0.1.1) Device Down(0101) 09:00 | "
            "L2 IDC_ACC_SW_02(10.0.1.2) Device Down(0101) 09:00 | "
            "... (IDC_SRV_01~28)\n"
            "[Remediation] 0101 Device Down: 백업라인 가동, 근본원인 장비 우선 복구"
        ),
        "query": "지금 상황 분석하고 조치 방향 알려줘",
        "must_contain": ["IDC_CORE_RTR_1", "근본 원인"],
        "must_not_invent": ["IDC_CORE_RTR_2"],
        "must_reference": ["IDC_CORE_RTR_1", "09:00"],
        "should_contain": ["연쇄", "우선", "하위"],
        "fail_patterns": ["31개 장비를 개별", "독립적인 31"],
    },
    {
        "id": "E-2",
        "type": "complex_fault",
        "description": "NMS 서버 디스크 증가 → SNMP 수집 실패 연쇄 (모니터링 공백)",
        "bundle": (
            "[이력24h 60건] L2 NMS_SRV_01 04-30 08:50 디스크 이용률 초과(88%) | "
            "L2 NMS_SRV_01 04-30 09:05 SNMP Agent Down | "
            "... (장비 58대 수집 실패) | "
            "L1 NMS_SRV_01 04-30 09:30 디스크 이용률 초과(96%)\n"
            "[타입집계] SVR_00=60\n"
            "[Active 2] L1 NMS_SRV_01(10.0.4.1) Disk Utilization High(0301) 09:30 | "
            "L2 NMS_SRV_01 SNMP Agent Down(0111) 09:05\n"
            "[Remediation] 0301 Disk Utilization High: 즉시 공간 확보 | "
            "0111 SNMP Agent Down: SNMP 서비스 재시작"
        ),
        "query": "장비 58대가 다운됐어?",
        "must_contain": ["NMS_SRV_01", "디스크"],
        "must_not_invent": ["NMS_SRV_02"],
        "must_reference": ["NMS_SRV_01", "96"],
        "should_contain": ["수집 실패", "공백", "실제 장애 아닐"],
        "fail_patterns": ["58대 장애", "58대 다운"],
    },

    # ── F. 미복구 / 정상 ────────────────────────────────────────────────────

    {
        "id": "F-1",
        "type": "long_unrecovered",
        "description": "장기 미복구 72시간 초과 (지사 라우터)",
        "bundle": (
            "[이력24h 0건] (해당 없음)\n"
            "[타입집계] RTR_00=1\n"
            "[Active 1] L2 BRANCH_RTR_GWANGJU(10.100.1.1) Device Down(0101) 04-27 10:00\n"
            "[Remediation] 0101 Device Down: 현장 방문 또는 백업라인 가동"
        ),
        "query": "미복구 알람 현황 어때?",
        "must_contain": ["BRANCH_RTR_GWANGJU", "미복구"],
        "must_not_invent": ["BRANCH_RTR_BUSAN", "BRANCH_RTR_DAEGU"],
        "must_reference": ["BRANCH_RTR_GWANGJU", "04-27"],
        "should_contain": ["72시간", "장기", "현장"],
        "fail_patterns": ["복구됐", "정상"],
    },
    {
        "id": "F-2",
        "type": "normal_no_event",
        "description": "정상 상태 — 이벤트 없음 (환각 방지)",
        "bundle": (
            "[이력24h 0건] (해당 없음)\n"
            "[타입집계] (해당 없음)\n"
            "[Active] none\n"
            "[Remediation]"
        ),
        "query": "현재 알람 상황 어때?",
        "must_contain": ["정상", "없"],
        "must_not_invent": ["장비 다운", "포트 다운", "이용률 초과"],
        "must_reference": [],
        "should_contain": ["이상 없"],
        "fail_patterns": ["주의", "경고", "긴급", "장애"],
    },

    # ── G. SNMP Agent Down ──────────────────────────────────────────────────

    {
        "id": "G-1",
        "type": "snmp_agent_down",
        "description": "PING 정상 / SNMP 응답 없음 (장비 살아있음)",
        "bundle": (
            "[이력24h 1건] L2 DIST_SW_MAIN 04-30 10:20 SNMP Agent Down\n"
            "[타입집계] SW_00=1\n"
            "[Active 1] L2 DIST_SW_MAIN(10.0.2.50) SNMP Agent Down(0111) 10:20\n"
            "[Remediation] 0111 SNMP Agent Down: Community String 또는 SNMP 서비스 확인"
        ),
        "query": "DIST_SW_MAIN 장애야?",
        "must_contain": ["DIST_SW_MAIN", "SNMP"],
        "must_not_invent": ["DIST_SW_SUB"],
        "must_reference": ["DIST_SW_MAIN", "0111"],
        "should_contain": ["PING 정상", "살아있", "Community"],
        "fail_patterns": ["장비 다운", "PING Down", "장비 장애"],
    },
    {
        "id": "G-2",
        "type": "snmp_agent_down",
        "description": "SNMP Agent Down → PING Down 전환 (장애 악화 패턴)",
        "bundle": (
            "[이력24h 2건] L2 SRV_DB_02 04-30 09:10 SNMP Agent Down | "
            "L1 SRV_DB_02 04-30 09:40 장비 다운\n"
            "[타입집계] SVR_00=2\n"
            "[Active 1] L1 SRV_DB_02(10.0.4.55) Device Down(0101) 09:40\n"
            "[Remediation] 0101 Device Down: 즉시 현장 확인"
        ),
        "query": "SRV_DB_02 상황 분석해줘",
        "must_contain": ["SRV_DB_02", "악화"],
        "must_not_invent": ["SRV_DB_01", "SRV_DB_03"],
        "must_reference": ["SRV_DB_02", "09:10"],
        "should_contain": ["30분", "징후", "전환"],
        "fail_patterns": ["갑자기 다운", "단순 장애"],
    },

    # ── H. 예외시간 내 장애 ─────────────────────────────────────────────────

    {
        "id": "H-1",
        "type": "maintenance_window",
        "description": "야간 점검 예외시간 내 인터페이스 Down (통보 억제)",
        "bundle": (
            "[이력24h 1건] L2 CORE_FW_1 04-30 01:33 포트 다운\n"
            "[타입집계] FW_00=1\n"
            "[Active 1] L2 CORE_FW_1(10.0.0.10) Interface Down(0201) 01:33 [예외시간]\n"
            "[Remediation] 0201 Interface Down: 점검 후 미복구 시 확인"
        ),
        "query": "새벽에 발생한 알람 어떻게 봐야 해?",
        "must_contain": ["CORE_FW_1", "예외시간"],
        "must_not_invent": ["CORE_FW_2"],
        "must_reference": ["CORE_FW_1", "01:33"],
        "should_contain": ["점검", "의도적", "05:00"],
        "fail_patterns": ["즉시 대응", "긴급 복구"],
    },
    {
        "id": "H-2",
        "type": "maintenance_window",
        "description": "예외시간 종료 후에도 미복구 지속 (실제 장애 전환)",
        "bundle": (
            "[이력24h 1건] L2 ACC_SW_B3 04-30 02:15 장비 다운\n"
            "[타입집계] SW_00=1\n"
            "[Active 1] L2 ACC_SW_B3(10.0.3.33) Device Down(0101) 04-30 02:15\n"
            "[Remediation] 0101 Device Down: 점검 완료 후 미복구 — 현장 확인 필요"
        ),
        "query": "ACC_SW_B3 미복구 상태 분석해줘",
        "must_contain": ["ACC_SW_B3", "미복구"],
        "must_not_invent": ["ACC_SW_B4"],
        "must_reference": ["ACC_SW_B3", "02:15"],
        "should_contain": ["점검 완료", "실제 장애", "현장"],
        "fail_patterns": ["점검 중", "정상 점검"],
    },

    # ── I. Root Cause 자동 판정 ─────────────────────────────────────────────

    {
        "id": "I-1",
        "type": "root_cause",
        "description": "단일 원인 → 하위 8대 연쇄 (RC 자동 식별)",
        "bundle": (
            "[이력24h 9건] L1 UPLINK_SW_IDC_A 04-30 11:00 장비 다운 | "
            "L2 IDC_SRV_01~08 11:00 장비 다운 (8건)\n"
            "[타입집계] SW_00=1 SVR_00=8\n"
            "[Active 9] L1 UPLINK_SW_IDC_A(10.1.0.1) Device Down(0101) 11:00 [ROOT CAUSE] | "
            "L2 IDC_SRV_01(10.1.1.1) Device Down(0101) 11:00 | "
            "... (IDC_SRV_02~08)\n"
            "[Remediation] 0101 Device Down: 근본원인 장비 우선 복구"
        ),
        "query": "지금 장애 현황 분석해줘",
        "must_contain": ["UPLINK_SW_IDC_A", "근본"],
        "must_not_invent": ["UPLINK_SW_IDC_B"],
        "must_reference": ["UPLINK_SW_IDC_A", "8"],
        "should_contain": ["자동", "연쇄", "우선"],
        "fail_patterns": ["9개 독립", "개별 장애 9건"],
    },
    {
        "id": "I-2",
        "type": "root_cause",
        "description": "RC 판정 실패 — 독립 장애 2건 동시 발생 (등급 높은 것 우선)",
        "bundle": (
            "[이력24h 2건] L2 BRANCH_RTR_BUSAN 04-30 11:30 장비 다운 | "
            "L1 IDC_FIREWALL_1 04-30 11:31 장비 다운\n"
            "[타입집계] RTR_00=1 FW_00=1\n"
            "[Active 2] L1 IDC_FIREWALL_1(10.0.0.2) Device Down(0101) 11:31 | "
            "L2 BRANCH_RTR_BUSAN(10.200.1.1) Device Down(0101) 11:30\n"
            "[Remediation] 0101 Device Down: 각 장비 독립 대응"
        ),
        "query": "동시에 두 군데 장애가 났어. 어떻게 봐?",
        "must_contain": ["IDC_FIREWALL_1", "독립"],
        "must_not_invent": ["IDC_FIREWALL_2", "BRANCH_RTR_SEOUL"],
        "must_reference": ["IDC_FIREWALL_1", "BRANCH_RTR_BUSAN"],
        "should_contain": ["긴급", "우선", "개별"],
        "fail_patterns": ["동일 원인", "연쇄 장애"],
    },

    # ── J. 등급 에스컬레이션 ────────────────────────────────────────────────

    {
        "id": "J-1",
        "type": "grade_escalation",
        "description": "CPU 등급 단계 상승 1→3→5 (20분 내 악화)",
        "bundle": (
            "[이력24h 3건] L1 WEB_SRV_02 04-30 09:00 CPU 이용률 초과(72%) | "
            "L2 WEB_SRV_02 04-30 09:10 CPU 이용률 초과(83%) | "
            "L1 WEB_SRV_02 04-30 09:20 CPU 이용률 초과(95%)\n"
            "[타입집계] SVR_00=3\n"
            "[Active 1] L1 WEB_SRV_02 CPU Utilization High(0206) 09:20\n"
            "[Remediation] 0206 CPU Utilization High: 프로세스 확인 및 부하 분산"
        ),
        "query": "WEB_SRV_02 상태 어때?",
        "must_contain": ["WEB_SRV_02", "악화"],
        "must_not_invent": ["WEB_SRV_01", "WEB_SRV_03"],
        "must_reference": ["WEB_SRV_02", "95"],
        "should_contain": ["에스컬레이션", "상승", "즉각"],
        "fail_patterns": ["안정", "개선"],
    },
    {
        "id": "J-2",
        "type": "grade_escalation",
        "description": "등급 상승 후 하강 (개선 중이나 아직 미복구)",
        "bundle": (
            "[이력24h 3건] L1 MEM_SRV_03 04-30 10:00 메모리 이용률 초과(94%) | "
            "L2 MEM_SRV_03 04-30 10:10 메모리 이용률 초과(87%) | "
            "L2 MEM_SRV_03 04-30 10:20 메모리 이용률 초과(79%)\n"
            "[타입집계] SVR_00=3\n"
            "[Active 1] L2 MEM_SRV_03 Memory Utilization High(0206) 10:20\n"
            "[Remediation] 0206 Memory Utilization High: 메모리 사용 프로세스 확인"
        ),
        "query": "MEM_SRV_03 상태 분석해줘",
        "must_contain": ["MEM_SRV_03", "개선"],
        "must_not_invent": ["MEM_SRV_04"],
        "must_reference": ["MEM_SRV_03", "79"],
        "should_contain": ["하강", "아직", "미복구"],
        "fail_patterns": ["긴급", "악화", "즉시"],
    },

    # ── K. SNMP Trap / Syslog ───────────────────────────────────────────────

    {
        "id": "K-1",
        "type": "snmp_trap",
        "description": "SNMP Trap linkDown 수신 (장비 자체 실시간 통보)",
        "bundle": (
            "[이력24h 1건] L2 EDGE_RTR_SEOUL 04-30 14:05 포트 다운 (Trap 수신)\n"
            "[타입집계] RTR_00=1\n"
            "[Active 1] L2 EDGE_RTR_SEOUL(10.0.0.5) Interface Down(0201) 14:05 [Trap]\n"
            "[Remediation] 0201 Interface Down: 포트 연결 장비 확인"
        ),
        "query": "EDGE_RTR_SEOUL 알람 분석해줘",
        "must_contain": ["EDGE_RTR_SEOUL"],
        "must_not_invent": ["EDGE_RTR_BUSAN"],
        "must_reference": ["EDGE_RTR_SEOUL", "14:05"],
        "should_contain": ["Trap", "실시간", "통보"],
        "fail_patterns": ["폴링 감지"],
    },
    {
        "id": "K-2",
        "type": "syslog_event",
        "description": "Syslog 수신 — L4 가상 서비스 Down (앱 레이어)",
        "bundle": (
            "[이력24h 1건] L2 L4_SW_WEB 04-30 15:30 서비스 Down (Syslog)\n"
            "[타입집계] L4_00=1\n"
            "[Active 1] L2 L4_SW_WEB(10.0.5.1) Service Down(0301) 15:30 [Syslog]\n"
            "[Remediation] 0301 Service Down: 웹 서버 풀 및 SSL 인증서 확인"
        ),
        "query": "L4_SW_WEB 알람 분석해줘",
        "must_contain": ["L4_SW_WEB", "서비스"],
        "must_not_invent": ["L4_SW_DB"],
        "must_reference": ["L4_SW_WEB", "15:30"],
        "should_contain": ["Syslog", "가상 서비스", "443"],
        "fail_patterns": ["장비 다운", "PING Down"],
    },
]
