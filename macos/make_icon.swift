// Draw the Claude Copilot app icon and write macos/ClaudeCopilot.icns.
//
//     swift macos/make_icon.swift            # rebuild macos/ClaudeCopilot.icns
//     swift macos/make_icon.swift out.icns   # write somewhere else
//
// Everything is laid out on Apple's 1024-point macOS icon grid: an 824-point
// rounded square centred on the canvas, and a glyph that is point-symmetric
// about the canvas centre so it always sits in the middle of the tile.

import CoreGraphics
import Foundation
import ImageIO
import SwiftUI
import UniformTypeIdentifiers

let canvas: CGFloat = 1024
let tile = CGRect(x: 100, y: 100, width: 824, height: 824)
let cornerRadius: CGFloat = 185.4
let center = CGPoint(x: canvas / 2, y: canvas / 2)

// Left bracket, in glyph units around the glyph centre (y grows downwards).
// The right bracket is the same outline turned half a circle.
let slope: CGFloat = 1.37        // rise over run of every slanted edge
let bar: CGFloat = 68            // thickness of the horizontal bars
let arm: CGFloat = 81            // horizontal width of the chevron arms
let outerTip: CGFloat = -278
let innerTip = outerTip + arm
let top: CGFloat = -225.5
let barEnd: CGFloat = 52.9
let footTop: CGFloat = 80
let footBottom = footTop + bar
let footEnd: CGFloat = -61.5
let leftBracket: [CGPoint] = [
    CGPoint(x: barEnd, y: top),
    CGPoint(x: outerTip - top / slope, y: top),
    CGPoint(x: outerTip, y: 0),
    CGPoint(x: outerTip + footBottom / slope, y: footBottom),
    CGPoint(x: footEnd, y: footBottom),
    CGPoint(x: footEnd - bar / slope, y: footTop),
    CGPoint(x: innerTip + footTop / slope, y: footTop),
    CGPoint(x: innerTip, y: 0),
    CGPoint(x: innerTip - (top + bar) / slope, y: top + bar),
    CGPoint(x: barEnd - bar / slope, y: top + bar),
]
let glyphScale = tile.width / 844  // keeps the glyph's proportion to the tile of the original artwork

func rgb(_ red: CGFloat, _ green: CGFloat, _ blue: CGFloat) -> CGColor {
    CGColor(srgbRed: red / 255, green: green / 255, blue: blue / 255, alpha: 1)
}

func glyphPath() -> CGPath {
    let path = CGMutablePath()
    for sign: CGFloat in [1, -1] {
        let points = leftBracket.map {
            CGPoint(x: center.x + sign * $0.x * glyphScale, y: center.y + sign * $0.y * glyphScale)
        }
        path.addLines(between: points)
        path.closeSubpath()
    }
    return path
}

func fill(_ context: CGContext, _ path: CGPath, from start: CGColor, to end: CGColor) {
    let box = path.boundingBox
    let gradient = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB),
                              colors: [start, end] as CFArray, locations: [0, 1])!
    context.saveGState()
    context.addPath(path)
    context.clip()
    context.drawLinearGradient(gradient, start: CGPoint(x: box.midX, y: box.minY),
                               end: CGPoint(x: box.midX, y: box.maxY), options: [])
    context.restoreGState()
}

func render(pixels: Int) -> CGImage {
    let context = CGContext(data: nil, width: pixels, height: pixels, bitsPerComponent: 8, bytesPerRow: 0,
                            space: CGColorSpace(name: CGColorSpace.sRGB)!,
                            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    let scale = CGFloat(pixels) / canvas
    context.interpolationQuality = .high
    context.setShouldAntialias(true)
    // Work top-down in canvas points.
    context.translateBy(x: 0, y: CGFloat(pixels))
    context.scaleBy(x: scale, y: -scale)

    let tilePath = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous).path(in: tile).cgPath

    // Soft shadow under the tile; shadow offsets and blur are in device pixels.
    context.saveGState()
    context.setShadow(offset: CGSize(width: 0, height: -10 * scale), blur: 24 * scale,
                      color: CGColor(gray: 0, alpha: 0.3))
    context.addPath(tilePath)
    context.setFillColor(rgb(27, 23, 23))
    context.fillPath()
    context.restoreGState()

    fill(context, tilePath, from: rgb(37, 32, 31), to: rgb(16, 14, 15))
    fill(context, glyphPath(), from: rgb(248, 155, 110), to: rgb(232, 133, 93))
    return context.makeImage()!
}

func writePNG(_ image: CGImage, to url: URL) {
    let destination = CGImageDestinationCreateWithURL(url as CFURL, UTType.png.identifier as CFString, 1, nil)!
    CGImageDestinationAddImage(destination, image, nil)
    guard CGImageDestinationFinalize(destination) else { fatalError("could not write \(url.path)") }
}

let script = URL(fileURLWithPath: #filePath)
let output = CommandLine.arguments.count > 1
    ? URL(fileURLWithPath: CommandLine.arguments[1])
    : script.deletingLastPathComponent().appendingPathComponent("ClaudeCopilot.icns")
let iconset = FileManager.default.temporaryDirectory
    .appendingPathComponent("ClaudeCopilot-\(ProcessInfo.processInfo.processIdentifier).iconset")
try FileManager.default.createDirectory(at: iconset, withIntermediateDirectories: true)
defer { try? FileManager.default.removeItem(at: iconset) }

for points in [16, 32, 128, 256, 512] {
    writePNG(render(pixels: points), to: iconset.appendingPathComponent("icon_\(points)x\(points).png"))
    writePNG(render(pixels: points * 2), to: iconset.appendingPathComponent("icon_\(points)x\(points)@2x.png"))
}

let iconutil = Process()
iconutil.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
iconutil.arguments = ["-c", "icns", iconset.path, "-o", output.path]
try iconutil.run()
iconutil.waitUntilExit()
guard iconutil.terminationStatus == 0 else { fatalError("iconutil failed") }
print(output.path)
