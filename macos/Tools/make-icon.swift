// Draws the app icon (same design as trofeo_stream/gui/icon.py). Usage: swift make-icon.swift out.png [size]
import AppKit

let args = CommandLine.arguments
let output = args.count > 1 ? args[1] : "icon.png"
let size = args.count > 2 ? CGFloat(Double(args[2]) ?? 1024) : 1024
let s = size
let space = CGColorSpace(name: CGColorSpace.sRGB)!
let ctx = CGContext(data: nil, width: Int(s), height: Int(s), bitsPerComponent: 8, bytesPerRow: 0, space: space,
                    bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
// Work in a top-left origin like the Qt version.
ctx.translateBy(x: 0, y: s)
ctx.scaleBy(x: 1, y: -1)

func color(_ hex: UInt32, _ alpha: CGFloat = 1) -> CGColor {
    CGColor(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
            blue: CGFloat(hex & 0xFF) / 255, alpha: alpha)
}

func rounded(_ rect: CGRect, _ radius: CGFloat) -> CGPath {
    CGPath(roundedRect: rect, cornerWidth: radius, cornerHeight: radius, transform: nil)
}

// macOS icon grid: the tile occupies ~80% of the canvas.
let tile = CGRect(x: s * 0.1, y: s * 0.1, width: s * 0.8, height: s * 0.8)
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: s * 0.012), blur: s * 0.03, color: color(0x000000, 0.45))
ctx.addPath(rounded(tile, s * 0.18))
ctx.setFillColor(color(0x111827))
ctx.fillPath()
ctx.restoreGState()
ctx.saveGState()
ctx.addPath(rounded(tile, s * 0.18))
ctx.clip()
let background = CGGradient(colorsSpace: space, colors: [color(0x111827), color(0x0B3442)] as CFArray, locations: [0, 1])!
ctx.drawLinearGradient(background, start: tile.origin, end: CGPoint(x: tile.maxX, y: tile.maxY), options: [])
ctx.restoreGState()

let panel = CGRect(x: s * 0.18, y: s * 0.38, width: s * 0.64, height: s * 0.155)
for (spread, alpha) in [(0.06, 0.11), (0.035, 0.18), (0.015, 0.27)] as [(CGFloat, CGFloat)] {
    ctx.addPath(rounded(panel.insetBy(dx: -s * spread, dy: -s * spread), s * 0.06))
    ctx.setFillColor(color(0x22D3EE, alpha))
    ctx.fillPath()
}
ctx.saveGState()
ctx.addPath(rounded(panel, s * 0.03))
ctx.clip()
let face = CGGradient(colorsSpace: space, colors: [color(0x22D3EE), color(0x60A5FA)] as CFArray, locations: [0, 1])!
ctx.drawLinearGradient(face, start: CGPoint(x: panel.minX, y: 0), end: CGPoint(x: panel.maxX, y: 0), options: [])
ctx.restoreGState()
ctx.setStrokeColor(color(0xFFFFFF, 0.28))
ctx.setLineWidth(max(1, s * 0.008))
for i in 1...3 {
    let y = panel.minY + panel.height * CGFloat(i) / 4
    ctx.move(to: CGPoint(x: panel.minX + s * 0.04, y: y))
    ctx.addLine(to: CGPoint(x: panel.maxX - s * 0.04, y: y))
}
ctx.strokePath()

ctx.setStrokeColor(color(0x7DD3FC))
ctx.setLineWidth(s * 0.03)
ctx.setLineCap(.round)
ctx.move(to: CGPoint(x: s * 0.5, y: panel.maxY + s * 0.05))
ctx.addLine(to: CGPoint(x: s * 0.5, y: s * 0.69))
ctx.strokePath()
ctx.setFillColor(color(0x7DD3FC))
ctx.fillEllipse(in: CGRect(x: s * 0.455, y: s * 0.685, width: s * 0.09, height: s * 0.09))

let rep = NSBitmapImageRep(cgImage: ctx.makeImage()!)
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: output))
