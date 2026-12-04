// Checks the encoder and placement against the Python reference (tests/test_stream.py).
import CoreGraphics
import Foundation
import TrofeoCore

var failures = 0
func check(_ condition: Bool, _ message: String) {
    if !condition {
        failures += 1
        print("FAIL: \(message)")
    }
}

let panel = DisplayInfo(firmware: "test", width: 6, height: 2, stride: 4, brightness: 70, confirmed: true)
let encoder = FrameEncoder(panel: panel)
let expected: [Int: [UInt16]] = [
    0: [0x001F, 0xF800, 0xFFFF, 0x07E0],
    90: [0xF800, 0x07E0, 0x001F, 0xFFFF],
    180: [0x07E0, 0xFFFF, 0xF800, 0x001F],
    270: [0xFFFF, 0x001F, 0x07E0, 0xF800],
]
for rotation in [0, 90, 180, 270] {
    let (w, h) = panel.logicalSize(rotation: rotation)
    var bgra = [UInt8](repeating: 0, count: w * h * 4)
    func set(_ x: Int, _ y: Int, _ r: UInt8, _ g: UInt8, _ b: UInt8) {
        let i = (y * w + x) * 4
        bgra[i] = b; bgra[i + 1] = g; bgra[i + 2] = r; bgra[i + 3] = 255
    }
    set(0, 0, 255, 0, 0)
    set(w - 1, 0, 0, 255, 0)
    set(0, h - 1, 0, 0, 255)
    set(w - 1, h - 1, 255, 255, 255)
    var native = [UInt16](repeating: 0, count: panel.stride * panel.width)
    bgra.withUnsafeBytes { src in
        native.withUnsafeMutableBytes { dst in
            encoder.encode(bgra: src.baseAddress!, width: w, height: h, rowBytes: w * 4, origin: (0, 0),
                           rotation: rotation, into: dst.baseAddress!)
        }
    }
    let s = panel.stride
    let corners = [native[0], native[1], native[(panel.width - 1) * s], native[(panel.width - 1) * s + 1]]
    check(corners == expected[rotation]!, "rotation \(rotation): \(corners.map { String($0, radix: 16) })")
    check((0..<panel.width).allSatisfy { native[$0 * s + 2] == 0 && native[$0 * s + 3] == 0 },
          "rotation \(rotation): scanout padding must stay zero")
}

// contain/cover/zoom pixel counts from RenderTests.test_contain_cover_and_zoom.
for (zoom, fit, count) in [(1.0, Fit.contain, 4), (1.0, .cover, 12), (0.5, .contain, 1), (2.0, .contain, 8)] {
    let p = placement(source: CGSize(width: 2, height: 2), canvas: (6, 2), zoom: zoom, fit: fit)
    check(p.width * p.height == count, "zoom \(zoom) \(fit): \(p.width)x\(p.height), expected \(count) pixels")
}
let wide = placement(source: CGSize(width: 960, height: 231), canvas: (1920, 462), zoom: 1, fit: .contain)
check(wide.width == 1920 && wide.height == 462 && wide.x == 0, "960x231 fills the panel")
let tall = placement(source: CGSize(width: 1000, height: 1000), canvas: (1920, 462), zoom: 1, fit: .contain)
check(tall.width == 462 && tall.x == (1920 - 462) / 2, "square source is pillarboxed")
let extreme = placement(source: CGSize(width: 2, height: 2), canvas: (1920, 462), zoom: 1e-300, fit: .contain)
check(extreme.width >= 1 && extreme.height >= 1, "extreme zoom stays drawable")

