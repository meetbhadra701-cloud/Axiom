# Rules for the RTL

These keep simulation and hardware in step. `axiom check` finds most violations.

- One clock, one reset, unless the spec says otherwise. Default: synchronous, active high.
- Registers: `always @(posedge clk)` with `<=`. Combinational: `always @(*)` with `=`. Never
  mix the two in one block.
- In a combinational block, give every output a default at the top, and every `case` a
  `default`. A path that assigns nothing infers a latch.
- Drive each signal from one block only.
- Reset every register that affects an output. Data-only pipeline registers may skip reset
  if a valid bit covers them and the spec allows it.
- No `initial` blocks, delays or `wait` in RTL. One exception: loading a ROM.
- Give widths to constants: `8'd0`, not `0`. Sign-extend on purpose, with the true sign bit.
- Check the full range of signed multiply and add. The most negative value times itself is
  the usual casualty.
- Start files with `` `default_nettype none `` and end them with `` `default_nettype wire ``.
- Write complete files. No "rest unchanged".

When you fix a bug, change as little as you can, and make it right for every input, not
only for the one in the failure message.
