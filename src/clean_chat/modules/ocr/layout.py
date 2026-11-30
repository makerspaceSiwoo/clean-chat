"""검출 영역을 화면상의 행으로 합치는 공통 함수."""


def row_parts(results: list) -> list[list]:
    """위에서 아래, 같은 행 안에서는 왼쪽에서 오른쪽으로 정렬한다."""
    rows = []
    for box, text, confidence in sorted(results, key=lambda item: min(p[1] for p in item[0])):
        top, bottom = min(p[1] for p in box), max(p[1] for p in box)
        center = (top + bottom) / 2
        row = next((r for r in rows if abs(r[0] - center) <= min(r[1], bottom - top) * 0.5), None)
        if row is None:
            row = [center, bottom - top, []]
            rows.append(row)
        row[2].append((box, text, float(confidence)))
    return [sorted(row[2], key=lambda part: min(p[0] for p in part[0])) for row in sorted(rows, key=lambda row: row[0])]


def group_rows(results: list) -> list[tuple[str, float]]:
    return [(" ".join(text for _, text, _ in row), min(score for _, _, score in row)) for row in row_parts(results)]