// The JPEG path rotates exactly like the RGB565 path: convert its RGBA scanout to RGB565 and compare.
for rotation in [0, 90, 180, 270] {
    let (w, h) = panel.logicalSize(rotation: rotation)
    var bgra = [UInt8](repeating: 0, count: w * h * 4)
    for i in stride(from: 0, to: bgra.count, by: 4) {
        bgra[i] = UInt8(i * 37 % 256); bgra[i + 1] = UInt8(i * 11 % 256); bgra[i + 2] = UInt8(i * 5 % 256)
    }
    var rgb565 = [UInt16](repeating: 0, count: panel.stride * panel.width)
    var converted = [UInt16](repeating: 0, count: panel.stride * panel.width)
    bgra.withUnsafeBytes { src in
        rgb565.withUnsafeMutableBytes { dst in
            encoder.encode(bgra: src.baseAddress!, width: w, height: h, rowBytes: w * 4, origin: (0, 0),
                           rotation: rotation, into: dst.baseAddress!)
        }
        let native = encoder.native(bgra: src.baseAddress!, width: w, height: h, rowBytes: w * 4, origin: (0, 0),
                                    rotation: rotation).assumingMemoryBound(to: UInt8.self)
        for i in 0..<converted.count {
            let r = UInt16(native[i * 4]), g = UInt16(native[i * 4 + 1]), b = UInt16(native[i * 4 + 2])
            converted[i] = ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)
        }
    }
    // vImage rounds to RGB565 where this check truncates: allow one step per channel.
    func near(_ a: UInt16, _ b: UInt16) -> Bool {
        let fields: [(UInt16, UInt16)] = [(11, 0x1F), (5, 0x3F), (0, 0x1F)]
        return fields.allSatisfy { field -> Bool in
            let x = Int((a >> field.0) & field.1), y = Int((b >> field.0) & field.1)
            return abs(x - y) <= 1
        }
    }
    let diff = (0..<converted.count).filter { !near(converted[$0], rgb565[$0]) }
    check(diff.isEmpty, "rotation \(rotation): JPEG scanout orientation differs from RGB565 at \(diff.prefix(3).map { "\($0): \(String(converted[$0], radix: 16)) vs \(String(rgb565[$0], radix: 16))" })")
}

// Real-size JPEG: baseline (SOF0), 4:2:0, no restart interval, at most 512 KiB.
let fullPanel = DisplayInfo(firmware: "test", width: 1920, height: 462, stride: 544, brightness: 70, confirmed: true)
func testCard(_ info: DisplayInfo, rotation: Int, index: Int) -> [UInt8] {
    let (w, h) = info.logicalSize(rotation: rotation)
    var bgra = [UInt8](repeating: 255, count: w * h * 4)
    let corner = min(w, h) / 5
    for y in 0..<h {
        for x in 0..<w {
            let i = (y * w + x) * 4
            var (r, g, b) = (UInt8(x * 255 / w), UInt8(y * 255 / h), UInt8((index * 7) % 256))
            if x < corner && y < corner { (r, g, b) = (255, 0, 0) }
            if x >= w - corner && y < corner { (r, g, b) = (0, 255, 0) }
            if x < corner && y >= h - corner { (r, g, b) = (0, 0, 255) }
            if x >= w - corner && y >= h - corner { (r, g, b) = (255, 255, 255) }
            let bar = (index * 24) % w
            if x >= bar && x <= bar + 40 { (r, g, b) = (255, 128, 0) }
            bgra[i] = b; bgra[i + 1] = g; bgra[i + 2] = r
        }
    }
    return bgra
}
func jpegFrame(_ encoder: FrameEncoder, _ bgra: [UInt8], rotation: Int, quality: Int = 85) throws -> (NSMutableData, Int) {
    let (w, h) = encoder.panel.logicalSize(rotation: rotation)
    return try bgra.withUnsafeBytes {
        try encoder.encodeJPEG(bgra: $0.baseAddress!, width: w, height: h, rowBytes: w * 4, origin: (0, 0),
                               rotation: rotation, quality: quality)
    }
}
do {
    let fullEncoder = FrameEncoder(panel: fullPanel)
    let start = Date()
    let (payload, length) = try jpegFrame(fullEncoder, testCard(fullPanel, rotation: 180, index: 0), rotation: 180)
    let ms = Date().timeIntervalSince(start) * 1000
    let bytes = [UInt8](Data(bytes: payload.bytes, count: length))
    func has(_ marker: UInt8) -> Bool { zip(bytes, bytes.dropFirst()).contains { $0 == 0xFF && $1 == marker } }
    check(payload.length % 512 == 0 && payload.length >= length, "JPEG payload must be padded to 512 bytes")
    check(bytes.starts(with: [0xFF, 0xD8]) && bytes.suffix(2) == [0xFF, 0xD9], "JPEG must be complete")
    check(has(0xC0) && !has(0xC2) && !has(0xDD), "JPEG must be baseline without restart interval")
    if let sof = (0..<(bytes.count - 1)).first(where: { bytes[$0] == 0xFF && bytes[$0 + 1] == 0xC0 }) {
        check(bytes[sof + 5...sof + 8] == [0x07, 0x80, 0x02, 0x20], "JPEG must be 544x1920")
        check(bytes[sof + 11] == 0x22, "JPEG luma sampling must be 2x2 (4:2:0)")
    }
    print(String(format: "JPEG 544x1920: %d bytes, encoded in %.1f ms", length, ms))
    // Noise does not fit at quality 90: the encoder must step down instead of failing.
    var noise = [UInt8](repeating: 0, count: 1920 * 462 * 4)
    var seed: UInt32 = 1
    for i in noise.indices { seed = seed &* 1_103_515_245 &+ 12345; noise[i] = UInt8(truncatingIfNeeded: seed >> 16) }
    let (_, noisy) = try jpegFrame(fullEncoder, noise, rotation: 180, quality: 90)
    check(noisy <= TDOF.maxJPEGBytes, "busy JPEG must shrink to 512 KiB")
} catch {
    check(false, "JPEG: \(error.localizedDescription)")
}

