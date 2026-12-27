# Results on the 25 example modules

Measured on December 27, 2026 with Icarus Verilog 12.0, Yosys 0.33, Verilator 5.020, cocotb
2.1.0 and Python 3.13 on Ubuntu 24.04. Every possible one-line fault was tried, not a sample.

| Module | What it is | Faults planted | Proved harmless | Could not be built | Real faults | Caught by the June tests | Caught now |
|---|---|---|---|---|---|---|---|
| [barrel_shift](../rtl/barrel_shift.v) | Arithmetic barrel shifter | 8 | 0 | 0 | 8 | 8 | 8 |
| [counter](../rtl/counter.v) | 8-bit counter | 7 | 0 | 0 | 7 | 7 | 7 |
| [crc8](../rtl/crc8.v) | CRC-8/MAXIM | 31 | 0 | 0 | 31 | 31 | 31 |
| [debounce](../rtl/debounce.v) | Debouncer | 18 | 0 | 0 | 18 | 18 | 18 |
| [delta_sigma](../rtl/delta_sigma.v) | Delta-sigma modulator | 11 | 0 | 0 | 11 | 11 | 11 |
| [edge_det](../rtl/edge_det.v) | Edge detector | 27 | 0 | 0 | 27 | 27 | 27 |
| [fifo](../rtl/fifo.v) | Synchronous FIFO | 62 | 0 | 0 | 62 | 62 | 62 |
| [fir](../rtl/fir.v) | 4-tap FIR filter | 14 | 1 | 0 | 13 | 13 | 13 |
| [gray_codec](../rtl/gray_codec.v) | Gray code converter | 14 | 0 | 0 | 14 | 14 | 14 |
| [iir_biquad](../rtl/iir_biquad.v) | IIR biquad filter | 35 | 1 | 0 | 34 | 34 | 34 |
| [lfsr](../rtl/lfsr.v) | 16-bit LFSR | 10 | 0 | 0 | 10 | 10 | 10 |
| [mac](../rtl/mac.v) | Signed multiply-accumulate | 13 | 0 | 0 | 13 | **12** | 13 |
| [mixer](../rtl/mixer.v) | Signed mixer | 6 | 0 | 0 | 6 | 6 | 6 |
| [moving_avg](../rtl/moving_avg.v) | Moving average | 37 | 0 | 0 | 37 | 37 | 37 |
| [nco](../rtl/nco.v) | Phase accumulator | 6 | 0 | 0 | 6 | 6 | 6 |
| [one_hot](../rtl/one_hot.v) | One-hot decoder | 8 | 0 | 0 | 8 | 8 | 8 |
| [pipe_delay](../rtl/pipe_delay.v) | Pipeline delay | 16 | 0 | 0 | 16 | 16 | 16 |
| [prio_enc](../rtl/prio_enc.v) | Priority encoder | 12 | 0 | 0 | 12 | 12 | 12 |
| [pwm](../rtl/pwm.v) | PWM generator | 11 | 0 | 0 | 11 | 11 | 11 |
| [rr_arb](../rtl/rr_arb.v) | Round-robin arbiter | 38 | 1 | 0 | 37 | 37 | 37 |
| [sat_adder](../rtl/sat_adder.v) | Saturating adder | 22 | 2 | 0 | 20 | 20 | 20 |
| [shift_reg](../rtl/shift_reg.v) | Shift register | 9 | 0 | 0 | 9 | 9 | 9 |
| [sine_lut](../rtl/sine_lut.v) | Sine table | 141 | 4 | 0 | 137 | 137 | 137 |
| [strobe_gen](../rtl/strobe_gen.v) | Strobe generator | 19 | 0 | 0 | 19 | 19 | 19 |
| [uart_tx](../rtl/uart_tx.v) | UART transmitter | 84 | 15 | 0 | 69 | **63** | 69 |
| **Total** | | **659** | **24** | **0** | **635** | **628** | **635** |

