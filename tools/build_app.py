"""Build the Qt desktop app for this platform.

    python -m pip install trofeo_display-1.0.0-py3-none-any.whl   # host library from the firmware release
    python -m pip install -e ".[gui,build]"                       # (or pip install -e ../trofeo-display/host)
    python tools/build_app.py

Windows: compiles the DXGI helper (MSVC "cl" from a Developer prompt, or MinGW "g++"), freezes the app with
PyInstaller into dist/Trofeo Stream/, then builds dist/TrofeoStream-<version>-windows-x64-setup.exe when Inno
Setup's ISCC.exe is available, otherwise a portable .zip.
Linux: produces dist/trofeo-stream-<version>-linux-<arch>.tar.gz.
macOS: the shipping app is the native one in macos/ (run macos/build.sh). This script still works there and
produces a Qt build for comparison.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "trofeo_stream" / "native"
BUILD = ROOT / "build"
DIST = ROOT / "dist"
sys.path.insert(0, str(ROOT))
from trofeo_stream import __version__  # noqa: E402

VERSION_INFO = """VSVersionInfo(
  ffi=FixedFileInfo(filevers=({v}, 0), prodvers=({v}, 0), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1,
                    subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('080404b0', [
      StringStruct('CompanyName', 'Trofeo Display'),
      StringStruct('FileDescription', 'Trofeo Stream'),
      StringStruct('FileVersion', '{s}'),
      StringStruct('InternalName', 'TrofeoStream'),
      StringStruct('OriginalFilename', 'TrofeoStream.exe'),
      StringStruct('ProductName', 'Trofeo Stream'),
      StringStruct('ProductVersion', '{s}')])]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])]
)
"""


def step(text: str) -> None:
    print(f"\n==> {text}", flush=True)


def windows_helper() -> None:
    source, target = NATIVE / "windows.cpp", NATIVE / "trofeo-win.exe"
    BUILD.mkdir(exist_ok=True)
    if shutil.which("cl"):
        subprocess.run(["cl", "/nologo", "/O2", "/EHsc", "/std:c++17", "/W4", f"/Fo{BUILD}\\", str(source),
                        "/link", "d3d11.lib", "dxgi.lib", f"/OUT:{target}"], check=True)
    elif shutil.which("g++"):
        subprocess.run(["g++", "-O2", "-std=c++17", "-municode", "-static", "-Wall", "-Wextra", str(source),
                        "-ld3d11", "-ldxgi", "-o", str(target)], check=True)
    elif target.is_file():
        print(f"No C++ compiler found; reusing {target.name}.")
    else:
        print("WARNING: no MSVC (cl) or MinGW (g++) on PATH. The app will fall back to GDI capture.\n"
              "         Run this script from a 'x64 Native Tools Command Prompt for VS' to enable DXGI.")


def mac_helper() -> None:
    target = NATIVE / "trofeo-macos"
    subprocess.run(["xcrun", "clang", "-arch", "arm64", "-arch", "x86_64", "-O2", "-fobjc-arc", "-fblocks",
                    "-Wall", "-Wextra", "-Werror", "-mmacosx-version-min=14.0", "-framework", "AppKit",
                    "-framework", "CoreGraphics", "-framework", "ScreenCaptureKit", str(NATIVE / "macos.m"),
                    "-o", str(target)], check=True)
    subprocess.run(["codesign", "--sign", "-", "--force", str(target)], check=True)


def icons() -> None:
    from PIL import Image

    out = BUILD / "icons"
    out.mkdir(parents=True, exist_ok=True)
    png = out / "icon.png"
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    subprocess.run([sys.executable, "-m", "trofeo_stream.gui.icon", str(png)], check=True, cwd=ROOT, env=env)
    with Image.open(png) as image:
        image.save(out / "icon.ico", sizes=[(s, s) for s in (16, 20, 24, 32, 40, 48, 64, 128, 256)])
        image.save(out / "icon.icns")


def freeze() -> Path:
    if sys.platform == "win32":
        numbers = ", ".join((__version__.split(".") + ["0", "0", "0"])[:3])
        (BUILD / "version_info.txt").write_text(VERSION_INFO.format(v=numbers, s=__version__), encoding="utf-8")
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", str(DIST),
                    "--workpath", str(BUILD / "pyinstaller"), str(ROOT / "packaging" / "trofeo-stream.spec")],
                   check=True, cwd=ROOT)
    return DIST / ("Trofeo Stream.app" if sys.platform == "darwin" else "Trofeo Stream")


def archive(app: Path) -> Path:
    arch = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(
        platform.machine().lower(), platform.machine().lower())
    if sys.platform == "win32":
        iscc = shutil.which("iscc") or next((str(p) for p in (
            Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 6" / "ISCC.exe",
            Path(os.environ.get("ProgramFiles", "")) / "Inno Setup 6" / "ISCC.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe") if p.is_file()), None)
        if iscc:
            subprocess.run([iscc, f"/DAppVersion={__version__}", f"/DSourceDir={app}", f"/DOutputDir={DIST}",
                            str(ROOT / "packaging" / "windows" / "installer.iss")], check=True)
            return DIST / f"TrofeoStream-{__version__}-windows-{arch}-setup.exe"
        print("Inno Setup not found (winget install JRSoftware.InnoSetup); writing a portable zip instead.")
        target = DIST / f"TrofeoStream-{__version__}-windows-{arch}-portable.zip"
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as package:
            for path in app.rglob("*"):
                package.write(path, Path(app.name) / path.relative_to(app))
        return target
    if sys.platform == "darwin":
        target = DIST / f"TrofeoStream-Qt-{__version__}-macos-{arch}.zip"
        subprocess.run(["ditto", "-c", "-k", "--keepParent", str(app), str(target)], check=True)
        return target
    target = DIST / f"trofeo-stream-{__version__}-linux-{arch}.tar.gz"
    with tarfile.open(target, "w:gz") as package:
        package.add(app, arcname=f"trofeo-stream-{__version__}")
        package.add(ROOT / "packaging" / "linux" / "trofeo-stream.desktop",
                    arcname=f"trofeo-stream-{__version__}/trofeo-stream.desktop")
        package.add(BUILD / "icons" / "icon.png", arcname=f"trofeo-stream-{__version__}/trofeo-stream.png")
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--skip-helper", action="store_true", help="Do not rebuild the native capture helper")
    args = parser.parse_args()
    if not args.skip_helper:
        step("Native capture helper")
        if sys.platform == "win32":
            windows_helper()
        elif sys.platform == "darwin":
            mac_helper()
    step("Icons")
    icons()
    step("PyInstaller")
    app = freeze()
    step("Package")
    print(archive(app))


if __name__ == "__main__":
    main()
