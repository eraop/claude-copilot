#!/bin/bash
set -euo pipefail

work=$(cd "$(dirname "$0")" && pwd -P)
target_version="$1"
expected_previous="$2"
[[ "$target_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
[[ "$expected_previous" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
image="$work/../../outputs/Claude Copilot $target_version.dmg"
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
            printf '%s\n' '已恢复旧版。' >&2
        else
            printf '%s\n' '无法自动恢复旧版，已保留安装暂存和备份。' >&2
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
printf '已备份旧版 %s。\n' "$old_version"

"$manager" stop "$destination"
test "$(plist "$destination" CFBundleShortVersionString)" = "$old_version"
"$manager" swap "$destination" "$staged"
swapped=1
test "$(plist "$destination" CFBundleShortVersionString)" = "$target_version"
/usr/bin/codesign --verify --deep --strict "$destination"
"$manager" open "$destination"
completed=1
printf '安装完成。新版本 %s，位置 %s\n' "$target_version" "$destination"
