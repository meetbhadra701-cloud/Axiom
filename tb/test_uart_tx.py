import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer


CLKS_PER_BIT = 4


def frame_bits(byte):
    return [0] + [(byte >> bit) & 1 for bit in range(8)] + [1]


def drive(dut, rst, en, data):
    dut.rst.value = rst
    dut.en.value = en
    dut.data.value = data & 0xFF


async def tick(dut):
    await RisingEdge(dut.clk)
    await Timer(1, unit="ns")
    return int(dut.tx.value), int(dut.busy.value)


async def reset_uart(dut):
    drive(dut, rst=1, en=0, data=0x00)
    tx, busy = await tick(dut)
    assert (tx, busy) == (1, 0)
    drive(dut, rst=0, en=0, data=0x00)


async def start_byte(dut, byte):
    drive(dut, rst=0, en=1, data=byte)
    tx, busy = await tick(dut)
    assert (tx, busy) == (0, 1), f"start byte {byte:#04x}: got tx={tx} busy={busy}"
    drive(dut, rst=0, en=0, data=byte)
    return [tx], [busy]


async def capture_frame_after_start(dut, byte, label):
    tx_trace, busy_trace = await start_byte(dut, byte)
    for cycle in range(1, 10 * CLKS_PER_BIT + 1):
        tx, busy = await tick(dut)
        tx_trace.append(tx)
        busy_trace.append(busy)

    expected_bits = frame_bits(byte)
    sampled = [tx_trace[bit * CLKS_PER_BIT + CLKS_PER_BIT // 2] for bit in range(10)]
    assert sampled == expected_bits, (
        f"{label}: sampled bits {sampled}, expected {expected_bits}, trace={tx_trace}"
    )

    assert busy_trace[: 10 * CLKS_PER_BIT] == [1] * (10 * CLKS_PER_BIT), (
        f"{label}: busy should stay high through frame, got {busy_trace}"
    )
    assert busy_trace[10 * CLKS_PER_BIT] == 0, (
        f"{label}: busy should drop after 10 bit periods"
    )
    assert tx_trace[10 * CLKS_PER_BIT] == 1
    return tx_trace, busy_trace


async def run_frame_with_mid_busy_en(dut, byte, ignored_byte):
    tx_trace, busy_trace = await start_byte(dut, byte)
    for cycle in range(1, 10 * CLKS_PER_BIT + 1):
        en = 1 if cycle in (3, 11, 22) else 0
        drive(dut, rst=0, en=en, data=ignored_byte)
        tx, busy = await tick(dut)
        tx_trace.append(tx)
        busy_trace.append(busy)
    sampled = [tx_trace[bit * CLKS_PER_BIT + CLKS_PER_BIT // 2] for bit in range(10)]
    assert sampled == frame_bits(byte), (
        f"en while busy corrupted frame: got {sampled}, expected {frame_bits(byte)}"
    )
    assert busy_trace[10 * CLKS_PER_BIT] == 0


def uart_rx_sample(tx_trace, clks_per_bit):
    i = 0
    rx_bytes = []
    while i < len(tx_trace):
        if tx_trace[i] == 0:
            start_mid = i + clks_per_bit // 2
            if start_mid >= len(tx_trace) or tx_trace[start_mid] != 0:
                i += 1
                continue
            bits = []
            complete = True
            for bit_index in range(8):
                sample_at = start_mid + (bit_index + 1) * clks_per_bit
                if sample_at >= len(tx_trace):
                    complete = False
                    break
                bits.append(tx_trace[sample_at])
            stop_at = start_mid + 9 * clks_per_bit
            if complete and stop_at < len(tx_trace) and tx_trace[stop_at] == 1:
                rx_bytes.append(sum(bit << idx for idx, bit in enumerate(bits)))
                i = stop_at + clks_per_bit // 2
            else:
                i += 1
        else:
            i += 1
    return rx_bytes


@cocotb.test()
async def test_uart_tx_spec_behavior(dut):
    """Verify 8-N-1 UART transmit timing with CLKS_PER_BIT=4."""

    random.seed(0xA117)
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())

    await reset_uart(dut)

    for byte in (0x55, 0xAA, 0x00, 0xFF):
        await capture_frame_after_start(dut, byte, f"directed {byte:#04x}")
        await tick(dut)

    await reset_uart(dut)
    await run_frame_with_mid_busy_en(dut, 0xA5, 0x3C)

    await reset_uart(dut)
    tx_trace = []
    sent = []
    for byte in [random.randrange(256) for _ in range(20)]:
        sent.append(byte)
        frame_tx, _ = await capture_frame_after_start(dut, byte, f"random byte {byte:#04x}")
        tx_trace.extend(frame_tx[:-1])
        await tick(dut)
        tx_trace.append(int(dut.tx.value))
    decoded = uart_rx_sample(tx_trace, CLKS_PER_BIT)
    assert decoded == sent, f"decoded random stream {decoded}, expected {sent}"

    await reset_uart(dut)
    first_tx, first_busy = await start_byte(dut, 0x12)
    # Advance to the final stop-bit cycle. Assert en for the next byte on the edge where
    # the spec says IDLE is re-entered and a back-to-back byte may begin.
    for cycle in range(1, 10 * CLKS_PER_BIT):
        drive(dut, rst=0, en=0, data=0x34)
        tx, busy = await tick(dut)
        first_tx.append(tx)
        first_busy.append(busy)

    drive(dut, rst=0, en=1, data=0x34)
    tx, busy = await tick(dut)
    assert (tx, busy) == (0, 1), (
        "back-to-back en on frame-completion edge should start next byte immediately; "
        f"got tx={tx} busy={busy}"
    )


FRAME_CYCLES = 10 * CLKS_PER_BIT


class UartModel:
    """Cycle model from SPEC.md. pos is the cycle inside the frame, None when idle."""

    def __init__(self):
        self.pos = None
        self.bits = None

    def on_last_cycle(self):
        return self.pos == FRAME_CYCLES - 1

    def step(self, rst, en, data):
        if rst:
            self.pos = None
        elif self.pos is None:
            if en:
                self.bits = frame_bits(data)
                self.pos = 0
        elif self.on_last_cycle():
            # The edge that ends the stop bit also accepts a new byte.
            if en:
                self.bits = frame_bits(data)
                self.pos = 0
            else:
                self.pos = None
        else:
            self.pos += 1
        if self.pos is None:
            return 1, 0
        return self.bits[self.pos // CLKS_PER_BIT], 1


async def check_cycle(dut, model, rst, en, data, label):
    drive(dut, rst, en, data)
    want = model.step(rst, en, data)
    got = await tick(dut)
    assert got == want, (
        f"{label}: rst={rst} en={en} data={data:#04x} "
        f"expected (tx, busy)={want}, got (tx, busy)={got}"
    )


async def start_clean(dut):
    """Reset for two cycles so each test starts from a known state."""
    drive(dut, rst=1, en=0, data=0x00)
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    await tick(dut)
    await tick(dut)
    return UartModel()


@cocotb.test()
async def test_uart_tx_every_cycle(dut):
    """Compare tx and busy with the model on every cycle, idle cycles included."""

    model = await start_clean(dut)
    await check_cycle(dut, model, 1, 0, 0x00, "reset")

    # Gaps 1 and 2: stay idle after reset, whatever is on data.
    for cycle, data in enumerate((0x00, 0x00, 0xFF, 0x00, 0x5A)):
        await check_cycle(dut, model, 0, 0, data, f"idle after reset {cycle}")

    # Reset wins over en, and that en starts nothing afterwards.
    await check_cycle(dut, model, 1, 1, 0x00, "reset with en")
    await check_cycle(dut, model, 0, 0, 0x00, "idle after reset with en")

    # Whole frames with data changed right after the load, then idle.
    for byte in (0x80, 0x00, 0xFE, 0xFF, 0x01, 0x32):
        await check_cycle(dut, model, 0, 1, byte, f"load {byte:#04x}")
        for cycle in range(1, FRAME_CYCLES + 3):
            await check_cycle(dut, model, 0, 0, ~byte & 0xFF, f"frame {byte:#04x} cycle {cycle}")

    # Reset in the start bit, a data bit and the stop bit; then a clean frame.
    for at in (2, 5 * CLKS_PER_BIT + 1, 9 * CLKS_PER_BIT + 1):
        await check_cycle(dut, model, 0, 1, 0x00, f"load before reset at {at}")
        for cycle in range(1, at):
            await check_cycle(dut, model, 0, 0, 0x00, f"before reset at {at}, cycle {cycle}")
        await check_cycle(dut, model, 1, 1, 0xFF, f"reset at {at}")
        await check_cycle(dut, model, 0, 0, 0x00, f"idle after reset at {at}")
        await check_cycle(dut, model, 0, 1, 0xC5, f"reload after reset at {at}")
        for cycle in range(1, FRAME_CYCLES + 1):
            await check_cycle(dut, model, 0, 0, 0x00, f"frame after reset at {at}, cycle {cycle}")

    # Random cycles, with en also random on the edge that ends the stop bit.
    rng = random.Random(0xB47)
    for cycle in range(1200):
        rst = int(rng.randrange(150) == 0)
        en = rng.randrange(2)
        await check_cycle(dut, model, rst, en, rng.randrange(256), f"random {cycle}")


@cocotb.test()
async def test_uart_tx_en_on_completion_edge(dut):
    """0xFF offered on the edge that ends the stop bit is sent with no idle gap."""

    model = await start_clean(dut)
    await check_cycle(dut, model, 1, 0, 0x00, "cycle 1")
    await check_cycle(dut, model, 0, 1, 0xFE, "cycle 2")
    for cycle in range(3, 42):
        await check_cycle(dut, model, 0, 0, 0x00, f"cycle {cycle}")
    await check_cycle(dut, model, 0, 1, 0xFF, "cycle 42")
    for cycle in range(43, 43 + FRAME_CYCLES):
        await check_cycle(dut, model, 0, 0, 0x00, f"cycle {cycle}")


async def send_chain(dut, model, frames, label, noise=None):
    """Load each byte on the edge that ends the previous stop bit, then go idle.

    With noise (a random.Random), en and data are random at every edge where en
    must be ignored; otherwise en is low and data is 0x00 there.
    """
    for index, byte in enumerate(frames):
        await check_cycle(dut, model, 0, 1, byte, f"{label}: load {index} ({byte:#04x})")
        for cycle in range(1, FRAME_CYCLES):
            en = noise.randrange(2) if noise else 0
            data = noise.randrange(256) if noise else 0x00
            await check_cycle(dut, model, 0, en, data, f"{label}: frame {index} cycle {cycle}")
    for cycle in range(3):
        await check_cycle(dut, model, 0, 0, 0xFF, f"{label}: idle {cycle} after the last frame")


@cocotb.test()
async def test_uart_tx_back_to_back(dut):
    """Chains of frames with no idle gap, compared with the model on every cycle."""

    model = await start_clean(dut)

    # GAPS.md 1 and 2 are the first two; then longer chains.
    for frames in (
        (0x80, 0x01),
        (0x00, 0x01),
        (0x55, 0xAA, 0x00, 0xFF, 0x01, 0x80),
        (0xFF, 0xFF, 0x00, 0x00, 0x7F, 0xFE),
    ):
        await check_cycle(dut, model, 1, 0, 0x00, "reset before chain")
        await send_chain(dut, model, frames, "chain " + " ".join(f"{b:02x}" for b in frames))

    # en held high with data changing every cycle: only the completion edge loads.
    for cycle in range(5 * FRAME_CYCLES):
        await check_cycle(dut, model, 0, 1, (cycle * 37 + 0x5B) & 0xFF, f"en held high, cycle {cycle}")
    await check_cycle(dut, model, 0, 0, 0x00, "en low after being held high")

    # en one edge too early is ignored, so the module goes idle.
    await check_cycle(dut, model, 0, 1, 0xC3, "load before early en")
    for cycle in range(1, FRAME_CYCLES):
        en = int(cycle == FRAME_CYCLES - 1)
        await check_cycle(dut, model, 0, en, 0x00, f"early en, cycle {cycle}")
    for cycle in range(3):
        await check_cycle(dut, model, 0, 0, 0x00, f"idle {cycle} after early en")

    # Reset wins over en on the completion edge too.
    await check_cycle(dut, model, 0, 1, 0x3C, "load before reset on completion edge")
    for cycle in range(1, FRAME_CYCLES):
        await check_cycle(dut, model, 0, 0, 0x00, f"before reset on completion edge, cycle {cycle}")
    await check_cycle(dut, model, 1, 1, 0x00, "reset with en on completion edge")
    for cycle in range(3):
        await check_cycle(dut, model, 0, 0, 0x00, f"idle {cycle} after reset on completion edge")

    # Random chains with random en and data at the edges that must ignore them.
    rng = random.Random(0xB2B)
    for number in range(6):
        frames = [rng.randrange(256) for _ in range(rng.randrange(3, 8))]
        await send_chain(dut, model, frames, f"random chain {number}", noise=rng)