// TDOF constants against trofeo-display's Python implementation, when the repository is next to this one.
let reference = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
    .appendingPathComponent("../../../../trofeo-display/host/trofeo/open_protocol.py").standardizedFileURL
if let python = try? String(contentsOf: reference, encoding: .utf8) {
    func value(_ name: String) -> Int? {
        let pattern = "(?m)^\(name) = (0x[0-9A-Fa-f_]+|[0-9_]+)"
        guard let match = python.range(of: pattern, options: .regularExpression) else { return nil }
        let text = python[match].split(separator: "=")[1].trimmingCharacters(in: .whitespaces).replacingOccurrences(of: "_", with: "")
        return text.hasPrefix("0x") ? Int(text.dropFirst(2), radix: 16) : Int(text)
    }
    let pairs: [(String, Int)] = [
        ("OPEN_VID", TDOF.vendorID), ("OPEN_PID", TDOF.productID),
        ("CMD_PING", Int(TDOF.ping)), ("CMD_INFO", Int(TDOF.info)), ("CMD_SET_BRIGHTNESS", Int(TDOF.brightness)),
        ("CMD_GET_CONFIG", Int(TDOF.getConfig)), ("CMD_SET_CONFIG", Int(TDOF.setConfig)),
        ("CMD_FRAME_RAW", Int(TDOF.frameRaw)), ("CMD_FRAME_JPEG", Int(TDOF.frameJPEG)), ("CMD_REBOOT", Int(TDOF.reboot)),
        ("FRAME_FLAG_VSYNC", Int(TDOF.flagVsync)), ("FRAME_FLAG_HOLD", Int(TDOF.flagHold)),
        ("CONFIG_FLAG_PERSIST", Int(TDOF.flagPersist)),
        ("CAP_FRAME_JPEG", Int(TDOF.capFrameJPEG)), ("CAP_CONFIG", Int(TDOF.capConfig)), ("CAP_API_V1", Int(TDOF.capAPIv1)),
        ("CONFIG_KEY_REFRESH_MODE", Int(TDOF.keyRefreshMode)), ("CONFIG_KEY_IDLE_TIMEOUT_MS", Int(TDOF.keyIdleTimeout)),
        ("CONFIG_KEY_IN_PACKET", Int(TDOF.keyInPacket)), ("DEFAULT_IN_PACKET", Int(TDOF.inPacket)),
        ("MAX_IDLE_TIMEOUT_MS", TDOF.maxIdleTimeoutMs), ("VENDOR_USB_DIAG", Int(TDOF.vendorReattach)),
    ]
    for (name, swift) in pairs {
        check(value(name) == swift, "\(name): Python \(value(name).map { String($0) } ?? "missing"), Swift \(swift)")
    }
    check(python.contains("REFRESH_MODES = {48: 0, 55: 1, 60: 2}") && TDOF.refreshModes == [48: 0, 55: 1, 60: 2],
          "REFRESH_MODES differ")
    check(python.contains("MAX_JPEG_BYTES = 512 * 1024") && TDOF.maxJPEGBytes == 512 * 1024, "MAX_JPEG_BYTES differ")
    print("TDOF constants match \(reference.path)")
}

