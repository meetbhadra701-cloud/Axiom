# Tests that catch faults

For the Verifier. Everything here works from the spec and the ports alone.

## Shape

```python
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

class Model:
    """The spec in plain Python. One call per clock cycle."""
    def __init__(self):
        self.count = 0
    def step(self, rst, en):
        if rst:
            self.count = 0
        elif en:
            self.count = (self.count + 1) % 256
        return self.count

async def cycle(dut, model, rst, en, note):
    dut.rst.value, dut.en.value = rst, en
    await RisingEdge(dut.clk)
    await Timer(1, unit="ns")
    want, got = model.step(rst, en), int(dut.count.value)
    assert got == want, f"{note}: rst={rst} en={en}: got {got}, expected {want}"

@cocotb.test()
async def follows_the_spec(dut):
    random.seed(1)
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    model = Model()
    await cycle(dut, model, 1, 0, "reset")
    for n in range(300):
        await cycle(dut, model, random.random() < 0.05, random.random() < 0.7, f"random {n}")
```

## What tests forget most

- **Idle outputs.** Check every output while nothing happens, right after reset too.
- **Every output, every cycle.** Checking data only when it is valid misses a stuck valid.
- **The most negative number.** Multiply and add it with itself.
- **Back to back.** Start the next job in the very cycle the last one ends.
- **Reset in the middle**, and reset together with enable.
- **Exact limits.** The value before, at and after each boundary.
- **Long enough runs** to wrap every counter once.
- **Other parameter values**, if the spec allows them. Run Axiom again with `-P`.
