#!/bin/sh
set -eu

VERSION=""
PREFIX="${DOWNCROC_PREFIX:-$HOME/.local}"
WHEEL=""
RUN_INIT=1

usage() {
    cat <<'EOF'
install downcroc from a wheel or the package index

usage: install.sh [options]

options:
  --wheel PATH    install this .whl file
  --version VER   install a release version (default: latest release)
  --prefix DIR    install under DIR (default: ~/.local)
  --no-init       do not run downcroc init
  -h, --help      show this help

environment:
  DOWNCROC_PREFIX  same as --prefix
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --wheel)
            [ $# -ge 2 ] || { echo "install.sh: --wheel needs a path" >&2; exit 2; }
            WHEEL="$2"
            shift 2
            ;;
        --version)
            [ $# -ge 2 ] || { echo "install.sh: --version needs a version" >&2; exit 2; }
            VERSION="$2"
            shift 2
            ;;
        --prefix)
            [ $# -ge 2 ] || { echo "install.sh: --prefix needs a path" >&2; exit 2; }
            PREFIX="$2"
            shift 2
            ;;
        --no-init)
            RUN_INIT=0
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "install.sh: unknown argument: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

latest_version() {
    target=$(curl -fsSL -o /dev/null -w '%{url_effective}' \
        https://github.com/Logisite/downcroc/releases/latest) || return 1
    case "$target" in
        */tag/v*) printf '%s\n' "${target##*/tag/v}" ;;
        *) return 1 ;;
    esac
}

if [ -z "$VERSION" ] && [ -z "$WHEEL" ] && [ -z "${DOWNCROC_WHEEL_URL:-}" ]; then
    VERSION=$(latest_version) || {
        echo "install.sh: could not resolve the latest release" >&2
        exit 1
    }
fi

PYTHON=""
for candidate in python3.14 python3 python; do
    if command -v "$candidate" >/dev/null 2>&1; then
        if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 14) else 1)' 2>/dev/null; then
            PYTHON="$candidate"
            break
        fi
    fi
done

case "$VERSION" in
    "") ;;
    *[!0-9A-Za-z.+_-]*)
        echo "install.sh: invalid version: $VERSION" >&2
        exit 2
        ;;
esac

