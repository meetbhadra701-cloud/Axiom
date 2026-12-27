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

# packages NAME=PACKAGE...: what a package manager calls the missing tools
packages() {
    for m in $missing; do
        for p in "$@"; do
            if [ "${p%%=*}" = "$m" ]; then m=${p#*=}; fi
        done
        printf '%s ' $m
    done
}

if [ -n "$missing" ]; then
    say "Installing:$(printf ' %s' $missing)"
    if have brew; then
        brew install $(packages iverilog=icarus-verilog) </dev/null
    elif have apt-get; then
        as_root apt-get update -qq </dev/null
        as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
            $(packages "python=python3 python3-venv") </dev/null >/dev/null
    elif have dnf; then
        as_root dnf install -y -q $(packages python=python3) </dev/null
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

# 3. cocotb, apart from your own Python packages. A brand-new Python may not have it yet,
# so an older one is tried next.
add_cocotb() {
    for py in python3 python3.14 python3.13 python3.12 python3.11; do
        have $py || continue
        "$py" -m venv --clear "$HOME_DIR/venv" >"$HOME_DIR/pip.log" 2>&1 &&
            "$HOME_DIR/venv/bin/python" -m pip install -q --disable-pip-version-check \
                --only-binary :all: 'cocotb>=2.0,<3' >>"$HOME_DIR/pip.log" 2>&1 && return 0
    done
    return 1
}
if ! "$HOME_DIR/venv/bin/python" -c 'import cocotb' 2>/dev/null; then
    say "Installing: cocotb"
    if ! add_cocotb; then
        if have dnf; then say "Installing: python3.13"; as_root dnf install -y -q python3.13 </dev/null || true
        elif have brew; then say "Installing: python@3.13"; brew install -q python@3.13 </dev/null || true
        fi
        add_cocotb || { cat "$HOME_DIR/pip.log" >&2; die "cocotb could not be installed for $(uname -s) $(uname -m)."; }
    fi
fi

# The simulator loads Python as a shared library, which Debian and Ubuntu package separately.
libpython() { "$HOME_DIR/venv/bin/python" -c 'import sys, find_libpython as f; sys.exit(not f.find_libpython())'; }
if ! libpython && have apt-get; then
    as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
        "libpython$("$HOME_DIR/venv/bin/python" -c 'import sys; print("%d.%d" % sys.version_info[:2])')" </dev/null >/dev/null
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
