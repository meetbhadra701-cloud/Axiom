#!/usr/bin/env python3
"""Find out which bugs your Verilog tests would miss.

  axiom demo             see it work on a small UART (about 10 seconds)
  axiom mutate MODULE    plant faults in MODULE and list the ones your tests miss
  axiom verify MODULE    the same, plus a build check and a report in reports/

  axiom sim MODULE       only run the tests
  axiom check MODULE     only the build check: latches, loops, multiple drivers
  axiom doctor           are the tools installed?
  axiom uninstall        remove Axiom from this computer

To get tests from someone who never saw the code:
  axiom handoff MODULE   make a folder with the spec and the port list, and no RTL
  axiom accept MODULE    bring the finished tests back
  axiom freeze MODULE    one agent only: lock the tests before the RTL exists

Run it in your project folder. It finds the file that defines MODULE, the files it
needs and its cocotb tests. In a Tiny Tapeout project you can leave MODULE out.
Everything runs on this machine. Nothing is sent anywhere.
"""
from __future__ import annotations

import argparse
import ast
import concurrent.futures as cf
import datetime as dt
import difflib
import hashlib
import json
import os
import random
import re
import shutil
import signal
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mutants as mutate_lib  # noqa: E402
import prove  # noqa: E402

VERSION = "2.0.1"
HOME = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "axiom"
TMP = Path(tempfile.gettempdir())
RESETS = re.compile(r"^(i_|in_)?(a?rst|a?reset|sys_rst|clr)(_?n|_?ni|b)?(_i)?$", re.I)
CLOCKS = re.compile(r"^(i_|in_)?(clk|clock|sys_clk|aclk)(_i)?$", re.I)


class Stop(Exception):
    """A problem the user can act on."""


# ---------------------------------------------------------------- project

SKIP_DIRS = {".git", ".axiom", "node_modules", "venv", ".venv", "sim_build", "build", "obj_dir", "runs", "site-packages"}


def index(roots: list[Path]) -> dict[str, list[Path]]:
    """Which files define which modules, for every Verilog file in the project."""
    found: dict[str, list[Path]] = {}
    for folder, dirs, files in (step for root in roots for step in os.walk(root)):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            if name.endswith((".v", ".sv")):
                path = Path(folder) / name
                try:
                    text = mutate_lib.mask(text_of(path))
                except OSError:
                    continue
                for m in re.finditer(r"^\s*(?:module|package)\s+(?:automatic\s+)?(\w+)", text, re.M):
                    found.setdefault(m[1], []).append(path)
    return found


