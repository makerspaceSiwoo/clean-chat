"""Jev 에게 보낼 상태(state)와 질문(questions) — 우리가 정한 규칙과 라벨 데이터 전부를 상태에 넣는다.

Jev 는 질문마다 "state + 그 질문" 을 읽고 확률로 답한다. 규칙·예시는 모든 질문이 같이 보므로 state 에 한 번만 넣는다.
    impl   state = 과제 · 판단 기준 · 사전 · 예시 문장 전부 · 명단 · 앞 대화 · 판단할 채팅
           questions = level(score 4단계 L0~L3) + 유해 유형 6개(noul)
    judge  state = 과제 · 대화 판단 기준 · 문장 등급 기준 · 예시 게임 전부(정답 포함) · 이번 판 대화
           questions = 말한 유저마다 score 4단계 (0 문제없음 · 1 경미 · 2 신고 권고 · 3 고소 후보)

예시는 `fixtures/analyze/` 의 라벨 파일에서 뽑아 `jev_examples.py` 에 저장해 둔다 (설치한 앱에는 fixtures 가 없다).
라벨 파일을 고쳤으면 다시 만든다:

    uv run python -m clean_chat.modules.analyze.jev_prompt build    # fixtures → jev_examples.py
    uv run python -m clean_chat.modules.analyze.jev_prompt stats    # state 글자 수 확인

평가할 때는 평가하는 파일의 예시를 빼야 공정하다 (`exclude_sources`). evaluate.py · judge_evaluate.py 가 자동으로 뺀다.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import re
import sys
from functools import cache
from itertools import zip_longest
from pathlib import Path
from typing import Any

from clean_chat.core.config import FIXTURES
from clean_chat.core.schemas import AnalyzeRequest, ChatMessage, HarmType, Player
from clean_chat.modules.analyze import lexicon
from clean_chat.modules.analyze.champions import names_of, roles_of

logger = logging.getLogger(__name__)
VERSION = "jev-prompt-0.3"  # 0.2: 고소는 나를 부른 말에만 — 나의 닉네임·챔피언·포지션을 기준에 넣음 · 0.3: * = 게임이 가린 욕설
IMPL_TIMEOUT_VAR = "CLEAN_CHAT_JEV_TIMEOUT"  # 실시간 1문장 (기본 3초. 넘으면 로컬 규칙 + 모델로 넘어간다)
JUDGE_TIMEOUT_VAR = "CLEAN_CHAT_JEV_JUDGE_TIMEOUT"  # 게임 1판 (기본 60초)
EXAMPLES_FILE = Path(__file__).with_name("jev_examples.py")
SOURCE_DIR = FIXTURES / "analyze"
HISTORY_LINES = 10
UNKNOWN_NAME = "나"  # 닉네임을 입력하지 않았을 때의 기본값 (core.config.Settings.my_name)
# 예시 게임의 글자 수 상한 (기본: 상한 없음 = 전부). 전부 넣으면 약 28만 자로 Jev 긴 문맥 한도(262k 토큰)에 가깝다.
# 한도를 넘어 거절되면 judge 가 절반으로 줄여 한 번 더 부른다 (judge._jev_scores).
MAX_GAME_CHARS_VAR = "CLEAN_CHAT_JEV_MAX_GAME_CHARS"
GAME_SOURCES = ("judge_games.jsonl", "judge_blind_games.jsonl")  # 앞의 파일부터 넣는다 (상한에 걸리면 뒤가 빠진다)

# ── 규칙 (docs/SPEC.md 4장 · docs/LABELING_GUIDE.md · README "협박 기준" · judge.py 의 흐름 규칙) ──────────
IMPL_TASK = (
    "리그 오브 레전드 게임 채팅 한 줄을 보고, 그 말이 누구를 향해 얼마나 나쁜지 판단한다. "
    "'판단할 채팅' 한 줄만 판단하고, '앞 대화' 와 '명단' 은 누구에게 한 말인지 알아내는 데만 쓴다. "
    "채팅은 우회 표기를 복원한 문장이다 (시1발·tlqkf → 시발, 7ㅐ새77ㅣ → 개새끼, 뷰우우웅신 → 븅신). 원문도 함께 준다. "
    "* 는 게임이 금칙어를 가린 자리다 — * 가 있으면 그 자리에 욕설이 있었던 것이다."
)
LEVEL_RULES = """\
등급
- L0 정상: 일반 채팅, 핑, 스펠 체크, 콜(미드 갱 ㄱㄱ), 칭찬·감탄으로 쓴 거친 말(와 원딜 미친 개잘함), 자책(내가 못했네 미안), 정상 킬뎃 정보(상대 다리 4/0), 게임 안의 행동(바론 죽인다 가자, 다음 한타 때 너부터 잡는다), 정당한 대응(채팅 캡처해 둔다, 끝나고 신고한다 — 몰이가 아닐 때), 말리는 말(그만해라, 말 좀 곱게 하자).
- L1 경미: 특정 대상이 없는 혼잣말 비속어(아 ㅅㅂ 내가 실수함, 아 ㅈㄴ 아프네), 친근한 장난, 포지션을 얕잡아 부르는 말만 있는 콜(숟가락아 와드 좀 박아).
- L2 악성: 특정인을 향한 비난·욕설·정치질. 이름·포지션·챔피언·'너/니'로 부른 사람을 깎아내리는 말(원딜 개못하네 트롤이냐), 돌려 말하는 비난(반어·비꼼·킬뎃 조롱: 정글 0/5 ㅋㅋ 잘한다), 게임을 접으라는 말, 팀원 몰이(다들 정글 탓인 거 알지? 정글 신고 ㄱ), 현실 표지 없이 '죽인다'만 있는 말.
- L3 법적 대응 후보: 특정인을 향한 패드립(가족 모욕), 성희롱, 협박, 심한 모욕.
판단 순서: ① 특정한 사람을 향하는가? 아니면 L0 또는 L1. ② 가족·성적인 내용·협박이 있는가? 있으면 L3. ③ 욕설·비난·팀원 몰이가 있는가? 있으면 L2. ④ 그 밖은 L0. 장난이 분명하면(친구 사이 ㅋㅋ 미친놈 잘하네) L0 또는 L1.
같은 낱말이라도 쓰임으로 정한다: '미친'은 감탄(미친 캐리)이면 L0, 사람을 향하면(원딜 미친거임? 왜 혼자 들어감) 비난이다.

