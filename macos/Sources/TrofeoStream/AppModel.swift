import AppKit
import Combine
import SwiftUI
import TrofeoCore

@MainActor
final class AppModel: ObservableObject {
    enum Mode: String, CaseIterable, Identifiable {
        case virtualDisplay, region
        var id: String { rawValue }
        var title: String { self == .virtualDisplay ? "扩展显示器" : "区域推流" }
    }

    enum Phase { case idle, starting, streaming, stopping }

    struct Banner: Equatable {
        enum Kind { case info, warning, error }
        var text: String
        var kind: Kind
        var link: (title: String, url: URL)?

        init(text: String, kind: Kind, link: (title: String, url: URL)? = nil) {
            self.text = text
            self.kind = kind
            self.link = link
        }

        init(error: Error) {
            self.init(text: error.localizedDescription, kind: .error,
                      link: (error as? TrofeoError) == .stockFirmware ? ("打开刷机指南", flashGuideURL) : nil)
        }

        static func == (a: Banner, b: Banner) -> Bool {
            a.text == b.text && a.kind == b.kind && a.link?.url == b.link?.url
        }
    }

    private let defaults = UserDefaults.standard

    @Published var mode: Mode { didSet { defaults.set(mode.rawValue, forKey: "mode") } }
    @Published var settings: StreamSettings { didSet { settingsChanged(from: oldValue) } }
    @Published var brightness: Double = 70
    @Published var info: DisplayInfo?
    @Published var screens: [ScreenInfo] = []
    @Published var virtualTarget: CGDirectDisplayID?
    @Published var regionDisplay: CGDirectDisplayID?
    @Published var region: CGRect? { didSet { saveRegion() } }
    @Published private(set) var phase = Phase.idle
    @Published private(set) var stats = StreamStats()
    @Published private(set) var preview: PreviewFrame?
    @Published var banner: Banner?
    @Published private(set) var liveStatus: String?
    @Published private(set) var hasPermission = CGPreflightScreenCaptureAccess()
    @Published private(set) var probing = false
    /// False while a stream waits for the unplugged display to come back.
    @Published private(set) var connected = true
    @Published private(set) var applyingSetting = false

    private var engine: StreamEngine?
    private var updateTask: Task<Void, Never>?
    private var brightnessTask: Task<Void, Never>?

