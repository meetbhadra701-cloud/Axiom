"""Black-box cocotb tests for skid_buffer, written from SPEC.md and INTERFACE.md only."""

import itertools
import random
from collections import deque

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

PERIOD_NS = 40
SEED = 20261226


class Model:
    """Reference model of the Behaviour section of SPEC.md."""

    def __init__(self):
        self.held = deque()
        self.m_data = 0

    @property
    def s_ready(self):
        return int(len(self.held) < 2)

    @property
    def m_valid(self):
        return int(len(self.held) > 0)

    def edge(self, rst, s_valid, s_data, m_ready):
        if rst:
            self.held.clear()
            self.m_data = 0
            return
        # Both handshakes use the values that were present before the edge.
        push = s_valid and self.s_ready
        pop = m_ready and self.m_valid
        if pop:
            self.held.popleft()
        if push:
            self.held.append(s_data)
        if self.held:
            self.m_data = self.held[0]
        # Otherwise the buffer is empty and m_data keeps what it showed.


def as_int(handle, name, where):
    value = handle.value
    try:
        return int(value)
    except ValueError:
        raise AssertionError(
            f"{where}: {name} expected a known value, actual {value}"
        ) from None


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.model = Model()
        self.cycle = 0
        try:
            self.width = len(dut.s_data)
        except TypeError:  # a 1-bit port may be presented as a scalar
            self.width = 1
        self.mask = (1 << self.width) - 1

    def drive(self, rst=0, s_valid=0, s_data=0, m_ready=0):
        self.dut.rst.value = int(rst)
        self.dut.s_valid.value = int(s_valid)
        self.dut.s_data.value = s_data & self.mask
        self.dut.m_ready.value = int(m_ready)

    def check(self, note):
        where = f"cycle {self.cycle}, {note}"
        expected = {
            "s_ready": self.model.s_ready,
            "m_valid": self.model.m_valid,
            "m_data": self.model.m_data,
        }
        for name, want in expected.items():
            got = as_int(getattr(self.dut, name), name, where)
            assert got == want, (
                f"{where}: {name} expected {want:#x}, actual {got:#x} "
                f"(model holds {[hex(w) for w in self.model.held]})"
            )

    def expect(self, s_ready, m_valid, m_data):
        """Hand-written expectation, independent of the reference model."""
        want = (s_ready, m_valid, m_data & self.mask)
        where = f"cycle {self.cycle}"
        got = tuple(
            as_int(getattr(self.dut, n), n, where)
            for n in ("s_ready", "m_valid", "m_data")
        )
        assert got == want, (
            f"{where}: (s_ready, m_valid, m_data) expected {want}, actual {got}"
        )

    async def start(self, **inputs):
        """Start the clock and reset with a single rising edge."""
        inputs.setdefault("rst", 1)
        self.dut.clk.value = 0
        self.drive(**inputs)
        await Timer(1, unit="ns")
        cocotb.start_soon(Clock(self.dut.clk, PERIOD_NS, unit="ns").start())
        await RisingEdge(self.dut.clk)
        await Timer(1, unit="ns")
        self.model.edge(1, 0, 0, 0)
        self.check("after the first reset edge")

    async def step(self, rst=0, s_valid=0, s_data=0, m_ready=0):
        """Run one cycle. Call it, and it returns, 1 ns after a rising edge."""
        s_data &= self.mask
        self.drive(rst, s_valid, s_data, m_ready)
        desc = f"rst={rst} s_valid={s_valid} s_data={s_data:#x} m_ready={m_ready}"
        # New inputs must not reach the outputs before the next rising edge.
        await Timer(1, unit="ns")
        self.check(f"before the edge, inputs changed to {desc}")
        await FallingEdge(self.dut.clk)
        await Timer(1, unit="ns")
        self.check(f"after the falling edge with {desc}")
        await RisingEdge(self.dut.clk)
        await Timer(1, unit="ns")
        self.model.edge(rst, s_valid, s_data, m_ready)
        self.cycle += 1
        self.check(f"after the rising edge with {desc}")

    async def fill(self, words):
        """From an empty buffer, load up to two words with the receiver stalled."""
        for word in words:
            await self.step(s_valid=1, s_data=word)

    async def drain(self):
        """Take everything, then idle, with noise on s_data throughout."""
        for i in range(4):
            await self.step(s_data=0x5A ^ i, m_ready=1)


@cocotb.test()
async def reset_state_and_idle(dut):
    """One reset edge is enough, even with a transfer offered, and idle is stable."""
    tb = Bench(dut)
    await tb.start(s_valid=1, s_data=0xFF, m_ready=1)
    tb.expect(1, 0, 0)
    for m_ready in (0, 1, 1, 0):
        await tb.step(rst=1, s_valid=1, s_data=0xA5, m_ready=m_ready)
        tb.expect(1, 0, 0)
    for m_ready in (0, 1, 1, 0):
        await tb.step(s_data=0xFF, m_ready=m_ready)
        tb.expect(1, 0, 0)


@cocotb.test()
async def single_word_and_hold_when_empty(dut):
    """A word shows after its own edge, waits for the receiver, then stays visible."""
    tb = Bench(dut)
    await tb.start()
    for m_ready_at_push in (0, 1):
        await tb.step(s_valid=1, s_data=0xA5, m_ready=m_ready_at_push)
        tb.expect(1, 1, 0xA5)
        for _ in range(3):
            await tb.step(s_data=0x5A)
            tb.expect(1, 1, 0xA5)
        await tb.step(s_data=0x5A, m_ready=1)
        tb.expect(1, 0, 0xA5)
        for m_ready in (0, 1, 1):
            await tb.step(s_data=0x5A, m_ready=m_ready)
            tb.expect(1, 0, 0xA5)