class Project:
    def __init__(self, a):
        self.root = Path(a.root).resolve()
        if not self.root.is_dir():
            raise Stop(f"There is no folder {self.root}.")
        if a.module and re.search(r"\.s?v$", a.module):  # a file: `axiom mutate rtl/fifo.v`
            path, a.module = a.module, Path(a.module).stem
            if (self.root / path).is_file() and len(index([self.root]).get(a.module, [])) != 1:
                a.rtl = a.rtl or path
        if a.module and not re.fullmatch(r"[A-Za-z_][\w$]*", a.module):
            raise Stop(f"{a.module!r} can't be a module name. Give the name that follows `module` in the file.")
        tt = self._tiny_tapeout()
        self.dirs = [self.root / "src", self.root / "test"] if tt else [self.root]
        self.mod = a.module or tt.get("design")
        if a.module and tt and self._own_tests():
            tt = {"wrapper": f"tb_{a.module}"} if f"tb_{a.module}" in index(self.dirs) else {}
        if not self.mod:
            raise Stop("Name a module, for example: axiom mutate fifo")
        self.dir = self.root / ".axiom" / self.mod
        self.state = self._read(self.dir / "state.json")
        cfg = self.state.setdefault("config", {})
        again = [f"--{k} {v}" for k, v in cfg.items() if isinstance(v, str) and not getattr(a, k, None) and k not in tt]
        again += [f"{o} {v}" for k, o, x in (("src", "--src", a.src), ("include", "-I", a.include)) if not x for v in cfg.get(k, [])]
        again += [f"-P {k}={v}" for k, v in cfg.get("params", {}).items() if not a.param]
        if again:
            print(f"Same options as last time: {' '.join(again)}\nTo forget them, delete {self.dir / 'state.json'}.", file=sys.stderr)
        for key, value in tt.items():
            cfg.setdefault(key, value)
        for key in ("rtl", "tb", "spec", "reset", "clock", "sim", "design", "wrapper"):
            if getattr(a, key, None):
                cfg[key] = getattr(a, key)
        if a.src:
            cfg["src"] = a.src
        if a.include:
            cfg["include"] = a.include
        if a.param:
            bad = [p for p in a.param if "=" not in p]
            if bad:
                raise Stop(f"Write a parameter as NAME=VALUE, not {bad[0]!r}.")
            cfg["params"] = dict(p.split("=", 1) for p in a.param)
        self.cfg = cfg
        self.params = cfg.get("params", {})
        self.includes = [self._abs(p) for p in cfg.get("include", [])]
        if len(self.dirs) == 2 and self.dirs[0] not in self.includes:
            self.includes.append(self.dirs[0])  # the Tiny Tapeout Makefile passes -I../src too
        self.sim = cfg.get("sim", "icarus")
        # design: the module whose outputs count. wrapper: a Verilog testbench that cocotb loads.
        self.design = cfg.get("design", self.mod)
        self.wrapper = cfg.get("wrapper")
        self._index = None
        self._sources = None

    def _tiny_tapeout(self) -> dict:
        """The Tiny Tapeout template has a fixed layout, so nothing needs to be typed."""
        info = self.root / "info.yaml"
        if not (info.is_file() and (self.root / "test" / "tb.v").is_file() and (self.root / "test" / "test.py").is_file()):
            return {}
        m = re.search(r"^\s*top_module:\s*[\"']?(\w+)", info.read_text(errors="replace"), re.M)
        return {"design": m[1], "wrapper": "tb", "tb": "test/test.py"} if m else {}

    @staticmethod
    def _read(p: Path) -> dict:
        try:
            return json.loads(p.read_text()) if p.exists() else {}
        except ValueError:  # cut short by a crash
            return {}

    def _abs(self, p) -> Path:
        return (self.root / p).resolve()

    def rel(self, f: Path) -> str:
        return str(f.relative_to(self.root)) if self.root in f.parents else str(f)

    def save(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.root / ".axiom" / ".gitignore").write_text("*\n")
        (self.dir / "state.json").write_text(json.dumps(self.state, indent=2) + "\n")

    def _find(self, key: str, options: list[str], what: str) -> Path:
        tries = [self.cfg[key]] if key in self.cfg else options
        for t in tries:
            if self._abs(t).is_file():
                return self._abs(t)
        raise Stop(f"No {what} found for {self.mod}. Looked for: {', '.join(tries)}.\nPoint to it with --{key} PATH.")

    @property
    def modules(self) -> dict[str, list[Path]]:
        if self._index is None:
            self._index = index(self.dirs)
        return self._index

    def _defines(self, name: str, near: Path | None = None) -> Path:
        files = self.modules.get(name, [])
        best = [f for f in files if f.stem == name] or files
        if near and len(best) > 1:
            best = [f for f in best if f.parent == near.parent] or best
        if len({f.read_bytes() for f in best}) == 1:
            best = best[:1]
        if not best:
            near_miss = difflib.get_close_matches(name, self.modules, 1)
            raise Stop(f"No Verilog file in {self.root} defines a module called {name}.\n"
                       + (f"Did you mean {near_miss[0]}?\n" if near_miss else "") + "Run this in your project folder, or point to the file with --rtl PATH.")
        if len(best) > 1:
            raise Stop(f"{name} is defined in more than one file: {', '.join(self.rel(f) for f in best)}.\n"
                       "Choose one with --rtl PATH.")
        return best[0]

    @property
    def rtl(self) -> Path:
        if "rtl" in self.cfg:
            return self._find("rtl", [], "RTL file")
        for t in (f"rtl/{self.mod}.v", f"rtl/{self.mod}.sv"):
            if self._abs(t).is_file():
                return self._abs(t)
        return self._defines(self.mod)

    def _own_tests(self, mod: str | None = None) -> list[Path]:
        """cocotb files named after the module."""
        mod = mod or self.mod
        names = {f"test_{mod}.py", f"{mod}_tests.py", f"{mod}_test.py", f"tb_{mod}.py"}
        return [Path(d) / f for top in self.dirs for d, _, files in os.walk(top)
                if not set(Path(d).relative_to(self.root).parts) & SKIP_DIRS for f in sorted(files) if f in names]

    @property
    def tb(self) -> Path:
        if "tb" not in self.cfg:
            hits = self._own_tests() or self._own_tests(self.design)
            if len(hits) == 1:
                return hits[0].resolve()
            if len(hits) > 1 and not self._abs(f"tb/test_{self.mod}.py").is_file():
                raise Stop(f"More than one test file fits {self.mod}: {', '.join(self.rel(h) for h in sorted(hits))}.\n"
                           "Choose one with --tb PATH.")
        if "tb" not in self.cfg and not self._abs(f"tb/test_{self.mod}.py").is_file():
            raise Stop(f"No cocotb tests found: there is no test_{self.mod}.py anywhere in {self.root}.\n"
                       "Run this in your project's top folder. If the file has another name, add --tb PATH.\n"
                       "If your testbench is in Verilog, Axiom can't grade it: it runs cocotb tests, which are in Python.\n"
                       "No tests yet? An AI agent with the Axiom skill can write them from a spec.")
        return self._find("tb", [f"tb/test_{self.mod}.py"], "cocotb test file")

    @property
    def spec(self) -> Path:
        return self._find("spec", [f"spec/{self.mod}.md", f"spec/{self.mod}_spec.md", f"docs/{self.mod}.md"], "spec")

    @property
    def sources(self) -> list[Path]:
        """Every file the design needs, with the file under test last."""
        if self._sources is None:
            main = self.rtl
            if "src" in self.cfg:
                files = [self._abs(s) for s in self.cfg["src"]]
            else:
                files, todo = [], [main]
                for name in (self.design, self.wrapper):
                    if name and name != self.mod:
                        todo.append(self._defines(name, near=main))
                while todo:
                    f = todo.pop()
                    if f in files:
                        continue
                    files.append(f)
                    words = set(re.findall(r"[A-Za-z_]\w*", mutate_lib.mask(text_of(f))))
                    own = {n for n, fs in self.modules.items() if f in fs}
                    for name in sorted((words & self.modules.keys()) - own):
                        if not any(g in files or g in todo for g in self.modules[name]):
                            todo.append(self._defines(name, near=f))
            # packages first, then everything else, then the file under test
            files = [f for f in dict.fromkeys(files) if f != main]
            files.sort(key=lambda f: not re.search(r"^\s*package\s", text_of(f), re.M))
            self._sources = files + [main]
        return self._sources

    @property
    def synth(self) -> list[Path]:
        """The same without the Verilog testbench, which can't be synthesized."""
        bench = self._defines(self.wrapper) if self.wrapper and self.wrapper in self.modules else None
        return [f for f in self.sources if f != bench]

    @property
    def data(self) -> list[tuple[str, Path]]:
        """Files that $readmemh and $readmemb load, so that every run can find them."""
        out = {}
        for f in self.sources:
            for name in re.findall(r"\$readmem[hb]\s*\(\s*\"([^\"]+)\"", text_of(f)):
                for base in (self.root, self.tb.parent, f.parent):
                    if (base / name).is_file() and not name.startswith(("/", "..")):
                        out[name] = (base / name).resolve()
                        break
        return list(out.items())


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run(cmd, timeout=120, **kw):
    return prove.call(cmd, timeout, **kw)


def text_of(p: Path) -> str:
    """Verilog as text. Latin-1 for old files, since every byte is valid there."""
    raw = p.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    return text.replace("\r\n", "\n")


# ---------------------------------------------------------------- tools

def cocotb_python() -> str | None:
    """A Python that has cocotb: $AXIOM_PYTHON, the project's venv, this one, or Axiom's own."""
    names = [os.environ.get("AXIOM_PYTHON")]
    for base in (Path.cwd(), *Path.cwd().parents[:2]):
        names += [str(base / v / "bin" / "python") for v in (".venv", "venv")]
    names += [sys.executable, shutil.which("python3"), str(HOME / "venv" / "bin" / "python")]
    for n in names:
        if n and Path(n).exists() and run([n, "-c", "import cocotb"], 30).returncode == 0:
            return n
    return None


def tool_versions() -> dict:
    out = {}
    for name, cmd in (("iverilog", ["iverilog", "-V"]), ("yosys", ["yosys", "-V"]), ("verilator", ["verilator", "--version"])):
        if shutil.which(name):
            first = (run(cmd, 20).stdout.strip().splitlines() or ["?"])[0]
            m = re.search(r"\d+\.\d+\S*", first)
            out[name] = m[0] if m else first
    py = cocotb_python()
    if py:
        out["cocotb"] = run([py, "-c", "import cocotb;print(cocotb.__version__)"], 30).stdout.strip()
    return out


