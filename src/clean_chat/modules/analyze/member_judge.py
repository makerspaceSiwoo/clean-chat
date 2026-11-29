"""멤버별 판단 — 게임이 끝난 뒤, 멤버마다 그 사람이 한 말 전체를 보고 3단계로 나눈다.

    0 신고하지 않음 · 고소하지 않음
    1 신고함 · 고소하지 않음
    2 신고함 · 고소함          (고소까지 가면 신고도 한다)

    judge_members(session, my_name) → list[MemberJudgment]   (게임 종료 배치가 부른다: core/game.py)

Jev(TypeSafe)를 한 판에 한 번만 부른다. state 에 규칙·예시 멤버 전부와 "멤버별 채팅"(멤버마다 칸을 나눔)을 넣고,
질문은 멤버마다 하나("이 멤버의 칸만 보고" 3단계 score)다 — jev_prompt.members_state · members_questions.
데모에서는 맞장구·동조처럼 남의 말을 봐야 아는 것은 판단하지 않는다.
고소 후보는 두 가지다: Jev 가 나를 향한 패드립·성희롱·협박·모욕의 반복으로 본 멤버(2단계), 그리고 Jev 가 신고 대상으로 본
멤버 중 실시간 판단이 패드립·성희롱·협박(L3)으로 본 줄이 하나라도 있는 멤버 — 이쪽은 누구를 향했든 고소장을 준비한다.
Jev 를 못 쓰면(키 없음·실패) 실시간 판단 표시(decision.report / complaint_candidate)를 모아 같은 3단계로 만든다.
"""

from __future__ import annotations

import logging

from clean_chat.core.schemas import ChatMessage, GameSession, HarmType, Level, MemberJudgment, Player
from clean_chat.modules.analyze import jev, jev_prompt

logger = logging.getLogger(__name__)

VERSION = "member-judge-0.1"
VERDICTS = ("신고하지 않음", "신고함", "신고함 · 고소함")
# 누구를 향했든 고소장을 준비하는 유형. 멤버 판단(Jev)은 나를 향한 말만 고소로 보므로, 실시간 판단이 이 유형의
# L3 로 본 줄이 있는 신고 대상은 고소 후보로 올린다 (나 아닌 사람을 향한 패드립·성희롱·협박도 고소장을 준비).
SEVERE = frozenset({HarmType.FAMILY_INSULT, HarmType.SEXUAL_HARASSMENT, HarmType.THREAT})
RETRY_STATUS = frozenset({429, 529})  # 잠시 뒤 다시 부르면 되는 응답 (rate limit · 과부하)


def judge_members(session: GameSession, my_name: str | None = None) -> list[MemberJudgment]:
    """세션 기록 → 말한 멤버 전원(나 제외)의 판단. 처음 말한 순서."""
    named = next((p.name for p in session.players if p.is_me), None)
    # 클라이언트에 입력한 닉네임이 우선. 입력하지 않았으면(기본값 "나") 명단의 나
    me = my_name if my_name and (my_name != "나" or not named) else (named or "나")
    groups = _members(session, me)
    if not groups:
        return []
    # 고소는 나를 부른 말에만 한다 → 나의 챔피언을 모르면 내가 친 채팅의 `닉네임 (챔피언)` 에서 찾는다
    me_player = jev_prompt.resolve_me(session.players, me, [inc.msg for inc in session.incidents])
    players = jev_prompt.with_me(session.players, me_player)
    verdicts = _jev_verdicts(groups, players, me) if jev.enabled() else None
    out = []
    for (speaker, champion), lines in groups.items():
        if verdicts is not None:
            level, probs = verdicts[(speaker, champion)]
            severe = _severe_lines(session, lines)
            reason = f"Jev: {VERDICTS[level]} (확률 {probs[level]:.0%}) · 채팅 {len(lines)}줄 전체를 보고 판단"
            if level == 1 and severe:
                level = 2
                reason += f" · 실시간 판단에서 패드립·성희롱·협박 {severe}줄 → 고소장 준비 (나를 향한 말이 아니어도)"
            judged = MemberJudgment(
                speaker=speaker,
                champion=champion,
                messages=lines,
                report=level >= 1,
                complaint=level >= 2,
                report_score=round(probs[1] + probs[2], 4),
                complaint_score=round(probs[2], 4),
                source="jev",
                reason=reason,
            )
        else:
            judged = _from_decisions(session, speaker, champion, lines)
        out.append(judged)
    return out