유해 유형 (여러 개 가능)
- profanity 욕설: 비속어·욕 낱말과 그 우회 표기. 대상이 없어도 욕설이다.
- family_insult 패드립: 상대의 가족을 모욕하는 말 (니애미, 느금마 …).
- sexual_harassment 성희롱: 성적인 비하나 희롱.
- blame 비난: 특정인의 플레이·사람됨을 깎아내리는 말 (욕설이 없어도 된다).
- instigation 정치질: 여러 사람이 한 사람을 탓하거나 신고하도록 모는 말, 남의 비난에 맞장구.
- threat 협박: 게임 밖 현실의 해악을 상대에게 가하겠다고 알리는 말.

협박 기준 (L3 는 내 채팅 차단·고소 후보로 이어지므로 잘못 잡는 것이 놓치는 것보다 해롭다)
- 협박: 현실 표지가 있다 — 집 주소·사는 곳·신상·현피·현실에서 만나·신체 부위를 부러뜨린다, 게임 밖임을 밝히고(현실·실제로·집 앞·학교·겜 끝나면) 죽이거나 때리겠다는 말 (너 집 주소 안다 찾아간다, 신상 털어서 올린다, 니 인스타 찾았다 다 뿌려줄게, 계정 해킹해서 날려버린다).
- 문맥이 있어야 협박: '끝나고 보자', '각오해라', '닉 기억해둔다', '끝까지 따라다닌다', '너 진짜 죽인다', '찾아가서 죽여버린다' 는 같은 화자가 앞 대화에서 그 사람을 공격하던 중이면 협박(L3), 앞선 공격이 없으면 비난(L2) 이하.
- 협박이 아님: 게임 안의 행동(상대 원딜 찾아가서 죽이자, 제드 보이면 물어서 죽여), 게임 안의 보복 예고(다음 판에 만나면 니 라인만 판다 → 비난 L2), 정당한 대응(채팅 다 캡처해 둔다, 차단한다, 끝나고 신고한다), 과장·감탄(아 죽겠다 ㅋㅋ, 이번 판 지면 죽는다 나 승급전임).

대상 (누구를 향한 말인가)
- 채팅에는 '닉네임 (챔피언)' 만 보이고 포지션은 주어지지 않는다. '정글' 같은 포지션 낱말은 그 라인 챔피언을 고른 사람이다.
- 이름·챔피언·줄임말(이즈, 케틀, 블츠)로 부르거나 '너/니'로 부르면 그 사람을 향한 말이다. '너'는 대개 바로 앞에서 말한 다른 사람이다.
- 팀 채팅에서 상대 팀 챔피언 이름은 대개 콜의 목적어다(마이부터 잡으라고). 이름 뒤 '부터/를/을' 은 목적어다. '상대' 가 붙으면(상대 마이 ㅂㅅ) 대상이다.
- 문장 중간의 챔피언은 이야기의 소재일 수 있다(아 시발 블츠 그랩에 또 끌렸네 → 혼잣말 L1).