def need(*names):
    have = tool_versions()
    missing = [n for n in names if n not in have]
    if missing:
        raise Stop(f"Missing: {', '.join(missing)}. To install: sh {HERE / 'setup.sh'}")


def cmd_doctor(_):
    have = tool_versions()
    needed = {"iverilog": "runs the tests", "yosys": "checks that the design builds, and proves results",
              "cocotb": "the Python test library"}
    ok = True
    for name, why in needed.items():
        ok &= name in have
        print(f"{'ok     ' if name in have else 'MISSING'} {name:10} {have.get(name, '-'):12} {why}")
    print(f"{'ok     ' if 'verilator' in have else 'optional'} verilator  {have.get('verilator', '-'):12} extra lint warnings")
    if not ok:
        print(f"\nTo install what's missing: sh {HERE / 'setup.sh'}\n"
              "It uses apt, dnf, pacman or Homebrew, and may ask for your password.")
    return 0 if ok else 1


# ---------------------------------------------------------------- interface

def interface(p: Project) -> dict:
    """Ports and parameters, read by Yosys. No behaviour."""
    with tempfile.TemporaryDirectory(prefix="axiom-") as tmp:
        out = Path(tmp) / "m.json"
        inc = " ".join(f"-I{prove.quote(i)}" for i in p.includes)
        files = " ".join(prove.quote(s) for s in p.synth)
        chp = " ".join(f"-chparam {k} {v}" for k, v in p.params.items())
        r = run(["yosys", "-q", "-p", f"read_verilog -sv {inc} {files}; hierarchy -check -top {p.design} {chp}; "
                 f"proc; flatten; rename -top axiom_top; write_json {prove.quote(out)}"], 60)
        if r is None or r.returncode:
            raise Stop("Yosys could not read the design:\n  " + ((r.stderr or r.stdout).strip()[-600:] if r else "timeout")
                       + "\nYosys reads Verilog and much of SystemVerilog, but not `import` in a module header, interfaces or classes."
                         "\nIf the simulator accepts this file, convert it with sv2v (github.com/zachjs/sv2v) and use --rtl on the result.")
        m = json.loads(out.read_text())["modules"]["axiom_top"]
    ports = [{"name": n, "dir": d["direction"], "width": len(d["bits"])} for n, d in m["ports"].items()]
    names = [q["name"] for q in ports if q["dir"] == "input"]
    for key in ("clock", "reset"):
        if p.cfg.get(key) and p.cfg[key] not in names:
            raise Stop(f"--{key} {p.cfg[key]}: {p.design} has no input with that name. Its inputs are: {', '.join(names)}.")
    # what the registers are really wired to beats a guess from the name
    wired = {"CLK": {}, "ARST": {}}
    bit = {str(d["bits"][0]): n for n, d in m["ports"].items() if d["direction"] == "input" and len(d["bits"]) == 1}
    for c in m["cells"].values():
        for pin, seen in wired.items():
            name = bit.get(str(c["connections"].get(pin, [None])[0]))
            if name:
                key = name, str(c["parameters"].get(pin + "_POLARITY", "1"))[-1] == "0"
                seen[key] = seen.get(key, 0) + 1
    usual = {pin: max(seen, key=seen.get) if seen else (None, False) for pin, seen in wired.items()}
    clock = p.cfg.get("clock") or usual["CLK"][0] or next((n for n in names if CLOCKS.match(n)), None)
    reset = p.cfg.get("reset") or usual["ARST"][0] or next((n for n in names if RESETS.match(n)), None)
    low = bool(reset and re.search(r"(_n|_ni|n|b)$", re.sub(r"_i$", "", reset, flags=re.I), re.I))
    if reset and reset == usual["ARST"][0]:
        low = usual["ARST"][1]
    return {"ports": ports, "clock": clock, "reset": reset, "reset_low": low}


def header(src: str, mod: str) -> str:
    """The module's own header text, with comments removed."""
    code = mutate_lib.mask(src)
    m = re.search(rf"\bmodule\s+{re.escape(mod)}\b", code)
    if not m:
        return ""
    depth = 0
    for i in range(m.start(), len(code)):
        depth += code[i] == "("
        depth -= code[i] == ")"
        if code[i] == ";" and depth == 0:
            text = code[m.start():i + 1]
            return "\n".join(line.rstrip() for line in text.splitlines() if line.strip())
    return ""


# ---------------------------------------------------------------- blind hand-off

RULES = """# Your job: write the tests

You are the Verifier. This folder holds everything you may use:

- `SPEC.md`: what the hardware must do. This is the only source of truth.
- `INTERFACE.md`: port names, widths and parameters.
- `GAPS.md`, if present: input sequences that your last tests did not check.

The design's code is left out on purpose. Do not look for it, ask for it or read
files outside this folder. A tester who sees the code tends to test what it does
instead of what the spec asks for.

Write `test_{mod}.py` here, with cocotb:

1. Build a reference model in plain Python from SPEC.md alone.
2. Drive edge cases on purpose: reset in the middle of work, reset and enable
   together, enable low, both ends of every range, wrap-around, back-to-back use.
3. Then drive a few hundred random cycles with a fixed seed.
4. Compare every output with your model on every cycle, not only at the end.
5. Touch only ports (`dut.<port>`). Never read internal signals.
6. Put the expected and the actual value in each assertion message.

Sample outputs a moment after the clock edge:

    await RisingEdge(dut.clk)
    await Timer(1, unit="ns")

If the spec does not say what should happen, do not guess. Write the question in
`QUESTIONS.md` and stop. If you fill a gap from GAPS.md, work out the right
output from SPEC.md. Do not add a check only because a gap was listed: if the
spec leaves that case open, write it in QUESTIONS.md.
"""


def sandbox(p: Project) -> Path:
    tag = hashlib.sha256(str(p.root).encode()).hexdigest()[:10]
    return TMP / "axiom-verifier" / f"{p.mod}-{tag}"


