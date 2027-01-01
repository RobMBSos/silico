Design a 32-bit population count with a registered output in synthesizable Verilog for sky130_fd_sc_hd.

- Edit or add `.v` files in `design/`. The top module must stay
  `popcount32(clk, a[31:0], count[5:0])`.
- `count` must equal the number of ones in `a`, 0 to 32, one clock cycle after `a` is
  sampled. A new word arrives on every rising edge of `clk`. There is no reset.
- Write plain RTL. Do not instantiate standard cells: the RTL simulation does not load them.
- The evaluator (`eval/run.py`) runs five steps:
  1. It simulates 4104 directed and random words with Icarus Verilog and `eval/tb.v`.
     The input changes again after each rising edge to check that the output holds the sampled count.
  2. It synthesizes with a fixed Yosys script (`synth -flatten; dfflibmap; abc`).
  3. It simulates the synthesized netlist against the same testbench.
  4. It checks every binary word symbolically on the synthesized gates with Yosys and ABC.
     For any starting register values, the output after a rising edge must equal the number of
     ones sampled at that edge, regardless of the next word. Use only rising edges of `clk`.
     An unsupported cell, an inconclusive proof or a timeout leaves the design unscored.
  5. It times the netlist with OpenSTA at tt, 25 C, 1.8 V without wire parasitics. Inputs
     and outputs are timed against the clock with zero external delay.
- When Studio builds the layout, `eval/layout.py` also places and wires the gates and checks shapes,
  connections, function and timing with the wires, down to 1.6 V at 100 C.
- `tests_passed` is 1 only when both simulations and the all-input check pass.
  If the solver finds a wrong answer, inspect the input in the log and `witness.json`.
- Objective: minimize `adp` = cell area [um2] * minimum clock period [ns] / 1000.
- `area_um2` is the synthesized standard-cell area, flip-flops included. `delay_ns` is the
  minimum clock period and must stay at or under 10 ns. `cells` is reported for information.
- You control the structure: adder chain, tree of full adders, lookup of small groups,
  and how the logic is shared. The latency stays at one cycle.
