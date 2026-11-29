"""첫 실행 준비: 내 소환사명과 Gemini · TypeSafe Jev API 키가 준비됐는지 확인한다 (화면은 ui/setup.py).

- Gemini API 키: 순화(rewrite)·고소장 초안(report)에 쓴다. 없으면 순화 결과가 비어 피드백까지 숨겨진다.
- TypeSafe Jev API 키: analyze 가 채팅의 등급(L0~L3)·유형과 게임 종료 후 신고·고소를 판단하는 데 쓴다.
  Jev 가 실패하거나 늦으면 규칙(사전)만으로 판단한다. 로컬 분류 모델은 앱에 넣지도 받지도 않는다.
- 내 소환사명은 Qt 설정에 저장하므로 ui/setup.py · ui/app.py 가 확인한다.
"""

from __future__ import annotations

import os

from clean_chat.core.config import current_jev_key, current_llm_key, settings

SKIP_ENV = "CLEAN_CHAT_SKIP_SETUP"  # 값이 있으면 준비 화면을 건너뛴다 (CI 실행 확인, 자동 테스트용)


def key_ready() -> bool:
    return bool(current_llm_key(settings.llm_env))


def jev_key_ready() -> bool:
    return bool(current_jev_key(settings.llm_env))


def needed() -> bool:
    """준비 화면을 띄워야 하는가: Gemini 나 Jev 키가 없을 때."""
    if os.environ.get(SKIP_ENV):
        return False
    return not key_ready() or not jev_key_ready()


def warm_up_ocr() -> bool:
    """OCR 엔진을 미리 준비한다. 처음이면 OCR 모델(약 18MB)을 여기서 받는다 (게임 중 첫 판독이 늦지 않게).

    작은 빈 이미지를 한 번 읽혀 엔진을 띄운다. 패키지가 없거나 실패하면 False (앱은 계속 돈다).
    """
    try:
        from PIL import Image

        from clean_chat.core.modules import load
        from clean_chat.core.schemas import Frame, Region

        with Image.new("RGB", (320, 64), "black") as image:
            load("ocr")(Frame(id="warm-up", ts=0, image_path="", region=Region(x=0, y=0, w=320, h=64), image=image))
        return True
    except Exception:
        return False


def prepare_models() -> None:
    """앱을 열자마자 백그라운드에서 부른다: OCR 엔진을 미리 준비한다 (분석은 Jev · 규칙이라 불러 둘 모델이 없다)."""
    warm_up_ocr()
