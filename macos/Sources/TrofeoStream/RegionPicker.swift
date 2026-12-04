import AppKit
import SwiftUI
import TrofeoCore

/// A sheet of clear glass laid over the desktop: what it covers is what gets streamed.
///
/// The main window shrinks into the preview's place and becomes the glass. With a previous region the glass
/// then glides there; otherwise it stays where the preview was. Drag the glass to move it, a corner to scale
/// it (keeping the ratio), an edge to change one side. Arrow keys nudge by 1 pt (⇧: 10 pt). Return or a
/// double-click confirms, Esc cancels; the window then grows back out of the glass.
///
/// The frosted action bar sits under the glass, right-aligned like the main window's action bar, and moves
/// above it, or inside it, when the glass reaches the bottom of the screen.
@MainActor
final class RegionPicker {
    static let shared = RegionPicker()

    fileprivate let state = SelectionState()
    private var frameWindow: SelectionWindow?
    private var barWindow: NSPanel?
    private weak var mainWindow: NSWindow?
    private var completion: ((CGRect?) -> Void)?
    /// The panel's width / height for the current orientation.
    private(set) var aspect: CGFloat = 1920.0 / 462.0
    private(set) var selection = NSRect.zero

    /// The glass window reaches this far beyond the selection, for the handles and the grab area.
    static let margin: CGFloat = 24
    static let radius: CGFloat = 14
    static let minimumSize = NSSize(width: 64, height: 32)

    var isActive: Bool { frameWindow != nil }

    /// - Parameters:
    ///   - window: the main window, which folds into the glass and unfolds from it afterwards.
    ///   - start: where the glass first appears, in AppKit screen coordinates (the preview's place on screen).
    ///   - initial: where it then settles, in AppKit screen coordinates (the previous region), or nil.
    func begin(aspect: CGFloat, window: NSWindow?, start: NSRect?, initial: NSRect?,
               completion: @escaping (CGRect?) -> Void) {
        guard !isActive else { return }
        self.aspect = aspect
        self.completion = completion
        mainWindow = window?.isVisible == true ? window : nil
        let screen = window?.screen ?? NSScreen.main ?? NSScreen.screens[0]
        let fallback: NSRect = {
            let width = min(screen.frame.width * 0.6, 1200)
            let size = NSSize(width: width, height: width / aspect)
            return NSRect(x: screen.frame.midX - size.width / 2, y: screen.frame.midY - size.height / 2,
                          width: size.width, height: size.height)
        }()
        // The preview may not have the panel's exact ratio: use the largest rectangle of that ratio inside it.
        let first: NSRect = {
            guard let start else { return clamped(fallback, keepSize: false) }
            let width = min(start.width, start.height * aspect)
            return clamped(NSRect(x: start.midX - width / 2, y: start.midY - width / aspect / 2,
                                  width: width, height: width / aspect), keepSize: false)
        }()
        let target = initial.map { clamped($0, keepSize: false) }

        let glass = SelectionWindow(picker: self)
        frameWindow = glass
        let bar = NSPanel(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered,
                          defer: false)
        bar.level = glass.level
        bar.isOpaque = false
        bar.backgroundColor = .clear
        bar.hasShadow = true
        bar.isReleasedWhenClosed = false
        bar.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        bar.contentView = NSHostingView(rootView: SelectionBar(state: state, picker: self))
        barWindow = bar
        apply(first)
        glass.alphaValue = 0
        bar.alphaValue = 0
        glass.orderFrontRegardless()
        bar.orderFrontRegardless()
        NSApp.activate(ignoringOtherApps: true)
        glass.makeKey()

        // 1. The window shrinks into the preview's rectangle while the glass fades in there.
        let fold = mainWindow.flatMap { Morph(window: $0) }
        mainWindow?.orderOut(nil)
        let ease = CAMediaTimingFunction(controlPoints: 0.3, 0, 0.2, 1)
        NSAnimationContext.runAnimationGroup { context in
            context.duration = fold == nil ? 0.2 : 0.38
            context.timingFunction = ease
            fold?.animate(to: first, fadingOut: true, duration: context.duration, timing: ease)
            glass.animator().alphaValue = 1
        } completionHandler: { [weak self] in
            MainActor.assumeIsolated {
                fold?.close()
                guard let self, self.frameWindow === glass else { return }
                // 2. A quick glide to the previous region, if there is one.
                guard let target, target != first else {
                    self.showBar()
                    return
                }
                self.placeBar(for: target)
                NSAnimationContext.runAnimationGroup { context in
                    context.duration = 0.24
                    context.timingFunction = CAMediaTimingFunction(name: .easeOut)
                    glass.animator().setFrame(target.insetBy(dx: -Self.margin, dy: -Self.margin), display: true)
                } completionHandler: {
                    MainActor.assumeIsolated {
                        guard self.frameWindow === glass else { return }
                        self.apply(target)
                        self.showBar()
                    }
                }
            }
        }
    }

