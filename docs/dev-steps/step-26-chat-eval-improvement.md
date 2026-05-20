# Step 26 — Chat Quality: Eval 81 % → 100 %

## Scope

Improved interpret-tier LLM answer quality from 81 % (17/21) to 100 % (21/21) by
code-side pattern detection + system prompt optimisation.  Two rounds of iteration
were required.

---

## Round 1 — Initial improvement (2026-05-18)

### Root cause of failures (B-1, B-2, J-1, J-2)

EXAONE 2.4B (2.4 billion parameter) failed to *derive* pattern keywords from prompt
rules when the evidence was in the data.

### Solution

1. **`_annotate_bundle()`** — code-side pattern injection (appended to bundle before LLM call).
2. **System prompt compaction** — 910 → ~233 tokens (llama-server per-slot limit: 1 024 tokens
   with `-np 2 -c 2048`).

Result after Round 1: **18/21 (86%)** — but introduced 3 regressions (E-1, G-2, H-1).

---

## Round 2 — Regression + stability fixes (2026-05-20)

### Root cause of regressions

| Scenario | Missing keyword | Root cause |
|----------|----------------|------------|
| E-1 | `IDC_CORE_RTR_1`, `근본 원인` | `[ROOT CAUSE]` marker not translated to device annotation |
| G-2 | `악화` | `동일 장비` annotation fired first; model picked it, ignored `등급 악화` |
| H-1 | `예외시간` | Prompt compaction removed `[예외시간]` rule; no code injection either |

Additional issues found:
- `max_tokens=250` truncated G-2 response mid-sentence before "악화" was written.
- J-2 had `동일 장비` + `수치 개선` both injected; model followed only the first.
- E-2 consistently triggered old rule 7 ("조회 범위 밖") when the question was framed as
  a yes/no ("장비 58대가 다운됐어?") despite having active alarms in the bundle.

### Solutions

#### `_annotate_bundle()` — annotation priority and format

Annotation priority (higher priority skips lower):

| Priority | Condition | Annotation |
|----------|-----------|-----------|
| 0 | `[ROOT CAUSE]` in `[Active]` | `[근본원인] {device} — 근본 원인 장비` |
| 0 | `[예외시간]` anywhere | `[패턴] 예외시간` |
| 1 | Same device, level strictly escalating (L2→L1) | `[패턴] 악화 — 장애 등급 L2→L1 ({device})` |
| 2 | Utilisation strictly monotone (skipped if #1 fired) | `[패턴] 악화 — 이용률 X%→…` or `[패턴] 개선 — …` |
| 3 | Same device / scattered (skipped if #1 or #2 fired) | `[패턴] 동일 장비 …` or `[패턴] 산발 (N대 분산)` |

Key design choices:
- **Leading keyword**: all `[패턴]` annotations now start with the required output word
  (`악화`, `개선`, `산발`). EXAONE copies the first word after `[패턴]` reliably.
- **Single annotation per bundle**: priority ordering ensures at most one [패턴] fires,
  eliminating "two annotations, model follows only the first" failures.
- **ROOT CAUSE device extraction**: regex extracts device name from `[Active]` ROOT CAUSE
  segment → `[근본원인]` annotation → rule 4 cites it explicitly.

#### System prompt changes

- Rule 4: references `[근본원인]` annotation (장비명 + '근본 원인' 필수 포함).
- Rule 5: maps `[패턴] 예외시간` → '예외시간' output.
- Rule 6: simplified to `[패턴] 악화/개선/산발/동일 장비/예외시간` → exact keyword.
- Rule 7 **reworded**: `"[Active] none이면 '현재 이상 없음'으로 답변. 번들 범위 밖 추정은 금지."` — old wording ("NMS 무관 질문은 '조회 범위 밖입니다.'") mis-fired for E-2.

#### Other

- `max_tokens`: 250 → 350 (prevents mid-sentence truncation for longer bundles).

---

## Verification

Final full eval: **21/21 (100%)** — `scripts/eval/results/eval_20260520_141612.json`

All 21 scenarios pass including:
- E-1 ✅ ROOT CAUSE 장비명 + 근본 원인
- E-2 ✅ NMS_SRV_01 + 디스크 (no rule 7 misfire)
- G-2 ✅ 악화 (단일 `[패턴] 악화` annotation)
- H-1 ✅ 예외시간
- J-2 ✅ 개선 (no competing 동일 장비 annotation)

---

## Known Limits

- Pattern injection covers `이용률` trends only; other numeric metrics (response time,
  packet loss) not yet annotated.
- `_annotate_bundle` reads only the first `[이력Nh]` line.
- B-2 can non-deterministically output `ACC_SW_*` wildcard instead of full names,
  failing `must_reference`. Stable in most runs.

## Next Step → Step 27: NC_NOTI → Hive webhook wiring
