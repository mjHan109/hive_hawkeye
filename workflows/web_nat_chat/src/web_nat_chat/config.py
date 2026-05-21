"""환경 변수: NAT URL, 웹 서버 바인드."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

try:
    import yaml
except ImportError:  # pragma: no cover — pyproject 에 pyyaml 고정
    yaml = None  # type: ignore[misc, assignment]

import re as _re


def _expand_shell_var(s: str) -> str:
    """Expand ${VAR:-default} and ${VAR} and $VAR using os.environ."""
    def _sub(m: _re.Match) -> str:
        var, default = m.group(1), m.group(2) or ""
        return os.environ.get(var, default)
    s = _re.sub(r'\$\{(\w+)(?::-(.*?))?\}', _sub, s)
    s = _re.sub(r'\$(\w+)', lambda m: os.environ.get(m.group(1), m.group(0)), s)
    return s


def _load_dotenv_files() -> None:
    """``web-nat-chat`` 를 저장소 어느 경로에서 실행하든 ``workflows/web_nat_chat/.env`` 가 반영되게 한다.

    (기본 ``load_dotenv()`` 는 CWD 전용이라, 루트에서 실행 시 ``WEB_HOST=0.0.0.0`` 이 무시되고
    127.0.0.1 만 열려 다른 PC에서 ``ERR_CONNECTION_REFUSED`` 가 난다.)

    ``config.py`` 위치에서 루트까지 **존재하는 모든** ``.env`` 를 모은 뒤, **패키지에 가까운
    경로가 나중에** 적용되도록 역순으로 ``override=True`` 로 읽는다. 예전에는 **첫** ``.env``
    만 읽고 멈춰 ``src/.env`` 의 ``WEB_HOST=127.0.0.1`` 이 ``workflows/web_nat_chat/.env`` 의
    ``0.0.0.0`` 을 가리는 문제가 있었다.

    ``override=True``: Windows 사용자 환경 변수가 있어도 파일 값이 우선한다.

    실제 TCP 바인드 주소는 ``web_host()`` 가 결정하며 ``WEB_HOST`` 는 **사용하지 않는다**
    (사용자/시스템 환경에 남은 ``WEB_HOST=127.0.0.1`` 때문에 외부 접속이 막히는 것을 방지).
    로컬 루프백만 쓸 때는 ``WEB_BIND_LOCAL_ONLY=1`` 을 설정한다.

    상위에서 ``.env`` 를 못 찾은 경우(예: ``site-packages`` 만 설치): CWD 의 ``.env`` 는
    사용자 환경 변수를 덮어써야 하므로 ``override=True`` 로 읽는다. 레포 ``.env`` 를 이미
    읽었으면 CWD 는 빠진 키만 보충한다(``override=False``).
    """
    here = Path(__file__).resolve().parent
    env_paths: list[Path] = []
    for _ in range(16):
        candidate = here / ".env"
        if candidate.is_file():
            env_paths.append(candidate)
        if here.parent == here:
            break
        here = here.parent
    loaded_from_walk = len(env_paths) > 0
    for p in reversed(env_paths):
        load_dotenv(p, override=True)
    cwd_env = Path.cwd() / ".env"
    if cwd_env.is_file():
        load_dotenv(cwd_env, override=not loaded_from_walk)
    elif not loaded_from_walk:
        load_dotenv()


_load_dotenv_files()


def nat_base_url() -> str:
    """NAT OpenAI 호환 베이스 URL.

    우선순위: ``NAT_BASE_URL`` (전체 URL) > ``NAT_HOST`` + ``NAT_PORT`` (기본 포트 ``8080``,
    ``scripts/start_nat.sh`` 와 동일).
    """
    raw = os.environ.get("NAT_BASE_URL", "").strip()
    if raw:
        return raw.rstrip("/")
    host = os.environ.get("NAT_HOST", "127.0.0.1").strip() or "127.0.0.1"
    port = os.environ.get("NAT_PORT", "8080").strip()
    if not port.isdigit():
        port = "8080"
    return f"http://{host}:{port}"


def nat_chat_path() -> str:
    return os.environ.get("NAT_CHAT_PATH", "/v1/chat/completions")


def nat_chat_temperature() -> float:
    raw = os.environ.get("NAT_CHAT_TEMPERATURE", "0").strip()
    try:
        return float(raw)
    except ValueError:
        return 0.0


def web_host() -> str:
    """웹 서버 listen 주소. 기본은 모든 인터페이스(``0.0.0.0``).

    ``WEB_HOST`` 환경 변수는 **무시**한다. 과거 Windows 사용자 환경에 ``WEB_HOST=127.0.0.1`` 이
    남아 외부에서 접속이 안 되는 문제를 피하기 위함이다.

    이 PC에서만 열려면 ``WEB_BIND_LOCAL_ONLY=1`` (또는 ``true`` / ``yes``).
    """
    v = os.environ.get("WEB_BIND_LOCAL_ONLY", "").strip().lower()
    if v in ("1", "true", "yes", "on"):
        return "127.0.0.1"
    return "0.0.0.0"


def web_port() -> int:
    return int(os.environ.get("WEB_PORT", "8766"))


def error_log_root() -> Path:
    """NAT/채팅 오류 로그 루트. 날짜별 하위 폴더는 app 에서 만든다.

    ``WEB_NAT_CHAT_ERROR_LOG_DIR`` 가 있으면 그 경로, 없으면 현재 작업 디렉터리 아래
    ``logs/web_nat_chat_errors`` .
    """
    raw = os.environ.get("WEB_NAT_CHAT_ERROR_LOG_DIR", "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return (Path.cwd() / "logs" / "web_nat_chat_errors").resolve()


def _candidate_nat_llm_config_paths() -> list[Path]:
    """NAT ``nat serve --config_file ...`` 와 동일한 ``config.yml`` 후보(앞이 우선)."""
    out: list[Path] = []
    raw = os.environ.get("WEB_NAT_LLM_CONFIG_YAML", "").strip()
    if raw:
        out.append(Path(raw).expanduser().resolve())
    cwd = Path.cwd()
    out.append(cwd / "workflows/nms_alarm_query/configs/config.yml")
    here = Path(__file__).resolve().parent
    for _ in range(16):
        out.append(here / "workflows/nms_alarm_query/configs/config.yml")
        if here.parent == here:
            break
        here = here.parent
    seen: set[Path] = set()
    deduped: list[Path] = []
    for p in out:
        rp = p.resolve()
        if rp in seen:
            continue
        seen.add(rp)
        deduped.append(rp)
    return deduped


_yaml_model_cache: tuple[Path, float, str] | None = None


def _model_name_from_nat_workflow_yaml(path: Path) -> str | None:
    """``workflow.llm_name`` → ``llms[이름].model_name``."""
    if yaml is None:
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        data: Any = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    if not isinstance(data, dict):
        return None
    wf = data.get("workflow")
    if not isinstance(wf, dict):
        return None
    llm_key = wf.get("llm_name")
    if not llm_key or not isinstance(llm_key, str):
        return None
    llms = data.get("llms")
    if not isinstance(llms, dict):
        return None
    block = llms.get(llm_key)
    if not isinstance(block, dict):
        return None
    mn = block.get("model_name")
    if mn is None:
        return None
    s = _expand_shell_var(str(mn).strip())
    return s or None


def interpret_cache_ttl() -> int:
    """summary cache 갱신 주기(초). 기본 300초(5분). 최소 60초."""
    raw = os.environ.get("INTERPRET_CACHE_TTL_SECONDS", "300").strip()
    try:
        return max(60, int(raw))
    except ValueError:
        return 300


def llm_base_url() -> str:
    """llama-server 직접 URL (NAT ReAct 우회).

    NAT_OPENAI_BASE_URL 이 설정돼 있으면 그 값 (예: ``http://127.0.0.1:8081/v1``),
    없으면 NAT_HOST:8081/v1 추정값을 반환한다.
    """
    raw = os.environ.get("NAT_OPENAI_BASE_URL", "").strip()
    if raw:
        return raw.rstrip("/")
    host = os.environ.get("NAT_HOST", "127.0.0.1").strip() or "127.0.0.1"
    return f"http://{host}:8081/v1"


def llm_model_name() -> str:
    """해석 티어 LLM 모델명 (llama-server -a 로 지정한 alias)."""
    return os.environ.get("NAT_OPENAI_MODEL", "local-model").strip() or "local-model"


# ── Hybrid LLM endpoints ──────────────────────────────────────────────────────

def phi3_base_url() -> str:
    """phi3 라우터 엔드포인트. PHI3_BASE_URL 미설정 시 analyze_llm_base_url() 과 동일."""
    raw = os.environ.get("PHI3_BASE_URL", "").strip()
    return raw.rstrip("/") if raw else analyze_llm_base_url()


def phi3_model_name() -> str:
    """phi3 모델 alias (llama-server -a 값). 기본 'phi3'."""
    return os.environ.get("PHI3_MODEL", "phi3").strip() or "phi3"


def analyze_llm_base_url() -> str:
    """분석 LLM 엔드포인트 (English 응답). ANALYZE_LLM_BASE_URL 미설정 시 llm_base_url()."""
    raw = os.environ.get("ANALYZE_LLM_BASE_URL", "").strip()
    return raw.rstrip("/") if raw else llm_base_url()


def analyze_llm_model_name() -> str:
    """분석 LLM 모델 alias. ANALYZE_LLM_MODEL 미설정 시 llm_model_name()."""
    raw = os.environ.get("ANALYZE_LLM_MODEL", "").strip()
    return raw or llm_model_name()


def web_chat_display_model() -> str | None:
    """채팅 UI 메타 줄에 쓸 모델 라벨.

    우선순위: ``WEB_CHAT_MODEL_LABEL`` → ``WEB_NAT_LLM_CONFIG_YAML`` 등 후보 YAML 의
    ``workflow.llm_name`` / ``llms.*.model_name`` (파일 mtime 기준 캐시).

    NAT 응답에 실제 모델 id 가 오면 app 에서 그 값이 우선한다.
    """
    explicit = os.environ.get("WEB_CHAT_MODEL_LABEL", "").strip()
    if explicit:
        return explicit
    global _yaml_model_cache
    for path in _candidate_nat_llm_config_paths():
        if not path.is_file():
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if (
            _yaml_model_cache is not None
            and _yaml_model_cache[0] == path
            and _yaml_model_cache[1] == mtime
        ):
            return _yaml_model_cache[2]
        parsed = _model_name_from_nat_workflow_yaml(path)
        if parsed is not None:
            _yaml_model_cache = (path, mtime, parsed)
            return parsed
    return None


def webhook_secret() -> str:
    """웹훅 공유 시크릿 (Bearer 토큰).

    ``WEBHOOK_SECRET`` 환경 변수가 설정되면 webhook 요청의
    ``Authorization: Bearer <token>`` 헤더를 검증한다.
    빈 문자열이면 인증 비활성화 (개발·테스트용).
    """
    return os.environ.get("WEBHOOK_SECRET", "").strip()
