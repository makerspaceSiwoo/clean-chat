"""Engine 이 실제 게임에서 만날 상황에 버티는지 (리뷰 지적 회귀 테스트)."""

import threading

from clean_chat.core.engine import Engine
from clean_chat.core.pipeline import Pipelines, SentLog
from clean_chat.core.schemas import GamePhase, Player, PostGameResult
from clean_chat.core.sources import DemoLineSource
from clean_chat.session.fake import FakePhaseDetector
from helpers import SCENARIO, fixture_modules


def _engine(detector) -> Engine:
    return Engine(Pipelines(fixture_modules()), DemoLineSource(SCENARIO / "lines.jsonl", delay_sec=0), detector)


def test_offline_replay_uses_chat_speakers_even_when_detector_has_player_names(monkeypatch):
    detector = FakePhaseDetector(SCENARIO / "phases.jsonl")
    calls = []
    monkeypatch.setattr(
        detector, "players", lambda: calls.append(True) or [Player(name="달빛고양이#KR1", champion="제드")]
    )
    eng = _engine(detector)
    eng.start(block=True)

    session = eng.repository.load("20251112-125820")
    assert calls == []
    assert [p.name for p in session.players] == ["밤하늘별", "달빛고양이", "불꽃남자", "얼음땡"]
    assert session.incidents[1].msg.speaker == "달빛고양이"


def test_batch_failure_still_emits_result_and_keeps_detecting():
    eng = _engine(FakePhaseDetector(SCENARIO / "phases.jsonl", SCENARIO / "players.jsonl"))

    def broken(_session):
        raise RuntimeError("report 구현 오류")

    eng.batch.run = broken
    results: list[PostGameResult] = []
    eng.on_result(results.append)
    eng.start(block=True)
    assert results == [PostGameResult(session_id="20251112-125820")]  # 빈 결과라도 와야 UI 가 멈추지 않음
    assert eng.phase == GamePhase.POST_GAME
    assert eng.dismiss_result() is True


def test_cannot_dismiss_while_results_are_being_made():
    eng = _engine(FakePhaseDetector(SCENARIO / "phases.jsonl", SCENARIO / "players.jsonl"))
    started, release = threading.Event(), threading.Event()
    real_run = eng.batch.run
    attempts: list[bool] = []

    def slow_run(session):
        started.set()
        release.wait(5)
        return real_run(session)

    eng.batch.run = slow_run
    eng.start()
    assert started.wait(5)
    attempts.append(eng.dismiss_result())  # 배치 중 → 거부
    release.set()
    eng._thread.join(5)
    attempts.append(eng.dismiss_result())  # 결과가 나온 뒤 → 허용
    assert attempts == [False, True]
    assert eng.phase == GamePhase.IDLE


def test_sent_log_forgets_old_entries():
    log = SentLog(window_sec=60)
    for i in range(100):
        log.remember(f"문장 {i}", ts=i * 10.0)
    assert len(log._sent) <= 7
