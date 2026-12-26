# MODULE

One sentence on what it does and where it is used.

## Interface

| Port | Direction | Bits | Meaning |
|---|---|---|---|
| clk | input | 1 | All state changes on the rising edge |
| rst | input | 1 | Synchronous, active high |

| Parameter | Default | Allowed values |
|---|---|---|

## Behaviour

Write each rule so that a test could check it. Say which input wins when two are active.

1. On a rising edge with `rst` high, ...
2. Otherwise, when ...
3. Otherwise, ... hold their value.

## Timing

How many cycles from input to output. Which outputs are registered.

## Edge cases

- Both ends of every range, and wrap-around or saturation
- Back-to-back use with no idle cycle
- Reset in the middle of work
- What the outputs show while idle

## Not covered

What this module does not promise.
