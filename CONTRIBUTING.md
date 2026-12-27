# Contributing

The most useful things to send:

1. **What it found in your design**, good or bad: [use the form](https://github.com/meetbhadra701-cloud/Axiom/issues/new?template=used-it.yml).
2. **A wrong verdict.** If Axiom calls a fault missed and it isn't, or proves one harmless
   that isn't, send the smallest module that shows it.
3. **A fault type that real bugs need.** Say which bug it stands for.

Questions: [mbhadra@ucsc.edu](mailto:mbhadra@ucsc.edu).

## Changing the code

- `make self-test` checks the tool. `make verify DUT=counter` runs one module end to end.
  Both must pass.
- `make cross-check` compares every verdict on `tests/tricky/` with a plain simulation. Run it
  after any change to `prove.py`, and add a design there for every wrong verdict you fix.
- The scripts use only Python's standard library. cocotb is needed only to run tests.
- The same source must always give the same faults with the same ids.
- A new example module needs `spec/`, `rtl/` and `tb/` files, a score of 95 or more with
  `--all`, and tests that came through `handoff` or `freeze`.
- `install.sh` and `skills/axiom-verilog/scripts/setup.sh` are the same file. Change both.