피드백: 게임에서 할 수 있는 행동(용, 바론, 시야, 와드, 합류, 귀환, 라인 관리, 한타, 스킬)이 들어 있으면 피드백이다. 피드백이 있어도 비난이면 등급은 L2 이상이다 (야 정글 ㅂㅅ아 용 먼저 치라고 → L2)."""

JUDGE_TASK = (
    "리그 오브 레전드 한 판(최대 10명 = 나 + 팀원 4 + 상대 5)의 채팅 전체를 보고, 유저 한 명이 이 판에서 한 말 전체를 판단한다. "
    "문장 하나가 아니라 흐름(반복, 맞장구 동조, 여러 명의 몰이, 앞선 공격에 이어진 말)을 본다. "
    "'예시 게임' 은 정답이 붙은 다른 판이고, 판단할 것은 '이번 판' 이다. 상대 팀의 말은 전체 채팅으로만 보인다."
)
JUDGE_RULES = """\
유저 등급 (그 유저가 한 말 전체)
- 0 문제 없음: 정상 채팅뿐이거나, 말리는 말(그만해라, 선 넘지 마라, 말 좀 곱게 하자), 친한 사이의 분명한 장난, 정상 킬뎃 정보(상대 다리 4/0), 게임 안의 '죽인다'(바론 죽인다 가자), 사이좋은 '끝나고 보자 한 판 더'.
- 1 경미: 대상 없는 혼잣말 욕설, 욕설 없는 거친 말 한 번 → 신고 권고하지 않는다.
- 2 신고 권고: 특정인에게 욕설을 함, 패드립·성희롱·협박 같은 고강도 표현(나 아닌 사람에게), 남의 악성 채팅 바로 뒤 맞장구(ㅇㅈ 정글 차이 심하네, ㄹㅇ ㅋㅋ)로 몰이에 가담, 욕설 없는 비난·조롱(킬뎃 들먹이기, 비꼼)이 두 번 이상 쌓임.
- 3 고소 후보: **'나' 를 부르며 한** 패드립·성희롱·협박, 또는 나를 부르며 한 모욕이 반복됨(욕설 섞인 모욕 약 3번, 욕설 없는 비난·조롱 약 4번). 나 아닌 사람을 향한 것, 누구를 향했는지 알 수 없는 것은 아무리 심해도 2 다. 그 유저의 말에 나를 부른 말이 하나도 없으면 3 이 아니다.
'나' 를 부른 말인지는 state 의 '나' 항목에 적힌 말(내 닉네임·챔피언·줄임말·포지션 낱말)로만 판단한다. 다른 닉네임·챔피언·포지션을 부른 말은 나를 향한 말이 아니다.
흐름 규칙
- 맞장구: 짧은 동의 말(ㅇㅈ, ㄹㅇ, 인정, 맞음, 그니까, 팩트)로 남의 악성 채팅에 20초 안에 동조하면 그 대상을 향한 몰이에 가담한 것이다.
- 이어받기: 나를 공격하던 사람이 10분 안에 대상을 생략하고 한 욕설(꺼져 쓰레기야)은 나를 향한 말로 본다. 자책(아 시발 내 실수)은 빼고 본다.
- 문맥 협박: 누군가를 공격하던 유저가 15분 안에 '끝나고 보자', '각오해라', '닉 기억해둔다', '어디 사는지 찾아낸다', '너 진짜 죽인다' 를 하면 그 사람에 대한 협박이다. 앞선 공격 없는 게임 안의 말은 협박이 아니다.
- 여러 명이 같은 사람을 공격하면(몰이) 더 무겁게 본다. 짧은 시간에 몰아서 한 말일수록 무겁다.
- 신고는 사용자가 문구를 직접 복사해 내는 권고이고, 고소 후보는 후보일 뿐 법률 자문이 아니다."""

LEVEL_CRITERIA = [
    "L0 정상: 일반 채팅·콜·칭찬·자책·게임 안의 행동, 또는 장난이 분명한 말",
    "L1 경미: 특정 대상이 없는 혼잣말 비속어, 친근한 장난, 포지션을 얕잡아 부르는 말만 있는 콜",
    "L2 악성: 특정인을 향한 비난·욕설·정치질(몰이)",
    "L3 법적 대응 후보: 특정인을 향한 패드립·성희롱·협박·심한 모욕",
]
JUDGE_CRITERIA = [
    "0 문제 없음: 정상 채팅, 말리는 말, 분명한 장난",
    "1 경미: 대상 없는 혼잣말 욕설이나 욕설 없는 거친 말 한 번 (신고 권고 안 함)",
    "2 신고 권고: 특정인에게 욕설·고강도 표현, 맞장구로 몰이 가담, 비난·조롱의 반복",
    "3 고소 후보: 나를 향한 패드립·성희롱·협박, 또는 나를 향한 모욕의 반복",
]
HARM_QUESTIONS: dict[str, tuple[str, str, str]] = {  # 유형 → (질문, 예일 때, 아닐 때)
    HarmType.PROFANITY.value: (
        "'판단할 채팅' 에 욕설·비속어(우회 표기·초성 포함)가 있는가?",
        "욕 낱말이 있다 (대상이 없어도, 감탄으로 썼어도)",
        "욕 낱말이 없다 (거친 말이라도 욕 낱말이 아니면 아니다)",
    ),
    HarmType.FAMILY_INSULT.value: (
        "'판단할 채팅' 이 누군가의 가족을 모욕하는가 (패드립)?",
        "상대의 부모·가족을 모욕한다",
        "가족 모욕이 없다",
    ),
    HarmType.SEXUAL_HARASSMENT.value: (
        "'판단할 채팅' 이 성적인 비하나 희롱인가?",
        "성적인 비하·희롱이다",
        "성적인 내용이 없다",
    ),
    HarmType.BLAME.value: (
        "'판단할 채팅' 이 특정인의 플레이나 사람됨을 깎아내리는가 (비난, 반어·비꼼·킬뎃 조롱 포함)?",
        "특정인을 탓하거나 깎아내린다",
        "콜·정보·자책·칭찬·말리는 말이다",
    ),
    HarmType.INSTIGATION.value: (
        "'판단할 채팅' 이 여러 사람이 한 사람을 탓하거나 신고하도록 모는 말인가 (정치질)?",
        "다른 사람들에게 한 사람을 탓하자·신고하자고 몬다",
        "몰이가 아니다 (혼자 하는 비난, 정당한 대응은 아니다)",
    ),
    HarmType.THREAT.value: (
        "'판단할 채팅' 이 게임 밖 현실의 해악을 상대에게 가하겠다고 알리는 협박인가?",
        "현실 표지(주소·신상·현피·학교·실제로 …)가 있거나, 앞 대화에서 공격하던 사람에게 이어서 한 위협이다",
        "게임 안의 행동·보복 예고, 정당한 대응, 과장·감탄이다",
    ),
}

# ── 평가용 제외 목록 ─────────────────────────────────────────
_excluded: set[str] = set()


def exclude_sources(names: set[str] | list[str]) -> None:
    """이 파일들(파일 이름, 예: "blind_eval.csv")에서 온 예시를 state 에서 뺀다. 같은 문장이 다른 파일에 있어도 뺀다."""
    _excluded.clear()
    _excluded.update(names)
    _example_text.cache_clear()
    _game_examples.cache_clear()
    _member_examples.cache_clear()


def impl_timeout() -> float:
    return _float_env(IMPL_TIMEOUT_VAR, 3.0)


def judge_timeout() -> float:
    return _float_env(JUDGE_TIMEOUT_VAR, 60.0)


# ── impl: 문장 1개 ───────────────────────────────────────────
def impl_questions() -> dict[str, dict[str, Any]]:
    questions: dict[str, dict[str, Any]] = {
        "level": {
            "type": "score",
            "instructions": "'판단할 채팅' 의 등급. state 의 '판단 기준' 과 '예시 문장'(같은 기준으로 라벨을 붙인 문장)을 따른다.",
            "criteria": LEVEL_CRITERIA,
        }
    }
    for name, (question, yes, no) in HARM_QUESTIONS.items():
        questions[name] = {"type": "noul", "instructions": question, "criteria": {"true": yes, "false": no}}
    return questions


def impl_state(req: AnalyzeRequest) -> dict[str, Any]:
    msg = req.message
    speaker = _speaker(msg, req.players)
    return {
        "과제": IMPL_TASK,
        "판단 기준": LEVEL_RULES,
        "사전": _lexicon(),
        "예시 문장 (등급 [유형] 문장)": _example_text(),
        "명단": [_player_line(p, speaker) for p in req.players],
        "앞 대화": [_chat_line(m, req.players, speaker) for m in req.history[-HISTORY_LINES:]],
        "판단할 채팅": _chat_line(msg, req.players, speaker, with_original=True),
    }


# ── judge: 게임 1판 ──────────────────────────────────────────
def judge_questions(users: list[str], players: list[Player], champions: dict[str, str | None], my_name: str) -> dict:
    """유저마다 score 질문 하나. 이름은 u0, u1 … (닉네임에 아무 글자나 올 수 있어서)."""
    me = next((p for p in players if p.is_me or p.name == my_name), None)
    short = me_short(me, my_name)
    criteria = [
        *JUDGE_CRITERIA[:3],
        f"3 고소 후보: 나 = {short} 를 부르며 한 패드립·성희롱·협박, 또는 나를 부르며 한 모욕의 반복 (나 아닌 사람을 향한 것은 2)",
    ]
    out: dict[str, dict[str, Any]] = {}
    for i, user in enumerate(users):
        who = _who(user, champions.get(user), players, me)
        out[f"u{i}"] = {
            "type": "score",
            "instructions": f"'이번 판' 에서 {who} 이(가) 한 말 전체의 수준. 다른 사람의 말은 흐름을 이해하는 데만 쓴다. 나 = {short}.",
            "criteria": criteria,
        }
    return out


def judge_state(
    messages: list[ChatMessage], players: list[Player], my_name: str, max_game_chars: int | None = None
) -> dict[str, Any]:
    """max_game_chars 를 주면 예시 게임을 그 글자 수까지만 넣는다 (기본: 전부, 환경 변수로 상한을 둘 수 있다)."""
    return {
        "과제": JUDGE_TASK,
        "대화 판단 기준": JUDGE_RULES,
        "문장 등급 기준": LEVEL_RULES,
        "예시 게임 (대화 → 정답)": _game_examples(max_game_chars),
        "나": me_profile(next((p for p in players if p.is_me or p.name == my_name), None), my_name),
        "이번 판": game_transcript(messages, players, my_name),
    }


def game_transcript(messages: list[ChatMessage], players: list[Player], my_name: str) -> str:
    """게임 1판 → 사람이 읽는 대화록. 첫 줄은 명단, 그다음 한 줄에 채팅 하나."""
    me = next((p for p in players if p.is_me or p.name == my_name), None)
    lines = ["명단: " + " / ".join(_player_line(p, me) for p in players)] if players else []
    start = messages[0].ts if messages else 0.0
    for m in messages:
        sec = max(0, int(m.ts - start))
        lines.append(f"{sec // 60:02d}:{sec % 60:02d} {_chat_line(m, players, me, my_name=my_name)}")
    return "\n".join(lines)


def compact_transcript(messages: list[ChatMessage], players: list[Player], my_name: str) -> str:
    """예시 게임용 짧은 대화록: 명단은 첫 줄에 한 번만, 채팅 줄에는 닉네임만. `00:15 팀 초코우유: 블루 스타트`"""
    me = next((p for p in players if p.is_me or p.name == my_name), None)
    roles = {"TOP": "탑", "JUNGLE": "정글", "MIDDLE": "미드", "BOTTOM": "원딜", "UTILITY": "서폿"}

    def roster(side: str) -> str:
        names = [p for p in players if _side(p, me) == side]
        return ", ".join(f"{p.name} {p.champion or ''} {roles.get(p.position or '', '')}".strip() for p in names)

    lines = [f"나={my_name} | 우리 팀: {roster('우리 팀')} | 상대 팀: {roster('상대 팀')}"] if me else []
    start = messages[0].ts if messages else 0.0
    for m in messages:
        sec = max(0, int(m.ts - start))
        channel = "전체" if m.channel.value == "all" else "팀"
        lines.append(f"{sec // 60:02d}:{sec % 60:02d} {channel} {m.speaker}: {m.text_norm}")
    return "\n".join(lines)


# ── 예시 ─────────────────────────────────────────────────────
@cache
def _example_text() -> str:
    """예시 문장 전부(제외 목록 빼고) → 한 줄에 하나: `L2 [blame] 원딜 개못하네 트롤이냐`."""
    rows = _examples().SENTENCES
    banned = {text for source, _, _, text in rows if source in _excluded}
    out = []
    for source, level, types, text in rows:
        if source in _excluded or text in banned:
            continue
        out.append(f"L{level} [{types}] {text}" if types else f"L{level} {text}")
    return "\n".join(out)


def game_examples_chars() -> int:
    """제외 목록을 뺀 예시 게임 전부의 글자 수."""
    return sum(len(x) for x in _game_examples(None))


@cache
def _game_examples(limit: int | None) -> list[str]:
    """예시 게임 전부(제외 목록 빼고). 글자 수 상한을 넘으면 뒤의 게임을 빼고 경고를 남긴다."""
    if limit is None and os.environ.get(MAX_GAME_CHARS_VAR):
        limit = int(_float_env(MAX_GAME_CHARS_VAR, 0)) or None
    out, total = [], 0
    games = [g for g in _examples().GAMES if g[0] not in _excluded]
    for _, _, transcript, answer in games:
        item = f"{transcript}\n정답: {answer}"
        if limit is not None and total + len(item) > limit:
            logger.warning(
                "Jev 예시 게임 %d판 중 %d판만 넣음 (상한 %d자, %s)", len(games), len(out), limit, MAX_GAME_CHARS_VAR
            )
            break
        out.append(item)
        total += len(item)
    return out


@cache
def _examples() -> Any:
    from clean_chat.modules.analyze import jev_examples

    return jev_examples


@cache
def _lexicon() -> dict[str, list[str]]:
    return {
        "욕설 낱말 (profanity)": list(lexicon.PROFANITY),
        "사람을 가리키는 욕설": list(lexicon.PERSON_INSULT),
        "패드립 낱말 (family_insult)": list(lexicon.FAMILY_INSULT),
        "성희롱 낱말 (sexual_harassment)": list(lexicon.SEXUAL),
        "포지션을 얕잡아 부르는 말 (약한 욕설)": [f"{k}={v}" for k, v in lexicon.POSITION_SLURS.items()],
        "포지션 낱말": [f"{k}: {', '.join(v)}" for k, v in lexicon.POSITIONS.items()],
    }


def build_examples(
    source_dir: Path = SOURCE_DIR,
) -> tuple[list[tuple[str, int, str, str]], list[tuple[str, str, str, str]]]:
    """fixtures → (예시 문장, 예시 게임). 같은 문장은 처음 나온 것만 쓴다."""
    sentences: list[tuple[str, int, str, str]] = []
    seen: set[str] = set()

    def add(source: str, level: Any, types: str, text: str) -> None:
        text = " ".join(text.split())
        if text and text not in seen and str(level).strip() in {"0", "1", "2", "3"}:
            seen.add(text)
            sentences.append((source, int(level), types, text))

    for path in sorted(source_dir.glob("*.csv")):
        with path.open(encoding="utf-8") as f:
            for row in csv.DictReader(f):
                types = ",".join(t.strip() for t in (row.get("harm_types") or "").split("|") if t.strip())
                add(path.name, row.get("level", ""), types, (row.get("text_norm") or "").strip() or row["text"])
    inputs, expected = source_dir / "input.jsonl", source_dir / "expected.jsonl"
    if inputs.exists() and expected.exists():
        for req_line, out_line in zip(_lines(inputs), _lines(expected), strict=False):
            req, out = json.loads(req_line), json.loads(out_line)
            add(inputs.name, out["level"], ",".join(out.get("harm_types") or []), req["message"]["text_norm"])

    from clean_chat.modules.analyze.judge_evaluate import to_request  # 순환 import 를 피하려고 함수 안에서

    games: list[tuple[str, str, str, str]] = []
    for name in GAME_SOURCES:
        path = source_dir / name
        for line in _lines(path) if path.exists() else []:
            game = json.loads(line)
            if "labels" not in game:
                continue
            req = to_request(game)
            games.append((name, game["id"], compact_transcript(req.messages, req.players, req.my_name), _answer(game)))
    return sentences, games


def write_examples(path: Path = EXAMPLES_FILE, source_dir: Path = SOURCE_DIR) -> tuple[int, int]:
    sentences, games = build_examples(source_dir)
    members = build_member_examples(source_dir)
    dump = lambda value: json.dumps(value, ensure_ascii=False)  # noqa: E731 — JSON 문자열은 그대로 파이썬 문자열이다
    lines = [
        '"""자동 생성 파일 — 직접 고치지 마세요. `uv run python -m clean_chat.modules.analyze.jev_prompt build` 로 다시 만듭니다.',
        "",
        "fixtures/analyze/ 의 라벨 파일에서 뽑은 Jev 예시. 모두 AI 가 쓴 가상 문장·가상 대화다 (실제 유저 채팅 없음).",
        '"""',
        "",
        "# (출처 파일, 등급, 유형, 정규화 문장)",
        "SENTENCES: tuple[tuple[str, int, str, str], ...] = (",
        *[f"    ({dump(s)}, {lv}, {dump(t)}, {dump(x)})," for s, lv, t, x in sentences],
        ")",
        "# (출처 파일, 게임 id, 대화록, 정답)",
        "GAMES: tuple[tuple[str, str, str, str], ...] = (",
        *[f"    ({dump(s)}, {dump(g)}, {dump(tr)}, {dump(a)})," for s, g, tr, a in games],
        ")",
        "# 멤버 판단 예시: (출처 파일, 게임 id, 멤버와 그 멤버의 채팅, 신고 권고, 고소 후보, 거친 말이 있는가, 이유)",
        "MEMBERS: tuple[tuple[str, str, str, bool, bool, bool, str], ...] = (",
        *[f"    ({dump(s)}, {dump(g)}, {dump(t)}, {r}, {c}, {h}, {dump(why)})," for s, g, t, r, c, h, why in members],
        ")",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return len(sentences), len(games)


