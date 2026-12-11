#!/bin/sh
# Python launcher for the nod hooks: run.sh <script.py> [args...]
# Picks the first of `python3`, `python`, `py -3` that really runs Python 3.7+.
# On Windows the Microsoft Store placeholder lives under WindowsApps: those
# paths are tried only after everything else, and only count if they run code.
# Without any Python the hooks do nothing (SessionStart still prints the rules).

self=$0
# Backslashes to slashes with shell builtins only: the PATH may hold no `tr`.
while case $self in *\\*) true ;; *) false ;; esac; do self=${self%%\\*}/${self#*\\}; done
case $self in */*) dir=${self%/*} ;; *) dir=. ;; esac
script=$1
[ $# -gt 0 ] && shift

works() { "$@" -c 'import sys; sys.exit(sys.version_info < (3, 7))' </dev/null >/dev/null 2>&1; }

for pass in direct windowsapps; do
    for name in python3 python py; do
        found=$(command -v "$name" 2>/dev/null) || continue
        case $found in
            *[Ww]indows[Aa]pps*) [ "$pass" = windowsapps ] || continue ;;
            *) [ "$pass" = direct ] || continue ;;
        esac
        if [ "$name" = py ]; then
            works py -3 && exec py -3 -X utf8 "$dir/$script" "$@"
        else
            works "$name" && exec "$name" -X utf8 "$dir/$script" "$@"
        fi
    done
done

if [ "$script" = session_start.py ]; then
    rules=RULES.md
    if [ "$CLAUDE_CODE_PROJECTS_SESSION" = 1 ] || [ "$CLAUDE_CODE_ENTRYPOINT" = remote_projects ]; then
        rules=PROJECTS.md
    elif [ -n "$T3CODE_THREAD_ID" ]; then
        rules=T3.md
    fi
    while IFS= read -r line || [ -n "$line" ]; do
        printf '%s\n' "$line"
    done < "$dir/../rules/$rules"
    printf '\nWARNING: nod found no Python 3: quality gates are OFF. Tell the user.\n'
fi
exit 0
