"""Decide what a surviving mutant means, using Yosys, its ABC and Icarus Verilog.

A mutant that no test catches is one of these:
  equivalent   Proved to behave like the original at every output, from the first
               reset on, for any number of cycles. Not a test gap.
  missed       Random inputs or Yosys found a sequence that tells the two apart,
               and simulation confirmed it. A real test gap.
  unclear      Neither was shown within the limits. Look at it by hand.
  invalid      The change can't be built: two drivers now fight over one signal.

A difference seen in simulation always wins. Only when 3000 random cycles show
none are these proofs tried. Each one is sound on its own:
  1. Same registers, same power-up values, same next-state and output logic.
  2. Every matching signal is equal for 2 cycles after a reset, from any power-up
     state, and 2 equal cycles always lead to a 3rd.
  3. ABC's pdr on both designs, with every register that has no initial value
     free to power up at anything, separately in each design.
  4. The same with those registers at 0. The result then carries "assumes".
Proofs 2 to 4 need one clock and one edge. Without that only proof 1 is used.
"""
from __future__ import annotations

import functools
import json
import os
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
EQUIV = "equiv_make gold gate equiv\nhierarchy -top equiv\nopt_clean\n"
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
setundef -undriven -zero
techmap
opt_expr
opt_clean
dffunmap
aigmap
opt_clean
write_aiger -zinit free.aig
setundef -undriven -zero -init
write_aiger -zinit zero.aig
"""


running: set[subprocess.Popen] = set()
stopping = False


def call(cmd, timeout: float, **kw) -> subprocess.CompletedProcess | None:
    """Run a program and return its output, or None if it ran out of time."""
    if stopping:
        raise SystemExit
    p = subprocess.Popen([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         errors="replace", start_new_session=True, **kw)
    running.add(p)
    try:
        out, err = p.communicate(timeout=timeout)
        return subprocess.CompletedProcess(cmd, p.returncode, out, err)
    except subprocess.TimeoutExpired:
        kill(p)
        p.communicate()
        return None
    finally:
        running.discard(p)


def kill(p: subprocess.Popen):
    """Stop a program and everything it started."""
    try:
        os.killpg(p.pid, 9)
    except ProcessLookupError:
        pass


def quote(p) -> str:
    return '"' + str(p) + '"'


def _load(files, top, params, includes, name):
    return LOAD.format(
        files=" ".join(quote(f) for f in files), top=top, name=name,
        inc=" ".join(f"-I{quote(i)}" for i in includes),
        params=" ".join(f"-chparam {k} {v}" for k, v in params.items()))


@functools.cache
def _is_old() -> bool:
    """Yosys 0.9, the version in Ubuntu 22.04, names one command differently."""
    r = call(["yosys", "-Q", "-T", "-p", "help dffunmap"], 60)
    return r is not None and "No such command" in r.stdout + r.stderr


def _yosys(script: str, cwd: Path, timeout: float) -> tuple[int, str]:
    if _is_old():
        script = script.replace("dffunmap", "dff2dffe -unmap")
    path = cwd / "run.ys"
    path.write_text(script)
    r = call(["yosys", "-Q", "-T", path], timeout, cwd=cwd)
    return (r.returncode, r.stdout + r.stderr) if r else (-1, "timeout")


def classify(gold: list[Path], gate: list[Path], *, top: str, params: dict, includes: list[Path],
             ports: list[dict], reset: str | None, reset_low: bool, clock: str | None,
             data: list[tuple[str, Path]] = (), steps: int = 20, budget: float = 45) -> dict:
    end = time.time() + budget
    with tempfile.TemporaryDirectory(prefix="axiom-prove-") as tmp:
        cwd = Path(tmp)
        link(data, cwd)
        load = _load(gold, top, params, includes, "gold") + _load(gate, top, params, includes, "gate") + COPY
        rc, log = _yosys(load + "write_json both.json\ntee -o gold.chk check gold\ntee -o gate.chk check gate\n", cwd, budget / 3)
        if rc:
            error = re.search(r"ERROR: (.{1,120})", log)
            facts = {"same_init": False, "one_clock": False, "why": f"Yosys stopped: {error[1].strip()}" if error else "Yosys ran out of time"}
        else:
            fight = [(cwd / f"{n}.chk").read_text().count("multiple conflicting drivers") for n in ("gold", "gate")]
            if fight[1] > fight[0]:
                return {"verdict": "invalid", "why": "two drivers fight over one signal"}
            facts = _facts(json.loads((cwd / "both.json").read_text())["modules"], clock)
        inputs = [p for p in ports if p["dir"] == "input" and p["name"] != clock]
        idle = {p["name"]: int(p["name"] == reset and reset_low) for p in inputs}
        replay = Replay(gold, gate, top, params, includes, ports, clock, cwd)

        def missed(rows):
            # a wrong 0 or 1 shows in any test. An x shows only until something sets the register
            replay.known = replay.difference(rows, known=True) is not None
            rows = _simplify(replay, rows, idle)
            return {"verdict": "missed", "inputs": rows} | replay.difference(rows)

        rows = _random_rows(inputs, reset, reset_low)
        if replay.difference(rows):
            return missed(rows)

        if facts["same_init"]:
            rc, _ = _yosys(load + EQUIV + "equiv_simple\nequiv_status -assert\n", cwd, budget / 4)
            if rc == 0:
                return {"verdict": "equivalent"}

        depth = None
        if facts["one_clock"] and reset:
            rc, _ = _yosys(load + EQUIV + "equiv_simple\nequiv_induct -seq 2\nequiv_status -assert\n", cwd, budget / 5)
            if rc == 0:
                rc, _ = _yosys(load + EQUIV + "equiv_miter -assert axiom_base\nhierarchy -top axiom_base\n"
                               "sat -tempinduct -tempinduct-baseonly -seq 1 -maxsteps 3 -prove-asserts -verify "
                               f"-set-at 1 {reset} {0 if reset_low else 1} axiom_base\n", cwd, budget / 4)
            if rc == 0:
                return {"verdict": "equivalent"}
        if facts["one_clock"]:
            depth, assumes = _pdr(load, ports, clock, reset, reset_low, facts["starts"], cwd, budget / 3)
            if depth == 0:
                return {"verdict": "equivalent"} | ({"assumes": "registers power up at 0"} if assumes else {})
        # counters and time-outs: hold inputs still for a long time
        rows = _random_rows(inputs, reset, reset_low, patient=True)
        if replay.difference(rows):
            return missed(rows)
        tried = "no difference found in 23,000 random cycles" if replay.ok else "Axiom could not simulate the two side by side"
        if depth:
            steps = depth + 2
        sat = f"sat -tempinduct -tempinduct-baseonly -seq 1 -maxsteps {steps} -prove trigger 0 -set-init-zero -show-ports"
        if reset:
            sat += f" -set-at 1 in_{reset} {0 if reset_low else 1}"
        rc, log = _yosys(load + "miter -equiv -make_outputs -flatten gold gate miter\n"
                         f"hierarchy -top miter\n{sat} miter\n", cwd, max(12, end - time.time()))
        table = _parse(log)
        if not table:
            error = re.search(r"ERROR: (.{1,120})", log)
            why = (f"{tried}, and {facts['why']}" if "why" in facts
                   else f"{tried}, and no proof in time" if rc in (0, -1)
                   else f"Yosys stopped: {error[1].strip()}" if error else "the solver gave no answer")
            return {"verdict": "unclear", "why": why}
        rows = [{p["name"]: int(row.get("in_" + p["name"], "0").replace("x", "0"), 2) for p in inputs}
                for row in table]
        if not replay.difference(rows):
            return {"verdict": "unclear", "why": "Yosys found a difference that simulation doesn't show. It can depend on the power-up state, or on code under `ifdef SYNTHESIS"}
        return missed(rows)


def differs(gold, gate, *, top, params, includes, ports, reset, reset_low, clock, cwd: Path) -> bool:
    """Do random inputs tell the two designs apart? Works for code that can't be synthesized."""
    inputs = [p for p in ports if p["dir"] == "input" and p["name"] != clock]
    replay = Replay(gold, gate, top, params, includes, ports, clock, cwd)
    return replay.difference(_random_rows(inputs, reset, reset_low)) is not None


