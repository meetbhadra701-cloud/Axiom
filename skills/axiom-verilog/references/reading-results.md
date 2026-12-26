# Reading the results

## Verdicts for a planted fault

| Verdict | Meaning | What to do |
|---|---|---|
| caught | At least one test failed or hung on the broken design | Nothing |
| missed | Tests passed, and a replayed input sequence shows a wrong output | Close the gap |
| proved harmless | No output can ever differ after the first reset | Nothing. Not counted |
| unclear | Tests passed, and neither of the above was shown in time | Read the line. Counted against the score |
| did not compile | The change broke the syntax or a width | Nothing. Not counted |

NOT CHECKED is about an output, not a fault: Axiom held it at 0 or at all ones and the tests
still passed. `verify` fails until every output is checked. (Icarus only.)

Score = caught / (caught + missed + unclear). `verify` needs 90 (`--min-score`).
A small module at 90 can still have a serious gap, so read every missed line.

## How a survivor is judged

1. Yosys tries to match the two designs register by register.
2. Icarus runs both on 3000 cycles of random inputs and looks for a different output.
3. ABC's `pdr` engine tries to prove that the outputs never differ after a reset, for
   any number of cycles, or reports the first cycle where they can. In that case Yosys's
   SAT solver finds the inputs.

Axiom shortens the inputs and replays them on both designs. Only a replayed difference is
called "missed". The random inputs ignore any protocol the module expects, so check that a
miss can happen in real use before you add a test for it.

The proof assumes registers start at zero before the first reset, and one clock.

## Limits

- One clock domain. With several clocks, run `mutate --no-prove` and judge survivors by hand.
- Faults go into one file at a time, the one that defines MODULE. To test a submodule inside a
  larger design, name both: `axiom mutate SUBMODULE --design TOP`.
- Faults are one-line slips: wrong operator, boundary, constant, condition, a register that
  stops updating, swapped choices. They stand in for real bugs. They don't cover a feature
  that is missing from both the spec and the design.
- Wide multipliers and big memories can time out in the proof step and end as unclear.
- cocotb tests only. VHDL is not supported.

## Speed

Each fault takes one test run, and up to about 40 seconds more if no test notices it. They run
side by side, one per processor core. `--lines 40-60` tries only the lines you just changed.
Above 60 possible faults Axiom tries a random sample with a fixed seed. `--all` tries every one:
use it before a release. Keep a single test run under about 10 seconds.

## Common errors

| Message | Cause and fix |
|---|---|
| no test finished | Import error in the test, or a simulator problem. Read `.axiom/MODULE/sim.log` |
| the design did not compile | Syntax error, or a file that Axiom couldn't find: list the files with `--src` |
| no module named X | Put `PYTHONPATH=FOLDER` in front of the command, or install X in a `.venv` in the project |
| tests written for another cocotb version | Install that version in a `.venv` in the project. Axiom uses it first |
| reads `dut.x`, which is not a port | The test looks inside the design. Test through the ports |
| No Python with cocotb | Run `scripts/setup.sh`, or set `AXIOM_PYTHON` to a Python that has cocotb |
| reset or clock not found | Names other than clk/rst styles need `--clock` and `--reset` |

## Background

Planting faults to grade tests is an old idea in software and in chip verification. For
Verilog, YosysHQ's MCY tool does it with formal engines and your own scripts. Axiom's
share is to pair it with a Verifier that never sees the design, and to feed the misses
back as inputs only. The approach to grading testbenches comes from:

Meet Bhadra, "GateTruth: Auditing the Rigor of RTL Design Benchmarks via Mutation
Testing", arXiv:2608.12635, 2026.
