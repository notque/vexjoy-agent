#!/bin/sh
# Run a toolkit hook with python 3.10+: sh "$HOME/.claude/hooks/lib/pyrun.sh" <hook.py> [args]
#
# Every hook command goes through this script, so the command string holds no
# machine path (the repo and installed settings stay identical, and Claude Code
# dedupes them) and its first path is inside hooks/ (every vexinstall version
# owns the entry). Order: the installer pin, python3.14..python3.10 on PATH,
# /opt/homebrew/bin/python3, /usr/local/bin/python3, then python3. Shims are
# skipped: a pyenv shim for a missing version exits 127, which fails open. A
# pick older than 3.10 still meets the guard at the top of every hook, which
# re-execs under a python3.1x or blocks. Layout: docs/installer-layout.md.
#
# A missing hook file exits 1, never 2: python on a missing script exits 2, which Claude Code
# reads as a PreToolUse block, so one hook registered ahead of its file stops every tool call,
# including the install that would fix it.

if [ -n "$1" ] && [ ! -e "$1" ]; then
    root=$(sed -n 's/.*"source_root": *"\([^"]*\)".*/\1/p' "$HOME/.claude/vexjoy/ledger.json" 2>/dev/null | head -n 1)
    [ -n "$root" ] || root="<your vexjoy-agent clone>"
    printf '%s\n' "[vexjoy] hook file $1 is missing (not deployed); skipped. Fix: git -C '$root' pull --ff-only && '$root/install.sh'" >&2
    exit 1
fi

# The installer pin, resolved before the gate so vexgate can run python itself (no second sh).
# Builtins only, so the gate's skip path forks nothing extra. Empty when the pin is unusable.
py=
p="$HOME/.claude/vexjoy/bin/python3"
if [ -L "$p" ]; then
    [ -x "$p" ] && py=$p
elif [ -f "$p" ] && [ -x "$p" ]; then
    # A regular file here is a script pin (hosts that refuse symlinks) that names its python on line 3.
    # Use that python directly, and only while it exists (as a dangling symlink fails -x), so the
    # fallbacks below still run and the sync hook can repair the pin. A file naming no absolute
    # python is never run.
    t=
    n=0
    while [ "$n" -lt 3 ] && IFS= read -r line; do
        n=$((n + 1))
        case $line in
            "# vexjoy-python-target: "*)
                t=${line#"# vexjoy-python-target: "}
                break
                ;;
        esac
    done <"$p"
    case $t in
        /* | [A-Za-z]:/*) [ -x "$t" ] && py=$t ;;
    esac
fi

# Fast path (hooks/gate/README.md): vexgate answers the common no-op call without python and
# runs python itself for the rest: the pin above, handed over as VEXJOY_GATE_PY, or else this
# script again with VEXJOY_GATE_INNER=1. No binary, no change. Only hooks with a vexgate rule go
# there (the list matches hooks/gate/rules.go; a Go test checks).
unset VEXJOY_GATE_PY
if [ -z "$VEXJOY_GATE_INNER" ]; then
    case ${1##*/} in
        pretool-branch-safety.py | ci-merge-gate.py | pretool-review-before-push-gate.py | \
            pretool-ruff-format-gate.py | pretool-private-name-leak-gate.py | security-review-hook.py | \
            pretool-commit-verification-gate.py | adr-lifecycle-on-merge.py | posttool-rename-sweep.py | \
            posttool-bash-injection-scan.py | posttool-session-reads.py)
            for g in "$HOME/.claude/vexjoy/bin/vexgate" "$HOME/.claude/vexjoy/bin/vexgate.exe"; do
                if [ -f "$g" ] && [ -x "$g" ]; then
                    if [ -n "$py" ]; then
                        VEXJOY_GATE_PY=$py
                        export VEXJOY_GATE_PY
                    fi
                    exec "$g" --pyrun "$0" "$@"
                fi
            done
            ;;
    esac
fi
unset VEXJOY_GATE_INNER VEXJOY_GATE_PY

# Launcher (hookrun.py, beside this script): a .py target runs from cached bytecode instead of
# being recompiled on every call. VEXJOY_HOOKRUN=off, or no readable hookrun.py, runs it directly.
if [ "$VEXJOY_HOOKRUN" != off ]; then
    case $1 in
        *.py)
            case $0 in
                */*) hr=${0%/*}/hookrun.py ;;
                *) hr=hookrun.py ;;
            esac
            [ -f "$hr" ] && [ -r "$hr" ] && set -- "$hr" "$@"
            ;;
    esac
fi

[ -n "$py" ] && exec "$py" "$@"
for name in python3.14 python3.13 python3.12 python3.11 python3.10 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
    p=$(command -v "$name" 2>/dev/null) || continue
    case "$p" in
        */shims/*) continue ;;
    esac
    [ -x "$p" ] && exec "$p" "$@"
done
command -v python3 >/dev/null 2>&1 && exec python3 "$@"
exec python "$@"
