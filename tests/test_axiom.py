"""Checks on Axiom itself. Run: python tests/test_axiom.py (no pytest needed)."""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "axiom-verilog" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import axiom  # noqa: E402
import mutants  # noqa: E402

COUNTER = """`default_nettype none
module c (input wire clk, input wire rst, input wire en, output reg [3:0] q);
  // a < b && c in a comment must not change
  always @(posedge clk) begin
    if (rst) q <= 4'd0;
    else if (en && q < 4'd9) q <= q + 4'd1;
    else if (en) q <= 4'd0;
  end
endmodule
"""
GOOD = """import random, cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer
@cocotb.test()
async def t(dut):
    random.seed(1)
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    q = 0
    for n in range(200):
        rst, en = int(n == 0 or random.random() < .03), int(random.random() < .8)
        dut.rst.value, dut.en.value = rst, en
        await RisingEdge(dut.clk); await Timer(1, unit="ns")
        q = 0 if rst else (q + en) % 10
        assert int(dut.q.value) == q
"""
NULL = """import cocotb
from cocotb.triggers import Timer
@cocotb.test()
async def t(dut):
    await Timer(1, unit="ns")
"""
WEAK = GOOD.replace("range(200)", "range(5)")


def cli(*args, cwd):
    return subprocess.run([sys.executable, str(SCRIPTS / "axiom.py"), *args], cwd=cwd, capture_output=True, text=True)


