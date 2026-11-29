"""설정값 모음. 하드코딩 대신 여기서 가져다 씁니다."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping, MutableMapping
from contextlib import suppress
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[3]))
STORE = ROOT / ".clean-chat"
if getattr(sys, "frozen", False):
    if sys.platform == "darwin":
        STORE = Path.home() / "Library" / "Application Support" / "Clean Chat"
    else:
        STORE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Clean Chat"
DATA = ROOT / "data"
FIXTURES = ROOT / "fixtures"
LLM_ENV_KEYS = ("LLM_BACKEND", "LLM_MODEL", "LLM_API_KEY", "GEMINI_API_KEY")  # Gemini (rewrite·report)
JEV_KEY = "TYPESAFE_API_KEY"  # TypeSafe Jev (analyze 등급 판단)
USER_ENV_KEYS = (*LLM_ENV_KEYS, JEV_KEY)
# LLM 설정 파일: 빌드된 앱은 레포 루트가 없으므로 사용자 데이터 폴더, 개발 중에는 레포 루트의 .env
USER_ENV = STORE / ".env" if getattr(sys, "frozen", False) else ROOT / ".env"
# analyze 모델 가중치: 빌드된 앱은 첫 실행 때 사용자 데이터 폴더에 받는다 (개발 중에는 레포의 models/).
MODELS_DIR = STORE / "models" if getattr(sys, "frozen", False) else ROOT / "models"


def read_user_env(path: Path) -> dict[str, str]:
    """.env에서 앱 설정 키(Gemini·Jev)만 읽는다. 다른 줄과 빈 값은 무시한다."""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError):
        return {}
    values: dict[str, str] = {}
    for line in lines:
        key, sep, value = line.strip().removeprefix("export ").partition("=")
        key, value = key.strip(), value.split(" #", 1)[0].strip().strip("'\"")
        if sep and key in USER_ENV_KEYS and value:
            values[key] = value
    return values


def load_user_env(path: Path, environ: MutableMapping[str, str] | None = None) -> None:
    """.env의 LLM 설정을 환경 변수로 올린다. 이미 설정된 환경 변수가 우선이다."""
    environ = os.environ if environ is None else environ
    for key, value in read_user_env(path).items():
        environ.setdefault(key, value)


def current_llm_key(path: Path, environ: Mapping[str, str] | None = None) -> str:
    """지금 적용되는 Gemini API 키. 환경 변수가 있으면 파일보다 우선한다. 모델은 각 모듈이 정한다."""
    environ = os.environ if environ is None else environ
    values = read_user_env(path) | {key: environ[key] for key in USER_ENV_KEYS if environ.get(key)}
    return values.get("GEMINI_API_KEY") or values.get("LLM_API_KEY", "")


DEFAULT_NAME = "나"  # 내 소환사명을 입력하지 않았을 때의 기본값 (이 값이면 실제 게임에서 나를 찾지 못한다)


def clean_name(raw: str) -> str:
    """입력한 소환사명 → 채팅에 보이는 이름. Riot ID 의 `#태그` 는 뗀다. 예) ` 밤하늘별#KR1 ` → `밤하늘별`"""
    return " ".join(raw.split("#", 1)[0].split())


def name_ready(name: str) -> bool:
    """실제 게임에서 나를 찾을 수 있는 이름인가 (비어 있거나 기본값 "나" 가 아님)."""
    return bool(name) and name != DEFAULT_NAME


def current_jev_key(path: Path, environ: Mapping[str, str] | None = None) -> str:
    """지금 적용되는 TypeSafe Jev API 키. 환경 변수가 있으면 파일보다 우선한다."""
    environ = os.environ if environ is None else environ
    return (environ.get(JEV_KEY) or "").strip() or read_user_env(path).get(JEV_KEY, "")


def save_jev_key(api_key: str, path: Path, environ: MutableMapping[str, str] | None = None) -> None:
    """준비·설정 화면에서 입력한 Jev 키를 .env에 쓰고 실행 중인 앱에 바로 적용한다. Gemini 키 줄은 그대로 둔다."""
    environ = os.environ if environ is None else environ
    api_key = _checked_key(api_key)
    _write_user_env(path, {JEV_KEY: api_key}, (JEV_KEY,))
    environ[JEV_KEY] = api_key


def clear_jev_key(path: Path, environ: MutableMapping[str, str] | None = None) -> None:
    """.env와 실행 중인 앱에서 Jev 키를 지운다. 이후 analyze 는 로컬 규칙 + 모델로 판단한다."""
    environ = os.environ if environ is None else environ
    _write_user_env(path, {}, (JEV_KEY,))
    environ.pop(JEV_KEY, None)


def _checked_key(api_key: str) -> str:
    api_key = api_key.strip()
    if not api_key:
        raise ValueError("API 키를 입력하세요.")
    if any(ch.isspace() or ch in "'\"#" for ch in api_key):
        raise ValueError("API 키에는 공백, 따옴표, #을 넣을 수 없습니다.")
    return api_key


def save_llm_settings(api_key: str, path: Path, environ: MutableMapping[str, str] | None = None) -> None:
    """설정 화면에서 입력한 API 키를 .env에 쓰고 실행 중인 앱에 바로 적용한다. 모델은 rewrite·report가 정한다."""
    environ = os.environ if environ is None else environ
    api_key = _checked_key(api_key)
    values = {"LLM_BACKEND": "api", "LLM_API_KEY": api_key}
    _write_user_env(path, values, LLM_ENV_KEYS)
    environ.update(values)
    environ["GEMINI_API_KEY"] = api_key  # rewrite는 GEMINI_API_KEY를 먼저 본다


def clear_llm_settings(path: Path, environ: MutableMapping[str, str] | None = None) -> None:
    """.env와 실행 중인 앱에서 LLM(Gemini) 설정을 지운다. 이후에는 로컬 규칙만 쓴다. Jev 키는 그대로 둔다."""
    environ = os.environ if environ is None else environ
    _write_user_env(path, {}, LLM_ENV_KEYS)
    for key in LLM_ENV_KEYS:
        environ.pop(key, None)


def _write_user_env(path: Path, values: dict[str, str], keys: tuple[str, ...]) -> None:
    """keys 에 든 줄만 values 로 바꾸고 다른 줄은 그대로 둔다. 본인 계정만 읽을 수 있게 저장한다."""
    try:
        old = path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        old = []
    keep = [line for line in old if line.strip().removeprefix("export ").partition("=")[0].strip() not in keys]
    lines = keep + [f"{key}={value}" for key, value in values.items()]
    if not any(line.strip() for line in lines):
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")
    os.replace(temp, path)
    with suppress(OSError):
        os.chmod(path, 0o600)


if getattr(sys, "frozen", False):
    load_user_env(USER_ENV)
    # 설치 폴더는 읽기 전용일 수 있어, analyze 가 모델을 사용자 데이터 폴더에서 찾게 한다.
    os.environ.setdefault("CLEAN_CHAT_ANALYZE_MODEL", str(MODELS_DIR / "analyze-classifier"))
    os.environ.setdefault("CLEAN_CHAT_JUDGE_MODEL", str(MODELS_DIR / "analyze-judge"))


class Settings(BaseModel):
    my_name: str = DEFAULT_NAME  # 내 소환사명 (첫 실행 준비 화면·클라이언트 설정에서 입력)
    filter_strength: Literal["low", "normal", "high"] = "normal"
    llm_backend: str = "none"  # rewrite/report 모듈용: "local" | "api" (OPEN-04)
    store_dir: Path = STORE  # 처리 내역 로컬 저장 (git 제외)
    sessions_dir: Path = STORE / "sessions"  # 게임 세션 기록 <id>.jsonl (git 제외)
    complaint_output_dir: str = str(STORE / "complaints") if getattr(sys, "frozen", False) else ".clean-chat/complaints"
    phase_poll_sec: float = 1.5  # 🪟 LCU 게임 단계 확인 주기 (1~2초)
    idle_grace_sec: float = 10.0  # 게임 중 '대기' 보고가 이만큼 계속돼야 게임 종료로 봄 (재접속 대비, OPEN-12)
    capture_interval_sec: float = 1.0  # 채팅 영역을 확인하는 주기. 글자가 바뀐 화면만 OCR 로 보낸다.
    # 글자 변화 감지가 새 채팅을 놓쳤을 때를 대비해, 글자가 보이는 동안은 이 시간마다 다시 읽는다 (빈 화면은 3배 느리게).
    # 캡처 주기와 같게 두면 채팅이 보이는 동안 매번 읽는다 → 새 채팅이 늦어도 캡처 주기 안에 잡힌다.
    capture_recheck_sec: float = 1.0
    uploads_dir: Path = STORE / "uploads"  # 시뮬레이터에 첨부한 이미지 (git 제외)
    llm_env: Path = USER_ENV  # 설정 화면에서 입력한 Gemini · TypeSafe Jev API 키를 저장하는 .env
    sim_timeout_sec: float = 120.0  # 시뮬레이터에서 모듈 1번 실행 제한 시간 (모델 로딩 포함)


settings = Settings()


def resolve_repo_path(path: str | Path) -> Path:
    """상대 경로는 레포 루트(ROOT) 기준으로 푼다. 실행한 폴더(CWD)와 상관없이 같은 곳에 저장되게.

    예) ".clean-chat/complaints" → <레포>/.clean-chat/complaints, 절대 경로는 그대로
    """
    p = Path(path)
    return p if p.is_absolute() else ROOT / p
