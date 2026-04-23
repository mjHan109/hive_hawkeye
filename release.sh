#!/usr/bin/env bash
# release.sh — 버전 태깅 및 원격 push
#
# 사용법:
#   ./release.sh --version 0.1.0
#   ./release.sh -v 0.1.0
#   ./release.sh 0.1.0
#
# 동작 순서:
#   1. 변경된 파일 스테이징 (민감 파일 제외)
#   2. 릴리스 커밋 생성
#   3. 어노테이트 태그 생성 (v{VERSION})
#   4. 브랜치 + 태그 push → gitea

set -euo pipefail

# ── 색상 출력 헬퍼 ──────────────────────────────────────────────────
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
info()  { echo -e "${GREEN}[release]${NC} $*"; }
warn()  { echo -e "${YELLOW}[warn]${NC}   $*"; }
error() { echo -e "${RED}[error]${NC}  $*" >&2; exit 1; }

# ── 인수 파싱 ──────────────────────────────────────────────────────
VERSION=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --version|-v) VERSION="$2"; shift 2 ;;
    --*)          error "알 수 없는 옵션: $1" ;;
    *)            VERSION="$1"; shift ;;
  esac
done

[[ -z "$VERSION" ]] && error "버전을 지정하세요.  예: ./release.sh --version 0.1.0"

# semver 간단 검증 (숫자.숫자.숫자)
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] \
  || error "버전 형식이 올바르지 않습니다: '$VERSION'  (예: 1.2.3)"

TAG="v${VERSION}"

# ── 저장소 루트로 이동 ─────────────────────────────────────────────
REPO_ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
cd "$REPO_ROOT"

info "저장소: $REPO_ROOT"
info "릴리스 버전: $TAG"

# ── 태그 중복 확인 ──────────────────────────────────────────────────
if git tag -l | grep -qx "$TAG"; then
  error "태그 '$TAG' 이(가) 이미 존재합니다."
fi

# ── 브랜치 확인 ────────────────────────────────────────────────────
BRANCH="$(git rev-parse --abbrev-ref HEAD)"
info "현재 브랜치: $BRANCH"
[[ "$BRANCH" == "main" || "$BRANCH" == "master" ]] \
  || warn "main/master 브랜치가 아닌 '$BRANCH' 에서 릴리스합니다."

# ── 스테이징 (민감 파일 제외) ─────────────────────────────────────
info "변경 파일 스테이징 중..."

# 추적 중인 파일(수정·삭제) 스테이징
git add -u

# 신규(untracked) 파일 중 커밋 대상 명시적 추가
NEW_PATTERNS=(
  "README.md"
  "release.sh"
  ".gitignore"
  "prompts/"
  "docs/"
  "workflows/nms_alarm_query/configs/"
  "workflows/nms_alarm_query/scripts/"
  "workflows/web_nat_chat/src/"
  "workflows/web_nat_chat/static/"
  "gateway/"
  "integrations/"
)
for pat in "${NEW_PATTERNS[@]}"; do
  if git ls-files --others --exclude-standard "$pat" | grep -q .; then
    git add "$pat"
  elif [[ -e "$pat" ]] && ! git diff --cached --name-only | grep -q "${pat%/}"; then
    git add "$pat" 2>/dev/null || true
  fi
done

# 민감 파일이 실수로 스테이징되면 제거
SENSITIVE_PATTERNS=(".env" "*.pem" "*.key" "*secret*" "*credentials*" "nat-traces.jsonl" "data/")
for pat in "${SENSITIVE_PATTERNS[@]}"; do
  # shellcheck disable=SC2046
  staged=$(git diff --cached --name-only | grep -E "${pat//\*/.*}" 2>/dev/null || true)
  if [[ -n "$staged" ]]; then
    warn "민감 파일 스테이징 제거: $staged"
    git restore --staged $staged
  fi
done

# ── 스테이징 결과 확인 ────────────────────────────────────────────
STAGED="$(git diff --cached --stat)"
if [[ -z "$STAGED" ]]; then
  warn "스테이징된 변경 사항이 없습니다. 태그만 생성합니다."
else
  echo ""
  echo "$STAGED"
  echo ""
fi

# ── 커밋 ─────────────────────────────────────────────────────────
if [[ -n "$STAGED" ]]; then
  COMMIT_MSG="릴리스 ${TAG}: 협소 태스크 NAT 설정, SLM 데이터 파이프라인, README 추가

- 협소 태스크 NAT 설정 (query/log/anomaly.yml) — 시스템 프롬프트 6배 절감
- 전용 지침 파일 (nms_query/log/anomaly_instructions.md)
- SLM 데이터 파이프라인 (normalize_traces.py, label_events.py)
- 프로젝트 README.md 작성
- .gitignore: NAT traces·data 디렉토리 추가

Co-Authored-By: Claude <noreply@anthropic.com>"

  git commit -m "$COMMIT_MSG"
  info "커밋 완료: $(git rev-parse --short HEAD)"
fi

# ── 어노테이트 태그 생성 ──────────────────────────────────────────
TAG_MSG="NMS Alarm Intelligence ${TAG}

협소 태스크 NAT 분리 및 SLM 데이터 파이프라인 초기 릴리스."

git tag -a "$TAG" -m "$TAG_MSG"
info "태그 생성: $TAG"

# ── 원격 확인 ────────────────────────────────────────────────────
REMOTE="gitea"
if ! git remote | grep -qx "$REMOTE"; then
  REMOTE="origin"
  warn "'gitea' 리모트 없음. 'origin' 으로 대체합니다."
fi

# ── gitea 토큰 인증 (.env 에서 GITEA_API_TOKEN 로드) ─────────────
GITEA_API_TOKEN="${GITEA_API_TOKEN:-}"
ENV_FILE="$REPO_ROOT/workflows/nms_alarm_query/.env"
if [[ -z "$GITEA_API_TOKEN" && -f "$ENV_FILE" ]]; then
  GITEA_API_TOKEN="$(grep -E '^GITEA_API_TOKEN=' "$ENV_FILE" | cut -d'=' -f2- | tr -d '"' | tr -d "'" | tr -d ' ' | tr -d '\r')"
fi

PUSH_REMOTE="$REMOTE"
if [[ "$REMOTE" == "gitea" && -n "$GITEA_API_TOKEN" ]]; then
  GITEA_URL="$(git remote get-url gitea)"
  # http(s)://host/path → http(s)://token@host/path
  GITEA_AUTH_URL="$(echo "$GITEA_URL" | sed -E "s|^(https?://)|\1admin_hmj:${GITEA_API_TOKEN}@|")"
  # 임시 리모트로 push (토큰이 git config에 저장되지 않음)
  PUSH_REMOTE="$GITEA_AUTH_URL"
  info "리모트: gitea (토큰 인증)"
else
  info "리모트: $REMOTE ($(git remote get-url "$REMOTE"))"
fi

# ── push ─────────────────────────────────────────────────────────
info "브랜치 push 중: $BRANCH → $REMOTE"
git push "$PUSH_REMOTE" "$BRANCH"

info "태그 push 중: $TAG → $REMOTE"
git push "$PUSH_REMOTE" "$TAG"

echo ""
info "릴리스 완료: ${TAG}"
echo "  브랜치: $BRANCH"
echo "  태그:   $TAG"
echo "  리모트: $(git remote get-url "$REMOTE")"
