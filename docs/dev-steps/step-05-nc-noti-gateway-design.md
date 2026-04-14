# Step 05: NC_NOTI / gateway integration design (CLAUDE Step 4)

## Scope

- Document how **NC_NOTI (C++)** and **Teams/Web** connect to **Hive** and **NAT** under option 2, aligned with existing NeMo API spec and fallback rules.
- No production routing or firewall changes in this step.

## Changes

- Added `docs/nc-noti-gateway-integration.md` — webhook vs chat entrypoints, payload/response mapping, NFRs (timeout, auth, observability), implementation checklist, non-goals.
- Cross-links to `04-API-스펙-및-폴백.md`, `docs/contracts/hive-nat-v1.md`, `hive/examples/templates/nms_alarm_agent/`.

## Verification

- Reviewer walkthrough: alarm path reads end-to-end on paper (C++ → Hive → NAT → message).
- Conflicts checked: `msg_length_limit` and fallback ownership remain C++-side per API doc.

## Next step (CLAUDE Step 5 — integration testing & hardening)

- Execute scenarios in `docs/hive-nat-integration-roadmap.md` Phase 3 (stub webhook) + failure cases (NAT 5xx, timeout, empty LLM).
- Add correlation IDs in logs; document cost/LLM budget if Hive exposes them.
