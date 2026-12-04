import Foundation
import IOKit
import IOUSBHost

/// TDOF public API v1 over IOUSBHost: no libusb, no kernel extension.
///
/// Opening follows trofeo-display's `OpenTrofeoDevice.open`: the first command (setting the Bulk IN packet
/// limit to 64) proves that Bulk OUT and IN work. If it fails, the device is asked over EP0 to re-attach and
/// opened again, at most twice.
public final class USBDevice {
    public private(set) var info: DisplayInfo
    /// Times opening needed the EP0 re-attach fallback.
    public private(set) var recoveries = 0
    private let link: Link

    public init() throws {
        try Self.checkStockFirmware()
        var retries = ProcessInfo.processInfo.environment["TROFEO_NO_USB_RECOVERY"] == nil ? 2 : 0
        var recoveries = 0
        var opened: Link?
        while opened == nil {
            let link = try Link.open()
            do {
                try link.setConfig(key: TDOF.keyInPacket, value: TDOF.inPacket, persist: false)
                opened = link
            } catch {
                guard retries > 0, link.requestReattach() else {
                    link.close()
                    throw Link.map(error)
                }
                retries -= 1
                recoveries += 1
                link.close()
                try Link.waitForReattach()
            }
        }
        let link = opened!
        self.link = link
        self.recoveries = recoveries
        info = DisplayInfo(firmware: "", width: 0, height: 0, stride: 0, brightness: 0, confirmed: false)
        do {
            info = try readInfo()
        } catch {
            link.close()
            throw Link.map(error)
        }
    }

    deinit {
        link.close()
    }

    public func close() {
        link.close()
    }

    /// A DMA-friendly buffer sized for one RGB565 frame, zero filled.
    public func makeFrameBuffer() -> NSMutableData {
        link.makeBuffer(info.frameBytes)
    }

    // MARK: Frames

    public func send(frame: NSMutableData, hold: Bool) throws {
        guard frame.length == info.frameBytes else { throw TrofeoError.device("帧长度与副屏扫描缓冲不符。") }
        let reply = try link.command(TDOF.frameRaw, flags: TDOF.flagVsync | (hold ? TDOF.flagHold : 0),
                                     payload: frame)
        guard reply.values.0 == UInt32(frame.length) else {
            throw TrofeoError.usb("副屏只收到 \(reply.values.0) 字节。")
        }
    }

    /// Submit a native 544×1920 baseline JPEG. `payload` holds the JPEG followed by zero padding to a multiple
    /// of 512 bytes; `length` is the JPEG's own size.
    public func send(jpeg payload: NSMutableData, length: Int, hold: Bool) throws {
        guard length >= 4, length <= TDOF.maxJPEGBytes, payload.length % 512 == 0, payload.length >= length else {
            throw TrofeoError.device("JPEG 帧大小无效（\(length) 字节）。")
        }
        try link.command(TDOF.frameJPEG, flags: TDOF.flagVsync | (hold ? TDOF.flagHold : 0),
                         arg: UInt32(length), payload: payload)
    }

    /// Frames the panel has actually flipped to since boot (`PING.val3`).
    public func scanoutCount() throws -> UInt32 {
        let token: UInt32 = 0x1234_5678
        let reply = try link.command(TDOF.ping, arg: token)
        guard reply.values.0 == token ^ 0xA5A5_5A5A else { throw TrofeoError.usb("PING 回显不符。") }
        return reply.values.3
    }

    // MARK: Diagnostics (trofeo-selftest only: not part of public API v1)

    /// Ask the display over EP0 to drop off the bus and re-attach, as if it had been unplugged.
    @discardableResult
    public func requestReattach() -> Bool { link.requestReattach() }

