"""Main window: device status, stream settings, live preview, and the tray."""

from __future__ import annotations

import os
import platform
import sys
import threading
from typing import Callable

from PySide6.QtCore import QObject, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QImage, QPixmap
from PySide6.QtWidgets import (QApplication, QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout,
                               QMainWindow, QMenu, QPushButton, QScrollArea, QSlider, QSpinBox, QStackedWidget,
                               QSystemTrayIcon, QVBoxLayout, QWidget)

from .. import __version__
from ..desktop import MacDesktop, Monitor, SwayDesktop, desktop, mac_helper, run, windows_helper
from ..engine import DEFAULT_ROTATION, Session, Settings, Stats, resolve_region
from ..device import (FLASH_GUIDE_URL, MIRROR_REFRESH_HZ, REFRESH_RATES, DeviceNotFound, Display, DisplayInfo,
                      StockFirmware)
from ..video import ZOOM_MAX, ZOOM_MIN, Rect, logical_size
from . import theme
from .icon import app_icon, paint_icon
from .picker import RegionPicker
from .widgets import Card, Dot, ModeTile, PanelPreview, Segmented, Toggle, label, row

VDD_URL = "https://github.com/VirtualDrivers/Virtual-Display-Driver#installation"
PANEL = (1920, 462)


def describe(exc: BaseException) -> str:
    """Turn common failures into actionable Chinese messages."""
    text = str(exc) or exc.__class__.__name__
    errno = getattr(exc, "errno", None)
    if isinstance(exc, StockFirmware):
        return (f"副屏还在运行原厂固件（0416:5408），需要先刷入 Trofeo 开放固件。"
                f'<a href="{FLASH_GUIDE_URL}">打开刷机指南</a>')
    if isinstance(exc, DeviceNotFound):
        return ("未找到副屏。请用 USB 连接一块运行开放固件（0416:540F）的 Trofeo Vision。" if exc.count == 0
                else f"找到 {exc.count} 块副屏。请只连接一块。")
    if "libusb could not be loaded" in text:
        return "找不到 libusb。macOS 运行 brew install libusb，Linux 安装 libusb-1.0-0。"
    if errno in (13, 16) or "Access denied" in text or "Resource busy" in text or "exclusive" in text.lower():
        return "副屏正被其他程序占用（例如 HomeBoardnext、刷机工具或另一个推流窗口）。关闭占用程序后重试。"
    if "Screen & System Audio Recording" in text or "screen recording" in text.lower():
        return "macOS 尚未授予录屏权限。点左侧「请求录屏权限」，在系统设置里允许后重新打开本程序。"
    if "Virtual Display Driver" in text or "VDD rejected" in text:
        return text + "（见左侧「系统」卡片的说明）"
    return text


class Task(QObject):
    done = Signal(object)
    failed = Signal(str)


_tasks: set[Task] = set()


def background(work: Callable[[], object], on_done: Callable[[object], None] | None = None,
               on_error: Callable[[str], None] | None = None) -> None:
    task = Task()
    _tasks.add(task)
    task.done.connect(lambda value: (_tasks.discard(task), on_done and on_done(value)))
    task.failed.connect(lambda message: (_tasks.discard(task), on_error and on_error(message)))

    def target() -> None:
        try:
            value = work()
        except Exception as exc:  # noqa: BLE001 - reported in the UI
            task.failed.emit(describe(exc))
        else:
            task.done.emit(value)

    threading.Thread(target=target, daemon=True).start()


def to_qimage(image) -> QImage:
    rgb = image.convert("RGB")
    data = rgb.tobytes()
    return QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888).copy()


class StreamWorker(QObject):
    device = Signal(object)
    disconnected = Signal(str)
    notice = Signal(str)
    ready = Signal(object, object)
    stats = Signal(object)
    preview = Signal(QImage)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, session: Session, source, options: dict):
        super().__init__()
        self.session, self.source, self.options = session, source, options
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self.thread.start()

    def _run(self) -> None:
        session = self.session
        session.on_device = self.device.emit
        session.on_disconnect = self.disconnected.emit
        session.on_job_error = lambda exc: self.notice.emit(describe(exc))
        session.on_ready = self.ready.emit
        session.on_frame = self.stats.emit
        session.on_preview = lambda image: self.preview.emit(to_qimage(image))
        try:
            session.run(self.source, **self.options)
        except Exception as exc:  # noqa: BLE001 - reported in the UI
            self.failed.emit(describe(exc))
        finally:
            self.finished.emit()


