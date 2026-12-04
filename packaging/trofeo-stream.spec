# PyInstaller spec for the Qt desktop app (Windows, Linux; macOS ships the native Swift app).
# Build through tools/build_app.py, which prepares the native helper and icons first.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).parent
ICONS = ROOT / "build" / "icons"
NATIVE = ROOT / "trofeo_stream" / "native"
NAME = "Trofeo Stream"

datas, binaries, hiddenimports = [], [], ["usb.backend.libusb1", *collect_submodules("mss")]
if sys.platform != "linux":
    d, b, h = collect_all("libusb_package")
    datas, binaries, hiddenimports = datas + d, binaries + b, hiddenimports + h
for helper in ("trofeo-win.exe", "trofeo-macos"):
    if (NATIVE / helper).is_file():
        binaries.append((str(NATIVE / helper), "trofeo_stream/native"))

icon = {"win32": ICONS / "icon.ico", "darwin": ICONS / "icon.icns"}.get(sys.platform)
icon = [str(icon)] if icon and icon.is_file() else None

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtSql",
              "PySide6.QtTest", "PySide6.QtOpenGL", "PySide6.QtDBus"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="TrofeoStream" if sys.platform == "win32" else NAME,
    console=False,
    icon=icon,
    version=str(ROOT / "build" / "version_info.txt") if sys.platform == "win32" else None,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name=NAME, upx=False)
if sys.platform == "darwin":
    from trofeo_stream import __version__

    app = BUNDLE(
        coll,
        name=f"{NAME}.app",
        icon=icon[0] if icon else None,
        bundle_identifier="io.github.yeiloo.trofeo-stream.qt",
        info_plist={
            "CFBundleShortVersionString": __version__,
            "LSMinimumSystemVersion": "14.0",
            "NSHighResolutionCapable": True,
        },
    )
