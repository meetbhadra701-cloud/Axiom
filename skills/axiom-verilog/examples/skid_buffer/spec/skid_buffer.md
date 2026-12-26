# skid_buffer

A two-entry buffer for a valid/ready stream. It lets the sender see a registered
`s_ready`, so that no combinational path runs from the receiver back to the sender,
and it still moves one word per cycle.

## Interface

| Port | Direction | Bits | Meaning |
|---|---|---|---|
| clk | input | 1 | All state changes on the rising edge |
| rst | input | 1 | Synchronous, active high |
| s_valid | input | 1 | The sender offers `s_data` |
| s_ready | output | 1 | The buffer can take a word this cycle |
| s_data | input | WIDTH | Word from the sender |
| m_valid | output | 1 | The buffer offers `m_data` |
| m_ready | input | 1 | The receiver takes `m_data` this cycle |
| m_data | output | WIDTH | Word to the receiver |

| Parameter | Default | Allowed values |
|---|---|---|
| WIDTH | 8 | 1 or more |

## Behaviour

A transfer happens on a rising edge where valid and ready are both high on that side.

1. On a rising edge with `rst` high, the buffer empties, whatever the other inputs are.
   After that edge `m_valid` is 0, `m_data` is 0 and `s_ready` is 1.
2. Words leave in the order they arrived. None is lost, repeated or changed.
3. The buffer holds at most two words. `s_ready` is 1 exactly when it holds fewer than
   two. `m_valid` is 1 exactly when it holds at least one.
4. While `m_valid` is 1, `m_data` is the oldest word held. It stays the same until the
   receiver takes it.
5. While the buffer is empty after a transfer, `m_data` keeps the last word it showed.

## Timing

- `s_ready`, `m_valid` and `m_data` depend only on registers. They change only after a
  rising edge, never in response to an input within a cycle.
- A word accepted into an empty buffer shows on `m_data` right after that same edge.
- With `s_valid` and `m_ready` held high, one word goes in and one comes out every cycle.

## Edge cases

- The receiver stalls while the sender keeps going: two words are held, then `s_ready`
  drops. A word offered while `s_ready` is 0 is ignored.
- Both sides transfer on the same edge while one word is held: the count stays at one.
- Reset while words are held or while a transfer is offered.

## Not covered

Clock crossings, and streams with side signals such as `last`.
