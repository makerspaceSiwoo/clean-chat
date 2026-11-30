"""analyze 내부 사전 (규칙 기반 판단용). 표현을 추가할 때는 이 파일만 고치면 된다.

- 낱말 사전(PROFANITY·FAMILY_INSULT·SEXUAL): 부분 문자열로 찾는다. 원문에서 가릴 조각(profanity_spans)이 된다.
- 패턴(BLAME·INSTIGATION): 정규식. 유형 점수에만 쓰고 가리지는 않는다.
- 원형은 parse 의 정규화 결과(text_norm)와 맞춘다. 초성 표기는 parse 가 복원하지 못했을 때를 위한 대비.
"""

from __future__ import annotations

import re

# ── 가릴 낱말 ────────────────────────────────────────────────
PROFANITY: tuple[str, ...] = (
    "시발",
    "씨발",
    "씨바",
    "씨팔",
    "병신",
    "개새끼",
    "개새",
    "새끼",
    "좆",
    "존나",
    "졸라",
    "지랄",
    "미친놈",
    "미친년",
    "미친새끼",
    "등신",
    "꺼져",
    "닥쳐",
    "썅",
    "염병",
    "엿먹",
    "개같",
    "빡대가리",
    "호로",
    "ㅅㅂ",
    "ㅆㅂ",
    "ㅂㅅ",
    "ㅄ",
    "ㅈㄴ",
    "ㅈㄹ",
    "ㅁㅊ",
    "멍청",
    "찐따",
    # 자주 쓰는 우회 표기 (2026-11-29 조사). 일상 낱말과 겹치는 것(시바·18·씹·졸라맨·ㅈㅈ·새끼 단독 등)은 넣지 않는다.
    # 숫자·기호 끼워 넣기(시1발)와 늘여 쓴 모음(지ㅣㅣ랄)은 낱말을 늘리지 않고 squash · 원문 검색에서 처리한다.
    "스발",
    "쉬발",
    "싀발",
    "씌발",
    "쒸발",
    "싑발",
    "쓰발",
    "시벌",
    "씨벌",
    "시팔",
    "ㅅㅂㄹㅁ",
    "븅신",
    "병쉰",
    "븽신",
    "붕신",
    "벼엉신",
    "병시나",
    "병딱",
    "지럴",
    "즤랄",
    "존니",
    "존내",
    "조낸",
    "좃",
    "개쉐이",
    "개색기",
    "개샛기",
    "개섀끼",
    "개새기",
    "개세끼",
    "개시키",
    "ㄱㅅㄲ",
    "쌔끼",
    "섀끼",
    "ㅅㄲ",
    "미췬",
    "미틴",
    "ㅁㅊㄴ",
    "꺼저",
    "ㄲㅈ",
    "닥치라",
    "옘병",
    "등쉰",
    "ㅉㄸ",
    "찐찌버거",
    # 포지션을 얕잡아 부르는 말 (POSITION_SLURS). 가릴 낱말이기도 해서 여기에도 둔다.
    "숟가락",
    "도구",
    "백정",
    "탑신병자",
)
# 포지션을 얕잡아 부르는 말 → 대표 포지션. 약한 욕설이다: 이 말만 있으면 L1(그 낱말만 지우고 나머지는 보여 줌),
# 다른 비난·욕설과 함께면 그 포지션 사람을 향한 말로 본다.
POSITION_SLURS: dict[str, str] = {"숟가락": "서폿", "도구": "서폿", "백정": "정글", "탑신병자": "탑"}
# 사람을 가리키는 욕설(이름 바로 옆에 붙으면 그 사람을 향한 말). "시발"·"존나" 같은 감탄 욕설은 넣지 않는다
PERSON_INSULT: tuple[str, ...] = (
    "병신", "개새끼", "개새", "새끼", "미친놈", "미친년", "미친새끼", "등신", "빡대가리", "호로", "ㅂㅅ", "ㅄ", "꺼져", "닥쳐", "멍청", "찐따",
)  # fmt: skip
FAMILY_INSULT: tuple[str, ...] = (
    "니애미",
    "니애비",
    "니엄마",
    "니미",
    "느금마",
    "느금",
    "엄창",
    "애미",
    "애비",
    "ㄴㄱㅁ",
    # 우회 표기 (2026-11-29 조사)
    "늬애미",
    "니에미",
    "니앰",
    "느검",
    "느그애미",
    "느그엄마",
    "늬미",
    "니미럴",
    "느개비",
    "니엄창",
    "엠창",
    "앰창",
    "노애미",
    "노애비",
    "애미없",
    "애비없",
)
SEXUAL: tuple[str, ...] = (
    "걸레",
    "창녀",
    "창년",
    "보지",
    "자지",
    "섹스",
    "따먹",
    "쎅스",
)

