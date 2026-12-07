#!/bin/sh
app_dir=$(CDPATH= cd "$(dirname "$0")" && pwd -P) || exit 1

export TK_SILENCE_DEPRECATION=1
for python in python3 /usr/bin/python3; do
    if "$python" -B -c 'import tkinter' >/dev/null 2>&1; then
        exec "$python" -B "$app_dir/claude_copilot_gui.py"
    fi
done

printf '%s\n' 'Python 3 with Tkinter was not found.' >&2
exit 1
