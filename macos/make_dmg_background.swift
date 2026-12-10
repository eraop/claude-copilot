// Renders the disk image window background: title, hint, arrow and version.
// Usage: swift make_dmg_background.swift <output.png> <version>
import AppKit

let arguments = CommandLine.arguments
guard arguments.count == 3 else {
    FileHandle.standardError.write(Data("usage: make_dmg_background.swift <output.png> <version>\n".utf8))
    exit(2)
}
let output = arguments[1]
let version = arguments[2]

// Window content size in points; the bitmap is rendered at 2x for Retina displays.
let width = 660.0, height = 400.0, scale = 2.0
guard let bitmap = NSBitmapImageRep(
    bitmapDataPlanes: nil, pixelsWide: Int(width * scale), pixelsHigh: Int(height * scale),
    bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
    colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0),
    let context = NSGraphicsContext(bitmapImageRep: bitmap)
else { exit(1) }
bitmap.size = NSSize(width: width, height: height)
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = context
context.cgContext.scaleBy(x: scale, y: scale)

NSColor(srgbRed: 0.937, green: 0.930, blue: 0.915, alpha: 1).setFill()
NSRect(x: 0, y: 0, width: width, height: height).fill()

func serif(_ size: CGFloat, _ weight: NSFont.Weight) -> NSFont {
    let base = NSFont.systemFont(ofSize: size, weight: weight)
    if let descriptor = base.fontDescriptor.withDesign(.serif), let font = NSFont(descriptor: descriptor, size: size) {
        return font
    }
    return base
}

func draw(_ text: String, font: NSFont, color: NSColor, centerX: CGFloat? = nil, x: CGFloat = 0, y: CGFloat) {
    let attributes: [NSAttributedString.Key: Any] = [.font: font, .foregroundColor: color]
    let string = NSAttributedString(string: text, attributes: attributes)
    let size = string.size()
    string.draw(at: NSPoint(x: centerX.map { $0 - size.width / 2 } ?? x, y: y))
}

// AppKit origin is bottom-left, so y values are measured from the bottom edge.
draw("Install Claude Copilot", font: serif(38, .medium), color: NSColor(white: 0.08, alpha: 1),
     centerX: width / 2, y: height - 90)
draw("Drag to Applications", font: NSFont.systemFont(ofSize: 17), color: NSColor(white: 0.42, alpha: 1),
     centerX: width / 2, y: height - 125)

// Arrow between the app icon (x = 180) and the Applications folder (x = 480).
let arrowY = 150.0
let arrow = NSBezierPath()
arrow.lineWidth = 2
arrow.lineCapStyle = .round
arrow.lineJoinStyle = .round
arrow.move(to: NSPoint(x: 268, y: arrowY))
arrow.line(to: NSPoint(x: 392, y: arrowY))
arrow.move(to: NSPoint(x: 380, y: arrowY + 10))
arrow.line(to: NSPoint(x: 392, y: arrowY))
arrow.line(to: NSPoint(x: 380, y: arrowY - 10))
NSColor(white: 0.5, alpha: 1).setStroke()
arrow.stroke()

draw("Version \(version)", font: NSFont.systemFont(ofSize: 13), color: NSColor(white: 0.45, alpha: 1), x: 20, y: 14)

NSGraphicsContext.restoreGraphicsState()
guard let data = bitmap.representation(using: .png, properties: [:]) else { exit(1) }
try data.write(to: URL(fileURLWithPath: output))