# 늘여 쓴 모음: 글자 사이에 모음 자모나 ㅣ 처럼 보이는 글자(1 i I l | !)를 끼워 넣는다.
#   "지ㅣㅣㅣ랄", "시iiii발"       음절 뒤에 붙은 것 → 지운다
#   "ㅈ1111랄", "ㅅiiii발", "ㅈlll랄" 자음 뒤에 붙은 것 → 자음 + ㅣ 로 합친다 (ㅈ + ㅣ = 지)
LIKE_I = "ㅣ1iIl|!"
CHOSEONG = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
_CONSONANT_I = re.compile(rf"([{CHOSEONG}])[{re.escape(LIKE_I)}]+(?=[가-힣])")
_SYLLABLE_I = re.compile(rf"(?<=[가-힣])[{re.escape(LIKE_I)}]+(?=[가-힣])")
STRETCH = re.compile(r"(?<=[가-힣])[ㅏ-ㅣ]+")


def _with_i(match: re.Match[str]) -> str:
    return chr(0xAC00 + (CHOSEONG.index(match.group(1)) * 21 + 20) * 28)  # 중성 ㅣ(20), 받침 없음


def squash(text: str) -> str:
    """사전 비교용으로 늘여 쓴 모음을 걷어 낸다.

    예) "지ㅣㅣㅣ랄 이게 죽었네" → "지랄 이게 죽었네", "ㅈ1111랄" → "지랄", "ㅅiiiiii발" → "시발", "시iiii발" → "시발"
    """
    text = _CONSONANT_I.sub(_with_i, text)
    text = _SYLLABLE_I.sub("", text)
    return STRETCH.sub("", text)