// `trofeo-selftest --usb`: stream test cards to a connected panel through IOUSBHost and count real flips.
// `trofeo-selftest --jpeg-out FILE`: show one JPEG test card (held) and save it for readback comparison.
let arguments = CommandLine.arguments
if arguments.contains("--usb") || arguments.contains("--jpeg-out") {
    do {
        let device = try USBDevice()
        defer { device.close() }
        let info = device.info
        print("USB INFO: \(info.firmware), \(info.width)x\(info.height), stride \(info.stride), "
              + "backlight \(info.brightness)%, caps 0x\(String(info.capabilities, radix: 16)), "
              + "high speed \(info.highSpeed.map { "\($0)" } ?? "?"), refresh \(info.refreshHz ?? 0) Hz, "
              + "idle \(info.idleTimeoutMs ?? -1) ms, recoveries \(device.recoveries)")
        let usbEncoder = FrameEncoder(panel: info)
        if let index = arguments.firstIndex(of: "--jpeg-out"), index + 1 < arguments.count {
            let (payload, length) = try jpegFrame(usbEncoder, testCard(info, rotation: 180, index: 5), rotation: 180)
            try device.send(jpeg: payload, length: length, hold: true)
            try Data(bytes: payload.bytes, count: length).write(to: URL(fileURLWithPath: arguments[index + 1]))
            print("JPEG test card shown and saved to \(arguments[index + 1])")
        }
        if arguments.contains("--usb") {
            let cards = try (0..<24).map { try jpegFrame(usbEncoder, testCard(info, rotation: 180, index: $0), rotation: 180) }
            let before = try device.scanoutCount()
            let start = Date()
            var sent = 0
            while Date().timeIntervalSince(start) < 6 {
                let (payload, length) = cards[sent % cards.count]
                try device.send(jpeg: payload, length: length, hold: true)
                sent += 1
            }
            let elapsed = Date().timeIntervalSince(start)
            Thread.sleep(forTimeInterval: 0.1)
            let flips = Int(try device.scanoutCount() &- before)
            print(String(format: "USB JPEG: %d sent, %d flipped in %.2f s (%.1f FPS)", sent, flips, elapsed,
                         Double(flips) / elapsed))
            check(flips >= sent * 95 / 100, "panel flipped \(flips) of \(sent) JPEG frames")

            let frame = device.makeFrameBuffer()
            let card = testCard(info, rotation: 180, index: 1)
            card.withUnsafeBytes {
                usbEncoder.encode(bgra: $0.baseAddress!, width: 1920, height: 462, rowBytes: 1920 * 4, origin: (0, 0),
                                  rotation: 180, into: frame.mutableBytes)
            }
            let t0 = Date()
            for _ in 0..<30 { try device.send(frame: frame, hold: true) }
            print(String(format: "USB RGB565: %.1f FPS", 30 / Date().timeIntervalSince(t0)))
            try device.send(frame: frame, hold: false)
        }
    } catch {
        failures += 1
        print("FAIL: USB: \(error.localizedDescription)")
    }
}

