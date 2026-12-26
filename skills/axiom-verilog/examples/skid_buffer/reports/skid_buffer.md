# skid_buffer: verified

2026-12-26 02:00 UTC, Axiom 2.0.0

| Check | Result |
|---|---|
| Tests | all 9 tests pass |
| Builds | clean: no latches, loops or multiple drivers, 33 cells |
| Planted faults caught | 24 of 24 (100.0%), floor 90% |
| Independent tests | separate folder. The tests came from a folder that held only the spec and the port list. |

## Planted faults

26 of 26 possible one-line faults were tried.
24 caught, 0 missed, 0 unclear, 2 proved harmless, 0 did not compile.
Unclear ones count against the score.

## To repeat this

| File | SHA-256 |
|---|---|
| spec/skid_buffer.md | `3d0fa0d91b267399ed20707ff471661f1ebffba3b1cf1f6455452bd070124912` |
| rtl/skid_buffer.v | `c01051ef4f6c33dabbed0e356bf4a57ab7b9e8a7a159a3685789e0e8d5f8ce83` |
| tb/test_skid_buffer.py | `a3a612d9dc23145ec5ac9d8d7e1ae6f1f33ed23e9fe441e4b640fd7a701c70f8` |

Parameters: defaults.  
Tools: iverilog 12.0, yosys 0.33, verilator 5.020, cocotb 2.1.0.

A pass means that the tests agree with the spec as the Verifier read it, and that they notice small
faults. It is not a formal proof, and it says nothing about timing, clock crossings or a real board.