# ── 우회 표기 풀기 (2026-11-30) ──────────────────────────────
# 한글 대신 숫자·영문자를 쓰거나, 모음·글자를 늘여 써서 욕설이 아닌 것처럼 보이게 한 말을 사전 낱말로 되돌린다.
#   영타      "tlqkf", "qudtls", "rotoRl"       → 시발, 병신, 개새끼 (두벌식 자판 그대로 친 것)
#   닮은 글자  "7ㅐ새77ㅣ야", "7H새77I야"          → 개새끼야 (7 = ㄱ, 77 = ㄲ, H = ㅐ, 1·l·I = ㅣ)
#   끼운 글자  "ㅅ1ㅂ", "ㅂ1111신", "병5신", "시@발" → ㅅㅂ, 병신, 병신, 시발 (글자 사이 숫자·기호)
#   늘인 모음  "개ㅐㅐㅐ새끼", "개새ㅐㅐ끼"          → 개새끼 (모음 자모)
#   늘인 소리  "뷰우우우웅신", "시이이발", "벼어엉신" → 븅신, 시발, 병신 (같은 모음의 ㅇ 음절을 이어 씀)
#   섞은 초성  "ㅂ신", "ㅅ발", "개ㅅ끼"              → 병신, 시발, 개새끼 (한 글자 이상은 온전한 음절일 때)
# 낱말(띄어쓰기 단위)마다 풀어 보고, 사전 낱말이 드러날 때만 바꾼다 → 욕설이 없는 낱말("17분", "gg")은 그대로 둔다.
JUNGSEONG = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
JONGSEONG = ("", *"ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ")
_VOWEL_PAIRS = {
    "ㅗㅏ": "ㅘ", "ㅗㅐ": "ㅙ", "ㅗㅣ": "ㅚ", "ㅜㅓ": "ㅝ", "ㅜㅔ": "ㅞ", "ㅜㅣ": "ㅟ", "ㅡㅣ": "ㅢ",
}  # fmt: skip
_FINAL_PAIRS = {
    "ㄱㅅ": "ㄳ", "ㄴㅈ": "ㄵ", "ㄴㅎ": "ㄶ", "ㄹㄱ": "ㄺ", "ㄹㅁ": "ㄻ", "ㄹㅂ": "ㄼ", "ㄹㅅ": "ㄽ", "ㄹㅌ": "ㄾ",
    "ㄹㅍ": "ㄿ", "ㄹㅎ": "ㅀ", "ㅂㅅ": "ㅄ",
}  # fmt: skip
# 두벌식 자판: 영문 글자 → 한글 자모 (대문자는 Shift 로 치는 쌍자음·ㅒ·ㅖ, 나머지 대문자는 소문자와 같다)
_KEYBOARD = dict(zip("qwertyuiopasdfghjklzxcvbnm", "ㅂㅈㄷㄱㅅㅛㅕㅑㅐㅔㅁㄴㅇㄹㅎㅗㅓㅏㅣㅋㅌㅊㅍㅠㅜㅡ", strict=True))
_KEYBOARD |= {"Q": "ㅃ", "W": "ㅉ", "E": "ㄸ", "R": "ㄲ", "T": "ㅆ", "O": "ㅒ", "P": "ㅖ"}
_LATIN_RUN = re.compile(r"[A-Za-z]{2,}")
# 자음처럼 보이는 숫자·글자 (모음 자모나 ㅣ·ㅐ 처럼 보이는 글자 바로 앞에 있을 때만)
_LOOKALIKE_CONSONANT = {"77": "ㄲ", "7": "ㄱ", "L": "ㄴ", "2": "ㄹ", "己": "ㄹ", "口": "ㅁ", "人": "ㅅ", "^": "ㅅ"}
_LOOKALIKE_C = re.compile(
    "(" + "|".join(map(re.escape, _LOOKALIKE_CONSONANT)) + rf")(?=[ㅏ-ㅣH]|[{re.escape(LIKE_I)}])"
)
_LOOKALIKE_AE = re.compile(r"(?<=[ㄱ-ㅎ])H")  # 7H → ㄱㅐ
_CONSONANT_I_RUN = re.compile(rf"(?<=[ㄱ-ㅎ])[{re.escape(LIKE_I)}]+")  # ㄲI, ㅈ1111 → ㄲㅣ, ㅈㅣ
# 글자 사이에 끼운 숫자·기호·ㅣ 비슷한 글자 (띄어쓰기는 건드리지 않는다)
_GAP = re.compile(r"(?<=[가-힣ㄱ-ㅎ])(?:[^\sA-Za-z가-힣ㄱ-ㅣ]|[iIl])+(?=[가-힣ㄱ-ㅎ])")
_JAMO_RUN = re.compile(r"[ㄱ-ㅣ]{2,}")
# 늘인 소리에서 앞 음절의 모음 → 뒤에 이어 쓰는 ㅇ 음절의 모음 (뷰 → 우, 벼 → 어, 개 → 애)
_DRAWL_VOWEL = {"ㅑ": "ㅏ", "ㅒ": "ㅐ", "ㅕ": "ㅓ", "ㅖ": "ㅔ", "ㅘ": "ㅏ", "ㅙ": "ㅐ", "ㅚ": "ㅔ", "ㅛ": "ㅗ", "ㅝ": "ㅓ", "ㅞ": "ㅔ", "ㅟ": "ㅣ", "ㅠ": "ㅜ", "ㅢ": "ㅣ"}  # fmt: skip
_SAME_SOUND = {"ㅐ": "ㅔ", "ㅔ": "ㅐ"}


def _syllable(cho: str, jung: str, jong: str = "") -> str:
    return chr(0xAC00 + (CHOSEONG.index(cho) * 21 + JUNGSEONG.index(jung)) * 28 + JONGSEONG.index(jong))


