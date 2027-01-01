# frame_guard

A small buffer that only lets complete, undamaged frames through. A frame is 1 to 16 data bytes and one CRC-8 byte. The data waits until the CRC arrives. A match releases the whole frame, and anything else takes it back and counts it.

| File | What it is |
|---|---|
| [frame_guard.v](frame_guard.v) | The circuit |
| [frame_guard_tb.v](frame_guard_tb.v) | The port-level testbench expects 671 frame outcomes and prints a structured verdict |
| [frame_guard_wrong.v](frame_guard_wrong.v) | The same circuit with one mistake, which the testbench has to catch |
| [frame_trace.v](frame_trace.v) | A separate driver for the [two-simulator comparison](../../../docs/release/RTL.md#check-the-pins-with-two-simulators) |

These files are under the repository's [Apache-2.0 license](../../../LICENSE).

[How to run it, what it proves and what it does not](../../../docs/release/RTL.md)
