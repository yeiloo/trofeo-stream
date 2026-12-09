<h1 align="center">Trofeo Stream</h1>

<p align="center">把电脑桌面推到 Thermalright Trofeo Vision 长条副屏 · macOS 与 Windows</p>

<p align="center">
  <a href="README.md">English</a> · <b>简体中文</b>
</p>

<p align="center">
  <a href="https://github.com/yeiloo/trofeo-stream/releases"><img src="https://img.shields.io/github/v/release/yeiloo/trofeo-stream?label=release&color=47E5BB" alt="Release"></a>
  <img src="https://img.shields.io/badge/macOS-14%2B-9BDFE2" alt="macOS 14+">
  <img src="https://img.shields.io/badge/Windows-10%20%2F%2011-9BDFE2" alt="Windows 10 / 11">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-31435E" alt="License"></a>
</p>

<p align="center">
  <img src="docs/images/hero.png" alt="开放固件为应用提供的能力：硬件 JPEG 48 FPS、48/55/60 Hz、PWM 背光、USB 热插拔" width="100%">
</p>

只需一根 USB 线，就能把电脑的扩展桌面或屏幕上任意框选的区域，实时推到 Thermalright Trofeo Vision 9.16″ 长条副屏上。画面在电脑端压缩为 JPEG，交由副屏芯片硬件解码，整屏约 48 FPS。

