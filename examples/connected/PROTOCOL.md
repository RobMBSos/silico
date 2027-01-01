# Two multipliers on one clock tree

## Question

Can two instances communicate at 50 MHz after they are placed and routed together? What happens to cell area, setup and hold if both use the earlier [registered proposal 3](../registered/3.v)? This follow-up uses an already selected design. It does not provide an independent estimate of search performance.

## Fixed before physical runs

Use the reference image and SKY130. Concatenate [the wrapper](pair.v), a blank line and either the [original](../../tasks/digital/mul16/design/mul16.v) or [registered 3](../registered/3.v). Use the same [testbench](tb.v) and generic Silicø Verilog flow with `mul_pair`, `pair_tb`, `clk` and 50 MHz. No tuning. Keep each initial attempt, any automatic retry and every rejection. The first attempt for each design is primary. A routing retry changes utilization and a clock retry changes buffer spacing.

1. The first product's low and high halves feed the next A and B. Connect valid directly and share synchronous reset. Keep the 33 signals internal. Multiplication is commutative, so review the port order in the wrapper as well as running the test.
2. Observe two capture edges with valid gaps and mid-stream resets. Require 4,164 checked edges, 3,560 expected valid results and eight flushed transactions. The run must pass RTL, the synthesized netlist and both generic startup checks. Routed gates must pass without wire delays. Separate timing analysis accounts for wiring. This is a finite test.
3. Inspect the final register cones. The valid path uses two registers. The other 64 registers split into two ranks of 32. Require that every internal register-to-register path crosses the boundary. If the partition cannot be confirmed, withhold per-group conclusions.
4. For the nine combinations of three wire corners and three cell corners, replay extracted timing and separate the product and valid paths. Compare the worst register-to-register slack of each kind with the routed report. Allow 0.000003 ns for report rounding. A boundary passes only with nonnegative setup and hold for both groups in every corner. Also subtract 0.25 ns as a sensitivity check, separate from the flow's own clock uncertainty.
5. The entire design must separately pass timing, electrical, functional, routing, DRC and LVS checks. Keep a negative result even if the boundary passes. Only compare the primary attempts as accepted designs if both meet all these checks.
6. Count final functional standard cells and their Liberty area, including inserted buffers and excluding physical-only cells. Report the die footprint separately. Identical runs can test repeatability, but do not describe variation across placement seeds.

The result applies to this flat implementation, including its shared clock tree and automatic repair. It cannot validate the arithmetic estimates made from isolated blocks, the integration of two separately hardened macros, maximum frequency, another kit or manufactured chips.
