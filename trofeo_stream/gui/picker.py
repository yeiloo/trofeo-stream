"""Region picker: a sheet of glass over a frozen screenshot of one display, like the macOS app's.

The glass starts on the previous region (or centred with the panel's ratio). Drag it to move it, a corner to
scale it keeping the ratio, an edge to change one side, or drag on the empty desktop to draw a new one. Arrow keys
nudge (Shift: 10 px). Enter or a double-click confirms, Esc or a right-click cancels. The action bar sits under
the glass, right-aligned, and moves above or alongside it when space is limited.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QScreen
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from ..desktop import Monitor
from ..video import Rect
from . import theme

RADIUS = 12
GRAB_OUT, GRAB_IN, CORNER = 22, 12, 36   # edge reach outside / inside the glass, corner square

BAR_STYLE = f"""
QFrame#GlassBar {{ background: rgba(28, 34, 42, 215); border: 1px solid rgba(255, 255, 255, 70);
                   border-radius: 19px; }}  /* Qt ignores a radius over half the height */
QLabel {{ color: {theme.MUTED}; background: transparent; padding: 0 6px; }}
QPushButton {{ background: rgba(255, 255, 255, 28); border: none; border-radius: 12px; padding: 5px 14px;
               color: {theme.TEXT}; }}
QPushButton:hover {{ background: rgba(255, 255, 255, 46); }}
QPushButton:disabled {{ color: {theme.FAINT}; background: rgba(255, 255, 255, 12); }}
QPushButton#Confirm {{ background: {theme.ACCENT_2}; color: white; font-weight: 600; }}
QPushButton#Confirm:hover {{ background: #4c8ff7; }}
"""


def screen_for(monitor: Monitor) -> QScreen:
    """Find the Qt screen showing a desktop monitor (names first, then geometry)."""
    screens = QGuiApplication.screens()
    for screen in screens:
        if screen.name().casefold() == monitor.key.casefold():
            return screen
    b = monitor.bounds
    for screen in screens:
        g = screen.geometry()
        ratio = screen.devicePixelRatio()
        for scale in (1.0, ratio):
            if (round(g.x() * scale), round(g.y() * scale), round(g.width() * scale), round(g.height() * scale)) == \
                    (b.x, b.y, b.width, b.height):
                return screen
    return QGuiApplication.primaryScreen()


class RegionPicker(QWidget):
    selected = Signal(object)
    cancelled = Signal()

    def __init__(self, screenshot: QImage, monitor: Monitor, aspect: float, initial: Rect | None = None):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint |
                         Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.shot, self.monitor = screenshot, monitor
        self.done = False
        self.zone: tuple | None = None        # what the current drag changes
        self.press = QPointF()
        self.start_rect = QRectF()
        screen = screen_for(monitor)
        self.setScreen(screen)
        self.setGeometry(screen.geometry())
        b = monitor.bounds
        self.sx, self.sy = b.width / max(1, self.width()), b.height / max(1, self.height())
        self.min_width, self.min_height = 1 / self.sx, 1 / self.sy  # one desktop pixel
        # The panel's ratio in widget units, so the result is exact on the desktop.
        self.aspect = aspect * self.sy / self.sx
        self.glass = self._initial(initial)
        self._build_bar()
        self._apply(self.glass)

    # ------------------------------------------------------------ geometry
    def _initial(self, region: Rect | None) -> QRectF:
        b = self.monitor.bounds
        if region is not None and b.contains(region):
            return QRectF((region.x - b.x) / self.sx, (region.y - b.y) / self.sy,
                          region.width / self.sx, region.height / self.sy)
        width = min(self.width() * 0.6, self.height() * 0.6 * self.aspect)
        height = width / self.aspect
        return QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height)

    def _to_desktop(self, rect: QRectF) -> Rect:
        b = self.monitor.bounds
        width = min(b.width, max(1, round(rect.width() * self.sx)))
        height = min(b.height, max(1, round(rect.height() * self.sy)))
        left = min(max(0, round(rect.left() * self.sx)), b.width - width)
        top = min(max(0, round(rect.top() * self.sy)), b.height - height)
        return Rect(b.x + left, b.y + top, width, height)

    def _clamped(self, rect: QRectF) -> QRectF:
        r = QRectF(rect)
        r.setWidth(min(r.width(), self.width()))
        r.setHeight(min(r.height(), self.height()))
        r.moveLeft(min(max(r.left(), 0), self.width() - r.width()))
        r.moveTop(min(max(r.top(), 0), self.height() - r.height()))
        return r

    def _zone(self, p: QPointF) -> tuple | None:
        g = self.glass
        if not g.adjusted(-GRAB_OUT, -GRAB_OUT, GRAB_OUT, GRAB_OUT).contains(p):
            return None
        # Leave a move area and separate left/right and top/bottom handles even on a narrow selection.
        corner_x, corner_y = min(CORNER, g.width() / 4), min(CORNER, g.height() / 4)
        near_x = min(p.x() - g.left(), g.right() - p.x()) <= corner_x
        near_y = min(p.y() - g.top(), g.bottom() - p.y()) <= corner_y
        grab_x = corner_x if near_y else min(GRAB_IN, corner_x)
        grab_y = corner_y if near_x else min(GRAB_IN, corner_y)
        left = p.x() <= g.left() + grab_x
        right = p.x() >= g.right() - grab_x
        top = p.y() <= g.top() + grab_y
        bottom = p.y() >= g.bottom() - grab_y
        if left or right or top or bottom:
            return ("edge", left, right, top, bottom)
        return ("move",)

    @staticmethod
    def _cursor(zone: tuple | None) -> Qt.CursorShape:
        if zone is None:
            return Qt.CursorShape.CrossCursor
        if zone[0] == "move":
            return Qt.CursorShape.OpenHandCursor
        _, left, right, top, bottom = zone
        if (left or right) and (top or bottom):
            return Qt.CursorShape.SizeFDiagCursor if (left and top) or (right and bottom) else \
                Qt.CursorShape.SizeBDiagCursor
        return Qt.CursorShape.SizeHorCursor if left or right else Qt.CursorShape.SizeVerCursor

    def _scaled(self, dx: float, dy: float, left: bool, top: bool) -> QRectF:
        """Corner drag: the opposite corner stays put and the ratio is kept."""
        s = self.start_rect
        ratio = s.width() / s.height()
        ax, ay = (s.right() if left else s.left()), (s.bottom() if top else s.top())
        room_x = ax if left else self.width() - ax
        room_y = ay if top else self.height() - ay
        # Project the movement onto the resize diagonal, keeping the initial grab offset.
        along_x = -dx if left else dx
        along_y = -dy if top else dy
        width = s.width() + ratio * (along_x * ratio + along_y) / (1 + ratio * ratio)
        minimum = max(self.min_width, self.min_height * ratio)
        width = min(max(width, minimum), room_x, room_y * ratio)
        height = width / ratio
        return QRectF(ax - width if left else ax, ay - height if top else ay, width, height)

    def _stretched(self, dx: float, dy: float, left: bool, right: bool, top: bool, bottom: bool) -> QRectF:
        s = self.start_rect
        x0, x1, y0, y1 = s.left(), s.right(), s.top(), s.bottom()
        if left:
            x0 = min(max(x0 + dx, 0), x1 - self.min_width)
        if right:
            x1 = max(min(x1 + dx, self.width()), x0 + self.min_width)
        if top:
            y0 = min(max(y0 + dy, 0), y1 - self.min_height)
        if bottom:
            y1 = max(min(y1 + dy, self.height()), y0 + self.min_height)
        return QRectF(x0, y0, x1 - x0, y1 - y0)

    def _drawn(self, dx: float, dy: float, keep_aspect: bool) -> QRectF:
        ax, ay = self.press.x(), self.press.y()
        to_right = dx > 0 or (dx == 0 and ax <= self.width() / 2)
        to_bottom = dy > 0 or (dy == 0 and ay <= self.height() / 2)
        room_x = self.width() - ax if to_right else ax
        room_y = self.height() - ay if to_bottom else ay
        if keep_aspect:
            # Fit both sides together so hitting one screen edge preserves the panel ratio and anchor.
            width = min(max(abs(dx), abs(dy) * self.aspect), room_x, room_y * self.aspect)
            height = width / self.aspect
        else:
            width = min(max(abs(dx), self.min_width), room_x)
            height = min(max(abs(dy), self.min_height), room_y)
        return QRectF(ax if to_right else ax - width, ay if to_bottom else ay - height, width, height)

    # ------------------------------------------------------------- the bar
    def _build_bar(self) -> None:
        self.bar = QFrame(self)
        self.bar.setObjectName("GlassBar")
        self.bar.setStyleSheet(BAR_STYLE)
        layout = QHBoxLayout(self.bar)
        layout.setContentsMargins(12, 6, 6, 6)
        layout.setSpacing(6)
        self.size_label = QLabel()
        self.size_label.setMinimumWidth(96)
        self.reset_button = QPushButton("恢复比例")
        self.reset_button.setToolTip("恢复副屏的长宽比")
        self.reset_button.clicked.connect(self.reset_aspect)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self._cancel)
        confirm = QPushButton("✓  确认区域")
        confirm.setObjectName("Confirm")
        confirm.clicked.connect(self._accept)
        for widget in (self.size_label, self.reset_button, cancel, confirm):
            widget.setCursor(Qt.CursorShape.ArrowCursor)
            layout.addWidget(widget)
        for button in (self.reset_button, cancel, confirm):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def _place_bar(self) -> None:
        self.bar.adjustSize()
        g, size, gap = self.glass, self.bar.size(), GRAB_OUT + 2
        max_x, max_y = self.width() - size.width(), self.height() - size.height()
        x, y = g.right() - size.width(), g.bottom() + gap
        if y > max_y:
            y = g.top() - gap - size.height()
            if y < 0:
                y = g.bottom() - size.height()
                if g.right() + gap <= max_x:
                    x = g.right() + gap
                elif g.left() - gap >= size.width():
                    x = g.left() - gap - size.width()
                else:
                    y -= gap  # the frame leaves no room outside it
        self.bar.move(round(max(0, min(x, max_x))), round(max(0, min(y, max_y))))

    def _apply(self, rect: QRectF) -> None:
        self.glass = self._clamped(rect)
        region = self._to_desktop(self.glass)
        self.size_label.setText(f"{region.width} × {region.height}")
        self.reset_button.setEnabled(abs(self.glass.width() / self.glass.height() - self.aspect) / self.aspect > 0.005)
        self._place_bar()
        self.update()

    def reset_aspect(self) -> None:
        g = self.glass
        width = math.sqrt(g.width() * g.height() * self.aspect)
        width = min(width, self.width(), self.height() * self.aspect)
        height = width / self.aspect
        self._apply(QRectF(g.center().x() - width / 2, g.center().y() - height / 2, width, height))

    # -------------------------------------------------------------- events
    def open(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton:
            self._cancel()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        p = event.position()
        self.zone = self._zone(p)
        if self.zone is None:  # on the desktop: draw a new glass from here
            self.zone = ("draw",)
        self.press, self.start_rect = p, QRectF(self.glass)
        if self.zone[0] == "move":
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.glass.contains(event.position()):
            self._accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        p = event.position()
        if self.zone is None:
            self.setCursor(self._cursor(self._zone(p)))
            return
        self._drag(p, event.modifiers())

    def _drag(self, p: QPointF, modifiers: Qt.KeyboardModifier) -> None:
        dx, dy = p.x() - self.press.x(), p.y() - self.press.y()
        kind = self.zone[0]
        if kind == "move":
            self._apply(self.start_rect.translated(dx, dy))
        elif kind in ("draw", "drawing"):
            if kind == "draw" and abs(dx) + abs(dy) < QApplication.startDragDistance():
                return
            self.zone = ("drawing",)
            rect = self._drawn(dx, dy, bool(modifiers & Qt.KeyboardModifier.ShiftModifier))
            self._apply(self.start_rect if rect.isEmpty() else rect)
        else:
            _, left, right, top, bottom = self.zone
            if (left or right) and (top or bottom):
                self._apply(self._scaled(dx, dy, left, top))
            else:
                self._apply(self._stretched(dx, dy, left, right, top, bottom))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            if self.zone is not None:
                self._drag(event.position(), event.modifiers())
            self.zone = None
            self.setCursor(self._cursor(self._zone(event.position())))

    def keyPressEvent(self, event) -> None:  # noqa: N802
        step = 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
        moves = {Qt.Key.Key_Left: (-step, 0), Qt.Key.Key_Right: (step, 0),
                 Qt.Key.Key_Up: (0, -step), Qt.Key.Key_Down: (0, step)}
        if event.key() == Qt.Key.Key_Escape:
            self._cancel()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._accept()
        elif event.key() in moves:
            self._apply(self.glass.translated(*moves[event.key()]))

    def _accept(self) -> None:
        self.done = True
        self.selected.emit(self._to_desktop(self.glass))
        self.close()

    def _cancel(self) -> None:
        self.done = True
        self.cancelled.emit()
        self.close()

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self.done:
            self.done = True
            self.cancelled.emit()
        super().closeEvent(event)

    # ------------------------------------------------------------ painting
    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        full = QRectF(self.rect())
        p.drawImage(full, self.shot)
        g = self.glass
        radius = min(RADIUS, g.width() / 2, g.height() / 2)
        inset = min(0.75, radius / 2)
        sheet = QPainterPath()
        sheet.addRoundedRect(g, radius, radius)
        # A light veil outside the glass, so what will be streamed stands out without hiding the rest.
        outside = QPainterPath()
        outside.addRect(full)
        p.fillPath(outside.subtracted(sheet), QColor(0, 0, 0, 70))
        # The glass: nearly clear, a little brighter at the top, with a bright rim and a dark hairline.
        shine = QLinearGradient(g.topLeft(), g.bottomLeft())
        shine.setColorAt(0, QColor(255, 255, 255, 40))
        shine.setColorAt(1, QColor(255, 255, 255, 14))
        p.fillPath(sheet, shine)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(0, 0, 0, 70), 1))
        p.drawRoundedRect(g.adjusted(-1, -1, 1, 1), radius + 1, radius + 1)
        p.setPen(QPen(QColor(255, 255, 255, 190), 1.5))
        p.drawRoundedRect(g.adjusted(inset, inset, -inset, -inset), radius, radius)
        self._grips(p, g)

    @staticmethod
    def _grips(p: QPainter, g: QRectF) -> None:
        """Home-indicator style grips: short white bars on the edges, arcs hugging the corners."""
        offset, bar = 7, 40
        path = QPainterPath()
        if g.width() > bar + 80:
            for y in (g.top() - offset, g.bottom() + offset):
                path.moveTo(g.center().x() - bar / 2, y)
                path.lineTo(g.center().x() + bar / 2, y)
        if g.height() > bar + 40:
            for x in (g.left() - offset, g.right() + offset):
                path.moveTo(x, g.center().y() - bar / 2)
                path.lineTo(x, g.center().y() + bar / 2)
        radius = min(RADIUS, g.width() / 4, g.height() / 4)
        arc, run = radius + offset, min(10, radius)
        # (arc's bounding box corner, start angle); Qt angles run counter-clockwise from 3 o'clock, y down.
        for cx, cy, start in ((g.left() + radius, g.top() + radius, 90), (g.right() - radius, g.top() + radius, 0),
                              (g.right() - radius, g.bottom() - radius, 270),
                              (g.left() + radius, g.bottom() - radius, 180)):
            box = QRectF(cx - arc, cy - arc, arc * 2, arc * 2)
            a0 = math.radians(start)
            first = QPointF(cx + arc * math.cos(a0), cy - arc * math.sin(a0))
            path.moveTo(first + QPointF(run * math.sin(a0), run * math.cos(a0)))
            path.lineTo(first)
            path.arcTo(box, start, 90)
            a1 = math.radians(start + 90)
            last = QPointF(cx + arc * math.cos(a1), cy - arc * math.sin(a1))
            path.lineTo(last + QPointF(-run * math.sin(a1), -run * math.cos(a1)))
        p.setPen(QPen(QColor(0, 0, 0, 80), 7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPath(path.translated(0, 1))
        p.setPen(QPen(QColor(255, 255, 255, 235), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPath(path)