def cmd_handoff(a):
    p = Project(a)
    need("yosys")
    info = interface(p)
    box = Path(a.to).resolve() if a.to else sandbox(p)
    if box == p.root or p.root in box.parents:
        raise Stop("Put the Verifier's folder outside the project, so that the RTL is not beside it.")
    box.mkdir(parents=True, exist_ok=True)
    (box / "SPEC.md").write_text(p.spec.read_text())
    rows = "\n".join(f"| `{q['name']}` | {q['dir']} | {q['width']} |" for q in info["ports"])
    extra = "".join(f"\nTests run with `{k}={v}`." for k, v in p.params.items())
    (box / "INTERFACE.md").write_text(
        f"# Interface of `{p.mod}`\n\n```verilog\n{header(text_of(p.rtl), p.mod)}\n```\n\n"
        f"| Port | Direction | Bits |\n|---|---|---|\n{rows}\n{extra}\n")
    (box / "RULES.md").write_text(RULES.replace("{mod}", p.mod))
    gaps = p.dir / "GAPS.md"
    (box / "GAPS.md").unlink(missing_ok=True)
    if gaps.exists():
        shutil.copy(gaps, box / "GAPS.md")
    try:
        shutil.copy(p.tb, box / f"test_{p.mod}.py")
    except Stop:
        pass
    p.state["handoff"] = {"folder": str(box), "at": now(), "spec_sha256": sha(p.spec)}
    p.save()
    print(f"Verifier folder: {box}\nIt holds: {', '.join(sorted(f.name for f in box.iterdir()))}\n"
          f"Start the Verifier in that folder and tell it to follow RULES.md. Then run: axiom accept {p.mod}")
    return 0


def blackbox(test: Path, ports: list[dict]) -> list[str]:
    """Ways this test file looks past the ports. Empty means it does not."""
    tree = ast.parse(test.read_text())
    handles = {"dut"}
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.AsyncFunctionDef, ast.FunctionDef)) and fn.decorator_list and fn.args.args:
            if any("test" in ast.unparse(d) for d in fn.decorator_list):
                handles.add(fn.args.args[0].arg)
    allowed = {q["name"] for q in ports}
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in handles:
            if node.attr not in allowed and not node.attr.startswith("_") and not node.attr.isupper():
                found.append(f"line {node.lineno}: reads `{node.value.id}.{node.attr}`, which is not a port")
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and re.search(r"\.s?vh?$", node.value.strip()):
            found.append(f"line {node.lineno}: names a Verilog file, {node.value!r}")
    return sorted(set(found))


def cmd_accept(a):
    p = Project(a)
    box = Path(a.source).resolve() if a.source else Path(p.state.get("handoff", {}).get("folder", sandbox(p)))
    test = box / f"test_{p.mod}.py"
    if (box / "QUESTIONS.md").exists() and (box / "QUESTIONS.md").read_text().strip():
        print("The Verifier has questions about the spec. The user should answer them:\n")
        print((box / "QUESTIONS.md").read_text().strip() + "\n")
    if not test.exists():
        raise Stop(f"No test_{p.mod}.py in {box} yet.")
    issues = blackbox(test, interface(p)["ports"])
    if issues:
        raise Stop("These tests look inside the design, so they were not accepted:\n  " + "\n  ".join(issues))
    dest = p._abs(p.cfg.get("tb", f"tb/test_{p.mod}.py"))
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(test, dest)
    p.state["independence"] = {"how": "separate folder", "tb_sha256": sha(dest), "at": now()}
    p.save()
    print(f"Accepted: {dest}. It uses only the ports.")
    return 0


def cmd_freeze(a):
    p = Project(a)
    try:
        existing = p.rtl
    except Stop:
        existing = None
    if existing:
        raise Stop(f"{existing} already exists. Freezing means something only when the tests come before the RTL.")
    p.state["independence"] = {"how": "tests first", "tb_sha256": sha(p.tb), "spec_sha256": sha(p.spec), "at": now()}
    p.save()
    print(f"Locked {p.tb.name}. Now write the RTL. Later edits to the tests will show in the report.")
    return 0


def independence(p: Project, info: dict) -> tuple[str, str]:
    rec = p.state.get("independence", {})
    if p.wrapper:
        return "not shown", "The tests drive a Verilog testbench, so Axiom can't tell what they look at."
    if blackbox(p.tb, info["ports"]):
        return "no", "The tests read signals inside the design."
    if rec.get("tb_sha256") != sha(p.tb):
        return "not shown", "The tests were not written through `handoff` or `freeze`, or were edited since."
    if rec["how"] == "tests first":
        return "tests first", "The tests were locked before the RTL file existed."
    return "separate folder", "The tests came from a folder that held only the spec and the port list."


# ---------------------------------------------------------------- check

def do_check(p: Project) -> dict:
    inc = " ".join(f"-I{prove.quote(i)}" for i in p.includes)
    files = " ".join(prove.quote(s) for s in p.synth)
    chp = " ".join(f"-chparam {k} {v}" for k, v in p.params.items())
    r = run(["yosys", "-Q", "-T", "-p", f"read_verilog -sv {inc} {files}; hierarchy -check -top {p.design} {chp}; "
             "proc; opt; check -assert; flatten; tee -q -o /dev/null stat; synth -run coarse:; check -assert; stat"], 300)
    if r is None:
        return {"ok": False, "problems": ["Yosys timed out after 300 s"], "warnings": [], "cells": None}
    text = r.stdout + r.stderr
    problems = sorted(set(re.findall(r"^(?:Warning|ERROR): (.*)$", text, re.M)))
    latch = sorted(set(re.findall(r"Latch inferred for signal `([^']*)'", text)))
    problems = [q for q in problems if "latch" not in q.lower()] + [f"latch inferred: {s}" for s in latch]
    cells = re.findall(r"Number of cells:\s+(\d+)|^\s+(\d+)\s+(?:[\d.e+-]+\s+)?cells\s*$", text, re.M)
    lint = []
    if shutil.which("verilator"):
        g = [f"-G{k}={v}" for k, v in p.params.items()]
        v = run(["verilator", "--lint-only", "-Wall", "-Wno-DECLFILENAME", "--top-module", p.design, *g,
                 *[f"-I{i}" for i in p.includes], *p.synth], 120)
        if v:
            lint = [line.replace(str(p.root) + "/", "") for line in v.stderr.splitlines()
                    if re.match(r"%(Warning|Error)-?\w*: .*:\d+:", line)]
    return {"ok": r.returncode == 0 and not latch, "problems": problems, "warnings": lint,
            "cells": int(cells[-1][0] or cells[-1][1]) if cells else None}


def cmd_check(a):
    p = Project(a)
    need("yosys")
    res = do_check(p)
    p.save()
    print(f"{p.mod}: {'builds cleanly' if res['ok'] else 'has a build problem'}"
          + (f", {res['cells']} cells" if res["cells"] else ""))
    for q in res["problems"]:
        print("  problem:", q)
    for w in res["warnings"]:
        print("  lint:", w)
    return 0 if res["ok"] else 1