@cocotb.test()
async def stall_fill_and_drain(dut):
    """Two words are held, further offers are ignored, and order is kept."""
    tb = Bench(dut)
    await tb.start()
    await tb.step(s_valid=1, s_data=0x11)
    tb.expect(1, 1, 0x11)
    await tb.step(s_valid=1, s_data=0x22)
    tb.expect(0, 1, 0x11)
    for word in (0x33, 0x44, 0x55, 0x66):
        await tb.step(s_valid=1, s_data=word)
        tb.expect(0, 1, 0x11)
    # Full with both sides asking: only the receiver's transfer happens.
    await tb.step(s_valid=1, s_data=0x77, m_ready=1)
    tb.expect(1, 1, 0x22)
    # One held with both sides transferring: the count stays at one.
    await tb.step(s_valid=1, s_data=0x88, m_ready=1)
    tb.expect(1, 1, 0x88)
    await tb.step(s_data=0x99, m_ready=1)
    tb.expect(1, 0, 0x88)
    await tb.drain()


@cocotb.test()
async def full_throughput(dut):
    """With both sides held high, one word goes in and one comes out per cycle."""
    tb = Bench(dut)
    await tb.start()
    for i in range(300):
        word = (i * 37 + 1) & tb.mask
        await tb.step(s_valid=1, s_data=word, m_ready=1)
        tb.expect(1, 1, word)
    await tb.drain()


@cocotb.test()
async def every_occupancy_and_input_combination(dut):
    """Every pair of input combinations, from each occupancy, including reset."""
    tb = Bench(dut)
    await tb.start()
    combos = list(itertools.product((0, 1), repeat=3))
    word = 0
    for count in range(3):
        for first, second in itertools.product(combos, repeat=2):
            await tb.step(rst=1)
            for _ in range(count):
                word += 29
                await tb.step(s_valid=1, s_data=word)
            for rst, s_valid, m_ready in (first, second):
                word += 29
                await tb.step(rst, s_valid, word, m_ready)
            await tb.drain()


@cocotb.test()
async def reset_in_the_middle_of_work(dut):
    """Reset drops held words and offers, and nothing old returns afterwards."""
    tb = Bench(dut)
    await tb.start()
    for count in range(3):
        for s_valid, m_ready in itertools.product((0, 1), repeat=2):
            await tb.fill([0xC3, 0x3D][:count])
            await tb.step(rst=1, s_valid=s_valid, s_data=0xFF, m_ready=m_ready)
            tb.expect(1, 0, 0)
            await tb.step(s_data=0xFF, m_ready=1)
            tb.expect(1, 0, 0)
            # The buffer has its full depth again straight after reset.
            await tb.fill([0x12, 0x35])
            tb.expect(0, 1, 0x12)
            await tb.step(m_ready=1)
            tb.expect(1, 1, 0x35)
            await tb.step(m_ready=1)
            tb.expect(1, 0, 0x35)


@cocotb.test()
async def data_values(dut):
    """All-zero, all-one and single-bit words pass through both storage places."""
    tb = Bench(dut)
    await tb.start()
    words = [0, tb.mask, 0]
    words += [1 << b for b in range(tb.width)]
    words += [tb.mask ^ (1 << b) for b in range(tb.width)]
    if tb.width <= 8:
        words += range(1 << tb.width)
    for word in words:
        other = tb.mask ^ word
        await tb.fill([word, other])
        tb.expect(0, 1, word)
        await tb.step(s_data=word, m_ready=1)
        tb.expect(1, 1, other)
        await tb.step(s_data=word, m_ready=1)
        tb.expect(1, 0, other)


@cocotb.test()
async def inputs_within_a_cycle_have_no_effect(dut):
    """Inputs, reset included, matter only at the rising edge."""
    tb = Bench(dut)
    await tb.start()
    combos = list(itertools.product((0, 1), repeat=3))
    for count in range(3):
        await tb.step(rst=1)
        await tb.fill([0x96, 0x4B][:count])
        for phase in ("clock high", "clock low"):
            for rst, s_valid, m_ready in combos + combos[::-1]:
                tb.drive(rst, s_valid, 0xFF * s_valid, m_ready)
                await Timer(1, unit="ns")
                tb.check(
                    f"{phase}, mid-cycle rst={rst} s_valid={s_valid} m_ready={m_ready}"
                )
            if phase == "clock high":
                await FallingEdge(dut.clk)
                await Timer(1, unit="ns")
                tb.check("after the falling edge")
        # All inputs go idle before the edge, so nothing may have happened.
        tb.drive()
        await RisingEdge(dut.clk)
        await Timer(1, unit="ns")
        tb.model.edge(0, 0, 0, 0)
        tb.cycle += 1
        tb.check("after an idle edge that followed mid-cycle input changes")
        await tb.drain()


@cocotb.test()
async def random_traffic(dut):
    """Random traffic at several sender and receiver rates, with rare resets."""
    tb = Bench(dut)
    await tb.start()
    rng = random.Random(SEED)
    rates = [(0.5, 0.5), (0.9, 0.3), (0.3, 0.9), (0.9, 0.9), (1.0, 0.5), (0.5, 1.0)]
    for p_valid, p_ready in rates:
        for _ in range(200):
            await tb.step(
                rst=int(rng.random() < 0.03),
                s_valid=int(rng.random() < p_valid),
                s_data=rng.getrandbits(tb.width),
                m_ready=int(rng.random() < p_ready),
            )
    await tb.drain()
