"""threat_intel.py — NMS 알람 판정에 CISA KEV / EPSS 위협 컨텍스트를 추가.

Read-only: hawkeye/threat-intel/reference/ 를 직접 참조.
데이터는 첫 호출 시 한 번만 로드하고 모듈 캐시에 유지.
"""
from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

_THREAT_DIR = Path(__file__).resolve().parents[4] / "hawkeye" / "threat-intel" / "reference"

# 네트워크 장비 관련 벤더 키워드 (소문자 매칭)
_NET_VENDORS = frozenset([
    "cisco", "juniper", "fortinet", "palo alto", "check point", "checkpoint",
    "aruba", "huawei", "netscout", "f5", "citrix", "pulse", "sonicwall",
    "watchguard", "zyxel", "netgear", "d-link", "tp-link", "ivanti",
])


@lru_cache(maxsize=1)
def _load_kev() -> list[dict]:
    kev_file = _THREAT_DIR / "cisa-kev" / "known_exploited_vulnerabilities.json"
    if not kev_file.exists():
        logger.warning("threat_intel: KEV 파일 없음 — %s", kev_file)
        return []
    with kev_file.open(encoding="utf-8") as f:
        data = json.load(f)
    vulns = data.get("vulnerabilities", [])
    logger.info("threat_intel: KEV %d건 로드 완료", len(vulns))
    return vulns


@lru_cache(maxsize=1)
def _load_epss_high() -> dict[str, float]:
    """EPSS score ≥ 0.5인 CVE만 메모리에 유지."""
    epss_file = _THREAT_DIR / "epss" / "epss_scores.csv"
    if not epss_file.exists():
        logger.warning("threat_intel: EPSS 파일 없음 — %s", epss_file)
        return {}
    result: dict[str, float] = {}
    with epss_file.open(encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or stripped.startswith("cve"):
                continue
            parts = stripped.split(",")
            if len(parts) < 2:
                continue
            try:
                score = float(parts[1])
                if score >= 0.5:
                    result[parts[0]] = score
            except ValueError:
                pass
    logger.info("threat_intel: EPSS high-risk %d건 로드 완료 (≥0.5)", len(result))
    return result


def enrich_alarm(verdict: str, rows: list[dict], issues: list[dict]) -> dict | None:
    """NMS 알람 판정 결과에 위협 인텔리전스 컨텍스트를 추가한다.

    CRIT/WARN 이고 위협 패턴이 감지될 때만 dict를 반환.
    OK 판정 또는 위협 패턴 없음 → None.
    """
    if verdict not in ("CRIT", "WARN") or not rows:
        return None

    try:
        kev = _load_kev()
        epss_high = _load_epss_high()
    except Exception:
        logger.exception("threat_intel: 데이터 로드 실패 — enrichment 생략")
        return None

    threat: dict = {
        "pattern": None,
        "tactics": [],
        "relevant_kev_count": 0,
        "relevant_kev_sample": [],
        "high_epss_kev": [],
    }

    # --- 패턴: 다중 장비 동시 L1 장애 ---
    l1_devices = {
        str(r.get("MCH_NM") or r.get("MCH_IP") or r.get("MCH_ID", "?"))
        for r in rows if r.get("EVENT_LEVEL") == 1
    }
    if len(l1_devices) >= 3:
        threat["pattern"] = "multi_device_simultaneous"
        threat["tactics"] = ["TA0040 Impact", "T1498 Network DoS", "T1499 Endpoint DoS"]

    # --- 최근 90일 네트워크 장비 CISA KEV ---
    cutoff = (date.today() - timedelta(days=90)).isoformat()
    kev_cve_ids: set[str] = {v["cveID"] for v in kev}
    net_kev = [
        v for v in kev
        if v.get("dateAdded", "") >= cutoff
        and any(nv in v.get("vendorProject", "").lower() for nv in _NET_VENDORS)
    ]

    if net_kev:
        threat["relevant_kev_count"] = len(net_kev)
        threat["relevant_kev_sample"] = [
            {
                "cve": v["cveID"],
                "vendor": v.get("vendorProject", ""),
                "product": v.get("product", ""),
                "added": v.get("dateAdded", ""),
            }
            for v in sorted(net_kev, key=lambda x: x.get("dateAdded", ""), reverse=True)[:3]
        ]

    # --- EPSS ≥ 0.7 이면서 KEV에도 등재된 CVE (가장 위험) ---
    high_risk = sorted(
        [
            {"cve": cve, "epss": round(score, 3)}
            for cve, score in epss_high.items()
            if score >= 0.7 and cve in kev_cve_ids
        ],
        key=lambda x: -x["epss"],
    )[:3]
    if high_risk:
        threat["high_epss_kev"] = high_risk

    # 유의미한 컨텍스트가 없으면 None 반환
    if not threat["pattern"] and not threat["relevant_kev_count"]:
        return None

    return threat
