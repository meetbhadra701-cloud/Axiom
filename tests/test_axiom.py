"""Checks on Axiom itself. Run: python tests/test_axiom.py (no pytest needed)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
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

    def test_demo(self):
        r = cli("demo", cwd=self.dir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("caught 8 of 10", r.stdout)


class Install(unittest.TestCase):
    def test_both_copies_match(self):
        self.assertEqual((ROOT / "install.sh").read_text(), (SCRIPTS / "setup.sh").read_text())


if __name__ == "__main__":
    unittest.main(verbosity=1)
