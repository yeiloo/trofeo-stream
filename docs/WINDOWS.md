# Windows 构建与测试

适用于 Windows 10 / 11 x64。从源码到安装包大约 10 分钟。

## 1. 准备

| 工具 | 用途 | 安装 |
| --- | --- | --- |
| Python 3.10+（勾选 Tcl/Tk 与 “Add to PATH”） | 运行与打包 | `winget install Python.Python.3.12` |
| Visual Studio 2022 Build Tools（“使用 C++ 的桌面开发”） | 编译 DXGI 抓屏辅助程序 | `winget install Microsoft.VisualStudio.2022.BuildTools` |
| Inno Setup 6（可选） | 生成安装程序 | `winget install JRSoftware.InnoSetup` |
| Virtual Display Driver（扩展显示器模式需要） | 虚拟一块扩展屏 | [VDD 安装说明](https://github.com/VirtualDrivers/Virtual-Display-Driver#installation) |

没有 C++ 编译器也能用：应用会回退到 GDI 抓屏，界面左侧「抓屏」一栏会显示当前后端。MinGW 的 `g++` 也可以编译。

## 2. 从源码运行

在 **x64 Native Tools Command Prompt for VS 2022** 中执行（这样 `cl` 在 PATH 上）：

```bat
cd trofeo-stream
py -3 -m venv .venv
.venv\Scripts\activate
rem 主机库：固件发布包里的 wheel，或相邻 trofeo-display 仓库的 host 目录
python -m pip install trofeo_display-1.2.0-py3-none-any.whl
python -m pip install -e ".[gui,build]"
cl /nologo /O2 /EHsc /std:c++17 trofeo_stream\native\windows.cpp /link d3d11.lib dxgi.lib /OUT:trofeo_stream\native\trofeo-win.exe
python -m unittest discover -s tests -v
trofeo-stream info
trofeo-stream-gui
```

`trofeo-stream info` 应输出 `TDOF-DISP-… · 1920x462 …`。开放固件自带 WinUSB 描述符，插上即可识别，无需 Zadig。

Windows 默认以 **0° 横屏正向**推流，画面与固件待机页同向。首次升级时，旧版保存的 0° 和 180° 迁移为 0°，旧 90° 和 270° 互换以保留实际竖屏方向。可在「画面 → 方向」重新选择角度。命令行 `--rotate` 使用相同角度约定。

## 3. 打包

```bat
python tools\build_app.py
```

依次完成：编译 `trofeo-win.exe` → 生成图标 → PyInstaller 冻结 → 打包。产物在 `dist\`：

- `dist\Trofeo Stream\TrofeoStream.exe`：免安装目录
- `dist\TrofeoStream-<版本>-windows-x64-setup.exe`：装了 Inno Setup 时生成
- 否则生成 `dist\TrofeoStream-<版本>-windows-x64-portable.zip`

## 4. 测试清单

1. **设备**：左侧「副屏」显示已连接、固件与 1920 × 462；拖动亮度，副屏背光随之变化。
2. **抓屏后端**：左侧「抓屏」显示 “DXGI 桌面复制”。没编译辅助程序时显示 GDI。
3. **区域推流**：切到「区域推流」→「框选区域…」→ 在冻结画面上拖框（按住 Shift 锁定副屏比例）→ 开始推流。推流中改缩放、适配、方向、帧率，应即时生效；重新框选会无缝切换区域。打开「不限缩放」后可输入任意倍数。
4. **高 DPI**：在 125% / 150% 缩放的显示器上框选，副屏内容应与框选位置一致。
5. **扩展显示器**：安装 VDD 后，点左侧「导入并应用副屏分辨率」添加 `1920×462` 和 `462×1920` 两个 60 Hz 模式。原配置备份在 `vdd_settings.xml` 同目录下。如果 Windows 尚未加载这两个模式，应用会请求管理员确认并重载 VDD。驱动就绪后，在「目标」选择一块扩展虚拟屏。下拉框显示当前桌面尺寸，下方显示推流目标和加载状态。开始推流时切换到目标分辨率，停止后恢复。
6. **方向与竖屏**：以默认 0° 推流，确认文字与待机页同向。选择 90° 或 270° 时，顶部的「扩展显示器」和「区域推流」保持不动，左侧显示竖屏预览，「画面」和当前模式的设置移到右侧，虚拟屏在开始推流时切换到 462 × 1920。切回 0° 或 180° 后恢复横屏布局。
7. **托盘**：推流时关闭窗口，程序留在托盘继续推流；托盘菜单可停止或退出。
8. **占用提示**：另开一个 `trofeo-stream region --rect 0 0 960 230` 占住 USB，再在应用里开始推流，应提示副屏被占用。

回报问题时附上：Windows 版本、显示器缩放比例、界面横幅中的错误原文。DXGI 失败会自动回退 GDI，回退原因打印在 `python -m trofeo_stream.gui` 的控制台输出中。
