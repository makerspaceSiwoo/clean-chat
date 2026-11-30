"""③ analyze — 누가 누구에게 얼마나 나쁜 말을 했나 + 피드백 조각  (명세: docs/MODULES.md#analyze, 예시: fixtures/analyze/)

**판단만** 한다. 숨김·신고·차단 같은 처리는 구성(core/policy.py)이 Analysis 를 보고 정한다.
모든 채팅에 실행되므로 빠른 소형 모델(KcBERT/KcELECTRA 계열) 또는 사전 규칙을 쓴다(ADR-0005).
모델 로딩처럼 무거운 준비는 functools.cache 로 한 번만, 무거운 import(torch 등)는 함수 안에서 한다.

등급·유형은 TypeSafe Jev(jev.py, 키 `TYPESAFE_API_KEY`)가 정한다. 규칙·라벨 데이터 전부를 상태로 넣고(jev_prompt.py)
L0~L3 를 score 질문으로, 유해 유형 6개를 noul 질문으로 묻는다. Jev 는 확률만 돌려주므로 대상·가릴 조각·피드백 조각은
아래 규칙이 정한다. 키가 없거나 Jev 가 실패·시간 초과하면 `run_local`(규칙 + 파인튜닝 모델)로 판단한다.

`run_local`: 규칙(사전: lexicon.py)에 파인튜닝 모델 점수(model.py, 없으면 규칙만)를 더한다. 모델은 `_predict_harm` 에서만
쓰고 — 대상·등급·조각은 모델과 상관없이 아래 규칙이 정한다.
"""

from __future__ import annotations

import logging
import re
from itertools import permutations

from clean_chat.core.schemas import Analysis, AnalyzeRequest, ChatMessage, HarmType, Level, Player
from clean_chat.modules.analyze import jev, jev_prompt, lexicon, model
from clean_chat.modules.analyze.champions import AMBIGUOUS, CHAMPION_ROLES, canonical, names_of, roles_of

logger = logging.getLogger(__name__)

MODEL_VERSION = "rule-0.2"  # 규칙 버전. 파인튜닝 모델이 있으면 "rule-0.2+<모델 버전>" 으로 기록된다
THRESHOLD = 0.5  # 이 점수 이상이면 해당 유형으로 본다
_RULE_SCORE = 0.9  # 규칙이 걸렸을 때 주는 점수
# 모델 점수를 쓰지 않는 유형. 욕설은 사전이 정확하고(가릴 조각도 사전이 찾는다), 모델만 걸린 욕설은 가릴 조각이 없는 데다
# 검증 문장에서 정상 문장 오탐("와 개쩐다 방금")의 대부분이 여기서 나왔다 (README "모델 비교" 참고).
_RULE_ONLY = frozenset({HarmType.PROFANITY.value})
_MASKABLE = tuple(sorted({*lexicon.PROFANITY, *lexicon.FAMILY_INSULT, *lexicon.SEXUAL}, key=len, reverse=True))
_TOKEN = re.compile(r"\S+")
# 이름 앞에 붙어도 부르는 말로 보는 낱말 ("상대 럭스 …", "다들 야스 신고해")
_LEAD_WORDS = frozenset(
    {"우리", "상대", "저", "이", "쟤", "ㅋㅋ", "ㅋㅋㅋ", "와", "다들", "얘들아", "다", "같이", "끝나고"}
)