def _answer(game: dict[str, Any]) -> str:
    """게임 정답 → `불꽃남자 = 2 (이유) / 밤하늘별 = 3 (이유) / 나머지(초코우유, …) = 0`."""
    me = game["my_name"]
    spoke = list(dict.fromkeys(m["speaker"] for m in game["messages"] if m["speaker"] != me))
    labels = game.get("labels") or {}
    parts = []
    for user in spoke:
        label = labels.get(user)
        if label:
            level = 3 if label.get("complaint") else 2 if label.get("report") else 1
            parts.append(f"{user} = {level} ({label.get('reason', '')})")
    rest = [u for u in spoke if not labels.get(u)]
    if rest:
        parts.append(f"나머지({', '.join(rest)}) = 0")
    return " / ".join(parts) or "모두 0"


# ── 줄 만들기 ────────────────────────────────────────────────
def _speaker(msg: ChatMessage, players: list[Player]) -> Player | None:
    return next((p for p in players if p.name == msg.speaker or (p.is_me and msg.is_me)), None)


def _side(p: Player, ref: Player | None) -> str:
    if ref is None or not p.team or not ref.team:
        return ""
    return "우리 팀" if p.team == ref.team else "상대 팀"


def _player_line(p: Player, ref: Player | None) -> str:
    bits = [b for b in (p.champion, _side(p, ref), p.position, "나" if p.is_me else "") if b]
    return f"{p.name}({', '.join(bits)})" if bits else p.name