    /// `READ_MEM`: read the scanout address register (0xD05001E0) or a scanout buffer.
    public func readMemory(address: UInt32, length: Int) throws -> Data {
        let reply = try link.command(0x0020, arg: address, arg1: UInt32(length))
        let padded = (length + 511) & ~511
        guard reply.values.0 == UInt32(length), reply.values.1 == UInt32(padded), reply.values.2 == address else {
            throw TrofeoError.device("READ_MEM 回应无效。")
        }
        return try link.readBulk(padded).prefix(length)
    }

    // MARK: Settings

    public func setBrightness(_ value: Int) throws {
        try link.command(TDOF.brightness, arg: UInt32(max(0, min(100, value))))
        info.brightness = value
    }

    /// Save the refresh rate on the display. Returns true when it applies only after a restart.
    @discardableResult
    public func setRefreshRate(_ hz: Int) throws -> Bool {
        guard let mode = TDOF.refreshModes[hz] else { throw TrofeoError.invalid("刷新率只能是 48、55 或 60 Hz。") }
        let restart = try link.setConfig(key: TDOF.keyRefreshMode, value: mode, persist: true)
        info.configuredRefreshHz = hz
        return restart
    }

    public func setIdleTimeout(milliseconds: Int) throws {
        guard (0...TDOF.maxIdleTimeoutMs).contains(milliseconds) else {
            throw TrofeoError.invalid("待机超时需在 0–3600 秒之间。")
        }
        try link.setConfig(key: TDOF.keyIdleTimeout, value: UInt32(milliseconds), persist: true)
        info.idleTimeoutMs = milliseconds
    }

    /// Restart the open firmware (`REBOOT`; never the stock switch). The device leaves the bus: close this
    /// handle and open a new one.
    public func restart() throws {
        try link.command(TDOF.reboot)
    }

    @discardableResult
    public func refreshInfo() throws -> DisplayInfo {
        info = try readInfo()
        return info
    }

    private func readInfo() throws -> DisplayInfo {
        let reply = try link.command(TDOF.info)
        let v = reply.values
        let width = Int(v.0 >> 16), height = Int(v.0 & 0xFFFF), size = Int(v.3)
        let stride = size / (TDOF.scanRows * 2)
        guard width == TDOF.scanRows, height == 462, TDOF.scanWidths.contains(stride), size == stride * width * 2 else {
            throw TrofeoError.device("不支持的面板或帧布局（\(width)×\(height)，\(size) 字节）。")
        }
        var info = DisplayInfo(firmware: reply.text, width: width, height: height, stride: stride,
                               brightness: Int(v.1 >> 16), confirmed: (v.2 & 0xFFFF) != 0,
                               capabilities: reply.capabilities)
        info.highSpeed = link.highSpeed
        if info.capabilities & TDOF.capConfig != 0 {
            let c = try link.command(TDOF.getConfig).values
            let hz = Dictionary(uniqueKeysWithValues: TDOF.refreshModes.map { ($1, $0) })
            info.refreshHz = Int(c.0 >> 16)
            info.configuredRefreshHz = hz[(c.0 >> 8) & 0xFF]
            info.brightness = Int(c.1 & 0xFFFF)
            info.idleTimeoutMs = Int(c.2)
            info.confirmed = info.confirmed || c.3 & 0x1 != 0
            info.bootTrusted = c.3 & 0x2 != 0
        }
        return info
    }

    // MARK: Discovery

    private static func checkStockFirmware() throws {
        let open = Link.services(Link.deviceMatching(TDOF.productID))
        let stock = Link.services(Link.deviceMatching(TDOF.stockProductID))
        defer { (open + stock).forEach { IOObjectRelease($0) } }
        if open.isEmpty && !stock.isEmpty { throw TrofeoError.stockFirmware }
    }

    /// True while a display running the open firmware is enumerated.
    public static var isPresent: Bool {
        let found = Link.services(Link.deviceMatching(TDOF.productID))
        found.forEach { IOObjectRelease($0) }
        return !found.isEmpty
    }
}

