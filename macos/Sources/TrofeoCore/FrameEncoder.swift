import Accelerate
import CoreVideo
import Foundation
import StbJPEG

/// Converts BGRA frames to the panel's native portrait scanout: RGB565 for `FRAME_RAW`, or an RGBA image
/// (rotated the same way, left-aligned on a black stride-wide canvas) for `FRAME_JPEG`.
public final class FrameEncoder {
    public let panel: DisplayInfo
    private var canvas: UnsafeMutableRawPointer
    private let canvasBytes: Int
    private lazy var canvas32 = UnsafeMutableRawPointer.allocate(byteCount: panel.width * panel.height * 4,
                                                                 alignment: 64)
    private lazy var native32: UnsafeMutableRawPointer = {
        let bytes = panel.stride * panel.width * 4
        let buffer = UnsafeMutableRawPointer.allocate(byteCount: bytes, alignment: 64)
        buffer.initializeMemory(as: UInt8.self, repeating: 0, count: bytes)  // padding columns stay black
        return buffer
    }()
    private var hasCanvas32 = false

    public init(panel: DisplayInfo) {
        self.panel = panel
        canvasBytes = panel.width * panel.height * 2
        canvas = .allocate(byteCount: canvasBytes, alignment: 64)
    }

    deinit {
        canvas.deallocate()
        if hasCanvas32 {
            canvas32.deallocate()
            native32.deallocate()
        }
    }

    /// numpy.rot90(logical, rotation / 90 - 1), expressed as vImage's counter-clockwise quarter turns.
    private static func quarterTurns(_ rotation: Int) -> UInt8 { UInt8((rotation / 90 + 3) % 4) }

    /// Clip the image placed at `origin` to the logical canvas: (x, y, width, height).
    private func clip(width: Int, height: Int, origin: (x: Int, y: Int), rotation: Int) -> (Int, Int, Int, Int) {
        let logical = panel.logicalSize(rotation: rotation)
        let x = max(0, origin.x), y = max(0, origin.y)
        return (x, y, min(width, logical.width - x), min(height, logical.height - y))
    }

    /// Encode a locked BGRA image into `destination` (`panel.frameBytes` long, padding already zeroed).
    /// The image is centered on the logical canvas at `origin`, clipped to it.
    public func encode(bgra: UnsafeRawPointer, width: Int, height: Int, rowBytes: Int,
                       origin: (x: Int, y: Int), rotation: Int, into destination: UnsafeMutableRawPointer) {
        let logical = panel.logicalSize(rotation: rotation)
        canvas.initializeMemory(as: UInt8.self, repeating: 0, count: canvasBytes)

        let (x, y, w, h) = clip(width: width, height: height, origin: origin, rotation: rotation)
        if w > 0 && h > 0 {
            var src = vImage_Buffer(data: UnsafeMutableRawPointer(mutating: bgra), height: vImagePixelCount(h),
                                    width: vImagePixelCount(w), rowBytes: rowBytes)
            var dst = vImage_Buffer(data: canvas + (y * logical.width + x) * 2, height: vImagePixelCount(h),
                                    width: vImagePixelCount(w), rowBytes: logical.width * 2)
            vImageConvert_BGRA8888toRGB565(&src, &dst, vImage_Flags(kvImageNoFlags))
        }

        var source = vImage_Buffer(data: canvas, height: vImagePixelCount(logical.height),
                                   width: vImagePixelCount(logical.width), rowBytes: logical.width * 2)
        var native = vImage_Buffer(data: destination, height: vImagePixelCount(panel.width),
                                   width: vImagePixelCount(panel.height), rowBytes: panel.stride * 2)
        vImageRotate90_Planar16U(&source, &native, Self.quarterTurns(rotation), 0, vImage_Flags(kvImageNoFlags))
    }

