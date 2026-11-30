"""채팅 한 줄의 색상과 줄바꿈을 동일한 Qt 텍스트 레이아웃으로 그린다."""

from itertools import groupby

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor, QTextDocument, QTextOption
from PySide6.QtWidgets import QStyledItemDelegate

COLORS_ROLE = Qt.UserRole + 1


class ChatDelegate(QStyledItemDelegate):
    def _document(self, option, index) -> QTextDocument:
        doc = QTextDocument()
        doc.setDocumentMargin(1)
        doc.setDefaultFont(option.font)
        wrapping = doc.defaultTextOption()
        wrapping.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        doc.setDefaultTextOption(wrapping)
        doc.setTextWidth(max(1, self.parent().viewport().width()))
        cursor = QTextCursor(doc)
        fmt = QTextCharFormat()
        text = index.data(Qt.DisplayRole)
        colors = index.data(COLORS_ROLE) or ()
        if len(colors) != len(text):
            fmt.setForeground(Qt.white)
            cursor.insertText(text, fmt)
        else:
            start = 0
            for rgb, run in groupby(colors):
                end = start + sum(1 for _ in run)
                fmt.setForeground(QColor.fromRgb(rgb))
                cursor.insertText(text[start:end], fmt)
                start = end
        return doc

    def paint(self, painter, option, index):
        doc = self._document(option, index)
        painter.save()
        painter.setClipRect(option.rect, Qt.IntersectClip)
        painter.translate(option.rect.topLeft())
        doc.drawContents(painter)
        painter.restore()

    def sizeHint(self, option, index):
        return self._document(option, index).size().toSize()