> [!IMPORTANT]
> 使用前请先为副屏刷入 [Trofeo Display 开放固件](https://github.com/yeiloo/trofeo-display) 1.0 或更高版本（推荐 1.2）。Trofeo Stream 只支持开放固件。TRCC 和其他第三方监控软件用的是原厂固件（USB ID `0416:5408`）和原厂协议，Trofeo Stream 不支持；应用检测到原厂固件时会给出提示和刷机指南链接。两者的区别见[固件和上位机](https://github.com/yeiloo/trofeo-display/blob/main/README.zh-CN.md#固件和上位机的区别)。

## 两种用法

| 🖥 扩展显示器 | ✂️ 区域推流 |
|---|---|
| 创建一块 1920 × 462 的扩展显示器，把窗口拖过去就会显示在副屏上。支持 0° / 90° / 180° / 270° 四种安装方向。 | 直接在屏幕上框选任意矩形（按住 Shift 锁定副屏比例），缩放后推到副屏。推流过程中可随时调整区域、缩放和帧率。 |

<p align="center">
  <img src="docs/images/app-macos.png" alt="Trofeo Stream macOS 应用：区域推流中，实时预览 GitHub 贡献图" width="85%">
</p>

- **实时预览与状态**：查看画面预览和帧率统计；关闭主窗口后，应用会在菜单栏 / 系统托盘继续推流。
- **副屏设置**：直接调整背光、刷新率（48 / 55 / 60 Hz）和待机超时，设置保存在副屏中。背光和待机立即生效，刷新率在应用里一键重启副屏后生效。
- **断线自动恢复**：推流时拔掉副屏，重新插回后会自动续推。
- **静止省资源**：macOS 版只在画面变化时发帧（上方截图里 FPS 较低正是这个原因），桌面静止时副屏会保持最后一帧，不会退回状态页。

## 下载与安装

| 平台 | 状态 | 获取 |
|---|---|---|
| macOS 14+（Apple Silicon / Intel） | ✅ 1.0.1 | 前往 [Releases](https://github.com/yeiloo/trofeo-stream/releases) 下载 `TrofeoStream-1.0.1-macos.dmg`（约 3 MB） |
| Windows 10 / 11（x64） | ✅ 1.0.1 | 前往 [Releases](https://github.com/yeiloo/trofeo-stream/releases) 下载 `TrofeoStream-1.0.1-windows-x64-portable.zip`；也可参考 [Windows 构建与测试](docs/WINDOWS.md) 自行构建 |
| Linux X11 / Sway | 🛠 源码 | `python tools/build_app.py`，或 `pip install ".[gui]"` 后运行 `trofeo-stream-gui` |

**macOS 首次打开**：由于应用未做 Apple 开发者签名，首次双击会被系统拦截。请打开「系统设置 → 隐私与安全性」，拉到页面下方点击「仍要打开」。首次推流时，请允许「录屏与系统录音」权限。

**Windows 首次运行**：解压到任意位置，运行 `Trofeo Stream` 文件夹里的 `TrofeoStream.exe`，不需要安装。应用没有代码签名，Windows 可能弹出「Windows 已保护你的电脑」，点「更多信息 → 仍要运行」即可。插上副屏后系统会自动加载 WinUSB 驱动，不需要 Zadig。扩展显示器模式需要先安装 [Virtual Display Driver](https://github.com/VirtualDrivers/Virtual-Display-Driver#installation)，区域推流不需要。

**帧率建议**：整屏推流建议将副屏刷新率设为 **48 Hz**，实测约 48 FPS。60 Hz 档下单帧大图解码耗时 20.6 ms，超过了单个刷新周期，实际帧率反而只有约 30 FPS；60 Hz 更适合小面积、变化少的画面。

## 命令行版本

除了桌面应用，还提供跨平台命令行工具 `trofeo-stream`，适合脚本、Linux 和远程使用。

需要 Python 3.10 或更高版本。USB 协议由 Trofeo Display 的主机库 `trofeo-display` 提供，该包未发布到 PyPI，请先从 [Trofeo Display Releases](https://github.com/yeiloo/trofeo-display/releases) 下载并安装它的 wheel，再从本仓库安装命令行，其余依赖会自动下载：

```sh
python -m pip install trofeo_display-1.2.0-py3-none-any.whl
python -m pip install "git+https://github.com/yeiloo/trofeo-stream"
trofeo-stream info
trofeo-stream displays
trofeo-stream settings --refresh 48 --restart   # 查看或修改刷新率、待机超时、背光
```

| 系统 | 区域推流 | 虚拟屏推流 |
| --- | --- | --- |
| Windows 10 / 11 | GDI 抓屏，框选窗口需要 Tk | 安装 [Virtual Display Driver](https://github.com/VirtualDrivers/Virtual-Display-Driver)，启用一块扩展显示器 |
| macOS 14 或更高版本 | ScreenCaptureKit，框选窗口需要 Tk | 上位机通过 CoreGraphics 创建虚拟显示器 |
| Linux X11 | MSS 抓屏，框选窗口需要 Tk | 使用显卡驱动或 XRandR 已提供的扩展虚拟输出 |
| Linux Sway | `grim` 截屏，`slurp` 框选 | 支持 `create_output` 的 Sway 会话可自动添加输出 |

Windows 的 Python 安装程序可选装 Tcl/Tk，USB 通信直接使用开放固件声明的 WinUSB 接口。macOS 需先安装 `libusb`，再运行 `trofeo-stream mac-permission` 申请屏幕录制权限，在系统设置中授权后重开终端。从源码安装时，原生抓屏辅助程序会通过 Xcode Command Line Tools 自动编译。

```sh
# macOS，按 Python 版本安装对应的 Tk 包
brew install libusb
# Debian / Ubuntu，图形框选和缩放控件需要 python3-tk
sudo apt install libusb-1.0-0 python3-tk
# Sway，使用系统包管理器安装 grim 与 slurp
sudo apt install grim slurp
```

在 Linux 下，如果系统能识别到设备但提示无权访问，请将以下规则写入 `/etc/udev/rules.d/70-trofeo-stream.rules`，运行 `sudo udevadm control --reload-rules` 后重新插拔 USB：

```udev
SUBSYSTEM=="usb", ATTR{idVendor}=="0416", ATTR{idProduct}=="540f", TAG+="uaccess"
```

### 区域推流

```sh
trofeo-stream region --live-zoom
trofeo-stream region --zoom 1.5
trofeo-stream region --rect 140 80 960 230 --rotate 180
trofeo-stream region --rect 140 80 960 230 --zoom 6 --unlimited-zoom
```

先运行 `displays` 查看各显示器标识和桌面坐标。默认会打开主屏截图预览，在里面拖出矩形后按 Enter 即可开始推流；Sway 下则默认调用 `slurp` 直接在桌面框选。其他系统可用 `--display` 切换目标显示器，或用 `--rect X Y W H` 直接指定桌面坐标（支持负坐标，也可跨相邻显示器框选）。

默认会将所选区域等比缩放到副屏并居中显示，空白处补黑；加上 `--fit cover` 则会铺满副屏并裁切超出部分。以适配后的画面为基准，`--zoom 0.5` 表示缩至一半，`--zoom 2` 表示从中心放大两倍。默认缩放范围为 0.25～4 倍，加上 `--unlimited-zoom` 可接受任意有限正数。开启 `--live-zoom` 可在推流时实时调节，建议把控件放在框选区域之外。

### 虚拟屏推流

```sh
trofeo-stream virtual
trofeo-stream virtual --rotate 90
trofeo-stream virtual --display HEADLESS-1
```

横屏分辨率为 1920 × 462，竖屏为 462 × 1920，可用 `--rotate 0`、`90`、`180` 或 `270` 匹配副屏的安装方向。启动后在系统显示设置中确认扩展桌面，再将窗口拖到新屏幕即可。按 Ctrl+C 停止推流：macOS 会移除上位机创建的虚拟屏，Sway 会停用上位机添加的输出。如需连接已有的显示输出，可通过 `--display` 指定。

- **Windows**：在 Virtual Display Driver 中启用一块虚拟屏，并在 Windows 显示设置中选择“扩展这些显示器”。在驱动的分辨率列表中添加 1920 × 462、60 Hz 并应用。若有多块虚拟屏，先运行 `displays` 查看标识，例如 `trofeo-stream virtual --display '\\.\DISPLAY2'`。上位机会临时切换所识别的 Virtual Display Driver 显示模式，退出时尝试恢复原设置。[驱动安装及配置](https://github.com/VirtualDrivers/Virtual-Display-Driver#installation)
- **macOS**：调用系统非公开的虚拟显示 API。如果系统拒绝创建，可用 `displays` 查找已启用的虚拟屏，再用 `--display` 指定。画面捕获基于 ScreenCaptureKit。[ScreenCaptureKit 文档](https://developer.apple.com/documentation/screencapturekit)
- **Linux**：在 Sway 中直接运行即可自动尝试创建输出；X11 需先在当前桌面会话中启用独立的虚拟输出，再用 `--display` 指定。GNOME 和 KDE 的 Wayland 会话目前暂无对应后端。[Sway 输出配置](https://github.com/swaywm/sway/blob/master/sway/sway-output.5.scd)

两种模式默认上限为 30 FPS，实际帧率取决于 USB 传输与抓屏速度。可用 `--fps` 调整上限（最高 60），用 `--frames` 限制发送帧数。如果刷机工具或其他推流程序正在占用 USB 设备，请先将其关闭。

## 从源码构建

```sh
python -m pip install -e ../trofeo-display/host   # 主机库，开发时用相邻的 trofeo-display 仓库
python -m pip install -e ".[gui,build]"
python -m unittest discover -s tests -v
python tools/package.py          # 命令行 wheel 与多平台压缩包（macOS 上构建）
python tools/build_app.py        # 当前平台的 PySide6 桌面应用
cd macos && ./build.sh           # macOS 原生应用、.dmg 与 .zip
macos/.build/release/trofeo-selftest --usb      # 编码器自检、协议常量核对、实机 JPEG 帧率
macos/.build/release/trofeo-selftest --engine   # 实机：静止保持、断线重连、停止后回状态页
python tools/hw_check.py readback|fps|hold|reconnect   # Python 端实机检查，见脚本说明
```

同一时间只能有一个进程占用副屏；运行实机检查前，请先关闭推流应用和刷机工具。

构建出的发布包位于 `dist/`；打包正式压缩包需要在 macOS 上编译双架构辅助程序，三个平台共用同一个 wheel。可运行 `trofeo-stream region --rect 0 0 960 230 --frames 30` 验证画面方向和连续发帧。

## 许可

本项目采用 [Apache License 2.0](LICENSE) 许可开源。USB 帧格式沿用 [Trofeo Display 的 TDOF 协议](https://github.com/yeiloo/trofeo-display/blob/main/docs/USB_PROTOCOL.md)。本项目与 Thermalright（利民）无官方关联。