    private func showBar() {
        guard let bar = barWindow else { return }
        NSAnimationContext.runAnimationGroup { $0.duration = 0.18; bar.animator().alphaValue = 1 }
    }

    // MARK: Actions

    func confirm() {
        finish(selection)
    }

    func cancel() {
        finish(nil)
    }

    /// Back to the panel's ratio, keeping the centre and roughly the area.
    func resetAspect() {
        let area = selection.width * selection.height
        let width = (area * aspect).squareRoot()
        let size = NSSize(width: width, height: width / aspect)
        let rect = NSRect(x: selection.midX - size.width / 2, y: selection.midY - size.height / 2,
                          width: size.width, height: size.height)
        apply(fitted(rect, aspect: aspect), animate: true)
    }

    func nudge(dx: CGFloat, dy: CGFloat) {
        apply(clamped(selection.offsetBy(dx: dx, dy: dy), keepSize: true))
    }

    // MARK: Geometry

    /// The screen a rectangle mostly lies on.
    func screen(for rect: NSRect) -> NSScreen {
        let center = NSPoint(x: rect.midX, y: rect.midY)
        return NSScreen.screens.first { $0.frame.contains(center) }
            ?? NSScreen.screens.max { $0.frame.intersection(rect).area < $1.frame.intersection(rect).area }
            ?? NSScreen.screens[0]
    }

    /// Keep a rectangle on one screen: move it in, and shrink it only if it is larger than the screen.
    func clamped(_ rect: NSRect, keepSize: Bool, on screen: NSScreen? = nil) -> NSRect {
        let bounds = (screen ?? self.screen(for: rect)).frame
        var r = rect
        if !keepSize || r.width > bounds.width || r.height > bounds.height {
            r.size.width = min(max(r.width, Self.minimumSize.width), bounds.width)
            r.size.height = min(max(r.height, Self.minimumSize.height), bounds.height)
        }
        r.origin.x = min(max(r.minX, bounds.minX), bounds.maxX - r.width)
        r.origin.y = min(max(r.minY, bounds.minY), bounds.maxY - r.height)
        return r.integral
    }

    /// Shrink a rectangle about its centre, keeping `aspect`, until it fits its screen; then move it onto it.
    func fitted(_ rect: NSRect, aspect: CGFloat) -> NSRect {
        let bounds = screen(for: rect).frame
        var width = rect.width * min(1, bounds.width / rect.width, bounds.height / rect.height)
        width = max(width, Self.minimumSize.width)
        let r = NSRect(x: rect.midX - width / 2, y: rect.midY - width / aspect / 2, width: width, height: width / aspect)
        return clamped(r, keepSize: true)
    }

    func apply(_ rect: NSRect, animate: Bool = false) {
        selection = rect
        state.size = rect.size
        state.ratioMatches = abs(rect.width / rect.height - aspect) / aspect < 0.005
        frameWindow?.setFrame(rect.insetBy(dx: -Self.margin, dy: -Self.margin), display: true, animate: animate)
        placeBar(for: rect)
    }

