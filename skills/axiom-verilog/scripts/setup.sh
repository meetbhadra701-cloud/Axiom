#!/bin/sh
# Installs Axiom: Icarus Verilog and Yosys from your package manager, cocotb in its
# own folder, and an `axiom` command. Run it again to update.
#
#   curl -fsSL https://raw.githubusercontent.com/meetbhadra701-cloud/Axiom/v2/install.sh | sh
#
# It writes to ~/.local/share/axiom and adds one link, named at the end. It asks for your
# password only to install missing packages, or if no folder on your PATH is yours to write.
# To remove it: axiom uninstall
set -eu

main() {  # all of it in one function, so that a download that breaks off runs nothing

HOME_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/axiom"
SOURCE=https://github.com/meetbhadra701-cloud/Axiom/archive/refs/heads/v2.tar.gz

say() { printf '%s\n' "$*"; }
die() { say "axiom: $*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }
as_root() {
    if [ "$(id -u)" = 0 ]; then "$@"
    elif have sudo; then sudo "$@"
    else die "this needs administrator rights, and sudo isn't here. Run as root: $*"
    fi
}

# 1. Icarus Verilog, Yosys and a Python that can make a venv
missing=""
have iverilog || missing="iverilog"
have yosys || missing="$missing yosys"
venv_ok() { have python3 && python3 -c 'import sys, venv, ensurepip; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; }
venv_ok || missing="$missing python"

if [ -n "$missing" ]; then
    say "Installing:$(printf ' %s' $missing)"
    if have brew; then
        brew install $(for m in $missing; do case $m in iverilog) echo icarus-verilog;; *) echo "$m";; esac; done) </dev/null
    elif have apt-get; then
        as_root apt-get update -qq </dev/null
        as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
            $(for m in $missing; do case $m in python) echo python3 python3-venv;; *) echo "$m";; esac; done) </dev/null >/dev/null
    elif have dnf; then
        as_root dnf install -y -q $(for m in $missing; do case $m in python) echo python3;; *) echo "$m";; esac; done) </dev/null
    elif have pacman; then
        as_root pacman -S --needed --noconfirm $missing </dev/null ||
            die "pacman couldn't install$(printf ' %s' $missing). Update your system with pacman -Syu, then run this again."
    else
        die "no apt, dnf, pacman or Homebrew here. Install$(printf ' %s' $missing) yourself, then run this again."
    fi
fi
have iverilog && have yosys && venv_ok || die "Icarus Verilog, Yosys or Python 3.9+ is still missing."

# 2. Axiom itself: from the folder this script is in, or from GitHub
mkdir -p "$HOME_DIR"
here=""
case "$0" in *install.sh | *setup.sh) here=$(cd "$(dirname "$0")" && pwd) ;; esac
if [ -n "$here" ] && [ -f "$here/skills/axiom-verilog/SKILL.md" ]; then skill="$here/skills/axiom-verilog"
elif [ -n "$here" ] && [ -f "$here/../SKILL.md" ]; then skill=$(cd "$here/.." && pwd)
else
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    if have curl; then curl -fsSL "$SOURCE" -o "$tmp/axiom.tar.gz"; else wget -qO "$tmp/axiom.tar.gz" "$SOURCE"; fi
    tar -xzf "$tmp/axiom.tar.gz" -C "$tmp" --strip-components 1
    skill="$tmp/skills/axiom-verilog"
fi
rm -rf "$HOME_DIR/skill.new"
cp -R "$skill" "$HOME_DIR/skill.new"
rm -rf "$HOME_DIR/skill"
mv "$HOME_DIR/skill.new" "$HOME_DIR/skill"

# 3. cocotb, apart from your own Python packages
if ! "$HOME_DIR/venv/bin/python" -c 'import cocotb' 2>/dev/null; then
    say "Installing: cocotb"
    python3 -m venv --clear "$HOME_DIR/venv"
    "$HOME_DIR/venv/bin/python" -m pip install -q --disable-pip-version-check --only-binary :all: 'cocotb>=2.0,<3' ||
        die "pip couldn't install cocotb. It has no ready-made package for $(uname -s) $(uname -m) with this Python."
fi

# The simulator loads Python as a shared library, which Debian and Ubuntu package separately.
libpython() { "$HOME_DIR/venv/bin/python" -c 'import sys, find_libpython as f; sys.exit(not f.find_libpython())'; }
if ! libpython && have apt-get; then
    as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
        "libpython$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')" </dev/null >/dev/null
fi
libpython || die "this Python has no shared library (libpython), which cocotb needs. Try your system's own python3."

# 4. the axiom command, somewhere already on PATH
cat > "$HOME_DIR/axiom" <<RUN
#!/bin/sh
exec "$HOME_DIR/venv/bin/python" "$HOME_DIR/skill/scripts/axiom.py" "\$@"
RUN
chmod +x "$HOME_DIR/axiom"

on_path() { case ":$PATH:" in *":$1:"*) return 0 ;; *) return 1 ;; esac; }
name=axiom
old=$(command -v axiom || true)
if [ -n "$old" ] && [ "$(readlink "$old" || true)" != "$HOME_DIR/axiom" ]; then
    name=axiom-verilog
    say "You already have another program called axiom, so this one is called axiom-verilog."
fi
if on_path "$HOME/.local/bin"; then bin="$HOME/.local/bin"
elif have brew; then bin="$(brew --prefix)/bin"
else bin=/usr/local/bin
fi
mkdir -p "$bin" 2>/dev/null || true
if [ -w "$bin" ]; then ln -sf "$HOME_DIR/axiom" "$bin/$name"
else as_root ln -sf "$HOME_DIR/axiom" "$bin/$name"
fi

say ""
say "Installed $bin/$name. See it work:"
say ""
say "  $name demo"
say ""
say "To remove it later: $name uninstall"
}

main "$@"
