#!/bin/bash
# Offline operations only. The operator must stop the unit and all CLI jobs first.
set -euo pipefail
export PATH=/usr/bin:/bin
unset TAR_OPTIONS
umask 077

if [[ $# != 3 ]]; then
    echo "usage: $0 backup BASE NEW.tar | restore TRUSTED.tar NEW-DIR | select BASE RELEASE" >&2
    exit 2
fi
case "$1" in
    backup)
        # Never follow symlinks into other trees. Use a private, external directory.
        for d in service t removed; do
            [[ -d "$2/$d" && ! -L "$2/$d" ]] || exit 1
        done
        [[ -f "$2/site.json" && ! -L "$2/site.json" ]] || exit 1
        [[ "$(realpath -m -- "$3")" != "$(realpath -- "$2")/"* ]] || exit 1
        # Publish only a completed archive and never replace a previous one.
        tmp=$(mktemp -- "$3.partial.XXXXXXXX")
        trap 'rm -f -- "$tmp"' EXIT
        tar --numeric-owner -C "$2" -cf - service t removed site.json > "$tmp"
        ln -T -- "$tmp" "$3"
        ;;
    restore)
        # Only a trusted, verified archive, into a fresh private staging directory.
        mkdir -m 700 -- "$3"
        tar --numeric-owner -C "$3" -xpf - < "$2"
        for d in service t removed; do
            [[ -d "$3/$d" && ! -L "$3/$d" ]] || exit 1
        done
        [[ -f "$3/site.json" && ! -L "$3/site.json" ]]
        ;;
    select)
        [[ "$3" =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ && "$3" != current ]] || exit 2
        cd -- "$2/code"
        [[ ! -L "$3" && -f "$3/stick-server/testers/signin_page.py" ]] || exit 1
        [[ ! -e current || -L current ]] || exit 1
        ln -s -- "$3" ".next-$$"
        mv -Tf -- ".next-$$" current
        ;;
    *) echo "unknown operation" >&2; exit 2 ;;
esac