# ---------------------------------------------------------------- simulate

def simulate(p: Project, py: str, sources: list[Path], work: Path, timeout: float) -> dict:
    work.mkdir(parents=True, exist_ok=True)
    job = {"sources": [str(s) for s in sources], "includes": [str(i) for i in p.includes], "top": p.wrapper or p.design,
           "data": [[n, str(f)] for n, f in p.data],
           "build_dir": str(work / "build"), "params": p.params, "sim": p.sim,
           "test_dir": str(p.tb.parent), "test_module": p.tb.stem}
    (work / "job.json").write_text(json.dumps(job))
    t0 = time.time()
    r = run([py, "-B", HERE / "simrun.py", work / "job.json"], timeout, cwd=work)
    out, rc = (r.stdout + r.stderr, r.returncode) if r else ("", "timeout")
    m = re.search(r"AXIOM RESULT (.*)", out)
    info = json.loads(m[1]) if m else {"tests": 0, "failed": []}
    return {"status": {0: "pass", 1: "fail", 2: "nobuild", 3: "broken"}.get(rc, rc), "seconds": time.time() - t0,
            "log": out, **info}


def first_failure(log: str) -> str:
    where = re.findall(r'File "([^"]+\.py)", line (\d+)', log)
    missing = re.search(r"Include file (\S+) not found", log)
    if missing:  # the errors after it are only a result of this one
        return f"Include file {missing[1]} not found.\n  Name the folder that holds it: -I FOLDER"
    for line in log.splitlines():
        m = re.search(r"((?:Assertion|Value|Type|Attribute|Name|Import|ModuleNotFound|Syntax)Error(?::.*|$)|error: .*)", line)
        if m:
            text = m[1].strip()[:400]
            return f"{text} ({Path(where[-1][0]).name}, line {where[-1][1]})" if text.startswith("Syntax") and where else text
    return "\n".join(log.strip().splitlines()[-8:])


def baseline(p: Project) -> tuple[str, dict]:
    py = cocotb_python()
    if not py:
        raise Stop(f"No Python with cocotb was found. To install it: sh {HERE / 'setup.sh'}")
    slow = threading.Timer(15, lambda: print("Still running the tests on the real design. Axiom gives up after 10 minutes.",
                                             file=sys.stderr, flush=True))
    slow.start()
    try:
        with tempfile.TemporaryDirectory(prefix="axiom-sim-") as tmp:
            res = simulate(p, py, p.sources, Path(tmp), 600)
    finally:
        slow.cancel()
    p.dir.mkdir(parents=True, exist_ok=True)
    (p.dir / "sim.log").write_text(res["log"])
    return py, res


def hint(log: str) -> str:
    """What to do about the two problems that every other project runs into."""
    m = re.search(r"ModuleNotFoundError: No module named '(\w+)", log)
    if m:
        return (f"\n  If {m[1]}.py is in your project, run this with PYTHONPATH=FOLDER in front, where FOLDER holds it."
                "\n  If it is a package, install it in a .venv in your project, with cocotb.")
    if re.search(r"(TypeError|AttributeError|ImportError).*(cocotb|Clock|start_soon|fork|_high|unit)", log):
        return ("\n  This can mean that the tests were written for another cocotb version."
                "\n  Install that version in a .venv in your project, and Axiom will use it.")
    return ""


def explain(p: Project, res: dict) -> str:
    if res["status"] == "pass":
        return f"{p.mod}: all {res['tests']} tests pass" if res["tests"] != 1 else f"{p.mod}: its 1 test passes"
    if res["status"] == "nobuild":
        bom = p.rtl.read_bytes().startswith(b"\xef\xbb\xbf")
        return (f"{p.mod}: the design did not compile. This is not a test result.\n  {first_failure(res['log'])}"
                + ("\n  The file starts with a byte order mark, which Icarus can't read. Save it as UTF-8 without BOM." if bom else ""))
    if res["status"] == "broken":
        return (f"{p.mod}: no test finished. This is a tool or test-file problem, not a hardware bug.\n"
                f"  {first_failure(res['log'])}{hint(res['log'])}")
    if res["status"] == "timeout":
        return f"{p.mod}: the simulation did not finish in 10 minutes. Does a test wait for something that never happens?"
    return (f"{p.mod}: {len(res['failed'])} of {res['tests']} tests failed: {', '.join(res['failed'])}\n"
            f"  first failure: {first_failure(res['log'])}{hint(res['log'])}")


def cmd_sim(a):
    p = Project(a)
    need("iverilog", "cocotb")
    _, res = baseline(p)
    p.save()
    print(explain(p, res))
    if res["status"] != "pass":
        print(f"  full log: {p.dir / 'sim.log'}")
    return 0 if res["status"] == "pass" else 1


# ---------------------------------------------------------------- mutate

def check_outputs(p: Project, py: str, info: dict, limit: float, jobs: int) -> list[dict]:
    """Hold each output at 0, then at all ones. Tests that still pass aren't looking at it."""
    if p.sim != "icarus" or p.design != p.mod:
        return []
    src = text_of(p.rtl)
    m = re.search(rf"\bmodule\s+(?:automatic\s+)?{p.mod}\b.*?(?=\bendmodule\b)", mutate_lib.mask(src), re.S)
    if not m:
        return []
    extra, rest = p.sources[:-1], [f for f in p.synth if f != p.rtl]

    def one(job):
        name, value = job
        with tempfile.TemporaryDirectory(prefix="axiom-out-") as tmp:
            f = Path(tmp) / p.rtl.name
            f.write_text(src[:m.end()] + f"\ninitial force {name} = {value};\n" + src[m.end():])
            r = simulate(p, py, extra + [f], Path(tmp), limit)
            if r["status"] != "pass":
                return False
            return prove.differs(rest + [p.rtl], rest + [f], top=p.design, params=p.params, includes=p.includes,
                                 ports=info["ports"], reset=info["reset"], reset_low=info["reset_low"],
                                 clock=info["clock"], cwd=Path(tmp))

    names = [q["name"] for q in info["ports"] if q["dir"] == "output"]
    work = [(n, v) for n in names for v in ("0", "~0")]
    with cf.ThreadPoolExecutor(jobs) as pool:
        got = dict(zip(work, pool.map(one, work)))
    return [{"output": n, "zero": got[n, "0"], "ones": got[n, "~0"]} for n in names if got[n, "0"] or got[n, "~0"]]


def say_output(o: dict) -> str:
    stuck = "stuck at 0, and with it stuck at 1" if o["zero"] and o["ones"] else "stuck at 0" if o["zero"] else "stuck at 1"
    return f"`{o['output']}`: the tests still pass with it {stuck}"