def _random_rows(inputs: list[dict], reset, reset_low, patient: bool = False) -> list[dict]:
    """Reset, then inputs that change at random moments, with a new reset now and then.
    A patient run holds inputs for thousands of cycles, so that long counters get to their end."""
    count, waits, again = (20000, (1, 40, 700, 3000, 9000), 0.0001) if patient else (3000, (1, 1, 1, 2, 4, 16, 50), 0.004)
    rng = random.Random(1)
    on = 0 if reset_low else 1
    now = {p["name"]: 0 for p in inputs}
    left = dict.fromkeys(now, 0)
    if patient:  # first, every one-bit input stays on
        for p in inputs:
            if p["width"] == 1:
                now[p["name"]], left[p["name"]] = 1, 7000
    rows = []
    for n in range(count):
        for p in inputs:
            name, top = p["name"], (1 << p["width"]) - 1
            if left[name] == 0:
                now[name] = rng.choice((0, top, 1 << rng.randrange(p["width"]), rng.getrandbits(p["width"]),
                                        rng.getrandbits(p["width"])))
                left[name] = rng.choice(waits)
            left[name] -= 1
        if reset:
            now[reset] = on if n < 2 or patient and n == 7000 or rng.random() < again else 1 - on
        rows.append(dict(now))
    return rows


