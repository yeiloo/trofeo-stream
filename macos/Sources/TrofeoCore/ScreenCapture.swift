import CoreMedia
import Foundation
import ScreenCaptureKit

/// A continuous ScreenCaptureKit stream of one display, cropped and scaled by the GPU.
final class ScreenCapture: NSObject, SCStreamOutput, SCStreamDelegate {
    private let queue: DispatchQueue
    private let onFrame: (CVPixelBuffer) -> Void
    private let onStop: (Error) -> Void
    private let config = SCStreamConfiguration()
    private var stream: SCStream?
    let displayID: CGDirectDisplayID

    init(displayID: CGDirectDisplayID, queue: DispatchQueue, onFrame: @escaping (CVPixelBuffer) -> Void,
         onStop: @escaping (Error) -> Void) {
        self.displayID = displayID
        self.queue = queue
        self.onFrame = onFrame
        self.onStop = onStop
        super.init()
        config.pixelFormat = kCVPixelFormatType_32BGRA
        config.colorSpaceName = CGColorSpace.sRGB
        config.queueDepth = 3
        config.showsCursor = true
        config.scalesToFit = true
        config.preservesAspectRatio = false
    }

    private func configure(crop: CGRect, width: Int, height: Int, fps: Double) {
        config.sourceRect = crop
        config.width = max(1, width)
        config.height = max(1, height)
        config.minimumFrameInterval = CMTime(seconds: 1 / max(1, fps), preferredTimescale: 600)
    }

    func start(crop: CGRect, width: Int, height: Int, fps: Double) async throws {
        guard CGPreflightScreenCaptureAccess() else { throw TrofeoError.permission }
        var display: SCDisplay?
        var content: SCShareableContent?
        // A display created a moment ago can take a little while to show up.
        for _ in 0..<30 {
            content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
            display = content?.displays.first { $0.displayID == displayID }
            if display != nil { break }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        guard let display, let content else { throw TrofeoError.capture("ScreenCaptureKit 找不到显示器 \(displayID)。") }
        // Leave our own windows out so the preview never feeds back into the stream.
        let ourselves = content.applications.filter { $0.processID == ProcessInfo.processInfo.processIdentifier }
        let filter = SCContentFilter(display: display, excludingApplications: ourselves, exceptingWindows: [])
        configure(crop: crop, width: width, height: height, fps: fps)
        let stream = SCStream(filter: filter, configuration: config, delegate: self)
        try stream.addStreamOutput(self, type: .screen, sampleHandlerQueue: queue)
        do {
            try await stream.startCapture()
        } catch {
            throw CGPreflightScreenCaptureAccess() ? TrofeoError.capture(error.localizedDescription) : TrofeoError.permission
        }
        self.stream = stream
    }

    func update(crop: CGRect, width: Int, height: Int, fps: Double) async throws {
        configure(crop: crop, width: width, height: height, fps: fps)
        try await stream?.updateConfiguration(config)
    }

    func stop() async {
        guard let stream else { return }
        self.stream = nil
        try? await stream.stopCapture()
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, sampleBuffer.isValid,
              let attachments = CMSampleBufferGetSampleAttachmentsArray(sampleBuffer, createIfNecessary: false)
                as? [[SCStreamFrameInfo: Any]],
              let raw = attachments.first?[.status] as? Int,
              SCFrameStatus(rawValue: raw) == .complete,
              let pixels = sampleBuffer.imageBuffer
        else { return }
        onFrame(pixels)
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        onStop(TrofeoError.capture(error.localizedDescription))
    }
}