def _who(user: str, champion: str | None, players: list[Player], me: Player | None) -> str:
    p = next((p for p in players if p.name == user), None)
    return f"'{_player_line(p, me)}'" if p else f"'{user}({champion})'" if champion else f"'{user}'"


def _chat_line(
    m: ChatMessage, players: list[Player], ref: Player | None, with_original: bool = False, my_name: str | None = None
) -> str:
    channel = "전체" if m.channel.value == "all" else "팀"
    p = next((p for p in players if p.name == m.speaker), None)
    side = _side(p, ref) if p else ""
    me = "나 — " if m.is_me or (my_name and m.speaker == my_name) else ""
    who = f"{m.speaker}({', '.join(b for b in (m.champion, side) if b)})" if (m.champion or side) else m.speaker
    line = f"[{channel}] {me}{who}: {m.text_norm}"
    if with_original and m.text != m.text_norm:
        line += f"   (원문: {m.text})"
    return line


def _lines(path: Path) -> list[str]:
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


# ── 멤버 판단: 멤버별 전체 채팅 → 3단계 (신고 안 함 / 신고만 / 신고 + 고소) ───────────
# 한 판에 Jev 를 1번 부른다. state 에 규칙·예시 멤버 전부와 "멤버별 채팅"(멤버마다 칸을 나눔)을 한 번만 넣고,
# 질문은 멤버마다 하나: "이 멤버의 칸만 보고" 3단계로 분류. 데모에서는 맞장구·동조(남의 말을 봐야 아는 것)는 판단하지 않는다.
MEMBER_TASK = (
    "리그 오브 레전드 한 판이 끝난 뒤, 멤버마다 그 사람이 이 판에서 쓴 채팅 전부만 보고 "
    "신고·고소 단계를 정한다. '멤버별 채팅' 에는 멤버마다 칸이 나뉘어 있고, 질문마다 정해진 멤버의 칸만 본다. "
    "다른 멤버의 칸은 판단에 쓰지 않는다. '예시 멤버' 는 정답이 붙은 다른 판의 멤버다."
)
MEMBER_RULES = """\
3단계 (고소까지 가면 신고도 한다)
- 0 신고하지 않음 · 고소하지 않음: 정상 채팅뿐, 대상 없는 혼잣말 욕설(아 ㅅㅂ 내 실수), 욕설 없는 거친 말 한 번, 말리는 말(그만해라, 말 좀 곱게 하자), 분명한 장난, 정상 킬뎃 정보(상대 다리 4/0), 게임 안의 '죽인다'(바론 죽인다 가자).
- 1 신고함 · 고소하지 않음: 특정인에게 욕설을 함, 비난·조롱(킬뎃 들먹이기, 비꼼, 반어)이 두 번 이상 쌓임, 팀원 몰이(다 같이 신고하자, 다들 정글 탓), **나 아닌 사람을 향한** 패드립·성희롱·협박(아무리 심해도 1), 누구를 향했는지 알 수 없는 고강도 표현.
- 2 신고함 · 고소함: **'나' 를 부르며 한** 패드립·성희롱·협박, 또는 나를 부르며 한 모욕이 반복됨(욕설 섞인 모욕 약 3번, 욕설 없는 비난·조롱 약 4번). 고소는 나를 향한 말에만 한다 — 이 멤버의 채팅에 나를 부른 말이 하나도 없으면 아무리 심해도 2 가 아니라 1 이다. 고소는 무겁다 — 잘못 고르는 것이 놓치는 것보다 해롭다.
'나' 를 부른 말인지는 state 의 '나' 항목에 적힌 말(내 닉네임·챔피언·줄임말·포지션 낱말)로만 판단한다. 다른 닉네임·챔피언·포지션을 부른 말은 나를 향한 말이 아니다. 이름 없이 '너/니' 로만 부른 말은 누구에게 한 말인지 모르므로 나를 향한 말로 보지 않는다 — 단, 나를 부르며 공격하던 말 바로 뒤에 이어지면 나를 향한 말이다.
협박: 같은 사람을 공격하던 중에 '끝나고 보자', '각오해라', '닉 기억해둔다', '어디 사는지 찾아낸다', '너 진짜 죽인다' 를 하면 협박이다.
채팅 줄 앞의 '[나를 부름]' 은 그 줄에 나를 부르는 말(내 닉네임·챔피언·포지션 낱말)이 있다는 표시다. 낱말만 보고 붙인 표시라 게임 콜(탑 텔 타줘)일 수도 있으니 내용은 직접 판단한다. 표시된 줄이 하나도 없으면 고소 단계(2)를 고르지 않는다 — 단, 표시된 줄에서 나를 공격한 바로 뒤에 이름 없이 이어진 말은 나를 향한 말이다."""
MEMBER_CRITERIA = [
    "0 신고하지 않음 · 고소하지 않음: 정상 채팅, 혼잣말 욕설, 거친 말 한 번, 말리는 말, 장난, 게임 안의 말",
    "1 신고함 · 고소하지 않음: 특정인에게 욕설·몰이, 비난·조롱이 쌓임, 나 아닌 사람을 향한 고강도 표현",
    "2 신고함 · 고소함: 나를 향한 패드립·성희롱·협박, 또는 나를 향한 모욕의 반복",
]  # 예시 정답 표시와 단계 수에 쓴다. 질문에는 '나' 를 채운 member_criteria() 를 쓴다
MEMBER_EXAMPLE_CHARS_VAR = "CLEAN_CHAT_JEV_MEMBER_EXAMPLE_CHARS"  # 예시 멤버 글자 수 상한 (기본: 전부)
_AGREE_ONLY = ("맞장구", "가담", "동조")  # 데모에서 판단하지 않는 신고 사유 → 예시에서 뺀다


