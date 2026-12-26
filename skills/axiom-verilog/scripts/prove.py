"""Decide what a surviving mutant means, using Yosys, its ABC and Icarus Verilog.

A mutant that no test catches is one of three things:
  equivalent   Proved to behave like the original at every output, from the first
               reset on, at any depth. Not a test gap.
  missed       Random inputs or Yosys found a sequence that tells the two apart,
               and simulation confirmed it. A real test gap.
  unclear      Neither was shown within the limits. Look at it by hand.
"""
from __future__ import annotations

import functools
import random
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

LOAD = """read_verilog -sv {inc} {files}
hierarchy -check -top {top} {params}
proc
flatten
memory_map
opt_clean
async2sync
dffunmap
opt_clean
rename -top {name}
design -stash {name}
"""
COPY = "design -copy-from gold -as gold gold\ndesign -copy-from gate -as gate gate\n"


# Yosys ships ABC as yosys-abc. Its pdr engine proves "the outputs never differ
# after a reset" for any number of cycles, or says at which cycle they do.
FORMAL = """miter -equiv -flatten gold gate axiom_miter
read_verilog -sv wrap.v
hierarchy -top axiom_wrap
proc
flatten
opt_clean
dffunmap
setundef -undriven -zero -init
techmap
opt -nodffe -nosdff
dffunmap
aigmap
opt_clean
write_aiger -zinit m.aig
"""


def quote(p) -> str:
    return '"' + str(p) + '"'


def _load(files, top, params, includes, name):
    return LOAD.format(
        files=" ".join(quote(f) for f in files), top=top, name=name,
        inc=" ".join(f"-I{quote(i)}" for i in includes),
        params=" ".join(f"-chparam {k} {v}" for k, v in params.items()))


@functools.cache
def _is_old() -> bool:
    """Yosys 0.9, the version in Ubuntu 22.04, has other names for two commands."""
    r = subprocess.run(["yosys", "-Q", "-T", "-p", "help dffunmap"], capture_output=True, text=True, errors="replace")
    return "No such command" in r.stdout + r.stderr


def _yosys(script: str, cwd: Path, timeout: float) -> tuple[int, str]:
    if _is_old():
        script = script.replace("dffunmap", "dff2dffe -unmap").replace("opt -nodffe -nosdff", "opt")
    path = cwd / "run.ys"
    path.write_text(script)
    try:
        r = subprocess.run(["yosys", "-Q", "-T", str(path)], cwd=cwd, timeout=timeout,
                           capture_output=True, text=True, errors="replace")
    except subprocess.TimeoutExpired:
        return -1, "timeout"
    return r.returncode, r.stdout + r.stderr


def classify(gold: list[Path], gate: list[Path], *, top: str, params: dict, includes: list[Path],
             ports: list[dict], reset: str | None, reset_low: bool, clock: str | None,
             steps: int = 20, budget: float = 36) -> dict:
    end = time.time() + budget
    with tempfile.TemporaryDirectory(prefix="axiom-prove-") as tmp:
        cwd = Path(tmp)
        load = _load(gold, top, params, includes, "gold") + _load(gate, top, params, includes, "gate") + COPY
        rc, log = _yosys(load + "equiv_make gold gate equiv\nhierarchy -top equiv\nopt_clean\n"
                         "equiv_simple\nequiv_induct\nequiv_status -assert\n", cwd, budget / 4)
        if rc == 0:
            return {"verdict": "equivalent"}

        inputs = [p for p in ports if p["dir"] == "input" and p["name"] != clock]
        idle = {p["name"]: int(p["name"] == reset and reset_low) for p in inputs}
        replay = Replay(gold, gate, top, params, includes, ports, clock, cwd)

        def missed(rows):
            rows = _simplify(replay, rows, idle)
            return {"verdict": "missed", "inputs": rows} | replay.difference(rows)

        rows = _random_rows(inputs, reset, reset_low)
        if replay.difference(rows):
            return missed(rows)

        depth = _pdr(load, ports, clock, reset, reset_low, cwd, budget / 3)
        if depth == 0:
            return {"verdict": "equivalent"}
        if depth:
            steps = depth + 2
        sat = f"sat -tempinduct -tempinduct-baseonly -seq 1 -maxsteps {steps} -prove trigger 0 -set-init-zero -show-ports"
        if reset:
            sat += f" -set-at 1 in_{reset} {0 if reset_low else 1}"
        rc, log = _yosys(load + "miter -equiv -make_outputs -flatten gold gate miter\n"
                         f"hierarchy -top miter\n{sat} miter\n", cwd, max(5, end - time.time()))
        table = _parse(log)
        if not table:
            error = re.search(r"ERROR: (.{1,120})", log)
            why = (f"no difference found in {len(rows)} random cycles, and no proof in time" if rc in (0, -1)
                   else f"Yosys stopped: {error[1].strip()}" if error else "the solver gave no answer")
            return {"verdict": "unclear", "why": why}
        rows = [{p["name"]: int(row.get("in_" + p["name"], "0").replace("x", "0"), 2) for p in inputs}
                for row in table]
        if not replay.difference(rows):
            return {"verdict": "unclear", "why": "the difference depends on the power-up state"}
        return missed(rows)