    /// Under the glass and right-aligned to it; above it when there is no room below; inside it when the glass
    /// fills the screen. Always kept on the glass's screen.
    private func placeBar(for rect: NSRect) {
        guard let bar = barWindow, let hosting = bar.contentView else { return }
        let size = hosting.fittingSize
        let screen = screen(for: rect).visibleFrame
        let gap: CGFloat = 22
        var origin = NSPoint(x: rect.maxX - size.width, y: rect.minY - gap - size.height)
        if origin.y < screen.minY {
            origin.y = rect.maxY + gap
            if origin.y + size.height > screen.maxY {
                origin.y = max(screen.minY, rect.minY) + gap  // inside, along the bottom edge
                origin.x = min(rect.maxX, screen.maxX) - gap - size.width
            }
        }
        origin.x = min(max(origin.x, screen.minX + 12), screen.maxX - 12 - size.width)
        bar.setFrame(NSRect(origin: origin, size: size), display: true)
    }

    private func finish(_ rect: NSRect?) {
        guard let glass = frameWindow else { return }
        let bar = barWindow
        frameWindow = nil
        barWindow = nil
        let window = mainWindow
        mainWindow = nil
        let callback = completion
        completion = nil

        // The window grows back out of the glass.
        let unfold = window.flatMap { Morph(window: $0, from: selection) }
        let ease = CAMediaTimingFunction(controlPoints: 0.3, 0, 0.2, 1)
        NSAnimationContext.runAnimationGroup { context in
            context.duration = unfold == nil ? 0.18 : 0.34
            context.timingFunction = ease
            if let unfold, let window {
                unfold.animate(to: window.frame, fadingOut: false, duration: context.duration, timing: ease)
            }
            glass.animator().alphaValue = 0
            bar?.animator().alphaValue = 0
        } completionHandler: {
            MainActor.assumeIsolated {
                glass.orderOut(nil)
                bar?.orderOut(nil)
                if let window {
                    NSApp.activate(ignoringOtherApps: true)
                    window.makeKeyAndOrderFront(nil)
                }
                unfold?.close()
                callback?(rect.map(Screens.toGlobal))
            }
        }
    }
}

private extension NSRect {
    var area: CGFloat { isNull ? 0 : width * height }
}

/// A picture of the main window that flies between the window's frame and the glass.
///
/// The picture is a Core Animation layer inside a still, screen-sized, click-through window, so the flight runs
/// on the GPU at the display's refresh rate. (Animating a window's frame instead resizes and repaints it on the
/// main thread at every step, which stutters.)
@MainActor
private final class Morph {
    private let window: NSWindow
    private let shadow = CALayer()
    private let picture = CALayer()
    private let origin: NSPoint

    /// - Parameter from: start at this rectangle instead of over the window (growing back out of the glass).
    init?(window source: NSWindow, from: NSRect? = nil) {
        guard let frameView = source.contentView?.superview,
              let rep = frameView.bitmapImageRepForCachingDisplay(in: frameView.bounds) else { return nil }
        frameView.cacheDisplay(in: frameView.bounds, to: rep)
        guard let image = rep.cgImage else { return nil }
        let screen = (source.screen ?? NSScreen.main ?? NSScreen.screens[0]).frame
        origin = screen.origin
        window = NSWindow(contentRect: screen, styleMask: .borderless, backing: .buffered, defer: false)
        window.isOpaque = false
        window.backgroundColor = .clear
        window.hasShadow = false
        window.ignoresMouseEvents = true
        window.isReleasedWhenClosed = false
        window.level = source.level
        window.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        let view = NSView(frame: NSRect(origin: .zero, size: screen.size))
        view.wantsLayer = true
        window.contentView = view

        shadow.shadowColor = NSColor.black.cgColor
        shadow.shadowOpacity = 0.3
        shadow.shadowRadius = 16
        shadow.shadowOffset = CGSize(width: 0, height: -8)
        picture.contents = image
        picture.contentsGravity = .resize
        picture.contentsScale = source.backingScaleFactor
        picture.cornerRadius = 12
        picture.masksToBounds = true
        shadow.addSublayer(picture)
        view.layer?.addSublayer(shadow)
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        place(from ?? source.frame)
        shadow.opacity = from == nil ? 1 : 0
        CATransaction.commit()
        window.orderFrontRegardless()
    }

