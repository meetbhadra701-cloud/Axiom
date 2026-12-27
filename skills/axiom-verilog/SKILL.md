---
name: axiom-verilog
description: Write and verify synthesizable Verilog or SystemVerilog modules with tests that never saw the design's code, then test the tests by planting small faults in the design and proving which misses are real. Use this whenever the user wants to write, test, verify or review an RTL or HDL module, needs a cocotb testbench, asks whether a testbench is any good or why a bug got past it, wants to raise test quality or coverage for an FPGA or ASIC block, or has AI-written Verilog they don't trust yet, even if they never say "mutation testing". Runs locally with Icarus Verilog, Yosys and cocotb.
license: Apache-2.0
compatibility: Needs Python 3.9+, Icarus Verilog, Yosys and cocotb 2.x on Linux, macOS or WSL. Verilator is optional. Works with one agent or two.
metadata:
  author: Meet Bhadra
  version: "2.0.1"
---

# Axiom: Verilog checked by someone who never saw the code

Passing tests prove little if the same mind wrote the design and the tests, or if
the tests would also pass a broken design. Axiom closes both gaps:

1. **Independent tests.** The Verifier works in a folder that holds only the spec
   and the port list, so its tests follow the spec and not the code.
2. **Tested tests.** Axiom plants small faults in the design, one at a time, and
   runs the tests on each. A fault that no test notices is either proved harmless
   or turned into an exact input sequence that the tests forgot.

Commands are `axiom COMMAND MODULE`, run from the user's project folder. If `axiom`
isn't on PATH, use `python3 <skill folder>/scripts/axiom.py` in its place. (Another
program is also called axiom. Ours answers `axiom --version` with a bare 2.x number.)

Axiom finds the file that defines MODULE, the files it needs and `test_MODULE.py`
anywhere in the project. In a Tiny Tapeout project MODULE can be left out. Otherwise
point to files with `--rtl`, `--tb` and `--spec`, and add `-P NAME=VALUE` for parameters
or `-I DIR` for includes. If cocotb loads a Verilog wrapper, name it with `--wrapper`.
Options are remembered per module in `.axiom/`.

## Start here

Run `axiom doctor`. If a tool is missing, ask the user before you run
`sh <skill folder>/scripts/setup.sh`. It installs Icarus Verilog and Yosys with the
system's package manager, and cocotb in its own folder.

Then pick the path that fits the request:

| The user has | Do |
|---|---|
| An idea or a spec | The full loop below |
| RTL and cocotb tests | `axiom mutate MODULE`, then explain each miss and offer to add the check |
| RTL with no tests | Write the spec with the user, then start at step 3 |
| A testbench that isn't cocotb | Say that Axiom drives cocotb tests. Offer to write one from the spec |

## The full loop

**1. Agree on the spec.** Write `spec/MODULE.md` from `assets/spec-template.md`. Settle
reset style, latency, what happens at the edges and which input wins when two are
active. Ask the user about anything that changes behaviour, because the design and the
tests both come from this page and a gap here reaches both.

**2. Write the RTL** in `rtl/MODULE.v`. Read `references/rtl-rules.md` first. Run
`axiom check MODULE` until it builds cleanly. Do not write or read tests in this role.

**3. Hand off to a Verifier.** Run `axiom handoff MODULE`. It prints a folder outside
the project with the spec, the port list and `RULES.md`, and no RTL. Start a separate
agent with a fresh context there. Tell it only: "Work in FOLDER and follow RULES.md.
Read nothing outside it." Pass on nothing about how the design works.
`references/two-agents.md` has the exact commands for Claude Code, Codex and others.

Only one agent available? Write the tests before the RTL: do step 1, write
`tb/test_MODULE.py` from the spec, run `axiom freeze MODULE`, and only then write
the RTL. Tests can't copy a design that doesn't exist yet.

**4. Bring the tests back** with `axiom accept MODULE`. It refuses tests that read
internal signals. If the Verifier left questions about the spec, put them to the user.

**5. Run** `axiom verify MODULE`. It simulates, checks the build, plants the faults
and writes `reports/MODULE.md`.

**6. Act on the result:**

- **A test failed.** Compare the failure with the spec. If the RTL is wrong, fix the RTL
  with the smallest change that makes it right for all inputs. If the test is wrong, send
  the Verifier the spec line it misread, not the RTL.
- **A fault was missed.** Run `handoff` again. The folder now includes `GAPS.md`, which
  lists the forgotten input sequences and says nothing about the code. The Verifier adds
  checks from the spec. Then `accept` and `verify` again.
- **An output is NOT CHECKED.** No test looks at it. The Verifier adds a check from the spec.
- **A result is unclear.** Read that line yourself and tell the user what you think.
- **It never finished.** That's a tool or test-file problem. Don't report it as a bug.

Stop and ask the user after 5 rounds, or when the same failure comes back 3 times.

## Rules that keep the result honest

- Never make a test pass by special-casing its inputs, loosening an assertion or
  deleting a check. Real hardware doesn't know what the test expected.
- Never show the Verifier the RTL, the mutation list in the report or a description of
  how the design works. `GAPS.md` is the only feedback it gets on missed faults.
- Fill gaps with behaviour the spec calls for. A test added only to raise the score
  makes the score mean less.
- Report the numbers as printed: sample size, unclear cases and the independence line.
  If independence says "not shown", say so.
- "Verified" here means that independent tests pass and notice small faults. It isn't a
  formal proof, and it doesn't cover timing, clock crossings or a real board. Say so
  when the user is about to rely on it.

## Telling the user

Lead with the verdict, then the one thing to do. For example:

> `skid_buffer` passes, and its tests caught 24 of 24 planted faults. The tests came
> from an agent that saw only the spec. Not covered: timing on your board.

For a missed fault, say what could break in practice and not only the mutant id: "Your
tests would pass a UART whose line sits low while idle."

## More

- `references/reading-results.md`: what each verdict means, limits, speed, common errors
- `references/two-agents.md`: how to start the Verifier in each tool
- `references/rtl-rules.md`: rules for synthesizable, single-clock RTL
- `references/writing-tests.md`: cocotb patterns that catch the most faults
- `examples/skid_buffer/`: a finished run, with spec, RTL, tests and report

Questions or problems: mbhadra@ucsc.edu