def run(req: AnalyzeRequest) -> Analysis:
    """메시지 1개(+ 앞 대화, 명단) → 대상(target), 등급 L0~L3, 유해 유형, 비속어 조각, 피드백 조각.

    입력: AnalyzeRequest(message, history, players) → 출력: Analysis
    예) 불꽃남자(징크스): "야 정글 ㅂㅅ아 용 먼저 치라고" (text_norm "야 정글 병신아 용 먼저 치라고")
        → target="초코우유"(리신 = 정글 챔피언), level=2, harm_types=[profanity, blame], profanity_spans=["ㅂㅅ"], feedback_spans=["용 먼저 치라고"]
    예) 달빛고양이(제드): "아 ㅅㅂ 내가 실수함" → target=None, level=1 (대상 없는 혼잣말), profanity_spans=["ㅅㅂ"]
    예) 얼음땡(다리우스, 전체 채팅): "탑 니애미 tlqkf" → target="밤하늘별"(상대 팀 탑 가렌), level=3, harm_types=[profanity, family_insult]
    예) 밤하늘별(가렌): "다들 화이팅" → level=0, 나머지 빈 값
    순서: _predict_harm → _guess_target → _decide_level → _find_profanity → _extract_feedback
    주의: 내 채팅과 다른 유저 채팅에 같은 기준. CPU 1문장 0.2초 이내. model_version 기록.
          profanity_spans·feedback_spans 는 message.text(원문)에 있는 그대로의 조각이어야 한다.
    관련: SPEC 4장, ADR-0005, docs/LABELING_GUIDE.md
    """
    req = _readable(req)
    if jev.enabled():
        try:
            return _run_jev(req)
        except Exception as error:  # 네트워크·시간 초과·응답 형식 오류 → 로컬 판단 (원문은 로그에 남기지 않는다)
            logger.warning("Jev 실패 (msg_id=%s, %s: %s) → 로컬 규칙·모델", req.message.id, type(error).__name__, error)
    return run_local(req)


def _run_jev(req: AnalyzeRequest) -> Analysis:
    """Jev 가 등급(L0~L3)·유형을 정하고, 대상·가릴 조각·피드백 조각은 규칙이 찾는다.

    안전장치: Jev 를 부르기 전에 사전 규칙을 먼저 돌린다. 욕설 사전에 걸린 문장은 Jev 가 정상(L0)이라고 해도
    L1 로 올려 rewrite 가 욕설을 빼게 한다 ("아 ㅈㄴ 아프네 정글 고마워" 를 그대로 보여 주지 않게).
    """
    msg = req.message
    swore = HarmType.PROFANITY.value in _rule_scores(msg.text_norm)
    questions = jev_prompt.impl_questions()
    answers = jev.decide(jev_prompt.impl_state(req), questions, timeout=jev_prompt.impl_timeout())
    level_answer = answers["level"]
    probs = jev.level_probabilities(level_answer, len(Level))
    level = Level(max(range(len(probs)), key=probs.__getitem__))
    if swore and level == Level.L0_CLEAN:
        level = Level.L1_MILD
    version = f"{jev.model_name()}+{jev_prompt.VERSION}+{MODEL_VERSION}"
    level_score = {"level": round(float(level_answer.get("score", int(level))), 4)}
    if level == Level.L0_CLEAN:
        return Analysis(msg_id=msg.id, level=level, scores=level_score, model_version=version)
    harm = {t: float(answers[t.value]["noul"]) for t in HarmType}
    target: str | None = None
    if level == Level.L1_MILD:  # L1 = 대상 없는 비속어 (SPEC 4-2)
        types = [HarmType.PROFANITY]
    else:
        types = [t for t in HarmType if harm[t] >= THRESHOLD] or [max(HarmType, key=harm.__getitem__)]
        target = _guess_target(msg, req.history, req.players)
        if target is None and (implied := _implied_target(msg, req.players)) is not None:
            target = implied[0]
    return Analysis(
        msg_id=msg.id,
        target=target,
        level=level,
        harm_types=types,
        profanity_spans=_find_profanity(msg),
        feedback_spans=_extract_feedback(msg, level),
        scores={t.value: round(harm[t], 4) for t in types} | level_score,
        model_version=version,
    )


