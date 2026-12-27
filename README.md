# Axiom

**Your testbench passes. Would it still pass if the design were broken?**

Axiom plants small bugs in your Verilog, one at a time, and reruns your
[cocotb](https://www.cocotb.org) tests on each. Then it shows you the bugs that got past them.

## Set it up in a minute

```bash
curl -fsSL https://raw.githubusercontent.com/meetbhadra701-cloud/Axiom/v2/install.sh | sh
axiom demo
```

The first line installs what's missing: Icarus Verilog, Yosys and the `axiom` command. cocotb goes
into Axiom's own folder, so your Python isn't touched.
It may ask for your password. [Read the script first](install.sh) if you like.
No curl? Start the line with `wget -qO-` in place of `curl -fsSL`.
To remove Axiom again: `axiom uninstall`.

`axiom demo` takes about 10 seconds. It breaks a small UART whose tests all pass:

```text
uart_tx: the tests caught 8 of 10 planted faults (80.0%), missed 2
  3 more changed nothing you could see from outside (proved), so they don't count
  MISSED  M029 line 49: constant changed: `tx <= 1'b0;`
          cycle 1: rst=1 en=0 data=0, cycle 2: rst=0. Look at cycle 3, before its clock edge.
          Then tx should be 1, as in your design. With the fault it's 0.
  MISSED  M031 line 50: constant changed: `busy <= 1'b1;`
          cycle 1: rst=1 en=0 data=0, cycle 2: rst=0. Look at cycle 3, before its clock edge.
          Then busy should be 0, as in your design. With the fault it's 1.
```

So these tests would pass a UART whose line is stuck low while it has nothing to send.

| System | Setup |
|---|---|
| Ubuntu 24.04 and 22.04 | Tested on clean machines: 26 and 40 seconds |
| macOS with Homebrew, Debian 12, Fedora, Arch | Setup and the demo run there [on every change](https://github.com/meetbhadra701-cloud/Axiom/actions) |
| Windows | Use Ubuntu in WSL |
| Linux on ARM | cocotb has no ready-made package there, so setup stops and says so |

## Run it on your own design

Go to your project folder and name a module:

```bash
axiom mutate fifo
```

It finds the file that defines `fifo`, the files that one needs, and its tests: `test_fifo.py`,
in any folder. If it can't find something, it tells you which option to add. In a
[Tiny Tapeout](https://tinytapeout.com) project, plain `axiom mutate` checks your top module, and
`axiom mutate counter` checks a module called `counter` inside it with the same tests.

For each miss you get the line, the change, and a short run of inputs that shows it. Add those
inputs to your tests, check the output against your spec, and run it again. Axiom also names any
output that your tests never look at.

It tries up to 60 faults, picked the same way each time. Add `--all` to try every one.

`axiom verify fifo` does the same, saves a report in `reports/` and passes at 90% caught with every
output checked. `--min-score 100` makes it stricter. Everything else it writes is
in `.axiom/`, which git ignores.

You need cocotb tests that pass. If you have none, an AI agent can write them with the skill below.

## Use it from an AI agent

In Claude Code:

```text
/plugin install axiom-verilog --marketplace meetbhadra701-cloud/Axiom
```

In Codex, Cursor and others:

```bash
npx skills add meetbhadra701-cloud/Axiom
```

Then ask: *"Is my FIFO testbench any good?"* or *"Write and verify a debouncer."*

When the agent writes a module, it hands the tests to a second agent that sees only the spec
and the port list, so the tests follow the spec and not the code.

## What it found in 25 modules

This repository has 25 small modules (FIFO, UART, arbiter, FIR and so on). All their tests
passed in June 2026. Axiom then planted every one-line fault it knows:

| | |
|---|---|
| Faults planted | 659 |
| Real, after 24 were proved harmless | 635 |
| Caught by the June tests | 628 |
| Missed: 6 in `uart_tx`, 1 in `mac` | 7 |

Both test files have since been fixed, and now all 635 are caught. `make verify DUT=mac`
in a clone of this repository repeats a row. [Every number, and how it was made](docs/results.md).

Don't take Axiom's word for its verdicts either. `make cross-check` runs it on 29 small designs
that are easy to get wrong, and checks each verdict with a separate, plain simulation.

## What it can't tell you

- Whether your design is right. 100% means that no planted fault got past the tests, not that
  they check everything.
- Anything about timing, clock crossings or a real board. With latches or more than one clock it
  still finds misses, but most harmless faults end as "unclear".
- Anything about VHDL, UVM or testbenches written in Verilog alone. SystemVerilog works as far as
  Yosys can read it.
- What some faults on big designs mean. They end as "unclear": no test noticed, and no proof came
  in time. They count against the score, so read those lines yourself.

## Where the idea comes from

Planting faults to grade tests is called mutation testing. Software engineers have done it since
the 1970s, and chip companies have paid tools for it. [MCY](https://github.com/YosysHQ/mcy)
from YosysHQ does it for Verilog with formal checks that you set up yourself, which gives you
more control. Yosys, its ABC and Icarus Verilog do the hard work inside Axiom too.
I first used the method to audit public benchmarks, in
[GateTruth](https://arxiv.org/abs/2608.12635) (arXiv:2608.12635).

> **Correction, December 2026.** The version on arXiv says that 72% of the 46 RTLLM v2.0 designs I
> audited have tests that catch fewer than 95% of the planted faults. The corrected count is
> **26 of 46 (56.5%)**. The old one also blamed tests for simulations that hung and for faults that
> were never shown to change an output.
>
> The new count depends on resets: it's 22 if a reset in the middle of a run never counts, and 29 if
> it counts even where a design's description doesn't say what reset does. Here are
> [the counts](https://github.com/meetbhadra701-cloud/GateTruth/blob/main/external-audit/preregistration/AUTHOR_CHECK_2026-12-26.md#counts-before-and-after)
> and [the corrected paper's source](https://github.com/meetbhadra701-cloud/GateTruth/tree/main/paper). arXiv may take a few more days to show it.

## Questions, comments, concerns

Email me at [mbhadra@ucsc.edu](mailto:mbhadra@ucsc.edu), or
[open an issue](https://github.com/meetbhadra701-cloud/Axiom/issues/new/choose). If you tried
it, please [tell me what it found](https://github.com/meetbhadra701-cloud/Axiom/issues/new?template=used-it.yml),
even if that's nothing. The tool sends nothing back, so that's the only way I find out.

Meet Bhadra. [Contributing](CONTRIBUTING.md). Apache-2.0 license.
