"""모든 테스트에 공통으로 적용하는 설정."""

import pytest


@pytest.fixture(autouse=True)
def _no_external_jev(monkeypatch):
    """개발 PC 의 `.env` 에 TypeSafe Jev 키가 있어도 테스트는 외부로 요청하지 않는다 (analyze 는 로컬 규칙·모델로 판단).

    환경 변수로 막으므로 시뮬레이터처럼 별도 프로세스로 띄우는 실행에도 적용된다.
    Jev 경로는 tests/test_analyze.py 가 가짜 응답으로 켜서 시험한다.
    """
    monkeypatch.setenv("CLEAN_CHAT_ANALYZE_BACKEND", "local")
