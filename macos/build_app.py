"""Build Claude Copilot.app and its disk image from the source tree and the Python.org runtime.

Run from anywhere with the macOS system Python and the Xcode Command Line Tools:

    python3 macos/build_app.py            # download and verify Python, build the app, write the DMG
    python3 macos/build_app.py --refresh  # update the code inside an existing staged app, rewrite the DMG

Intermediate files go to build/macos and the disk image to dist/.
"""

import argparse
import hashlib
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess


MACOS = Path(__file__).resolve().parent
ROOT = MACOS.parent
SOURCES = ROOT / "src"
BUILD = ROOT / "build" / "macos"
DIST = ROOT / "dist"
PYTHON_VERSION = "3.14.10"
PYTHON_URL = f"https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-macos11.pkg"
PYTHON_SHA256 = "286c7018aa2730f6747ca433dccdc2b31be45f078a9ea0ffa44d5f06368fd2d7"
PYTHON_PKG = BUILD / f"python-{PYTHON_VERSION}.pkg"
EXPANDED = BUILD / "python-expanded"
STAGE = BUILD / "stage"
APP = STAGE / "Claude Copilot.app"
CONTENTS = APP / "Contents"
RESOURCES = CONTENTS / "Resources"
FRAMEWORK = CONTENTS / "Frameworks" / "Python.framework"
RUNTIME = FRAMEWORK / "Versions" / "3.14"
APP_VERSION = "1.1.7"
BUILD_VERSION = "26"
BUNDLE_IDENTIFIER = "com.claudecopilot.local"
DMG = DIST / f"Claude-Copilot-{APP_VERSION}.dmg"
DMG_RW = BUILD / "Claude-Copilot-rw.dmg"
DMG_VOLUME = "Claude Copilot"
DMG_WINDOW = (660, 400)
SOURCE_FILES = ("claude_copilot.py", "claude_copilot_desktop.py", "claude_copilot_gui.py", "claude_copilot_token.py")
ICON_RESOURCE = "ClaudeCopilotGlow.icns"
INSTALL_PATH = "/Library/Frameworks/Python.framework/"
SYSTEM_PATHS = ("/usr/lib/", "/System/Library/")
MACHO = {bytes.fromhex(value) for value in (
    "feedfacf", "cffaedfe", "cafebabe", "cafebabf", "bebafeca", "bfbafeca",
)}


def run(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT)


def machos(directory):
    for path in directory.rglob("*"):
        if path.suffix not in (".so", ".dylib") and not os.access(path, os.X_OK):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as file:
            if file.read(4) in MACHO:
                yield path


def relocate(path):
    dependencies = dict.fromkeys(re.findall(r"^\s+(\S.*?) \(compatibility version", run("otool", "-L", path), re.M))
    commands = run("otool", "-l", path)
    identifier = re.search(r"cmd LC_ID_DYLIB\n\s+cmdsize \d+\n\s+name (.*?) \(offset", commands)
    identifier = identifier.group(1) if identifier else None
    rpaths = dict.fromkeys(re.findall(r"cmd LC_RPATH\n\s+cmdsize \d+\n\s+path (.*?) \(offset", commands))
    changes = []
    for dependency in dependencies:
        if dependency.startswith(INSTALL_PATH):
            relative = dependency[len(INSTALL_PATH):]
            if dependency == identifier:
                changes.extend(("-id", "@rpath/Python.framework/" + relative))
            else:
                target = FRAMEWORK / relative
                if not target.is_file():
                    raise RuntimeError(f"Missing packaged dependency {dependency}")
                changes.extend(("-change", dependency, "@loader_path/" + os.path.relpath(target, path.parent)))
        elif dependency.startswith("/") and not dependency.startswith(SYSTEM_PATHS):
            raise RuntimeError(f"Unexpected absolute dependency {dependency} in {path}")
    for entry in rpaths:
        if entry.startswith(INSTALL_PATH):
            target = FRAMEWORK / entry[len(INSTALL_PATH):]
            changes.extend(("-rpath", entry, "@loader_path/" + os.path.relpath(target, path.parent)))
        elif entry.startswith("/") and not entry.startswith(SYSTEM_PATHS):
            raise RuntimeError(f"Unexpected absolute rpath {entry} in {path}")
    if changes:
        run("install_name_tool", *changes, path)


def sign(path, identity):
    options = ("--timestamp=none",) if identity == "-" else ("--timestamp", "--options", "runtime")
    run("codesign", "--force", "--sign", identity, *options, path)


def prune_toolkit_development_files():
    for toolkit in (RUNTIME / "Frameworks").glob("*.framework"):
        for base in (toolkit, (toolkit / "Versions" / "Current").resolve()):
            for pattern in ("*Headers", "*Config.sh", "*stub.a", "pkgconfig"):
                for path in base.glob(pattern):
                    if path.is_dir() and not path.is_symlink():
                        shutil.rmtree(path)
                    else:
                        path.unlink()


