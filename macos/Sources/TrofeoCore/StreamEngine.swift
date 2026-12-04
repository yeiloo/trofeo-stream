import CoreImage
import CoreVideo
import Foundation
import VirtualDisplay

public enum StreamTarget: Equatable, Sendable {
    /// Create a WindowServer display sized for the panel and extend the desktop onto it.
    case newVirtualDisplay
    /// Mirror an existing display.
    case display(CGDirectDisplayID)
    /// A rectangle in global desktop points (CoreGraphics coordinates, origin top-left of the main display).
    case region(CGRect)
}

public struct StreamStats: Equatable, Sendable {
    public var frames = 0
    public var fps = 0.0

    public init() {}
}

public struct PreviewFrame {
    public let image: CGImage
    public let placement: Placement
    public let canvas: (width: Int, height: Int)

    public init(image: CGImage, placement: Placement, canvas: (width: Int, height: Int)) {
        self.image = image
        self.placement = placement
        self.canvas = canvas
    }
}

public enum ConnectionState: Equatable, Sendable {
    case connected
    /// The USB link dropped mid-stream; the engine reopens the display when it comes back.
    case reconnecting
}

/// Capture → vImage (→ JPEG) → USB. Frames arrive only when the screen changes; while USB is busy, newer frames
/// replace older ones, so the panel always shows the latest content without queueing latency.
///
/// Every frame carries HOLD, so a still desktop stays on the panel indefinitely. `stop` sends the last frame once
/// more without HOLD; the firmware then returns to its status page after its idle timeout. If the link drops,
/// the engine keeps capturing, waits for the display to return, and resends the latest frame.
public final class StreamEngine: @unchecked Sendable {
    public var onStats: ((StreamStats) -> Void)?
    public var onPreview: ((PreviewFrame) -> Void)?
    public var onError: ((Error) -> Void)?
    public var onDevice: ((DisplayInfo) -> Void)?
    public var onConnection: ((ConnectionState) -> Void)?

    /// Frame encoded for the wire.
    private enum Frame {
        case raw(NSMutableData)
        case jpeg(NSMutableData, length: Int)
    }

    private let usbQueue = DispatchQueue(label: "trofeo.usb", qos: .userInteractive)
    private let frameQueue = DispatchQueue(label: "trofeo.frames", qos: .userInteractive)
    private let lock = NSLock()
    private let ciContext = CIContext(options: [.cacheIntermediates: false])
    private let jpegQuality: Int

    // Only touched on `usbQueue`.
    private var device: USBDevice?
    private var lastSent: Frame?

    // Guarded by `lock`.
    private var info: DisplayInfo
    private var encoder: FrameEncoder
    private var settings: StreamSettings
    private var layout: Placement
    private var pending: Frame?
    private var rawBuffers: [NSMutableData] = []
    private var rawInFlight: NSMutableData?
    private var senderRunning = false
    private var stopped = false
    private var stats = StreamStats()
    private var windowStart = Date()
    private var windowFrames = 0
    private var lastStats = Date.distantPast
    private var lastPreview = Date.distantPast

    private var capture: ScreenCapture?
    private var keepalive: DispatchSourceTimer?
    /// Only touched on `usbQueue`.
    private var lastActivity = Date()
    private var virtualDisplay: TVVirtualDisplay?
    private var source = CGRect.zero

    public private(set) var displayID: CGDirectDisplayID = 0
    /// The captured rectangle in global desktop points.
    public var bounds: CGRect {
        let origin = CGDisplayBounds(displayID).origin
        return source.offsetBy(dx: origin.x, dy: origin.y)
    }

    public var displayInfo: DisplayInfo { lock.withLock { info } }

    /// Drop captured frames, as if the desktop stood still (trofeo-selftest).
    public var capturePaused: Bool {
        get { lock.withLock { paused } }
        set { lock.withLock { paused = newValue } }
    }
    private var paused = false