    /// Rotate a BGRA image into the native RGBA scanout (`panel.stride` × `panel.width`, padding black).
    /// The returned buffer is owned by the encoder and valid until the next call.
    public func native(bgra: UnsafeRawPointer, width: Int, height: Int, rowBytes: Int,
                       origin: (x: Int, y: Int), rotation: Int) -> UnsafeRawPointer {
        hasCanvas32 = true
        let logical = panel.logicalSize(rotation: rotation)
        let canvasRow = logical.width * 4
        canvas32.initializeMemory(as: UInt8.self, repeating: 0, count: canvasRow * logical.height)
        let (x, y, w, h) = clip(width: width, height: height, origin: origin, rotation: rotation)
        if w > 0 && h > 0 {
            var src = vImage_Buffer(data: UnsafeMutableRawPointer(mutating: bgra), height: vImagePixelCount(h),
                                    width: vImagePixelCount(w), rowBytes: rowBytes)
            var dst = vImage_Buffer(data: canvas32 + y * canvasRow + x * 4, height: vImagePixelCount(h),
                                    width: vImagePixelCount(w), rowBytes: canvasRow)
            let bgraToRGBA: [UInt8] = [2, 1, 0, 3]
            vImagePermuteChannels_ARGB8888(&src, &dst, bgraToRGBA, vImage_Flags(kvImageNoFlags))
        }
        var source = vImage_Buffer(data: canvas32, height: vImagePixelCount(logical.height),
                                   width: vImagePixelCount(logical.width), rowBytes: canvasRow)
        var native = vImage_Buffer(data: native32, height: vImagePixelCount(panel.width),
                                   width: vImagePixelCount(panel.height), rowBytes: panel.stride * 4)
        var black: [UInt8] = [0, 0, 0, 0]
        vImageRotate90_ARGB8888(&source, &native, Self.quarterTurns(rotation), &black, vImage_Flags(kvImageNoFlags))
        return UnsafeRawPointer(native32)
    }

    /// Rotate and compress one frame for `FRAME_JPEG`: the JPEG zero-padded to a multiple of 512 bytes, and
    /// its own length. Busy frames that exceed 512 KiB are re-encoded at lower quality.
    public func encodeJPEG(bgra: UnsafeRawPointer, width: Int, height: Int, rowBytes: Int,
                           origin: (x: Int, y: Int), rotation: Int, quality: Int) throws -> (NSMutableData, Int) {
        let image = native(bgra: bgra, width: width, height: height, rowBytes: rowBytes, origin: origin,
                           rotation: rotation)
        var quality = quality
        while true {
            let jpeg = try JPEGWriter.encode(rgba: image, width: panel.stride, height: panel.width, quality: quality)
            if jpeg.count <= TDOF.maxJPEGBytes {
                let payload = NSMutableData(length: (jpeg.count + 511) & ~511)!
                jpeg.copyBytes(to: payload.mutableBytes.assumingMemoryBound(to: UInt8.self), count: jpeg.count)
                return (payload, jpeg.count)
            }
            guard quality > JPEGWriter.minimumQuality else {
                throw TrofeoError.device("这一帧压缩后仍超过 512 KiB。")
            }
            quality = max(JPEGWriter.minimumQuality, quality - 15)
        }
    }

    public func encode(pixelBuffer: CVPixelBuffer, origin: (x: Int, y: Int), rotation: Int,
                       into destination: UnsafeMutableRawPointer) {
        CVPixelBufferLockBaseAddress(pixelBuffer, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(pixelBuffer, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddress(pixelBuffer) else { return }
        encode(bgra: base, width: CVPixelBufferGetWidth(pixelBuffer), height: CVPixelBufferGetHeight(pixelBuffer),
               rowBytes: CVPixelBufferGetBytesPerRow(pixelBuffer), origin: origin, rotation: rotation,
               into: destination)
    }

    public func encodeJPEG(pixelBuffer: CVPixelBuffer, origin: (x: Int, y: Int), rotation: Int,
                           quality: Int) throws -> (NSMutableData, Int) {
        CVPixelBufferLockBaseAddress(pixelBuffer, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(pixelBuffer, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddress(pixelBuffer) else { throw TrofeoError.capture("空白帧。") }
        return try encodeJPEG(bgra: base, width: CVPixelBufferGetWidth(pixelBuffer),
                              height: CVPixelBufferGetHeight(pixelBuffer),
                              rowBytes: CVPixelBufferGetBytesPerRow(pixelBuffer), origin: origin,
                              rotation: rotation, quality: quality)
    }
}

/// Baseline JPEG for the firmware's hardware decoder: 8-bit YCbCr, one scan, 4:2:0, no restart interval.
/// (ImageIO cannot be used: it always writes a restart interval, which the firmware rejects.)
public enum JPEGWriter {
    public static let minimumQuality = 30

    /// `rgba` is tightly packed, `width * 4` bytes per row; alpha is ignored.
    public static func encode(rgba: UnsafeRawPointer, width: Int, height: Int, quality: Int) throws -> Data {
        // Leave room above the wire limit so an oversized frame is measured, not truncated.
        let capacity = TDOF.maxJPEGBytes * 4
        var out = Data(count: capacity)
        let length = out.withUnsafeMutableBytes { buffer in
            trofeo_jpeg_encode(rgba.assumingMemoryBound(to: UInt8.self), Int32(width), Int32(height),
                               Int32(min(90, max(1, quality))), buffer.baseAddress!.assumingMemoryBound(to: UInt8.self),
                               capacity)
        }
        guard length > 0 else { throw TrofeoError.device("JPEG 编码失败。") }
        out.count = length
        return out
    }
}
