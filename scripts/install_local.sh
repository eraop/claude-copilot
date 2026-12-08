#!/bin/bash
# Replace an installed Claude Copilot with a locally built disk image, keeping a backup of the old app.
# Usage: scripts/install_local.sh <new-version> <installed-version>
#   e.g. python3 macos/build_app.py && scripts/install_local.sh 1.0.16 1.0.15
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd -P)
work="$root/build/macos"
target_version="$1"
expected_previous="$2"
[[ "$target_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
[[ "$expected_previous" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
image="$root/dist/Claude-Copilot-$target_version.dmg"
manager="$work/manage_install"
destination='/Applications/Claude Copilot.app'
bundle_id='com.claudecopilot.local'
mount_dir=''
stage_dir=''
swapped=0
completed=0

plist() {
    /usr/libexec/PlistBuddy -c "Print $2" "$1/Contents/Info.plist"
}

cleanup() {
    status=$?
    trap - EXIT
    if (( swapped && !completed )); then
        if "$manager" stop "$destination" && "$manager" swap "$destination" "$staged"; then
            printf '%s\n' 'Restored the previous version.' >&2
        else
            printf '%s\n' 'Could not restore the previous version automatically; kept the staged copy and the backup.' >&2
            stage_dir=''
        fi
    fi
    if [[ -n "$mount_dir" ]]; then
        /usr/bin/hdiutil detach "$mount_dir" -quiet >/dev/null 2>&1 || true
        /bin/rmdir "$mount_dir" 2>/dev/null || true
    fi
    if [[ "$stage_dir" == /Applications/.claude-copilot-update.* && -d "$stage_dir" && ! -L "$stage_dir" ]]; then
        /bin/rm -rf -- "$stage_dir"
    fi
    exit "$status"
}
trap cleanup EXIT

test -f "$image"
/bin/mkdir -p "$work"
if [[ ! -x "$manager" || "$root/macos/manage_install.swift" -nt "$manager" ]]; then
    /usr/bin/swiftc -O -module-cache-path "$work/swift-cache" "$root/macos/manage_install.swift" -o "$manager"
fi
test -x "$manager"
test -d "$destination"
test ! -L "$destination"
test "$(plist "$destination" CFBundleIdentifier)" = "$bundle_id"
old_version=$(plist "$destination" CFBundleShortVersionString)
test "$old_version" = "$expected_previous"

/usr/bin/hdiutil verify -quiet "$image"
mount_dir=$(/usr/bin/mktemp -d "$work/install-mount.XXXXXX")
/usr/bin/hdiutil attach -quiet -readonly -nobrowse -noautoopen -mountpoint "$mount_dir" "$image"
source="$mount_dir/Claude Copilot.app"
test "$(plist "$source" CFBundleIdentifier)" = "$bundle_id"
test "$(plist "$source" CFBundleShortVersionString)" = "$target_version"
/usr/bin/codesign --verify --deep --strict "$source"

stage_dir=$(/usr/bin/mktemp -d '/Applications/.claude-copilot-update.XXXXXX')
staged="$stage_dir/Claude Copilot.app"
/usr/bin/ditto "$source" "$staged"
/usr/bin/codesign --verify --deep --strict "$staged"

backup_dir=$(/usr/bin/mktemp -d "$work/pre-install-backup.XXXXXX")
backup="$backup_dir/Claude Copilot $old_version.app"
/usr/bin/ditto "$destination" "$backup"
test "$(plist "$backup" CFBundleIdentifier)" = "$bundle_id"
test "$(plist "$backup" CFBundleShortVersionString)" = "$old_version"
printf 'Backed up version %s.\n' "$old_version"

"$manager" stop "$destination"
test "$(plist "$destination" CFBundleShortVersionString)" = "$old_version"
"$manager" swap "$destination" "$staged"
swapped=1
test "$(plist "$destination" CFBundleShortVersionString)" = "$target_version"
/usr/bin/codesign --verify --deep --strict "$destination"
"$manager" open "$destination"
completed=1
printf 'Installed version %s at %s.\n' "$target_version" "$destination"