case "$PREFIX" in
    /*) ;;
    *) PREFIX="$(pwd)/$PREFIX" ;;
esac

RELEASE_WHEEL="https://github.com/Logisite/downcroc/releases/download/v${VERSION}/downcroc-${VERSION}-py3-none-any.whl"

if [ -z "$PYTHON" ]; then
    echo "install.sh: Python 3.14 or newer is required" >&2
    exit 1
fi

if [ -n "$WHEEL" ] && [ ! -f "$WHEEL" ]; then
    echo "install.sh: wheel not found: $WHEEL" >&2
    exit 1
fi

VERSIONS="$PREFIX/share/downcroc"
VENV="$VERSIONS/venv"
BIN="$PREFIX/bin"

mkdir -p "$VERSIONS" "$BIN"

if [ -z "$VERSION" ] && [ -n "$WHEEL" ]; then
    base=$(basename "$WHEEL")
    case "$base" in
        downcroc-*-py3-none-any.whl)
            VERSION=${base#downcroc-}
            VERSION=${VERSION%-py3-none-any.whl}
            ;;
        *)
            echo "install.sh: the wheel name must be downcroc-<version>-py3-none-any.whl" >&2
            exit 2
            ;;
    esac
fi
if [ -z "$VERSION" ]; then
    VERSION="manual-$(date +%Y%m%d%H%M%S)"
fi
case "$VERSION" in
    *[!0-9A-Za-z.+_-]*)
        echo "install.sh: invalid version: $VERSION" >&2
        exit 2
        ;;
esac

VERSION_DIR="$VERSIONS/venv-$VERSION"
if [ -e "$VERSION_DIR" ]; then
    VERSION_DIR="$VERSIONS/venv-$VERSION-$(date +%Y%m%d%H%M%S)"
fi
MIGRATED=""
PREVIOUS=""

if [ -x "$VENV/bin/downcroc" ]; then
    "$VENV/bin/downcroc" service stop >/dev/null 2>&1 || true
fi

if [ -L "$VENV" ]; then
    PREVIOUS=$(cd "$VENV" 2>/dev/null && pwd -P || true)
elif [ -d "$VENV" ]; then
    old_version=$("$VENV/bin/downcroc" --version 2>/dev/null | awk '{print $NF}' || true)
    case "$old_version" in
        ""|*[!0-9A-Za-z.+_-]*) old_version="legacy-$(date +%Y%m%d%H%M%S)" ;;
    esac
    MIGRATED="$VERSIONS/venv-$old_version"
    if [ -e "$MIGRATED" ]; then
        MIGRATED="$VERSIONS/venv-$old_version-$(date +%Y%m%d%H%M%S)"
    fi
    mv "$VENV" "$MIGRATED"
    PREVIOUS="$MIGRATED"
fi

cleanup() {
    status=$?
    trap - EXIT
    if [ "$status" -ne 0 ]; then
        if [ -n "$VERSION_DIR" ] && [ -d "$VERSION_DIR" ]; then
            rm -rf "$VERSION_DIR" || true
        fi
        if [ -n "$PREVIOUS" ] && [ -d "$PREVIOUS" ]; then
            ln -sfn "$PREVIOUS" "$VENV" || true
        fi
        if [ -L "$VENV" ] && [ ! -e "$VENV" ]; then
            rm -f "$VENV" || true
        fi
        if [ -n "$MIGRATED" ] && [ -d "$MIGRATED" ] && [ ! -e "$VENV" ]; then
            mv "$MIGRATED" "$VENV" || true
        fi
    fi
    exit "$status"
}
trap cleanup EXIT

"$PYTHON" -m venv "$VERSION_DIR"

if [ -n "$WHEEL" ]; then
    "$VERSION_DIR/bin/python" -m pip install --upgrade "$WHEEL"
else
    SOURCE="${DOWNCROC_WHEEL_URL:-$RELEASE_WHEEL}"
    "$VERSION_DIR/bin/python" -m pip install --upgrade "$SOURCE"
fi

# A base-Python upgrade can leave the venv's python/python3/pythonX.Y links
# dangling or pointing at a removed interpreter. Pin them to the interpreter
# chosen for this install and verify the environment before declaring success.
if [ -n "$PYTHON" ] && [ -d "$VERSION_DIR/bin" ]; then
    # Resolve through PATH first: realpath on a bare name such as "python3"
    # would resolve against the current directory, not the PATH entry.
    PYTHON_BIN=$(command -v "$PYTHON" 2>/dev/null || printf '%s' "$PYTHON")
    command -v realpath >/dev/null 2>&1 && RESOLVED_PYTHON=$(realpath "$PYTHON_BIN") || RESOLVED_PYTHON="$PYTHON_BIN"
    for link in python python3 "$($RESOLVED_PYTHON -c 'import sys; print("python%d.%d" % sys.version_info[:2])' 2>/dev/null)"; do
        [ -n "$link" ] || continue
        rm -f "$VERSION_DIR/bin/$link"
        ln -s "$RESOLVED_PYTHON" "$VERSION_DIR/bin/$link"
    done
fi

if ! "$VERSION_DIR/bin/python" -c 'import downcroc.cli.main' >/dev/null 2>&1; then
    echo "install.sh: the virtual environment is not healthy" >&2
    echo "install.sh: rerun with --wheel or check that Python 3.14+ is available" >&2
    exit 1
fi

version_name=$(basename "$VERSION_DIR")
ln -sfn "$version_name" "$VENV"

if ! "$VERSION_DIR/bin/python" -c 'import os,sys; p=open(sys.argv[1]).readline().strip()[2:]; sys.exit(0 if os.path.exists(p) else 1)' "$VERSION_DIR/bin/downcroc"; then
    echo "install.sh: the console script interpreter is not executable" >&2
    exit 1
fi

ln -sfn "$VENV/bin/downcroc" "$BIN/downcroc"

keep_previous=""
if [ -n "$PREVIOUS" ]; then
    keep_previous=$(basename "$PREVIOUS")
fi
for dir in "$VERSIONS"/venv-*; do
    [ -d "$dir" ] || continue
    name=$(basename "$dir")
    if [ "$name" = "$version_name" ]; then
        continue
    fi
    if [ -n "$keep_previous" ] && [ "$name" = "$keep_previous" ]; then
        continue
    fi
    rm -rf "$dir" || true
done

echo
"$BIN/downcroc" --version
echo "installed  $BIN/downcroc"

case ":$PATH:" in
    *":$BIN:"*) ;;
    *) echo "add to PATH: export PATH=\"$BIN:\$PATH\"" ;;
esac

if [ "$RUN_INIT" -eq 1 ]; then
    echo "next: downcroc init"
fi