class ModePicker(QWidget):
    """Two large mode tiles with the same API as Segmented."""

    changed = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.tiles = {
            "virtual": ModeTile("⊞", "扩展显示器", "把副屏当作一块扩展显示器，窗口直接拖过去"),
            "region": ModeTile("⌗", "区域推流", "框选屏幕上任意区域，缩放后推到副屏"),
        }
        for value, tile in self.tiles.items():
            tile.clicked.connect(lambda value=value: self._choose(value))
            layout.addWidget(tile, 1)
        self._value = "virtual"
        self.set_value("virtual")

    def _choose(self, value: str) -> None:
        if value != self._value:
            self.set_value(value)
            self.changed.emit(value)

    def value(self) -> str:
        return self._value

    def set_value(self, value) -> None:
        if value in self.tiles:
            self._value = value
            for key, tile in self.tiles.items():
                tile.set_selected(key == value)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Trofeo Stream")
        self.setWindowIcon(app_icon())
        self.setMinimumSize(1060, 700)
        self.prefs = QSettings("Trofeo", "Trofeo Stream")
        self.source = None
        self.source_error = None
        try:
            self.source = desktop()
        except RuntimeError as exc:
            self.source_error = describe(exc)
        self.monitors: list[Monitor] = []
        self.info: DisplayInfo | None = None
        self.region: Rect | None = None
        self.session: Session | None = None
        self.worker: StreamWorker | None = None
        self.quitting = False
        self.tray_hint_shown = False
        self.picker: RegionPicker | None = None
        self.vdd_target_modes: dict[str, set[tuple[int, int]]] | None = None
        self.vdd_applying = False

        root = QWidget()
        root.setObjectName("Root")
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._sidebar())
        layout.addWidget(self._main(), 1)
        self.setCentralWidget(root)
        self._tray()
        self._restore()
        self._sync_mode()
        if self.source_error:
            self.banner(self.source_error, "error")
        QTimer.singleShot(0, self.refresh)

    # ---------------------------------------------------------------- layout
    def _sidebar(self) -> QWidget:
        side = QWidget()
        side.setObjectName("Sidebar")
        side.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        side.setFixedWidth(292)
        col = QVBoxLayout(side)
        col.setContentsMargins(18, 20, 18, 18)
        col.setSpacing(14)

        brand = QHBoxLayout()
        logo = label()
        logo.setPixmap(QPixmap.fromImage(paint_icon(76)).scaled(
            38, 38, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(label("Trofeo Stream", "AppName"))
        names.addWidget(label(f"USB 副屏推流 · v{__version__}", "Faint"))
        brand.addWidget(logo)
        brand.addLayout(names, 1)
        col.addLayout(brand)

        device = Card("副屏")
        status = QHBoxLayout()
        self.device_dot = Dot()
        self.device_state = label("正在检测…", "Value")
        status.addWidget(self.device_dot)
        status.addWidget(self.device_state, 1)
        self.refresh_button = QPushButton("刷新")
        self.refresh_button.setObjectName("Ghost")
        self.refresh_button.clicked.connect(self.refresh)
        status.addWidget(self.refresh_button)
        device.body.addLayout(status)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(7)
        self.device_fields = {}
        self.device_captions = {}
        for index, (key, caption) in enumerate((("firmware", "固件"), ("link", "连接"), ("boot", "启动"))):
            title = label(caption, "Muted")
            title.setMinimumWidth(64)
            grid.addWidget(title, index, 0)
            value = label("—")
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(value, index, 1)
            self.device_fields[key] = value
            self.device_captions[key] = title
        grid.setColumnStretch(1, 1)
        for widget in (self.device_fields["boot"], self.device_captions["boot"]):
            widget.hide()  # only when an image would fall back unless confirmed
        device.body.addLayout(grid)
        col.addWidget(device)

        light = Card("副屏设置")
        self.brightness = QSlider(Qt.Orientation.Horizontal)
        self.brightness.setRange(0, 100)
        self.brightness_value = label("—", "Value")
        self.brightness_value.setMinimumWidth(38)
        self.brightness_value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        light.body.addLayout(row("背光", self.brightness, self.brightness_value, stretch=True))
        self.brightness_timer = QTimer(self, singleShot=True, interval=220)
        self.brightness_timer.timeout.connect(self._apply_brightness)
        self.brightness.valueChanged.connect(self._brightness_changed)
        self.brightness.setEnabled(False)
        self.refresh_rate = QComboBox()
        for hz in REFRESH_RATES:
            self.refresh_rate.addItem(f"{hz} Hz", hz)
        self.refresh_rate.setToolTip(f"整屏镜像建议 {MIRROR_REFRESH_HZ} Hz：60 Hz 下解码一帧超过刷新周期，"
                                     "实际只有约 30 FPS。保存在副屏上，重启副屏后生效。")
        self.refresh_rate.activated.connect(self._refresh_rate_chosen)
        self.refresh_rate.setMinimumWidth(110)
        light.body.addLayout(row("刷新率", self.refresh_rate))
        self.restart_button = QPushButton("重启副屏以应用刷新率")
        self.restart_button.clicked.connect(self._restart_display)
        self.restart_button.hide()
        light.body.addWidget(self.restart_button)
        self.idle_timeout = QComboBox()
        self.idle_timeout.setMinimumWidth(110)
        self._fill_idle_presets(5)
        self.idle_timeout.setToolTip("停止推流后，副屏经过这么久回到状态页")
        self.idle_timer = QTimer(self, singleShot=True, interval=100)
        self.idle_timer.timeout.connect(self._apply_idle_timeout)
        self.idle_timeout.activated.connect(lambda _i: self.idle_timer.start())
        light.body.addLayout(row("待机", self.idle_timeout))
        light.body.addWidget(label(f"整屏镜像建议 {MIRROR_REFRESH_HZ} Hz。刷新率保存在副屏上，重启副屏后生效。",
                                   "Faint", wrap=True))
        for widget in (self.refresh_rate, self.idle_timeout):
            widget.setEnabled(False)
        col.addWidget(light)

        col.addWidget(self._platform_card())
        col.addStretch(1)
        return side

    IDLE_PRESETS = (0, 5, 10, 30, 60, 300, 600)

    def _fill_idle_presets(self, current: int) -> None:
        def title(seconds: int) -> str:
            if seconds == 0:
                return "从不"
            return f"{seconds // 60} 分钟" if seconds >= 60 and seconds % 60 == 0 else f"{seconds} 秒"

        self.idle_timeout.blockSignals(True)
        self.idle_timeout.clear()
        for seconds in sorted(set(self.IDLE_PRESETS) | {current}):
            self.idle_timeout.addItem(title(seconds), seconds)
        self.idle_timeout.setCurrentIndex(self.idle_timeout.findData(current))
        self.idle_timeout.blockSignals(False)

    def _platform_card(self) -> Card:
        card = Card("系统")
        name = {"darwin": "macOS", "win32": "Windows"}.get(sys.platform, "Linux")
        version = platform.mac_ver()[0] if sys.platform == "darwin" else platform.release()
        backend = {"darwin": "ScreenCaptureKit"}.get(sys.platform)
        if sys.platform == "win32":
            backend = "DXGI 桌面复制" if windows_helper() else "GDI（未编译 DXGI 辅助程序）"
        elif isinstance(self.source, SwayDesktop):
            backend = "Sway · grim / slurp"
        elif backend is None:
            backend = "X11 · MSS"
        card.body.addLayout(row("系统", label(f"{name} {version}".strip(), "Value")))
        card.body.addLayout(row("抓屏", label(backend, "Value")))
        if sys.platform == "win32":
            self.vdd_label = label("正在检测 Virtual Display Driver…", "Muted", wrap=True)
            card.body.addWidget(self.vdd_label)
            buttons = QHBoxLayout()
            settings = QPushButton("显示设置")
            settings.clicked.connect(lambda: os.startfile("ms-settings:display"))  # noqa: S606
            driver = QPushButton("获取 VDD 驱动")
            driver.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(VDD_URL)))
            buttons.addWidget(settings)
            buttons.addWidget(driver)
            card.body.addLayout(buttons)
            self.vdd_import_button = QPushButton("导入并应用副屏分辨率")
            self.vdd_import_button.setToolTip("添加横屏和竖屏的 60 Hz 模式，必要时重载 VDD 驱动")
            self.vdd_import_button.clicked.connect(self._import_vdd_resolutions)
            card.body.addWidget(self.vdd_import_button)
        elif sys.platform == "darwin":
            card.body.addWidget(label("推荐使用原生 macOS 版 Trofeo Stream.app。此界面仅作兼容。", "Muted", wrap=True))
            buttons = QHBoxLayout()
            permission = QPushButton("请求录屏权限")
            permission.clicked.connect(self._mac_permission)
            privacy = QPushButton("隐私设置")
            privacy.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(
                "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture")))
            buttons.addWidget(permission)
            buttons.addWidget(privacy)
            card.body.addLayout(buttons)
        else:
            hint = ("Sway 会话可自动创建虚拟输出。" if isinstance(self.source, SwayDesktop)
                    else "X11 需先由显卡驱动或 XRandR 提供一块扩展虚拟输出，再在右侧选择它。")
            card.body.addWidget(label(hint, "Muted", wrap=True))
        return card

    def _main(self) -> QWidget:
        main = QWidget()
        col = QVBoxLayout(main)
        col.setContentsMargins(24, 20, 24, 20)
        col.setSpacing(14)

        self.mode = ModePicker()
        self.mode.changed.connect(lambda _value: self._sync_mode())
        col.addWidget(self.mode)

        self.banner_label = label("", "Banner", wrap=True)
        self.banner_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.banner_label.setOpenExternalLinks(True)
        self.banner_label.hide()
        col.addWidget(self.banner_label)

        preview_card = Card()
        preview_card.body.setContentsMargins(6, 6, 6, 6)
        self.preview = PanelPreview()
        self.preview.clicked.connect(self.pick_region)
        preview_card.body.addWidget(self.preview)
        preview_row = QHBoxLayout()
        preview_row.setSpacing(14)
        preview_row.addWidget(preview_card, 1)
        if sys.platform == "win32":
            controls = QWidget()
            self.portrait_controls = QVBoxLayout(controls)
            self.portrait_controls.setContentsMargins(0, 0, 0, 0)
            self.portrait_controls.setSpacing(14)
            self.portrait_controls.addStretch(1)
            self.portrait_scroll = QScrollArea()
            self.portrait_scroll.setFrameShape(QFrame.Shape.NoFrame)
            self.portrait_scroll.setWidgetResizable(True)
            self.portrait_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.portrait_scroll.setWidget(controls)
            self.portrait_scroll.hide()
            preview_row.addWidget(self.portrait_scroll, 2)
        col.addLayout(preview_row, 1)

        # High-frequency actions: large and right under the preview.
        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.pick_button = QPushButton("✂  框选区域")
        self.pick_button.setObjectName("Action")
        self.pick_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pick_button.setToolTip("Ctrl+R · 拖动玻璃框选推流区域，拖角等比缩放，拖边调整单边")
        self.pick_button.setShortcut("Ctrl+R")
        self.pick_button.clicked.connect(self.pick_region)
        self.whole_button = QPushButton("▢  整块屏幕")
        self.whole_button.setObjectName("Action")
        self.whole_button.setToolTip("推流「区域」卡片中所选显示器的完整画面")
        self.whole_button.clicked.connect(self._whole_display)
        actions.addWidget(self.pick_button)
        actions.addWidget(self.whole_button)
        self.status = label("", "Muted", wrap=True)
        actions.addWidget(self.status, 1)
        self.start_button = QPushButton("▶  开始推流")
        self.start_button.setObjectName("Primary")
        self.start_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_button.setToolTip("Ctrl+Enter")
        self.start_button.setShortcut("Ctrl+Return")
        self.start_button.clicked.connect(self.toggle_stream)
        actions.addWidget(self.start_button)
        col.addLayout(actions)

        cards = QHBoxLayout()
        cards.setSpacing(14)
        self.picture_card = self._picture_card()
        cards.addWidget(self.picture_card, 1)
        self.mode_stack = QStackedWidget()
        self.mode_stack.addWidget(self._virtual_card())
        self.mode_stack.addWidget(self._region_card())
        cards.addWidget(self.mode_stack, 1)
        col.addLayout(cards)
        self.settings_layout = cards
        return main

    def _sync_preview_layout(self) -> None:
        if sys.platform != "win32":
            return
        width, height = self.preview.logical
        portrait = height > width
        if self.preview.portrait_layout == portrait:
            return

        self.preview.portrait_layout = portrait
        # The mode picker stays across the top; only the settings cards move beside the tall preview.
        if portrait:
            for position, widget in enumerate((self.picture_card, self.mode_stack)):
                self.portrait_controls.insertWidget(position, widget)
            minimum = self.portrait_scroll.widget().minimumSizeHint().width()
            self.portrait_scroll.setMinimumWidth(minimum + self.portrait_scroll.verticalScrollBar().sizeHint().width())
            self.portrait_scroll.show()
        else:
            self.settings_layout.addWidget(self.picture_card, 1)
            self.settings_layout.addWidget(self.mode_stack, 1)
            self.portrait_scroll.hide()
        self.preview.update()

    def _picture_card(self) -> Card:
        card = Card("画面")
        self.rotation = Segmented([(0, "0° 横屏"), (90, "90° 竖屏"), (180, "180°"), (270, "270°")], tooltips=[
            "横屏正向，与固件待机页同向", "副屏顺时针竖放", "横屏倒置", "副屏逆时针竖放"])
        self.rotation.changed.connect(self._settings_changed)
        card.body.addLayout(row("方向", self.rotation))
        self.fit = Segmented([("contain", "完整显示"), ("cover", "填满裁切")], tooltips=[
            "等比缩放显示全部内容，空白处填黑", "等比放大填满副屏，超出部分裁掉"])
        self.fit.changed.connect(self._settings_changed)
        card.body.addLayout(row("适配", self.fit))
        self.fps = QSlider(Qt.Orientation.Horizontal)
        self.fps.setRange(1, 60)
        self.fps_value = label("", "Value")
        self.fps_value.setMinimumWidth(52)
        self.fps.valueChanged.connect(lambda v: (self.fps_value.setText(f"{v} FPS"), self._settings_changed()))
        card.body.addLayout(row("帧率", self.fps, self.fps_value, stretch=True))
        return card

    def _virtual_card(self) -> Card:
        card = Card("扩展显示器")
        self.virtual_target = QComboBox()
        self.virtual_target.setMinimumWidth(220)
        card.body.addLayout(row("目标", self.virtual_target, stretch=True))
        if sys.platform == "darwin":
            text = "开始后新建一块 1920×462（竖屏 462×1920）的虚拟显示器，停止时自动移除。可在系统设置 › 显示器中调整排列。"
        elif sys.platform == "win32":
            self.virtual_mode_status = label("正在检查 Windows 虚拟屏模式…", "Muted", wrap=True)
            self.virtual_target.currentIndexChanged.connect(self._update_vdd_target)
            card.body.addWidget(self.virtual_mode_status)
            return card
        elif isinstance(self.source, SwayDesktop):
            text = "开始后通过 swaymsg 新建一个输出，停止时禁用。"
        else:
            text = "X11 不能自动创建显示器。请选择已由驱动提供的扩展虚拟输出。"
        card.body.addWidget(label(text, "Muted", wrap=True))
        card.body.addStretch(1)
        return card

    def _region_card(self) -> Card:
        card = Card("区域")
        self.region_display = QComboBox()
        self.region_display.setMinimumWidth(200)
        self.region_display.currentIndexChanged.connect(lambda _i: self._update_status())
        card.body.addLayout(row("来源", self.region_display, stretch=True))
        self.coords = []
        for caption, fields in (("位置", (("X", -100000), ("Y", -100000))), ("大小", (("W", 1), ("H", 1)))):
            line = QHBoxLayout()
            line.setSpacing(8)
            title = label(caption, "Muted")
            title.setMinimumWidth(64)
            line.addWidget(title)
            for name, low in fields:
                letter = label(name, "Faint")
                letter.setFixedWidth(14)
                line.addWidget(letter)
                box = QSpinBox()
                box.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
                box.setAlignment(Qt.AlignmentFlag.AlignRight)
                box.setRange(low, 100000)
                box.setMinimumWidth(72)
                box.setKeyboardTracking(False)
                box.valueChanged.connect(self._coords_changed)
                line.addWidget(box, 1)
                self.coords.append(box)
            card.body.addLayout(line)

        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(round(ZOOM_MIN * 100), round(ZOOM_MAX * 100))
        self.zoom_value = label("", "Value")
        self.zoom_value.setMinimumWidth(52)
        self.zoom.valueChanged.connect(lambda v: (self.zoom_value.setText(f"{v / 100:.2f}×"), self._settings_changed()))
        self.zoom_free = QDoubleSpinBox()
        self.zoom_free.setDecimals(4)
        self.zoom_free.setRange(0.0001, 100000)
        self.zoom_free.setSuffix(" ×")
        self.zoom_free.setKeyboardTracking(False)
        self.zoom_free.valueChanged.connect(self._settings_changed)
        self.unlimited = Toggle()
        self.unlimited.setToolTip("允许任意缩放倍数。极端倍数下的性能不做保证。")
        self.unlimited.toggled.connect(self._unlimited_changed)
        zoom_row = row("缩放", self.zoom, self.zoom_free, self.zoom_value, stretch=True)
        card.body.addLayout(zoom_row)
        card.body.addLayout(row("不限缩放", self.unlimited, label("默认 0.25–4×，打开后可输入任意倍数", "Faint")))
        return card

    def _tray(self) -> None:
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip("Trofeo Stream")
        menu = QMenu()
        show = QAction("显示主窗口", menu)
        show.triggered.connect(self._show_window)
        self.tray_toggle = QAction("开始推流", menu)
        self.tray_toggle.triggered.connect(self.toggle_stream)
        leave = QAction("退出", menu)
        leave.triggered.connect(self.quit)
        menu.addActions([show, self.tray_toggle])
        menu.addSeparator()
        menu.addAction(leave)
        self.tray_menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: reason == QSystemTrayIcon.ActivationReason.Trigger
                                    and sys.platform != "darwin" and self._show_window())
        self.tray.show()

    # ----------------------------------------------------------- preferences
    def _restore(self) -> None:
        p = self.prefs
        self.mode.set_value(p.value("mode", "virtual"))
        rotate = p.value("rotate", DEFAULT_ROTATION, type=int)
        if not p.value("rotation_upright_at_zero", False, type=bool):
            # Older builds saved native angles. Preserve the physical portrait direction.
            rotate = {90: 270, 270: 90}.get(rotate, DEFAULT_ROTATION)
            p.setValue("rotate", rotate)
            p.setValue("rotation_upright_at_zero", True)
        self.rotation.set_value(rotate)
        self.fit.set_value(p.value("fit", "contain"))
        if not p.value("fps_jpeg", False, type=bool):
            p.setValue("fps", 30)  # 0.2 capped RGB565 streams at 30; JPEG streams default to 30 and allow 60
            p.setValue("fps_jpeg", True)
        self.fps.setValue(int(p.value("fps", 30)))
        self.fps_value.setText(f"{self.fps.value()} FPS")
        self.unlimited.setChecked(p.value("unlimited", False, type=bool))
        zoom = float(p.value("zoom", 1.0))
        self.zoom_free.setValue(zoom)
        self.zoom.setValue(round(min(max(zoom, ZOOM_MIN), ZOOM_MAX) * 100))
        self.zoom_value.setText(f"{self.zoom.value() / 100:.2f}×")
        self._unlimited_changed(self.unlimited.isChecked())
        region = p.value("region")
        if region:
            try:
                self._set_region(Rect(*map(int, str(region).split(","))))
            except (TypeError, ValueError):
                pass

    def _save(self) -> None:
        p = self.prefs
        p.setValue("mode", self.mode.value())
        p.setValue("rotate", self.rotation.value())
        p.setValue("fit", self.fit.value())
        p.setValue("fps", self.fps.value())
        p.setValue("unlimited", self.unlimited.isChecked())
        p.setValue("zoom", self._zoom())
        p.setValue("virtual_target", self.virtual_target.currentData() or "")
        p.setValue("region_display", self.region_display.currentData() or "")
        if self.region:
            r = self.region
            p.setValue("region", f"{r.x},{r.y},{r.width},{r.height}")

    # ----------------------------------------------------------------- state
    def banner(self, text: str | None, kind: str = "info") -> None:
        if not text:
            self.banner_label.hide()
            return
        self.banner_label.setText(text)
        self.banner_label.setProperty("kind", kind)
        self.banner_label.style().unpolish(self.banner_label)
        self.banner_label.style().polish(self.banner_label)
        self.banner_label.show()

    def _zoom(self) -> float:
        return self.zoom_free.value() if self.unlimited.isChecked() else self.zoom.value() / 100

    def _settings(self) -> Settings:
        return Settings(self.rotation.value(), float(self.fps.value()), self.fit.value(), self._zoom(),
                        self.unlimited.isChecked()).validate()

    def _logical(self) -> tuple[int, int]:
        width, height = (self.info.width, self.info.height) if self.info else PANEL
        return logical_size(width, height, self.rotation.value())

    def _sync_mode(self) -> None:
        region = self.mode.value() == "region"
        self.mode_stack.setCurrentIndex(1 if region else 0)
        self.preview.set_logical(*self._logical())
        self._sync_preview_layout()
        self._update_controls()
        self._update_status()

    def _update_controls(self) -> None:
        streaming = self.session is not None
        virtual = self.mode.value() == "virtual"
        self.mode.setEnabled(not streaming)
        self.rotation.setEnabled(not (streaming and virtual))
        self.virtual_target.setEnabled(not streaming)
        self.start_button.setText("■  停止推流" if streaming else "▶  开始推流")
        region = self.mode.value() == "region"
        self.pick_button.setVisible(region)
        self.whole_button.setVisible(region)
        self.pick_button.setText("✂  重新框选" if self.region else "✂  框选区域")
        self.start_button.setEnabled(not self.vdd_applying and (streaming or not region or self.region is not None))
        self.preview.set_action("✂  点击框选推流区域" if region and self.region is None and not streaming else "")
        self.start_button.setProperty("streaming", streaming)
        self.start_button.style().unpolish(self.start_button)
        self.start_button.style().polish(self.start_button)
        self.refresh_button.setEnabled(not streaming and not self.vdd_applying)
        self.restart_button.setEnabled(not streaming)
        if sys.platform == "win32":
            self.vdd_import_button.setEnabled(not streaming and not self.vdd_applying)
        if self.tray:
            self.tray_toggle.setText("停止推流" if streaming else "开始推流")
            self.tray.setToolTip("Trofeo Stream · 推流中" if streaming else "Trofeo Stream")

    def _update_status(self, text: str | None = None) -> None:
        if text is None:
            if self.mode.value() == "region":
                r = self.region
                text = (f"区域 {r.width}×{r.height}，位于 ({r.x}, {r.y})" if r else "尚未选择区域：点击预览或「框选区域」。")
            else:
                w, h = self._logical()
                text = f"将以 {w}×{h} 的扩展显示器推流。"
        self.status.setText(text)

    def _settings_changed(self, *_args) -> None:
        if self.session is None:
            self.preview.set_logical(*self._logical())
            if sys.platform == "win32":
                self._sync_preview_layout()
                self._update_status()
            self._update_vdd_target()
            return
        try:
            settings = self._settings()
        except ValueError as exc:
            self.banner(str(exc), "error")
            return
        self.session.update(rotate=settings.rotate, fps=settings.fps, fit=settings.fit, zoom=settings.zoom,
                            unlimited_zoom=settings.unlimited_zoom)
        size = self._logical()
        if sys.platform == "win32" and self.preview.logical != size:
            self.preview.set_logical(*size)
            self._sync_preview_layout()
        else:
            self.preview.logical = size

    def _unlimited_changed(self, on: bool) -> None:
        if on:
            self.zoom_free.setValue(self.zoom.value() / 100)
        else:
            self.zoom.setValue(round(min(max(self.zoom_free.value(), ZOOM_MIN), ZOOM_MAX) * 100))
        self.zoom.setVisible(not on)
        self.zoom_value.setVisible(not on)
        self.zoom_free.setVisible(on)
        self._settings_changed()

    # --------------------------------------------------------------- devices
    def refresh(self) -> None:
        if self.session is not None:
            return
        self.device_state.setText("正在检测…")
        self.device_dot.set_color(theme.FAINT)

        def probe() -> DisplayInfo:
            with Display() as device:
                return device.info

        background(probe, self._device_found, self._device_missing)
        if self.source is not None:
            background(self.source.monitors, self._monitors_found, lambda m: self.banner(m, "error"))
        if sys.platform == "win32":
            from ..windows import vdd_modes, vdd_status
            background(vdd_status, self._vdd_found, lambda _m: None)
            background(vdd_modes, self._vdd_modes_found)

    def _device_found(self, info: DisplayInfo) -> None:
        self.info = info
        self.device_dot.set_color(theme.SUCCESS if self.session is None else theme.ACCENT)
        self.device_state.setText("已连接" if self.session is None else "推流中")
        self.device_fields["firmware"].setText(info.firmware)
        speed = {True: "高速 USB", False: "全速 USB"}.get(info.high_speed, "USB")
        self.device_fields["link"].setText(f"{speed} · {'硬件 JPEG' if info.jpeg else 'RGB565'}")
        self.device_fields["link"].setProperty("warn", not info.jpeg or info.high_speed is False)
        self.device_fields["boot"].setText("未确认")
        for widget in (self.device_fields["boot"], self.device_captions["boot"]):
            widget.setVisible(info.needs_confirmation)
        self.device_fields["firmware"].setToolTip(f"能力位 0x{info.capabilities:03X}")
        if not self.brightness.isSliderDown() and not self.brightness_timer.isActive():
            self.brightness.blockSignals(True)
            self.brightness.setValue(info.brightness)
            self.brightness.blockSignals(False)
            self.brightness_value.setText(f"{info.brightness}%")
        self.brightness.setEnabled(True)
        configurable = info.configurable and info.refresh_hz is not None
        self.refresh_rate.setEnabled(configurable)
        self.idle_timeout.setEnabled(configurable)
        if configurable and not self.idle_timer.isActive():
            self.refresh_rate.setCurrentIndex(max(0, self.refresh_rate.findData(
                info.configured_refresh_hz or info.refresh_hz)))
            self._fill_idle_presets(round(info.idle_timeout_ms / 1000))
        self.restart_button.setVisible(configurable and info.refresh_pending)
        if info.refresh_pending:
            self.restart_button.setText(f"重启副屏以应用 {info.configured_refresh_hz} Hz（当前 {info.refresh_hz} Hz）")
        if self.session is None:
            self.preview.set_logical(*self._logical())
        if self.banner_label.property("kind") in ("error", "warn") and "副屏" in self.banner_label.text():
            self.banner(None)
        notices = info.notices()
        if "no-jpeg" in notices:
            self.banner("这版固件不支持硬件 JPEG，将以 RGB565 推流，帧率较低。建议升级固件。"
                        f'<a href="{FLASH_GUIDE_URL}">升级指南</a>', "warn")
        elif "old-firmware" in notices:
            self.banner("这版固件早于公开 API v1（0.15）。推流可以照常使用，建议升级固件。"
                        f'<a href="{FLASH_GUIDE_URL}">升级指南</a>', "warn")

    def _device_missing(self, message: str) -> None:
        self.info = None
        self.device_dot.set_color(theme.DANGER)
        self.device_state.setText("未连接")
        for field in self.device_fields.values():
            field.setText("—")
        for widget in (self.device_fields["boot"], self.device_captions["boot"]):
            widget.hide()
        for widget in (self.brightness, self.refresh_rate, self.idle_timeout):
            widget.setEnabled(False)
        self.restart_button.hide()
        self.brightness_value.setText("—")
        self.banner(message, "warn")

    def _monitors_found(self, monitors: list[Monitor]) -> None:
        self.monitors = monitors
        auto = {"darwin": "新建虚拟显示器", "win32": "自动选择 Virtual Display Driver"}.get(sys.platform)
        if auto is None and isinstance(self.source, SwayDesktop):
            auto = "新建 Sway 输出"
        saved_virtual = self.virtual_target.currentData() or self.prefs.value("virtual_target", "")
        saved_region = self.region_display.currentData() or self.prefs.value("region_display", "")
        for combo in (self.virtual_target, self.region_display):
            combo.blockSignals(True)
            combo.clear()
        if auto:
            self.virtual_target.addItem(auto, None)
        for monitor in monitors:
            b = monitor.bounds
            text = f"{monitor.label} · {b.width}×{b.height} @ ({b.x}, {b.y})" + (" · 主屏" if monitor.primary else "")
            if sys.platform == "win32":
                display = monitor.key.rsplit("\\", 1)[-1]
                current = f"{monitor.label} · {display} · 当前 {b.width}×{b.height}"
                self.virtual_target.addItem(current + (" · 主屏" if monitor.primary else ""), monitor.key)
            else:
                self.virtual_target.addItem(text, monitor.key)
            self.region_display.addItem(text, monitor.key)
        for combo, saved in ((self.virtual_target, saved_virtual), (self.region_display, saved_region)):
            index = combo.findData(saved) if saved else -1
            if index < 0 and combo is self.region_display:
                index = next((i for i, m in enumerate(monitors) if m.primary), 0)
            if index < 0 and combo is self.virtual_target and not auto:
                index = next((i for i, m in enumerate(monitors) if not m.primary), 0)
            combo.setCurrentIndex(max(0, index))
            combo.blockSignals(False)
        self._update_status()
        self._update_vdd_target()

    def _vdd_found(self, status: tuple[int, int]) -> None:
        installed, extended = status
        if not installed:
            text = "未检测到 Virtual Display Driver。扩展显示器模式需要先安装它。区域推流不受影响。"
        elif not extended:
            text = f"已安装 Virtual Display Driver（{installed} 个输出），但没有处于“扩展”模式的虚拟屏。"
        else:
            text = f"Virtual Display Driver 就绪：{extended} 块扩展虚拟屏。"
        self.vdd_label.setText(text)

    def _vdd_modes_found(self, modes: dict[str, set[tuple[int, int]]]) -> None:
        self.vdd_target_modes = modes
        self._update_vdd_target()

    def _update_vdd_target(self) -> None:
        if sys.platform != "win32" or self.session is not None:
            return

        modes = self.vdd_target_modes
        key = self.virtual_target.currentData()
        width, height = self._logical()
        target = f"{width}×{height} @ 60 Hz"
        if modes is None:
            text = "正在检查 Windows 虚拟屏模式…"
        elif key is None and len(modes) > 1:
            text = f"请选择一块 VDD 虚拟屏。推流目标为 {target}。"
        elif key is None and not modes:
            text = "未找到 VDD 扩展屏。请安装驱动并在 Windows 显示设置中启用扩展。"
        else:
            detected = modes.get(key) if key is not None else next(iter(modes.values()))
            if detected is None:
                text = "所选显示器将以当前桌面尺寸推流。"
            elif (width, height) in detected:
                text = f"目标 {target} 已可用。开始推流时切换，停止后恢复。"
            else:
                text = f"Windows 尚未加载目标 {target}。请点击「导入并应用副屏分辨率」。"
        self.virtual_mode_status.setText(text)

    def _import_vdd_resolutions(self) -> None:
        from ..vdd import apply_resolutions
        from ..windows import vdd_modes, vdd_status

        if self.session is not None or self.vdd_applying:
            return
        button = self.vdd_import_button
        self.vdd_applying = True
        self._update_controls()
        button.setText("正在应用…")
        self.banner("正在导入并检查 Windows 模式。如需重载 VDD，Windows 会请求管理员确认。")

        def finish(message: str, kind: str, modes: dict[str, set[tuple[int, int]]] | None = None) -> None:
            self.vdd_applying = False
            button.setText("导入并应用副屏分辨率")
            self._update_controls()
            self.banner(message, kind)
            if modes is None:
                background(vdd_modes, self._vdd_modes_found)
            else:
                self._vdd_modes_found(modes)
            background(vdd_status, self._vdd_found, lambda _m: None)
            if self.source is not None:
                background(self.source.monitors, self._monitors_found, lambda m: self.banner(m, "error"))

        def apply():
            try:
                return apply_resolutions()
            except FileNotFoundError as exc:
                raise RuntimeError("找不到 VDD 配置。请先安装 Virtual Display Driver。") from exc
            except PermissionError as exc:
                if getattr(exc, "winerror", None) == 32:
                    raise RuntimeError("VDD 配置正在使用。请关闭驱动管理器后重试。") from exc
                raise RuntimeError("无法写入 VDD 配置。请以管理员身份运行 Trofeo Stream 后重试。") from exc

        def done(modes) -> None:
            finish("Windows 已加载 1920×462 和 462×1920 的 60 Hz 模式。", "info", modes)

        background(apply, done, lambda message: finish(message, "error"))

    def _brightness_changed(self, value: int) -> None:
        self.brightness_value.setText(f"{value}%")
        self.brightness_timer.start()

    def _apply_brightness(self) -> None:
        value = self.brightness.value()
        if self.session is not None:
            self.session.set_brightness(value)
            return

        def apply() -> None:
            with Display() as device:
                device.set_brightness(value)

        background(apply, None, lambda m: self.banner(m, "error"))

    def _device_job(self, job, done_message: str | None = None) -> None:
        """Run ``job(display)`` on the open stream, or open the display for it, then show the new state."""
        def work(device: Display) -> DisplayInfo:
            job(device)
            return device.refresh_info()

        if self.session is not None:
            self.session.submit(work)
            if done_message:
                self.banner(done_message, "info")
            return

        def standalone() -> DisplayInfo:
            with Display() as device:
                return work(device)

        def done(info: DisplayInfo) -> None:
            self._device_found(info)
            if done_message:
                self.banner(done_message, "info")

        background(standalone, done, lambda m: self.banner(m, "error"))

    def _refresh_rate_chosen(self, _index: int) -> None:
        hz = self.refresh_rate.currentData()
        if self.info is not None and hz == (self.info.configured_refresh_hz or self.info.refresh_hz):
            return
        self._device_job(lambda device: device.set_refresh_rate(hz))

    def _apply_idle_timeout(self) -> None:
        milliseconds = self.idle_timeout.currentData() * 1000
        if self.info is None or milliseconds != self.info.idle_timeout_ms:
            self._device_job(lambda device: device.set_idle_timeout(milliseconds))

    def _restart_display(self) -> None:
        if self.session is not None:
            return
        self.restart_button.setEnabled(False)
        self.device_state.setText("正在重启副屏…")
        self.device_dot.set_color(theme.WARNING)

        def restart() -> DisplayInfo:
            with Display() as device:
                return device.restart()

        def failed(message: str) -> None:
            self.restart_button.setEnabled(True)
            self._device_missing(message)

        background(restart, lambda info: (self.restart_button.setEnabled(True), self._device_found(info)), failed)

    def _mac_permission(self) -> None:
        background(lambda: run(mac_helper(), "permission", timeout=120),
                   lambda _v: self.banner("录屏权限已授予。", "info"),
                   lambda _m: self.banner("请在系统设置 › 隐私与安全性 › 录屏与系统录音中允许本程序，然后重新打开。", "warn"))

    # ---------------------------------------------------------------- region
    def _selected_monitor(self) -> Monitor | None:
        key = self.region_display.currentData()
        return next((m for m in self.monitors if m.key == key), None)

    def _set_region(self, region: Rect) -> None:
        if region.width < 1 or region.height < 1:
            return
        self.region = region
        for box, value in zip(self.coords, (region.x, region.y, region.width, region.height)):
            box.blockSignals(True)
            box.setValue(value)
            box.blockSignals(False)
        self._update_status()
        self._update_controls()
        if self.session is not None and self.mode.value() == "region":
            try:
                monitor = resolve_region(self.source, self.monitors, region, None)
            except (RuntimeError, ValueError) as exc:
                self.banner(describe(exc), "error")
                return
            self.session.retarget(monitor, region)

    def _coords_changed(self, *_args) -> None:
        x, y, w, h = (box.value() for box in self.coords)
        self._set_region(Rect(x, y, w, h))

    def _whole_display(self) -> None:
        monitor = self._selected_monitor()
        if monitor is not None:
            self._set_region(monitor.bounds)

    def pick_region(self) -> None:
        if self.source is None:
            return
        if isinstance(self.source, SwayDesktop):
            background(self.source.select, lambda rect: rect and self._set_region(rect),
                       lambda m: self.banner(m, "error"))
            return
        monitor = self._selected_monitor()
        if monitor is None:
            self.banner("没有可用的显示器。点左侧「刷新」后重试。", "error")
            return

        def grab():
            with self.source.capture(monitor.bounds, monitor) as read:
                return read()

        self.hide()
        QTimer.singleShot(280, lambda: background(
            grab, lambda image: self._show_picker(image, monitor),
            lambda m: (self._show_window(), self.banner(m, "error"))))

    def _show_picker(self, image, monitor: Monitor) -> None:
        w, h = self._logical()
        self.picker = RegionPicker(to_qimage(image), monitor, w / h, self.region)
        self.picker.selected.connect(lambda rect: (self._set_region(rect), self._show_window()))
        self.picker.cancelled.connect(self._show_window)
        self.picker.open()

    def _show_window(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    # --------------------------------------------------------------- stream
    def toggle_stream(self) -> None:
        if self.session is not None:
            self.stop_stream()
        else:
            self.start_stream()

    def start_stream(self) -> None:
        if self.vdd_applying:
            return
        if self.source is None:
            self.banner(self.source_error or "当前桌面会话不受支持。", "error")
            return
        try:
            settings = self._settings()
        except ValueError as exc:
            self.banner(str(exc), "error")
            return
        virtual = self.mode.value() == "virtual"
        if virtual:
            options = {"virtual": True, "display": self.virtual_target.currentData()}
        else:
            if self.region is None:
                self.banner("请先框选一个区域。", "warn")
                return
            options = {"virtual": False, "display": None, "region": self.region}
        self.banner(None)
        self.session = Session(settings, preview_interval=0.1)
        worker = StreamWorker(self.session, self.source, options)
        worker.device.connect(self._device_found)
        worker.disconnected.connect(self._stream_disconnected)
        worker.notice.connect(lambda m: self.banner(m, "error"))
        worker.ready.connect(self._stream_ready)
        worker.stats.connect(self._stream_stats)
        worker.preview.connect(self.preview.set_frame)
        worker.failed.connect(lambda m: self.banner(m, "error"))
        worker.finished.connect(self._stream_finished)
        self.worker = worker
        self.preview.set_logical(*self._logical())
        self.preview.set_live(True, "正在连接…")
        self._update_controls()
        self._update_status("正在打开副屏…")
        self._save()
        worker.start()

    def stop_stream(self) -> None:
        if self.session is not None:
            self.session.stop()
            self.start_button.setEnabled(False)
            self.start_button.setText("正在停止…")
            self.preview.set_action("")

    def _stream_ready(self, monitor: Monitor | None, bounds: Rect) -> None:
        self.device_dot.set_color(theme.ACCENT)
        self.device_state.setText("推流中")
        if self.mode.value() == "virtual" and monitor is not None:
            self._update_status(f"扩展显示器 {monitor.key} · {bounds.width}×{bounds.height}，位于桌面 "
                                f"({bounds.x}, {bounds.y})。把窗口拖过去即可显示在副屏上。")
            if self.vdd_target_modes and monitor.key in self.vdd_target_modes:
                self.virtual_mode_status.setText(f"已切换到 {bounds.width}×{bounds.height} @ 60 Hz。")
        else:
            self._update_status(f"正在推流区域 {bounds.width}×{bounds.height}，位于 ({bounds.x}, {bounds.y})")

    def _stream_disconnected(self, _error: str) -> None:
        self.device_dot.set_color(theme.WARNING)
        self.device_state.setText("已断开")
        self.preview.set_live(True, "副屏已断开，重新连接后自动继续…")

    def _stream_stats(self, stats: Stats) -> None:
        self.preview.set_live(True, f"{stats.fps:.1f} FPS · {stats.frames:,} 帧")

    def _stream_finished(self) -> None:
        self.session = None
        self.worker = None
        self.start_button.setEnabled(True)
        self.preview.set_live(False)
        self.preview.set_frame(None)
        self.preview.set_logical(*self._logical())
        self._update_controls()
        self._update_status()
        self._update_vdd_target()
        if self.info is not None:
            self.device_dot.set_color(theme.SUCCESS)
            self.device_state.setText("已连接")
        if self.quitting:
            QApplication.quit()

    # ------------------------------------------------------------- lifetime
    def closeEvent(self, event) -> None:  # noqa: N802
        self._save()
        if self.session is not None and self.tray is not None and not self.quitting:
            event.ignore()
            self.hide()
            if not self.tray_hint_shown:
                self.tray.showMessage("Trofeo Stream", "仍在后台推流。可从托盘或菜单栏图标停止。", app_icon(), 4000)
                self.tray_hint_shown = True
            return
        if self.session is not None:
            event.ignore()
            self.quit()
            return
        event.accept()
        QApplication.quit()

    def quit(self) -> None:
        self._save()
        self.quitting = True
        if self.session is None:
            QApplication.quit()
            return
        self.session.stop()
        # The worker's finished signal quits; give up after the USB timeout.
        QTimer.singleShot(7000, QApplication.quit)