    private func place(_ rect: NSRect) {
        let local = rect.offsetBy(dx: -origin.x, dy: -origin.y)
        shadow.frame = local
        shadow.shadowPath = CGPath(roundedRect: CGRect(origin: .zero, size: local.size), cornerWidth: 12,
                                   cornerHeight: 12, transform: nil)
        picture.frame = CGRect(origin: .zero, size: local.size)
    }

    func animate(to rect: NSRect, fadingOut: Bool, duration: CFTimeInterval, timing: CAMediaTimingFunction) {
        CATransaction.begin()
        CATransaction.setAnimationDuration(duration)
        CATransaction.setAnimationTimingFunction(timing)
        place(rect)
        shadow.opacity = fadingOut ? 0 : 1
        CATransaction.commit()
    }

    func close() {
        window.orderOut(nil)
    }
}

/// What the action bar shows.
@MainActor
fileprivate final class SelectionState: ObservableObject {
    @Published var size = CGSize.zero
    @Published var ratioMatches = true
}

// MARK: - Glass window

private final class SelectionWindow: NSPanel {
    init(picker: RegionPicker) {
        super.init(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        level = .statusBar
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false  // the view draws its own soft shadow, which suits a nearly clear sheet better
        // Set explicitly, so clicks on the clear margin around the glass land here instead of passing through
        // to whatever is underneath (by default a borderless window ignores clicks on transparent pixels).
        ignoresMouseEvents = false
        acceptsMouseMovedEvents = true
        isReleasedWhenClosed = false
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        contentView = GlassContainer(picker: picker)
    }

    override var canBecomeKey: Bool { true }
}

/// Frost along the rim of the glass, under the drawn sheet, handles and shadow.
private final class GlassContainer: NSView {
    private let frost = RimFrostView()
    private let sheet: SelectionView

    init(picker: RegionPicker) {
        sheet = SelectionView(picker: picker)
        super.init(frame: .zero)
        addSubview(frost)
        addSubview(sheet)
    }

    required init?(coder: NSCoder) { fatalError("unused") }

    override func resizeSubviews(withOldSize oldSize: NSSize) {
        frost.frame = bounds.insetBy(dx: RegionPicker.margin, dy: RegionPicker.margin)
        sheet.frame = bounds
    }
}

/// A blur that is strongest at the glass's edge and fades out towards the middle, like the thick rim of a
/// glass sheet; the centre stays sharp.
private final class RimFrostView: NSVisualEffectView {
    static let band: CGFloat = 26

    override init(frame: NSRect) {
        super.init(frame: frame)
        material = .hudWindow
        blendingMode = .behindWindow
        state = .active
        appearance = NSAppearance(named: .vibrantLight)
        alphaValue = 0.85
        // Nine-slice: the corners and edges are drawn once and stretched, so resizing never redraws the mask.
        maskImage = Self.mask
    }

    required init?(coder: NSCoder) { fatalError("unused") }

    /// Opaque at the rounded edge, falling off smoothly inwards: each inset ring removes a little more.
    static let mask: NSImage = {
        let side = band * 2 + 2
        let image = NSImage(size: NSSize(width: side, height: side), flipped: false) { rect in
            let r = RegionPicker.radius
            NSColor.black.setFill()
            NSBezierPath(roundedRect: rect, xRadius: r, yRadius: r).fill()
            guard let context = NSGraphicsContext.current else { return true }
            context.compositingOperation = .destinationOut
            var inset: CGFloat = 2
            while inset <= band {
                let radius = max(r - inset, 2)
                NSColor.black.withAlphaComponent(0.14).setFill()
                NSBezierPath(roundedRect: rect.insetBy(dx: inset, dy: inset), xRadius: radius, yRadius: radius).fill()
                inset += 1
            }
            context.compositingOperation = .sourceOver
            return true
        }
        image.capInsets = NSEdgeInsets(top: band, left: band, bottom: band, right: band)
        image.resizingMode = .stretch
        return image
    }()
}

private final class SelectionView: NSView {
    private enum Zone: Equatable {
        case move
        case edge(left: Bool, right: Bool, bottom: Bool, top: Bool)
    }

