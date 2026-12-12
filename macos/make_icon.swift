// Render macos/ClaudeCopilot.svg into the app icon macos/ClaudeCopilot.icns.
//
//     swift macos/make_icon.swift            # rebuild macos/ClaudeCopilot.icns
//     swift macos/make_icon.swift out.icns   # write somewhere else
//
// The SVG is laid out on Apple's 1024-point macOS icon grid: an 824-point
// rounded square centred on the canvas. It uses blur filters for the glow,
// which NSImage's SVG support ignores, so it is rendered through WebKit.

import AppKit
import Foundation
import ImageIO
import UniformTypeIdentifiers
import WebKit

let canvas = 1024
let script = URL(fileURLWithPath: #filePath)
let source = script.deletingLastPathComponent().appendingPathComponent("ClaudeCopilot.svg")
let output = CommandLine.arguments.count > 1
    ? URL(fileURLWithPath: CommandLine.arguments[1])
    : script.deletingLastPathComponent().appendingPathComponent("ClaudeCopilot.icns")

final class Renderer: NSObject, WKNavigationDelegate {
    let webView: WKWebView
    var result: Result<CGImage, Error>?

    init(svg: String, points: Int) {
        webView = WKWebView(frame: NSRect(x: 0, y: 0, width: points, height: points))
        super.init()
        webView.setValue(false, forKey: "drawsBackground")
        webView.navigationDelegate = self
        let html = """
            <!doctype html><html><head><style>
            html,body{margin:0;padding:0;background:transparent;overflow:hidden}
            svg{display:block;width:\(points)px;height:\(points)px}
            </style></head><body>\(svg)</body></html>
            """
        webView.loadHTMLString(html, baseURL: nil)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        let config = WKSnapshotConfiguration()
        config.rect = webView.bounds
        config.snapshotWidth = NSNumber(value: canvas)  // pixels wide, independent of screen scale
        webView.takeSnapshot(with: config) { image, error in
            if let image, let cgImage = image.cgImage(forProposedRect: nil, context: nil, hints: nil) {
                self.result = .success(cgImage)
            } else {
                self.result = .failure(error ?? NSError(domain: "make_icon", code: 1))
            }
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        result = .failure(error)
    }
}

func renderMaster() throws -> CGImage {
    _ = NSApplication.shared
    let renderer = Renderer(svg: try String(contentsOf: source, encoding: .utf8), points: canvas)
    let deadline = Date().addingTimeInterval(30)
    while renderer.result == nil && Date() < deadline {
        RunLoop.main.run(until: Date().addingTimeInterval(0.05))
    }
    guard let result = renderer.result else { fatalError("timed out rendering \(source.path)") }
    return try result.get()
}

func resize(_ image: CGImage, to pixels: Int) -> CGImage {
    let context = CGContext(data: nil, width: pixels, height: pixels, bitsPerComponent: 8, bytesPerRow: 0,
                            space: CGColorSpace(name: CGColorSpace.sRGB)!,
                            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    context.interpolationQuality = .high
    context.draw(image, in: CGRect(x: 0, y: 0, width: pixels, height: pixels))
    return context.makeImage()!
}

func writePNG(_ image: CGImage, to url: URL) {
    let destination = CGImageDestinationCreateWithURL(url as CFURL, UTType.png.identifier as CFString, 1, nil)!
    CGImageDestinationAddImage(destination, image, nil)
    guard CGImageDestinationFinalize(destination) else { fatalError("could not write \(url.path)") }
}

let master = try renderMaster()
let iconset = FileManager.default.temporaryDirectory
    .appendingPathComponent("ClaudeCopilot-\(ProcessInfo.processInfo.processIdentifier).iconset")
try FileManager.default.createDirectory(at: iconset, withIntermediateDirectories: true)
defer { try? FileManager.default.removeItem(at: iconset) }

for points in [16, 32, 128, 256, 512] {
    writePNG(resize(master, to: points), to: iconset.appendingPathComponent("icon_\(points)x\(points).png"))
    writePNG(resize(master, to: points * 2), to: iconset.appendingPathComponent("icon_\(points)x\(points)@2x.png"))
}

let iconutil = Process()
iconutil.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
iconutil.arguments = ["-c", "icns", iconset.path, "-o", output.path]
try iconutil.run()
iconutil.waitUntilExit()
guard iconutil.terminationStatus == 0 else { fatalError("iconutil failed") }
print(output.path)