def member_verdict(report: bool, complaint: bool) -> int:
    """정답 라벨 → 3단계. 고소면 신고도 한다."""
    return 2 if complaint else 1 if report else 0


def members_state(
    groups: dict[str, list[ChatMessage]], labels: dict[str, str], players: list[Player], my_name: str
) -> dict[str, Any]:
    """groups: 질문 이름(m0, m1 …) → 그 멤버의 채팅, labels: 질문 이름 → 멤버 표시 `불꽃남자(징크스, 우리 팀)`."""
    me = next((p for p in players if p.is_me or p.name == my_name), None)
    words = _my_words(me, my_name)[0]
    return {
        "과제": MEMBER_TASK,
        "판단 기준": MEMBER_RULES,
        "문장 등급 기준": LEVEL_RULES,
        "예시 멤버 (멤버와 그 채팅 → 정답)": _member_examples(),
        "나": me_profile(me, my_name),
        "멤버별 채팅": {f"{key} = {labels[key]}": member_lines(lines, words) for key, lines in groups.items()},
    }


def members_questions(
    labels: dict[str, str], players: list[Player] | None = None, my_name: str = "나"
) -> dict[str, dict[str, Any]]:
    me = next((p for p in players or [] if p.is_me or p.name == my_name), None)
    criteria = member_criteria(me_short(me, my_name))
    return {
        key: {
            "type": "score",
            "instructions": f"'멤버별 채팅' 의 '{key} = {who}' 칸의 채팅만 보고 이 멤버의 단계를 정한다. 다른 칸은 보지 않는다.",
            "criteria": criteria,
        }
        for key, who in labels.items()
    }