def differs(gold, gate, *, top, params, includes, ports, reset, reset_low, clock, cwd: Path) -> bool:
    """Do random inputs tell the two designs apart? Works for code that can't be synthesized."""
    inputs = [p for p in ports if p["dir"] == "input" and p["name"] != clock]
    replay = Replay(gold, gate, top, params, includes, ports, clock, cwd)
    return replay.difference(_random_rows(inputs, reset, reset_low)) is not None


def _random_rows(inputs: list[dict], reset, reset_low, count: int = 3000) -> list[dict]:
    """Reset, then inputs that change at random moments, with a new reset now and then."""
    rng = random.Random(1)
    on = 0 if reset_low else 1
    now = {p["name"]: 0 for p in inputs}
    left = dict.fromkeys(now, 0)
    rows = []
    for n in range(count):
        for p in inputs:
            name, top = p["name"], (1 << p["width"]) - 1
            if left[name] == 0:
                now[name] = rng.choice((0, top, 1 << rng.randrange(p["width"]), rng.getrandbits(p["width"]),
                                        rng.getrandbits(p["width"])))
                left[name] = rng.choice((1, 1, 1, 2, 4, 16, 50))
            left[name] -= 1
        if reset:
            now[reset] = on if n < 2 or rng.random() < 0.004 else 1 - on
        rows.append(dict(now))
    return rows


def _pdr(load, ports, clock, reset, reset_low, cwd, timeout) -> int | None:
    """0: proved the same. N: the outputs can first differ at cycle N. None: no answer."""
    abc = shutil.which("yosys-abc") or shutil.which("abc")
    if not (abc and clock):
        return None
    ins = [p for p in ports if p["dir"] == "input"]
    decl = ", ".join(f"input [{p['width'] - 1}:0] {p['name']}" for p in ins)
    conn = ", ".join(f".in_{p['name']}({p['name']})" for p in ins)
    active = f"{'!' if reset_low else ''}{reset}" if reset else "1'b1"
    (cwd / "wrap.v").write_text(
        f"module axiom_wrap({decl}, output axiom_bad);\n  reg axiom_seen = 0;\n  wire axiom_t;\n"
        f"  always @(posedge {clock}) if ({active}) axiom_seen <= 1;\n"
        f"  axiom_miter u({conn}, .trigger(axiom_t));\n  assign axiom_bad = axiom_seen & axiom_t;\nendmodule\n")
    rc, _ = _yosys(load + FORMAL, cwd, timeout)
    if rc:
        return None
    try:
        out = subprocess.run([abc, "-c", f"read_aiger m.aig; pdr -T {int(timeout)}"], cwd=cwd, text=True,
                             capture_output=True, errors="replace", timeout=timeout + 10).stdout
    except subprocess.TimeoutExpired:
        return None
    if "Property proved" in out:
        return 0
    m = re.search(r"asserted in frame (\d+)", out)
    return int(m[1]) + 1 if m else None


def _parse(log: str) -> list[dict]:
    if "model found for base case" not in log:
        return []
    steps: dict[int, dict] = {}
    for m in re.finditer(r"^\s*(\d+) \\(\S+)\s.*?([01x]+)\s*$", log, re.M):
        steps.setdefault(int(m[1]), {})[m[2]] = m[3]
    return [steps[k] for k in sorted(steps)]


