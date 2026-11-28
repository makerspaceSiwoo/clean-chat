"""parse 정규화(text_norm)가 풀지 못한 우회 표기를 analyze 판단 직전에 한 번 더 푼다. 원문(text)은 건드리지 않는다.

- 낱자로 풀어 쓴 글자를 합친다: "병ㅅㅣㄴ아" → "병신아", "ㅅㅣ발" → "시발"
- 글자 사이에 끼운 숫자·막대·모음 ㅣ 를 뺀다: "시ㅣㅣ발" → "시발", "지ㅣㅣ랄" → "지랄", "능1지" → "능지"
  (parse 는 "씨||발"·"시1발" 은 풀지만 낱자 ㅣ 는 글자로 보고 남긴다)
- 낱자만 이어진 초성 표기("ㅅㅂ", "ㅋㅋㅋ")는 그대로 둔다: 모음 낱자가 뒤따르는 자음 낱자만 합친다.
"""

from __future__ import annotations

import re

_CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
_JUNG = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
_JONG = ["", *"ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ"]
# 자음 낱자 + 모음 낱자 (+ 뒤에 모음 낱자가 오지 않는 받침 낱자)
_SPELLED = re.compile(rf"([{_CHO}])([{_JUNG}])([{''.join(_JONG[1:])}](?![{_JUNG}]))?")
# 한글 사이에 끼운 군더더기. "1" 과 막대 모양 글자, 모음 낱자 ㅣ 만 (다른 숫자는 수치일 수 있어서 남긴다)
_FILLER = re.compile(r"(?<=[가-힣ㄱ-ㅎ])[1|!lIㅣ]+(?=[가-힣ㄱ-ㅎ])")


def _compose(match: re.Match[str]) -> str:
    cho, jung, jong = match.group(1), match.group(2), match.group(3) or ""
    return chr(0xAC00 + (_CHO.index(cho) * 21 + _JUNG.index(jung)) * 28 + _JONG.index(jong))


def unmask(text: str) -> str:
    """우회 표기를 푼 문장. 예) "탑 병ㅅㅣㄴ아" → "탑 병신아", "시ㅣㅣ발 원딜" → "시발 원딜", "다들 화이팅" → 그대로"""
    return _FILLER.sub("", _SPELLED.sub(_compose, text))
