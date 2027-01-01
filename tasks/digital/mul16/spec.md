Design a 16 x 16 unsigned multiplier in synthesizable Verilog for sky130_fd_sc_hd.

- Edit or add `.v` files in `design/`. The top module must stay
  `mul16(clk, rst, in_valid, a[15:0], b[15:0], out_valid, p[31:0])`.
- A new input can arrive on every clock cycle (`in_valid` high); there is no backpressure.
  Each one must produce `out_valid` with `p = a * b` after a fixed latency of 0 to 8
  cycles, in order. `rst` is synchronous, active high. Inputs offered during reset are not
  accepted, and the valid output stays low while reset is held. A single rising
  edge with reset high cancels all pending products, even in a full pipeline.
- The evaluator (`eval/run.py`) simulates the testbench with Icarus Verilog, synthesizes
  with a fixed Yosys script (`synth -flatten; dfflibmap; abc`) and times the netlist with
  OpenSTA at the tt 25 C 1.8 V corner without wire parasitics. Inputs and outputs are
  timed against the clock with zero external delay.
- The synthesized netlist runs the same testbench and must give the same latency. Code that
  only the simulator sees does not count. Every register uses the rising edge of the clock input itself:
  no latches, derived, gated or inverted clocks, because the period is measured for that case.
- Default objective: minimize ADP = cell area [um2] * minimum clock period [ns] / 1000.
- You control the architecture (Booth recoding, Wallace or Dadda trees, compressor
  choice, final adder, where the pipeline registers go). Flip-flops count as area.

The reviewed task.toml defines the active objective and any physical limits. A clock target also requires extracted setup and hold, physical checks and gate simulation.