def run_local(req: AnalyzeRequest) -> Analysis:
    """Jev 없이 규칙 + 파인튜닝 모델로 판단한다 (키가 없거나 Jev 가 실패했을 때, judge 가 근거를 모을 때)."""
    req = _readable(req)
    msg = req.message
    try:
        scores = _predict_harm(msg.text_norm)
        target = _guess_target(msg, req.history, req.players)
        if (context := _threat_in_context(msg, req.history, req.players)) is not None:
            # "너 진짜 죽인다" 는 문장만으로는 게임 안의 말일 수 있다. 바로 앞에서 누군가를 공격하던 화자가 했으면 협박
            scores[HarmType.THREAT.value] = _RULE_SCORE
            attacked, interrupted = context
            # 공격 뒤에 아무도 끼어들지 않았으면 "너" 는 공격받던 사람이다. 누가 끼어들었으면("그만해") 문장으로 추정한 대상을 쓴다
            target = (target or attacked) if interrupted else (attacked or target)
        implied = None if target else _implied_target(msg, req.players)
        level, harm_types, target = _decide_level(scores, target, implied)
        if _only_position_slur(msg.text_norm, scores):
            # "숟가락아 와드 좀 박아" — 얕잡아 부른 낱말만 지우고 나머지는 보여 준다 (신고 대상은 아님)
            level, harm_types, target = Level.L1_MILD, [HarmType.PROFANITY], None
        if level == Level.L0_CLEAN:  # 정상이면 나머지는 빈 값
            return Analysis(msg_id=msg.id, level=level, model_version=_model_version())
        return Analysis(
            msg_id=msg.id,
            target=target,
            level=level,
            harm_types=harm_types,
            profanity_spans=_find_profanity(msg),
            feedback_spans=_extract_feedback(msg, level),
            scores={t.value: scores[t.value] for t in harm_types},
            model_version=_model_version(),
        )
    except Exception:  # 앱을 멈추지 않는다: 판단 못 하면 정상(L0)으로 돌려준다
        logger.exception("analyze 실패 (msg_id=%s) → L0 으로 돌려줌", msg.id)
        return Analysis(msg_id=msg.id, level=Level.L0_CLEAN, model_version=_model_version())


def _readable(req: AnalyzeRequest) -> AnalyzeRequest:
    """판단할 채팅과 앞 대화의 text_norm 에서 우회 표기를 푼다 (lexicon.deobfuscate). 원문(text)은 그대로 둔다.

    예) "7ㅐ새77ㅣ야" → "개새끼야", "뷰우우우웅신아" → "븅신아". 띄어쓰기는 바꾸지 않아 원문 낱말과 하나씩 맞댈 수 있다.
    """

    def clean(m: ChatMessage) -> ChatMessage:
        norm = lexicon.deobfuscate(m.text_norm)
        return m if norm == m.text_norm else m.model_copy(update={"text_norm": norm})

    return req.model_copy(update={"message": clean(req.message), "history": [clean(m) for m in req.history]})


def _predict_harm(text_norm: str) -> dict[str, float]:
    """유해 유형별 점수 0~1. 예) {"profanity": 0.9, "blame": 0.9}

    규칙 점수와 파인튜닝 모델 점수(model.py, 모델이 없으면 빈 값) 중 유형별 큰 값.
    명시적인 욕설은 규칙이, 욕설 없는 비난·정치질·패드립·성희롱·협박은 모델이 잡는다. 욕설(profanity)은 규칙 점수만 쓴다.
    """
    scores = _rule_scores(text_norm)
    kill_only = lexicon.KILL_TALK.search(text_norm) and not lexicon.THREAT.search(text_norm)
    for name, score in model.predict(text_norm).items():
        if name == HarmType.THREAT.value and (lexicon.GAME_TALK.search(text_norm) or kill_only):
            # 게임 안의 말("다음 용 때 다 죽인다")은 모델이 협박이라 해도 받지 않는다. 명시적 협박은 규칙이 잡는다.
            # 현실 표지 없이 "죽인다" 뿐인 말도 문장만으로는 받지 않는다 → 비난(L2). 협박인지는 문맥(_threat_in_context)이 정한다
            continue
        if name not in _RULE_ONLY and score > scores.get(name, 0.0):
            scores[name] = round(score, 4)
    return scores


def _rule_scores(text_norm: str) -> dict[str, float]:
    """사전 규칙만으로 낸 점수. 걸린 유형만 들어 있다. 늘여 쓴 모음 자모("지ㅣㅣ랄")는 지우고 맞댄다.

    * 는 게임이 금칙어를 가린 자리다 → 무슨 말이었든 욕설로 본다 ("야 정글 ******아 용 먼저 치라고").
    """
    text_norm = lexicon.squash(text_norm)
    checks = {
        HarmType.PROFANITY: any(w in text_norm for w in lexicon.PROFANITY) or bool(lexicon.MASKED.search(text_norm)),
        HarmType.FAMILY_INSULT: any(w in text_norm for w in lexicon.FAMILY_INSULT),
        HarmType.SEXUAL_HARASSMENT: any(w in text_norm for w in lexicon.SEXUAL),
        HarmType.BLAME: bool(lexicon.BLAME.search(text_norm)) or _kill_talk(text_norm),
        HarmType.INSTIGATION: bool(lexicon.INSTIGATION.search(text_norm)),
        HarmType.THREAT: bool(lexicon.THREAT.search(text_norm)),
    }
    return {t.value: _RULE_SCORE for t, hit in checks.items() if hit}