def do_mutate(p: Project, py: str, base: dict, a) -> dict:
    src = text_of(p.rtl)
    everything = mutate_lib.generate(src)
    if not everything:
        raise Stop("Nothing to change was found in this file.")
    if a.lines:
        lo, _, hi = a.lines.partition("-")
        if not (lo.isdigit() and (hi or lo).isdigit()):
            raise Stop("Write --lines as 40-60.")
        everything = [m for m in everything if int(lo) <= m.line <= int(hi or lo)]
        if not everything:
            raise Stop(f"Nothing to change in lines {a.lines} of {p.rel(p.rtl)}.")
    chosen = everything
    if not a.all and len(everything) > a.max:
        chosen = sorted(random.Random(a.seed).sample(everything, a.max), key=lambda m: m.id)
    limit = max(15.0, 6 * base["seconds"])
    info = interface(p)
    extra, main = p.sources[:-1], p.rtl
    rest = [f for f in p.synth if f != main]

    def one(m):
        with tempfile.TemporaryDirectory(prefix="axiom-mut-") as tmp:
            f = Path(tmp) / p.rtl.name
            f.write_text(m.source, encoding="utf-8")
            r = simulate(p, py, extra + [f], Path(tmp), limit)
            row = {"id": m.id, "kind": m.kind, "what": m.description, "line": m.line,
                   "before": m.before, "after": m.after}
            if r["status"] == "nobuild":
                return row | {"verdict": "invalid"}
            if r["status"] != "pass":
                return row | {"verdict": "caught", "by": r["status"]}
            if a.no_prove:
                return row | {"verdict": "unclear", "why": "proof was turned off"}
            return row | prove.classify(rest + [main], rest + [f], top=p.design, params=p.params, includes=p.includes,
                                        ports=info["ports"], reset=info["reset"], reset_low=info["reset_low"],
                                        clock=info["clock"], data=p.data, steps=a.steps)

    guess = base["seconds"] * len(chosen) / a.jobs
    print(f"The tests pass on the real design. Trying {len(chosen)} faults"
          + (f", at least {guess / 60:.0f} minutes" if guess > 90 else "") + ".", file=sys.stderr, flush=True)
    rows, t0 = [], time.time()
    told = t0
    with cf.ThreadPoolExecutor(a.jobs) as pool:
        for n, row in enumerate(pool.map(one, chosen), 1):
            rows.append(row)
            if time.time() - told > 10 and n < len(chosen):
                told = time.time()
                print(f"  {n} of {len(chosen)} tried", file=sys.stderr, flush=True)
    count = {v: sum(r["verdict"] == v for r in rows) for v in ("caught", "missed", "unclear", "equivalent", "invalid")}
    real = count["caught"] + count["missed"] + count["unclear"]
    res = {"possible": len(everything), "tried": len(chosen), "seed": None if len(chosen) == len(everything) else a.seed,
           "count": count, "real": real, "score": round(100 * count["caught"] / real, 1) if real else None,
           "seconds": round(time.time() - t0, 1), "clocked": bool(info["clock"]), "rows": rows}
    res["outputs"] = [] if a.lines else check_outputs(p, py, info, limit, a.jobs)
    p.dir.mkdir(parents=True, exist_ok=True)
    (p.dir / "mutation.json").write_text(json.dumps(res, indent=2) + "\n")
    write_gaps(p, rows, info)
    return res


def write_gaps(p: Project, rows: list[dict], info: dict):
    """For the Verifier: inputs that matter, with nothing about the code."""
    path = p.dir / "GAPS.md"
    gaps = {}
    for r in rows:
        if r["verdict"] == "missed":  # one gap can hide several faults
            gaps.setdefault(json.dumps([r["inputs"], r["output"]]), []).append(r)
    if not gaps:
        path.unlink(missing_ok=True)
        return
    width = {q["name"]: q["width"] for q in info["ports"]}
    out = [f"# Input sequences your tests did not check: {len(gaps)}\n",
           "For each one, a design with a wrong value on the named output still passed your tests.",
           "Row N holds the inputs at rising edge N. Read the outputs just before that edge:\n",
           "```python",
           "for row in rows:",
           "    # set every input from the row",
           '    await Timer(1, unit="ns")     # let the outputs settle, then check them',
           "    await RisingEdge(dut.clk)",
           "```\n",
           "Take the right value from the spec. If it does not settle one, ask.\n"]
    for n, same in enumerate(gaps.values(), 1):
        r = same[0]
        names = list(r["inputs"][0])
        out += [f"## Gap {n} ({', '.join(q['id'] for q in same)}): watch `{r['output']}` at cycle {r['step']}\n",
                "| cycle | " + " | ".join(names) + " |", "|---" * (len(names) + 1) + "|"]
        rows_in, c = r["inputs"], 0
        while c < len(rows_in):
            row, first = rows_in[c], c + 1
            while c < len(rows_in) and rows_in[c] == row:
                c += 1
            out.append(f"| {first if c == first else f'{first} to {c}'} | " + " | ".join(
                str(row[k]) if width[k] == 1 else f"0x{row[k]:0{(width[k] + 3) // 4}x}" for k in names) + " |")
        out.append("")
    path.write_text("\n".join(out))


def short(bits: str) -> str:
    return bits if len(bits) < 5 or set(bits) - set("01") else f"0x{int(bits, 2):0{(len(bits) + 3) // 4}x}"


