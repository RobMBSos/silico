Design a CRC-32 register that takes one byte per clock, in synthesizable Verilog for sky130_fd_sc_hd.

- Edit or add `.v` files in `design/`. The top module must stay
  `crc32(clk, rst, en, data[7:0], crc[31:0])`.
- The CRC is the one of IEEE 802.3 (Ethernet, zip, PNG): reflected polynomial 0xEDB88320,
  start value 0xFFFFFFFF, result inverted. The bytes "123456789" give 0xCBF43926.
- `rst` is synchronous and active high. It starts a new message and wins over `en`.
  After a reset with no bytes taken, `crc` is 0x00000000.
- On a rising edge with `en` high and `rst` low the design takes the byte on `data`.
  With `en` low it keeps its state. A byte can arrive on every clock cycle.
- `crc` shows the CRC of all bytes taken since the last reset. It must be valid before
  the next rising edge after the byte was taken.
- Write plain RTL. Do not instantiate standard cells: the RTL simulation does not load them.
- The evaluator (`eval/run.py`) runs four steps:
  1. It simulates the RTL with Icarus Verilog and `eval/tb.v`. It checks the known answer above,
     a reset pulse between rising edges, an empty message and 6000 random cycles with gaps and resets.
  2. It synthesizes with a fixed Yosys script (`synth -flatten; dfflibmap; abc`).
  3. It simulates the synthesized netlist against the same testbench.
  4. It times the netlist with OpenSTA at tt, 25 C, 1.8 V without wire parasitics. Inputs
     and outputs are timed against the clock with zero external delay.
- When Studio builds the layout, `eval/layout.py` also places and wires the gates and checks shapes,
  connections, function and timing with the wires, down to 1.6 V at 100 C.
- `tests_passed` is 1 only when both simulations pass. Nothing else is reported otherwise.
- Objective: minimize `adp` = cell area [um2] * minimum clock period [ns] / 1000.
- `area_um2` is the synthesized standard-cell area, flip-flops included. `delay_ns` is the
  minimum clock period and must stay at or under 5 ns. `cells` is reported for information.
- The starting design uses a 256-entry lookup table, as software does. You control the
  structure: XOR equations per bit, how terms are shared, how the state is stored and how
  reset and enable are applied.