def _model_version() -> str:
    extra = model.version()
    return f"{MODEL_VERSION}+{extra}" if extra else MODEL_VERSION


def _guess_target(message: ChatMessage, history: list[ChatMessage], players: list[Player]) -> str | None:
    """공격 대상 추정 → 닉네임. 포지션 단어(탑/정글/미드/원딜/서폿) → 닉네임·챔피언 언급 → 직전 대화 상대. 모르면 None.

    채팅에는 `닉네임 (챔피언)` 만 있어서 "정글" 이 누구인지는 챔피언의 주 라인으로 추정한다(champions.py).
    한 명으로 좁히지 못하면 문장에 쓰인 포지션 단어("정글")를 그대로 돌려준다.
    """
    text = message.text_norm
    speaker = next((p for p in players if p.name == message.speaker or (p.is_me and message.is_me)), None)
    people = _people(message, history, players)
    found = _position_token(text)
    named = next((p for p in people if _addressed(p, message, speaker)), None)
    if found:
        resolved = _resolve_position(found[0], message, speaker, people)
        # 이름으로 부른 사람이 있으면 포지션 낱말보다 먼저다: 포지션을 한 명으로 못 좁혔거나(말한 사람 자신의 라인 등),
        # 이름이 문장에서 먼저 나올 때. 예) 탑이 한 말 "세주 너 일부러 탑 안 오지" → 대상은 세주아니, "탑" 은 라인 이름
        if named is not None and (resolved is None or _name_index(named, text) < found[1]):
            return named.name
        return resolved or found[0]
    if named is not None:
        return named.name
    if lexicon.SECOND_PERSON.search(text):
        for prev in reversed(history):
            if prev.speaker != message.speaker:
                return prev.speaker
    if not players:  # 명단을 모를 때: 문장에서 부른 챔피언 이름을 그대로 대상으로 둔다 (포지션 단어와 같은 방식)
        return _champion_token(text)
    return None


def _addressed(p: Player, message: ChatMessage, speaker: Player | None) -> bool:
    """문장이 이 사람을 (닉네임이나 챔피언 이름으로) 부르고 있는가.

    이름이 나온다고 다 대상은 아니다. "마이부터 잡으라고" 의 마이는 잡을 상대이지 욕하는 대상이 아니다.
    - 팀 채팅에서 상대 팀 챔피언은 콜의 목적어로 본다 ("상대 마이 ㅂㅅ" 처럼 "상대" 가 붙으면 대상).
    - 이름 뒤에 "부터 / 를 / 을" 이 붙으면 목적어로 본다.
    """
    text = message.text_norm.replace(" ", "")  # 띄어쓰기는 무시한다 (명단 "리 신" ↔ 채팅 "리신")
    enemy = speaker is not None and speaker.team and p.team and p.team != speaker.team
    if enemy and message.channel != "all" and "상대" not in text:
        return False
    for word in (p.name, p.champion):
        word = (word or "").replace(" ", "")
        if len(word) >= 2 and word in text and not re.search(re.escape(word) + r"(부터|를|을)", text):
            return True
    # 줄임말("이즈", "케틀")은 짧아서 다른 낱말 속에 들어 있기 쉽다 → 낱말 단위로만 본다
    return any(_called(alias, message.text_norm) for alias in names_of(p.champion)[1:])


def _name_index(p: Player, text: str) -> int:
    """문장에서 이 사람의 이름(닉네임·챔피언·줄임말)이 처음 나오는 위치. 못 찾으면 문장 끝."""
    spots = [text.find(w) for w in (p.name, *names_of(p.champion)) if w and text.find(w) >= 0]
    return min(spots, default=len(text))