    private weak var picker: RegionPicker?
    private var zone: Zone?
    private var startMouse = NSPoint.zero
    private var startRect = NSRect.zero
    private var dragging = false { didSet { updateFill() } }

    init(picker: RegionPicker) {
        self.picker = picker
        super.init(frame: .zero)
        setUpLayers()
    }

    required init?(coder: NSCoder) { fatalError("unused") }

    override var acceptsFirstResponder: Bool { true }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func viewDidMoveToWindow() { window?.makeFirstResponder(self) }

    private var selection: NSRect { bounds.insetBy(dx: RegionPicker.margin, dy: RegionPicker.margin) }

    // MARK: Hit testing and cursors

    /// Corner grab squares and how far an edge grab reaches into the glass (it also covers the whole margin).
    private static let corner: CGFloat = 40
    private static let edgeInside: CGFloat = 12

    private func zone(at point: NSPoint) -> Zone? {
        let s = selection, c = Self.corner, e = Self.edgeInside
        guard bounds.contains(point) else { return nil }
        let nearX = point.x < s.minX + c || point.x > s.maxX - c
        let nearY = point.y < s.minY + c || point.y > s.maxY - c
        let left = point.x < s.minX + (nearY ? c : e)
        let right = point.x > s.maxX - (nearY ? c : e)
        let bottom = point.y < s.minY + (nearX ? c : e)
        let top = point.y > s.maxY - (nearX ? c : e)
        if left || right || bottom || top {
            return .edge(left: left, right: right, bottom: bottom, top: top)
        }
        return .move
    }

    // Cursors come from a tracking area that is active even while the glass is not the key window, so the
    // resize arrows show as soon as the pointer gets near an edge, without a click first.
    private var tracking: NSTrackingArea?

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let tracking { removeTrackingArea(tracking) }
        let area = NSTrackingArea(rect: .zero, options: [.mouseMoved, .mouseEnteredAndExited, .cursorUpdate,
                                                         .activeAlways, .inVisibleRect], owner: self)
        addTrackingArea(area)
        tracking = area
    }

    private func cursor(for zone: Zone?) -> NSCursor {
        switch zone {
        case nil: return .arrow
        case .move: return .openHand
        case .edge(let left, let right, let bottom, let top):
            if (left || right) && (bottom || top) { return Self.cornerCursor((bottom ? 0 : 2) + (right ? 1 : 0)) }
            return left || right ? .resizeLeftRight : .resizeUpDown
        }
    }

    private func updateCursor(with event: NSEvent) {
        guard zone == nil else { return }  // keep the drag's cursor until the button is released
        cursor(for: zone(at: convert(event.locationInWindow, from: nil))).set()
    }

    override func mouseMoved(with event: NSEvent) { updateCursor(with: event) }
    override func mouseEntered(with event: NSEvent) { updateCursor(with: event) }
    override func cursorUpdate(with event: NSEvent) { updateCursor(with: event) }
    override func mouseExited(with event: NSEvent) {
        if zone == nil { NSCursor.arrow.set() }
    }

