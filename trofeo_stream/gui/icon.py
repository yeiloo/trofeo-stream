"""The app icon, painted in code so no binary assets live in the repository."""

from __future__ import annotations

import sys

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QLinearGradient, QPainter, QPen, QPixmap


def paint_icon(size: int) -> QImage:
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    s = float(size)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    tile = QRectF(s * 0.08, s * 0.08, s * 0.84, s * 0.84)
    background = QLinearGradient(tile.topLeft(), tile.bottomRight())
    background.setColorAt(0, QColor("#111827"))
    background.setColorAt(1, QColor("#0b3442"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(background)
    p.drawRoundedRect(tile, s * 0.2, s * 0.2)

    # The 1920 x 462 panel, glowing.
    panel = QRectF(s * 0.17, s * 0.37, s * 0.66, s * 0.16)
    glow = QColor("#22d3ee")
    for spread, alpha in ((0.06, 28), (0.035, 46), (0.015, 70)):
        glow.setAlpha(alpha)
        p.setBrush(glow)
        p.drawRoundedRect(panel.adjusted(-s * spread, -s * spread, s * spread, s * spread), s * 0.06, s * 0.06)
    face = QLinearGradient(panel.topLeft(), panel.topRight())
    face.setColorAt(0, QColor("#22d3ee"))
    face.setColorAt(1, QColor("#60a5fa"))
    p.setBrush(face)
    p.drawRoundedRect(panel, s * 0.03, s * 0.03)
    p.setPen(QPen(QColor(255, 255, 255, 70), max(1.0, s * 0.008)))
    for i in range(1, 4):
        y = panel.top() + panel.height() * i / 4
        p.drawLine(QPointF(panel.left() + s * 0.04, y), QPointF(panel.right() - s * 0.04, y))

    # The USB link.
    p.setPen(QPen(QColor("#7dd3fc"), max(1.0, s * 0.03), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(s * 0.5, panel.bottom() + s * 0.05), QPointF(s * 0.5, s * 0.7))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#7dd3fc"))
    p.drawEllipse(QPointF(s * 0.5, s * 0.73), s * 0.045, s * 0.045)
    p.end()
    return image


def app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256, 512):
        icon.addPixmap(QPixmap.fromImage(paint_icon(size)))
    return icon


def main() -> int:
    """Write a 1024 px PNG for packaging: ``python -m trofeo_stream.gui.icon out.png``."""
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication(sys.argv[:1])
    target = sys.argv[1] if len(sys.argv) > 1 else "icon.png"
    ok = paint_icon(1024).save(target)
    del app
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