// `trofeo-selftest --engine`: the real StreamEngine on a new (static) virtual display.
//   1. a still picture stays on the panel for 12 s (every frame carries HOLD)
//   2. after an EP0 re-attach (a simulated unplug) the engine reconnects and shows the picture again
//   3. after stop, the panel returns to its status page within the idle timeout
if arguments.contains("--engine") {
    func wait(_ seconds: TimeInterval, until done: () -> Bool = { false }) {
        let deadline = Date().addingTimeInterval(seconds)
        while Date() < deadline && !done() { RunLoop.main.run(until: Date().addingTimeInterval(0.05)) }
    }
    func run<T>(_ work: @escaping @Sendable () async throws -> T) throws -> T {
        var result: Result<T, Error>?
        Task { @MainActor in
            do { result = .success(try await work()) } catch { result = .failure(error) }
        }
        wait(60) { result != nil }
        return try result!.get()
    }
    /// Mean luma difference between two VYUY scanouts.
    func lumaError(_ a: Data, _ b: Data) -> Double {
        guard a.count == b.count, !a.isEmpty else { return .infinity }
        var total = 0, count = 0
        a.withUnsafeBytes { x in
            b.withUnsafeBytes { y in
                for i in stride(from: 1, to: a.count, by: 2) {
                    total += abs(Int(x[i]) - Int(y[i])); count += 1
                }
            }
        }
        return Double(total) / Double(count)
    }
    func scanout(_ device: USBDevice) throws -> Data {
        let register = try device.readMemory(address: 0xD050_01E0, length: 4)
        let address = register.withUnsafeBytes { UInt32(littleEndian: $0.loadUnaligned(as: UInt32.self)) }
        return try device.readMemory(address: address, length: device.info.frameBytes)
    }
    final class Box: @unchecked Sendable { var value: Data? }

    do {
        guard CGPreflightScreenCaptureAccess() else { throw TrofeoError.permission }
        let device = try USBDevice()
        let idle = TimeInterval(device.info.idleTimeoutMs ?? 5000) / 1000
        let engine = try StreamEngine(device: device, settings: StreamSettings())
        var frames = 0
        var events: [String] = []
        let started = Date()
        engine.onStats = { frames = $0.frames }
        engine.onConnection = { events.append(String(format: "%.1fs %@", Date().timeIntervalSince(started),
                                                     $0 == .connected ? "connected" : "reconnecting")) }
        engine.onError = { events.append("error: \($0.localizedDescription)") }
        try run { try await engine.start(.newVirtualDisplay) }
        wait(2)
        // No frames for 12 s, longer than the idle timeout: only HOLD keeps the picture on the panel.
        engine.capturePaused = true
        wait(0.5)
        let early = frames
        wait(12)
        let held = Box()
        var done = false
        engine.perform({ held.value = try scanout($0) }, completion: { _ in done = true })
        wait(30) { done }
        print("ENGINE still: \(frames - early) frames sent during 12 s of a still desktop")
        check(frames == early, "the still phase must send nothing")

        let before = Data(held.value ?? Data())
        engine.perform({ device in _ = device.requestReattach() }, completion: { _ in })
        wait(25) { events.contains { $0.hasSuffix("connected") && !$0.hasSuffix("reconnecting") } }
        wait(3)
        let after = Box()
        done = false
        engine.perform({ after.value = try scanout($0) }, completion: { _ in done = true })
        wait(30) { done }
        print("ENGINE events: \(events)")

        try run { await engine.stop() }
        wait(idle + 2.5)
        let status = try { () throws -> Data in
            let probe = try USBDevice()
            defer { probe.close() }
            return try scanout(probe)
        }()
        let afterReconnect = lumaError(before, after.value ?? Data())
        let released = lumaError(before, status)
        print(String(format: "ENGINE luma error: held vs after reconnect %.2f, held vs after stop %.2f",
                     afterReconnect, released))
        check(!before.isEmpty && lumaError(before, before) == 0, "engine readback while streaming")
        check(events.contains { $0.hasSuffix("reconnecting") } && events.contains { $0.hasSuffix(" connected") },
              "engine must report the drop and the reconnect")
        check(afterReconnect <= 2, "after reconnecting, the panel must show the stream again")
        check(released > 10, "after stop, the panel must return to its status page")
    } catch {
        failures += 1
        print("FAIL: engine: \(error.localizedDescription)")
    }
}

// `trofeo-selftest --settings`: change the idle timeout and the refresh rate (with a restart), then restore both.
if arguments.contains("--settings") {
    func reopen() throws -> USBDevice {
        let deadline = Date().addingTimeInterval(20)
        Thread.sleep(forTimeInterval: 1)
        while true {
            do { return try USBDevice() } catch {
                if Date() > deadline { throw error }
                Thread.sleep(forTimeInterval: 0.3)
            }
        }
    }
    func restart(_ device: USBDevice) throws -> USBDevice {
        try device.restart()
        device.close()
        return try reopen()
    }
    do {
        var device = try USBDevice()
        let original = (refresh: device.info.refreshHz ?? 48, idle: device.info.idleTimeoutMs ?? 5000)
        try device.setIdleTimeout(milliseconds: 10_000)
        check(try device.refreshInfo().idleTimeoutMs == 10_000, "idle timeout must read back 10 s")
        try device.setIdleTimeout(milliseconds: original.idle)
        let target = original.refresh == 55 ? 48 : 55
        let needsRestart = try device.setRefreshRate(target)
        let pending = try device.refreshInfo()
        check(needsRestart && pending.refreshPending && pending.configuredRefreshHz == target,
              "refresh change must wait for a restart")
        let started = Date()
        device = try restart(device)
        print(String(format: "SETTINGS restart took %.1f s, now %d Hz", Date().timeIntervalSince(started),
                     device.info.refreshHz ?? 0))
        check(device.info.refreshHz == target && !device.info.refreshPending, "refresh rate must apply after restart")
        check(device.info.idleTimeoutMs == original.idle, "idle timeout must survive the restart")
        try device.setRefreshRate(original.refresh)
        device = try restart(device)
        check(device.info.refreshHz == original.refresh, "refresh rate must be restored")
        print("SETTINGS restored: \(device.info.refreshHz ?? 0) Hz, idle \(device.info.idleTimeoutMs ?? 0) ms")
        device.close()
    } catch {
        failures += 1
        print("FAIL: settings: \(error.localizedDescription)")
    }
}

print(failures == 0 ? "trofeo-selftest: all checks passed" : "trofeo-selftest: \(failures) failure(s)")
exit(failures == 0 ? 0 : 1)