def sign_app(identity):
    for binary in machos(FRAMEWORK):
        if binary.suffix in (".dylib", ".so") or binary.parent.name == "bin":
            sign(binary, identity)
    nested = (path for path in FRAMEWORK.rglob("*") if path.is_dir() and not path.is_symlink()
              and path.suffix in (".app", ".framework"))
    for bundle in sorted(nested, key=lambda path: len(path.parts), reverse=True):
        sign(bundle, identity)
    sign(FRAMEWORK, identity)
    sign(APP, identity)
    run("codesign", "--verify", "--deep", "--strict", APP)
    shortcut = STAGE / "Applications"
    if not shortcut.is_symlink():
        shortcut.symlink_to("/Applications", target_is_directory=True)
    print(APP)


def install_app_code(identity):
    for script in SOURCE_FILES:
        shutil.copy2(SOURCES / script, RESOURCES / script)
    shutil.copytree(SOURCES / "assets", RESOURCES / "assets", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns(".DS_Store"))
    shutil.copy2(MACOS / "ClaudeCopilot.icns", RESOURCES / ICON_RESOURCE)
    helper = CONTENTS / "Helpers" / "CopilotTransport"
    helper.parent.mkdir(exist_ok=True)
    run("clang", "-fobjc-arc", "-Wall", "-Wextra", "-Werror", "-arch", "arm64", "-arch", "x86_64",
        "-mmacosx-version-min=11.0", MACOS / "copilot_transport.m", "-framework", "Foundation",
        "-o", helper)
    sign(helper, identity)


def compile_launcher():
    launcher = CONTENTS / "MacOS" / "ClaudeCopilot"
    run("clang", "-fobjc-arc", "-Wall", "-Wextra", "-Werror", "-arch", "arm64", "-arch", "x86_64",
        "-mmacosx-version-min=11.0", "-I", RUNTIME / "Headers",
        MACOS / "launcher.m", RUNTIME / "Python", "-framework", "Cocoa",
        "-Wl,-rpath,@executable_path/../Frameworks", "-o", launcher)


def refresh_app():
    # Bytecode written by running the bundled interpreter would break the framework's seal.
    for cache in tuple(FRAMEWORK.rglob("__pycache__")):
        shutil.rmtree(cache)
    install_app_code("-")
    compile_launcher()
    info = CONTENTS / "Info.plist"
    metadata = plistlib.loads(info.read_bytes())
    previous_icon = metadata.get("CFBundleIconFile")
    if previous_icon in ("ClaudeCopilot.icns", "ClaudeCopilotCopper.icns", "ClaudeCopilotLogo.icns"):
        (RESOURCES / previous_icon).unlink(missing_ok=True)
    metadata.update(CFBundleShortVersionString=APP_VERSION, CFBundleVersion=BUILD_VERSION,
                    CFBundleIconFile=ICON_RESOURCE, CFBundleDevelopmentRegion="en", CFBundleLocalizations=["en"])
    info.write_bytes(plistlib.dumps(metadata))
    sign(APP, "-")
    run("codesign", "--verify", "--deep", "--strict", APP)
    print(APP)


