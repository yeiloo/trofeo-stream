"""Desktop app for Windows and Linux (also runs on macOS). Requires the ``gui`` extra (PySide6)."""

from __future__ import annotations

import sys


def apply_theme(app) -> None:
    """Fusion with the app's dark palette, platform font and stylesheet."""
    from PySide6.QtGui import QColor, QFont, QPalette

    from . import theme

    app.setStyle("Fusion")
    palette = QPalette()
    for role, color in ((QPalette.ColorRole.Window, theme.BG), (QPalette.ColorRole.WindowText, theme.TEXT),
                        (QPalette.ColorRole.Base, "#0b1016"), (QPalette.ColorRole.AlternateBase, theme.SURFACE),
                        (QPalette.ColorRole.Text, theme.TEXT), (QPalette.ColorRole.Button, theme.SURFACE_HI),
                        (QPalette.ColorRole.ButtonText, theme.TEXT), (QPalette.ColorRole.Highlight, "#0e4f5f"),
                        (QPalette.ColorRole.HighlightedText, theme.TEXT), (QPalette.ColorRole.ToolTipBase, theme.SURFACE_HI),
                        (QPalette.ColorRole.ToolTipText, theme.TEXT), (QPalette.ColorRole.PlaceholderText, theme.FAINT)):
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    if sys.platform == "win32":
        font = QFont()
        font.setFamilies(["Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI"])
        font.setPointSize(10)
        app.setFont(font)
    app.setStyleSheet(theme.STYLE + _combo_arrow())


def _combo_arrow() -> str:
    """A drawn chevron for combo boxes: the stylesheet replaces Fusion's arrow with nothing."""
    import tempfile
    from pathlib import Path

    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QPen

    from . import theme

    image = QImage(20, 12, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor(theme.MUTED), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                        Qt.PenJoinStyle.RoundJoin))
    painter.drawPolyline([QPointF(5, 3.5), QPointF(10, 8.5), QPointF(15, 3.5)])
    painter.end()
    path = Path(tempfile.gettempdir()) / "trofeo-stream-chevron.png"
    image.save(str(path))
    return f"QComboBox::down-arrow {{ image: url({path.as_posix()}); width: 10px; height: 6px; }}"


def main() -> int:
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print("The desktop app needs PySide6: python -m pip install 'trofeo-stream[gui]'", file=sys.stderr)
        return 1

    from .icon import app_icon
    from .window import MainWindow

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    if sys.platform == "win32":
        import ctypes

        # A stable AppUserModelID keeps the taskbar icon and pinning on our window, not python.exe.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Trofeo.TrofeoStream")
    app = QApplication(sys.argv)
    app.setApplicationName("Trofeo Stream")
    app.setOrganizationName("Trofeo")
    apply_theme(app)
    app.setWindowIcon(app_icon())
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