def show_mutation(p: Project, res: dict) -> str:
    c = res["count"]
    lines = [f"{p.mod}: the tests caught {c['caught']} of {res['real']} planted faults ({res['score']}%)"
             + (f", missed {c['missed']}" if c["missed"] else "") + (f", {c['unclear']} unclear" if c["unclear"] else "")]
    if res["tried"] < res["possible"]:
        lines.append(f"  a sample of {res['tried']} out of {res['possible']}, seed {res['seed']}; use --all for every one")
    hung = sum(r.get("by") == "timeout" for r in res["rows"])
    if hung:
        lines.append(f"  {hung} of the caught ones made a test wait forever")
    if c["equivalent"]:
        lines.append(f"  {c['equivalent']} more changed nothing you could see from outside (proved), so they don't count")
        assumed = sum("assumes" in r for r in res["rows"])
        if assumed:
            lines.append(f"  {assumed} of those proofs assume that registers without a reset or starting value power up at 0")
    if c["invalid"]:
        lines.append(f"  {c['invalid']} could not be built, so they don't count")
    for r in res["rows"]:
        if r["verdict"] in ("missed", "unclear"):
            lines.append(f"  {r['verdict'].upper():8}{r['id']} line {r['line']}: {r['what']}: `{r['after']}`")
            if r["verdict"] == "missed":
                lines += [f"          {steps(r['inputs'], res['clocked'])}",
                          f"          Then {r['output']} should be {short(r['original'])}, as in your design. "
                          f"With the fault it's {short(r['mutant'])}."]
                if "x" in r["mutant"]:
                    lines.append("          x: nothing has set it yet. Check it in the first test of the file, because later tests start with it set.")
            else:
                lines.append(f"          {r['why']}")
    for o in res["outputs"]:
        lines.append(f"  NOT CHECKED  {say_output(o)}")
    if (p.dir / "GAPS.md").exists():
        lines.append(f"Every miss as a table of inputs: {p.rel(p.dir / 'GAPS.md')}")
    if len(p.dirs) == 2 and p.design == p.mod:  # a Tiny Tapeout top is often only wiring
        used = set(p.synth)
        inner = sorted(n for n, fs in p.modules.items() if n != p.mod and used & set(fs))
        if inner:
            lines.append(f"This planted faults in {p.mod} only. For the modules inside it: "
                         + ", ".join(f"axiom mutate {n}" for n in inner[:6]) + (", and more" if len(inner) > 6 else ""))
    return "\n".join(lines)


def steps(rows: list[dict], clocked: bool = True) -> str:
    """The inputs as one line, naming only what changes."""
    parts, last = [], {}
    for n, row in enumerate(rows, 1):
        new = " ".join(f"{k}={v if v < 10 else hex(v)}" for k, v in row.items() if last.get(k) != v)
        if new:
            parts.append(f"cycle {n}: {new}")
        last = row
    text = ", ".join(parts)
    if len(parts) > 8:
        text = ", ".join(parts[:3]) + f", ... and {len(parts) - 3} more changes"
    return text + f". Look at cycle {len(rows)}" + (", before its clock edge." if clocked else ".")


def cmd_mutate(a):
    p = Project(a)
    need("iverilog", "yosys", "cocotb")
    py, base = baseline(p)
    if base["status"] != "pass":
        raise Stop("The tests must pass on the real design first.\n" + explain(p, base))
    res = do_mutate(p, py, base, a)
    p.save()
    text = show_mutation(p, res)
    print(text.rpartition("\n")[0] if a.brief else text)
    if a.min_score is not None and (res["score"] or 0) < a.min_score:
        print(f"Below the floor of {a.min_score:g}%.")
        return 1
    return 0


# ---------------------------------------------------------------- verify

def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def cmd_verify(a):
    p = Project(a)
    need("iverilog", "yosys", "cocotb")
    py, base = baseline(p)
    if base["status"] not in ("pass", "fail"):
        raise Stop(explain(p, base))
    check = do_check(p)
    info = interface(p)
    mut = do_mutate(p, py, base, a) if base["status"] == "pass" else None
    floor = 90.0 if a.min_score is None else a.min_score
    indep, why = independence(p, info)
    passed = check["ok"] and base["status"] == "pass" and mut and mut["score"] is not None and mut["score"] >= floor and not mut["outputs"]
    rel = p.rel
    L = [f"# {p.mod}: {'verified' if passed else 'not verified'}", "",
         f"{now()}, Axiom {VERSION}", "",
         "| Check | Result |", "|---|---|",
         f"| Tests | {explain(p, base).splitlines()[0].split(': ', 1)[1]} |",
         f"| Builds | {'clean: no latches, loops or multiple drivers' if check['ok'] else 'problem found'}"
         + (f", {check['cells']} cells" if check["cells"] else "") + " |"]
    if mut:
        c = mut["count"]
        L.append(f"| Planted faults caught | {c['caught']} of {mut['real']} ({mut['score']}%), floor {floor:g}% |")
        L.append(f"| Outputs checked | {'all' if not mut['outputs'] else 'not all: ' + '; '.join(map(say_output, mut['outputs']))} |")
    L += [f"| Independent tests | {indep}. {why} |", ""]
    if check["problems"] or check["warnings"]:
        L += ["## Build notes", ""] + [f"- {x}" for x in check["problems"] + check["warnings"]] + [""]
    if mut:
        c = mut["count"]
        L += ["## Planted faults", "",
              f"{mut['tried']} of {mut['possible']} possible one-line faults were tried"
              + (f" (random sample, seed {mut['seed']})." if mut["seed"] is not None else "."),
              f"{c['caught']} caught, {c['missed']} missed, {c['unclear']} unclear, "
              f"{c['equivalent']} proved harmless, {c['invalid']} could not be built.",
              "Unclear ones count against the score.", ""]
        left = [r for r in mut["rows"] if r["verdict"] in ("missed", "unclear")]
        if left:
            L += ["| Fault | Line | Change | Result |", "|---|---|---|---|"]
            for r in left:
                res = f"missed: `{r['output']}` differs at cycle {r['step']}" if r["verdict"] == "missed" else f"unclear: {r['why']}"
                L.append(f"| {r['id']} | {r['line']} | {r['what']}: `{r['after'].replace('|', chr(92) + '|')}` | {res} |")
            L.append("")
    L += ["## To repeat this", "", "| File | SHA-256 |", "|---|---|"]
    try:
        files = [p.spec, *p.sources, p.tb]
    except Stop:
        files = [*p.sources, p.tb]
    L += [f"| {rel(f)} | `{sha(f)}` |" for f in files]
    L += ["", "Parameters: " + (", ".join(f"{k}={v}" for k, v in p.params.items()) or "defaults") + ".  ",
          "Tools: " + ", ".join(f"{k} {v}" for k, v in tool_versions().items()) + ".", "",
          "A pass means that the tests agree with the spec as the Verifier read it, and that they notice small",
          "faults. It is not a formal proof, and it says nothing about timing, clock crossings or a real board.", ""]
    out = p.root / "reports" / f"{p.mod}.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(L))
    p.save()
    print(explain(p, base))
    print(f"{p.mod}: {'builds cleanly' if check['ok'] else 'has a build problem: ' + '; '.join(check['problems'])}")
    if mut:
        print(show_mutation(p, mut))
        if mut["score"] is not None and mut["score"] < floor:
            print(f"Below the floor of {floor:g}%.")
    print(f"Independent tests: {indep}. {why}\n{'VERIFIED' if passed else 'NOT VERIFIED'}: {out}")
    return 0 if passed else 1


# ---------------------------------------------------------------- demo

