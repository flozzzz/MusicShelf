#!/bin/sh
# MusicShelf for Linux, NixOS and macOS. Run with sh or bash.
set -eu
unset CDPATH PYTHONPATH PYTHONHOME
cd -P -- "$(dirname -- "$0")"
if [ ! -f ./MusicShelf.py ]; then
    echo "MusicShelf.py is missing. Extract the entire archive next to start.sh." >&2
    exit 1
fi

# Use a single Python environment from nixpkgs on NixOS.
if [ -e /etc/NIXOS ] || grep -Eq '^ID="?nixos"?$' /etc/os-release 2>/dev/null; then
    echo "MusicShelf - Loading the Python environment from nixpkgs..."
    if command -v nix-shell >/dev/null 2>&1 && nix-instantiate --find-file nixpkgs >/dev/null 2>&1; then
        exec nix-shell -p 'python3.withPackages (ps: [ ps.numpy ps.av ])' \
            --run 'exec python3 -P -s -X utf8 ./MusicShelf.py --ready'
    fi
    if command -v nix >/dev/null 2>&1; then
        exec nix --extra-experimental-features 'nix-command flakes' shell --impure \
            --expr 'let pkgs = builtins.getAttr builtins.currentSystem (builtins.getFlake "nixpkgs").legacyPackages; in pkgs.python3.withPackages (ps: [ ps.numpy ps.av ])' \
            --command python3 -P -s -X utf8 ./MusicShelf.py --ready
    fi
    echo "NixOS requires Nix with access to nixpkgs." >&2
    exit 1
fi

for py in python3 python3.12 python3.13 python3.14 python3.11 python; do
    if command -v "$py" >/dev/null 2>&1 &&
        "$py" -I -c 'import sys, venv; sys.exit(not ((3, 11) <= sys.version_info[:2] <= (3, 14) and sys.maxsize > 2**32))' >/dev/null 2>&1; then
        exec "$py" -I -X utf8 ./MusicShelf.py
    fi
done
echo "Install 64-bit Python 3.11-3.14 with venv, then run sh start.sh again." >&2
exit 1