def _members(session: GameSession, my_name: str) -> dict[tuple[str, str | None], list[ChatMessage]]:
    """세션 기록을 멤버(닉네임 + 챔피언)별로 모은다. 내 채팅은 뺀다. 같은 메시지가 두 번 기록됐으면 한 번만."""
    groups: dict[tuple[str, str | None], list[ChatMessage]] = {}
    seen: set[str] = set()
    for inc in session.incidents:
        msg = inc.msg
        if msg.is_me or msg.speaker == my_name or not msg.speaker or msg.id in seen:
            continue
        seen.add(msg.id)
        groups.setdefault((msg.speaker, msg.champion), []).append(msg)
    return {key: sorted(lines, key=lambda m: m.ts) for key, lines in groups.items()}


def _jev_verdicts(
    groups: dict[tuple[str, str | None], list[ChatMessage]], players: list[Player], my_name: str
) -> dict[tuple[str, str | None], tuple[int, list[float]]] | None:
    """Jev 1번 호출 → 멤버별 (단계, [P(0), P(1), P(2)]). 실패하면 None (규칙으로 넘어간다)."""
    keys = {f"m{i}": member for i, member in enumerate(groups)}
    labels = {k: jev_prompt.member_label(s, c, players, my_name) for k, (s, c) in keys.items()}
    state = jev_prompt.members_state({k: groups[m] for k, m in keys.items()}, labels, players, my_name)
    questions = jev_prompt.members_questions(labels, players, my_name)
    for attempt in range(2):
        try:
            answers = jev.decide(state, questions, timeout=jev_prompt.judge_timeout())
            break
        except jev.JevError as error:
            if attempt == 0 and error.status_code in RETRY_STATUS:
                logger.warning("Jev 일시 거절 (%s) → 한 번 더", error)
                continue
            logger.warning("Jev 실패 (%s) → 실시간 판단 표시로 정함", error)
            return None
        except Exception as error:  # 네트워크·시간 초과·응답 형식 오류
            logger.warning("Jev 실패 (%s: %s) → 실시간 판단 표시로 정함", type(error).__name__, error)
            return None
    else:
        return None
    out = {}
    for key, member in keys.items():
        probs = jev.level_probabilities(answers[key], len(jev_prompt.MEMBER_CRITERIA))
        out[member] = (max(range(len(probs)), key=probs.__getitem__), probs)
    return out


def _severe_lines(session: GameSession, lines: list[ChatMessage]) -> int:
    """이 멤버의 채팅 중 실시간 판단이 L3 이고 패드립·성희롱·협박으로 본 줄 수."""
    ids = {m.id for m in lines}
    return sum(
        1
        for inc in session.incidents
        if inc.msg.id in ids and inc.analysis.level >= Level.L3_LEGAL and SEVERE & set(inc.analysis.harm_types)
    )


def _from_decisions(
    session: GameSession, speaker: str, champion: str | None, lines: list[ChatMessage]
) -> MemberJudgment:
    """Jev 를 못 쓸 때: 실시간 정책표가 이 멤버의 채팅에 신고·고소 표시를 했는가."""
    ids = {m.id for m in lines}
    decisions = [inc.decision for inc in session.incidents if inc.msg.id in ids]
    complaint = any(d.complaint_candidate for d in decisions)
    report = complaint or any(d.report for d in decisions)
    level = 2 if complaint else 1 if report else 0
    return MemberJudgment(
        speaker=speaker,
        champion=champion,
        messages=lines,
        report=report,
        complaint=complaint,
        source="rules",
        reason=f"실시간 판단 표시: {VERDICTS[level]} (Jev 를 쓰지 못함)",
    )