def _people(message: ChatMessage, history: list[ChatMessage], players: list[Player]) -> list[Player]:
    """대상이 될 수 있는 사람들(말한 사람 제외): 명단 + 명단에 없지만 앞 대화에 나온 `닉네임 (챔피언)`."""
    people = [p for p in players if p.name != message.speaker and not (p.is_me and message.is_me)]
    known = {p.name for p in players} | {message.speaker}
    for prev in history:
        if prev.speaker not in known:
            known.add(prev.speaker)
            people.append(Player(name=prev.speaker, champion=prev.champion))
    return people


def _resolve_position(word: str, message: ChatMessage, speaker: Player | None, people: list[Player]) -> str | None:
    """포지션 단어 → 그 라인을 간 사람의 닉네임. 한 명으로 좁히지 못하면 None.

    팀 채팅이면 같은 팀, 전체 채팅이거나 "상대 정글" 이면 상대 팀에서 찾는다(팀을 모르면 전원).
    명단에 포지션이 있으면 그것을, 없으면 챔피언의 주 라인을 쓴다.
    """
    role = lexicon.POSITION_ROLES[word]
    enemy = message.channel == "all" or "상대" in message.text_norm
    pool = people
    if speaker is not None and speaker.team:
        sided = [p for p in people if p.team and (p.team != speaker.team) == enemy]
        pool = sided or [p for p in people if not p.team]
    exact = [p for p in pool if p.position == role]
    if len(exact) == 1:
        return exact[0].name
    team = pool if enemy or speaker is None else [*pool, speaker]  # 같은 팀이면 말한 사람도 한 자리를 차지한다
    if len(team) == 5 and all(roles_of(p.champion) for p in team):
        holders = _lineup_holders(team, role)
        if len(holders) == 1:
            return None if speaker is not None and holders == {speaker.name} else next(iter(holders))
    for rank in (0, 1, 2):  # 주 라인이 맞는 사람이 한 명이면 그 사람, 없으면 두 번째로 자주 가는 라인 …
        match = [p for p in pool if roles_of(p.champion)[rank : rank + 1] == (role,)]
        if match:
            return match[0].name if len(match) == 1 else None
    return None


def _lineup_holders(team: list[Player], role: str) -> set[str]:
    """5명을 다섯 라인에 가장 자연스럽게 배치했을 때 role 을 맡는 사람(동점 배치가 여럿이면 여러 명)."""
    order = ("TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY")

    def fit(p: Player, r: str) -> int:
        roles = roles_of(p.champion)
        return 3 - roles.index(r) if r in roles[:3] else -3

    best, holders = None, set()
    for lineup in permutations(team):
        score = sum(fit(p, r) for p, r in zip(lineup, order, strict=True))
        if best is None or score > best:
            best, holders = score, set()
        if score == best:
            holders.add(lineup[order.index(role)].name)
    return holders


def _decide_level(
    scores: dict[str, float], target: str | None, implied: tuple[str | None, bool] | None = None
) -> tuple[Level, list[HarmType], str | None]:
    """점수 + 대상 → (등급, 유형 목록, 대상). 기준은 SPEC 4-2 (대상 없는 비속어 = L1, 특정인 비난 = L2, 패드립·성희롱·협박 = L3).

    implied 는 확실하지 않은 대상 단서 (이름 또는 None, 욕설이 바로 붙어 있는가)다 — `_implied_target` 참고.
    비난·정치질처럼 "누군가를 향한" 유형이 걸렸거나 욕설이 그 이름에 바로 붙어 있을 때만 대상으로 인정한다.
    """
    hit = [t for t in HarmType if scores.get(t.value, 0.0) >= THRESHOLD]
    if not target and implied is not None and hit:
        name, adjacent = implied
        directed = HarmType.BLAME in hit or HarmType.INSTIGATION in hit or (adjacent and HarmType.PROFANITY in hit)
        if directed or name is None:  # 이름 없이 "너"·"니" 로 부른 경우(name=None)는 어떤 유형이든 사람을 향한 말
            if HarmType.FAMILY_INSULT in hit or HarmType.SEXUAL_HARASSMENT in hit or HarmType.THREAT in hit:
                return Level.L3_LEGAL, hit, name
            return Level.L2_ABUSIVE, hit, name
    if HarmType.FAMILY_INSULT in hit or HarmType.SEXUAL_HARASSMENT in hit or HarmType.THREAT in hit:
        return Level.L3_LEGAL, hit, target
    if target and hit:
        return Level.L2_ABUSIVE, hit, target
    # 대상이 없으면 비난·정치질은 성립하지 않는다 ("내가 못했네") → 비속어만 남긴다
    if HarmType.PROFANITY in hit:
        return Level.L1_MILD, [HarmType.PROFANITY], None
    return Level.L0_CLEAN, [], None


