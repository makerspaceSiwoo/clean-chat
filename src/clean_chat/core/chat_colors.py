"""OCR 원문에서 화면에 내보낼 문장으로 글자색을 옮긴다."""

from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher

WHITE = 0xFFFFFF


@dataclass(frozen=True)
class ColoredText:
    text: str
    colors: tuple[int, ...] = ()  # 파이썬 문자열 인덱스마다 RGB 하나. 없으면 흰색.

    def restyle(self, target: str) -> "ColoredText":
        if not self.colors or len(self.colors) != len(self.text):
            return ColoredText(target)
        if target == self.text:
            return self
        # 순화로 새로 쓰인 어절은 해당 구간의 주된 색을 쓴다. 원문에 남은 글자의 색은 그대로 옮긴다.
        counts = Counter(c for ch, c in zip(self.text, self.colors, strict=True) if not ch.isspace())
        fallback = counts.most_common(1)[0][0] if counts else WHITE
        colors = [fallback] * len(target)
        for a, b, length in SequenceMatcher(None, self.text, target, autojunk=False).get_matching_blocks():
            colors[b : b + length] = self.colors[a : a + length]
        return ColoredText(target, tuple(colors))

    @classmethod
    def join(cls, parts: list["ColoredText"], separator: str = " ") -> "ColoredText":
        text = separator.join(part.text for part in parts)
        if not any(part.colors for part in parts):
            return cls(text)
        colors = []
        for index, part in enumerate(parts):
            if index:
                colors.extend([WHITE] * len(separator))
            colors.extend(part.colors or (WHITE,) * len(part.text))
        return cls(text, tuple(colors))
