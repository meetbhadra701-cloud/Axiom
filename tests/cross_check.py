"""Check Axiom's verdicts without using Axiom's judge.

The designs in tests/tricky/ each hold something that provers and simulators like to
disagree on. Their test checks nothing, so every fault gets a verdict. Then, for each one:

  proved harmless   180,000 random cycles in Icarus must show no difference
  missed            the inputs that Axiom printed must show one, in a fresh testbench

Run: python tests/cross_check.py [NAME...]     (1 to 3 minutes for all)
"""
import concurrent.futures as cf
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "axiom-verilog" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import mutants  # noqa: E402

NULL = ("import cocotb\nfrom cocotb.triggers import Timer\n@cocotb.test()\n"
        'async def t(dut):\n    await Timer(1, unit="ns")\n')


def ports(path: Path, options: list[str], work: Path) -> list[tuple[str, str, int]]:
    """(direction, name, width) for each port, from Yosys."""
    params = " ".join("-chparam {} {}".format(*o.split("=")) for o in options if "=" in o)
    subprocess.run(["yosys", "-q", "-p", f"read_verilog -sv {path}; hierarchy -top {path.stem} {params}; rename -top top; "
                    "proc; write_json ports.json"], cwd=work, check=True, capture_output=True)
    found = json.loads((work / "ports.json").read_text())["modules"]["top"]["ports"]
    return [(p["direction"], n, len(p["bits"])) for n, p in found.items()]


def run(tb: str, files: list[Path], work: Path) -> str:
    (work / "tb.sv").write_text(tb)
    built = subprocess.run(["iverilog", "-g2012", "-s", "tb", "-o", work / "tb.vvp", *files, work / "tb.sv"],
                           capture_output=True, text=True)
    if built.returncode:
        raise RuntimeError(built.stderr)
    return subprocess.run(["vvp", "-n", work / "tb.vvp"], cwd=work, capture_output=True, text=True).stdout


def side_by_side(mod, over, io, reset, low, seed) -> str:
    """Both versions get the same random inputs. Known outputs of the original must match."""
    on = f"{'!' * low}{reset}"
    ins = [n for d, n, _ in io if d == "input"]
    outs = [n for d, n, _ in io if d == "output"]
    clocks = [n for n in ins if n.startswith("clk")]
    tb = "".join(f"reg [{w - 1}:0] {n} = 0;\n" if d == "input" else f"wire [{w - 1}:0] want_{n}, got_{n};\n" for d, n, w in io)
    for name, instance, out in ((mod, "original", "want"), (mod + "_fault", "faulty", "got")):
        tb += f"{name} {over} {instance}({', '.join([f'.{n}({n})' for n in ins] + [f'.{n}({out}_{n})' for n in outs])});\n"
    differ = " || ".join(f"(^want_{n} !== 1'bx && want_{n} !== got_{n})" for n in outs)
    drive = "".join(f"    if ($urandom(s) % ((n >> 13) % 3 * 20 + 1) == 0) {n} = $urandom(s);\n" for n in ins if n not in [*clocks, reset])
    if reset:
        drive += f"    {reset} = {'!' * low}(n < 2 || $urandom(s) % 97 == 0);\n"
    ticks = ""
    for c in clocks:
        begins = f"if ({on}) seen = 1; " if reset and c == "clk" else ""
        ticks += f"    if ({'1' if c == 'clk' else '$urandom(s) % 2'}) begin {c} = 1; #1; {begins}check; #1 {c} = 0; #1 check; end\n"
    return (f"`timescale 1ns/1ps\nmodule tb;\n{tb}integer n, s = {seed}; reg seen = {int(not reset)};\n"
            f"task check; if (seen && ({differ})) begin $display(\"DIFFERENT at %0d\", n); $finish(0); end endtask\n"
            f"initial begin\n  for (n = 0; n < 60000; n = n + 1) begin\n{drive}    #1 check;\n{ticks}  end\n"
            "  $display(\"SAME\"); $finish(0);\nend\nendmodule\n")


