"""[구성 · 리드 · 🪟 Windows 전용] LCU 로 게임 단계를 읽는 감지기.

읽기 전용으로만 쓴다. 채팅은 읽지 않는다(ADR-0002, ADR-0014). Windows 전용 라이브러리는 함수 안에서 import.
관련: HANDOFF 5-2, OPEN-12(단계 이름·전환 시점 실측)
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from clean_chat.core.schemas import GamePhase, PhaseEvent


class LcuPhaseDetector:
    """[구성 · 리드] PhaseDetector 어댑터 (명세: docs/MODULES.md#session)"""

    def __init__(self, poll_sec: float = 1.5) -> None:
        """poll_sec: gameflow-phase 확인 주기 (settings.phase_poll_sec, 1~2초)."""
        self.poll_sec = poll_sec

    def events(self) -> Iterator[PhaseEvent]:
        """poll_sec 마다 LCU 단계를 읽어 지금 단계를 PhaseEvent 로 내보낸다(바뀌지 않아도 매번). stop() 까지 계속.

        입력: 없음 (LCU 로컬 API) → 출력: PhaseEvent 스트림
        예) LCU "Lobby" → "InProgress" 로 바뀜 → PhaseEvent(ts=..., phase=in_game, raw="InProgress")
        순서: require_windows → _read_lockfile → (반복) _get_gameflow_phase → _to_game_phase → yield
        주의: 클라이언트가 꺼져 있으면(lockfile 없음) 예외 대신 IDLE 로 보고 기다린다. 매번 보내야 상태 기계가
              '게임 중 대기'가 얼마나 계속되는지 잴 수 있다(settings.idle_grace_sec, 재접속으로 게임이 쪼개지지 않게).
              _to_game_phase 가 None(모르는 단계)이면 보내지 않는다.
        관련: OPEN-12
        """
        raise NotImplementedError("session 담당: events")

    def stop(self) -> None:
        """events() 반복을 멈춘다 (앱 종료 시)."""
        raise NotImplementedError("session 담당: stop")

    def _read_lockfile(self) -> tuple[int, str] | None:
        """롤 클라이언트 설치 폴더의 lockfile → (포트, 비밀번호). 클라이언트가 꺼져 있으면 None.

        예) "LeagueClient:1234:54321:abcd:https" → (54321, "abcd")
        주의: 비밀번호는 로그·파일에 남기지 않는다. 설치 경로는 기본값 + 설정으로 바꿀 수 있게.
        """
        raise NotImplementedError

    def _get_gameflow_phase(self, port: int, password: str) -> str | None:
        """GET https://127.0.0.1:<port>/lol-gameflow/v1/gameflow-phase (Basic 인증 riot:<password>) → 단계 문자열.

        예) "InProgress". 실패하면 None. 읽기 전용 GET 만 쓴다.
        """
        raise NotImplementedError

    def _to_game_phase(self, raw: str | None) -> GamePhase | None:
        """LCU 단계 문자열 → GamePhase. 모르는 단계면 None (보내지 않음 — 대기로 오인해 게임을 끝내지 않게).

        예) "InProgress"/"Reconnect" → IN_GAME, "WaitingForStats"/"PreEndOfGame"/"EndOfGame" → POST_GAME,
            "Lobby"/"Matchmaking"/"ChampSelect"/"None"/None → IDLE
        주의: 위 표는 가정이다. 실제 단계 이름과 순서를 실측해서 고친다(OPEN-12).
        """
        raise NotImplementedError

    @staticmethod
    def _lockfile_path() -> Path:
        """기본 lockfile 경로 (예: C:/Riot Games/League of Legends/lockfile). 실측 후 확정."""
        raise NotImplementedError
