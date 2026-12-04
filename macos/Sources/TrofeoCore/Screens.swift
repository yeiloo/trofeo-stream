import AppKit
import CoreGraphics

public struct ScreenInfo: Identifiable, Hashable, Sendable {
    public let id: CGDirectDisplayID
    public let name: String
    /// Global desktop points, origin top-left of the main display.
    public let bounds: CGRect
    public let isMain: Bool

    public var summary: String {
        "\(name) · \(Int(bounds.width))×\(Int(bounds.height))" + (isMain ? " · 主屏" : "")
    }
}

@MainActor
public enum Screens {
    public static func list() -> [ScreenInfo] {
        var ids = [CGDirectDisplayID](repeating: 0, count: 32)
        var count: UInt32 = 0
        guard CGGetActiveDisplayList(32, &ids, &count) == .success else { return [] }
        let names = Dictionary(uniqueKeysWithValues: NSScreen.screens.compactMap { screen in
            (screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)
                .map { (CGDirectDisplayID($0.uint32Value), screen.localizedName) }
        })
        return ids.prefix(Int(count)).map { id in
            ScreenInfo(id: id, name: names[id] ?? "显示器 \(id)", bounds: CGDisplayBounds(id), isMain: CGDisplayIsMain(id) != 0)
        }
    }

    /// Convert an AppKit screen rectangle (origin bottom-left of the main display) to CoreGraphics coordinates.
    public static func toGlobal(_ rect: NSRect) -> CGRect {
        let mainHeight = NSScreen.screens.first?.frame.height ?? 0
        return CGRect(x: rect.minX, y: mainHeight - rect.maxY, width: rect.width, height: rect.height)
    }

    public static func displayID(of screen: NSScreen) -> CGDirectDisplayID? {
        (screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber).map { $0.uint32Value }
    }
}