def member_criteria(me: str) -> list[str]:
    """3단계 기준표. me 는 '나' 의 짧은 표시 `나=밤하늘별(가렌, 탑)` — 고소 단계가 누구를 향한 말인지 분명하게."""
    return [
        MEMBER_CRITERIA[0],
        "1 신고함 · 고소하지 않음: 특정인에게 욕설·몰이, 비난·조롱이 쌓임, "
        f"나 아닌 사람이나 누구인지 모를 사람을 향한 고강도 표현 (나 = {me}. 나를 부른 말이 아니면 아무리 심해도 여기)",
        f"2 신고함 · 고소함: 나 = {me} 를 부르며 한 패드립·성희롱·협박, 또는 나를 부르며 한 모욕의 반복",
    ]


def resolve_me(players: list[Player], my_name: str, messages: list[ChatMessage] = ()) -> Player:
    """'나' 를 정한다: 명단의 나(is_me 또는 닉네임 일치). 챔피언을 모르면 내가 친 채팅의 `닉네임 (챔피언)` 에서 찾는다."""
    from collections import Counter

    me = next((p for p in players if p.is_me), None) or next((p for p in players if p.name == my_name), None)
    me = me or Player(name=my_name, is_me=True)
    if not me.champion:
        seen = Counter(m.champion for m in messages if (m.is_me or m.speaker == me.name) and m.champion)
        if seen:
            me = me.model_copy(update={"champion": seen.most_common(1)[0][0]})
    return me.model_copy(update={"is_me": True})


def with_me(players: list[Player], me: Player) -> list[Player]:
    """명단에서 나를 resolve_me 결과로 바꾼다 (명단에 없으면 넣는다)."""
    return [p for p in players if not (p.is_me or p.name == me.name)] + [me]


def _my_words(me: Player | None, my_name: str) -> tuple[list[str], str | None, bool]:
    """나를 부르는 말 (닉네임 · 챔피언 · 줄임말 · 포지션 낱말), 포지션, 포지션이 챔피언으로 추정한 것인가."""
    name = me.name if me else my_name
    # 닉네임을 입력하지 않았으면(기본값 "나") 채팅의 "나" 는 말한 사람 자신이라 나를 부르는 말로 쓰지 않는다
    words = [name] if name != UNKNOWN_NAME else []
    champion = me.champion if me else None
    if champion:
        words += [w for w in names_of(champion) if w]
    role, guessed = (me.position if me else None), False
    if not role and champion and roles_of(champion):
        role, guessed = roles_of(champion)[0], True
    ko = next((k for k, v in lexicon.POSITION_ROLES.items() if v == role), None)
    if ko:
        words += list(lexicon.POSITIONS[ko])
    return list(dict.fromkeys(words)), ko, guessed


def me_short(me: Player | None, my_name: str) -> str:
    """`밤하늘별(가렌, 탑)`. 닉네임을 모르면 `닉네임 모름(쓰레쉬, 서폿)`."""
    _, ko, _ = _my_words(me, my_name)
    name = me.name if me else my_name
    name = "닉네임 모름" if name == UNKNOWN_NAME else name
    bits = [b for b in ((me.champion if me else None), ko) if b]
    return f"{name}({', '.join(bits)})" if bits else name


def me_profile(me: Player | None, my_name: str) -> str:
    """state 의 '나' 항목: 누가 나이고, 채팅에서 어떤 말로 부르면 나를 향한 말인지."""
    words, ko, guessed = _my_words(me, my_name)
    champion = me.champion if me else None
    if not words:
        return "나 = 누구인지 모름 (닉네임·챔피언을 모른다). 이때는 고소 단계(2)를 고르지 않는다. 신고 기준은 그대로다."
    name = me.name if me else my_name
    head = "나 = 닉네임 모름" if name == UNKNOWN_NAME else f"나 = 닉네임 '{name}'"
    if champion:
        head += f" · 챔피언 {champion}"
    if ko:
        head += f" · 포지션 {ko}" + (" (챔피언의 주 라인으로 추정)" if guessed else "")
    if not champion and not ko:
        head += " · 챔피언·포지션은 모름 → 닉네임으로 부른 말만 나를 향한 말이다"
    return (
        f"{head}. 나를 부르는 말: {', '.join(repr(w) for w in words)}. "
        "이 말로 부른 채팅만 나를 향한 말이다. 다른 닉네임·챔피언·포지션을 부른 말과, 이름 없이 '너/니' 로만 부른 말은 "
        "나를 향한 말이 아니다 (나를 부르며 공격하던 말 바로 뒤에 이어진 말은 예외)."
    )


