#!/bin/sh
# Run Claude Copilot from the source tree with a local Python 3 that includes Tkinter.
sources=$(CDPATH= cd "$(dirname "$0")/../src" && pwd -P) || exit 1

export TK_SILENCE_DEPRECATION=1
for python in python3 /usr/bin/python3; do
    if "$python" -B -c 'import tkinter' >/dev/null 2>&1; then
        exec "$python" -B "$sources/claude_copilot_gui.py"
    fi
done

printf '%s\n' 'Python 3 with Tkinter was not found.' >&2
exit 1
