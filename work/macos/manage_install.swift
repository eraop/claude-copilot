import AppKit
import CoreGraphics
import Darwin
import Foundation

let arguments = CommandLine.arguments
let bundleID = "com.claudecopilot.local"

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data("\(message)\n".utf8))
    exit(1)
}

func waitFor(seconds: TimeInterval, _ condition: () -> Bool) -> Bool {
    let deadline = Date().addingTimeInterval(seconds)
    while !condition(), Date() < deadline {
        RunLoop.current.run(until: Date().addingTimeInterval(0.05))
    }
    return condition()
}

guard arguments.count >= 3 else { fail("Missing installation operation or path.") }
let target = URL(fileURLWithPath: arguments[2]).resolvingSymlinksInPath()

switch arguments[1] {
case "stop":
    func runningAtTarget() -> [NSRunningApplication] {
        NSRunningApplication.runningApplications(withBundleIdentifier: bundleID).filter {
            !$0.isTerminated && $0.bundleURL?.resolvingSymlinksInPath().path == target.path
        }
    }
    for application in runningAtTarget() {
        _ = application.terminate()
    }
    guard waitFor(seconds: 10, { runningAtTarget().isEmpty }) else {
        fail("Claude Copilot 未能正常退出，安装已停止。")
    }
case "swap":
    guard arguments.count == 4 else { fail("Missing staged bundle path.") }
    let result = target.path.withCString { old in
        arguments[3].withCString { staged in renamex_np(old, staged, UInt32(RENAME_SWAP)) }
    }
    guard result == 0 else { fail("无法原子替换 Claude Copilot。\(String(cString: strerror(errno)))") }
case "open":
    let configuration = NSWorkspace.OpenConfiguration()
    configuration.createsNewApplicationInstance = true
    configuration.activates = true
    var launched: NSRunningApplication?
    var launchError: Error?
    NSWorkspace.shared.openApplication(at: target, configuration: configuration) { app, error in
        launched = app
        launchError = error
    }
    guard waitFor(seconds: 10, { launched != nil || launchError != nil }), let application = launched else {
        fail("无法打开安装后的 Claude Copilot。\(launchError?.localizedDescription ?? "")")
    }
    let windowFound = waitFor(seconds: 10) {
        guard !application.isTerminated,
              let windows = CGWindowListCopyWindowInfo(.optionAll, kCGNullWindowID) as? [[String: Any]] else {
            return false
        }
        for window in windows where window[kCGWindowOwnerPID as String] as? pid_t == application.processIdentifier {
            guard window[kCGWindowLayer as String] as? Int == 0,
                  let bounds = window[kCGWindowBounds as String] as? NSDictionary,
                  let rectangle = CGRect(dictionaryRepresentation: bounds as CFDictionary),
                  rectangle.width >= 500, rectangle.height >= 240 else { continue }
            return true
        }
        return false
    }
    guard windowFound else {
        _ = application.terminate()
        fail("新版已启动，但未验证到 Claude Copilot 窗口。")
    }
    print("已打开已安装的 Claude Copilot 窗口。")
default:
    fail("Unknown installation operation.")
}