def link(data, folder: Path):
    """Memory files, where $readmemh looks for them."""
    for name, source in data:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        if not (folder / name).exists():
            (folder / name).symlink_to(source)


def _facts(mods: dict, clock: str | None) -> dict:
    """What a proof may take for granted about this pair of designs."""
    init, clocks = {}, set()
    for name in ("gold", "gate"):
        m = mods[name]
        init[name] = {n: v["attributes"]["init"] for n, v in m["netnames"].items() if "init" in v.get("attributes", {})}
        port = m["ports"].get(clock, {}).get("bits") if clock else None
        for c in m["cells"].values():
            kind = c["type"]
            if "latch" in kind or kind in ("$sr", "$ff", "$anyinit"):
                clocks.add("latch")
            elif "CLK" in c["connections"] and "dff" in kind or kind.startswith("$mem"):
                bits = c["connections"].get("CLK") or c["connections"].get("WR_CLK")
                clocks.add((bits == port, str(c["parameters"].get("CLK_POLARITY"))[-1]))
    facts = {"starts": bool(init["gold"] or init["gate"]), "same_init": init["gold"] == init["gate"], "one_clock": len(clocks) == 1 and next(iter(clocks))[0] is True}
    if clocks and not facts["one_clock"]:
        facts["why"] = "it has a latch or more than one clock, so the full proof doesn't apply"
    return facts


