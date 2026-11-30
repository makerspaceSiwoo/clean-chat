"""검출 상자 안에서 배경보다 밝은 글자 획을 찾아 흰색·파란색·빨간색·주황색을 읽는다."""

from unicodedata import east_asian_width

from clean_chat.core.chat_colors import WHITE, ColoredText


def read_colors(rgb, box, text: str) -> ColoredText:
    import numpy as np
    from PIL import Image, ImageFilter

    height, width = rgb.shape[:2]
    left, top = np.clip(np.floor(np.min(box, axis=0)).astype(int), 0, [width, height])
    right, bottom = np.clip(np.ceil(np.max(box, axis=0)).astype(int), 0, [width, height])
    crop = rgb[top:bottom, left:right]
    if not text or not crop.size:
        return ColoredText(text)
    r, g, b = crop.astype("int16").transpose(2, 0, 1)
    bright = crop.max(axis=2)
    local_dark = np.asarray(Image.fromarray(bright).filter(ImageFilter.MinFilter(5))).astype("int16")
    strokes = (bright >= 125) & (bright - local_dark >= 35)
    orange = (r > g + 20) & (g > b + 32) & (g >= 0.38 * r)
    masks = [
        bright - crop.min(axis=2) < 40,
        (b > r + 28) & (b >= g - 12),
        (r > g + 28) & (r > b + 15) & ~orange,
        orange,
    ]
    counts, palette = [], []
    for mask in masks:
        mask = mask & strokes
        pixels = crop[mask]
        counts.append(mask.sum(axis=0))
        if len(pixels):
            # 안티앨리어싱 경계보다 밝은 획 중심의 색이 원래 글자색에 가깝다.
            peaks = pixels.max(axis=1)
            color = np.median(pixels[peaks >= np.percentile(peaks, 90)], axis=0).astype(int)
            palette.append(int(color[0] << 16 | color[1] << 8 | color[2]))
        else:
            palette.append(WHITE)
    # 한 상자 안의 한글 전각과 영문·공백 반각 폭을 반영해 색 경계를 근사한다.
    weights = np.array([2 if east_asian_width(ch) in ("W", "F") else 1 for ch in text])
    edges = np.rint(np.r_[0, weights.cumsum()] * crop.shape[1] / weights.sum()).astype(int)
    columns = np.array(counts)
    colors = []
    for start, end in zip(edges[:-1], edges[1:], strict=True):
        votes = columns[:, start:end].sum(axis=1)
        winner = votes.argmax()
        colors.append(palette[winner] if votes[winner] >= max(2, votes.sum() * 0.5) else WHITE)
    return ColoredText(text, tuple(colors))