    /// 0 bottom-left, 1 bottom-right, 2 top-left, 3 top-right.
    private static func cornerCursor(_ position: Int) -> NSCursor {
        if #available(macOS 15.0, *) {
            let p: NSCursor.FrameResizePosition = [.bottomLeft, .bottomRight, .topLeft, .topRight][position]
            return .frameResize(position: p, directions: .all)
        }
        return .crosshair
    }

    // MARK: Mouse and keys

    override func mouseDown(with event: NSEvent) {
        guard let picker else { return }
        if event.clickCount == 2 {
            picker.confirm()
            return
        }
        zone = zone(at: convert(event.locationInWindow, from: nil))
        startMouse = NSEvent.mouseLocation
        startRect = picker.selection
        dragging = zone != nil
        if let zone { (zone == .move ? NSCursor.closedHand : cursor(for: zone)).set() }
    }

    override func mouseDragged(with event: NSEvent) {
        guard let picker, let zone else { return }
        let mouse = NSEvent.mouseLocation
        let dx = mouse.x - startMouse.x, dy = mouse.y - startMouse.y
        switch zone {
        case .move:
            // Follow the pointer onto another display, but never leave the glass split across two.
            let screen = NSScreen.screens.first { $0.frame.contains(mouse) }
            picker.apply(picker.clamped(startRect.offsetBy(dx: dx, dy: dy), keepSize: true, on: screen))
        case .edge(let left, let right, let bottom, let top):
            let corner = (left || right) && (bottom || top)
            picker.apply(corner ? scaled(from: mouse, left: left, bottom: bottom, picker: picker)
                                : stretched(dx: dx, dy: dy, left: left, right: right, bottom: bottom, top: top,
                                            picker: picker))
        }
    }

    /// Corner drag: the opposite corner stays put and the ratio is kept.
    private func scaled(from mouse: NSPoint, left: Bool, bottom: Bool, picker: RegionPicker) -> NSRect {
        let ratio = startRect.width / startRect.height
        let anchor = NSPoint(x: left ? startRect.maxX : startRect.minX, y: bottom ? startRect.maxY : startRect.minY)
        let screen = picker.screen(for: startRect).frame
        // Room towards the dragged corner, so the glass stops at the screen edge instead of changing shape.
        let roomX = left ? anchor.x - screen.minX : screen.maxX - anchor.x
        let roomY = bottom ? anchor.y - screen.minY : screen.maxY - anchor.y
        var width = max(abs(mouse.x - anchor.x), abs(mouse.y - anchor.y) * ratio)
        width = min(width, roomX, roomY * ratio)
        width = max(width, RegionPicker.minimumSize.width, RegionPicker.minimumSize.height * ratio)
        let height = width / ratio
        return NSRect(x: left ? anchor.x - width : anchor.x, y: bottom ? anchor.y - height : anchor.y,
                      width: width, height: height).integral
    }

    /// Edge drag: one side moves, the others stay.
    private func stretched(dx: CGFloat, dy: CGFloat, left: Bool, right: Bool, bottom: Bool, top: Bool,
                           picker: RegionPicker) -> NSRect {
        let screen = picker.screen(for: startRect).frame
        let minimum = RegionPicker.minimumSize
        var minX = startRect.minX, maxX = startRect.maxX, minY = startRect.minY, maxY = startRect.maxY
        if left { minX = min(max(minX + dx, screen.minX), maxX - minimum.width) }
        if right { maxX = max(min(maxX + dx, screen.maxX), minX + minimum.width) }
        if bottom { minY = min(max(minY + dy, screen.minY), maxY - minimum.height) }
        if top { maxY = max(min(maxY + dy, screen.maxY), minY + minimum.height) }
        return NSRect(x: minX, y: minY, width: maxX - minX, height: maxY - minY).integral
    }

    override func mouseUp(with event: NSEvent) {
        zone = nil
        dragging = false
        updateCursor(with: event)
    }

    override func rightMouseDown(with event: NSEvent) {
        picker?.cancel()
    }

    override func keyDown(with event: NSEvent) {
        let step: CGFloat = event.modifierFlags.contains(.shift) ? 10 : 1
        switch event.keyCode {
        case 53: picker?.cancel()               // Esc
        case 36, 76: picker?.confirm()          // Return, Enter
        case 123: picker?.nudge(dx: -step, dy: 0)
        case 124: picker?.nudge(dx: step, dy: 0)
        case 125: picker?.nudge(dx: 0, dy: -step)
        case 126: picker?.nudge(dx: 0, dy: step)
        default: super.keyDown(with: event)
        }
    }

    // MARK: Drawing

    // MARK: Layers
    //
    // Everything is drawn with Core Animation layers rather than draw(_:), so resizing the glass (dragging, the
    // glide) only swaps a few paths for the GPU instead of repainting a soft shadow on the CPU every frame.

    private let shadowLayer = CALayer()
    private let shadowMask = CAShapeLayer()
    private let fill = CAGradientLayer()
    private let rim = CAShapeLayer()
    private let hairline = CAShapeLayer()
    private let grips = CAShapeLayer()

    private func setUpLayers() {
        wantsLayer = true
        guard let root = layer else { return }
        // A soft shadow just outside the sheet; the even-odd mask keeps it from darkening what the glass covers.
        shadowLayer.shadowColor = NSColor.black.cgColor
        shadowLayer.shadowOpacity = 0.28
        shadowLayer.shadowRadius = 6
        shadowLayer.shadowOffset = CGSize(width: 0, height: -2)
        shadowMask.fillRule = .evenOdd
        shadowLayer.mask = shadowMask
        // The glass: nearly clear, a little brighter towards the top.
        fill.startPoint = CGPoint(x: 0.5, y: 1)
        fill.endPoint = CGPoint(x: 0.5, y: 0)
        fill.cornerRadius = RegionPicker.radius
        fill.masksToBounds = true
        // Edge highlight, like light catching the rim of a glass sheet, and a hairline for light backgrounds.
        rim.fillColor = nil
        rim.lineWidth = 1.5
        rim.strokeColor = NSColor.white.withAlphaComponent(0.7).cgColor
        hairline.fillColor = nil
        hairline.lineWidth = 0.5
        hairline.strokeColor = NSColor.black.withAlphaComponent(0.25).cgColor
        grips.fillColor = nil
        grips.lineWidth = 5
        grips.lineCap = .round
        grips.strokeColor = NSColor.white.withAlphaComponent(0.92).cgColor
        grips.shadowColor = NSColor.black.cgColor
        grips.shadowOpacity = 0.35
        grips.shadowRadius = 1.5
        grips.shadowOffset = CGSize(width: 0, height: -1)
        for sublayer in [shadowLayer, fill, rim, hairline, grips] { root.addSublayer(sublayer) }
        updateFill()
    }

    private func updateFill() {
        let lift: CGFloat = dragging ? 0.05 : 0  // brighter while it is being dragged
        fill.colors = [NSColor.white.withAlphaComponent(0.17 + lift).cgColor,
                       NSColor.white.withAlphaComponent(0.07 + lift).cgColor]
    }

    override func viewDidChangeBackingProperties() {
        super.viewDidChangeBackingProperties()
        let scale = window?.backingScaleFactor ?? 2
        for sublayer in [shadowLayer, shadowMask, fill, rim, hairline, grips] { sublayer.contentsScale = scale }
    }

    override func setFrameSize(_ newSize: NSSize) {
        super.setFrameSize(newSize)
        updateGeometry()
    }

    private func updateGeometry() {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        let s = selection, r = RegionPicker.radius
        let sheet = CGPath(roundedRect: s, cornerWidth: r, cornerHeight: r, transform: nil)
        shadowLayer.frame = bounds
        shadowLayer.shadowPath = sheet
        let outside = CGMutablePath()
        outside.addRect(bounds)
        outside.addPath(sheet)
        shadowMask.frame = bounds
        shadowMask.path = outside
        fill.frame = s
        rim.frame = bounds
        rim.path = CGPath(roundedRect: s.insetBy(dx: 0.75, dy: 0.75), cornerWidth: r - 0.75, cornerHeight: r - 0.75,
                          transform: nil)
        hairline.frame = bounds
        hairline.path = CGPath(roundedRect: s.insetBy(dx: -0.5, dy: -0.5), cornerWidth: r + 0.5,
                               cornerHeight: r + 0.5, transform: nil)
        let grip = gripPath(around: s)
        grips.frame = bounds
        grips.path = grip
        grips.shadowPath = grip.copy(strokingWithWidth: grips.lineWidth, lineCap: .round, lineJoin: .round,
                                     miterLimit: 10)
        CATransaction.commit()
    }

    /// Home-indicator style grips: short white bars on the edges, arcs hugging the corners.
    private func gripPath(around s: NSRect) -> CGPath {
        let r = RegionPicker.radius, offset: CGFloat = 7
        let path = CGMutablePath()
        let bar: CGFloat = 40
        if s.width > bar + 80 {
            for y in [s.minY - offset, s.maxY + offset] {
                path.move(to: CGPoint(x: s.midX - bar / 2, y: y))
                path.addLine(to: CGPoint(x: s.midX + bar / 2, y: y))
            }
        }
        if s.height > bar + 40 {
            for x in [s.minX - offset, s.maxX + offset] {
                path.move(to: CGPoint(x: x, y: s.midY - bar / 2))
                path.addLine(to: CGPoint(x: x, y: s.midY + bar / 2))
            }
        }
        // Each corner: a quarter arc around the rounded corner with a short straight run along both sides.
        let arc = r + offset, run: CGFloat = 10
        let corners: [(CGPoint, CGFloat, CGFloat)] = [
            (CGPoint(x: s.minX + r, y: s.minY + r), 180, 270),
            (CGPoint(x: s.maxX - r, y: s.minY + r), 270, 360),
            (CGPoint(x: s.maxX - r, y: s.maxY - r), 0, 90),
            (CGPoint(x: s.minX + r, y: s.maxY - r), 90, 180),
        ]
        for (center, start, end) in corners {
            let a0 = start * .pi / 180, a1 = end * .pi / 180
            let p0 = CGPoint(x: center.x + arc * cos(a0), y: center.y + arc * sin(a0))
            // Run back along the first side, round the corner, then along the second side.
            path.move(to: CGPoint(x: p0.x + run * sin(a0), y: p0.y - run * cos(a0)))
            path.addLine(to: p0)
            path.addArc(center: center, radius: arc, startAngle: a0, endAngle: a1, clockwise: false)
            let p1 = CGPoint(x: center.x + arc * cos(a1), y: center.y + arc * sin(a1))
            path.addLine(to: CGPoint(x: p1.x - run * sin(a1), y: p1.y + run * cos(a1)))
        }
        return path
    }
}

