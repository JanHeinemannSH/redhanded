#!/bin/sh
# Starts run.py with the first Python 3.9+ on PATH: python3, python or the Windows launcher py.
# A normal Python for Windows has no python3 command, and the Microsoft Store puts a python3 there
# that only prints an advertisement. So each candidate has to prove that it runs.
#
# Without Python nothing was checked. The Stop hook then blocks once, like any other failed check.

case "$0" in
*/*) here=${0%/*} ;;
*) here=. ;;
esac

if [ "$1" = mcp ]; then
    # The plugin starts the MCP server through a git alias (see plugin.json), and git tells an alias
    # about its repository. The server finds the repository itself.
    unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_PREFIX GIT_CONFIG_PARAMETERS GIT_CONFIG_COUNT
fi

new_enough='import sys; sys.exit(sys.version_info < (3, 9))'
for python in python3 python; do
    if "$python" -I -c "$new_enough" </dev/null >/dev/null 2>&1; then
        exec "$python" "$here/run.py" "$@"
    fi
done
if py -3 -I -c "$new_enough" </dev/null >/dev/null 2>&1; then
    exec py -3 "$here/run.py" "$@"
fi

problem="redhanded: no Python 3.9 or newer found (tried python3, python and py -3). Install Python and make sure it is on PATH"
case " $* " in
*" --hook "*)
    input=$(cat)
    if ! git rev-parse --verify --quiet HEAD >/dev/null 2>&1; then
        echo '{}' # not a git repository, or one without commits: there is nothing to check
        exit 0
    fi
    active=no
    case "$input" in
    *'"stop_hook_active":true'* | *'"stop_hook_active": true'*) active=yes ;;
    esac
    if [ "$1" = check ] && [ "$active" = no ]; then
        echo "{\"decision\": \"block\", \"reason\": \"$problem. The check did not run, so these changes were not verified. Tell the user.\"}"
    else
        echo "{\"systemMessage\": \"$problem.\"}"
    fi
    exit 0
    ;;
esac
echo "$problem." >&2
exit 2
