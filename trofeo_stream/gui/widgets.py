"""Reusable widgets: cards, segmented controls, a switch, and the panel preview."""

from __future__ import annotations

from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)

from . import theme


class Card(QFrame):
    def __init__(self, title: str | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(16, 14, 16, 16)
        self.body.setSpacing(12)
        if title:
            label = QLabel(title.upper())
            label.setObjectName("CardTitle")
            self.body.addWidget(label)


def label(text: str = "", name: str | None = None, *, wrap: bool = False) -> QLabel:
    widget = QLabel(text)
    if name:
        widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def row(caption: str, *widgets: QWidget, stretch: bool = False) -> QHBoxLayout:
    layout = QHBoxLayout()
    layout.setSpacing(10)
    title = label(caption, "Muted")
    title.setMinimumWidth(64)
    layout.addWidget(title)
    for widget in widgets:
        layout.addWidget(widget, 1 if stretch else 0)
    if not stretch:
        layout.addStretch(1)
    return layout


class Segmented(QWidget):
    changed = Signal(object)

    def __init__(self, options: list[tuple[object, str]], parent=None, *, tooltips: list[str] | None = None):
        super().__init__(parent)
        self.setObjectName("Segmented")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.values = []
        for index, (value, text) in enumerate(options):
            button = QPushButton(text)
            button.setObjectName("Segment")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            if tooltips:
                button.setToolTip(tooltips[index])
            layout.addWidget(button)
            self.group.addButton(button, index)
            self.values.append(value)
        self.group.button(0).setChecked(True)
        self.group.idClicked.connect(lambda index: self.changed.emit(self.values[index]))

    def value(self):
        return self.values[self.group.checkedId()]

    def set_value(self, value) -> None:
        if value in self.values:
            self.group.button(self.values.index(value)).setChecked(True)


class ModeTile(QFrame):
    """A large selectable card: icon, title, one-line explanation."""

    clicked = Signal()

    def __init__(self, glyph: str, title: str, detail: str, parent=None):
        super().__init__(parent)
        self.setObjectName("ModeTile")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("selected", False)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(12)
        self.glyph = QLabel(glyph)
        self.glyph.setObjectName("ModeGlyph")
        self.glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.glyph.setFixedSize(42, 42)
        text = QVBoxLayout()
        text.setSpacing(2)
        name = QLabel(title)
        name.setObjectName("ModeTitle")
        info = QLabel(detail)
        info.setObjectName("Muted")
        info.setWordWrap(True)
        text.addWidget(name)
        text.addWidget(info)
        layout.addWidget(self.glyph)
        layout.addLayout(text, 1)

    def set_selected(self, selected: bool) -> None:
        for widget in (self, self.glyph):
            widget.setProperty("selected", selected)
            widget.style().unpolish(widget)
            widget.style().polish(widget)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self.isEnabled() and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()


class Toggle(QAbstractButton):
    """An animated on/off switch."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._offset = 0.0
        self._anim = QPropertyAnimation(self, b"offset", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._animate)

    def sizeHint(self) -> QSize:
        return QSize(38, 22)

    def _animate(self, on: bool) -> None:
        self._anim.stop()
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def setChecked(self, on: bool) -> None:  # noqa: N802 - Qt naming
        super().setChecked(on)
        self._anim.stop()
        self._offset = 1.0 if on else 0.0
        self.update()

    def get_offset(self) -> float:
        return self._offset

    def set_offset(self, value: float) -> None:
        self._offset = value
        self.update()

    offset = Property(float, get_offset, set_offset)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(1, 1, 36, 20)
        off, on = QColor(theme.BORDER_HI), QColor(theme.ACCENT)
        if not self.isEnabled():
            on = QColor(theme.FAINT)
        t = self._offset
        color = QColor(int(off.red() + (on.red() - off.red()) * t), int(off.green() + (on.green() - off.green()) * t),
                       int(off.blue() + (on.blue() - off.blue()) * t))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(track, 10, 10)
        p.setBrush(QColor("#f8fafc") if self.isEnabled() else QColor("#9aa4b0"))
        p.drawEllipse(QRectF(3 + 16 * t, 3, 16, 16))


class Dot(QWidget):
    def __init__(self, color: str = theme.FAINT, parent=None):
        super().__init__(parent)
        self.color = color
        self.setFixedSize(10, 10)

    def set_color(self, color: str) -> None:
        self.color = color
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        glow = QColor(self.color)
        glow.setAlpha(60)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(0, 0, 10, 10)
        p.setBrush(QColor(self.color))
        p.drawEllipse(2, 2, 6, 6)


class PanelPreview(QWidget):
    """Shows the logical frame as it appears on the mounted panel. Click to act when a call to action is set."""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.action = ""
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(170)
        self.logical = (1920, 462)
        self.portrait_layout = False
        self.frame: QImage | None = None
        self.live = False
        self.stats = ""
        self.caption = "未在推流"

    def set_logical(self, width: int, height: int) -> None:
        self.logical = (width, height)
        self.frame = None
        self.update()

    def set_frame(self, frame: QImage | None) -> None:
        self.frame = frame
        self.update()

    def set_live(self, live: bool, stats: str = "") -> None:
        self.live, self.stats = live, stats
        self.update()

    def set_caption(self, text: str) -> None:
        self.caption = text
        self.update()

    def set_action(self, text: str) -> None:
        """Show a large clickable prompt on the empty preview ("" hides it)."""
        self.action = text
        self.setCursor(Qt.CursorShape.PointingHandCursor if text else Qt.CursorShape.ArrowCursor)
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self.action and self.frame is None and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        area = QRectF(self.rect()).adjusted(18, 18, -18, -18)
        if self.portrait_layout:
            area.adjust(0, 0, 0, -48)
        w, h = self.logical
        scale = min(area.width() / w, area.height() / h)
        screen = QRectF(0, 0, w * scale, h * scale)
        screen.moveCenter(area.center())
        bezel = screen.adjusted(-7, -7, 7, 7)
        caption = QRectF(area.left(), area.bottom() + 8, area.width(), 44) if self.portrait_layout else screen

        p.setPen(QPen(QColor(theme.BORDER_HI), 1))
        p.setBrush(QColor("#05080c"))
        p.drawRoundedRect(bezel, 9, 9)
        clip = QPainterPath()
        clip.addRoundedRect(screen, 3, 3)
        p.setClipPath(clip)
        p.fillRect(screen, QColor("#000000"))
        has_frame = self.frame is not None and not self.frame.isNull()
        if has_frame:
            p.drawImage(screen, self.frame)
        else:
            p.setPen(QPen(QColor(255, 255, 255, 14), 1))
            step = max(12.0, min(screen.width(), screen.height()) / 6)
            x = screen.left() + step
            while x < screen.right():
                p.drawLine(int(x), int(screen.top()), int(x), int(screen.bottom()))
                x += step
            y = screen.top() + step
            while y < screen.bottom():
                p.drawLine(int(screen.left()), int(y), int(screen.right()), int(y))
                y += step
            if self.portrait_layout:
                p.setClipping(False)
            if self.action:
                font = QFont(self.font())
                font.setBold(True)
                font.setPixelSize(16)
                p.setFont(font)
                width = p.fontMetrics().horizontalAdvance(self.action) + 56
                pill = QRectF(0, 0, width, 46)
                pill.moveCenter(caption.center())
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(theme.ACCENT))
                p.drawRoundedRect(pill, 23, 23)
                p.setPen(QColor("#04121a"))
                p.drawText(pill, Qt.AlignmentFlag.AlignCenter, self.action)
                p.setClipping(False)
                return
            p.setPen(QColor(theme.MUTED))
            font = QFont(self.font())
            if font.pixelSize() > 0:
                font.setPixelSize(font.pixelSize() + 2)
            else:
                font.setPointSizeF(font.pointSizeF() + 1)
            p.setFont(font)
            title = self.stats if self.portrait_layout and self.live and self.stats else self.caption
            p.drawText(caption, Qt.AlignmentFlag.AlignCenter, f"{title}\n{w} × {h}")
        p.setClipping(False)

        if self.live:
            self._pill(p, bezel.topLeft().x() + 12, bezel.top() + 12, "● LIVE", QColor("#ef4444"), QColor("white"))
        if self.stats and (has_frame or not self.portrait_layout):
            metrics = p.fontMetrics()
            width = metrics.horizontalAdvance(self.stats) + 18
            if self.portrait_layout:
                x, y = caption.center().x() - width / 2, caption.center().y() - 11
            else:
                x, y = bezel.right() - 12 - width, bezel.bottom() - 12 - 22
            self._pill(p, x, y, self.stats, QColor(0, 0, 0, 170), QColor(theme.TEXT))

    @staticmethod
    def _pill(p: QPainter, x: float, y: float, text: str, background: QColor, color: QColor) -> None:
        metrics = p.fontMetrics()
        rect = QRectF(x, y, metrics.horizontalAdvance(text) + 18, 22)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(background)
        p.drawRoundedRect(rect, 11, 11)
        p.setPen(color)
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
