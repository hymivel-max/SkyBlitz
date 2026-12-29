#!/usr/bin/env bash
# SkyBlitz — Linux Launcher Script
# Usage:
#   ./SkyBlitz.sh             Launch SkyBlitz GUI (creates .venv / checks deps if needed)
#   ./SkyBlitz.sh --install   Create .venv and install dependencies cleanly
#   ./SkyBlitz.sh --cli ...   Launch SkyBlitz CLI with remaining arguments
#   ./SkyBlitz.sh --doctor    Run environment diagnostics

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

export PYTHONPATH="${SCRIPT_DIR}/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONUNBUFFERED=1
export PYTHONIOENCODING=utf-8

pick_python() {
    if [[ -n "${VIRTUAL_ENV:-}" && -x "${VIRTUAL_ENV}/bin/python" ]]; then
        printf '%s\n' "${VIRTUAL_ENV}/bin/python"
        return 0
    fi
    if [[ -x "${SCRIPT_DIR}/.venv/bin/python" ]]; then
        printf '%s\n' "${SCRIPT_DIR}/.venv/bin/python"
        return 0
    fi
    if command -v python3 >/dev/null 2>&1; then
        command -v python3
        return 0
    fi
    if command -v python >/dev/null 2>&1; then
        command -v python
        return 0
    fi
    return 1
}

if ! PY="$(pick_python)"; then
    echo "Error: Python 3.10+ was not found in PATH. Install python3 and try again." >&2
    exit 1
fi

install_deps() {
    local target_py="$PY"
    if [[ ! -x "${SCRIPT_DIR}/.venv/bin/python" && -z "${VIRTUAL_ENV:-}" ]]; then
        echo "Creating virtual environment in ${SCRIPT_DIR}/.venv ..."
        "$PY" -m venv "${SCRIPT_DIR}/.venv"
        target_py="${SCRIPT_DIR}/.venv/bin/python"
    fi
    echo "Installing SkyBlitz dependencies via ${target_py} ..."
    "$target_py" -m pip install --upgrade pip
    if [[ -f "${SCRIPT_DIR}/pyproject.toml" ]]; then
        "$target_py" -m pip install -e "${SCRIPT_DIR}"
    fi
    "$target_py" -m pip install PySide6-Essentials pillow mss websockets sounddevice
    PY="$target_py"
    echo "SkyBlitz Linux environment is ready."
}

case "${1:-}" in
    --help|-h)
        sed -n '2,8p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
        exit 0
        ;;
    --install)
        install_deps
        shift || true
        if [[ $# -eq 0 ]]; then
            exit 0
        fi
        ;;
    --cli)
        shift
        exec "$PY" -m skyblitz.cli "$@"
        ;;
    --doctor)
        shift
        exec "$PY" -m skyblitz.cli doctor "$@"
        ;;
esac

if ! "$PY" -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('websockets') else 1)" 2>/dev/null; then
    echo "Missing Python dependencies detected. Run './SkyBlitz.sh --install' first." >&2
    exit 1
fi

if [[ -z "${DISPLAY:-}" && -z "${WAYLAND_DISPLAY:-}" ]]; then
    echo "No X11/Wayland display detected; starting SkyBlitz CLI instead of GUI."
    exec "$PY" -m skyblitz.cli "$@"
fi

if "$PY" -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('PySide6') else 1)" 2>/dev/null; then
    exec "$PY" -m skyblitz.gui "$@"
elif "$PY" -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('tkinter') else 1)" 2>/dev/null; then
    echo "PySide6 not found; launching Tkinter fallback GUI (run './SkyBlitz.sh --install' for 60 FPS Qt6 UI)."
    exec "$PY" -m skyblitz.gui "$@"
else
    echo "No GUI toolkit found (PySide6/tkinter); launching SkyBlitz CLI."
    exec "$PY" -m skyblitz.cli "$@"
fi