class Replay:
    """Runs input rows through the original and the mutant in Icarus."""

    def __init__(self, gold, gate, top, params, includes, ports, clock, cwd: Path):
        self.ins = [p for p in ports if p["dir"] == "input" and p["name"] != clock]
        self.outs = [p for p in ports if p["dir"] == "output"]
        self.cwd = cwd
        self.ok = True
        bits = max(1, sum(p["width"] for p in self.ins))
        decl = [f"  {'wire' if p['dir'] == 'output' else 'reg'} [{p['width'] - 1}:0] {p['name']}"
                f"{'' if p['dir'] == 'output' else ' = 0'};" for p in ports]
        conn = ", ".join(f".{p['name']}({p['name']})" for p in ports)
        over = "#(" + ", ".join(f".{k}({v})" for k, v in params.items()) + ")" if params else ""
        drive = f"{{{', '.join(p['name'] for p in self.ins)}}} = axiom_rows[axiom_i];" if self.ins else ""
        tick = f"{clock} = 1; #5 {clock} = 0; #1;" if clock else "#1;"
        shown = ", ".join(p["name"] for p in self.outs)
        (cwd / "replay.v").write_text(
            "`timescale 1ns/1ps\nmodule axiom_replay;\n" + "\n".join(decl) +
            f"\n  reg [{bits - 1}:0] axiom_rows [0:4095];\n  integer axiom_i, axiom_n;\n"
            f"  {top} {over} axiom_u ({conn});\n  initial begin\n"
            '    $readmemb("rows.txt", axiom_rows);\n    if (!$value$plusargs("n=%d", axiom_n)) axiom_n = 0;\n'
            f"    for (axiom_i = 0; axiom_i < axiom_n; axiom_i = axiom_i + 1) begin\n      {drive}\n"
            f'      #4 $display("@{" %b" * len(self.outs)}", {shown});\n      {tick}\n    end\n'
            "    $finish;\n  end\nendmodule\n")
        for label, files in (("a", gold), ("b", gate)):
            cmd = ["iverilog", "-g2012", "-s", "axiom_replay", "-o", str(cwd / f"{label}.vvp")]
            cmd += [f"-I{i}" for i in includes] + [str(f) for f in files] + [str(cwd / "replay.v")]
            self.ok &= subprocess.run(cmd, capture_output=True, timeout=60).returncode == 0

    def difference(self, rows: list[dict]) -> dict | None:
        """The first cycle where the original has a known value and the mutant differs."""
        if not self.ok or len(rows) > 4096:
            return None
        text = "\n".join("".join(format(r[p["name"]], f"0{p['width']}b") for p in self.ins) or "0" for r in rows)
        (self.cwd / "rows.txt").write_text(text + "\n")
        seen = []
        for label in "ab":
            try:
                out = subprocess.run(["vvp", str(self.cwd / f"{label}.vvp"), f"+n={len(rows)}"], cwd=self.cwd,
                                     capture_output=True, text=True, timeout=30).stdout
            except subprocess.TimeoutExpired:
                return None
            seen.append([m.split() for m in re.findall(r"^@ (.*)$", out, re.M)])
        for n, (a, b) in enumerate(zip(*seen), 1):
            for p, x, y in zip(self.outs, a, b):
                if x != y and not set(x) & set("xz"):
                    return {"step": n, "output": p["name"], "width": p["width"], "original": x, "mutant": y}
        return None


def _simplify(replay: Replay, rows: list[dict], idle: dict, seconds: float = 8) -> list[dict]:
    """Drop rows, then make the rest idle, so that a person can read what is left."""
    end = time.time() + seconds
    rows = rows[:replay.difference(rows)["step"]]
    for fill in (None, idle):
        size = max(1, len(rows) // 2)
        while True:
            a = 1
            while a < len(rows) and time.time() < end:
                trial = rows[:a] + ([fill] * len(rows[a:a + size]) if fill else []) + rows[a + size:]
                hit = replay.difference(trial) if trial != rows else None
                if hit:
                    rows = trial[:hit["step"]]
                if fill or not hit:
                    a += size
            if size == 1:
                break
            size //= 2
    return rows