def printed_inputs(mod, over, io, rows, output) -> str:
    """The rows from the report, in the plainest testbench there is."""
    clock = any(n == "clk" for _, n, _ in io)
    tb = "".join(f"{'reg' if d == 'input' else 'wire'} [{w - 1}:0] {n}{' = 0' * (d == 'input')};\n" for d, n, w in io)
    tb += f"{mod} {over} u({', '.join(f'.{n}({n})' for _, n, _ in io)});\ninitial begin\n"
    for n, row in enumerate(rows, 1):
        tb += "  " + " ".join(f"{k} = {v};" for k, v in row.items()) + " #4;"
        tb += f" $display(\"%b\", {output}); $finish(0);\n" if n == len(rows) else " clk = 1; #5 clk = 0; #1;\n" if clock else " #6;\n"
    return f"`timescale 1ns/1ps\nmodule tb;\n{tb}end\nendmodule\n"


def one(path: Path):
    mod, src = path.stem, path.read_text()
    options = re.search(r"\(run with (.*)\)", src.splitlines()[0])
    options = options[1].split() if options else []
    over = "#(" + ", ".join(".{}({})".format(*o.split("=")) for o in options if "=" in o) + ")" if options else ""
    with tempfile.TemporaryDirectory(prefix="cross-") as tmp:
        io = ports(path, options, Path(tmp))
    reset = next((n for _, n, _ in io if re.fullmatch(r"a?rst(_n)?|resetn", n)), None)
    low = bool(reset and reset.endswith("n"))
    count, wrong = {}, []
    with tempfile.TemporaryDirectory(prefix="cross-") as tmp:
        work = Path(tmp)
        shutil.copy(path, work)
        for f in path.parent.glob("*.hex"):
            shutil.copy(f, work)
        (work / f"test_{mod}.py").write_text(NULL)
        r = subprocess.run([sys.executable, SCRIPTS / "axiom.py", "mutate", mod, "--all", "--jobs", "1", *options],
                           cwd=work, capture_output=True, text=True)
        if r.returncode:
            return mod, count, [r.stdout + r.stderr]
        faults = {m.id: m.source for m in mutants.generate(src)}
        for row in json.loads((work / ".axiom" / mod / "mutation.json").read_text())["rows"]:
            verdict = row["verdict"]
            count[verdict] = count.get(verdict, 0) + 1
            fault = work / ("fault" + path.suffix)
            if verdict == "equivalent":
                text = faults[row["id"]]
                for m in re.findall(r"^module\s+(\w+)", src, re.M):
                    text = re.sub(rf"^(module\s+{m}\b|\s*{m}(?=\s+u\())", r"\1_fault", text, flags=re.M)
                fault.write_text(text)
                if any("SAME" not in run(side_by_side(mod, over, io, reset, low, seed), [path, fault], work) for seed in (1, 2, 3)):
                    wrong.append(f"{row['id']} was proved harmless, but simulation shows a difference: {row['after']}")
            elif verdict == "missed":
                fault.write_text(faults[row["id"]])
                tb = printed_inputs(mod, over, io, row["inputs"], row["output"])
                a, b = (run(tb, [f], work).strip() for f in (path, fault))
                if (a, b) != (row["original"], row["mutant"]) or a == b:
                    wrong.append(f"{row['id']} was called missed with {row['original']} and {row['mutant']}, but gives {a} and {b}: {row['after']}")
    return mod, count, wrong


def main() -> int:
    chosen = [p for p in sorted((ROOT / "tests" / "tricky").glob("*.*v")) if p.stem in sys.argv[1:] or not sys.argv[1:]]
    total, bad = {}, 0
    with cf.ThreadPoolExecutor(max(1, min(8, os.cpu_count() or 2))) as pool:
        for mod, count, wrong in pool.map(one, chosen):
            print(f"{mod:12}" + ", ".join(f"{n} {v}" for v, n in sorted(count.items())), flush=True)
            for w in wrong:
                print("   WRONG:", w)
            bad += len(wrong)
            for v, n in count.items():
                total[v] = total.get(v, 0) + n
    print(f"{len(chosen)} designs, {sum(total.values())} verdicts: " + ", ".join(f"{n} {v}" for v, n in sorted(total.items()))
          + f". Contradicted: {bad}")
    return int(bool(bad))


if __name__ == "__main__":
    sys.exit(main())