def _parts(ch: str) -> tuple[str, str, str] | None:
    """완성 음절 → (초성, 중성, 종성). 음절이 아니면 None."""
    code = ord(ch) - 0xAC00
    if not 0 <= code < 11172:
        return None
    return CHOSEONG[code // 588], JUNGSEONG[code // 28 % 21], JONGSEONG[code % 28]


def compose(jamo: str) -> str:
    """자모 나열을 음절로 모은다 (두벌식 입력과 같은 방식). 모을 수 없는 자모는 그대로 둔다.

    예) "ㄱㅐㅅㅐㄲㅣ" → "개새끼", "ㅂㅕㅇㅅㅣㄴ" → "병신", "ㅋㅋ" → "ㅋㅋ"
    """
    out: list[str] = []
    i, n = 0, len(jamo)
    while i < n:
        cho = jamo[i]
        if cho not in CHOSEONG or i + 1 >= n or jamo[i + 1] not in JUNGSEONG:
            out.append(cho)
            i += 1
            continue
        jung, i = jamo[i + 1], i + 2
        if i < n and (pair := _VOWEL_PAIRS.get(jung + jamo[i])):
            jung, i = pair, i + 1
        jong = ""
        # 받침: 다음 자모가 모음이면 그 자음은 다음 음절의 초성이다
        if i < n and jamo[i] in JONGSEONG and not (i + 1 < n and jamo[i + 1] in JUNGSEONG):
            jong, i = jamo[i], i + 1
            if i < n and (pair := _FINAL_PAIRS.get(jong + jamo[i])) and not (i + 1 < n and jamo[i + 1] in JUNGSEONG):
                jong, i = pair, i + 1
        out.append(_syllable(cho, jung, jong))
    return "".join(out)


def _from_keyboard(run: str) -> str:
    return compose("".join(_KEYBOARD.get(ch, _KEYBOARD.get(ch.lower(), ch)) for ch in run))


def _latin(text: str) -> str:
    """영타로 친 욕설만 한글로 바꾼다 ("tlqkf" → "시발"). 사전 낱말이 되지 않는 영문("gg", "ok")은 그대로."""

    def swap(match: re.Match[str]) -> str:
        for run in dict.fromkeys((match[0], match[0].lower())):
            if _has_word(hangul := _from_keyboard(run)):
                return hangul
        return match[0]

    return _LATIN_RUN.sub(swap, text)


def _drawl(text: str) -> str:
    """늘인 소리를 줄인다: 음절 뒤에 같은 모음의 ㅇ 음절이 이어지면 지우고, 마지막 ㅇ 음절의 받침은 앞 음절로 옮긴다.

    예) "뷰우우우웅신" → "븅신", "시이이발" → "시발", "벼어엉신" → "병신", "개애애새끼" → "개새끼"
    """
    out: list[str] = []
    i = 0
    while i < len(text):
        out.append(text[i])
        head = _parts(text[i])
        i += 1
        if head is None or head[2]:
            continue
        tail = _DRAWL_VOWEL.get(head[1], head[1])
        fillers = {tail, _SAME_SOUND.get(tail, tail), "ㅡ"}
        while i < len(text) and (nxt := _parts(text[i])) and nxt[0] == "ㅇ" and nxt[1] in fillers:
            i += 1
            if nxt[2]:  # "웅" 으로 끝남 → 뷰 + ㅇ = 븅
                out[-1] = _syllable(head[0], head[1], nxt[2])
                break
    return "".join(out)


def _reveal(token: str, merge_i: bool) -> str:
    text = _latin(token)
    text = _LOOKALIKE_C.sub(lambda m: _LOOKALIKE_CONSONANT[m[1]], text)
    text = _LOOKALIKE_AE.sub("ㅐ", text)
    if merge_i:  # "ㅈ1111랄" 의 1111 을 ㅣ 로 읽는다 (ㅈㅣ랄 → 지랄). 아니면 끼운 글자로 보고 지운다 (ㅂ1111신 → ㅂ신)
        text = _CONSONANT_I_RUN.sub("ㅣ", text)
    text = _GAP.sub("", text)
    text = _JAMO_RUN.sub(lambda m: compose(m[0]), text)
    text = STRETCH.sub("", text)
    return _initials(_drawl(text))


def deobfuscate(text: str) -> str:
    """우회 표기를 사전 낱말로 되돌린 문장 (위 "우회 표기 풀기"). 사전 낱말이 드러나는 낱말만 바꾸고 띄어쓰기는 그대로 둔다.

    예) "7ㅐ새77ㅣ야 뷰우우우웅신아" → "개새끼야 븅신아", "ㅅ1ㅂ ㅅ11ㅂ" → "ㅅㅂ ㅅㅂ", "17분 gg" → "17분 gg"
    """

    def one(match: re.Match[str]) -> str:
        token = match[0]
        for merge_i in (True, False):
            if _has_word(revealed := _reveal(token, merge_i)):
                return revealed
        return token

    return re.sub(r"\S+", one, text)


def _has_word(text: str) -> bool:
    return any(w in text for w in _WORDS)


def _initial_pattern(word: str) -> str:
    """낱말의 각 음절을 음절 그대로 또는 초성 하나로 쓴 꼴. 예) "병신" → (?:병|ㅂ)(?:신|ㅅ)"""
    return "".join(f"(?:{re.escape(ch)}|{p[0]})" if (p := _parts(ch)) else re.escape(ch) for ch in word)


def _initials(text: str) -> str:
    """음절 일부를 초성으로 쓴 욕설("ㅂ신", "개ㅅ끼")을 낱말로 되돌린다. 모두 초성인 꼴은 사전에 있는 것만 받는다."""

    def back(match: re.Match[str]) -> str:
        found = match[0]
        if all("ㄱ" <= ch <= "ㅎ" for ch in found):  # "ㅅㅂ" 은 사전에 있는 그대로, "ㅂㅈ" 같은 꼴은 바꾸지 않는다
            return found
        return _WORD_OF[match.lastgroup or ""]

    return _INITIALS.sub(back, text)


_WORDS: tuple[str, ...] = ()  # 아래 사전이 모두 정의된 뒤 채운다 (_build_words)
_WORD_OF: dict[str, str] = {}
_INITIALS = re.compile(r"(?!)")


# ── 유형 패턴 (가리지 않음) ───────────────────────────────────
BLAME = re.compile(
    r"못\s?하|못함|못해|트롤|왜\s*안|왜\s*못|뭐\s?하(냐|는|니|노)|뭐함|던지|던짐|탓|노답|답\s?없|발컨"
    r"|라고[!?.~]*$|몇\s*번|범인|민폐|쓰레기|벌레|개판|때문에\s*(졌|짐|망)"
    r"|접어라|(겜|게임|롤)\s?접어|탈주해|삭제해라"  # 게임을 그만두라는 말
)
# 죽이겠다는 말. 게임 낱말(바론·상대·한타 …, GAME_TALK)이 함께 없을 때만 사람을 향한 말로 본다.
# 게임에서도 늘 쓰는 말이라 문장 하나로는 협박(L3)이 아니라 비난(L2)이다. 협박인지는 문맥으로 정한다:
# 그 화자가 바로 앞에서 누군가를 공격하고 있었으면 협박 (impl._threat_in_context, judge._follow_up).
KILL_TALK = re.compile(r"(^|\s)(죽인다|죽여\s?버린다|죽여버림|죽여줄게|뒤진다|뒤질래|뒤지고\s?싶냐)(\s|[ㅋㅎ.!?~]|$)")
INSTIGATION = re.compile(r"신고|리폿|리포트|다들\s.*(탓|때문|범인)|다\s?같이\s.*(차단|욕)")

# ── 협박 (ADR-0021) ──────────────────────────────────────────
# 기준: 협박 = "게임 밖 현실의 해악"을 "상대에게 가하겠다"고 알리는 말. 세 단계로 나눈다 (README "협박 기준").
#   ① 명시적 협박  현실 표지(주소·신상·현피·신체 부위)가 문장에 있다              → 이 문장만으로 threat · L3
#   ② 모델이 본 협박 규칙에는 없지만 모델 점수가 높다 ("니 인스타 찾았다 다 뿌린다") → 게임 표지가 없을 때만 threat
#   ③ 암시적 협박  "끝나고 보자"·"각오해라"처럼 문장만으로는 알 수 없다          → impl 은 협박으로 보지 않고,
#                  judge 가 "앞서 그 사람을 공격하던 유저가 한 말"일 때만 협박으로 올린다
# L3 는 내 채팅 차단·고소 후보로 이어지므로 오탐이 놓침보다 해롭다 → 문장 하나로는 정밀도를 우선한다.
THREAT = re.compile(  # ① 명시적
    r"집\s?주소|주소\s?(불러|대라|대\b|말해|알아|안다|딴|땄)|어디\s?사(는지|냐|니)|사는\s?(곳|동네|데)|신상"
    r"|현실에서\s?만나|현피|(손가락|손모가지|뼈|다리|팔|목|턱).{0,8}(부러|분질|꺾|돌려)"
    # 게임 밖이라고 밝히고 죽이거나 때리겠다는 말 ("실제로 찾아가서 죽인다", "학교 앞에서 패 버린다")
    r"|(현실|실제로|진짜로\s?찾아|오프라인|집\s?앞|학교|직장|회사|게임\s?밖|겜\s?밖|(겜|게임|판)\s?끝나(면|고)).{0,15}(죽인|죽여|패\s?버|팬다|패줄|때린|때려\s?버|조진|족친|담근|담가)"
)
# 게임 표지: 이 말이 있으면 "죽인다·찾아간다·따라다닌다"는 게임 안의 행동이다 → ② 를 막는다 (① 은 막지 않는다)
GAME_TALK = re.compile(
    r"상대|한타|바론|전령|유충|장로|스킬|점멸|타워|포탑|억제기|넥서스|(?<!오프)(?<!온)라인|부쉬|미니언|정글\s?몹|캠프|블루|레드"
    r"|데스|귀환|로밍|다이브|이니시|와드|시야|(^|\s)(용|궁|갱|킬|템)"  # 한 글자 낱말은 낱말 첫머리일 때만 ("내용"·"궁금" 제외)
    r"|죽이자|죽여줘|죽여$|죽여\s|잡자|잡아|잡았|물어|끊어|끊자|때려$|때려\s|밀자|모여"
    r"|ㄱㄱ|(^|\s)(고고|가자|가즈아)"  # 같이 가자는 콜 ("탑 내가 죽인다 ㄱㄱ")
)
THREAT_VEILED = re.compile(  # ③ 암시적
    r"끝나고\s?보자|두고\s?보자|가만\s?안\s?(둔|두|놔)|각오해|밤길\s?조심|기억해\s?(둔다|뒀다)|아이디\s?(적어|기억|캡처)"
    r"|닉\s?(기억|적어)|찾아(간다|갈게|낸다|가서)|따라다(닌다|닐)|쫓아다(닌다|닐)"
)

# ── 대상 ─────────────────────────────────────────────────────
# 대표 포지션 단어 → 같은 뜻으로 쓰는 말 (긴 것부터 비교)
POSITIONS: dict[str, tuple[str, ...]] = {
    "탑": ("탑신병자", "탑솔", "탑"),
    "정글": ("정글러", "정글", "백정"),
    "미드": ("미드라이너", "미드"),
    "원딜": ("원거리", "원딜", "바텀", "봇"),
    "서폿": ("서포터", "서폿터", "서폿", "서풋", "숟가락", "도구", "폿"),  # 서풋: 화면에서 자주 잘못 읽히는 꼴
}
# 대표 포지션 단어 → 명단·챔피언 표에서 쓰는 라인 이름
POSITION_ROLES: dict[str, str] = {"탑": "TOP", "정글": "JUNGLE", "미드": "MIDDLE", "원딜": "BOTTOM", "서폿": "UTILITY"}
# 포지션 단어 뒤에 붙어도 되는 말 ("정글아", "미드는", "탑새끼")
PARTICLES = r"(아|야|은|는|이|가|을|를|도|만|님|한테|보고|이랑|랑|의|쪽|놈|년|새끼)?"
# 이름 없이 상대를 부르는 말 → 직전 대화 상대를 대상으로 본다
SECOND_PERSON = re.compile(
    r"(^|\s)(야|너|넌|널|니|니가|네가|님아|너는|니는|너도|니도|너를|너의|너네|니네|너한테|니한테|너같은|너땜에|니땜에|너때문에)(\s|$)"
)

# 이름 없이도 상대에게 하는 말: 욕으로 부르는 말("멍청아", "개새끼야", "병신년아")과 그만두라는 명령("접어라").
# 문장에 이름이 없어도 사람을 향한 말이므로 SECOND_PERSON 처럼 다룬다 (등급은 L2 이상, target 은 비운다).
ADDRESSED = re.compile(
    r"(병신|븅신|붕신|병쉰|새끼|멍청이?|찐따|등신|호로|미친놈|미친년|놈|년)(아|야)(\s|[!?.~ㅋㅎ]|$)"
    r"|(^|\s)(접어라|나가라|탈주해라?)(\s|[!?.~ㅋㅎ]|$)"  # "꺼져"·"닥쳐"는 욕설 사전에 있고 judge 가 흐름으로 쌓는다
    r"|(^|\s)(상체|하체)(는|가|도|야|들|들아)?(\s|[!?.~ㅋㅎ]|$)"  # 여러 포지션을 묶어 부르는 말 (상체 = 탑·정글·미드)
    r"|개\s?못"  # "개못하쥬" — 이름이 없어도 남을 깎아내리는 말
    r"|\*+(아|야)(\s|[!?.~ㅋㅎ]|$)"  # 게임이 가린 욕으로 부르는 말 ("******아")
)
# 자기 이야기임을 알려 주는 말. 있으면 ADDRESSED 를 적용하지 않는다 ("내가 개못하네").
SELF_TALK = re.compile(r"(^|\s)(내가|나는|난|나도|제가|저는|저도|내\s?실수|내\s?잘못)(\s|$)")

# ── 피드백 ───────────────────────────────────────────────────
# 피드백 조각에서 빼는 군말
INTERJECTIONS: frozenset[str] = frozenset({"야", "아", "아니", "진짜", "제발", "하", "에휴", "어휴", "아오", "ㅡㅡ"})
# 게임에서 할 수 있는 행동을 가리키는 말 (조각의 낱말이 이 말로 시작하면 피드백)
ACTION_NOUNS: tuple[str, ...] = (
    "용",
    "드래곤",
    "바론",
    "전령",
    "유충",
    "아타칸",
    "와드",
    "시야",
    "합류",
    "갱",
    "귀환",
    "리콜",
    "라인",
    "한타",
    "타워",
    "포탑",
    "억제기",
    "넥서스",
    "스킬",
    "궁",
    "점멸",
    "플래시",
    "텔",
    "로밍",
    "백업",
    "커버",
    "미니언",
    "cs",
    "버프",
    "블루",
    "레드",
    "오브젝트",
    "이니시",
    "포킹",
    "후퇴",
    "강타",
    "스펠",
    "템",
    "아이템",
    "부쉬",
    "다이브",
    "스플릿",
    "사이드",
    "백도어",
    "장로",
    "론바",
    "핑",
)
ACTION_VERBS = re.compile(
    r"^(와|와라|와줘|와주라|와야지|와봐|오라고|오라니까|옴|오냐|오지"
    r"|가|가라|가자|가줘|빼|빼라|빼자|들어가|들어와|따라와|붙어|사려|기다려"
    r"|막아|지켜|먹어|먹자|쳐|치자|치라고|잡아|잡자|잡으라고|잡아라|박아|써|쓰라고|눌러|찍어)[요라고~!?.]*$"
)

# ── 게임이 가린 말 ───────────────────────────────────────────
# 롤은 금칙어를 * 로 바꿔 보여 준다 ("******아"). 채팅에 * 가 있으면 무슨 말이었든 욕설로 본다.
MASKED = re.compile(r"\*+")


def _build_words() -> None:
    """우회 표기 풀기에 쓰는 사전 낱말과 초성 섞인 꼴 정규식을 만든다 (가릴 낱말 전부, 긴 것부터)."""
    global _WORDS, _WORD_OF, _INITIALS
    # 긴 것부터, 같은 길이면 사전에 먼저 적은 원형부터 ("ㅂ신" → 붕신이 아니라 병신)
    order = list(dict.fromkeys((*PROFANITY, *FAMILY_INSULT, *SEXUAL)))
    _WORDS = tuple(sorted(order, key=lambda w: (-len(w), order.index(w))))
    # 한 글자 낱말("좆")과 포지션을 얕잡아 부르는 말("도구")은 초성 섞인 꼴로 찾지 않는다 (일상 낱말과 겹친다)
    full = [w for w in _WORDS if len(w) >= 2 and w not in POSITION_SLURS and all(_parts(ch) for ch in w)]
    _WORD_OF = {f"w{i}": w for i, w in enumerate(full)}
    _INITIALS = re.compile("|".join(f"(?P<{key}>{_initial_pattern(w)})" for key, w in _WORD_OF.items()))


_build_words()
