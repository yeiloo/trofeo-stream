"""Create the multi-platform host archive with its universal macOS helper."""

from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    if sys.platform != "darwin":
        raise SystemExit("Build the host archive on macOS with Xcode Command Line Tools.")
    output = ROOT / "dist"
    output.mkdir(exist_ok=True)
    with TemporaryDirectory() as name:
        staged = Path(name)
        for name in ("pyproject.toml", "LICENSE", "README.md"):
            shutil.copy2(ROOT / name, staged / name)
        shutil.copytree(ROOT / "trofeo_stream", staged / "trofeo_stream",
                        ignore=shutil.ignore_patterns("__pycache__", "trofeo-macos"))
        native = staged / "trofeo_stream/native"
        subprocess.run(
            ["xcrun", "clang", "-arch", "arm64", "-arch", "x86_64", "-O2", "-fobjc-arc", "-fblocks",
             "-Wall", "-Wextra", "-Werror", "-mmacosx-version-min=14.0", "-framework", "AppKit",
             "-framework", "CoreGraphics", "-framework", "ScreenCaptureKit", str(native / "macos.m"),
             "-o", str(native / "trofeo-macos")],
            check=True,
        )
        subprocess.run(["codesign", "--sign", "-", "--force", str(native / "trofeo-macos")], check=True)
        subprocess.run([sys.executable, "-m", "build", "--wheel", "--no-isolation"], cwd=staged, check=True)
        wheel, = (staged / "dist").glob("*.whl")
        version = wheel.name.split("-")[1]
        archive = output / f"trofeo-stream-{version}-host.zip"
        with ZipFile(archive, "w", ZIP_DEFLATED) as package:
            for path in (wheel, ROOT / "README.md", ROOT / "LICENSE"):
                package.write(path, path.name)
            package.writestr("SHA256SUMS", f"{sha256(wheel.read_bytes()).hexdigest()}  {wheel.name}\n")
        print(archive)


if __name__ == "__main__":
    main()