class Mutants(unittest.TestCase):
    def test_deterministic_and_single_change(self):
        a, b = mutants.generate(COUNTER), mutants.generate(COUNTER)
        self.assertEqual(a, b)
        for m in a:
            changed = [i for i, (x, y) in enumerate(zip(COUNTER.splitlines(), m.source.splitlines())) if x != y]
            self.assertEqual(changed, [m.line - 1])

    def test_leaves_header_and_comments_alone(self):
        lines = {m.line for m in mutants.generate(COUNTER)}
        self.assertEqual(lines, {5, 6, 7})

    def test_nonblocking_is_not_a_comparison(self):
        kinds = [m.kind for m in mutants.generate("module m(input c, input d, output reg q);\nalways @(posedge c) q <= !d;\nendmodule\n")]
        self.assertEqual(sorted(kinds), ["inversion", "stuck"])


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="axiom-test-"))
        for d in ("rtl", "tb", "spec"):
            (self.dir / d).mkdir()
        (self.dir / "rtl/c.v").write_text(COUNTER)
        (self.dir / "spec/c.md").write_text("# c\nDecade counter.\n")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_good_tests_score_full(self):
        (self.dir / "tb/test_c.py").write_text(GOOD)
        r = cli("verify", "c", "--all", cwd=self.dir)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        res = json.loads((self.dir / ".axiom/c/mutation.json").read_text())
        self.assertEqual(res["score"], 100.0)

    def test_weak_tests_get_a_replayable_gap(self):
        (self.dir / "tb/test_c.py").write_text(WEAK)
        r = cli("mutate", "c", "--all", "--min-score", "90", cwd=self.dir)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        rows = json.loads((self.dir / ".axiom/c/mutation.json").read_text())["rows"]
        missed = [x for x in rows if x["verdict"] == "missed"]
        self.assertTrue(any(x["step"] > 9 for x in missed), "the wrap at 9 needs a sequence deeper than the tests ran")
        gaps = (self.dir / ".axiom/c/GAPS.md").read_text()
        self.assertNotIn("<=", gaps)

    def test_output_that_no_test_reads(self):
        (self.dir / "rtl/c.v").write_text(COUNTER.replace("output reg [3:0] q)", "output reg [3:0] q, output wire top, output wire tied)").replace(
            "endmodule", "  assign top = q == 4'd9;\n  assign tied = 1'b0;\nendmodule"))
        (self.dir / "tb/test_c.py").write_text(GOOD + "        assert int(dut.tied.value) == 0\n")
        r = cli("verify", "c", "--all", cwd=self.dir)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(r.stdout.count("NOT CHECKED"), 1, r.stdout)
        self.assertIn("`top`", r.stdout)

    def test_real_bug_fails(self):
        (self.dir / "rtl/c.v").write_text(COUNTER.replace("q < 4'd9", "q <= 4'd9"))
        (self.dir / "tb/test_c.py").write_text(GOOD)
        r = cli("verify", "c", cwd=self.dir)
        self.assertEqual(r.returncode, 1)
        self.assertIn("NOT VERIFIED", r.stdout)

    def test_latch_is_reported(self):
        (self.dir / "rtl/c.v").write_text("module c(input a, input b, output reg q);\nalways @(*) if (a) q = b;\nendmodule\n")
        r = cli("check", "c", cwd=self.dir)
        self.assertEqual(r.returncode, 1)
        self.assertIn("latch", r.stdout)

    def test_handoff_holds_no_rtl_and_accept_refuses_peeking(self):
        box = self.dir.parent / (self.dir.name + "-box")
        try:
            r = cli("handoff", "c", "--to", str(box), cwd=self.dir)
            self.assertEqual(r.returncode, 0, r.stderr)
            text = "".join(f.read_text() for f in box.iterdir())
            self.assertNotIn("posedge clk", text)
            self.assertNotIn("4'd9", text)
            (box / "test_c.py").write_text(GOOD + "    dut.hidden.value\n")
            self.assertEqual(cli("accept", "c", cwd=self.dir).returncode, 2)
            (box / "test_c.py").write_text(GOOD)
            self.assertEqual(cli("accept", "c", cwd=self.dir).returncode, 0)
        finally:
            shutil.rmtree(box, ignore_errors=True)

    def test_freeze_needs_tests_before_rtl(self):
        (self.dir / "tb/test_c.py").write_text(GOOD)
        self.assertEqual(cli("freeze", "c", cwd=self.dir).returncode, 2)
        (self.dir / "rtl/c.v").unlink()
        self.assertEqual(cli("freeze", "c", cwd=self.dir).returncode, 0)

    def test_finds_files_anywhere(self):
        for d in ("rtl", "tb", "spec"):
            shutil.rmtree(self.dir / d)
        for d in ("hdl", "sim", "old"):
            (self.dir / d).mkdir()
        inner = "module inc(input [3:0] a, output [3:0] y);\nassign y = a + 4'd1;\nendmodule\n"
        (self.dir / "hdl/chip.v").write_text(COUNTER.replace("q <= q + 4'd1", "q <= n").replace(
            "  always", "  wire [3:0] n;\n  inc u(.a(q), .y(n));\n  always", 1))
        (self.dir / "hdl/helpers.v").write_text(inner)
        (self.dir / "old/helpers.v").write_text(inner.replace("4'd1", "4'd2"))
        (self.dir / "sim/test_c.py").write_text(GOOD)
        r = cli("mutate", "c", "--lines", "7-9", cwd=self.dir)
        self.assertIn("(100.0%)", r.stdout, r.stdout + r.stderr)

    def test_tiny_tapeout_project_needs_no_options(self):
        for d in ("rtl", "tb", "spec"):
            shutil.rmtree(self.dir / d)
        for d in ("src", "test"):
            (self.dir / d).mkdir()
        (self.dir / "info.yaml").write_text('project:\n  top_module:  "c"\n')
        (self.dir / "src/project.v").write_text(COUNTER)
        (self.dir / "test/tb.v").write_text("module tb();\nreg clk, rst, en; wire [3:0] q;\n"
                                            "c dut(.clk(clk), .rst(rst), .en(en), .q(q));\nendmodule\n")
        (self.dir / "test/test.py").write_text(GOOD.replace("assert int(dut.q.value) == q", "pass"))
        r = cli("mutate", "--all", cwd=self.dir)
        self.assertIn("(0.0%)", r.stdout, r.stdout + r.stderr)
        self.assertNotIn("proved", r.stdout, "a wrapper without ports must not make faults look harmless")

    def test_tiny_tapeout_project_with_an_include_file(self):
        for d in ("rtl", "tb", "spec"):
            shutil.rmtree(self.dir / d)
        for d in ("src", "test"):
            (self.dir / d).mkdir()
        (self.dir / "info.yaml").write_text('project:\n  top_module:  "c"\n')
        (self.dir / "src/top.vh").write_text("`define LAST 4'd9\n")
        (self.dir / "src/project.v").write_text('`include "top.vh"\n' + COUNTER.replace("4'd9", "`LAST"))
        (self.dir / "test/tb.v").write_text("module tb();\nreg clk, rst, en; wire [3:0] q;\n"
                                            "c dut(.clk(clk), .rst(rst), .en(en), .q(q));\nendmodule\n")
        (self.dir / "test/test.py").write_text(GOOD)
        r = cli("mutate", "--all", cwd=self.dir)
        self.assertIn("(100.0%)", r.stdout, r.stdout + r.stderr)

    def test_tiny_tapeout_top_names_the_modules_inside(self):
        for d in ("rtl", "tb", "spec"):
            shutil.rmtree(self.dir / d)
        for d in ("src", "test"):
            (self.dir / d).mkdir()
        (self.dir / "info.yaml").write_text('project:\n  top_module:  "tt_um_c"\n')
        (self.dir / "src/c.v").write_text(COUNTER)
        (self.dir / "src/project.v").write_text("module tt_um_c(input wire clk, rst, en, output wire [3:0] q, output wire z);\n"
                                                "assign z = 1'b0;\nc u(.clk(clk), .rst(rst), .en(en), .q(q));\nendmodule\n")
        (self.dir / "test/tb.v").write_text("module tb();\nreg clk, rst, en; wire [3:0] q; wire z;\n"
                                            "tt_um_c dut(.clk(clk), .rst(rst), .en(en), .q(q), .z(z));\nendmodule\n")
        (self.dir / "test/test.py").write_text(GOOD)
        r = cli("mutate", "--all", cwd=self.dir)
        self.assertIn("For the modules inside it: axiom mutate c", r.stdout, r.stdout + r.stderr)
        r = cli("mutate", "c", "--all", cwd=self.dir)
        self.assertIn("(100.0%)", r.stdout, r.stdout + r.stderr)
        self.assertNotIn("modules inside it", r.stdout)

    def test_missing_include_file_is_named(self):
        self.write('`include "nowhere.vh"\n' + COUNTER, GOOD)
        r = cli("mutate", "c", cwd=self.dir)
        self.assertIn("Include file nowhere.vh not found", r.stdout + r.stderr)
        self.assertIn("-I FOLDER", r.stdout + r.stderr)

    def write(self, rtl, tb):
        (self.dir / "rtl/c.v").write_text(rtl)
        (self.dir / "tb/test_c.py").write_text(tb)

    def survivors(self, src, name="c", extra=(), files=()):
        """Verdicts for a design whose test checks nothing, so that every fault reaches the judge."""
        d = Path(tempfile.mkdtemp(dir=self.dir))
        (d / f"{name}.v").write_text(src)
        for f, text in files:
            (d / f).write_text(text)
        (d / f"test_{name}.py").write_text(NULL)
        r = cli("mutate", name, "--all", *extra, cwd=d)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rows = json.loads((d / ".axiom" / name / "mutation.json").read_text())["rows"]
        return {row["after"]: row for row in rows}

    def test_starting_values_are_not_harmless(self):
        """No reset: a changed starting value shows, and so does a flag that can't be set."""
        got = self.survivors("module c(input clk, input d, output reg seen);\ninitial seen = 1'b0;\n"
                             "always @(posedge clk) if (d) seen <= 1'b1;\nendmodule\n")
        self.assertTrue(got)
        self.assertEqual({r["verdict"] for r in got.values()}, {"missed"}, got)

    def test_power_up_assumption_is_reported(self):
        """Without a reset, two copies of one register can power up apart, and stay so until `en`."""
        src = ("module c(input clk, input en, input d, output q, output same);\nreg a, b;\n"
               "always @(posedge clk) %sbegin a <= d; b <= d; end\n"
               "assign q = a; assign same = a & b;\nendmodule\n")
        fault = "assign q = a; assign same = a | b;"
        always, gated = (self.survivors(src % cond)[fault] for cond in ("", "if (en) "))
        self.assertEqual((always["verdict"], "assumes" in always), ("equivalent", False))
        self.assertEqual((gated["verdict"], "assumes" in gated), ("equivalent", True))

    def test_a_lost_reset_is_not_harmless(self):
        """A register that is only ever reset: without that, it keeps whatever it powered up with."""
        got = self.survivors("module c(input clk, input rst, input d, output reg q, output reg cfg);\n"
                             "always @(posedge clk)\nif (rst) begin\nq <= 1'b0;\ncfg <= 1'b0;\nend else q <= d;\nendmodule\n")
        self.assertEqual({r["verdict"] for r in got.values()}, {"missed"}, got)

    def test_prefers_a_wrong_value_over_an_unknown_one(self):
        """A reset that does nothing: x at power-up is easy to wave away, a reset in the middle isn't."""
        got = self.survivors("module c(input clk, input rst, input d, output reg q);\n"
                             "always @(posedge clk) if (rst) q <= 1'b0; else q <= d;\nendmodule\n")
        miss = got["always @(posedge clk) if (rst) q <= q; else q <= d;"]
        self.assertEqual((miss["original"], miss["mutant"]), ("0", "1"))

    def test_wire_index_on_the_left_is_left_alone(self):
        src = "module c(input a, output [1:0] y);\nassign y[0] = a;\nassign y[1] = ~a;\nendmodule\n"
        self.assertEqual({m.kind for m in mutants.generate(src)}, {"inversion"})

    def test_memory_does_not_block_the_proof(self):
        got = self.survivors("module c(input clk, input rst, input wr, input [3:0] d, input [1:0] a, output reg [3:0] q);\n"
                             "reg [3:0] m [0:3];\nalways @(posedge clk) begin\nif (wr) m[a] <= d;\n"
                             "if (rst) q <= 4'd0; else q <= wr ? d : m[a];\nend\n"
                             "wire off = 1'b0;\nwire [3:0] unused = d & {4{off}};\nendmodule\n", extra=["--lines", "7-8"])
        self.assertEqual({r["verdict"] for r in got.values()}, {"equivalent"}, got)

    def test_memory_file_reaches_the_judge(self):
        got = self.survivors("module c(input clk, input [1:0] a, output reg [3:0] q);\nreg [3:0] m [0:3];\n"
                             'initial $readmemh("m.hex", m);\nalways @(posedge clk) q <= m[a] + 4\'d1;\nendmodule\n',
                             files=[("m.hex", "1 5 9 c\n")])
        self.assertEqual({r["verdict"] for r in got.values()}, {"missed"}, got)

    def test_long_counter(self):
        got = self.survivors("module c(input clk, input rst, input en, output reg hit);\nreg [12:0] n;\n"
                             "always @(posedge clk) begin\nif (rst) n <= 13'd0; else if (en) n <= n + 13'd1; else n <= 13'd0;\n"
                             "hit <= n == 13'd5000;\nend\nendmodule\n", extra=["--lines", "5"])
        self.assertEqual(got["hit <= n == 13'd5001;"]["verdict"], "missed")

    def test_unseeded_random_tests_score_the_same_twice(self):
        self.write(COUNTER, GOOD.replace("    random.seed(1)\n", "").replace("range(200)", "range(12)"))
        runs = [cli("mutate", "c", cwd=self.dir).stdout for _ in range(2)]
        self.assertEqual(*runs)

    def test_only_its_own_folder_is_written(self):
        d = self.dir / "my chip project"
        (d / "rtl files").mkdir(parents=True)
        (d / "rtl files" / "c.v").write_bytes(COUNTER.replace("// a", "// \u00b5s, a").encode("latin-1"))
        (d / "test_c.py").write_text(GOOD)
        before = {f: f.read_bytes() for f in d.rglob("*") if f.is_file()}
        r = cli("mutate", "rtl files/c.v", cwd=d)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        after = {f: f.read_bytes() for f in d.rglob("*") if f.is_file() and ".axiom" not in f.parts}
        self.assertEqual(before, after)

    def test_interrupt_leaves_nothing_behind(self):
        self.write(COUNTER, GOOD.replace("range(200)", "range(10**9)"))
        env = {**os.environ, "TMPDIR": str(self.dir / "tmp")}
        (self.dir / "tmp").mkdir()
        p = subprocess.Popen([sys.executable, str(SCRIPTS / "axiom.py"), "mutate", "c"], cwd=self.dir, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        time.sleep(4)
        p.send_signal(signal.SIGINT)
        out, _ = p.communicate(timeout=10)
        self.assertIn("Stopped", out)
        self.assertEqual(p.returncode, 130)
        self.assertEqual(list((self.dir / "tmp").iterdir()), [])
        time.sleep(0.5)
        left = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout
        self.assertNotIn(str(self.dir), left)

    def test_messages_say_what_to_do(self):
        self.write(COUNTER, GOOD)
        for args, want in ((["mutate", "d"], "--rtl PATH"), (["mutate", "cc"], "Did you mean c?"), (["c"], "axiom mutate c"), (["mutate", "c", "--jobs", "0"], "whole number"),
                           (["mutate", "c", "--clock", "ck"], "clk, rst, en"), (["mutate", "c", "--root", "nope"], "no folder")):
            r = cli(*args, cwd=self.dir)
            self.assertEqual(r.returncode, 2)
            self.assertIn(want, r.stderr)
        self.write(COUNTER.replace("begin", "begin begin"), GOOD)
        self.assertIn("did not compile", cli("verify", "c", cwd=self.dir).stderr)

    def test_uninstall(self):
        home = self.dir / "home"
        shutil.copytree(SCRIPTS.parent, home / "share" / "axiom" / "skill", ignore=shutil.ignore_patterns(".axiom", "__pycache__"))
        (home / "share" / "axiom" / "axiom").write_text("#!/bin/sh\n")
        (home / "bin").mkdir()
        (home / "bin" / "axiom").symlink_to(home / "share" / "axiom" / "axiom")
        (home / "sbin").symlink_to(home / "bin")  # as on Fedora
        env = {**os.environ, "XDG_DATA_HOME": str(home / "share"), "PATH": f"{home / 'sbin'}:{home / 'bin'}:{os.environ['PATH']}"}
        r = subprocess.run([sys.executable, str(home / "share" / "axiom" / "skill" / "scripts" / "axiom.py"), "uninstall", "--yes"],
                           env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([list((home / x).iterdir()) for x in ("bin", "share")], [[], []])

    def test_demo(self):
        r = cli("demo", cwd=self.dir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("caught 8 of 10", r.stdout)


class Install(unittest.TestCase):
    def test_both_copies_match(self):
        self.assertEqual((ROOT / "install.sh").read_text(), (SCRIPTS / "setup.sh").read_text())


if __name__ == "__main__":
    unittest.main(verbosity=1)
