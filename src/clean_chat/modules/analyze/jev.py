"""TypeSafe Jev(의사 결정 모델) 호출 — 표준 라이브러리로 공식 API(`POST /v1/systemone`)를 직접 부른다.

Jev 는 글을 쓰지 않고, 상태(state)와 유형이 정해진 질문들(questions)을 받아 **확률**로 답한다.
    질문 유형  noul   예/아니오 → {"type": "noul", "noul": 0.97}                       (예일 확률)
              choice 목록에서 하나 → {"choice": "billing", "confidence", "probabilities"}
              score  순서 있는 기준표(2~10단계, 낮은 것부터) → {"score": 1.6, "confidence", "legend", "probabilities"}
    공식 문서: https://docs.typesafe.ai/api · https://docs.typesafe.ai/models

키: 환경 변수 `TYPESAFE_API_KEY`, 없으면 `.env`(개발 중에는 레포 루트, 설치한 앱은 사용자 데이터 폴더)의 같은 이름.
키는 헤더로만 보내고 주소·로그·예외 메시지에 넣지 않는다. 재시도는 하지 않는다 (실시간 필터는 기다리지 않고 로컬로 넘어간다).

    CLEAN_CHAT_ANALYZE_BACKEND=local   Jev 를 쓰지 않는다 (키가 있어도 규칙 + 자체 모델)
    CLEAN_CHAT_JEV_MODEL               모델 이름 (기본 jev-1.14.0 — 기준값이 바뀌지 않게 버전을 고정)
"""

from __future__ import annotations

import json
import os
import ssl
import urllib.error
import urllib.request
from typing import Any

from clean_chat.core.config import JEV_KEY, USER_ENV, current_jev_key

URL = "https://api.typesafe.ai/v1/systemone"
DEFAULT_MODEL = "jev-1.14.0"
KEY_VAR = JEV_KEY  # "TYPESAFE_API_KEY" — 앱의 준비·설정 화면이 `.env` 에 저장한다 (core/config.py)
BACKEND_VAR = "CLEAN_CHAT_ANALYZE_BACKEND"
MODEL_VAR = "CLEAN_CHAT_JEV_MODEL"
MAX_RESPONSE_BYTES = 1 << 20
# 기본 한도는 "state + 질문 하나" 32k 토큰 · 요청 전체 64k 토큰이다. 규칙·예시를 모두 넣으면 이를 넘으므로
# 긴 문맥 헤더(262k 토큰, 더 느리고 덜 정확할 수 있음)를 붙인다. 한국어는 1자 ≈ 1토큰으로 보수적으로 잡는다.
LONG_CONTEXT_CHARS = 30_000
LONG_CONTEXT_HEADER = "TypeSafe-Danger-Zone-Long-Context"


class JevError(Exception):
    """HTTP 오류나 응답 형식 오류. 응답 본문(입력 원문이 들어 있을 수 있음)과 키는 넣지 않는다."""

    def __init__(self, status_code: int | None, reason: str = "") -> None:
        super().__init__(f"Jev HTTP {status_code} {reason}".strip())
        self.status_code = status_code


def api_key() -> str:
    """지금 적용되는 키. 환경 변수가 `.env` 보다 우선한다. 없으면 빈 문자열."""
    return current_jev_key(USER_ENV)


def enabled() -> bool:
    """Jev 를 쓸 수 있는가: 키가 있고, 로컬만 쓰라는 설정이 없을 때."""
    return os.environ.get(BACKEND_VAR, "").strip().lower() != "local" and bool(api_key())


def model_name() -> str:
    return os.environ.get(MODEL_VAR, "").strip() or DEFAULT_MODEL


def request_body(state: Any, questions: dict[str, dict[str, Any]], model: str | None = None) -> dict[str, Any]:
    if not questions:
        raise ValueError("질문이 1개 이상 필요합니다")
    return {"model": model or model_name(), "state": state, "questions": questions}


def decide(
    state: Any, questions: dict[str, dict[str, Any]], timeout: float, model: str | None = None
) -> dict[str, dict[str, Any]]:
    """한 번 호출해 질문 이름 → 답(dict) 을 돌려준다. 네트워크 오류는 그대로, HTTP·형식 오류는 JevError 로 올린다."""
    key = api_key()
    if not key:
        raise JevError(None, f"키 없음 ({KEY_VAR})")
    data = json.dumps(request_body(state, questions, model), ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
    if len(data) > LONG_CONTEXT_CHARS:
        headers[LONG_CONTEXT_HEADER] = "true"
    request = urllib.request.Request(URL, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=_ssl_context()) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:
        raise JevError(error.code, str(error.reason or "")) from None
    if len(raw) > MAX_RESPONSE_BYTES:
        raise JevError(None, "응답이 너무 큼")
    return parse_answers(json.loads(raw), questions)


def parse_answers(data: dict[str, Any], questions: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """응답에서 answers 를 꺼내고, 물은 질문마다 같은 유형의 답이 왔는지 확인한다."""
    answers = data.get("answers")
    if not isinstance(answers, dict):
        raise JevError(None, "answers 없음")
    for name, question in questions.items():
        answer = answers.get(name)
        if not isinstance(answer, dict) or answer.get("type") != question["type"]:
            raise JevError(None, f"질문 {name!r} 의 답이 없거나 유형이 다름")
    return answers


def level_probabilities(answer: dict[str, Any], levels: int) -> list[float]:
    """score 답 → 단계별 확률 [P(0), P(1), …]. probabilities 가 없으면 score 를 반올림한 단계에 1.0."""
    probs = answer.get("probabilities") or {}
    if probs:
        return [float(probs.get(str(i), 0.0)) for i in range(levels)]
    out = [0.0] * levels
    out[min(levels - 1, max(0, round(float(answer.get("score", 0.0)))))] = 1.0
    return out


def _ssl_context() -> ssl.SSLContext:
    # 설치한 앱(PyInstaller)은 파이썬 빌드 때의 인증서 경로가 없을 수 있다. certifi 가 있으면 그 인증서 묶음을 쓴다.
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()