// MARK: - Action bar

private struct SelectionBar: View {
    @ObservedObject var state: SelectionState
    let picker: RegionPicker

    var body: some View {
        HStack(spacing: 8) {
            Text(verbatim: "\(Int(state.size.width)) × \(Int(state.size.height))")
                .monospacedDigit()
                .foregroundStyle(.secondary)
                .frame(minWidth: 92)
                .help("拖动玻璃移动，拖角等比缩放，拖边调整单边。方向键微调，按住 ⇧ 每次 10 pt。")
            Button {
                picker.resetAspect()
            } label: {
                Label("恢复比例", systemImage: "aspectratio")
            }
            .disabled(state.ratioMatches)
            .help("恢复副屏的长宽比")
            Button("取消", role: .cancel) { picker.cancel() }
                .keyboardShortcut(.cancelAction)
            Button {
                picker.confirm()
            } label: {
                Label("确认区域", systemImage: "checkmark")
                    .frame(minWidth: 88)
            }
            .buttonStyle(.borderedProminent)
            .keyboardShortcut(.defaultAction)
        }
        .buttonBorderShape(.capsule)
        .controlSize(.large)
        // The bar never becomes key (the glass keeps the keyboard), so draw it as active anyway.
        .environment(\.controlActiveState, .key)
        .padding(.leading, 16)
        .padding(.trailing, 7)
        .padding(.vertical, 7)
        .background(.ultraThinMaterial, in: Capsule())
        .overlay(Capsule().strokeBorder(.white.opacity(0.45), lineWidth: 0.75))
        .fixedSize()
    }
}
