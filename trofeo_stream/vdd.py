"""Import the Trofeo display modes into Virtual Display Driver's settings."""

from __future__ import annotations

from base64 import b64encode
import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic, sleep
from uuid import uuid4
from xml.dom import Node, minidom
from xml.parsers.expat import ExpatError

MODES = ((1920, 462), (462, 1920))
REFRESH_RATE = 60

RESTART_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
try {
    Import-Module (Join-Path $PSHOME 'Modules\PnpDevice\PnpDevice.psd1')
    $devices = @(Get-PnpDevice -Class Display -PresentOnly | Where-Object {
        $_.HardwareID -contains 'ROOT\MTTVDD'
    })
    if ($devices.Count -eq 0) { exit 3 }
    $pnputil = Join-Path ([Environment]::SystemDirectory) 'pnputil.exe'
    foreach ($device in $devices) {
        & $pnputil /restart-device $device.InstanceId | Out-Null
        if ($LASTEXITCODE -ne 0) { exit 4 }
    }
    exit 0
} catch {
    exit 4
}
"""


class _ShellExecuteInfo(c.Structure):
    _fields_ = [
        ("size", w.DWORD), ("mask", w.ULONG), ("window", w.HWND), ("verb", w.LPCWSTR),
        ("file", w.LPCWSTR), ("parameters", w.LPCWSTR), ("directory", w.LPCWSTR), ("show", c.c_int),
        ("instance", w.HINSTANCE), ("id_list", c.c_void_p), ("class_name", w.LPCWSTR),
        ("class_key", w.HKEY), ("hot_key", w.DWORD), ("icon", w.HANDLE), ("process", w.HANDLE),
    ]


def _config_path() -> Path:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\MikeTheTech\VirtualDisplayDriver",
                            access=winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            folder, _ = winreg.QueryValueEx(key, "VDDPATH")
    except FileNotFoundError:
        folder = r"C:\VirtualDisplayDriver"
    if not isinstance(folder, str) or not Path(folder).is_absolute():
        raise ValueError("VDD 配置目录无效。请检查驱动安装。")
    return Path(folder) / "vdd_settings.xml"


def _children(parent, tag):
    return (node for node in parent.childNodes if node.nodeType == Node.ELEMENT_NODE and node.tagName == tag)


def _text(element):
    return "".join(node.data for node in element.childNodes
                   if node.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE)).strip()


def _has_refresh_rate(elements):
    for element in elements:
        try:
            if float(_text(element)) == REFRESH_RATE:
                return True
        except ValueError:
            continue
    return False


def _updated_xml(original: bytes) -> bytes | None:
    try:
        document = minidom.parseString(original)
    except ExpatError as exc:
        raise ValueError(f"VDD 配置 XML 无法读取，请先修复该文件（第 {exc.lineno} 行）。") from exc
    root = document.documentElement
    resolutions = next(_children(root, "resolutions"), None)
    if root.tagName != "vdd_settings" or resolutions is None or document.doctype is not None:
        raise ValueError("VDD 配置格式不受支持，请检查 vdd_settings.xml。")

    global_rates = (rate for group in _children(root, "global") for rate in _children(group, "g_refresh_rate"))
    global_60hz = _has_refresh_rate(global_rates)
    available = set()
    for mode in _children(resolutions, "resolution"):
        try:
            width = int(_text(next(_children(mode, "width"))))
            height = int(_text(next(_children(mode, "height"))))
        except (StopIteration, ValueError):
            continue
        if global_60hz or _has_refresh_rate(_children(mode, "refresh_rate")):
            available.add((width, height))

    missing = [mode for mode in MODES if mode not in available]
    if not missing:
        return None

    closing = resolutions.lastChild
    if closing is None or closing.nodeType != Node.TEXT_NODE or not closing.data.isspace():
        closing = resolutions.appendChild(document.createTextNode("\n    "))
    for width, height in missing:
        mode = document.createElement("resolution")
        fields = [("width", width), ("height", height)]
        # VDD adds each global refresh rate to every listed resolution.
        if not global_60hz:
            fields.append(("refresh_rate", REFRESH_RATE))
        for name, value in fields:
            field = document.createElement(name)
            field.appendChild(document.createTextNode(str(value)))
            mode.appendChild(document.createTextNode("\n            "))
            mode.appendChild(field)
        mode.appendChild(document.createTextNode("\n        "))
        resolutions.insertBefore(document.createTextNode("\n        "), closing)
        resolutions.insertBefore(mode, closing)
    return document.toxml(encoding="UTF-8")


def import_resolutions(config: Path | None = None) -> Path | None:
    """Add missing modes and return the backup path, or None if both are present."""
    config = _config_path() if config is None else config
    original = config.read_bytes()
    updated = _updated_xml(original)
    if updated is None:
        return None

    # ReplaceFileW keeps the settings file's Windows ACL and saves the original.
    replace = c.WinDLL("kernel32", use_last_error=True).ReplaceFileW
    replace.argtypes = [w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, w.DWORD, c.c_void_p, c.c_void_p]
    replace.restype = w.BOOL
    backup = config.with_name(f"{config.name}.{uuid4().hex}.bak")
    with NamedTemporaryFile(dir=config.parent, prefix=f".{config.stem}-", suffix=".tmp", delete=False) as output:
        temporary = Path(output.name)
    try:
        temporary.write_bytes(updated)
        if config.read_bytes() != original:
            raise RuntimeError("VDD 配置刚被其他程序修改，请重新导入。")
        if not replace(str(config), str(temporary), str(backup), 0, None, None):
            error = c.WinError(c.get_last_error())
            if backup.is_file() and not config.exists():
                backup.rename(config)
            raise error
        return backup
    finally:
        temporary.unlink(missing_ok=True)


def _restart_driver() -> None:
    kernel = c.WinDLL("kernel32", use_last_error=True)
    system_dir = c.create_unicode_buffer(260)
    if not 0 < kernel.GetSystemDirectoryW(system_dir, len(system_dir)) < len(system_dir):
        raise c.WinError(c.get_last_error())
    powershell = Path(system_dir.value) / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    command = b64encode(RESTART_SCRIPT.encode("utf-16-le")).decode("ascii")
    execute = c.WinDLL("shell32", use_last_error=True).ShellExecuteExW
    execute.argtypes = [c.POINTER(_ShellExecuteInfo)]
    execute.restype = w.BOOL
    info = _ShellExecuteInfo(size=c.sizeof(_ShellExecuteInfo), mask=0x40 | 0x100, verb="runas",
                             file=str(powershell),
                             parameters=f"-NoProfile -NonInteractive -EncodedCommand {command}", show=0)
    if not execute(c.byref(info)):
        error = c.get_last_error()
        if error == 1223:
            raise RuntimeError("已取消管理员确认。再次点击导入即可应用已保存的配置。")
        raise c.WinError(error)
    kernel.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    kernel.WaitForSingleObject.restype = w.DWORD
    kernel.GetExitCodeProcess.argtypes = [w.HANDLE, c.POINTER(w.DWORD)]
    kernel.GetExitCodeProcess.restype = w.BOOL
    kernel.CloseHandle.argtypes = [w.HANDLE]
    try:
        if kernel.WaitForSingleObject(info.process, 120_000) != 0:
            raise RuntimeError("等待 VDD 驱动重载超时，请刷新显示器列表。")
        exit_code = w.DWORD()
        if not kernel.GetExitCodeProcess(info.process, c.byref(exit_code)):
            raise c.WinError(c.get_last_error())
    finally:
        kernel.CloseHandle(info.process)
    if exit_code.value == 3:
        raise RuntimeError("找不到可重载的 Virtual Display Driver。请检查驱动安装。")
    if exit_code.value:
        raise RuntimeError("Windows 未能重载 VDD 驱动。请重启 Windows 后再检查目标模式。")


def apply_resolutions() -> dict[str, set[tuple[int, int]]]:
    from .windows import vdd_modes

    import_resolutions()
    modes = vdd_modes()
    if modes and all(value.issuperset(MODES) for value in modes.values()):
        return modes

    _restart_driver()
    deadline = monotonic() + 10
    while monotonic() < deadline:
        modes = vdd_modes()
        if modes and all(value.issuperset(MODES) for value in modes.values()):
            return modes
        sleep(0.25)
    if not modes:
        raise RuntimeError("Windows 上没有启用的 VDD 扩展屏。请在「显示设置」中启用扩展。")
    raise RuntimeError("VDD 配置已写入，但 Windows 尚未提供横屏和竖屏的 60 Hz 模式。")