    public init(device: USBDevice, settings: StreamSettings, jpegQuality: Int = 85) throws {
        self.device = device
        self.settings = try settings.validated()
        self.jpegQuality = jpegQuality
        info = device.info
        encoder = FrameEncoder(panel: device.info)
        layout = Placement(crop: .zero, width: 1, height: 1, x: 0, y: 0)
    }

    private var canvas: (width: Int, height: Int) { info.logicalSize(rotation: settings.rotation) }

    // MARK: Lifecycle

    public func start(_ target: StreamTarget) async throws {
        switch target {
        case .newVirtualDisplay:
            let size = lock.withLock { canvas }
            do {
                virtualDisplay = try TVVirtualDisplay(width: UInt32(size.width), height: UInt32(size.height),
                                                      name: "Trofeo Vision")
            } catch {
                throw TrofeoError.virtualDisplay(error.localizedDescription)
            }
            displayID = virtualDisplay!.displayID
            for _ in 0..<40 where CGDisplayBounds(displayID).width != CGFloat(size.width) {
                try await Task.sleep(nanoseconds: 100_000_000)
            }
            source = CGRect(origin: .zero, size: CGDisplayBounds(displayID).size)
        case .display(let id):
            displayID = id
            source = CGRect(origin: .zero, size: CGDisplayBounds(id).size)
        case .region(let rect):
            (displayID, source) = try Self.locate(rect)
        }
        do {
            try await startCapture()
        } catch {
            await stop()
            throw error
        }
        startKeepalive()
    }

    /// A still desktop sends nothing, so check the link once a second: an unplug is noticed, and after the
    /// display returns it gets the last frame again instead of sitting on its status page.
    private func startKeepalive() {
        let timer = DispatchSource.makeTimerSource(queue: usbQueue)
        timer.schedule(deadline: .now() + 1, repeating: 1)
        timer.setEventHandler { [weak self] in self?.checkLink() }
        keepalive = timer
        timer.resume()
    }

    /// Runs on `usbQueue`.
    private func checkLink() {
        guard !lock.withLock({ stopped || senderRunning }) else { return }
        if let device {
            guard Date().timeIntervalSince(lastActivity) >= 1 else { return }
            do {
                _ = try device.scanoutCount()
                lastActivity = Date()
            } catch {
                if (error as? TrofeoError)?.isLinkFailure == true { lost(device) }
            }
        } else if let device = attemptReconnect(), let lastSent {
            do {
                try send(lastSent, on: device, hold: true)
                lastActivity = Date()
            } catch {
                if (error as? TrofeoError)?.isLinkFailure == true { lost(device) }
            }
        }
    }

