# Step 25 — Alarms API: Real NMS Data Connection

## Scope

Connected the `/api/v1/alarms` backend endpoint to the real NMS database and wired the
frontend AlarmsPage to consume live data with a demo-store fallback.

## Design / Code Changes

### Backend — `workflows/web_nat_chat/src/web_nat_chat/app.py`

- **`_query_alarms_sync()`** completely rewritten after discovering `EVENT_STATE` schema via
  `DESCRIBE NMC_DB.EVENT_STATE`.  
- Column errors fixed: removed non-existent `es.OCCUR_DT` and `es.OPER_ID`; used
  `FIRST_OCCUR_DT` / `LAST_OCCUR_DT` instead.
- Final SQL joins `NMC_DB.EVENT_STATE` with `NMS_DB.EVENT_CD_INFO`, `EVENT_TYPE_INFO`, and
  `V_MCH_INFO` to return enriched alarm rows.
- `status` hardcoded to `"active"` (no acknowledgment column in `EVENT_STATE`).
- `handle_alarms` route: `GET /api/v1/alarms?limit=N`.

### Frontend — `hawkeye/frontend/mockup/src/pages/alarms/AlarmsPage.tsx`

- Added `useEffect` / `useState` + `useCallback` for real-data fetch.
- Demo store alarms renamed to `demoAlarms`; real data stored in `realAlarms`.
- Fallback pattern: `const alarms = realAlarms ?? demoAlarms;`
- `handleRefresh` triggers re-fetch from `/api/v1/alarms?limit=200`.

## Verification

- Manual: loaded `/alarms` in browser → real NMS alarms displayed (L1/L2 entries with
  device names, IPs, event codes).
- Fallback confirmed: with backend down, demo-store alarms render as before.

## Known Limits

- No ACK state mapping — all alarms show `status: "active"`.
- EVENT_STATE schema has no `OPER_ID`; operator field omitted.
- Limit fixed at 200 rows on the frontend fetch.

## Next Step → Step 26: Chat quality (eval 81 → 90 %)
