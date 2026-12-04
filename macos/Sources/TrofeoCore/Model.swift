import CoreGraphics
import Foundation

/// TDOF public API v1 constants (trofeo-display docs/USB_PROTOCOL.md). Every value is checked against
/// trofeo-display host/trofeo/open_protocol.py; `trofeo-selftest` repeats the check when that file is around.
public enum TDOF {
    public static let vendorID = 0x0416
    public static let productID = 0x540F
    /// The stock firmware's USB ID: the display has to be flashed first.
    public static let stockProductID = 0x5408
    public static let endpointOut: UInt8 = 0x09
    public static let endpointIn: UInt8 = 0x81

    public static let ping: UInt16 = 0x0001
    public static let info: UInt16 = 0x0002
    public static let brightness: UInt16 = 0x0003
    public static let getConfig: UInt16 = 0x0005
    public static let setConfig: UInt16 = 0x0006
    public static let frameRaw: UInt16 = 0x0011
    public static let frameJPEG: UInt16 = 0x0012
    public static let reboot: UInt16 = 0x00F3

    public static let flagVsync: UInt16 = 0x0002
    public static let flagHold: UInt16 = 0x0004
    public static let flagPersist: UInt16 = 0x0001

    public static let capFrameJPEG: UInt32 = 1 << 0
    public static let capConfig: UInt32 = 1 << 8
    public static let capAPIv1: UInt32 = 1 << 9

    public static let keyRefreshMode: UInt32 = 1
    public static let keyIdleTimeout: UInt32 = 3
    public static let keyInPacket: UInt32 = 4
    /// Refresh rate (Hz) to `SET_CONFIG` key 1 value.
    public static let refreshModes: [Int: UInt32] = [48: 0, 55: 1, 60: 2]
    public static let mirrorRefreshHz = 48
    public static let inPacket: UInt32 = 64
    public static let maxIdleTimeoutMs = 3_600_000
    public static let maxJPEGBytes = 512 * 1024

    /// EP0 vendor request (bmRequestType 0xC0, wValue 1, wLength 64): the device re-attaches.
    public static let vendorReattach: UInt8 = 0x54
    public static let reattachWait: TimeInterval = 12

    public static let scanRows = 1920
    public static let scanWidths = [544, 592]
}

public struct DisplayInfo: Equatable, Sendable {
    public var firmware: String
    /// Native scanout rows (the long edge, 1920).
    public var width: Int
    /// Visible pixels per row (the short edge, 462).
    public var height: Int
    /// Pixels per row in the scanout buffer, including padding.
    public var stride: Int
    public var brightness: Int
    public var confirmed: Bool
    public var capabilities: UInt32 = 0
    public var highSpeed: Bool?
    /// Active refresh rate, and the rate the display uses after its next restart (firmware with settings only).
    public var refreshHz: Int?
    public var configuredRefreshHz: Int?
    public var idleTimeoutMs: Int?
    /// A trusted image confirms itself shortly after booting, so "unconfirmed" is only a moment's state.
    public var bootTrusted = false

    /// An image that would fall back to the stock firmware unless confirmed.
    public var needsConfirmation: Bool { !confirmed && !bootTrusted }

    public init(firmware: String, width: Int, height: Int, stride: Int, brightness: Int, confirmed: Bool,
                capabilities: UInt32 = 0) {
        self.firmware = firmware
        self.width = width
        self.height = height
        self.stride = stride
        self.brightness = brightness
        self.confirmed = confirmed
        self.capabilities = capabilities
    }

    public var frameBytes: Int { stride * width * 2 }
    public var supportsJPEG: Bool { capabilities & TDOF.capFrameJPEG != 0 }
    public var supportsAPIv1: Bool { capabilities & TDOF.capAPIv1 != 0 }
    public var configurable: Bool { capabilities & TDOF.capConfig != 0 && refreshHz != nil }
    public var refreshPending: Bool {
        guard let refreshHz, let configuredRefreshHz else { return false }
        return refreshHz != configuredRefreshHz
    }

    public func logicalSize(rotation: Int) -> (width: Int, height: Int) {
        rotation == 90 || rotation == 270 ? (height, width) : (width, height)
    }
}

public enum Fit: String, CaseIterable, Sendable {
    case contain, cover
}

public struct StreamSettings: Equatable, Sendable {
    public static let zoomRange: ClosedRange<Double> = 0.25...4.0

