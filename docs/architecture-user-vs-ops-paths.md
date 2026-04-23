# User-facing UI vs Hive (operations) — traffic split

This document fixes the product shape: **simple answers for users**, **Hive for reliability and evolution in the background** — not “everyone uses the Hive dashboard.”

## Two layers

| Layer | Who | What they use | What they see |
|-------|-----|-----------------|----------------|
| **User / operator chat** | End users, NOC on a simple screen | `web_nat_chat` or your own portal → **NAT** (`nat serve`, OpenAI-compatible HTTP) | Final reply + loading state only — **no** Queen reasoning chain, **no** Hive graph steps |
| **Operations / harness** | Platform team, automation | **Hive** (`hive open`, APIs, webhooks, jobs) | Full traces, retries, evolution — **optional** for staff only |

Hive’s value (self-healing, checkpoints, long-running agents) applies to the **second row**. It does **not** require exposing Hive’s UI to the first row.

## Traffic routing (summary table)

| Trigger | Preferred path | Why |
|---------|----------------|-----|
| Human types a question in **web_nat-chat** (or your web) | **NAT only** — `POST …/v1/chat/completions` | Lowest latency, simplest contract, one surface for “answer only.” |
| **NC_NOTI** (or gateway) sends an alarm / needs **orchestrated** message flow | **Hive** (webhook → graph → NAT tool via MCP or HTTP) | Policy, retries, HITL, correlation with NC_NOTI contract (`docs/nc-noti-gateway-integration.md`). |
| **Scheduled / batch** report (e.g. daily summary) | **Hive** (timer / job entry) | Long-running, audit, cost caps — harness features. |
| **Developer / debugging** an agent | **Hive UI** (`hive open`) | Design graphs, inspect runs — **not** an end-user channel. |

## What to build (incremental)

1. **Keep** `web_nat_chat` (or replace with your portal) as the **default user path** → NAT base URL only.
2. **Do not** require users to open port 8787 or see Queen step-by-step.
3. **Implement** NC_NOTI → Hive entry when you wire production (`docs/nc-noti-gateway-integration.md`, `docs/hive-nat-integration-roadmap.md` Phase 3–4).
4. **Use** Hive dashboard and logs when you need **evidence** for failures and graph changes.

## Related docs

- `docs/hive-nat-option2-analysis-and-claude-setup.md` — layer split (Hive vs NAT).
- `docs/nc-noti-gateway-integration.md` — C++ / webhook contract.
- `docs/contracts/hive-nat-v1.md` — when Hive (or a bridge) talks to NAT.