def cmd_demo(_):
    need("iverilog", "yosys", "cocotb")
    with tempfile.TemporaryDirectory(prefix="axiom-demo-") as tmp:
        work = Path(tmp) / "uart"
        shutil.copytree(HERE.parent / "examples" / "uart_demo", work)
        opts = ["--root", str(work), "-P", "CLKS_PER_BIT=4", "-P", "CLKDIV_W=2"]
        print("A UART transmitter and its cocotb tests. First, the tests:\n", flush=True)
        if main(["sim", "uart_tx", *opts]):
            return 1
        print("\nThey pass. Now Axiom breaks the idle logic, one line at a time, and runs them again:\n", flush=True)
        main(["mutate", "uart_tx", *opts, "--lines", "41-54", "--brief"])
    print("\nThese tests would pass a UART whose line is stuck low while it has nothing to send.\n"
          "Now yours: go to your project folder and run  axiom mutate MODULE")
    return 0


# ---------------------------------------------------------------- uninstall

def cmd_uninstall(a):
    """Undo install.sh, except for the tools that other programs may use."""
    if HERE != HOME / "skill" / "scripts":
        raise Stop(f"This copy wasn't installed with install.sh. To remove it, delete {HERE.parent}.")
    places = {Path(d).resolve() for d in [*filter(None, os.environ.get("PATH", "").split(os.pathsep)), Path.home() / ".local" / "bin"]}
    links = sorted(q for d in places for q in (d / "axiom", d / "axiom-verilog")
                   if q.is_symlink() and os.readlink(q) == str(HOME / "axiom"))
    print("This removes:\n" + "\n".join(f"  {q}" for q in [HOME, *links]))
    if not a.yes:
        try:
            answer = input("Remove them? [y/N] ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes"):
            print("Nothing was removed. To skip the question: axiom uninstall --yes")
            return 1
    left = []
    for q in links:
        try:
            q.unlink()
        except PermissionError:
            left.append(q)
    shutil.rmtree(HOME)
    print("Axiom is gone. Icarus Verilog and Yosys are still installed, because other programs may use them.")
    if left:
        print("This link needs your password: sudo rm " + " ".join(prove.quote(q) for q in left))
    return 0


# ---------------------------------------------------------------- command line

def count(text: str) -> int:
    if not text.isdigit() or int(text) < 1:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number above 0")
    return int(text)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="axiom", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=VERSION)
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMMAND")
    sub.add_parser("doctor").set_defaults(fn=cmd_doctor)
    sub.add_parser("demo").set_defaults(fn=cmd_demo)
    s = sub.add_parser("uninstall")
    s.add_argument("--yes", action="store_true", help="don't ask first")
    s.set_defaults(fn=cmd_uninstall)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("module", nargs="?", help="the module to work on")
    common.add_argument("--root", default=".", help="project folder (default: here)")
    common.add_argument("--rtl")
    common.add_argument("--tb")
    common.add_argument("--spec")
    common.add_argument("--src", action="append", help="list the other Verilog files yourself; repeatable")
    common.add_argument("--design", help="the larger design to test MODULE in (default: MODULE itself)")
    common.add_argument("--wrapper", help="the Verilog testbench module that cocotb loads, such as tb")
    common.add_argument("-I", "--include", action="append", help="include folder; repeatable")
    common.add_argument("-P", "--param", action="append", metavar="NAME=VALUE", help="top-level parameter; repeatable")
    common.add_argument("--clock", help="clock port, if it is not found by name")
    common.add_argument("--reset", help="reset port, if it is not found by name")
    common.add_argument("--sim", choices=["icarus", "verilator"])
    mut = argparse.ArgumentParser(add_help=False)
    mut.add_argument("--max", type=count, default=60, help="how many faults to try (default 60)")
    mut.add_argument("--all", action="store_true", help="try every possible fault")
    mut.add_argument("--lines", metavar="A-B", help="only plant faults in these lines")
    mut.add_argument("--seed", type=int, default=1)
    mut.add_argument("--brief", action="store_true", help=argparse.SUPPRESS)
    mut.add_argument("--jobs", type=count, default=max(1, min(8, os.cpu_count() or 2)))
    mut.add_argument("--steps", type=int, default=20, help="cycles to search when the proof engine gives no answer")
    mut.add_argument("--min-score", type=float, help="fail below this score (verify uses 90)")
    mut.add_argument("--no-prove", action="store_true", help="skip the proof step; survivors stay unclear")
    s = sub.add_parser("handoff", parents=[common])
    s.add_argument("--to", help="folder for the Verifier, outside the project")
    s.set_defaults(fn=cmd_handoff)
    s = sub.add_parser("accept", parents=[common])
    s.add_argument("--from", dest="source", help="the Verifier's folder")
    s.set_defaults(fn=cmd_accept)
    for name, fn, parents in (("freeze", cmd_freeze, [common]), ("check", cmd_check, [common]), ("sim", cmd_sim, [common]),
                              ("mutate", cmd_mutate, [common, mut]), ("verify", cmd_verify, [common, mut])):
        sub.add_parser(name, parents=parents).set_defaults(fn=fn)
    if not (sys.argv[1:] if argv is None else argv):
        ap.print_help()
        return 0
    first = (sys.argv[1:] if argv is None else argv)[0]
    if first not in sub.choices and re.fullmatch(r"[A-Za-z_][\w./$]*", first):
        print(f"{first} is not a command. To test that module: axiom mutate {first}\nFor the list of commands: axiom --help", file=sys.stderr)
        return 2
    a = ap.parse_args(argv)
    try:
        return a.fn(a)
    except Stop as e:
        print(e, file=sys.stderr)
        return 2
    except PermissionError as e:
        print(f"Axiom can't write here: {e.filename}. It needs to make a .axiom folder in your project.", file=sys.stderr)
        return 2


def stopped(*_):
    """Ctrl-C, or an agent that ran out of patience: leave no simulators and no temporary files."""
    print("\nStopped. Your files are as they were.", file=sys.stderr, flush=True)
    prove.stopping = True
    for p in list(prove.running):
        prove.kill(p)
    shutil.rmtree(tempfile.tempdir, ignore_errors=True)
    os._exit(130)


if __name__ == "__main__":
    tempfile.tempdir = tempfile.mkdtemp(prefix="axiom-")
    signal.signal(signal.SIGINT, stopped)
    signal.signal(signal.SIGTERM, stopped)
    try:
        code = main()
    finally:
        shutil.rmtree(tempfile.tempdir, ignore_errors=True)
    sys.exit(code)