"June tests" are the ones in tag `v1.0` (June 18, 2026), which also holds the commits named
below. `uart_tx` runs with 4 clocks per bit, as its spec suggests for simulation.

Axiom 2.0.0 counted 636 real faults and 629 caught. One of them, in `gray_codec`, changed which bit
a wire drives. A build check finds that kind before any test does, so 2.0.1 doesn't plant it.

The tests also look at every output of all 25 modules: with any output held at 0, or at 1, where
the design would do otherwise, at least one test fails.

To repeat a row: `make verify DUT=fifo`. For all of them: `make all-verify`.

## What the June tests missed

All 25 modules passed their June tests, and all 25 build with no latches, loops or multiple
drivers. The designs were right in every case below. The tests just wouldn't have told me if
they weren't.

**`uart_tx`: 6 faults**

| The tests would have passed a transmitter that | Shown by |
|---|---|
| holds the line low while idle | reset, then wait 2 cycles |
| reports busy while idle | reset, then wait 2 cycles |
| cuts short the start bit of a back-to-back byte (2 faults) | a second byte on the last cycle of the stop bit |
| sends the old byte again in place of the second one | the same |
| loses a back-to-back byte | the same |

**`mac`: 1 fault.** The tests never multiplied the most negative number by itself. A wrong
sign bit in the product, right for every other input, went unnoticed.

## How the gaps were closed

A new Verifier, an AI agent with a fresh context, got the spec, the port list, the old tests
and the forgotten input sequences. It didn't get the RTL. It extended both test files, and
the scores above are the result.

It also found something that I had missed. The `uart_tx` spec said in one place that `en` is
ignored while `busy` is high, and in another that a new byte can start with no idle gap. Both
can't hold on the last cycle of the stop bit. The RTL had accepted the byte there since a fix
on June 18, so I settled the spec that way.

## First-pass rate in June

21 of the 25 designs (84%) were right as first handed over. Four needed a change to the RTL
before their tests passed:

| Module | Fix | Commit |
|---|---|---|
| fir | coefficient order | dfdd40e |
| lfsr | feedback bit | 87ad0af |
| pipe_delay | split the first pipeline stage | e792e01 |
| uart_tx | accept a byte at the end of the stop bit | f5f4206 |

The `[iter 1]` labels on the last two commits don't show this. The diffs do.

## A module that wasn't in the library

`skid_buffer`, a two-entry valid/ready buffer, went through the whole loop on the same day:
spec, RTL, a blind Verifier, 9 tests. The tests caught 24 of 24 real faults at the first try,
and 2 more were proved harmless. All files are in
[the skill's example folder](../skills/axiom-verilog/examples/skid_buffer).

## Can the verdicts be trusted?

`make cross-check` runs Axiom on 29 small designs with things that provers and simulators tend
to disagree on: starting values, lost resets, two clocks, latches, memories, signed math and so
on. Their test checks nothing, so all 224 faults get a verdict. A separate script then builds its
own testbenches in Icarus. December 27, 2026:

| Verdict | Count | Checked by | Contradicted |
|---|---|---|---|
| missed | 206 | The printed inputs give exactly the printed outputs | 0 |
| proved harmless | 6 | 180,000 random cycles show no difference | 0 |
| unclear | 12 | Nothing. They count against the score | |

Version 2.0.0 fails this check: 9 of the 15 faults that it called harmless weren't. Those designs
have starting values and no reset, use both clock edges, drive one wire twice, or hold code that
only a simulator sees. Version 2.0.1 fixes all 9. The 24 harmless faults in the modules above also
hold up in the same kind of simulation, so that number didn't change.

## Read this before you quote a number

- The faults are small slips made by a program. They stand in for real bugs, and they aren't
  a sample of them.
- 100% means that no planted fault got past the tests. It doesn't prove the design right.
- The modules are small: 25 blocks, each a single file with one clock.
- The same AI model wrote the skid buffer's RTL and its tests, in separate sessions that didn't
  share anything but the spec. Two different models would be a stronger test.