def _pdr(load, ports, clock, reset, reset_low, starts, cwd, timeout) -> tuple[int | None, bool]:
    """0: proved the same. N: the outputs can first differ at cycle N. None: no answer.
    The second value says whether registers had to start at 0."""
    abc = shutil.which("yosys-abc") or shutil.which("abc")
    if not abc:
        return None, False
    ins = [p for p in ports if p["dir"] == "input"]
    decl = ", ".join(f"input [{p['width'] - 1}:0] {p['name']}" for p in ins)
    conn = ", ".join(f".in_{p['name']}({p['name']})" for p in ins)
    active = f"{'!' if reset_low else ''}{reset}" if reset else "1'b1"
    seen = int(starts and not reset)  # starting values and no reset: compare from the very first cycle
    (cwd / "wrap.v").write_text(
        f"module axiom_wrap({decl}, output axiom_bad);\n  reg axiom_seen = {seen};\n  wire axiom_t;\n"
        f"  always @(posedge {clock}) if ({active}) axiom_seen <= 1;\n"
        f"  axiom_miter u({conn}, .trigger(axiom_t));\n  assign axiom_bad = axiom_seen & axiom_t;\nendmodule\n")
    rc, _ = _yosys(load + FORMAL, cwd, timeout)
    if rc:
        return None, False
    m = None
    for free in (True, False):
        r = call([abc, "-c", f"read_aiger {'free' if free else 'zero'}.aig; pdr -T {max(2, int(timeout / 2))}"], timeout, cwd=cwd)
        if r is None:
            return None, False
        if "Property proved" in r.stdout:
            return 0, not free
        m = re.search(r"asserted in frame (\d+)", r.stdout)
    return (int(m[1]) + 1 if m else None), False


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
        self.known = False
        bits = max(1, sum(p["width"] for p in self.ins))
        decl = [f"  {'reg' if p['dir'] == 'input' else 'wire'} [{p['width'] - 1}:0] {p['name']}"
                f"{' = 0' if p['dir'] == 'input' else ''};" for p in ports]
        conn = ", ".join(f".{p['name']}({p['name']})" for p in ports)
        over = "#(" + ", ".join(f".{k}({v})" for k, v in params.items()) + ")" if params else ""
        drive = f"{{{', '.join(p['name'] for p in self.ins)}}} = axiom_rows[axiom_i];" if self.ins else ""
        tick = f"{clock} = 1; #5 {clock} = 0; #1;" if clock else "#1;"
        shown = ", ".join(p["name"] for p in self.outs)
        (cwd / "replay.v").write_text(
            "`timescale 1ns/1ps\nmodule axiom_replay;\n" + "\n".join(decl) +
            f"\n  reg [{bits - 1}:0] axiom_rows [0:20479];\n  integer axiom_i, axiom_n;\n"
            f"  {top} {over} axiom_u ({conn});\n  initial begin\n"
            '    $readmemb("rows.txt", axiom_rows);\n    if (!$value$plusargs("n=%d", axiom_n)) axiom_n = 0;\n'
            f"    for (axiom_i = 0; axiom_i < axiom_n; axiom_i = axiom_i + 1) begin\n      {drive}\n"
            f'      #4 $display("@{" %b" * len(self.outs)}", {shown});\n      {tick}\n    end\n'
            "    $finish;\n  end\nendmodule\n")
        for label, files in (("a", gold), ("b", gate)):
            cmd = ["iverilog", "-g2012", "-s", "axiom_replay", "-o", str(cwd / f"{label}.vvp")]
            cmd += [f"-I{i}" for i in includes] + [str(f) for f in files] + [str(cwd / "replay.v")]
            built = call(cmd, 60)
            self.ok &= built is not None and built.returncode == 0

    def difference(self, rows: list[dict], known: bool = False) -> dict | None:
        """The first cycle where the original has a known value and the mutant differs.
        With known, the mutant's value must be known too."""
        known = known or self.known
        if not self.ok or len(rows) > 20480:
            return None
        text = "\n".join("".join(format(r[p["name"]], f"0{p['width']}b") for p in self.ins) or "0" for r in rows)
        (self.cwd / "rows.txt").write_text(text + "\n")
        seen = []
        for label in "ab":
            r = call(["vvp", self.cwd / f"{label}.vvp", f"+n={len(rows)}"], 30, cwd=self.cwd)
            if r is None:
                return None
            seen.append([m.split() for m in re.findall(r"^@ (.*)$", r.stdout, re.M)])
        for n, (a, b) in enumerate(zip(*seen), 1):
            for p, x, y in zip(self.outs, a, b):
                if x != y and not set(x) & set("xz") and not (known and "x" in y):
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