    /// 0° is landscape with the picture upright, matching the firmware standby screen.
    public static let defaultRotation = 0
    /// The protocol's native mapping shows the user-facing 0° upside down on the panel.
    public static let panelOffset = 180

    public var rotation = StreamSettings.defaultRotation
    public var fps = 60.0
    public var fit = Fit.contain
    public var zoom = 1.0
    public var unlimitedZoom = false

    public init() {}

    /// The angle handed to the encoder: the user-facing angle plus the panel's 180° offset.
    public var nativeRotation: Int { (rotation + Self.panelOffset) % 360 }

    public func validated() throws -> StreamSettings {
        guard [0, 90, 180, 270].contains(rotation) else { throw TrofeoError.invalid("方向只能是 0°、90°、180° 或 270°。") }
        guard fps.isFinite, fps > 0, fps <= 60 else { throw TrofeoError.invalid("帧率需在 1–60 之间。") }
        guard zoom.isFinite, zoom > 0 else { throw TrofeoError.invalid("缩放倍数必须是有限正数。") }
        guard unlimitedZoom || Self.zoomRange.contains(zoom) else {
            throw TrofeoError.invalid("缩放需在 0.25–4× 之间，或打开「不限缩放」。")
        }
        return self
    }
}

/// Where a captured source lands on the panel's logical canvas.
public struct Placement: Equatable, Sendable {
    /// Crop of the source, in source units (points), relative to the source origin.
    public var crop: CGRect
    /// Output pixels the crop is scaled to.
    public var width: Int
    public var height: Int
    /// Top-left of the output on the logical canvas.
    public var x: Int
    public var y: Int

    public init(crop: CGRect, width: Int, height: Int, x: Int, y: Int) {
        self.crop = crop
        self.width = width
        self.height = height
        self.x = x
        self.y = y
    }
}

/// Fit the source to the canvas, then zoom about the center. Mirrors trofeo_stream.video.compose.
public func placement(source: CGSize, canvas: (width: Int, height: Int), zoom: Double, fit: Fit) -> Placement {
    let ratios = (Double(canvas.width) / source.width, Double(canvas.height) / source.height)
    let scale = fit == .contain ? min(ratios.0, ratios.1) : max(ratios.0, ratios.1)

    func axis(_ src: Double, _ dst: Int) -> (drawn: Int, start: Double, span: Double) {
        let drawn = min(dst, max(1, Int(min(Double(dst), src * scale * zoom).rounded())))
        let span = min(src, max(1, Double(drawn) / scale / zoom))
        return (drawn, (src - span) / 2, span)
    }

    let h = axis(source.width, canvas.width)
    let v = axis(source.height, canvas.height)
    return Placement(crop: CGRect(x: h.start, y: v.start, width: h.span, height: v.span),
                     width: h.drawn, height: v.drawn,
                     x: (canvas.width - h.drawn) / 2, y: (canvas.height - v.drawn) / 2)
}

public let flashGuideURL = URL(string: "https://github.com/yeiloo/trofeo-display/blob/main/docs/FLASHING.md")!

public enum TrofeoError: LocalizedError, Equatable {
    case notFound(Int)
    case stockFirmware
    case busy
    case usb(String)
    case device(String)
    case capture(String)
    case permission
    case virtualDisplay(String)
    case invalid(String)

    public var errorDescription: String? {
        switch self {
        case .notFound(0):
            return "未找到副屏。请用 USB 连接一块运行开放固件（0416:540F）的 Trofeo Vision。"
        case .notFound(let count):
            return "找到 \(count) 块副屏。请只连接一块。"
        case .stockFirmware:
            return "副屏还在运行原厂固件（0416:5408），需要先刷入 Trofeo 开放固件。"
        case .busy:
            return "副屏正被其他程序占用（例如 HomeBoardnext、刷机工具或命令行推流）。关闭占用程序后重试。"
        case .usb(let message):
            return "USB 传输失败：\(message)"
        case .device(let message):
            return message
        case .capture(let message):
            return "屏幕捕获失败：\(message)"
        case .permission:
            return "尚未获得录屏权限。请在 系统设置 › 隐私与安全性 › 录屏与系统录音 中允许 Trofeo Stream，然后重新打开本程序。"
        case .virtualDisplay(let message):
            return "无法创建虚拟显示器：\(message)"
        case .invalid(let message):
            return message
        }
    }
}