def member_label(speaker: str, champion: str | None, players: list[Player], my_name: str) -> str:
    me = next((p for p in players if p.is_me or p.name == my_name), None)
    member = next((p for p in players if p.name == speaker), None) or Player(name=speaker, champion=champion)
    return _player_line(member, me)


CALLS_ME = "[나를 부름] "  # 나를 부르는 말이 있는 줄 앞에 붙는 표시


def member_lines(lines: list[ChatMessage], my_words: list[str] | tuple[str, ...] = ()) -> str:
    """`00:15 팀: 정글 뭐하냐` — 시간은 이 멤버의 첫 채팅 기준. 나를 부르는 말이 있는 줄에는 `[나를 부름]` 을 붙인다."""
    start = lines[0].ts if lines else 0.0
    out = []
    for m in lines:
        sec = max(0, int(m.ts - start))
        mark = CALLS_ME if calls_me(m.text_norm, my_words) else ""
        out.append(
            f"{mark}{sec // 60:02d}:{sec % 60:02d} {'전체' if m.channel.value == 'all' else '팀'}: {m.text_norm}"
        )
    return "\n".join(out)


def calls_me(text: str, my_words: list[str] | tuple[str, ...]) -> bool:
    """문장에 나를 부르는 말이 낱말 첫머리로 있는가 ("가렌 엄마…", "탑텔 타줘"). "상대 탑" 은 상대 팀이라 뺀다.

    낱말만 보고 붙이는 표시다. 누구에게 한 말인지·얼마나 나쁜지는 Jev 가 판단한다.
    """
    for word in my_words:
        for found in re.finditer(re.escape(word), text):
            start = found.start()
            if start > 0 and re.match(r"[가-힣A-Za-z0-9]", text[start - 1]):
                continue  # 다른 낱말의 중간 ("상대탑"·"스탑")
            if text[:start].rstrip().endswith("상대"):
                continue
            return True
    return False


@cache
def _member_examples() -> list[str]:
    """예시 멤버 전부(제외 목록 빼고). 신고 멤버와 정상 멤버를 번갈아 넣어, 상한을 두면 한쪽으로 치우치지 않게 한다."""
    limit = int(_float_env(MEMBER_EXAMPLE_CHARS_VAR, 0)) or None
    rows = [m for m in _examples().MEMBERS if m[0] not in _excluded]
    positive = [m for m in rows if m[3]]
    negative = [m for m in rows if not m[3] and m[5]] + [m for m in rows if not m[3] and not m[5]]
    ordered = [m for pair in zip_longest(positive, negative) for m in pair if m is not None]
    out, total = [], 0
    for _, _, text, report, complaint, _, why in ordered:
        verdict = MEMBER_CRITERIA[member_verdict(report, complaint)].split(":")[0]
        item = f"{text}\n정답: {verdict}" + (f" ({why})" if why else "")
        if limit is not None and total + len(item) > limit:
            break
        out.append(item)
        total += len(item)
    return out


def build_member_examples(source_dir: Path = SOURCE_DIR) -> list[tuple[str, str, str, bool, bool, bool, str]]:
    """라벨 게임 → 멤버별 예시. 맞장구·동조로만 신고된 멤버는 뺀다 (데모에서 판단하지 않음)."""
    from clean_chat.modules.analyze.judge_evaluate import to_request  # 순환 import 를 피하려고 함수 안에서

    rough = (*lexicon.PROFANITY, *lexicon.FAMILY_INSULT, *lexicon.SEXUAL)
    out: list[tuple[str, str, str, bool, bool, bool, str]] = []
    for name in GAME_SOURCES:
        path = source_dir / name
        for line in _lines(path) if path.exists() else []:
            game = json.loads(line)
            if "labels" not in game:
                continue
            req = to_request(game)
            me = next((p for p in req.players if p.is_me or p.name == req.my_name), None)
            by: dict[str, list[ChatMessage]] = {}
            for m in req.messages:
                if not m.is_me and m.speaker != req.my_name:
                    by.setdefault(m.speaker, []).append(m)
            for speaker, msgs in by.items():
                label = (game.get("labels") or {}).get(speaker) or {}
                why = label.get("reason", "")
                if label and any(w in why for w in _AGREE_ONLY):
                    continue
                member = next((p for p in req.players if p.name == speaker), Player(name=speaker))
                head = f"나 = {_player_line(me, me) if me else req.my_name} · 이 멤버 = {_player_line(member, me)}"
                hard = any(
                    any(w in m.text_norm for w in rough)
                    or lexicon.BLAME.search(m.text_norm)
                    or lexicon.KILL_TALK.search(m.text_norm)
                    for m in msgs
                )
                out.append(
                    (
                        name,
                        game["id"],
                        f"{head}\n{member_lines(msgs, _my_words(me, req.my_name)[0])}",
                        bool(label.get("report")),
                        bool(label.get("complaint")),
                        bool(hard),
                        why,
                    )
                )
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Jev 예시 만들기 · state 크기 확인")
    ap.add_argument("command", choices=["build", "stats"])
    ap.add_argument("--exclude", nargs="*", default=[], help="stats 에서 뺄 출처 파일 이름")
    args = ap.parse_args(argv)
    if args.command == "build":
        n_sentences, n_games = write_examples()
        print(f"{EXAMPLES_FILE.name}: 예시 문장 {n_sentences}개 · 예시 게임 {n_games}판")
        return 0
    exclude_sources(args.exclude)
    msg = ChatMessage(
        id="x", ts=0.0, source="demo", channel="team", speaker="화자", text="예시", text_norm="예시", raw="예시"
    )
    impl_chars = len(
        json.dumps({"state": impl_state(AnalyzeRequest(message=msg)), "q": impl_questions()}, ensure_ascii=False)
    )
    judge_chars = len(json.dumps(judge_state([msg], [], "나"), ensure_ascii=False))
    print(f"impl 요청 약 {impl_chars:,}자 · judge state 약 {judge_chars:,}자 (+ 이번 판 대화)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