def fetch_runtime():
    """Download the Python.org installer once, verify its checksum, and expand its payloads."""
    BUILD.mkdir(parents=True, exist_ok=True)
    if not PYTHON_PKG.is_file():
        partial = PYTHON_PKG.with_suffix(".partial")
        run("curl", "--fail", "--location", "--silent", "--show-error", "--retry", "3", "--output", partial, PYTHON_URL)
        partial.replace(PYTHON_PKG)
    digest = hashlib.sha256()
    with PYTHON_PKG.open("rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    if digest.hexdigest() != PYTHON_SHA256:
        PYTHON_PKG.unlink()
        raise RuntimeError(f"{PYTHON_PKG.name} failed SHA-256 verification. Run the build again.")
    if not (EXPANDED / "Python_Framework.pkg" / "Payload" / "Versions" / "3.14").is_dir():
        shutil.rmtree(EXPANDED, ignore_errors=True)
        run("pkgutil", "--expand-full", PYTHON_PKG, EXPANDED)


def style_dmg():
    """Lay out the writable image: background with title, arrow and version, app and Applications icons."""
    background = BUILD / "dmg-background.png"
    run("swift", MACOS / "make_dmg_background.swift", background, APP_VERSION)
    mount = Path("/Volumes") / DMG_VOLUME
    if mount.exists():
        run("hdiutil", "detach", "-quiet", "-force", mount)
    run("hdiutil", "attach", "-quiet", "-readwrite", "-noverify", "-noautoopen", DMG_RW)
    try:
        (mount / ".background").mkdir(exist_ok=True)
        shutil.copy2(background, mount / ".background" / "background.png")
        script = f'''
tell application "Finder"
    tell disk "{DMG_VOLUME}"
        open
        delay 2
        set current view of container window to icon view
        set toolbar visible of container window to false
        set statusbar visible of container window to false
        try
            set pathbar visible of container window to false
        end try
        set the bounds of container window to {{200, 120, 200 + {DMG_WINDOW[0]}, 120 + {DMG_WINDOW[1]} + 28}}
        set options to the icon view options of container window
        set arrangement of options to not arranged
        set icon size of options to 128
        set text size of options to 13
        set background picture of options to (POSIX file "{mount / ".background" / "background.png"}" as alias)
        set position of item "{APP.name}" of container window to {{180, 250}}
        set position of item "Applications" of container window to {{480, 250}}
        repeat with hidden_name in {{".background", ".fseventsd", ".DS_Store", ".VolumeIcon.icns"}}
            try
                set position of item hidden_name of container window to {{900, 900}}
            end try
        end repeat
        close
        open
        update without registering applications
        delay 2
        close
    end tell
end tell
'''
        run("osascript", "-e", script)
        run("chflags", "hidden", mount / ".background")
        run("sync")
    finally:
        run("hdiutil", "detach", "-quiet", "-force", mount)


def package_dmg(identity):
    shortcut = STAGE / "Applications"
    if not shortcut.is_symlink():
        shortcut.symlink_to("/Applications", target_is_directory=True)
    DIST.mkdir(exist_ok=True)
    DMG.unlink(missing_ok=True)
    DMG_RW.unlink(missing_ok=True)
    run("hdiutil", "create", "-quiet", "-ov", "-volname", DMG_VOLUME, "-srcfolder", STAGE,
        "-format", "UDRW", DMG_RW)
    style_dmg()
    run("hdiutil", "convert", "-quiet", DMG_RW, "-format", "UDZO", "-o", DMG)
    DMG_RW.unlink()
    if identity != "-":
        run("codesign", "--sign", identity, "--timestamp", "--identifier", f"{BUNDLE_IDENTIFIER}.dmg", DMG)
        run("codesign", "--verify", "--strict", DMG)
    run("hdiutil", "verify", "-quiet", DMG)
    print(DMG)


def build(identity):
    shutil.rmtree(STAGE, ignore_errors=True)
    RESOURCES.mkdir(parents=True)
    (CONTENTS / "MacOS").mkdir()
    FRAMEWORK.parent.mkdir()
    shutil.copytree(EXPANDED / "Python_Framework.pkg" / "Payload", FRAMEWORK, symlinks=True)
    prune_toolkit_development_files()
    standard_library = RUNTIME / "lib" / "python3.14"
    for relative in ("test", "idlelib", "tkinter/test", "ensurepip", "site-packages"):
        path = standard_library / relative
        if path.is_dir():
            shutil.rmtree(path)
    for cache in tuple(standard_library.rglob("__pycache__")):
        shutil.rmtree(cache)

    install_app_code(identity)
    license_source = EXPANDED / "Python_Applications.pkg" / "Payload" / "Python 3.14" / "License.rtf"
    shutil.copy2(license_source, RESOURCES / "Python-License.rtf")
    (RESOURCES / "Runtime-Notice.txt").write_text(
        f"This app embeds Python {PYTHON_VERSION} from the Python Software Foundation's macOS installer.\n"
        "The Python framework's dynamic-library paths were relocated for this app.\n"
        "Optional installer components and test modules were excluded.\n"
        "See Python-License.rtf for the Python and bundled library licenses.\n",
        encoding="utf-8",
    )
    metadata = {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleDisplayName": "Claude Copilot",
        "CFBundleExecutable": "ClaudeCopilot",
        "CFBundleIconFile": ICON_RESOURCE,
        "CFBundleIdentifier": BUNDLE_IDENTIFIER,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleLocalizations": ["en"],
        "CFBundleName": "Claude Copilot",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": APP_VERSION,
        "CFBundleVersion": BUILD_VERSION,
        "LSApplicationCategoryType": "public.app-category.developer-tools",
        "LSMinimumSystemVersion": "11.0",
        "NSHighResolutionCapable": True,
    }
    (CONTENTS / "Info.plist").write_bytes(plistlib.dumps(metadata))

    binaries = list(machos(FRAMEWORK))
    for binary in binaries:
        relocate(binary)
    compile_launcher()
    sign_app(identity)


def main():
    parser = argparse.ArgumentParser(description="Build Claude Copilot.app and its disk image.")
    parser.add_argument("--refresh", action="store_true",
                        help="update the code inside an existing build/macos/stage app instead of rebuilding it")
    parser.add_argument("--signing-identity", default="-", help="Developer ID Application identity for a full build")
    args = parser.parse_args()
    if args.refresh:
        if args.signing_identity != "-":
            parser.error("Developer ID signing requires a full build.")
        if not CONTENTS.is_dir():
            parser.error(f"{APP} does not exist. Run a full build first.")
        refresh_app()
    else:
        fetch_runtime()
        build(args.signing_identity)
    package_dmg(args.signing_identity)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        print(error.output, end="")
        raise