/// One claimed interface with its pipes. All commands are serialised by `lock`.
private final class Link {
    let interface: IOUSBHostInterface
    let highSpeed: Bool?
    private let outPipe: IOUSBHostPipe
    private let inPipe: IOUSBHostPipe
    private let header: NSMutableData
    private let reply: NSMutableData
    private var sequence: UInt32 = 0
    private let lock = NSLock()
    private var closed = false

    private init(interface: IOUSBHostInterface, highSpeed: Bool?) throws {
        self.interface = interface
        self.highSpeed = highSpeed
        outPipe = try interface.copyPipe(withAddress: Int(TDOF.endpointOut))
        inPipe = try interface.copyPipe(withAddress: Int(TDOF.endpointIn))
        // ioData buffers come back at full length and refuse length changes.
        header = try interface.ioData(withCapacity: 512)
        reply = try interface.ioData(withCapacity: 64)
    }

    static func open() throws -> Link {
        let service = try interfaceService()
        defer { IOObjectRelease(service) }
        let interface: IOUSBHostInterface
        do {
            interface = try IOUSBHostInterface(__ioService: service, options: [], queue: nil, interestHandler: nil)
        } catch {
            // The interface exists but cannot be opened: another process (libusb, HomeBoardnext…) holds it.
            let mapped = map(error)
            if case .usb = mapped as? TrofeoError { throw TrofeoError.busy }
            throw mapped
        }
        do {
            return try Link(interface: interface, highSpeed: highSpeed(of: service))
        } catch {
            interface.destroy()
            throw map(error)
        }
    }

    /// Whether the device negotiated USB high speed, from its registry entry (nil: unknown).
    ///
    /// `UsbLinkSpeed` is the link rate in bit/s (480 000 000 at high speed). Older systems only publish `USBSpeed`,
    /// an IOUSBHostFamily enum (1 full, 2 low, 3 high, 4+ super).
    private static func highSpeed(of service: io_service_t) -> Bool? {
        func property(_ key: String) -> NSNumber? {
            IORegistryEntrySearchCFProperty(service, kIOServicePlane, key as CFString, nil,
                                            IOOptionBits(kIORegistryIterateRecursively | kIORegistryIterateParents))
                as? NSNumber
        }
        if let rate = property("UsbLinkSpeed") { return rate.int64Value >= 480_000_000 }
        return property("USBSpeed").map { $0.intValue >= 3 }
    }

    func close() {
        lock.withLock {
            guard !closed else { return }
            closed = true
            interface.destroy()
        }
    }

    func makeBuffer(_ length: Int) -> NSMutableData {
        let data = (try? interface.ioData(withCapacity: length)) ?? NSMutableData(length: length)!
        memset(data.mutableBytes, 0, length)
        return data
    }

    @discardableResult
    func setConfig(key: UInt32, value: UInt32, persist: Bool) throws -> Bool {
        let reply = try command(TDOF.setConfig, flags: persist ? TDOF.flagPersist : 0, arg: key, arg1: value)
        return reply.values.2 != 0
    }

    struct Reply {
        var values: (UInt32, UInt32, UInt32, UInt32)
        var text: String
        var capabilities: UInt32
    }