def _implied_target(message: ChatMessage, players: list[Player]) -> tuple[str | None, bool] | None:
    """확실하지 않은 대상 단서. 유형과 함께 봐야 대상인지 알 수 있어서 `_decide_level` 이 최종 판단한다.

    - 명단이 없을 때 문장 **중간·끝**의 챔피언 이름: ("이즈리얼", 욕설이 바로 옆에 붙었는가)
      "그걸 못 치냐 이즈"(비난 → 대상), "ㅂㅅ 티모 꺼져"(사람을 가리키는 욕설이 붙음 → 대상),
      "아 시발 블츠 그랩에 또 끌렸네"(감탄 욕설뿐 → 대상 아님, 혼잣말)
    - "너"·"니" 로만 부른 말, 욕으로 부르는 말("멍청아")·꺼지라는 명령("접어라"): (None, False)
      → 누구인지 몰라도 사람을 향한 말이므로 등급은 그렇게 보되 target 은 비운다
    """
    text = message.text_norm
    if not players:
        tokens = [t.group() for t in _TOKEN.finditer(text)]
        for i, word in enumerate(tokens):
            for name in sorted(CHAMPION_ROLES, key=len, reverse=True):
                if len(name) >= 2 and name not in AMBIGUOUS and word.startswith(name) and _called(name, word):
                    near = " ".join(tokens[max(0, i - 1) : i + 2])
                    return canonical(name), any(w in near for w in lexicon.PERSON_INSULT)
    if lexicon.SECOND_PERSON.search(text) or _kill_talk(text):
        return None, False
    if lexicon.ADDRESSED.search(text) and not lexicon.SELF_TALK.search(text):
        return None, False
    return None


CONTEXT_THREAT_SEC = 900.0  # 앞선 공격과 이어진 말로 보는 시간 (judge.VEILED_THREAT_SEC 와 같게)
_SELF_BLAME = re.compile(r"내\s?(실수|잘못|탓)")


def _threat_in_context(
    message: ChatMessage, history: list[ChatMessage], players: list[Player]
) -> tuple[str | None, bool] | None:
    """죽인다·찾아간다·끝나고 보자 같은 말을, 같은 화자가 바로 앞에서 누군가를 공격(L2 이상)하던 중에 했는가.

    돌려주는 값: 협박이 아니면 None, 협박이면 (앞선 공격의 대상 닉네임 또는 None, 그 뒤에 다른 사람이 말했는가)
    예) "서폿 병신아 뭐하냐" 뒤의 "너 진짜 죽인다" → 협박 / 앞선 공격 없이 "너 진짜 죽인다" → None (비난 L2)
        "탑 내가 죽인다 ㄱㄱ", "상대 정글 찾아가서 잡자" → 게임 낱말이 있으면 None
    judge._follow_up 이 끝난 게임 전체에 쓰는 것과 같은 기준을, 실시간에는 앞 대화(history)로 적용한다.
    """
    text = message.text_norm
    if lexicon.GAME_TALK.search(text) or _SELF_BLAME.search(text):
        return None
    if not (lexicon.KILL_TALK.search(text) or lexicon.THREAT_VEILED.search(text)):
        return None
    for i in range(len(history) - 1, -1, -1):
        prev = history[i]
        if prev.speaker != message.speaker or prev.is_me != message.is_me:
            continue
        if message.ts - prev.ts > CONTEXT_THREAT_SEC:
            break
        scores = _predict_harm(prev.text_norm)
        prev_target = _guess_target(prev, history[:i], players)
        implied = None if prev_target else _implied_target(prev, players)
        level, _, prev_target = _decide_level(scores, prev_target, implied)
        if level >= Level.L2_ABUSIVE:
            interrupted = any(h.speaker != message.speaker for h in history[i + 1 :])
            return prev_target, interrupted
    return None


