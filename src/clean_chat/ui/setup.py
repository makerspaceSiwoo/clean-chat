"""첫 실행 준비 화면: 내 소환사명 · Gemini · TypeSafe Jev API 키 입력(필수). 모두 채워야 앱을 시작한다.

키 준비 여부는 core/setup.py 가 판단한다. 채팅 분석은 Jev(실패하면 규칙)라서 내려받을 모델이 없다.
"""

from __future__ import annotations

from PySide6.QtCore import QSettings, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from clean_chat.core.config import (
    clean_name,
    current_jev_key,
    current_llm_key,
    name_ready,
    save_jev_key,
    save_llm_settings,
    settings,
)
from clean_chat.ui.client_widgets import STYLE, button, card, label, restyle

KEY_URL = "https://aistudio.google.com/apikey"
JEV_KEY_URL = "https://console.typesafe.ai/settings/keys"
NAME_KEY = "player/name"  # 클라이언트 설정 화면과 같은 저장 위치 (ui/app.py)


def preferences() -> QSettings:
    return QSettings("CleanChat", "Desktop")


def saved_name(prefs: QSettings | None = None) -> str:
    return clean_name(str((prefs or preferences()).value(NAME_KEY, "", type=str) or ""))


class SetupDialog(QDialog):
    def __init__(self, parent: QWidget | None = None, prefs: QSettings | None = None) -> None:
        super().__init__(parent)
        self.prefs = prefs or preferences()
        self.setWindowTitle("Clean Chat · 처음 설정")
        self.setStyleSheet(STYLE + "QDialog {background:#F7F8FA;}")
        self.setMinimumWidth(560)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(14)
        root.addWidget(label("처음 설정", "title"))
        root.addWidget(label("아래 세 가지를 입력하면 Clean Chat 을 시작합니다. 한 번만 하면 됩니다.", "muted"))
        self._build_name_card(root)
        self._build_key_card(root)
        self._build_jev_card(root)
        actions = QHBoxLayout()
        self.btn_quit = button("종료")
        self.btn_start = button("시작하기", "primary")
        self.btn_start.setDefault(True)
        actions.addWidget(self.btn_quit)
        actions.addStretch(1)
        actions.addWidget(self.btn_start)
        root.addLayout(actions)
        self.btn_quit.clicked.connect(self.reject)
        self.btn_start.clicked.connect(self._finish)
        self._refresh()
        # 줄바꿈되는 안내 문장의 높이를 폭에 맞춰 계산해, 처음부터 글과 입력칸이 겹치지 않는 높이로 연다
        needed = root.totalHeightForWidth(self.minimumWidth())
        if needed > 0:
            self.resize(self.minimumWidth(), needed)

    # ── 내 소환사명 ──────────────────────────────────────────
    def _build_name_card(self, root: QVBoxLayout) -> None:
        box, body = card("1. 내 소환사명 (필수)")
        body.addWidget(
            label(
                "게임 채팅에 보이는 내 이름입니다. 채팅 중 어느 것이 내 말이고 누가 나를 공격했는지 알아보는 데 쓰며, "
                "나를 향한 심한 말만 고소장 후보가 됩니다. Riot ID 의 #태그는 빼고 저장합니다.",
                "muted",
            )
        )
        self.name = QLineEdit(saved_name(self.prefs))
        self.name.setAccessibleName("내 소환사명")
        self.name.setPlaceholderText("예) 밤하늘별 (#KR1 같은 태그는 빼도 됩니다)")
        self.name.textChanged.connect(lambda: self._key_changed(self.name))
        body.addWidget(self.name)
        self.name_status = label("", "caption")
        body.addWidget(self.name_status)
        root.addWidget(box)

    # ── API 키 (Gemini · TypeSafe Jev) ────────────────────────
    def _build_key_card(self, root: QVBoxLayout) -> None:
        self.saved_key = current_llm_key(settings.llm_env)
        self.key, self.key_status = self._key_input(
            root,
            "2. Gemini API 키 (필수)",
            "욕설에 섞인 게임 피드백을 공손한 문장으로 바꾸고 고소장 초안을 쓰는 데 씁니다. "
            "키는 이 PC에만 저장되고, 순화할 채팅 문장은 Google Gemini 로 전송됩니다.",
            "Gemini API 키",
            self.saved_key,
            ("Google AI Studio 에서 키 발급", KEY_URL),
        )

    def _build_jev_card(self, root: QVBoxLayout) -> None:
        self.saved_jev_key = current_jev_key(settings.llm_env)
        self.jev_key, self.jev_key_status = self._key_input(
            root,
            "3. TypeSafe Jev API 키 (필수)",
            "채팅이 누구를 향해 얼마나 나쁜 말인지(등급 L0~L3)와 게임 후 신고·고소를 판단하는 데 씁니다. "
            "키는 이 PC에만 저장되고, 판단할 채팅 문장과 앞 대화는 TypeSafe 로 전송됩니다.",
            "TypeSafe Jev API 키",
            self.saved_jev_key,
            ("TypeSafe 콘솔에서 키 발급", JEV_KEY_URL),
        )

    def _key_input(
        self, root: QVBoxLayout, title: str, about: str, name: str, saved: str, link: tuple[str, str]
    ) -> tuple[QLineEdit, QWidget]:
        box, body = card(title)
        body.addWidget(label(about, "muted"))
        edit = QLineEdit()
        edit.setEchoMode(QLineEdit.Password)
        edit.setAccessibleName(name)
        edit.setPlaceholderText("저장된 키가 있습니다 · 바꾸려면 새 키 입력" if saved else "API 키 붙여넣기")
        edit.textChanged.connect(lambda: self._key_changed(edit))
        body.addWidget(edit)
        row = QHBoxLayout()
        status = label("", "caption")
        text, url = link
        open_link = button(text, "link")
        open_link.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(url)))
        row.addWidget(status, 1)
        row.addWidget(open_link)
        body.addLayout(row)
        root.addWidget(box)
        return edit, status

    def _key_changed(self, edit: QLineEdit) -> None:
        restyle(edit, invalid=False)
        self._refresh()

    # ── 상태 표시 · 완료 ──────────────────────────────────────
    def _refresh(self) -> None:
        typed = self.key.text().strip()
        typed_jev = self.jev_key.text().strip()
        for edit, status, saved in (
            (self.key, self.key_status, self.saved_key),
            (self.jev_key, self.jev_key_status, self.saved_jev_key),
        ):
            if edit.text().strip():
                status.setText("시작하기를 누르면 저장합니다.")
            else:
                status.setText("저장된 키를 사용합니다." if saved else "키를 입력해야 시작할 수 있습니다.")
        name = clean_name(self.name.text())
        if name_ready(name):
            self.name_status.setText(f"'{name}' 으로 저장합니다." if name != self.name.text().strip() else "")
        else:
            self.name_status.setText("이름을 입력해야 시작할 수 있습니다." if not name else "'나' 는 쓸 수 없습니다.")
        keys = bool(typed or self.saved_key) and bool(typed_jev or self.saved_jev_key) and name_ready(name)
        self.btn_start.setEnabled(keys)

    def _finish(self) -> None:
        name = clean_name(self.name.text())
        if not name_ready(name):
            restyle(self.name, invalid=True)
            return
        for edit, status, save in (
            (self.key, self.key_status, save_llm_settings),
            (self.jev_key, self.jev_key_status, save_jev_key),
        ):
            typed = edit.text().strip()
            if not typed:
                continue
            try:
                save(typed, settings.llm_env)
            except (OSError, ValueError) as exc:
                restyle(edit, invalid=True)
                status.setText(f"저장하지 못했습니다 · {exc}")
                return
        self.prefs.setValue(NAME_KEY, name)
        self.prefs.sync()
        settings.my_name = name
        self.accept()