    @discardableResult
    func command(_ opcode: UInt16, flags: UInt16 = 0, arg: UInt32 = 0, arg1: UInt32 = 0,
                 payload: NSMutableData? = nil) throws -> Reply {
        lock.lock()
        defer { lock.unlock() }
        guard !closed else { throw TrofeoError.notFound(0) }
        sequence &+= 1
        let bytes = header.mutableBytes
        memset(bytes, 0, 512)
        "TDOF".utf8.enumerated().forEach { bytes.storeBytes(of: $0.element, toByteOffset: $0.offset, as: UInt8.self) }
        bytes.storeBytes(of: opcode.littleEndian, toByteOffset: 4, as: UInt16.self)
        bytes.storeBytes(of: flags.littleEndian, toByteOffset: 6, as: UInt16.self)
        bytes.storeBytes(of: sequence.littleEndian, toByteOffset: 8, as: UInt32.self)
        bytes.storeBytes(of: UInt32(payload?.length ?? 0).littleEndian, toByteOffset: 12, as: UInt32.self)
        bytes.storeBytes(of: arg.littleEndian, toByteOffset: 16, as: UInt32.self)
        bytes.storeBytes(of: arg1.littleEndian, toByteOffset: 20, as: UInt32.self)
        try write(header)
        if let payload, payload.length > 0 {
            try write(payload)
        }

        var received = 0
        do {
            try inPipe.__sendIORequest(with: reply, bytesTransferred: &received, completionTimeout: 5)
        } catch {
            throw Self.map(error)
        }
        guard received == 64 else { throw TrofeoError.usb("TDOF 回应过短（\(received) 字节）。") }
        let r = UnsafeRawBufferPointer(start: reply.bytes, count: 64)
        func u16(_ o: Int) -> UInt16 { UInt16(littleEndian: r.loadUnaligned(fromByteOffset: o, as: UInt16.self)) }
        func u32(_ o: Int) -> UInt32 { UInt32(littleEndian: r.loadUnaligned(fromByteOffset: o, as: UInt32.self)) }
        guard Array(r[0..<4]) == Array("TDOR".utf8), u16(4) == opcode, u32(8) == sequence else {
            throw TrofeoError.usb(String(format: "命令 0x%04X 的回应不匹配。", opcode))
        }
        let status = u16(6)
        guard status == 0 else {
            // The firmware rejected the command; the link itself is fine.
            throw TrofeoError.device(String(format: "副屏拒绝了命令 0x%04X（状态 %d，详情 %d）。", opcode, status, u32(12)))
        }
        let textBytes = r[28..<44].prefix { $0 != 0 }
        return Reply(values: (u32(12), u32(16), u32(20), u32(24)), text: String(decoding: textBytes, as: UTF8.self),
                     capabilities: u32(44))
    }

    private func write(_ data: NSMutableData) throws {
        var sent = 0
        do {
            try outPipe.__sendIORequest(with: data, bytesTransferred: &sent, completionTimeout: 5)
        } catch {
            throw Self.map(error)
        }
        guard sent == data.length else { throw TrofeoError.usb("USB 写入不完整（\(sent)/\(data.length) 字节）。") }
    }

    /// Read `length` bytes from Bulk IN in packets of `TDOF.inPacket` bytes (each short packet ends a transfer).
    func readBulk(_ length: Int) throws -> Data {
        lock.lock()
        defer { lock.unlock() }
        let packet = Int(TDOF.inPacket)
        let buffer = try interface.ioData(withCapacity: packet)
        var out = Data(capacity: length)
        while out.count < length {
            var received = 0
            do {
                try inPipe.__sendIORequest(with: buffer, bytesTransferred: &received, completionTimeout: 5)
            } catch {
                throw Self.map(error)
            }
            guard received > 0 else { throw TrofeoError.usb("读回中断。") }
            out.append(Data(bytes: buffer.bytes, count: min(received, length - out.count)))
        }
        return out
    }

    // MARK: Recovery

    /// Ask the device over EP0 to drop off the bus and re-attach (vendor request 0x54, firmware 0.14+).
    /// False when the request fails, for example on older firmware.
    func requestReattach() -> Bool {
        var request = IOUSBDeviceRequest()
        request.bmRequestType = 0xC0
        request.bRequest = TDOF.vendorReattach
        request.wValue = 1
        request.wIndex = 0xFFFF  // keep the current USB init variant
        request.wLength = 64
        guard let data = try? interface.ioData(withCapacity: 64) else { return false }
        var transferred = 0
        do {
            try interface.__send(request, data: data, bytesTransferred: &transferred, completionTimeout: 1)
            return true
        } catch {
            return false
        }
    }