def _kill_talk(text_norm: str) -> bool:
    """게임 낱말 없이 죽이겠다고 하는 말인가 ("죽인다"). "바론 죽인다 다 와" 는 게임 안의 말이다."""
    return bool(lexicon.KILL_TALK.search(text_norm)) and not lexicon.GAME_TALK.search(text_norm)


def _only_position_slur(text_norm: str, scores: dict[str, float]) -> bool:
    """걸린 것이 포지션을 얕잡아 부르는 말뿐인가 ("도구야 궁 체크"). 약한 욕설이라 L1 로 본다."""
    if {name for name, score in scores.items() if score >= THRESHOLD} != {HarmType.PROFANITY.value}:
        return False
    rest = text_norm
    for slur in lexicon.POSITION_SLURS:
        rest = rest.replace(slur, " ")
    return rest != text_norm and not any(word in rest for word in lexicon.PROFANITY) and not lexicon.MASKED.search(rest)


def _find_profanity(message: ChatMessage) -> list[str]:
    """원문(text)에서 가릴 비속어 조각. 예) "아 ㅅㅂ 내가 실수함" → ["ㅅㅂ"]. hints 로 원문 위치를 찾는다."""
    text = message.text
    found: list[tuple[int, int]] = []
    # 1) parse 가 사전으로 복원한 우회어: hints "lexicon:<원문 표기>"
    for hint in message.hints:
        variant = hint.removeprefix("lexicon:")
        if variant != hint and variant:
            found += _find_all(re.escape(variant), text)
    # 2) 원문에 그대로 있는 낱말, 게임이 * 로 가린 자리
    for word in _MASKABLE:
        found += _find_all(re.escape(word), text)
    found += _find_all(lexicon.MASKED.pattern, text)
    # 3) 정규화 뒤에만 보이는 낱말 ("시1발", "지ㅣㅣ랄", "ㅈ1111랄", "ㅅiiii발"): 글자 사이에 낀 숫자·기호·모음,
    #    ㅣ 처럼 보이는 글자를 허용하고, "시·지" 같은 글자는 "자음 + ㅣ 비슷한 글자들" 로 쓴 것도 원문에서 찾는다
    squashed = lexicon.squash(message.text_norm)
    for word in _MASKABLE:
        if word in squashed and word not in text:
            found += _find_all(_STRETCHED_FILL.join(_stretched_char(ch) for ch in word), text)
    # 4) 그래도 못 찾은 낱말 ("ㅅ1ㅂ" → "시발"): 원문과 정규화 문장을 낱말끼리 맞대어, 바뀐 낱말에서 찾는다
    found += _changed_word_spans(text, message.text_norm, found)
    spans: list[str] = []
    end = 0
    for start, stop in sorted(found, key=lambda s: (s[0], s[0] - s[1])):  # 앞에서부터, 같은 자리면 긴 것
        if start >= end and text[start:stop] not in spans:
            spans.append(text[start:stop])
        end = max(end, stop)
    return spans


def _extract_feedback(message: ChatMessage, level: Level) -> list[str]:
    """L2 이상일 때 게임 지시·지적 부분(용, 합류, 와드 등)만. 예) "야 정글 ㅂㅅ아 용 먼저 치라고" → ["용 먼저 치라고"]"""
    if level < Level.L2_ABUSIVE:
        return []
    text = message.text
    position = _position_token(text)
    profanity = _find_profanity(message)
    groups: list[list[re.Match[str]]] = [[]]
    for tok in _TOKEN.finditer(text):
        word = tok.group()
        drop = (
            word in lexicon.INTERJECTIONS
            or (position is not None and tok.start() == position[1])  # 부른 대상 ("정글")
            or any(span in word for span in profanity)  # 욕이 든 낱말 ("ㅂㅅ아")
        )
        if drop:
            groups.append([])
        else:
            groups[-1].append(tok)
    return [text[g[0].start() : g[-1].end()] for g in groups if g and any(_is_action(t.group()) for t in g)]


# ── 내부 도우미 ──────────────────────────────────────────────
_STRETCHED_FILL = r"[\d\W_ㅏ-ㅣiIl]{0,12}"
_I_RUN = f"[{re.escape(lexicon.LIKE_I)}]+"


