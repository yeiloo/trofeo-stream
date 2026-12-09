<h1 align="center">Trofeo Stream</h1>

<p align="center">Your desktop on the Thermalright Trofeo Vision bar display · macOS and Windows</p>

<p align="center">
  <b>English</b> · <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <a href="https://github.com/yeiloo/trofeo-stream/releases"><img src="https://img.shields.io/github/v/release/yeiloo/trofeo-stream?label=release&color=47E5BB" alt="Release"></a>
  <img src="https://img.shields.io/badge/macOS-14%2B-9BDFE2" alt="macOS 14+">
  <img src="https://img.shields.io/badge/Windows-10%20%2F%2011-9BDFE2" alt="Windows 10 / 11">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-31435E" alt="License"></a>
</p>

<p align="center">
  <img src="docs/images/hero.png" alt="What the open firmware gives the app: hardware JPEG at 48 FPS, 48/55/60 Hz, PWM backlight, USB hot plug" width="100%">
</p>

Stream an extended desktop or any region you select on screen live to the Thermalright Trofeo Vision 9.16″ bar display over a single USB cable. Your computer compresses each frame to JPEG and the display's own chip decodes it in hardware, at about 48 FPS full-screen.

> [!IMPORTANT]
> The display requires [Trofeo Display open firmware](https://github.com/yeiloo/trofeo-display) 1.0 or later (1.2 recommended). Trofeo Stream works only with the open firmware, not with the stock firmware (USB ID `0416:5408`) that TRCC and other stock-protocol apps use; if it detects stock firmware, the app notifies you and links to the flashing guide. See [Firmware vs. host software](https://github.com/yeiloo/trofeo-display#firmware-vs-host-software) for the difference.

## Two ways to use it

| 🖥 Extended display | ✂️ Region streaming |
|---|---|
| Creates a 1920 × 462 extended display—drag any window onto it to show it on the bar. Supports 0° / 90° / 180° / 270° mounting orientations. | Select any rectangle right on your screen (hold Shift to lock the bar's aspect ratio) and stream it scaled to fit. Adjust the region, zoom, or frame rate while streaming. |

<p align="center">
  <img src="docs/images/app-macos.png" alt="Trofeo Stream for macOS: region streaming with a live preview" width="85%">
</p>

- **Live preview and stats**: inspect a live preview and frame-rate statistics; closing the window keeps streaming running from the menu bar or system tray.
- **Display settings**: adjust backlight, refresh rate (48 / 55 / 60 Hz), and standby timeout right from the app. Settings are saved on the display; backlight and standby apply at once, and a new refresh rate applies after a one-click restart of the display.
- **Automatic reconnect**: unplug the display mid-stream and streaming resumes automatically when you plug it back in.
- **Idle efficiency**: the macOS app only sends frames when the screen changes (which is why the screenshot above shows a low FPS); while the desktop is still, the display holds the last frame instead of reverting to its status page.

## Download and install

| Platform | Status | Get it |
|---|---|---|
| macOS 14+ (Apple Silicon / Intel) | ✅ 1.0.1 | Download `TrofeoStream-1.0.1-macos.dmg` (about 3 MB) from [Releases](https://github.com/yeiloo/trofeo-stream/releases) |
| Windows 10 / 11 (x64) | ✅ 1.0.1 | Download `TrofeoStream-1.0.1-windows-x64-portable.zip` from [Releases](https://github.com/yeiloo/trofeo-stream/releases), or build it yourself via [Windows build and test](docs/WINDOWS.md) |
| Linux X11 / Sway | 🛠 source | `python tools/build_app.py`, or `pip install ".[gui]"` and run `trofeo-stream-gui` |

**First launch on macOS**: because the app is not signed with an Apple Developer ID, macOS blocks it when you first double-click it. Open **System Settings → Privacy & Security**, scroll down, and click **Open Anyway**. On your first stream, allow the **Screen & System Audio Recording** permission.

**First launch on Windows**: unzip it anywhere and run `TrofeoStream.exe` inside the `Trofeo Stream` folder; no installation is needed. The app is not code-signed, so Windows may show "Windows protected your PC". Click **More info → Run anyway**. Windows loads the WinUSB driver automatically when you plug in the display, so Zadig is not needed. Extended display mode requires [Virtual Display Driver](https://github.com/VirtualDrivers/Virtual-Display-Driver#installation); region streaming does not.

**Frame rate tip**: for full-screen streaming, set the display to **48 Hz** for about 48 FPS. At 60 Hz, a large frame takes 20.6 ms to decode—longer than one refresh cycle—which drops actual output to about 30 FPS; 60 Hz works better for small, mostly static content.

## Command line

Alongside the desktop app, there is a cross-platform CLI, `trofeo-stream`, suited to scripting, Linux, and remote setups.

Requires Python 3.10 or later. The USB protocol comes from the Trofeo Display host library `trofeo-display`, which is not on PyPI—install its wheel from [Trofeo Display Releases](https://github.com/yeiloo/trofeo-display/releases) first, then install the CLI from this repository. All other dependencies install automatically:

```sh
python -m pip install trofeo_display-1.2.0-py3-none-any.whl
python -m pip install "git+https://github.com/yeiloo/trofeo-stream"
trofeo-stream info
trofeo-stream displays
trofeo-stream settings --refresh 48 --restart   # show or change refresh rate, standby timeout, backlight
```

| System | Region streaming | Virtual display |
| --- | --- | --- |
| Windows 10 / 11 | GDI capture; the selection window needs Tk | Install [Virtual Display Driver](https://github.com/VirtualDrivers/Virtual-Display-Driver) and enable an extended display |
| macOS 14 or later | ScreenCaptureKit; the selection window needs Tk | Created through CoreGraphics |
| Linux X11 | MSS capture; the selection window needs Tk | Use an extended virtual output provided by the GPU driver or XRandR |
| Linux Sway | `grim` to capture, `slurp` to select | Added automatically on Sway sessions that support `create_output` |

On Windows, Tcl/Tk is an optional component in the Python installer, and USB communication uses the WinUSB interface declared by the open firmware. On macOS, install `libusb`, run `trofeo-stream mac-permission` to request screen recording permission, and reopen your terminal after granting it in System Settings. When installing from source, the native capture helpers compile automatically with the Xcode Command Line Tools.

```sh
# macOS; install the Tk package matching your Python version
brew install libusb
# Debian / Ubuntu; the selection and zoom controls need python3-tk
sudo apt install libusb-1.0-0 python3-tk
# Sway; install grim and slurp with the system package manager
sudo apt install grim slurp
```

On Linux, if the device is detected but access is denied, add the following rule to `/etc/udev/rules.d/70-trofeo-stream.rules`, run `sudo udevadm control --reload-rules`, and reconnect the USB cable:

```udev
SUBSYSTEM=="usb", ATTR{idVendor}=="0416", ATTR{idProduct}=="540f", TAG+="uaccess"
```

### Region streaming

```sh
trofeo-stream region --live-zoom
trofeo-stream region --zoom 1.5
trofeo-stream region --rect 140 80 960 230 --rotate 180
trofeo-stream region --rect 140 80 960 230 --zoom 6 --unlimited-zoom
```

Run `displays` to list display names and desktop coordinates. By default, a screenshot of your main display opens—drag a rectangle on it and press Enter to start streaming. On Sway, `slurp` selects directly on the desktop. On other systems, use `--display` to pick another monitor or `--rect X Y W H` to specify desktop coordinates (negative values are supported, and regions can span adjacent monitors).

By default, the selected region scales proportionally to fit centered on the display with black bars; `--fit cover` fills the display and crops any overflow. Relative to the fitted frame, `--zoom 0.5` scales to half size and `--zoom 2` zooms in 2× from the center. The default zoom range is 0.25–4×, and `--unlimited-zoom` accepts any finite positive number. Pass `--live-zoom` for a live zoom control while streaming—keep it outside the selected region.

### Virtual display

```sh
trofeo-stream virtual
trofeo-stream virtual --rotate 90
trofeo-stream virtual --display HEADLESS-1
```

Landscape mode runs at 1920 × 462 and portrait at 462 × 1920; use `--rotate 0`, `90`, `180`, or `270` to match how your display is mounted. After starting, confirm the extended desktop in your system display settings and drag windows onto the new display. Press Ctrl+C to stop: macOS removes the virtual display created by the tool, and Sway disables the output it added. Use `--display` to attach to an existing output.

- **Windows**: enable a virtual display in Virtual Display Driver and choose "Extend these displays" in Windows display settings. Add 1920 × 462 at 60 Hz to the driver's resolution list and apply it. If you have multiple virtual displays, run `displays` to find the identifier—for example, `trofeo-stream virtual --display '\\.\DISPLAY2'`. The tool temporarily switches the detected Virtual Display Driver mode and attempts to restore it on exit. [Driver setup](https://github.com/VirtualDrivers/Virtual-Display-Driver#installation)
- **macOS**: uses macOS's private virtual display API. If the system declines to create one, list active virtual displays with `displays` and pass one via `--display`. Screen capture uses ScreenCaptureKit. [ScreenCaptureKit documentation](https://developer.apple.com/documentation/screencapturekit)
- **Linux**: on Sway, run the command directly to attempt creating an output. On X11, enable a separate virtual output in the same desktop session first, then pass it with `--display`. GNOME and KDE Wayland sessions do not have a backend yet. [Sway output configuration](https://github.com/swaywm/sway/blob/master/sway/sway-output.5.scd)

Both modes default to a 30 FPS cap, with actual frame rate determined by USB throughput and screen capture speed. Raise the cap with `--fps` (up to 60) or limit total frames with `--frames`. If a flashing tool or another streaming app is using the USB device, close it before starting.

## Building from source

```sh
python -m pip install -e ../trofeo-display/host   # host library, from a trofeo-display checkout next to this one
python -m pip install -e ".[gui,build]"
python -m unittest discover -s tests -v
python tools/package.py          # command-line wheel and multi-platform archives (build on macOS)
python tools/build_app.py        # PySide6 desktop app for the current platform
cd macos && ./build.sh           # native macOS app, .dmg and .zip
macos/.build/release/trofeo-selftest --usb      # encoder self-test, protocol constants, on-device JPEG frame rate
macos/.build/release/trofeo-selftest --engine   # on device: hold when idle, reconnect, back to status page after stop
python tools/hw_check.py readback|fps|hold|reconnect   # Python on-device checks, see the script
```

Only one process can access the display at a time; close the streaming app and any flashing tools before running on-device checks.

Release packages are written to `dist/`; building the release archives requires compiling the dual-architecture helper on macOS, while all three platforms share a single wheel. Verify orientation and continuous streaming with `trofeo-stream region --rect 0 0 960 230 --frames 30`.

## License

Licensed under the [Apache License 2.0](LICENSE). The USB frame format follows the [Trofeo Display TDOF protocol](https://github.com/yeiloo/trofeo-display/blob/main/docs/USB_PROTOCOL.md). This project is not affiliated with Thermalright.