    /// Wait for the device to leave the bus (best effort), then for it to enumerate again.
    static func waitForReattach(timeout: TimeInterval = TDOF.reattachWait) throws {
        let goneBy = Date().addingTimeInterval(2)
        while USBDevice.isPresent && Date() < goneBy {
            Thread.sleep(forTimeInterval: 0.05)
        }
        let deadline = Date().addingTimeInterval(timeout)
        while !USBDevice.isPresent {
            guard Date() < deadline else { throw TrofeoError.notFound(0) }
            Thread.sleep(forTimeInterval: 0.1)
        }
    }

    // MARK: Discovery

    static func services(_ matching: CFMutableDictionary) -> [io_service_t] {
        var iterator: io_iterator_t = 0
        guard IOServiceGetMatchingServices(kIOMainPortDefault, matching, &iterator) == KERN_SUCCESS else { return [] }
        defer { IOObjectRelease(iterator) }
        var found: [io_service_t] = []
        while case let service = IOIteratorNext(iterator), service != 0 {
            found.append(service)
        }
        return found
    }

    static func deviceMatching(_ productID: Int) -> CFMutableDictionary {
        IOUSBHostDevice.__createMatchingDictionary(
            withVendorID: TDOF.vendorID as NSNumber, productID: productID as NSNumber, bcdDevice: nil,
            deviceClass: nil, deviceSubclass: nil, deviceProtocol: nil, speed: nil, productIDArray: nil
        ).takeRetainedValue()
    }

    private static func interfaceMatching() -> CFMutableDictionary {
        IOUSBHostInterface.__createMatchingDictionary(
            withVendorID: TDOF.vendorID as NSNumber, productID: TDOF.productID as NSNumber, bcdDevice: nil,
            interfaceNumber: 0, configurationValue: 1, interfaceClass: nil, interfaceSubclass: nil,
            interfaceProtocol: nil, speed: nil, productIDArray: nil
        ).takeRetainedValue()
    }

    private static func interfaceService() throws -> io_service_t {
        var found = services(interfaceMatching())
        if found.isEmpty {
            // The device enumerated but nobody selected configuration 1 yet.
            let devices = services(deviceMatching(TDOF.productID))
            defer { devices.forEach { IOObjectRelease($0) } }
            guard devices.count == 1 else { throw TrofeoError.notFound(devices.count) }
            do {
                let device = try IOUSBHostDevice(__ioService: devices[0], options: [], queue: nil, interestHandler: nil)
                defer { device.destroy() }
                try device.__configure(withValue: 1, matchInterfaces: true)
            } catch {
                throw map(error)
            }
            for _ in 0..<20 where found.isEmpty {
                Thread.sleep(forTimeInterval: 0.1)
                found = services(interfaceMatching())
            }
        }
        guard found.count == 1 else {
            found.forEach { IOObjectRelease($0) }
            throw TrofeoError.notFound(found.count)
        }
        return found[0]
    }

    static func map(_ error: Error) -> Error {
        if error is TrofeoError { return error }
        let code = Int32(truncatingIfNeeded: (error as NSError).code)
        switch code {
        case kIOReturnExclusiveAccess, kIOReturnNotPermitted, kIOReturnBusy:
            return TrofeoError.busy
        case kIOReturnNoDevice, kIOReturnNotResponding, kIOReturnNotAttached, kIOReturnOffline:
            return TrofeoError.notFound(0)
        case kIOReturnTimeout, kIOReturnAborted:
            return TrofeoError.usb("副屏响应超时。")
        default:
            return TrofeoError.usb((error as NSError).localizedDescription)
        }
    }
}

extension TrofeoError {
    /// The USB link failed (unplugged, re-attached, timed out); reopening the display may recover.
    public var isLinkFailure: Bool {
        switch self {
        case .notFound, .usb: return true
        default: return false
        }
    }
}