    init(probe: Bool = true) {
        mode = Mode(rawValue: defaults.string(forKey: "mode") ?? "") ?? .virtualDisplay
        var s = StreamSettings()
        if defaults.object(forKey: "rotation") != nil {
            s.rotation = defaults.integer(forKey: "rotation")
            s.fps = defaults.double(forKey: "fps")
            s.fit = Fit(rawValue: defaults.string(forKey: "fit") ?? "") ?? .contain
            s.zoom = defaults.double(forKey: "zoom")
            s.unlimitedZoom = defaults.bool(forKey: "unlimitedZoom")
        }
        if !defaults.bool(forKey: "fpsForJPEG") {
            // 0.2 capped RGB565 streams at 30 FPS; hardware JPEG reaches the panel's 48 Hz.
            s.fps = StreamSettings().fps
            defaults.set(s.fps, forKey: "fps")
            defaults.set(true, forKey: "fpsForJPEG")
        }
        if !defaults.bool(forKey: "rotationUprightAtZero") {
            // Earlier builds used the protocol's raw angles, where 180° was upright. Landscape resets to the
            // upright 0°; portrait angles flip so the panel keeps the same physical orientation.
            s.rotation = [0: 0, 180: 0, 90: 270, 270: 90][s.rotation] ?? StreamSettings.defaultRotation
            defaults.set(s.rotation, forKey: "rotation")
            defaults.set(true, forKey: "rotationUprightAtZero")
        }
        settings = (try? s.validated()) ?? StreamSettings()
        if let values = defaults.array(forKey: "region") as? [Double], values.count == 4 {
            region = CGRect(x: values[0], y: values[1], width: values[2], height: values[3])
        }
        NotificationCenter.default.addObserver(forName: NSApplication.didChangeScreenParametersNotification,
                                               object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.screens = Screens.list() }
        }
        NotificationCenter.default.addObserver(forName: NSApplication.didBecomeActiveNotification,
                                               object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.hasPermission = CGPreflightScreenCaptureAccess() }
        }
        screens = Screens.list()
        if probe { refresh() }
    }

    /// Sample state for `--snapshot` screenshots.
    func loadDemo(mode: Mode) {
        self.mode = mode
        var demo = DisplayInfo(firmware: "TDOF-DISP-1.0", width: 1920, height: 462, stride: 544, brightness: 70,
                               confirmed: true, capabilities: 0x3FF)
        demo.highSpeed = true
        demo.refreshHz = 48
        demo.configuredRefreshHz = 48
        demo.idleTimeoutMs = 5000
        info = demo
        brightness = 70
        hasPermission = true
        region = CGRect(x: 120, y: 80, width: 960, height: 231)
        regionDisplay = screens.first?.id
        guard mode == .region else { return }
        let space = CGColorSpace(name: CGColorSpace.sRGB)!
        let ctx = CGContext(data: nil, width: 1920, height: 462, bitsPerComponent: 8, bytesPerRow: 0, space: space,
                            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        let gradient = CGGradient(colorsSpace: space, colors: [CGColor(srgbRed: 0.05, green: 0.1, blue: 0.2, alpha: 1),
                                                               CGColor(srgbRed: 0.1, green: 0.5, blue: 0.6, alpha: 1)] as CFArray,
                                  locations: [0, 1])!
        ctx.drawLinearGradient(gradient, start: .zero, end: CGPoint(x: 1920, y: 462), options: [])
        ctx.setFillColor(CGColor(srgbRed: 0.13, green: 0.83, blue: 0.93, alpha: 1))
        ctx.fill(CGRect(x: 120, y: 90, width: 520, height: 280))
        preview = PreviewFrame(image: ctx.makeImage()!, placement: Placement(crop: .zero, width: 1920, height: 462, x: 0, y: 0),
                               canvas: (1920, 462))
        phase = .streaming
        stats.frames = 1204
        stats.fps = 48.0
        liveStatus = "正在推流 960×231，位于 (120, 80)"
    }

    var isActive: Bool { phase != .idle }
    var logicalSize: (width: Int, height: Int) {
        (info ?? DisplayInfo(firmware: "", width: 1920, height: 462, stride: 544, brightness: 70, confirmed: true))
            .logicalSize(rotation: settings.rotation)
    }

    var status: String {
        if let liveStatus { return liveStatus }
        switch mode {
        case .virtualDisplay:
            let size = logicalSize
            return virtualTarget == nil ? "开始后创建一块 \(size.width)×\(size.height) 的扩展显示器。" : "将推流所选显示器的完整画面。"
        case .region:
            guard let r = region else { return "尚未选择区域：点击预览或「框选区域」。" }
            return "区域 \(Int(r.width))×\(Int(r.height))，位于 (\(Int(r.minX)), \(Int(r.minY)))"
        }
    }

    // MARK: Device

    func refresh() {
        guard phase == .idle, !probing else { return }
        screens = Screens.list()
        if regionDisplay == nil || !screens.contains(where: { $0.id == regionDisplay }) {
            regionDisplay = screens.first(where: \.isMain)?.id ?? screens.first?.id
        }
        if let target = virtualTarget, !screens.contains(where: { $0.id == target }) {
            virtualTarget = nil
        }
        probing = true
        Task.detached {
            let result = Result { () throws -> DisplayInfo in
                let device = try USBDevice()
                defer { device.close() }
                return device.info
            }
            await MainActor.run {
                self.probing = false
                switch result {
                case .success(let info):
                    if self.banner?.kind == .warning { self.banner = nil }
                    self.show(info)
                case .failure(let error):
                    self.info = nil
                    var banner = Banner(error: error)
                    banner.kind = .warning
                    self.banner = banner
                }
            }
        }
    }

    private func show(_ info: DisplayInfo) {
        self.info = info
        brightness = Double(info.brightness)
        if !info.supportsJPEG {
            banner = Banner(text: "这版固件不支持硬件 JPEG，将以 RGB565 推流，帧率较低。建议升级固件。", kind: .warning,
                            link: ("升级指南", flashGuideURL))
        } else if !info.supportsAPIv1 {
            banner = Banner(text: "这版固件早于公开 API v1（0.15）。推流可以照常使用，建议升级固件。", kind: .warning,
                            link: ("升级指南", flashGuideURL))
        }
    }

    /// Run a settings change on the display: through the running stream, or by opening the display briefly.
    private func configure(_ job: @escaping @Sendable (USBDevice) throws -> Void) {
        let apply: (Result<DisplayInfo, Error>) -> Void = { [weak self] result in
            guard let self else { return }
            self.applyingSetting = false
            switch result {
            case .success(let info): self.info = info
            case .failure(let error): self.banner = Banner(error: error)
            }
        }
        applyingSetting = true
        if let engine {
            engine.perform(job) { result in DispatchQueue.main.async { MainActor.assumeIsolated { apply(result) } } }
            return
        }
        Task.detached {
            let result = Result { () throws -> DisplayInfo in
                let device = try USBDevice()
                defer { device.close() }
                try job(device)
                return try device.refreshInfo()
            }
            await MainActor.run { apply(result) }
        }
    }

    func setRefreshRate(_ hz: Int) {
        guard info?.configuredRefreshHz != hz else { return }
        configure { try $0.setRefreshRate(hz) }
    }

    func setIdleTimeout(seconds: Int) {
        let ms = seconds * 1000
        guard info?.idleTimeoutMs != ms else { return }
        configure { try $0.setIdleTimeout(milliseconds: ms) }
    }

    /// Restart the display so a new refresh rate takes effect (`REBOOT`; never the stock switch).
    func restartDisplay() {
        guard phase == .idle, !probing else { return }
        probing = true
        Task.detached {
            let result = Result { () throws -> DisplayInfo in
                let device = try USBDevice()
                try device.restart()
                device.close()
                Thread.sleep(forTimeInterval: 1)
                let deadline = Date().addingTimeInterval(15)
                while true {
                    do {
                        let reopened = try USBDevice()
                        defer { reopened.close() }
                        return reopened.info
                    } catch {
                        if Date() > deadline { throw error }
                        Thread.sleep(forTimeInterval: 0.3)
                    }
                }
            }
            await MainActor.run {
                self.probing = false
                switch result {
                case .success(let info):
                    self.show(info)
                    self.banner = Banner(text: "副屏已重启，刷新率 \(info.refreshHz ?? 0) Hz。", kind: .info)
                case .failure(let error):
                    self.info = nil
                    self.banner = Banner(error: error)
                }
            }
        }
    }

    func applyBrightness() {
        let value = Int(brightness.rounded())
        if let engine {
            engine.setBrightness(value)
            return
        }
        brightnessTask?.cancel()
        brightnessTask = Task.detached {
            do {
                let device = try USBDevice()
                defer { device.close() }
                try device.setBrightness(value)
            } catch {
                await MainActor.run { self.banner = Banner(error: error) }
            }
        }
    }

    // MARK: Permission

    func requestPermission() {
        if !CGRequestScreenCaptureAccess() {
            NSWorkspace.shared.open(URL(string:
                "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture")!)
            banner = Banner(text: TrofeoError.permission.localizedDescription, kind: .warning)
        }
        hasPermission = CGPreflightScreenCaptureAccess()
    }

    // MARK: Streaming

    func toggle() {
        switch phase {
        case .idle: Task { await start() }
        case .streaming, .starting: Task { await stop() }
        case .stopping: break
        }
    }

    func start() async {
        guard phase == .idle else { return }
        guard CGPreflightScreenCaptureAccess() else {
            requestPermission()
            return
        }
        let target: StreamTarget
        switch mode {
        case .virtualDisplay:
            target = virtualTarget.map { .display($0) } ?? .newVirtualDisplay
        case .region:
            guard let region else {
                banner = Banner(text: "请先框选一个区域。", kind: .warning)
                return
            }
            target = .region(region)
        }
        banner = nil
        phase = .starting
        liveStatus = "正在打开副屏…"
        stats = StreamStats()
        let settings = self.settings
        do {
            let engine = try await Task.detached { () throws -> StreamEngine in
                try StreamEngine(device: USBDevice(), settings: settings)
            }.value
            show(engine.displayInfo)
            connected = true
            engine.onDevice = { [weak self] info in MainActor.assumeIsolated { self?.info = info } }
            engine.onConnection = { [weak self] state in
                MainActor.assumeIsolated { self?.connected = state == .connected }
            }
            engine.onStats = { [weak self] stats in MainActor.assumeIsolated { self?.stats = stats } }
            engine.onPreview = { [weak self] frame in
                MainActor.assumeIsolated {
                    // The window is folded away while picking: skip the redraws and keep the main thread free.
                    guard !RegionPicker.shared.isActive else { return }
                    self?.preview = frame
                }
            }
            engine.onError = { [weak self] error in
                MainActor.assumeIsolated {
                    self?.banner = Banner(error: error)
                    Task { await self?.stop() }
                }
            }
            self.engine = engine
            try await engine.start(target)
            phase = .streaming
            let b = engine.bounds
            liveStatus = mode == .virtualDisplay && virtualTarget == nil
                ? "扩展显示器已就绪 · \(Int(b.width))×\(Int(b.height))。把窗口拖到它上面，即可显示在副屏。"
                : "正在推流 \(Int(b.width))×\(Int(b.height))，位于 (\(Int(b.minX)), \(Int(b.minY)))"
            screens = Screens.list()
        } catch {
            await engine?.stop()
            engine = nil
            phase = .idle
            liveStatus = nil
            banner = Banner(error: error)
        }
    }

    func stop() async {
        guard let engine, phase == .streaming || phase == .starting else { return }
        phase = .stopping
        liveStatus = "正在停止…"
        await engine.stop()
        self.engine = nil
        connected = true
        phase = .idle
        liveStatus = nil
        preview = nil
        screens = Screens.list()
    }

    private func settingsChanged(from old: StreamSettings) {
        defaults.set(settings.rotation, forKey: "rotation")
        defaults.set(settings.fps, forKey: "fps")
        defaults.set(settings.fit.rawValue, forKey: "fit")
        defaults.set(settings.zoom, forKey: "zoom")
        defaults.set(settings.unlimitedZoom, forKey: "unlimitedZoom")
        guard let engine, phase == .streaming, settings != old else { return }
        let next = settings
        updateTask?.cancel()
        updateTask = Task {
            try? await Task.sleep(nanoseconds: 60_000_000)
            guard !Task.isCancelled else { return }
            do {
                try await engine.update(next)
            } catch {
                banner = Banner(text: error.localizedDescription, kind: .error)
            }
        }
    }

    // MARK: Region

    /// The preview's screen, set by the view, so the selection frame can grow out of it.
    weak var previewAnchor: NSView?

    /// Fold the window away and turn the preview into a glass frame over the desktop.
    func pickRegion() {
        guard !RegionPicker.shared.isActive else { return }
        let size = logicalSize
        let start = previewAnchor.flatMap { view -> NSRect? in
            guard let window = view.window, window.isVisible else { return nil }
            return window.convertToScreen(view.convert(view.bounds, to: nil))
        }
        // The previous region, back in AppKit coordinates (origin bottom-left of the main display).
        let mainHeight = NSScreen.screens.first?.frame.height ?? 0
        let initial = region.map { NSRect(x: $0.minX, y: mainHeight - $0.maxY, width: $0.width, height: $0.height) }
        let window = previewAnchor?.window
            ?? NSApp.windows.first { $0.identifier?.rawValue.hasPrefix("main") == true && $0.isVisible }
        RegionPicker.shared.begin(aspect: CGFloat(size.width) / CGFloat(size.height), window: window, start: start,
                                  initial: initial) { [weak self] rect in
            guard let self else { return }
            if let rect { self.setRegion(rect) }
        }
    }

    func useWholeDisplay() {
        guard let screen = screens.first(where: { $0.id == regionDisplay }) else { return }
        setRegion(screen.bounds)
    }

    func setRegion(_ rect: CGRect) {
        region = rect.integral
        guard let engine, phase == .streaming, mode == .region, let region else { return }
        Task {
            do {
                try await engine.retarget(region: region)
                let b = engine.bounds
                liveStatus = "正在推流 \(Int(b.width))×\(Int(b.height))，位于 (\(Int(b.minX)), \(Int(b.minY)))"
            } catch {
                banner = Banner(text: error.localizedDescription, kind: .error)
            }
        }
    }

    private func saveRegion() {
        guard let r = region else { return }
        defaults.set([r.minX, r.minY, r.width, r.height], forKey: "region")
    }
}