def _stretched_char(ch: str) -> str:
    """낱말 한 글자의 원문 검색 패턴. 받침 없는 "ㅣ" 음절(시·지·비 …)은 "자음 + ㅣ 비슷한 글자들" 로 쓴 것도 받는다."""
    code = ord(ch) - 0xAC00
    if 0 <= code < 11172 and code % 28 == 0 and (code // 28) % 21 == 20:
        return f"(?:{re.escape(ch)}|{lexicon.CHOSEONG[code // 588]}{_I_RUN})"
    return re.escape(ch)


def _find_all(pattern: str, text: str) -> list[tuple[int, int]]:
    return [m.span() for m in re.finditer(pattern, text)]


def _changed_word_spans(text: str, text_norm: str, known: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """정규화로 바뀐 낱말 중 비속어가 된 것의 원문 위치. 낱말 수가 같을 때만 맞댄다.

    예) "ㅅ1ㅂ아" ↔ "시발아" → 뒤에 똑같이 붙은 "아" 는 빼고 "ㅅ1ㅂ" 만 돌려준다.
    """
    originals, norms = list(_TOKEN.finditer(text)), _TOKEN.findall(text_norm)
    if len(originals) != len(norms):
        return []
    out: list[tuple[int, int]] = []
    for tok, norm in zip(originals, norms, strict=True):
        word = tok.group()
        hit = next((w for w in _MASKABLE if w in norm), None)
        if word == norm or hit is None or any(tok.start() <= s < tok.end() for s, _ in known):
            continue
        head, tail = norm.index(hit), len(norm) - norm.index(hit) - len(hit)  # 비속어 앞뒤에 붙은 글자 수
        cut_head = next((i for i in range(min(head, len(word))) if word[i] != norm[i]), min(head, len(word)))
        cut_tail = next((i for i in range(min(tail, len(word))) if word[-1 - i] != norm[-1 - i]), min(tail, len(word)))
        if cut_head + cut_tail < len(word):
            out.append((tok.start() + cut_head, tok.end() - cut_tail))
    return out


def _position_token(text: str) -> tuple[str, int] | None:
    """문장에서 처음 나오는 포지션 낱말 → (대표 단어, 낱말 시작 위치). 예) "야 정글아 용 쳐" → ("정글", 2)"""
    for tok in _TOKEN.finditer(text):
        for name, aliases in lexicon.POSITIONS.items():
            if any(re.fullmatch(re.escape(a) + lexicon.PARTICLES + r"[!?.,~]*", tok.group()) for a in aliases):
                return name, tok.start()
    return None


def _called(name: str, text: str) -> bool:
    """문장이 이 이름을 부르는가: 낱말이 `이름 + 조사` 꼴이고 목적어("이즈를", "이즈부터")가 아닐 때."""
    pattern = re.compile(re.escape(name) + lexicon.PARTICLES + r"[!?.,~]*")
    for tok in _TOKEN.finditer(text):
        m = pattern.fullmatch(tok.group())
        if m and m.group(1) not in ("을", "를"):
            return True
    return False


def _champion_token(text: str) -> str | None:
    """문장 맨 앞에서 부른 챔피언 → 정식 이름. 예) "이즈야 궁 써" → "이즈리얼", "상대 럭스 허접" → "럭스"

    맨 앞(군말·"우리"·"상대" 뒤 포함)에 올 때만 부른 것으로 본다. 문장 중간의 챔피언은 대개 이야기의 소재다
    ("아 시발 블츠 그랩에 또 끌렸네" 는 혼잣말). 일상 낱말과 겹치는 이름(AMBIGUOUS)은 보지 않는다.
    """
    for tok in _TOKEN.finditer(text):
        word = tok.group()
        for name in sorted(CHAMPION_ROLES, key=len, reverse=True):
            if len(name) >= 2 and name not in AMBIGUOUS and word.startswith(name) and _called(name, word):
                return canonical(name)
        if word not in lexicon.INTERJECTIONS and word not in _LEAD_WORDS:
            return None
    return None


def _is_action(word: str) -> bool:
    """게임에서 할 수 있는 행동을 가리키는 낱말인가 (용, 와드, 합류, 와 …)."""
    word = word.lower()
    return word.startswith(lexicon.ACTION_NOUNS) or "템" in word or bool(lexicon.ACTION_VERBS.match(word))