    /// Stop capturing, release HOLD with one last frame, and close the display.
    public func stop() async {
        lock.withLock { stopped = true }
        keepalive?.cancel()
        keepalive = nil
        await capture?.stop()
        capture = nil
        await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
            usbQueue.async { [self] in
                if let device, let lastSent {
                    try? send(lastSent, on: device, hold: false)
                }
                device?.close()
                device = nil
                done.resume()
            }
        }
        virtualDisplay?.invalidate()
        virtualDisplay = nil
    }

    // MARK: Live changes

    public func update(_ newSettings: StreamSettings) async throws {
        let valid = try newSettings.validated()
        lock.withLock { settings = valid }
        try await reconfigure()
    }

    public func retarget(region: CGRect) async throws {
        let (id, local) = try Self.locate(region)
        source = local
        if id == displayID {
            try await reconfigure()
        } else {
            await capture?.stop()
            displayID = id
            try await startCapture()
        }
    }

    public func setBrightness(_ value: Int) {
        perform({ try $0.setBrightness(value) }, completion: { _ in })
    }

    /// Run `job` on the open display between frames. The completion gets the refreshed device info.
    public func perform(_ job: @escaping (USBDevice) throws -> Void,
                        completion: @escaping (Result<DisplayInfo, Error>) -> Void) {
        usbQueue.async { [weak self] in
            guard let self else { return }
            guard let device = self.device else {
                completion(.failure(TrofeoError.notFound(0)))
                return
            }
            do {
                try job(device)
                let info = try device.refreshInfo()
                self.lock.withLock { self.info = info }
                completion(.success(info))
            } catch {
                if (error as? TrofeoError)?.isLinkFailure == true {
                    self.lost(device)
                }
                completion(.failure(error))
            }
        }
    }

    // MARK: Internals

    private static func locate(_ rect: CGRect) throws -> (CGDirectDisplayID, CGRect) {
        guard rect.width >= 1, rect.height >= 1 else { throw TrofeoError.invalid("区域的宽和高必须为正。") }
        var ids = [CGDirectDisplayID](repeating: 0, count: 32)
        var count: UInt32 = 0
        CGGetActiveDisplayList(32, &ids, &count)
        for id in ids.prefix(Int(count)) {
            let bounds = CGDisplayBounds(id)
            if bounds.contains(rect) {
                return (id, rect.offsetBy(dx: -bounds.minX, dy: -bounds.minY))
            }
        }
        throw TrofeoError.invalid("区域需完整位于同一块显示器内。")
    }

    private func currentLayout() -> (Placement, Double) {
        lock.withLock {
            layout = placement(source: source.size, canvas: canvas, zoom: settings.zoom, fit: settings.fit)
            return (layout, settings.fps)
        }
    }

    private func cropRect(_ layout: Placement) -> CGRect {
        layout.crop.offsetBy(dx: source.minX, dy: source.minY)
    }

    private func startCapture() async throws {
        let (layout, fps) = currentLayout()
        let capture = ScreenCapture(displayID: displayID, queue: frameQueue,
                                    onFrame: { [weak self] in self?.handle($0) },
                                    onStop: { [weak self] in self?.fail($0) })
        try await capture.start(crop: cropRect(layout), width: layout.width, height: layout.height, fps: fps)
        self.capture = capture
    }

    private func reconfigure() async throws {
        let (layout, fps) = currentLayout()
        try await capture?.update(crop: cropRect(layout), width: layout.width, height: layout.height, fps: fps)
    }

    /// Runs on `frameQueue`.
    private func handle(_ pixels: CVPixelBuffer) {
        let job: (FrameEncoder, Placement, Int, (width: Int, height: Int), Bool)? = lock.withLock {
            guard !stopped, !paused else { return nil }
            return (encoder, layout, settings.nativeRotation, canvas, info.supportsJPEG)
        }
        guard let (encoder, layout, rotation, canvas, jpeg) = job else { return }
        let frame: Frame
        do {
            if jpeg {
                let (payload, length) = try encoder.encodeJPEG(pixelBuffer: pixels, origin: (layout.x, layout.y),
                                                               rotation: rotation, quality: jpegQuality)
                frame = .jpeg(payload, length: length)
            } else {
                let buffer = lock.withLock { () -> NSMutableData in
                    // Reuse a buffer that is neither queued nor on the wire.
                    if let free = rawBuffers.first(where: { candidate in
                        candidate !== rawInFlight && !({ if case .raw(let p) = pending { return p === candidate }
                                                          return false }())
                    }) { return free }
                    let fresh = NSMutableData(length: encoder.panel.frameBytes)!
                    rawBuffers.append(fresh)
                    return fresh
                }
                encoder.encode(pixelBuffer: pixels, origin: (layout.x, layout.y), rotation: rotation,
                               into: buffer.mutableBytes)
                frame = .raw(buffer)
            }
        } catch {
            fail(error)
            return
        }
        let kick: Bool = lock.withLock {
            pending = frame
            defer { senderRunning = true }
            return !senderRunning
        }
        if kick {
            usbQueue.async { [weak self] in self?.sendLoop() }
        }
        preview(pixels, layout: layout, canvas: canvas)
    }

    private func send(_ frame: Frame, on device: USBDevice, hold: Bool) throws {
        switch frame {
        case .raw(let buffer): try device.send(frame: buffer, hold: hold)
        case .jpeg(let payload, let length): try device.send(jpeg: payload, length: length, hold: hold)
        }
    }

    /// Runs on `usbQueue`.
    private func sendLoop() {
        while true {
            let next: Frame? = lock.withLock {
                guard let frame = pending, !stopped else {
                    senderRunning = false
                    rawInFlight = nil
                    return nil
                }
                pending = nil
                if case .raw(let buffer) = frame { rawInFlight = buffer }
                return frame
            }
            guard let frame = next else { return }
            guard let device = device ?? reconnect() else {
                lock.withLock { senderRunning = false }
                return
            }
            do {
                try send(frame, on: device, hold: true)
                lastSent = frame
                lastActivity = Date()
            } catch {
                if (error as? TrofeoError)?.isLinkFailure == true {
                    lock.withLock { if case .none = pending { pending = frame } }
                    lost(device)
                    continue
                }
                lock.withLock {
                    rawInFlight = nil
                    senderRunning = false
                }
                fail(error)
                return
            }
            let report: StreamStats? = lock.withLock {
                rawInFlight = nil
                stats.frames += 1
                windowFrames += 1
                let now = Date()
                let elapsed = now.timeIntervalSince(windowStart)
                if elapsed >= 1 {
                    stats.fps = Double(windowFrames) / elapsed
                    windowStart = now
                    windowFrames = 0
                }
                guard now.timeIntervalSince(lastStats) >= 0.25 else { return nil }
                lastStats = now
                return stats
            }
            if let report, let onStats {
                DispatchQueue.main.async { onStats(report) }
            }
        }
    }

    /// Runs on `usbQueue`: forget a device whose link failed.
    private func lost(_ device: USBDevice) {
        guard self.device === device else { return }
        device.close()
        self.device = nil
        if let onConnection {
            DispatchQueue.main.async { onConnection(.reconnecting) }
        }
    }

    /// Runs on `usbQueue`: wait for the display to come back. Nil once the engine stopped.
    private func reconnect() -> USBDevice? {
        while !lock.withLock({ stopped }) {
            if let device = attemptReconnect() { return device }
            Thread.sleep(forTimeInterval: 0.5)
        }
        return nil
    }

    /// Runs on `usbQueue`: one attempt to reopen the display.
    private func attemptReconnect() -> USBDevice? {
        guard let device = try? USBDevice() else { return nil }
        let info = device.info
        lock.withLock {
            self.info = info
            if info.stride != encoder.panel.stride { encoder = FrameEncoder(panel: info) }
            if info.frameBytes != rawBuffers.first?.length { rawBuffers = [] }
        }
        // A frame encoded for another firmware's format cannot be resent.
        switch lastSent {
        case .jpeg where !info.supportsJPEG, .raw where info.supportsJPEG: lastSent = nil
        default: break
        }
        self.device = device
        if let onDevice { DispatchQueue.main.async { onDevice(info) } }
        if let onConnection { DispatchQueue.main.async { onConnection(.connected) } }
        return device
    }

    private func preview(_ pixels: CVPixelBuffer, layout: Placement, canvas: (width: Int, height: Int)) {
        guard let onPreview else { return }
        let now = Date()
        guard now.timeIntervalSince(lastPreview) >= 0.1 else { return }
        lastPreview = now
        let image = CIImage(cvPixelBuffer: pixels)
        guard let cgImage = ciContext.createCGImage(image, from: image.extent) else { return }
        let frame = PreviewFrame(image: cgImage, placement: layout, canvas: canvas)
        DispatchQueue.main.async { onPreview(frame) }
    }

    private func fail(_ error: Error) {
        let first: Bool = lock.withLock {
            defer { stopped = true }
            return !stopped
        }
        if first, let onError {
            DispatchQueue.main.async { onError(error) }
        }
    }
}
