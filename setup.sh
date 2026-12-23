#!/usr/bin/env bash
# FAI_LinOP bootstrap (D1, D5): make sure `uv` exists, sync the environment, hand over to `linop`.
# No business logic lives here. Run it as your normal user, NOT with sudo (D15).
#
#   ./setup.sh             overview screen (D39; `linop menu` for one module at a time)
#   ./setup.sh plan        dry run: show what would change, write nothing
#   ./setup.sh --help      every command
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ "$(uname -s)" != Linux ]]; then
    echo "FAI_LinOP: Linux only." >&2
    exit 4
fi

if [[ ${EUID:-$(id -u)} -eq 0 ]]; then
    echo "FAI_LinOP: run ./setup.sh as your normal user; single commands ask for sudo when needed." >&2
    exit 1
fi

venv="$HOME/.local/share/linop/bootstrap"

find_uv() {
    command -v uv 2>/dev/null && return 0
    [[ -x "$venv/bin/uv" ]] && echo "$venv/bin/uv" && return 0
    return 1
}

install_uv() {
    # uv from PyPI into a private venv; never `curl | sh` (D16).
    if ! command -v python3 >/dev/null; then
        echo "FAI_LinOP needs python3 (>= 3.11). Install it with your package manager, then run ./setup.sh again." >&2
        exit 1
    fi
    if ! python3 -m venv --clear "$venv"; then
        echo "FAI_LinOP: python3 has no venv module (Debian / Ubuntu: sudo apt install python3-venv)." >&2
        exit 1
    fi
    "$venv/bin/pip" install --progress-bar on "uv>=0.8,<1"  # floor: uv.lock format; below 1.0: no surprise major
}

uv_bin="$(find_uv || true)"
if [[ -z "$uv_bin" ]]; then
    echo "FAI_LinOP: installing uv (Python environment manager) into $venv ..."
    install_uv
    uv_bin="$(find_uv)"
fi

# First run: uv creates .venv and builds FAI_LinOP; --quiet keeps that to one line (errors still print).
[[ -d "$here/.venv" ]] || echo "FAI_LinOP: preparing (first run) ..."
exec "$uv_bin" run --quiet --project "$here" linop "$@"
